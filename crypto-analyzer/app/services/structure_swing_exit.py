"""Structure swing hold: buy the low, sell the high (shorts reversed).

Preferred take-profit is a 1h pump-giveback of a high this position actually
reached. A swing high from before the pullback entry is not a sell, and time
alone never banks a small green. If a qualified peak is given back, lock the
remainder.

A small green is not a take-profit. The mid lock waits until the move has
reached 4%. Before that, the position leaves when its entry thesis is dead on
closed bars. That check waits 1 hour so the same bars that opened the trade
cannot close it a minute later. A steep but still-valid slope is not an exit.
A losing position can also leave after 2 hours of adverse 5m candles, or after
8 hours still red. Profit locks, the -200U crash cap, and liquidation do not wait.
"""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional, Tuple

from app.services.entry_timing import compute_structure_exit

STRUCTURE_MIN_AGE_MIN = 20
# 进场理由失效至少拿满 1 小时。刚用来开仓的已收盘 K 线不能马上把同一笔单判死。
# 满 1 小时后，方向和趋势已经不对就走，不等到 4 小时。
THESIS_INVALID_MIN_HOLD_HOURS = 1.0
# Do not bank 0.4–0.8% crumbs (≈20U on 1000U×5x) while losers still run to SL.
STRUCTURE_MIN_PEAK_PCT = 1.80
# 移动止盈：价格至少走出 5 个点才启动。5 倍杠杆下这是保证金 25%。
STRUCTURE_TRAIL_ACTIVATE_PCT = 5.00
STRUCTURE_TRAIL_ACTIVATE_ROI_PCT = 25.0
STRUCTURE_TRAIL_LEVERAGE = 5.0
STRUCTURE_TRAIL_PULLBACK_PCT = 0.55
STRUCTURE_TRAIL_MIN_KEEP_PCT = 0.80
STRUCTURE_BULL_TRAIL_ACTIVATE_PCT = 5.00
STRUCTURE_BULL_TRAIL_PULLBACK_PCT = 0.80
STRUCTURE_BULL_TRAIL_MIN_KEEP_PCT = 1.20
STRUCTURE_GIVEBACK_PEAK_PCT = 4.00
STRUCTURE_GIVEBACK_NOW_PCT = 0.15
# 4%–5%：从峰值回撤 1.80 个点才锁。2%–3% 的浮盈继续拿，等趋势自己走完。
# 已走出 5% 的仍走 trail，不走这条。
STRUCTURE_KEEP_PULLBACK_PCT = 1.80
# The 1h extreme only counts if this position's best price got this close to it.
# A1 buys 1.20%–8% under the prior high; that old high is not a missed sell.
STRUCTURE_OWN_EXTREME_SLACK_PCT = 1.50
# C1/C3/B2 enter at the break; "already off the low/high" is normal noise.
STRUCTURE_FOLLOW_PLAYBOOKS = frozenset({"C1", "C3", "B2"})
# 追高 C3、追空 C1。满 2 小时后最近 8 根已收盘 15m 横住就先平。
CHASE_STALL_MIN_HOURS = 2.0
CHASE_STALL_BARS = 8
CHASE_STALL_EXTEND_PCT = 0.20
CHASE_STALL_NET_PCT = 0.50
_CHASE_STALL_SIDES = {("C3", "LONG"), ("C1", "SHORT")}
_KLINE_LIMIT = 48
_KLINE_TTL_S = 20.0
_kline_cache: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}


def uses_structure_swing_hold(source: str) -> bool:
    src = (source or "").strip().lower()
    if not src:
        return False
    try:
        from app.services.brain_config import is_brain_source
        if is_brain_source(src):
            return True
    except Exception:
        if src.startswith("brain_"):
            return True
    try:
        from app.services.midline_swing_config import is_midline_source
        return is_midline_source(src)
    except Exception:
        return src.startswith("midline_")


def playbook_row_from_position(pos: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not pos:
        return None
    raw = pos.get("signal_components")
    components: Any = raw
    if isinstance(raw, str) and raw.strip():
        try:
            import json
            components = json.loads(raw)
        except Exception:
            components = {}
    if not isinstance(components, dict):
        components = {}
    pb = components.get("playbook")
    if isinstance(pb, dict):
        return pb
    signals = components.get("signals") or []
    name = pb or pos.get("entry_signal_type") or ""
    return {"playbook": name, "signals": list(signals or [])}


def _f(v: Any, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def playbook_name(playbook_row: Optional[Dict[str, Any]] = None, raw: str = "") -> str:
    text = raw or ""
    if isinstance(playbook_row, dict):
        nested = playbook_row.get("playbook")
        if isinstance(nested, dict):
            text = text or str(nested.get("name") or nested.get("playbook") or "")
        else:
            text = text or str(nested or playbook_row.get("name") or "")
    blob = str(text or "").upper()
    for name in ("A1", "A2", "B2", "B3", "C1", "C3", "C4"):
        if name in blob:
            return name
    return blob.strip()


def is_follow_playbook(playbook_row: Optional[Dict[str, Any]] = None, raw: str = "") -> bool:
    return playbook_name(playbook_row, raw) in STRUCTURE_FOLLOW_PLAYBOOKS


def _bar_open_time(row: Dict[str, Any]):
    from app.services.bull_swing_policy import _as_utc_naive

    return _as_utc_naive(row.get("open_time") or row.get("timestamp"))


def _bar_px(row: Dict[str, Any], *keys: str) -> float:
    for key in keys:
        value = row.get(key)
        if value is not None:
            return _f(value)
    return 0.0


def closed_bars(
    rows: Optional[List[Dict[str, Any]]],
    interval_s: int,
    now=None,
) -> List[Dict[str, Any]]:
    """Drop the forming bar. A bar without open_time cannot be proven closed."""
    from datetime import datetime, timedelta, timezone

    clock = now or datetime.utcnow()
    if getattr(clock, "tzinfo", None) is not None:
        clock = clock.astimezone(timezone.utc).replace(tzinfo=None)
    step = timedelta(seconds=int(interval_s))
    out: List[Dict[str, Any]] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        opened = _bar_open_time(row)
        if opened is None or opened + step > clock:
            continue
        out.append(row)
    return out


def _closed_slope_pct(rows_1h: List[Dict[str, Any]], bars: int, now=None) -> Optional[float]:
    from app.services.entry_timing import _h1_slope_pct

    closed = closed_bars(rows_1h, 3600, now)
    closes = [_bar_px(row, "close_price", "close") for row in closed]
    closes = [px for px in closes if px > 0]
    if len(closes) < bars + 1:
        return None
    return _h1_slope_pct(closes, 0.0, bars)


def _pullback_slope_dead(rows_1h: List[Dict[str, Any]], side: str, now=None) -> Optional[str]:
    """None when the series is too short. Empty string when the slope still holds."""
    from app.services.entry_timing import H1_SLOPE_FALL_MIN_PCT

    slope = _closed_slope_pct(rows_1h, 8, now)
    fall = _closed_slope_pct(rows_1h, 3, now)
    if slope is None or fall is None:
        return None
    side_u = (side or "").upper()
    if side_u == "LONG":
        if slope < 0 or fall < H1_SLOPE_FALL_MIN_PCT:
            return "1h_slope_still_falling"
        return ""
    if slope > 0 or fall > abs(H1_SLOPE_FALL_MIN_PCT):
        return "1h_slope_turned_up"
    return ""


def _breakout_reclaimed(rows_15m: List[Dict[str, Any]], side: str, now=None) -> Optional[str]:
    """None when 15m history is too short. Empty string when the break still holds."""
    from app.services.entry_timing import _pre_impulse_high

    closed = closed_bars(rows_15m, 15 * 60, now)
    if len(closed) < 12:
        return None
    highs = [_bar_px(row, "high_price", "high") for row in closed]
    lows = [_bar_px(row, "low_price", "low") for row in closed]
    closes = [_bar_px(row, "close_price", "close") for row in closed]
    if min(highs) <= 0 or min(lows) <= 0 or min(closes) <= 0:
        return None
    side_u = (side or "").upper()
    last = closes[-1]
    if side_u == "LONG":
        level = _pre_impulse_high(highs)
        if level <= 0:
            return None
        if last < level * 0.997 and max(highs[-3:]) > level:
            return "breakout_reclaimed"
        return ""
    look_lo = min(lows[-48:-2]) if len(lows) >= 50 else min(lows[:-1])
    if look_lo > 0 and last > look_lo * 1.004 and last > closes[-3]:
        return "breakdown_reclaimed"
    return ""


def _exhaustion_accepted(rows_15m: List[Dict[str, Any]], now=None) -> Optional[str]:
    """Short exhaustion dies when a closed bar is accepted above the prior high."""
    from app.services.entry_timing import INVALIDATION_BUFFER

    closed = closed_bars(rows_15m, 15 * 60, now)
    if len(closed) < 9:
        return None
    highs = [_bar_px(row, "high_price", "high") for row in closed]
    closes = [_bar_px(row, "close_price", "close") for row in closed]
    prior_hi = max(highs[-9:-1])
    if prior_hi <= 0 or closes[-1] <= 0:
        return None
    if closes[-1] > prior_hi * (1.0 + INVALIDATION_BUFFER):
        return "new_high_accepted"
    return ""


def thesis_invalid_decision(
    playbook: str,
    side: str,
    peak_pct: float,
    rows_1h: Optional[List[Dict[str, Any]]] = None,
    rows_15m: Optional[List[Dict[str, Any]]] = None,
    now=None,
    age_s: float = 0.0,
) -> Tuple[str, Optional[str]]:
    """Whether a structure position should leave before the 4% lock zone.

    Returns ``("hold", None)`` when the entry reason is still alive, the
    position is younger than 1 hour, or the peak is already in the
    profit-lock zone. ``("unknown", None)`` when the closed-bar series is too
    short to judge — the candle backup may run. ``("exit", reason)`` when the
    reason that opened the trade is gone and the position has been held 1 hour.

    An 8h slope steeper than 15% is an entry refusal, not an exit. A long
    that is still climbing stays. A short that is still falling stays.
    """
    peak = _f(peak_pct)
    if peak * 100.0 + 1e-9 >= STRUCTURE_GIVEBACK_PEAK_PCT:
        return "hold", None
    if _f(age_s) + 1e-9 < THESIS_INVALID_MIN_HOLD_HOURS * 3600.0:
        return "hold", None
    name = playbook_name({"playbook": playbook}, playbook)
    side_u = (side or "").upper()
    if name == "A1" and side_u == "LONG":
        why = _pullback_slope_dead(rows_1h or [], "LONG", now)
        code = "1h_slope_still_falling"
    elif name == "A2" and side_u == "SHORT":
        why = _pullback_slope_dead(rows_1h or [], "SHORT", now)
        code = "1h_slope_turned_up"
    elif name == "C3" and side_u == "LONG":
        why = _breakout_reclaimed(rows_15m or [], "LONG", now)
        code = "breakout_reclaimed"
    elif name in ("C1", "B2") and side_u == "SHORT":
        why = _breakout_reclaimed(rows_15m or [], "SHORT", now)
        if why and name == "B2":
            why = "failed_bounce_reclaimed"
        code = "failed_bounce_reclaimed" if name == "B2" else "breakdown_reclaimed"
    elif name in ("B3", "C4") and side_u == "SHORT":
        why = _exhaustion_accepted(rows_15m or [], now)
        code = "new_high_accepted"
    else:
        return "unknown", None
    if why is None:
        return "unknown", None
    if not why:
        return "hold", None
    return "exit", f"thesis_invalid:{name}:{why or code}"


def chase_stall_reason(
    playbook: str,
    side: str,
    rows_15m: Optional[List[Dict[str, Any]]] = None,
    *,
    age_s: float = 0.0,
    now=None,
) -> Optional[str]:
    """Close a chase entry once the move has gone flat.

    Only C3 longs (chase the high) and C1 shorts (chase the breakdown).
    After 2 hours, the last 8 closed 15m bars must neither extend the chase
    nor still travel more than 0.50% in that direction. Pullback and
    exhaustion entries are left to the other exits.
    """
    if _f(age_s) + 1e-9 < CHASE_STALL_MIN_HOURS * 3600.0:
        return None
    name = playbook_name({"playbook": playbook}, playbook)
    side_u = (side or "").upper()
    if (name, side_u) not in _CHASE_STALL_SIDES:
        return None
    closed = closed_bars(rows_15m, 15 * 60, now)
    if len(closed) < CHASE_STALL_BARS:
        return None
    window = closed[-CHASE_STALL_BARS:]
    older, newer = window[:4], window[4:]
    older_high = max(_bar_px(row, "high_price", "high") for row in older)
    newer_high = max(_bar_px(row, "high_price", "high") for row in newer)
    older_low = min(_bar_px(row, "low_price", "low") for row in older)
    newer_low = min(_bar_px(row, "low_price", "low") for row in newer)
    first_close = _bar_px(window[0], "close_price", "close")
    last_close = _bar_px(window[-1], "close_price", "close")
    if min(older_high, newer_high, older_low, newer_low, first_close, last_close) <= 0:
        return None
    net_pct = (last_close - first_close) / first_close * 100.0
    extend = CHASE_STALL_EXTEND_PCT / 100.0
    if side_u == "LONG":
        if newer_high > older_high * (1.0 + extend):
            return None
        if net_pct > CHASE_STALL_NET_PCT or net_pct < -CHASE_STALL_NET_PCT:
            return None
    else:
        if newer_low < older_low * (1.0 - extend):
            return None
        if net_pct < -CHASE_STALL_NET_PCT or net_pct > CHASE_STALL_NET_PCT:
            return None
    return f"chase_stalled:{name}"


def position_reached_structure_extreme(
    side: str,
    ref_price: Optional[float],
    peak_pct: float,
    pnl_pct: float,
    extreme: Optional[float],
) -> bool:
    """True when this position's best price traded the 1h high or low.

    A pullback entry sits under a high that printed before the fill. Leaving
    that old high is the buy, not a missed take-profit.
    """
    price = _f(ref_price)
    level = _f(extreme)
    if price <= 0 or level <= 0:
        return False
    peak = max(_f(peak_pct), _f(pnl_pct))
    pnl = _f(pnl_pct)
    slack = STRUCTURE_OWN_EXTREME_SLACK_PCT / 100.0
    side_u = (side or "").upper()
    if side_u == "LONG":
        if pnl <= -0.99:
            return False
        entry = price / (1.0 + pnl)
        best = entry * (1.0 + peak)
        return best + 1e-12 >= level * (1.0 - slack)
    if pnl >= 0.99:
        return False
    entry = price / (1.0 - pnl)
    best = entry * (1.0 - peak)
    return best <= level * (1.0 + slack) + 1e-12


def trail_activate_price_pct(leverage: Optional[float] = None) -> float:
    """移动止盈启动所需的价格涨幅（小数）。

    价格至少 5%，并且按杠杆换成保证金收益率后至少 25%。
    5 倍时两条是同一个门槛：5% × 5 = 25%。
    """
    try:
        lev = float(leverage if leverage is not None else STRUCTURE_TRAIL_LEVERAGE)
    except (TypeError, ValueError):
        lev = STRUCTURE_TRAIL_LEVERAGE
    if lev <= 0:
        lev = STRUCTURE_TRAIL_LEVERAGE
    by_roi = STRUCTURE_TRAIL_ACTIVATE_ROI_PCT / lev
    return max(STRUCTURE_TRAIL_ACTIVATE_PCT, by_roi) / 100.0


def _trail_profile(
    side: str,
    market_bias: Optional[str],
    leverage: Optional[float] = None,
) -> Tuple[float, float, float]:
    if str(side or "").upper() == "LONG" and str(market_bias or "").upper() == "LONG":
        act = STRUCTURE_BULL_TRAIL_ACTIVATE_PCT
        pull = STRUCTURE_BULL_TRAIL_PULLBACK_PCT
        keep = STRUCTURE_BULL_TRAIL_MIN_KEEP_PCT
    else:
        act = STRUCTURE_TRAIL_ACTIVATE_PCT
        pull = STRUCTURE_TRAIL_PULLBACK_PCT
        keep = STRUCTURE_TRAIL_MIN_KEEP_PCT
    act = max(act, trail_activate_price_pct(leverage) * 100.0)
    return act / 100.0, pull / 100.0, keep / 100.0


def check_structure_profit_lock(
    pnl_pct: float,
    peak_pct: float,
    age_s: float,
    *,
    side: str = "",
    market_bias: Optional[str] = None,
    structure_status: str = "",
    playbook_row: Optional[Dict[str, Any]] = None,
    leverage: Optional[float] = None,
) -> Optional[str]:
    """Lock a winner that never printed a clean opposite structure point.

    Does not time-stop losers. Hard SL / USD fuse are off for bull auto longs.
    """
    pnl = _f(pnl_pct)
    peak = max(_f(peak_pct), pnl)
    age = _f(age_s)
    if age < STRUCTURE_MIN_AGE_MIN * 60:
        return None
    status = (structure_status or "").strip().lower()
    follow = is_follow_playbook(playbook_row)
    if (
        status in ("missed_high", "missed_low")
        and pnl >= STRUCTURE_MIN_PEAK_PCT / 100.0
        and not follow
    ):
        return f"structure_missed_take:{status}:now={pnl * 100:.2f}%"
    act, pull, keep = _trail_profile(side, market_bias, leverage)
    drawdown = peak - pnl
    if peak >= act and drawdown >= pull:
        tag = "below_keep" if pnl < keep else "lock"
        return (
            f"structure_trail_{tag}:"
            f"peak={peak * 100:.2f}%,dd={drawdown * 100:.2f}%,now={pnl * 100:.2f}%"
        )
    # Qualified winner that has not reached the 5% trail: lock after a
    # 1.20pp giveback while price is still above the flat emergency floor.
    if (
        peak < act
        and peak >= STRUCTURE_GIVEBACK_PEAK_PCT / 100.0
        and drawdown + 1e-12 >= STRUCTURE_KEEP_PULLBACK_PCT / 100.0
        and pnl > STRUCTURE_GIVEBACK_NOW_PCT / 100.0
    ):
        return (
            f"structure_profit_keep:"
            f"peak={peak * 100:.2f}%,dd={drawdown * 100:.2f}%,now={pnl * 100:.2f}%"
        )
    if (
        peak >= STRUCTURE_GIVEBACK_PEAK_PCT / 100.0
        and pnl <= STRUCTURE_GIVEBACK_NOW_PCT / 100.0
    ):
        return (
            f"structure_profit_to_loss:"
            f"peak={peak * 100:.2f}%,now={pnl * 100:.2f}%"
        )
    return None


def check_structure_swing_exit(
    side: str,
    rows_15m: List[Dict[str, Any]],
    *,
    peak_pct: float,
    age_s: float,
    ref_price: Optional[float] = None,
    playbook_row: Optional[Dict[str, Any]] = None,
    pnl_pct: Optional[float] = None,
    market_bias: Optional[str] = None,
    rows_1h: Optional[List[Dict[str, Any]]] = None,
    leverage: Optional[float] = None,
) -> Optional[str]:
    """Close a long at a 1h pump-giveback, or a short at a suitable low.

    If a qualified peak is given back, lock the remainder. Do not sell a
    pre-entry swing, and do not sell just because the position is old.
    """
    if age_s < STRUCTURE_MIN_AGE_MIN * 60:
        return None
    peak = _f(peak_pct)
    pnl = _f(pnl_pct) if pnl_pct is not None else peak
    peak = max(peak, pnl)
    timing = None
    has_bars = (rows_1h and len(rows_1h) >= 24) or (rows_15m and len(rows_15m) >= 24)
    if has_bars:
        timing = compute_structure_exit(
            side, rows_15m or [], playbook_row=playbook_row, ref_price=ref_price,
            rows_1h=rows_1h,
        )
    reached = False
    if timing is not None:
        reached = position_reached_structure_extreme(
            side, ref_price, peak, pnl, timing.break_level,
        )
    if timing and timing.ready and peak >= STRUCTURE_MIN_PEAK_PCT / 100.0 and reached:
        side_u = (side or "").upper()
        if side_u == "LONG":
            return f"structure_sell_high:{timing.status}:{timing.reason}"
        return f"structure_cover_low:{timing.status}:{timing.reason}"
    status = (timing.status if timing else "") or ""
    if status in ("missed_high", "missed_low") and not reached:
        status = ""
    return check_structure_profit_lock(
        pnl,
        peak,
        age_s,
        side=side,
        market_bias=market_bias,
        structure_status=status,
        playbook_row=playbook_row,
        leverage=leverage,
    )


def load_15m_rows(symbol: str, limit: int = _KLINE_LIMIT) -> List[Dict[str, Any]]:
    return _load_tf_rows(symbol, "15m", limit)


def load_5m_rows(symbol: str, limit: int = 12) -> List[Dict[str, Any]]:
    return _load_tf_rows(symbol, "5m", limit)


def load_1h_rows(symbol: str, limit: int = 72) -> List[Dict[str, Any]]:
    return _load_tf_rows(symbol, "1h", limit)


def _load_tf_rows(symbol: str, timeframe: str, limit: int) -> List[Dict[str, Any]]:
    sym = (symbol or "").strip()
    if not sym:
        return []
    now = time.time()
    key = f"{sym}:{timeframe}"
    hit = _kline_cache.get(key)
    if hit and now - hit[0] < _KLINE_TTL_S:
        return hit[1]
    rows = _fetch_tf_rows(sym, timeframe, limit)
    _kline_cache[key] = (now, rows)
    return rows


def _fetch_tf_rows(symbol: str, timeframe: str, limit: int) -> List[Dict[str, Any]]:
    tf = (timeframe or "15m").strip()
    try:
        from app.utils.futures_symbol import futures_symbol_rating_canonical
        symbol = futures_symbol_rating_canonical(symbol)
    except Exception:
        pass
    try:
        from app.services.binance_data_hub import BinanceDataHub, get_global_data_hub

        hub = get_global_data_hub()
        rows = []
        if hub is not None:
            rows = hub.get_klines_sync(
                symbol, interval=tf, limit=limit, allow_rest_fallback=False,
            ) or []
        if not rows:
            rows = BinanceDataHub.rest_klines_emergency(symbol, tf, limit) or []
        if rows:
            return list(rows)
    except Exception:
        pass
    try:
        import pymysql
        from app.utils.config_loader import get_db_config

        conn = pymysql.connect(
            **get_db_config(),
            charset="utf8mb4",
            cursorclass=pymysql.cursors.DictCursor,
            connect_timeout=3,
            read_timeout=8,
        )
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT open_time, open_price, high_price, low_price, close_price, volume
                    FROM kline_data
                    WHERE symbol=%s AND timeframe=%s AND exchange='binance_futures'
                    ORDER BY open_time DESC
                    LIMIT %s
                    """,
                    (symbol, tf, int(limit)),
                )
                rows = list(reversed(cur.fetchall() or []))
            return rows
        finally:
            conn.close()
    except Exception:
        return []
