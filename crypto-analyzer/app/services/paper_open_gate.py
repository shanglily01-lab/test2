"""模拟开仓的方向、持仓容量和交易对风控检查。"""
from __future__ import annotations

from typing import Optional, Tuple

from loguru import logger

from app.services.securities_filter import is_security


def gate_simulated_open(
    symbol: str,
    side: str,
    price: float,
    source: str,
    catalyst: str = "",
    leverage: int = 5,
    sl_pct: Optional[float] = None,
    tp_pct: Optional[float] = None,
    hold_hours: Optional[float] = None,
    account_id: int = 2,
    conn=None,
) -> Tuple[bool, str]:
    """返回是否允许开仓和原因。"""
    if is_security(symbol):
        reason = f"non_crypto_symbol_blocked:{symbol}"
        logger.info(
            f"[开仓闸门] 拒绝开仓 {symbol} {side} source={source}: {reason}"
        )
        return False, reason

    try:
        from app.services.trading_gates import check_paper_direction_allowed
        dir_ok, dir_why = check_paper_direction_allowed(side, conn)
        if not dir_ok:
            logger.info(
                f"[开仓闸门] 拒绝开仓 {symbol} {side} source={source}: {dir_why}"
            )
            return False, dir_why
    except Exception as e:
        logger.warning(f"[开仓闸门] {symbol} 方向开关读取异常: {e}")
        return False, "direction_gate_error"

    try:
        from app.services.bull_swing_policy import auto_short_blocked
        short_blocked, short_why = auto_short_blocked(source, side)
        if short_blocked:
            logger.info(
                f"[开仓闸门] 拒绝开仓 {symbol} {side} source={source}: {short_why}"
            )
            return False, short_why
    except Exception as e:
        logger.warning(f"[开仓闸门] {symbol} 牛市只做多闸门异常: {e}")
        return False, "bull_long_only_error"

    from app.services.midline_swing_config import is_midline_source
    from app.services.brain_config import is_brain_source
    from app.services.watchlist_config import is_watchlist_source
    if is_brain_source(source) or is_midline_source(source):
        try:
            from app.services.trading_gates import structure_capacity_allowed
            cap_ok, cap_why = structure_capacity_allowed(conn, symbol, account_id)
            if not cap_ok:
                logger.info(
                    f"[开仓闸门] 拒绝开仓 {symbol} {side} source={source}: {cap_why}"
                )
                return False, cap_why
        except Exception as e:
            logger.warning(f"[开仓闸门] {symbol} 结构仓额度异常: {e}")
            return False, "structure_capacity_error"
    if is_watchlist_source(source):
        try:
            from app.services.trading_gates import check_simulated_symbol_allowed
            forbidden_ok, forbid_reason = check_simulated_symbol_allowed(symbol, conn)
            forbidden = not forbidden_ok
            if forbidden:
                logger.info(
                    f"[开仓闸门] 拒绝开仓 {symbol} {side} source={source}: {forbid_reason}"
                )
                return False, forbid_reason
        except Exception as e:
            logger.warning(f"[开仓闸门] {symbol} 自选闸门异常: {e}")
            return False, "symbol_gate_error"
        return True, "watchlist_allowed"
    if is_midline_source(source):
        try:
            from app.services.trading_gates import (
                check_simulated_symbol_allowed,
                check_symbol_tp_reentry_cooldown,
            )
            allowed, reason = check_simulated_symbol_allowed(symbol, conn)
            if not allowed:
                logger.info(
                    f"[开仓闸门] 拒绝开仓 {symbol} {side} source={source}: {reason}"
                )
                return False, reason
            tp_ok, tp_reason = check_symbol_tp_reentry_cooldown(symbol, side, conn, account_id=account_id)
            if not tp_ok:
                logger.info(
                    f"[开仓闸门] 拒绝开仓 {symbol} {side} source={source}: {tp_reason}"
                )
                return False, tp_reason
        except Exception as e:
            logger.warning(f"[开仓闸门] {symbol} 基础闸门异常: {e}")
            return False, "symbol_gate_error"
        return True, "midline_allowed"

    try:
        from app.services.trading_gates import (
            check_simulated_symbol_allowed,
            check_symbol_loss_cooldown,
            check_symbol_tp_reentry_cooldown,
            has_open_futures_position_same_side,
        )
        allowed, reason = check_simulated_symbol_allowed(symbol, conn)
        if not allowed:
            logger.info(
                f"[开仓闸门] 拒绝开仓 {symbol} {side} source={source}: {reason}"
            )
            return False, reason
        symbol_allowed, symbol_reason = check_symbol_loss_cooldown(
            symbol, conn, source=source,
        )
        if not symbol_allowed:
            logger.info(
                f"[开仓闸门] 拒绝开仓 {symbol} {side} source={source}: {symbol_reason}"
            )
            return False, symbol_reason
        tp_ok, tp_reason = check_symbol_tp_reentry_cooldown(
            symbol, side, conn, account_id=account_id,
        )
        if not tp_ok:
            logger.info(
                f"[开仓闸门] 拒绝开仓 {symbol} {side} source={source}: {tp_reason}"
            )
            return False, tp_reason
        duplicate, duplicate_reason = has_open_futures_position_same_side(
            conn, symbol, side, account_id=account_id,
        )
        if duplicate:
            logger.info(
                f"[开仓闸门] 该交易对开仓槽已满 {symbol} {side} source={source}: {duplicate_reason}"
            )
            return False, duplicate_reason
    except Exception as e:
        logger.warning(f"[开仓闸门] {symbol} 基础币种闸门异常，拒绝开仓: {e}")
        return False, "symbol_gate_error"

    return True, "risk_checks_passed"
