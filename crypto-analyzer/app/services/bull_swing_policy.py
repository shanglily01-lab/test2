"""Auto-open policy — long and short playbooks both trade.

Market bull/bear bias does not veto a playbook. Does not write allow_long /
allow_short (INV-04). The user direction switches still apply. Watchlist stays
user-manual. Existing positions are not force-closed.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional, Sequence, Tuple

BULL_LONG_ONLY_REASON = "bull_long_only_blocks_short"
BULL_A1_ONLY_PREFIX = "bull_a1_only"
# 大脑 + 破位合计。同一币只留 1 槽，两路合计最多 60 笔。
# 亏损：满 2 小时看已收盘 15m 连续 3 根反向；满 8 小时仍亏就平。-200U 只封急跌。
STRUCTURE_BOOK_CAP = 60
STRUCTURE_SYMBOL_CAP = 1
STRUCTURE_MAX_LOSS_USD = 200.0
LOSS_5M_MIN_HOURS = 2.0
# 趋势还在的小亏损不在 4 小时被时间砍掉。方向已经错的，1 小时进场理由失效先走。
LOSS_STILL_RED_HOURS = 8.0
LOSS_YIN_STREAK = 3

_AUTO_EXACT = frozenset({
    "brain_swing",
    "brain_long",
    "brain_short",
    "midline_long",
    "midline_short",
    "deepseek_explore",
    "deepseek_predict",
    "gpt_explore",
    "gpt_predict",
})
_AUTO_PREFIXES = (
    "brain_",
    "midline_",
    "deepseek_",
    "gpt_",
    "gemini_",
)


def _src(source: str) -> str:
    return (source or "").strip().lower()


def is_watchlist_source(source: str) -> bool:
    src = _src(source)
    if src == "manual_watchlist":
        return True
    try:
        from app.services.watchlist_config import is_watchlist_source as _wl
        return _wl(src)
    except Exception:
        return False


def is_auto_strategy_source(source: str) -> bool:
    src = _src(source)
    if not src or is_watchlist_source(src):
        return False
    if src in _AUTO_EXACT:
        return True
    return src.startswith(_AUTO_PREFIXES)


def is_structure_auto_source(source: str) -> bool:
    src = _src(source)
    if src.startswith("brain_") or src.startswith("midline_"):
        return True
    try:
        from app.services.brain_config import is_brain_source
        if is_brain_source(src):
            return True
    except Exception:
        pass
    try:
        from app.services.midline_swing_config import is_midline_source
        if is_midline_source(src):
            return True
    except Exception:
        pass
    return False


def auto_short_blocked(source: str, side: str) -> Tuple[bool, str]:
    """Market direction no longer blocks auto shorts. User allow_short still does."""
    return False, ""


def bull_open_playbook_ok(playbook: str, side: str) -> Tuple[bool, str]:
    """Tradeable long and short playbooks may open. Flat and unknown labels do not."""
    from app.services.brain_config import PLAYBOOK_SIDE, TRADEABLE_PLAYBOOKS

    side_u = str(side or "").upper()
    pb = str(playbook or "").strip().upper()
    if side_u not in ("LONG", "SHORT"):
        return False, "direction_flat"
    if not pb:
        return True, ""
    if pb not in TRADEABLE_PLAYBOOKS:
        return False, f"playbook_not_open:{pb}"
    expected = PLAYBOOK_SIDE.get(pb)
    if expected and expected != side_u:
        return False, f"playbook_side_mismatch:{pb}"
    return True, ""


def auto_open_allowed(
    source: str,
    side: str,
    playbook: str = "",
) -> Tuple[bool, str]:
    """Brain opens B3/C1 shorts. Midline opens C3 longs. Other autos are unchanged."""
    side_u = str(side or "").upper()
    if side_u not in ("LONG", "SHORT"):
        return False, "direction_flat"
    pb = str(playbook or "").strip().upper()
    src = _src(source)
    if src.startswith("brain_"):
        from app.services.brain_config import BRAIN_OPEN_PLAYBOOKS
        if pb not in BRAIN_OPEN_PLAYBOOKS:
            return False, f"playbook_not_brain:{pb}"
    elif src.startswith("midline_"):
        from app.services.brain_config import MIDLINE_OPEN_PLAYBOOKS
        if pb not in MIDLINE_OPEN_PLAYBOOKS:
            return False, f"playbook_not_midline:{pb}"
    if is_structure_auto_source(source):
        return bull_open_playbook_ok(playbook, side)
    return True, ""


def skip_hard_stop(source: str, side: str) -> bool:
    """Auto longs and shorts skip the tight price SL. Structure books still cut at STRUCTURE_MAX_LOSS_USD."""
    return is_auto_strategy_source(source) and str(side or "").upper() in ("LONG", "SHORT")


def structure_loss_cap_reason(unrealized_usd: float) -> Optional[str]:
    """Brain/breakout longs: cut once the margin loss reaches the cap."""
    try:
        pnl = float(unrealized_usd)
    except (TypeError, ValueError):
        return None
    cap = abs(float(STRUCTURE_MAX_LOSS_USD))
    if pnl <= -cap:
        return f"structure_loss_cap:{pnl:.0f}"
    return None


def _as_utc_naive(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            return value.astimezone(timezone.utc).replace(tzinfo=None)
        return value
    if isinstance(value, (int, float)):
        raw = float(value)
        if raw > 1e12:
            raw = raw / 1000.0
        return datetime.utcfromtimestamp(raw)
    return None


def _closed_against_flags(
    rows: Optional[Sequence[Any]],
    interval_s: int,
    now: datetime,
    side: str,
) -> list:
    """已收盘 K 线里，对持仓方向不利的一根为 True。未收盘的一根不算。

    做多看阴线（收盘 < 开盘）。做空看阳线（收盘 > 开盘）。
    """
    short = str(side or "").upper() == "SHORT"
    flags = []
    step = timedelta(seconds=int(interval_s))
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        try:
            open_px = row.get("open")
            if open_px is None:
                open_px = row.get("open_price")
            close_px = row.get("close")
            if close_px is None:
                close_px = row.get("close_price")
            open_px = float(open_px)
            close_px = float(close_px)
        except (TypeError, ValueError):
            continue
        if open_px <= 0 or close_px <= 0:
            continue
        opened = _as_utc_naive(row.get("open_time") or row.get("timestamp"))
        if opened is None or opened + step > now:
            continue
        flags.append(close_px > open_px if short else close_px < open_px)
    return flags


def _trailing_true(flags: Sequence[bool]) -> int:
    streak = 0
    for flag in reversed(list(flags)):
        if not flag:
            break
        streak += 1
    return streak


def loss_still_red_reason(unrealized_usd: float, age_s: float) -> Optional[str]:
    """亏损单持仓满 8 小时仍亏，直接平。盈利单不走。方向已错的不等这条。"""
    try:
        pnl = float(unrealized_usd)
        age_h = float(age_s) / 3600.0
    except (TypeError, ValueError):
        return None
    if pnl < 0 and age_h + 1e-9 >= LOSS_STILL_RED_HOURS:
        return f"loss_8h_still_red:{pnl:.0f}"
    return None


def losing_long_candle_stop_reason(
    side: str,
    unrealized_usd: float,
    age_s: float,
    rows_15m: Optional[Sequence[Any]] = None,
    rows_5m: Optional[Sequence[Any]] = None,
    now: Optional[datetime] = None,
    *,
    symbol: str = "",
) -> Optional[str]:
    """亏损单开仓满 2 小时：最近已收盘 15m 对持仓不利则平。

    加密货币要连续 3 根。美股 15 分钟颜色仍会来回翻，连续 3 根不容易凑上，
    最近 3 根里有 2 根反向即可。做多看阴线，做空看阳线。
    未收盘的一根不算。盈利单不走。5 分钟不再参与。
    """
    _ = rows_5m
    side_u = str(side or "").upper()
    if side_u not in ("LONG", "SHORT"):
        return None
    try:
        pnl = float(unrealized_usd)
        age_h = float(age_s) / 3600.0
    except (TypeError, ValueError):
        return None
    if pnl >= 0 or age_h + 1e-9 < LOSS_5M_MIN_HOURS:
        return None
    clock = now or datetime.utcnow()
    if clock.tzinfo is not None:
        clock = clock.astimezone(timezone.utc).replace(tzinfo=None)
    flags = _closed_against_flags(rows_15m, 15 * 60, clock, side_u)
    from app.services.securities_filter import is_us_equity
    if is_us_equity(symbol or ""):
        last = flags[-3:]
        hits = sum(1 for flag in last if flag)
        if len(last) >= 3 and hits >= 2:
            tag = "loss_2h_15m_us_against" if side_u == "SHORT" else "loss_2h_15m_us_yin"
            return f"{tag}:{hits}"
        return None
    tag = "loss_2h_15m_against" if side_u == "SHORT" else "loss_2h_15m_yin"
    n15 = _trailing_true(flags)
    if n15 >= LOSS_YIN_STREAK:
        return f"{tag}:{n15}"
    return None


def strip_fixed_exits(source: str, side: str) -> bool:
    return skip_hard_stop(source, side)
