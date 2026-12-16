#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
持仓止盈止损监控服务（轻量版）

职责：
- 周期扫描 futures_positions 中所有 status='open' 的持仓
- 用进程内 DataHub 实时价与 DB 里存的 stop_loss_price / take_profit_price 比较
- 命中 SL/TP 后直接调用模拟盘平仓引擎，避免 main 进程 HTTP 反打自己
"""

from __future__ import annotations

import asyncio
import datetime as _dt
import os
import time
from typing import Any, Dict, List, Optional, Tuple

import pymysql
from loguru import logger
from app.utils.position_time import utc_now_naive


def _db_cfg() -> Dict[str, Any]:
    """全部从 .env 读，不带任何生产值默认。"""
    return {
        "host":     os.getenv("DB_HOST", "localhost"),
        "port":     int(os.getenv("DB_PORT", "3306")),
        "user":     os.getenv("DB_USER", ""),
        "password": os.getenv("DB_PASSWORD", ""),
        "database": os.getenv("DB_NAME", ""),
        "charset":  "utf8mb4",
        "connect_timeout": 5,
        "read_timeout": 10,
        "write_timeout": 10,
        "cursorclass": pymysql.cursors.DictCursor,
    }


# 动态出场规则（与 strategy_live/whale/bigmid MID 同）
# monitor 扫描频率高（默认 1s）可以更及时抓到小币快速穿越
TRAIL_TP_TIERS = [
    (0.10, 0.03),  # peak ≥ 10% → 回落 3% 平
    (0.05, 0.02),  # peak ≥ 5%  → 回落 2% 平
    (0.03, 0.01),  # peak ≥ 3%  → 回落 1% 平
]
EARLY_SL_PCT             = 0.03   # 浮亏 ≥ 3% 早期止损
# peak ≥ 1.5% 启用保本守护（2026-04-24 从 3% 降低；补 peak 1-3% 的盲区）
BREAKEVEN_AFTER_PEAK_PCT = 0.015
BREAKEVEN_SL_PCT         = -0.005 # 保本线 -0.5%
# 入场保护期：开仓 N 分钟内 early-sl/breakeven 不触发（硬 SL 兜底）
# 2026-04-24：数据显示 38% early-sl 在 5m 内扎中（入场瞬间均值回归误杀）
ENTRY_GRACE_MIN          = 45

# AI 探索/预测/战术：硬 SL/TP + 轻量 ai-trail-tp；不走 early-sl / breakeven
_AI_HARD_SLTP_ONLY_SOURCES = frozenset({
    'gemini_explore', 'gemini_predict',
    'deepseek_explore', 'deepseek_predict',
    'brain_swing',
})
# AI 轻量移动止盈：峰值价格收益 ≥3% 后，从峰值回撤 ≥1% 平仓
_AI_TRAIL_TP_TIERS = (
    (0.10, 0.03, 0.06),   # peak price >=10%, allow 3% pullback, keep >=6%
    (0.05, 0.02, 0.03),   # peak price >=5%, allow 2% pullback, keep >=3%
    (0.03, 0.012, 0.018), # peak price >=3%, allow 1.2% pullback, keep >=1.8%
)
_AI_TRAIL_TP_ROI_ACTIVATE = 0.12
_AI_TRAIL_TP_ROI_PULLBACK = 0.04
_AI_TRAIL_TP_MIN_PRICE_PEAK_FOR_ROI = 0.025
_AI_SOFT_SL_GRACE_MIN = 15
_AI_SOFT_SL_NO_FOLLOW_PEAK_PCT = 0.006
_AI_SOFT_SL_NO_FOLLOW_LOSS_PCT = -0.012
_AI_SOFT_SL_PROFIT_PEAK_PCT = 0.012
_AI_SOFT_SL_PROFIT_TO_LOSS_PCT = -0.004
_AI_SOFT_SL_MATURE_MIN = 30
_AI_SOFT_SL_MATURE_LOSS_PCT = -0.018
# DeepSeek 开仓按 15m×4h 结构+catalyst；旧 soft-sl 15min/-1.2% 过早闷杀。
# 给 thesis 时间，仅在更深亏损/更长持仓后软切，硬 SL(约3%)仍兜底。
_DEEPSEEK_SOFT_SL_SOURCES = frozenset({
    'deepseek_explore', 'deepseek_predict',
})
_DEEPSEEK_SOFT_SL_GRACE_MIN = 45
_DEEPSEEK_SOFT_SL_NO_FOLLOW_MIN_AGE = 60
_DEEPSEEK_SOFT_SL_NO_FOLLOW_PEAK_PCT = 0.008
_DEEPSEEK_SOFT_SL_NO_FOLLOW_LOSS_PCT = -0.022
_DEEPSEEK_SOFT_SL_PROFIT_PEAK_PCT = 0.015
_DEEPSEEK_SOFT_SL_PROFIT_TO_LOSS_PCT = -0.008
_DEEPSEEK_SOFT_SL_MATURE_MIN = 90
_DEEPSEEK_SOFT_SL_MATURE_LOSS_PCT = -0.022
_AI_TREND_SL_MIN_AGE_MIN = 10
_AI_TREND_SL_FAST_LOSS_PCT = -0.006
_AI_TREND_SL_CONFIRM_LOSS_PCT = -0.008
_AI_TREND_SL_CACHE_TTL_S = 60.0
_MIDLINE_SOURCES = frozenset({
    'midline_long', 'midline_short',
    'gemini_midline_long', 'gemini_midline_short',
    'deepseek_midline_long', 'deepseek_midline_short',
})


def _is_midline_source(src: str) -> bool:
    s = (src or "").strip().lower()
    if s in _MIDLINE_SOURCES:
        return True
    try:
        from app.services.midline_swing_config import is_midline_source
        return is_midline_source(s)
    except Exception:
        return False


def _uses_structure_swing(src: str) -> bool:
    try:
        from app.services.structure_swing_exit import uses_structure_swing_hold
        return uses_structure_swing_hold(src)
    except Exception:
        s = (src or "").strip().lower()
        return s.startswith("brain_") or s.startswith("midline_")


def _skip_hard_stop(src: str, side: str) -> bool:
    try:
        from app.services.bull_swing_policy import skip_hard_stop
        return skip_hard_stop(src, side)
    except Exception:
        return False


# 逐仓保证金亏满即强平。强平价缺失或偏远时，仍不得把浮亏做到 -100% 以下。
_MARGIN_WIPE_ROI = -1.0


def _hit_liquidation(side: str, price: float, liq) -> bool:
    if liq is None or price is None or price <= 0:
        return False
    try:
        liq_f = float(liq)
    except (TypeError, ValueError):
        return False
    if liq_f <= 0:
        return False
    if str(side or "").upper() == "LONG":
        return price <= liq_f
    return price >= liq_f


def _position_roi(side: str, price: float, entry: float, leverage) -> Optional[float]:
    """杠杆后的保证金收益率。-1.0 表示亏光保证金。"""
    if price is None or entry is None or price <= 0 or entry <= 0:
        return None
    side_u = str(side or "").upper()
    if side_u == "LONG":
        pnl = (price - entry) / entry
    elif side_u == "SHORT":
        pnl = (entry - price) / entry
    else:
        return None
    try:
        lev = float(leverage or 1)
    except (TypeError, ValueError):
        lev = 1.0
    if lev <= 0:
        lev = 1.0
    return pnl * lev


def _should_force_liquidate(side: str, price: float, entry: float, leverage, liq) -> bool:
    """价格触及强平价，或保证金浮亏达到 100%，先到先平。"""
    if _hit_liquidation(side, price, liq):
        return True
    roi = _position_roi(side, price, entry, leverage)
    return roi is not None and roi <= _MARGIN_WIPE_ROI
# 硬 TP 开仓保护：避免 entry 价与 monitor 市价源不一致时秒平（SL 仍立即生效）
_AI_TP_GRACE_MIN = 5


def _is_ai_hard_sltp_source(src: str) -> bool:
    if not src:
        return False
    if _is_midline_source(src):
        return True
    try:
        from app.services.brain_config import is_brain_source
        if is_brain_source(src):
            return True
    except Exception:
        if (src or "").startswith("brain_"):
            return True
    if src in _AI_HARD_SLTP_ONLY_SOURCES:
        return True
    if src.startswith(("gemini_", "deepseek_")):
        for key in ("explore", "predict"):
            if key in src:
                return True
    return False


def _is_deepseek_soft_sl_source(src: str) -> bool:
    return (src or "").strip().lower() in _DEEPSEEK_SOFT_SL_SOURCES


def _dynamic_trail_pullback(peak_pct: float) -> float:
    for threshold, pullback in TRAIL_TP_TIERS:
        if peak_pct >= threshold:
            return pullback
    return float('inf')


def _check_ai_trail_tp(pnl_pct: float, peak_pct: float, leverage: int = 1) -> Optional[str]:
    """AI strategies trail by either price move or leverage-adjusted ROI."""
    lev = max(int(leverage or 1), 1)
    pullback_pct = peak_pct - pnl_pct
    peak_roi = peak_pct * lev
    pullback_roi = pullback_pct * lev
    price_trail = False
    tier_min_keep = None
    for activate_pct, pullback_trigger, min_keep_pct in _AI_TRAIL_TP_TIERS:
        if peak_pct >= activate_pct:
            tier_min_keep = min_keep_pct
            price_trail = (
                pullback_pct >= pullback_trigger
                and pnl_pct >= min_keep_pct
            )
            break
    roi_trail = (
        peak_pct >= _AI_TRAIL_TP_MIN_PRICE_PEAK_FOR_ROI
        and peak_roi >= _AI_TRAIL_TP_ROI_ACTIVATE
        and pullback_roi >= _AI_TRAIL_TP_ROI_PULLBACK
        and tier_min_keep is not None
        and pnl_pct >= tier_min_keep
    )
    if price_trail or roi_trail:
        return (
            f"AI trail-tp(peak_price={peak_pct * 100:.2f}%, "
            f"drawdown_price={pullback_pct * 100:.2f}%, "
            f"peak_roi={peak_roi * 100:.2f}%, "
            f"drawdown_roi={pullback_roi * 100:.2f}%, "
            f"min_keep_price={(tier_min_keep or 0) * 100:.2f}%, ai-trail-tp)"
        )
    return None


def _check_ai_soft_stop(
    pnl_pct: float,
    peak_pct: float,
    age_s: float,
    leverage: int = 1,
    source: str = "",
) -> Optional[str]:
    """Cut failed AI entries before the hard SL becomes the normal exit.

    DeepSeek explore/predict: 更长 grace / 更深 no-follow，匹配 15m×4h 开仓 thesis。
    """
    age_min = age_s / 60.0
    deepseek = _is_deepseek_soft_sl_source(source)
    grace = _DEEPSEEK_SOFT_SL_GRACE_MIN if deepseek else _AI_SOFT_SL_GRACE_MIN
    if age_min < grace:
        return None

    lev = max(int(leverage or 1), 1)
    roi_pct = pnl_pct * lev
    peak_roi = peak_pct * lev

    profit_peak = (
        _DEEPSEEK_SOFT_SL_PROFIT_PEAK_PCT if deepseek else _AI_SOFT_SL_PROFIT_PEAK_PCT
    )
    profit_to_loss = (
        _DEEPSEEK_SOFT_SL_PROFIT_TO_LOSS_PCT
        if deepseek
        else _AI_SOFT_SL_PROFIT_TO_LOSS_PCT
    )
    if peak_pct >= profit_peak and pnl_pct <= profit_to_loss:
        return (
            f"AI soft-sl(profit_to_loss, peak_price={peak_pct * 100:.2f}%, "
            f"pnl_price={pnl_pct * 100:.2f}%, peak_roi={peak_roi * 100:.2f}%, "
            f"roi={roi_pct * 100:.2f}%, age={age_min:.0f}m)"
        )

    no_follow_peak = (
        _DEEPSEEK_SOFT_SL_NO_FOLLOW_PEAK_PCT
        if deepseek
        else _AI_SOFT_SL_NO_FOLLOW_PEAK_PCT
    )
    no_follow_loss = (
        _DEEPSEEK_SOFT_SL_NO_FOLLOW_LOSS_PCT
        if deepseek
        else _AI_SOFT_SL_NO_FOLLOW_LOSS_PCT
    )
    no_follow_age_ok = (
        age_min >= _DEEPSEEK_SOFT_SL_NO_FOLLOW_MIN_AGE if deepseek else True
    )
    if (
        no_follow_age_ok
        and peak_pct < no_follow_peak
        and pnl_pct <= no_follow_loss
    ):
        return (
            f"AI soft-sl(no_follow_through, peak_price={peak_pct * 100:.2f}%, "
            f"pnl_price={pnl_pct * 100:.2f}%, roi={roi_pct * 100:.2f}%, "
            f"age={age_min:.0f}m)"
        )

    mature_min = (
        _DEEPSEEK_SOFT_SL_MATURE_MIN if deepseek else _AI_SOFT_SL_MATURE_MIN
    )
    mature_loss = (
        _DEEPSEEK_SOFT_SL_MATURE_LOSS_PCT
        if deepseek
        else _AI_SOFT_SL_MATURE_LOSS_PCT
    )
    if age_min >= mature_min and pnl_pct <= mature_loss:
        return (
            f"AI soft-sl(mature_loss, peak_price={peak_pct * 100:.2f}%, "
            f"pnl_price={pnl_pct * 100:.2f}%, roi={roi_pct * 100:.2f}%, "
            f"age={age_min:.0f}m)"
        )

    return None


class PositionSLTPMonitor:
    """价格驱动的止盈止损监控循环。"""

    def __init__(
        self,
        engine=None,                 # 保留参数兼容旧调用，不再使用
        interval_seconds: float = 1.0,
        source_filter: str = "%",
        price_max_age_seconds: int = 30,
        api_base: str = "http://localhost:9020",
    ) -> None:
        self.interval = float(interval_seconds)
        self.source_filter = source_filter
        self.price_max_age = int(price_max_age_seconds)
        self.api_base = api_base.rstrip("/")
        self._task: Optional[asyncio.Task] = None
        self._stop = False
        self._cooldown: Dict[int, float] = {}
        self._cooldown_seconds = 10.0
        # peak_pnl_pct 内存映射：进程重启会丢，但一般持仓 <= 24h 影响可控
        self._peak_pnl_map: Dict[int, float] = {}
        self._trend_exit_cache: Dict[int, tuple[float, Optional[str]]] = {}
        self._yin_stop_cache: Dict[int, tuple[float, Optional[str]]] = {}
        self._thesis_cache: Dict[int, tuple] = {}
        self._chase_cache: Dict[int, tuple] = {}
        # disable_sl_tp_hold 开关缓存，避免每秒查 DB
        self._disable_cache: tuple[float, bool] = (0.0, False)
        self._disable_cache_ttl = 10.0

    def start(self) -> None:
        if self._task and not self._task.done():
            logger.info("[SL/TP Monitor] 已在运行，跳过重复启动")
            return
        self._stop = False
        self._task = asyncio.create_task(self._run())
        logger.info(
            f"[SL/TP Monitor] 启动 (interval={self.interval}s, "
            f"source_filter='{self.source_filter}')"
        )

    def stop(self) -> None:
        self._stop = True
        if self._task:
            self._task.cancel()

    async def _run(self) -> None:
        while not self._stop:
            try:
                await asyncio.to_thread(self._tick_once)
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"[SL/TP Monitor] tick 异常: {e}")
            await asyncio.sleep(self.interval)

    def _tick_once(self) -> None:
        positions = self._fetch_open_positions()
        if not positions:
            return

        try:
            from app.services.binance_ws_price import get_ws_price_service
            ws = get_ws_price_service("futures")
        except Exception:
            ws = None

        # 全局裸奔开关（10s 缓存）
        disable_rules = self._is_disable_sl_tp_hold()
        market_bias = "FLAT"
        try:
            from app.services.brain_market_analyzer import cached_big4_bias

            market_bias = cached_big4_bias()
        except Exception:
            market_bias = "FLAT"

        # 清理已不在 open 列表的 peak 记录
        alive_pids = {int(p["id"]) for p in positions}
        self._peak_pnl_map = {k: v for k, v in self._peak_pnl_map.items() if k in alive_pids}
        self._trend_exit_cache = {k: v for k, v in self._trend_exit_cache.items() if k in alive_pids}
        self._yin_stop_cache = {k: v for k, v in self._yin_stop_cache.items() if k in alive_pids}
        self._thesis_cache = {k: v for k, v in self._thesis_cache.items() if k in alive_pids}
        self._chase_cache = {k: v for k, v in self._chase_cache.items() if k in alive_pids}

        now = time.time()
        for pos in positions:
            pid = int(pos["id"])
            if self._cooldown.get(pid, 0) > now:
                continue

            symbol = pos["symbol"]
            side = pos["position_side"]
            entry_price = float(pos.get("entry_price") or 0)
            sl = pos.get("stop_loss_price")
            tp = pos.get("take_profit_price")
            src = pos.get('source') or ''

            ride_to_liq = _skip_hard_stop(src, side) or _uses_structure_swing(src)
            if sl is None and tp is None and not ride_to_liq:
                # 无 SL/TP 且不走结构出场：仍须在保证金亏满时强平
                price = self._get_live_price(ws, symbol)
                if price is None or price <= 0:
                    continue
                if entry_price > 0 and _should_force_liquidate(
                    side, price, entry_price, pos.get("leverage"), pos.get("liquidation_price"),
                ):
                    roi = _position_roi(side, price, entry_price, pos.get("leverage"))
                    logger.warning(
                        f"[SL/TP Monitor] 强平 pid={pid} {symbol} {side} "
                        f"reason=liquidation price={price:.6f} "
                        f"roi={(roi or 0) * 100:.2f}%"
                    )
                    self._cooldown[pid] = now + self._cooldown_seconds
                    self._peak_pnl_map.pop(pid, None)
                    self._do_close(pid, symbol, side, "liquidation", price, now)
                    continue
                if _is_midline_source(src):
                    reason_mid: Optional[str] = None
                    pct = pos.get("planned_close_time")
                    if pct is not None and not _uses_structure_swing(src):
                        if isinstance(pct, _dt.datetime):
                            if pct.tzinfo is not None:
                                pct = pct.replace(tzinfo=None)
                            if utc_now_naive() >= pct:
                                reason_mid = "planned_close_time_expired"
                    if reason_mid:
                        logger.warning(
                            f"[SL/TP Monitor] 中线平仓 pid={pid} {symbol} {side} "
                            f"reason={reason_mid} price={price:.6f}"
                        )
                        self._cooldown[pid] = now + self._cooldown_seconds
                        self._do_close(pid, symbol, side, reason_mid, price, now)
                continue
            if entry_price <= 0:
                continue

            # 计划持仓到期（探索/预测仍限时）。牛市自动多单 / 结构仓不因时长强平。
            pct = pos.get("planned_close_time")
            if pct is not None and not _uses_structure_swing(src) and not _skip_hard_stop(src, side):
                if isinstance(pct, _dt.datetime):
                    if pct.tzinfo is not None:
                        pct = pct.replace(tzinfo=None)
                    if utc_now_naive() >= pct:
                        price = self._get_live_price(ws, symbol) or entry_price
                        planned_src = pos.get("source") or ""
                        try:
                            from app.services.brain_config import is_brain_source as _is_brain_planned_src
                            is_brain_planned = _is_brain_planned_src(planned_src)
                        except Exception:
                            is_brain_planned = planned_src.startswith("brain_")
                        if is_brain_planned:
                            trig = self._check_trigger(side, price, sl, tp)
                            if trig:
                                close_reason, price = trig
                                logger.warning(
                                    f"[SL/TP Monitor] BRAIN planned到期前先触发硬SL/TP "
                                    f"pid={pid} {symbol} {side} reason={close_reason}"
                                )
                                self._cooldown[pid] = now + self._cooldown_seconds
                                self._peak_pnl_map.pop(pid, None)
                                self._do_close(pid, symbol, side, close_reason, price, now)
                                continue
                            recheck_reason = self._brain_planned_close_recheck(pos, price)
                            if recheck_reason is None:
                                self._cooldown[pid] = now + self._cooldown_seconds
                                continue
                            close_reason = recheck_reason
                        elif _is_midline_source(planned_src):
                            if side.upper() == "LONG":
                                pnl_now = (price - entry_price) / entry_price if entry_price else 0.0
                            else:
                                pnl_now = (entry_price - price) / entry_price if entry_price else 0.0
                            db_peak = 0.0
                            try:
                                raw_peak = pos.get("max_profit_pct")
                                if raw_peak is not None:
                                    db_peak = max(0.0, float(raw_peak) / 100.0)
                            except (TypeError, ValueError):
                                db_peak = 0.0
                            peak_now = max(self._peak_pnl_map.get(pid, 0.0), db_peak, pnl_now)
                            from app.services.midline_hold_exit import (
                                MIDLINE_HOLD_EXTEND_HOURS,
                                midline_expiry_should_extend,
                            )
                            if midline_expiry_should_extend(
                                pnl_now, peak_now, side=side, market_bias=market_bias,
                            ):
                                self._extend_brain_planned_close(
                                    pid,
                                    int(MIDLINE_HOLD_EXTEND_HOURS * 60),
                                    f"midline_extend pnl={pnl_now * 100:.2f}% peak={peak_now * 100:.2f}%",
                                )
                                self._cooldown[pid] = now + self._cooldown_seconds
                                continue
                            close_reason = "planned_close_time_expired"
                        else:
                            close_reason = "planned_close_time_expired"
                        logger.warning(
                            f"[SL/TP Monitor] 计划平仓到期 pid={pid} {symbol} {side} "
                            f"planned={pct.strftime('%Y-%m-%d %H:%M:%S')}"
                        )
                        self._cooldown[pid] = now + self._cooldown_seconds
                        self._peak_pnl_map.pop(pid, None)
                        self._do_close(
                            pid, symbol, side,
                            close_reason,
                            price, now,
                        )
                        continue

            price = self._get_live_price(ws, symbol)
            if price is None or price <= 0:
                continue
            if _should_force_liquidate(
                side, price, entry_price, pos.get("leverage"), pos.get("liquidation_price"),
            ):
                roi = _position_roi(side, price, entry_price, pos.get("leverage"))
                logger.warning(
                    f"[SL/TP Monitor] 强平 pid={pid} {symbol} {side} "
                    f"reason=liquidation price={price:.6f} "
                    f"roi={(roi or 0) * 100:.2f}%"
                )
                self._cooldown[pid] = now + self._cooldown_seconds
                self._peak_pnl_map.pop(pid, None)
                self._do_close(pid, symbol, side, "liquidation", price, now)
                continue

            # 计算浮盈浮亏百分比（价格维度）
            if side.upper() == "LONG":
                pnl_pct = (price - entry_price) / entry_price
            else:
                pnl_pct = (entry_price - price) / entry_price

            # 更新 peak：内存 ∪ DB.max_profit_pct（重启后从库恢复，避免 trail/soft 丢峰）
            db_peak = 0.0
            try:
                raw_peak = pos.get("max_profit_pct")
                if raw_peak is not None:
                    db_peak = max(0.0, float(raw_peak) / 100.0)
            except (TypeError, ValueError):
                db_peak = 0.0
            prev_peak = max(self._peak_pnl_map.get(pid, 0.0), db_peak)
            new_peak = max(prev_peak, pnl_pct)
            if new_peak != self._peak_pnl_map.get(pid, 0.0):
                self._peak_pnl_map[pid] = new_peak
                # BRAIN：峰值抬高即落库，防 main 重启丢峰
                try:
                    from app.services.brain_config import is_brain_source as _brain_peak_src
                    if _brain_peak_src(src) or _is_midline_source(src):
                        self._sync_peak_to_db(pid, new_peak * 100)
                except Exception:
                    if (src or "").startswith("brain_") or _is_midline_source(src):
                        self._sync_peak_to_db(pid, new_peak * 100)

            reason: Optional[str] = None
            trigger_price = price

            # ────────────────────────────────────────────────────────────────
            # AI / 中线：硬 SL/TP；探索/预测另有 trend/soft；中线亦启用 ai-trail-tp
            # ────────────────────────────────────────────────────────────────
            src = pos.get('source') or ''
            if _is_ai_hard_sltp_source(src):
                in_tp_grace = False
                age_s = 0.0
                open_time = pos.get("open_time")
                if open_time:
                    if isinstance(open_time, _dt.datetime):
                        age_s = (utc_now_naive() - open_time).total_seconds()
                        in_tp_grace = age_s < _AI_TP_GRACE_MIN * 60

                # BRAIN 美元熔断：先于硬 SL，避免 2.5% 地板打满必亏 >100U（1000×5）
                try:
                    from app.services.brain_config import is_brain_source as _brain_usd_src
                    _is_brain_usd = _brain_usd_src(src)
                except Exception:
                    _is_brain_usd = (src or "").startswith("brain_")
                u_pnl = 0.0
                try:
                    lev = float(pos.get("leverage") or 5) or 5.0
                    margin = float(pos.get("margin") or 0)
                    if margin <= 0:
                        qty = float(pos.get("quantity") or 0)
                        margin = abs(qty * entry_price) / lev if lev > 0 else 0.0
                    u_pnl = margin * lev * pnl_pct
                except (TypeError, ValueError):
                    u_pnl = 0.0
                if _uses_structure_swing(src):
                    from app.services.bull_swing_policy import (
                        loss_still_red_reason,
                        structure_loss_cap_reason,
                    )
                    cap_reason = structure_loss_cap_reason(u_pnl)
                    if cap_reason:
                        self._sync_peak_to_db(pid, new_peak * 100)
                        logger.info(
                            f"[structure loss cap] pid={pid} {symbol} {side} "
                            f"reason={cap_reason} price={price:.6f} "
                            f"pnl_pct={pnl_pct * 100:.2f}%"
                        )
                        self._cooldown[pid] = now + self._cooldown_seconds
                        self._peak_pnl_map.pop(pid, None)
                        self._do_close(pid, symbol, side, cap_reason, price, now)
                        continue
                    if u_pnl < 0 and age_s >= 2 * 3600:
                        yin_reason = self._check_losing_yin_stop(
                            pid, symbol, side, u_pnl, age_s, now,
                        )
                        if yin_reason:
                            self._sync_peak_to_db(pid, new_peak * 100)
                            logger.info(
                                f"[loss 15m stop] pid={pid} {symbol} {side} "
                                f"reason={yin_reason} price={price:.6f} "
                                f"pnl_usd={u_pnl:.1f} age_h={age_s / 3600:.2f}"
                            )
                            self._cooldown[pid] = now + self._cooldown_seconds
                            self._peak_pnl_map.pop(pid, None)
                            self._yin_stop_cache.pop(pid, None)
                            self._do_close(pid, symbol, side, yin_reason, price, now)
                            continue
                    red_reason = loss_still_red_reason(u_pnl, age_s)
                    if red_reason:
                        self._sync_peak_to_db(pid, new_peak * 100)
                        logger.info(
                            f"[loss 8h] pid={pid} {symbol} {side} "
                            f"reason={red_reason} price={price:.6f} "
                            f"pnl_usd={u_pnl:.1f} age_h={age_s / 3600:.2f}"
                        )
                        self._cooldown[pid] = now + self._cooldown_seconds
                        self._peak_pnl_map.pop(pid, None)
                        self._do_close(pid, symbol, side, red_reason, price, now)
                        continue
                    chase_reason = self._check_chase_stall(
                        pid, pos, symbol, side, age_s, now,
                    )
                    if chase_reason:
                        self._sync_peak_to_db(pid, new_peak * 100)
                        logger.info(
                            f"[chase stalled] pid={pid} {symbol} {side} "
                            f"reason={chase_reason} price={price:.6f} "
                            f"age_h={age_s / 3600:.2f} pnl_pct={pnl_pct * 100:.2f}%"
                        )
                        self._cooldown[pid] = now + self._cooldown_seconds
                        self._peak_pnl_map.pop(pid, None)
                        self._chase_cache.pop(pid, None)
                        self._do_close(pid, symbol, side, chase_reason, price, now)
                        continue
                    thesis_state, thesis_reason = self._check_thesis_invalid(
                        pid, pos, symbol, side, new_peak, now, age_s,
                    )
                    if thesis_state == "exit" and thesis_reason:
                        self._sync_peak_to_db(pid, new_peak * 100)
                        logger.info(
                            f"[thesis invalid] pid={pid} {symbol} {side} "
                            f"reason={thesis_reason} price={price:.6f} "
                            f"age_h={age_s / 3600:.2f} "
                            f"peak={new_peak * 100:.2f}% pnl_pct={pnl_pct * 100:.2f}%"
                        )
                        self._cooldown[pid] = now + self._cooldown_seconds
                        self._peak_pnl_map.pop(pid, None)
                        self._thesis_cache.pop(pid, None)
                        self._do_close(pid, symbol, side, thesis_reason, price, now)
                        continue
                if _is_brain_usd and not _skip_hard_stop(src, side):
                    from app.services.brain_config import BRAIN_ADVERSE_5M_MIN_LOSS_USD
                    from app.services.brain_trail_exit import check_brain_max_loss_usd
                    # 结构持仓不因 5m 噪音早撤；牛市自动多单不再走美元熔断 / 硬 SL
                    if (
                        not _uses_structure_swing(src)
                        and u_pnl <= -abs(float(BRAIN_ADVERSE_5M_MIN_LOSS_USD))
                    ):
                        pb_raw = pos.get("entry_signal_type") or ""
                        playbook = str(pb_raw).replace("brain_", "").replace("BRAIN_", "")
                        adv_br = self._check_brain_5m_adverse_exit(
                            pid, symbol, side, u_pnl, now, playbook=playbook,
                        )
                        if adv_br:
                            self._sync_peak_to_db(pid, new_peak * 100)
                            logger.info(
                                f"[BRAIN 5m_adverse] pid={pid} {symbol} {side} "
                                f"reason={adv_br} price={price:.6f}"
                            )
                            self._cooldown[pid] = now + self._cooldown_seconds
                            self._peak_pnl_map.pop(pid, None)
                            self._trend_exit_cache.pop(pid, None)
                            self._do_close(pid, symbol, side, adv_br, price, now)
                            continue
                    usd_br = check_brain_max_loss_usd(u_pnl)
                    if usd_br:
                        self._sync_peak_to_db(pid, new_peak * 100)
                        logger.info(
                            f"[BRAIN max_loss] pid={pid} {symbol} {side} "
                            f"reason={usd_br} price={price:.6f} pnl_pct={pnl_pct * 100:.2f}%"
                        )
                        self._cooldown[pid] = now + self._cooldown_seconds
                        self._peak_pnl_map.pop(pid, None)
                        self._do_close(pid, symbol, side, usd_br, price, now)
                        continue
                elif _uses_structure_swing(src) and not _skip_hard_stop(src, side):
                    from app.services.midline_swing_config import check_midline_max_loss_usd
                    usd_br = check_midline_max_loss_usd(u_pnl)
                    if usd_br:
                        self._sync_peak_to_db(pid, new_peak * 100)
                        logger.info(
                            f"[midline max_loss] pid={pid} {symbol} {side} "
                            f"reason={usd_br} price={price:.6f} pnl_pct={pnl_pct * 100:.2f}%"
                        )
                        self._cooldown[pid] = now + self._cooldown_seconds
                        self._peak_pnl_map.pop(pid, None)
                        self._do_close(pid, symbol, side, usd_br, price, now)
                        continue

                # 结构 / 牛市自动多单：不走硬 SL/TP；盈利靠 1h 冲高回落
                trig_sl = None if _skip_hard_stop(src, side) else sl
                trig_tp = None if (_uses_structure_swing(src) or _skip_hard_stop(src, side)) else tp
                trig = self._check_trigger(side, price, trig_sl, trig_tp)
                if trig:
                    reason, trigger_price = trig
                    if reason == "take_profit" and in_tp_grace:
                        logger.info(
                            f"[AI硬SL/TP] pid={pid} {symbol} TP 保护期内跳过 "
                            f"({age_s:.0f}s < {_AI_TP_GRACE_MIN}min) "
                            f"price={price:.6f} TP={tp} entry={entry_price:.6f}"
                        )
                        continue
                    logger.info(
                        f"[AI硬SL/TP] pid={pid} {symbol} {side} source={src} "
                        f"reason={reason} price={price:.6f} SL={sl} TP={tp}"
                    )
                    self._cooldown[pid] = now + self._cooldown_seconds
                    self._peak_pnl_map.pop(pid, None)
                    self._do_close(pid, symbol, side, reason, trigger_price, now)
                    continue

                # BRAIN / 破位：结构点优先；错过高低点或浮盈回吐则锁利，不扛到硬 SL
                if _uses_structure_swing(src):
                    struct_br = self._maybe_structure_swing_close(
                        pos, symbol, side, price, new_peak, age_s,
                        pnl_pct=pnl_pct, market_bias=market_bias,
                        leverage=pos.get("leverage"),
                    )
                    if struct_br:
                        self._sync_peak_to_db(pid, new_peak * 100)
                        logger.info(
                            f"[structure swing] pid={pid} {symbol} {side} "
                            f"reason={struct_br} price={price:.6f} peak={new_peak * 100:.2f}%"
                        )
                        self._cooldown[pid] = now + self._cooldown_seconds
                        self._peak_pnl_map.pop(pid, None)
                        self._do_close(pid, symbol, side, struct_br, price, now)
                    continue

                if not _is_midline_source(src) and not _skip_hard_stop(src, side):
                    trend_sl = self._check_ai_trend_exit(
                        pid,
                        symbol,
                        side,
                        pnl_pct,
                        age_s,
                        now,
                    )
                    if trend_sl:
                        self._sync_peak_to_db(pid, new_peak * 100)
                        logger.info(
                            f"[AI trend-sl] pid={pid} {symbol} {side} source={src} "
                            f"reason={trend_sl} price={price:.6f} peak={new_peak * 100:.2f}%"
                        )
                        self._cooldown[pid] = now + self._cooldown_seconds
                        self._peak_pnl_map.pop(pid, None)
                        self._trend_exit_cache.pop(pid, None)
                        self._do_close(pid, symbol, side, trend_sl, price, now)
                        continue

                    soft_sl = _check_ai_soft_stop(
                        pnl_pct,
                        new_peak,
                        age_s,
                        int(pos.get("leverage") or 1),
                        source=src,
                    )
                    if soft_sl:
                        self._sync_peak_to_db(pid, new_peak * 100)
                        logger.info(
                            f"[AI soft-sl] pid={pid} {symbol} {side} source={src} "
                            f"reason={soft_sl} price={price:.6f} peak={new_peak * 100:.2f}%"
                        )
                        self._cooldown[pid] = now + self._cooldown_seconds
                        self._peak_pnl_map.pop(pid, None)
                        self._do_close(pid, symbol, side, soft_sl, price, now)
                        continue

                # ai-trail-tp：探索/预测
                trail_ai = _check_ai_trail_tp(
                    pnl_pct,
                    new_peak,
                    int(pos.get("leverage") or 1),
                )
                if trail_ai:
                    self._sync_peak_to_db(pid, new_peak * 100)
                    logger.info(
                        f"[AI trail-tp] pid={pid} {symbol} {side} source={src} "
                        f"reason={trail_ai} price={price:.6f} peak={new_peak * 100:.2f}%"
                    )
                    self._cooldown[pid] = now + self._cooldown_seconds
                    self._peak_pnl_map.pop(pid, None)
                    self._do_close(pid, symbol, side, trail_ai, price, now)
                continue

            # 1. 新规则（受 disable_sl_tp_hold 控制）
            if not disable_rules:
                # 入场保护期：开仓 ENTRY_GRACE_MIN 分钟内 early-sl/breakeven 不触发
                open_time = pos.get("open_time")
                in_grace = False
                if open_time:
                    if isinstance(open_time, _dt.datetime):
                        age_s = (utc_now_naive() - open_time).total_seconds()
                        in_grace = age_s < ENTRY_GRACE_MIN * 60

                pullback_thresh = _dynamic_trail_pullback(new_peak)
                if (new_peak - pnl_pct) >= pullback_thresh:
                    current_drawdown = (new_peak - pnl_pct) * 100
                    reason = (
                        f"移动止盈(峰值价格收益{new_peak*100:.2f}% "
                        f"回撤{current_drawdown:.2f}%, trail-tp)"
                    )
                    # 同步 peak 到 DB，方便复盘分析
                    self._sync_peak_to_db(pid, new_peak * 100)
                elif not in_grace and new_peak >= BREAKEVEN_AFTER_PEAK_PCT and pnl_pct <= BREAKEVEN_SL_PCT:
                    reason = "breakeven-sl"
                elif not in_grace and pnl_pct <= -EARLY_SL_PCT:
                    reason = "early-sl"

            # 2. 原硬 SL/TP（兜底，永远生效）
            if not reason:
                trig = self._check_trigger(side, price, sl, tp)
                if trig:
                    reason, trigger_price = trig

            if not reason:
                continue

            logger.warning(
                f"[SL/TP Monitor] 触发平仓 pid={pid} {symbol} {side} "
                f"reason={reason} price={price:.6f} pnl={pnl_pct*100:+.2f}% "
                f"peak={new_peak*100:+.2f}% SL={sl} TP={tp}"
            )
            self._cooldown[pid] = now + self._cooldown_seconds
            self._peak_pnl_map.pop(pid, None)
            self._do_close(pid, symbol, side, reason, trigger_price, now)

    def _check_brain_5m_adverse_exit(
        self,
        pid: int,
        symbol: str,
        side: str,
        unrealized_usd: float,
        now: float,
        playbook: str = "",
    ) -> Optional[str]:
        """BRAIN：浮亏≥40U 后看 5m 持续逆势；A1 豁免；无反转则早撤。"""
        from app.services.brain_config import (
            BRAIN_ADVERSE_5M_BARS,
            BRAIN_ADVERSE_5M_CACHE_TTL_S,
            BRAIN_ADVERSE_5M_SKIP_PLAYBOOKS,
        )
        from app.services.brain_trail_exit import check_brain_5m_adverse

        pb = (playbook or "").strip().upper().replace("BRAIN_", "")
        if pb in BRAIN_ADVERSE_5M_SKIP_PLAYBOOKS:
            return None

        cached = self._trend_exit_cache.get(pid)
        # 仅复用「已判定应平」；None 不缓存拦截，避免逆势刚成形时被 20s 空缓存挡住
        if cached and cached[1] and (now - cached[0]) < float(BRAIN_ADVERSE_5M_CACHE_TTL_S):
            return cached[1]

        rows = self._fetch_5m_klines(symbol, int(BRAIN_ADVERSE_5M_BARS))
        if not rows:
            self._trend_exit_cache[pid] = (now, None)
            return None
        s5 = self._summarize_against_klines(rows, side)
        reason = check_brain_5m_adverse(
            unrealized_usd,
            trail_against=s5["trail_against"],
            against=s5["against"],
            favor=s5["for"],
            total=s5["total"],
            playbook=pb,
        )
        self._trend_exit_cache[pid] = (now, reason)
        return reason

    def _fetch_5m_klines(self, symbol: str, limit: int = 5) -> list:
        """优先 DataHub 5m；失败回退 DB kline_data。"""
        rows = None
        try:
            from app.services.binance_data_hub import get_global_data_hub

            hub = get_global_data_hub()
            if hub is not None:
                rows = hub.get_klines_sync(
                    symbol, interval="5m", limit=limit, allow_rest_fallback=False,
                )
        except Exception as e:
            logger.debug(f"[BRAIN 5m] DataHub kline fail {symbol}: {e}")
        if rows:
            return list(rows)
        try:
            from app.utils.futures_symbol import futures_symbol_kline_keys

            keys = futures_symbol_kline_keys(symbol)
            conn = pymysql.connect(**_db_cfg())
            try:
                with conn.cursor() as c:
                    placeholders = ",".join(["%s"] * len(keys))
                    c.execute(
                        f"""
                        SELECT open_price, high_price, low_price, close_price, volume
                        FROM kline_data
                        WHERE symbol IN ({placeholders})
                          AND timeframe='5m'
                          AND exchange='binance_futures'
                        ORDER BY `timestamp` DESC
                        LIMIT %s
                        """,
                        tuple(keys) + (int(limit),),
                    )
                    db_rows = c.fetchall() or []
            finally:
                conn.close()
            # DB 是新→旧，summarize 需要旧→新
            return list(reversed(db_rows))
        except Exception as e:
            logger.debug(f"[BRAIN 5m] DB kline fail {symbol}: {e}")
            return []

    def _check_thesis_invalid(
        self,
        pid: int,
        pos: Dict[str, Any],
        symbol: str,
        side: str,
        peak_pct: float,
        now: float,
        age_s: float = 0.0,
    ) -> Tuple[str, Optional[str]]:
        from app.services.structure_swing_exit import THESIS_INVALID_MIN_HOLD_HOURS

        if float(age_s or 0) + 1e-9 < THESIS_INVALID_MIN_HOLD_HOURS * 3600.0:
            return "hold", None
        cached = self._thesis_cache.get(pid)
        if cached and (now - cached[0]) < 20.0:
            return cached[1], cached[2]
        try:
            from app.services.structure_swing_exit import (
                load_15m_rows,
                load_1h_rows,
                playbook_name,
                playbook_row_from_position,
                thesis_invalid_decision,
            )

            row = playbook_row_from_position(pos)
            name = playbook_name(row, str(pos.get("entry_signal_type") or ""))
            state, reason = thesis_invalid_decision(
                name,
                side,
                peak_pct,
                rows_1h=load_1h_rows(symbol),
                rows_15m=load_15m_rows(symbol),
                age_s=age_s,
            )
        except Exception as e:
            logger.debug(f"[thesis invalid] {symbol} 判定失败: {e}")
            state, reason = "unknown", None
        self._thesis_cache[pid] = (now, state, reason)
        return state, reason

    def _check_chase_stall(
        self,
        pid: int,
        pos: Dict[str, Any],
        symbol: str,
        side: str,
        age_s: float,
        now: float,
    ) -> Optional[str]:
        from app.services.structure_swing_exit import CHASE_STALL_MIN_HOURS

        if float(age_s or 0) + 1e-9 < CHASE_STALL_MIN_HOURS * 3600.0:
            return None
        cached = self._chase_cache.get(pid)
        if cached and (now - cached[0]) < 20.0:
            return cached[1]
        try:
            from app.services.structure_swing_exit import (
                chase_stall_reason,
                load_15m_rows,
                playbook_name,
                playbook_row_from_position,
            )

            row = playbook_row_from_position(pos)
            name = playbook_name(row, str(pos.get("entry_signal_type") or ""))
            reason = chase_stall_reason(
                name, side, load_15m_rows(symbol), age_s=age_s,
            )
        except Exception as e:
            logger.debug(f"[chase stalled] {symbol} 判定失败: {e}")
            reason = None
        self._chase_cache[pid] = (now, reason)
        return reason

    def _check_losing_yin_stop(
        self,
        pid: int,
        symbol: str,
        side: str,
        unrealized_usd: float,
        age_s: float,
        now: float,
    ) -> Optional[str]:
        cached = self._yin_stop_cache.get(pid)
        if cached and (now - cached[0]) < 20.0:
            return cached[1]
        try:
            from app.services.bull_swing_policy import losing_long_candle_stop_reason
            from app.services.structure_swing_exit import load_15m_rows

            rows_15m = load_15m_rows(symbol) if age_s >= 2 * 3600 else []
            reason = losing_long_candle_stop_reason(
                side, unrealized_usd, age_s, rows_15m, None, symbol=symbol,
            )
        except Exception as e:
            logger.debug(f"[loss yin stop] {symbol} 判定失败: {e}")
            reason = None
        self._yin_stop_cache[pid] = (now, reason)
        return reason

    def _check_ai_trend_exit(
        self,
        pid: int,
        symbol: str,
        side: str,
        pnl_pct: float,
        age_s: float,
        now: float,
    ) -> Optional[str]:
        """Exit losing AI positions when short-cycle price action invalidates the side."""
        cached = self._trend_exit_cache.get(pid)
        if cached and (now - cached[0]) < _AI_TREND_SL_CACHE_TTL_S:
            return cached[1]

        age_min = age_s / 60.0
        if age_min < _AI_TREND_SL_MIN_AGE_MIN or pnl_pct >= 0:
            self._trend_exit_cache[pid] = (now, None)
            return None

        try:
            from app.services.binance_data_hub import get_global_data_hub

            hub = get_global_data_hub()
            if hub is None:
                self._trend_exit_cache[pid] = (now, None)
                return None
            rows_5m = hub.get_klines_sync(
                symbol, interval="5m", limit=5, allow_rest_fallback=False,
            )
            rows_15m = hub.get_klines_sync(
                symbol, interval="15m", limit=4, allow_rest_fallback=False,
            )
        except Exception as e:
            logger.debug(f"[AI trend-sl] {symbol} kline fetch failed: {e}")
            self._trend_exit_cache[pid] = (now, None)
            return None

        s5 = self._summarize_against_klines(rows_5m, side)
        s15 = self._summarize_against_klines(rows_15m, side)
        reason = None

        if pnl_pct <= _AI_TREND_SL_FAST_LOSS_PCT and (
            s5["trail_against"] >= 3
            or (s5["against"] >= 4 and s5["against"] > s5["for"])
        ):
            reason = (
                f"AI trend-sl(5m_invalid, pnl_price={pnl_pct * 100:.2f}%, "
                f"5m_against={s5['against']}/{s5['total']}, "
                f"5m_trail={s5['trail_against']}, age={age_min:.0f}m)"
            )
        elif pnl_pct <= _AI_TREND_SL_CONFIRM_LOSS_PCT and (
            s15["trail_against"] >= 2
            or (s15["against"] >= 3 and s15["against"] > s15["for"])
        ):
            reason = (
                f"AI trend-sl(15m_invalid, pnl_price={pnl_pct * 100:.2f}%, "
                f"15m_against={s15['against']}/{s15['total']}, "
                f"15m_trail={s15['trail_against']}, age={age_min:.0f}m)"
            )

        self._trend_exit_cache[pid] = (now, reason)
        return reason

    @staticmethod
    def _summarize_against_klines(rows: list, side: str) -> Dict[str, int]:
        side_u = (side or "").upper()
        total = 0
        against = 0
        favor = 0
        trail_against = 0
        for row in rows or []:
            try:
                open_px = float(row.get("open") or row.get("open_price") or 0)
                close_px = float(row.get("close") or row.get("close_price") or 0)
            except Exception:
                continue
            if open_px <= 0 or close_px <= 0:
                continue
            total += 1
            is_against = close_px < open_px if side_u == "LONG" else close_px > open_px
            if is_against:
                against += 1
            else:
                favor += 1

        for row in reversed(rows or []):
            try:
                open_px = float(row.get("open") or row.get("open_price") or 0)
                close_px = float(row.get("close") or row.get("close_price") or 0)
            except Exception:
                break
            if open_px <= 0 or close_px <= 0:
                break
            is_against = close_px < open_px if side_u == "LONG" else close_px > open_px
            if not is_against:
                break
            trail_against += 1

        return {
            "total": total,
            "against": against,
            "for": favor,
            "trail_against": trail_against,
        }

    def _is_disable_sl_tp_hold(self) -> bool:
        """读 system_settings.disable_sl_tp_hold，10s 缓存避免每秒查 DB"""
        now = time.time()
        ts, val = self._disable_cache
        if (now - ts) < self._disable_cache_ttl:
            return val
        try:
            from app.services.system_settings_loader import get_disable_sl_tp_hold
            val = get_disable_sl_tp_hold()
        except Exception:
            val = False
        self._disable_cache = (now, val)
        return val

    def _sync_peak_to_db(self, pid: int, peak_pct: float) -> None:
        """将峰值价格收益率同步到 futures_positions.max_profit_pct（DB 字段为价格%）。

        仅在 peak_pct > 当前 DB 记录时更新，避免旧值覆盖新值。
        使用独立短连接，异常不抛出。
        """
        try:
            conn = pymysql.connect(**_db_cfg())
            try:
                with conn.cursor() as c:
                    c.execute(
                        "UPDATE futures_positions "
                        "SET max_profit_pct = GREATEST(COALESCE(max_profit_pct, 0), %s) "
                        "WHERE id=%s AND status='open'",
                        (peak_pct, pid),
                    )
                    conn.commit()
            finally:
                conn.close()
        except Exception:
            pass  # 峰值同步非关键路径，静默失败

    def _do_close(self, pid: int, symbol: str, side: str, reason: str,
                  trigger_price: float, now: float) -> None:
        """直接调用模拟盘平仓引擎，避免后台监控 HTTP 反打 FastAPI 自己。"""
        try:
            from decimal import Decimal
            from app.api.futures_api import _get_engine

            data = _get_engine().close_position(
                position_id=pid,
                close_quantity=None,
                reason=reason,
                close_price=Decimal(str(trigger_price)) if trigger_price else None,
            )
        except Exception as e:
            logger.exception(f"[SL/TP Monitor] 平仓调用异常 pid={pid}: {e}")
            self._cooldown[pid] = now + max(self._cooldown_seconds, 60.0)
            return

        if not data.get("success"):
            self._cooldown[pid] = now + max(self._cooldown_seconds, 60.0)
            logger.error(
                f"[SL/TP Monitor] 平仓失败 pid={pid}: "
                f"{data.get('message') or data.get('error') or data}"
            )
            return

        inner = data.get("data") or data
        if inner.get("already_closed") or data.get("already_closed"):
            logger.info(f"[SL/TP Monitor] pid={pid} 已在别处平仓，跳过")
        else:
            logger.info(
                f"[SL/TP Monitor] 平仓成功 pid={pid} {symbol} {side} "
                f"realized_pnl={inner.get('realized_pnl')} "
                f"pnl_pct={inner.get('pnl_pct')} "
                f"exit_price={inner.get('exit_price') or inner.get('close_price')}"
            )
            if str(reason or "").startswith("thesis_invalid"):
                try:
                    from app.services.spot_paper_mirror import close_spot_mirror_for_futures
                    close_spot_mirror_for_futures(pid, reason)
                except Exception as spot_ex:
                    logger.warning(f"[SL/TP Monitor] 现货镜像随 thesis 平仓失败 pid={pid}: {spot_ex}")

    def _maybe_structure_swing_close(
        self,
        pos: Dict[str, Any],
        symbol: str,
        side: str,
        price: float,
        peak_pct: float,
        age_s: float,
        pnl_pct: float = 0.0,
        market_bias: str = "FLAT",
        leverage: Optional[float] = None,
    ) -> Optional[str]:
        from app.services.structure_swing_exit import (
            check_structure_swing_exit,
            load_15m_rows,
            load_1h_rows,
            playbook_row_from_position,
        )
        rows = load_15m_rows(symbol)
        rows_1h = load_1h_rows(symbol)
        try:
            return check_structure_swing_exit(
                side,
                rows,
                peak_pct=peak_pct,
                age_s=age_s,
                ref_price=price,
                playbook_row=playbook_row_from_position(pos),
                pnl_pct=pnl_pct,
                market_bias=market_bias,
                rows_1h=rows_1h,
                leverage=leverage,
            )
        except Exception as e:
            logger.debug(f"[structure swing] {symbol} 判定失败: {e}")
            return None

    def _extend_brain_planned_close(self, pid: int, minutes: int, reason: str) -> None:
        new_deadline = utc_now_naive() + _dt.timedelta(minutes=int(minutes))
        try:
            conn = pymysql.connect(**_db_cfg())
            try:
                with conn.cursor() as c:
                    c.execute(
                        """
                        UPDATE futures_positions
                        SET planned_close_time=%s, updated_at=UTC_TIMESTAMP()
                        WHERE id=%s AND status='open'
                        """,
                        (new_deadline, int(pid)),
                    )
                conn.commit()
            finally:
                conn.close()
            logger.info(
                f"[SL/TP Monitor] BRAIN planned recheck hold pid={pid} "
                f"extend={minutes}m reason={reason}"
            )
        except Exception as e:
            logger.warning(f"[SL/TP Monitor] BRAIN extend planned close failed pid={pid}: {e}")

    def _brain_planned_close_recheck(self, pos: Dict[str, Any], price: float) -> Optional[str]:
        """At planned expiry: extend if still working; else normal expiry.

        v4.5.19: D1 / regime flip / fetch error no longer force-close.
        Safety net remains hard SL/TP, trail, 5m adverse, and -80U.
        """
        pid = int(pos["id"])
        side = str(pos.get("position_side") or "").upper()
        entry_price = float(pos.get("entry_price") or 0)
        if side not in ("LONG", "SHORT") or entry_price <= 0 or price <= 0:
            return "brain_planned_recheck:bad_position"
        pnl_pct = ((price - entry_price) / entry_price) if side == "LONG" else ((entry_price - price) / entry_price)

        db_peak = 0.0
        try:
            raw_peak = pos.get("max_profit_pct")
            if raw_peak is not None:
                db_peak = max(0.0, float(raw_peak) / 100.0)
        except (TypeError, ValueError):
            db_peak = 0.0
        peak_now = max(self._peak_pnl_map.get(pid, 0.0), db_peak, pnl_pct)

        market_bias = "FLAT"
        try:
            from app.services.brain_market_analyzer import cached_big4_bias
            market_bias = cached_big4_bias()
        except Exception:
            pass

        from app.services.midline_hold_exit import (
            MIDLINE_HOLD_EXTEND_HOURS,
            midline_expiry_should_extend,
        )
        if midline_expiry_should_extend(
            pnl_pct, peak_now, side=side, market_bias=market_bias,
        ):
            self._extend_brain_planned_close(
                pid,
                int(MIDLINE_HOLD_EXTEND_HOURS * 60),
                f"brain_planned_recheck_hold pnl={pnl_pct * 100:.2f}% peak={peak_now * 100:.2f}%",
            )
            return None
        return "planned_close_time_expired"

    def _fetch_open_positions(self) -> List[Dict[str, Any]]:
        sql = (
            "SELECT id, symbol, position_side, entry_price, leverage, margin, quantity, "
            "       stop_loss_price, take_profit_price, liquidation_price, "
            "       source, open_time, planned_close_time, max_profit_pct, "
            "       entry_signal_type, signal_components "
            "FROM futures_positions "
            "WHERE status='open' "
            "  AND (source LIKE %s) "
            "  AND ("
            "    stop_loss_price IS NOT NULL OR take_profit_price IS NOT NULL "
            "    OR source LIKE 'brain%%' OR source LIKE '%%midline%%' "
            "    OR source LIKE 'deepseek%%' OR source LIKE 'gpt%%' "
            "    OR source LIKE 'gemini%%'"
            "  ) "
            "LIMIT 500"
        )
        try:
            conn = pymysql.connect(**_db_cfg())
            try:
                with conn.cursor() as c:
                    c.execute(sql, (self.source_filter,))
                    rows = c.fetchall() or []
            finally:
                conn.close()
        except Exception as e:
            logger.error(f"[SL/TP Monitor] 查询持仓失败: {e}")
            return []

        out: List[Dict[str, Any]] = []
        for r in rows:
            r["stop_loss_price"]   = float(r["stop_loss_price"])   if r.get("stop_loss_price")   is not None else None
            r["take_profit_price"] = float(r["take_profit_price"]) if r.get("take_profit_price") is not None else None
            r["liquidation_price"] = float(r["liquidation_price"]) if r.get("liquidation_price") is not None else None
            out.append(r)
        return out

    def _get_live_price(self, ws, symbol: str) -> Optional[float]:
        # 1. 首选 DataHub 进程内缓存 / WS / 受限 REST，避免 HTTP 反打 FastAPI 自己。
        try:
            from app.services.binance_data_hub import get_global_data_hub
            hub = get_global_data_hub()
            if hub is not None:
                p = hub.get_trade_price_sync(
                    symbol,
                    max_age_seconds=self.price_max_age,
                    allow_rest_fallback=True,
                    allow_db_fallback=False,
                )
                if p is not None and p > 0:
                    return float(p)
        except Exception as e:
            logger.debug(f"[SL/TP Monitor] DataHub 取价失败 {symbol}: {e}")

        # 2. 兼容旧 WS price 服务（如果进程内仍有启动）。
        if ws is not None:
            try:
                p = ws.get_price(symbol, max_age_seconds=self.price_max_age)
                if p is not None and p > 0:
                    return float(p)
            except Exception:
                pass

        # 3. 最后回退 DB 5m K 线，保证后台循环不依赖本机 HTTP 服务。
        try:
            from app.utils.futures_symbol import futures_symbol_kline_keys

            keys = futures_symbol_kline_keys(symbol)
            conn = pymysql.connect(**_db_cfg())
            try:
                with conn.cursor() as c:
                    placeholders = ",".join(["%s"] * len(keys))
                    c.execute(
                        f"""
                        SELECT close_price
                        FROM kline_data
                        WHERE symbol IN ({placeholders})
                          AND timeframe='5m'
                          AND exchange='binance_futures'
                        ORDER BY `timestamp` DESC
                        LIMIT 1
                        """,
                        tuple(keys),
                    )
                    row = c.fetchone()
                    if row and row.get("close_price"):
                        price = float(row["close_price"])
                        if price > 0:
                            return price
            finally:
                conn.close()
        except Exception as e:
            logger.debug(f"[SL/TP Monitor] DB 价格回退失败 {symbol}: {e}")
        return None

    @staticmethod
    def _check_trigger(
        side: str,
        price: float,
        sl: Optional[float],
        tp: Optional[float],
    ) -> Optional[tuple]:
        side = (side or "").upper()
        if side == "LONG":
            if sl is not None and price <= sl:
                return ("stop_loss", sl)
            if tp is not None and price >= tp:
                return ("take_profit", tp)
        elif side == "SHORT":
            if sl is not None and price >= sl:
                return ("stop_loss", sl)
            if tp is not None and price <= tp:
                return ("take_profit", tp)
        return None


_monitor_instance: Optional[PositionSLTPMonitor] = None


def init_sl_tp_monitor(engine=None, **kwargs) -> PositionSLTPMonitor:
    global _monitor_instance
    if _monitor_instance is None:
        _monitor_instance = PositionSLTPMonitor(engine, **kwargs)
    return _monitor_instance


def get_sl_tp_monitor() -> Optional[PositionSLTPMonitor]:
    return _monitor_instance
