#!/usr/bin/env python3
"""REQ-BRAIN 静态回归 — 无 API / 无 DB。"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

_fail_n = 0


def _ok(msg: str) -> None:
    print(f"  OK  {msg}")


def _fail(msg: str) -> None:
    global _fail_n
    _fail_n += 1
    print(f"  FAIL {msg}")


def test_imports_and_config() -> None:
    from app.services.brain_config import (
        BRAIN_SOURCE,
        BRAIN_SL_PCT,
        BRAIN_TP_PCT,
        BRAIN_HOLD_HOURS,
        BRAIN_MIN_EDGE_SCORE,
        BRAIN_REQUIRE_CONFIRMED_PREFIXES,
        BRAIN_STRATEGIC_CLOSE_ENABLED,
        TRADEABLE_PLAYBOOKS,
        BULL_OPEN_PLAYBOOKS,
        BRAIN_OPEN_PLAYBOOKS,
        MIDLINE_OPEN_PLAYBOOKS,
        WIN_PROB_MIN,
        is_brain_source,
        brain_source_sql_exclude,
    )
    assert WIN_PROB_MIN == 0.55
    assert BRAIN_SL_PCT == 4.5
    assert BRAIN_TP_PCT == 8.0
    assert BRAIN_HOLD_HOURS == 6
    assert BRAIN_STRATEGIC_CLOSE_ENABLED is False
    assert BRAIN_MIN_EDGE_SCORE == 0.75
    assert BRAIN_REQUIRE_CONFIRMED_PREFIXES == ("A", "B")
    assert BRAIN_OPEN_PLAYBOOKS == frozenset({"B3", "C1"})
    assert MIDLINE_OPEN_PLAYBOOKS == frozenset({"C3"})
    assert TRADEABLE_PLAYBOOKS == frozenset({"B3", "C1", "C3"})
    assert BULL_OPEN_PLAYBOOKS == TRADEABLE_PLAYBOOKS
    from app.services.bull_swing_policy import (
        STRUCTURE_BOOK_CAP,
        STRUCTURE_MAX_LOSS_USD,
        STRUCTURE_SYMBOL_CAP,
        auto_open_allowed,
        auto_short_blocked,
        skip_hard_stop,
        loss_still_red_reason,
        losing_long_candle_stop_reason,
        structure_loss_cap_reason,
    )
    assert not auto_short_blocked("brain_swing", "SHORT")[0]
    assert not auto_short_blocked("midline_short", "SHORT")[0]
    assert not auto_short_blocked("deepseek_explore", "SHORT")[0]
    assert not auto_short_blocked("manual_watchlist", "SHORT")[0]
    assert auto_open_allowed("brain_swing", "SHORT", "B3")[0]
    assert auto_open_allowed("brain_swing", "SHORT", "C1")[0]
    assert not auto_open_allowed("brain_swing", "LONG", "A1")[0]
    assert not auto_open_allowed("brain_swing", "LONG", "C3")[0]
    assert auto_open_allowed("midline_long", "LONG", "C3")[0]
    assert not auto_open_allowed("midline_short", "SHORT", "A2")[0]
    assert not auto_open_allowed("midline_short", "SHORT", "B3")[0]
    assert not auto_open_allowed("brain_swing", "LONG", "B1")[0]
    assert not auto_open_allowed("brain_swing", "FLAT", "A1")[0]
    assert STRUCTURE_BOOK_CAP == 60 and STRUCTURE_SYMBOL_CAP == 1
    import inspect
    from app.services.trading_gates import structure_capacity_allowed
    cap_src = inspect.getsource(structure_capacity_allowed)
    assert "structure_book_cap" in cap_src
    assert STRUCTURE_MAX_LOSS_USD == 200.0
    assert structure_loss_cap_reason(-199.9) is None
    assert structure_loss_cap_reason(-200.0)
    from datetime import datetime, timedelta
    clock = datetime(2026, 10, 28, 12, 0, 0)

    def _yin(n, minutes, end_open, close_px=9.0):
        start = end_open - timedelta(minutes=minutes * (n - 1))
        return [
            {
                "open": 10.0,
                "close": close_px,
                "open_time": start + timedelta(minutes=minutes * i),
            }
            for i in range(n)
        ]

    end_15 = clock - timedelta(minutes=15)
    end_5 = clock - timedelta(minutes=5)
    yin15 = _yin(3, 15, end_15)
    yin5 = _yin(3, 5, end_5)
    assert loss_still_red_reason(-10, 3.9 * 3600) is None
    assert loss_still_red_reason(-10, 7.9 * 3600) is None
    assert loss_still_red_reason(5, 9 * 3600) is None
    assert loss_still_red_reason(-12, 8 * 3600) == "loss_8h_still_red:-12"
    yang15 = _yin(3, 15, end_15, close_px=11.0)
    assert losing_long_candle_stop_reason("LONG", -10, 1.9 * 3600, yin15, yin5, clock) is None
    assert losing_long_candle_stop_reason("LONG", 1, 3 * 3600, yin15, yin5, clock) is None
    assert losing_long_candle_stop_reason("SHORT", -10, 3 * 3600, yin15, yin5, clock) is None
    assert losing_long_candle_stop_reason(
        "SHORT", -10, 2 * 3600, yang15, yin5, clock,
    ) == "loss_2h_15m_against:3"
    assert losing_long_candle_stop_reason("LONG", -10, 2 * 3600, [], yin5, clock) is None
    assert losing_long_candle_stop_reason(
        "LONG", -10, 2 * 3600, _yin(2, 15, end_15), yin5, clock,
    ) is None
    mixed = _yin(3, 15, end_15)
    mixed[1]["close"] = 11.0
    assert losing_long_candle_stop_reason(
        "LONG", -10, 2 * 3600, mixed, yin5, clock,
    ) is None
    assert losing_long_candle_stop_reason(
        "LONG", -10, 2 * 3600, mixed, yin5, clock, symbol="AAPL/USDT",
    ) is None
    assert losing_long_candle_stop_reason(
        "SHORT", -10, 2 * 3600, mixed, yin5, clock, symbol="TSLA/USDT",
    ) is None

    bounce_red = _yin(3, 15, end_15)
    bounce_red[0]["close"] = 9.0
    bounce_red[1]["close"] = 9.6
    bounce_red[2]["close"] = 9.2
    assert losing_long_candle_stop_reason(
        "LONG", -10, 2 * 3600, bounce_red, yin5, clock, symbol="AAPL/USDT",
    ) == "loss_2h_15m_yin:3"
    assert losing_long_candle_stop_reason(
        "SHORT", -10, 2 * 3600, yang15, yin5, clock, symbol="TSLA/USDT",
    ) == "loss_2h_15m_against:3"
    doji = _yin(3, 15, end_15)
    doji[-1]["close"] = 10.0
    assert losing_long_candle_stop_reason("LONG", -10, 3 * 3600, doji, yin5, clock) is None
    forming = _yin(3, 15, clock)
    assert losing_long_candle_stop_reason("LONG", -10, 3 * 3600, forming, yin5, clock) is None
    assert losing_long_candle_stop_reason("LONG", -10, 2 * 3600, yin15, yin5, clock) == "loss_2h_15m_yin:3"
    assert skip_hard_stop("brain_swing", "LONG")
    assert skip_hard_stop("deepseek_predict", "LONG")
    assert skip_hard_stop("brain_swing", "SHORT")
    assert not skip_hard_stop("manual_watchlist", "LONG")
    from app.services.brain_config import (
        BRAIN_MARGIN_USD,
        BRAIN_MIN_EDGE_SCORE_SHORT,
        PILOT_SHORT_PLAYBOOKS,
        PLAYBOOK_MARGIN_MULTIPLIER,
        PLAYBOOK_MIN_EDGE_SCORE,
    )
    assert BRAIN_MIN_EDGE_SCORE_SHORT == 0.90
    assert PILOT_SHORT_PLAYBOOKS == frozenset({"A2", "B2", "C1"})
    assert PLAYBOOK_MIN_EDGE_SCORE["C1"] == 0.80
    assert PLAYBOOK_MIN_EDGE_SCORE["A2"] == 0.80
    assert PLAYBOOK_MIN_EDGE_SCORE["B2"] == 0.80
    assert PLAYBOOK_MIN_EDGE_SCORE["C3"] == 0.70
    assert BRAIN_MARGIN_USD == 1000.0
    assert all(float(v) == 1.0 for v in PLAYBOOK_MARGIN_MULTIPLIER.values())
    from app.services.trading_gates import DEFAULT_PAPER_MARGIN_USD, get_paper_margin_usd
    assert DEFAULT_PAPER_MARGIN_USD == 1000.0
    assert get_paper_margin_usd("BTCUSDT") == 1000.0
    assert get_paper_margin_usd("UNKNOWN") == 1000.0
    assert BRAIN_SL_PCT >= 1.0, f"BRAIN_SL_PCT={BRAIN_SL_PCT} 疑似小数比例，应为百分点"
    assert BRAIN_TP_PCT >= 1.0, f"BRAIN_TP_PCT={BRAIN_TP_PCT} 疑似小数比例，应为百分点"
    assert is_brain_source(BRAIN_SOURCE)
    assert is_brain_source("brain_long")
    assert not is_brain_source("deepseek_explore")
    from app.services.trading_gates import LIVE_SYNC_SOURCES, should_sync_live_for_source
    assert BRAIN_SOURCE in LIVE_SYNC_SOURCES
    assert should_sync_live_for_source(BRAIN_SOURCE)
    assert should_sync_live_for_source("brain_long")
    assert should_sync_live_for_source("midline_long")
    assert not should_sync_live_for_source("gemini_midline_long")
    assert "brain_%" in brain_source_sql_exclude("fp.source")
    _ok("brain_config")


def test_wick() -> None:
    from app.services.brain_wick import analyze_wicks, bar_wick_metrics, limit_offset_pct_from_wicks

    m = bar_wick_metrics(100, 110, 99, 101)  # upper=9, body=1 → wick
    assert m["upper_is_wick"] is True
    bars = [
        {"open_price": 100, "high_price": 110, "low_price": 99, "close_price": 101}
        for _ in range(60)
    ]
    w = analyze_wicks(bars, frequent_ratio=0.01)
    assert w["frequent"] is True
    off = limit_offset_pct_from_wicks("LONG", w)
    assert off >= 0.1
    _ok("brain_wick")


def test_trend_helpers() -> None:
    from app.services.brain_market_analyzer import _trend_side

    # rising
    closes = [100.0 + i * 0.2 for i in range(168)]
    side, d = _trend_side(closes, 168)
    assert side == "LONG", (side, d)
    # flat
    flat = [100.0] * 96
    side2, _ = _trend_side(flat, 96)
    assert side2 == "FLAT"
    _ok("trend_side")


def test_winrate_forward() -> None:
    from app.services.brain_winrate import _forward_win, _direction_at

    closes = [100.0 + i for i in range(20)]
    assert _forward_win(closes, 5, "LONG", 4) is True
    assert _forward_win(closes, 5, "SHORT", 4) is False
    # direction with enough lookback of flat then rise — just smoke
    side = _direction_at([100.0] * 10 + [100.0 + i for i in range(20)], 25, 10)
    assert side in ("LONG", "SHORT", "FLAT")
    _ok("winrate helpers")


def test_ds_auto_open_available() -> None:
    """DeepSeek 探索/预测模块已下线，不再自动开仓。"""
    for rel in (
        "app/services/deepseek_explore_worker.py",
        "app/services/deepseek_predictor.py",
    ):
        if (ROOT / rel).exists():
            _fail(f"{rel} 仍在，探索/预测模块应删除")
        else:
            _ok(f"{rel} removed")


def test_paper_limit_brain_force() -> None:
    from app.services.brain_config import BRAIN_USE_MARKET_ENTRY

    assert BRAIN_USE_MARKET_ENTRY is True  # A1 回调确认后市价，不再挂限价
    src = (ROOT / "app/services/paper_limit_entry.py").read_text(encoding="utf-8")
    engine = (ROOT / "app/trading/futures_trading_engine.py").read_text(encoding="utf-8")
    if "BRAIN_USE_MARKET_ENTRY" not in src or "_open_paper_market_position" not in src:
        _fail("paper_limit_entry 未走 BRAIN 市价")
    elif "force_market=True" not in src:
        _fail("市价路径未传 force_market，会被模拟盘限价守卫挡回挂单")
    elif "force_market: bool = False" not in engine or "and not force_market" not in engine:
        _fail("open_position 未绕过模拟盘限价守卫")
    elif "decide_live_sync_at_paper_fill" not in engine.split("def fill_paper_limit_order")[0]:
        _fail("市价开仓未在成交瞬间决定实盘同步")
    else:
        _ok("paper_limit_entry brain market")


def test_executor_brain_expire() -> None:
    src = (ROOT / "app/services/futures_limit_order_executor.py").read_text(encoding="utf-8")
    if "is_brain_source" not in src and "force_expire" not in src:
        _fail("executor 未强制 brain expire")
    else:
        _ok("executor brain expire")


def test_cross_service_safety_guards() -> None:
    smart_exit = (ROOT / "app/services/smart_exit_optimizer.py").read_text(encoding="utf-8")
    smart_service = (ROOT / "smart_trader_service.py").read_text(encoding="utf-8")
    engine = (ROOT / "app/trading/futures_trading_engine.py").read_text(encoding="utf-8")

    if "_is_smart_exit_excluded_source" not in smart_exit or "is_brain_source" not in smart_exit:
        _fail("SmartExit 未统一排除 BRAIN")
    elif "brain_source_sql_exclude" not in smart_service:
        _fail("smart_trader SmartExit 查询未排除 BRAIN")
    else:
        _ok("SmartExit excludes BRAIN")

    fill_guards = (
        "_revalidate_paper_limit_fill",
        "check_paper_direction_allowed",
        "check_simulated_symbol_allowed",
        "check_symbol_loss_cooldown",
        "check_max_positions_allowed",
        "check_source_side_performance_allowed",
    )
    if not all(token in engine for token in fill_guards):
        _fail("限价成交前未完整重跑安全闸门")
    elif "_expire_paper_limit_fill_claim" not in engine:
        _fail("成交闸门拒绝后未终止订单")
    else:
        _ok("paper limit fill-time gates")

    if "FOR UPDATE" not in engine or "autocommit=False" not in engine:
        _fail("模拟平仓未使用事务行锁")
    elif "WHERE id = %s AND status = 'open'" not in engine:
        _fail("模拟平仓原子更新缺 status 条件")
    else:
        _ok("close_position atomic/idempotent")


def test_brain_skip_open_advisor() -> None:
    src = (ROOT / "app/services/paper_open_gate.py").read_text(encoding="utf-8")
    if "brain_skip_advisor" not in src or "is_brain_source" not in src:
        _fail("paper_open_gate 未跳过 BRAIN 开仓顾问")
    elif "check_paper_direction_allowed" not in src:
        _fail("paper_open_gate 未过 allow_long/allow_short 方向开关")
    else:
        _ok("paper_open_gate brain_skip_advisor")
    orch = (ROOT / "app/services/brain_strategy_orchestrator.py").read_text(encoding="utf-8")
    if "skip_open_advisor=True" not in orch:
        _fail("orchestrator 未 skip_open_advisor")
    else:
        _ok("orchestrator skip_open_advisor")
    if "_open_brain_entry" not in orch:
        _fail("orchestrator 缺少 _open_brain_entry")
    else:
        _ok("orchestrator _open_brain_entry")
    if "BRAIN_STRATEGIC_CLOSE_ENABLED" not in orch:
        _fail("orchestrator 未接入战略平仓开关")
    else:
        _ok("orchestrator strategic close gated")
    from app.services.open_advisor_routing import should_use_deepseek_hold_advisor
    assert should_use_deepseek_hold_advisor("brain_swing") is True
    assert should_use_deepseek_hold_advisor("deepseek_explore") is True
    assert should_use_deepseek_hold_advisor("midline_long") is True
    hold_q = (ROOT / "app/services/hold_advisor_query.py").read_text(encoding="utf-8")
    if "brain_source_sql_exclude" in hold_q:
        _fail("hold_advisor_query 不应再排除 BRAIN")
    else:
        _ok("hold advisor includes brain")
    mon = (ROOT / "app/services/position_sl_tp_monitor.py").read_text(encoding="utf-8")
    if "check_structure_swing_exit" not in mon or "uses_structure_swing_hold" not in mon:
        _fail("position_sl_tp_monitor 未接入结构买卖点出场")
    elif "_maybe_structure_swing_close" not in mon:
        _fail("monitor 缺少 _maybe_structure_swing_close")
    else:
        _ok("monitor structure swing exit (no 4-6h force close)")
    if "_should_force_liquidate" not in mon or "_MARGIN_WIPE_ROI" not in mon:
        _fail("monitor 未在保证金亏满 100% 时强平")
    elif "source LIKE 'brain%%'" not in mon:
        _fail("monitor 查询仍漏掉无 SL/TP 的自动仓")
    else:
        from app.services.position_sl_tp_monitor import _should_force_liquidate
        assert _should_force_liquidate("LONG", 76.2, 100.0, 5, None)
        assert not _should_force_liquidate("LONG", 81.0, 100.0, 5, None)
        assert _should_force_liquidate("LONG", 80.0, 100.0, 5, 80.5)
        assert not _should_force_liquidate("LONG", 90.0, 100.0, 5, 80.5)
        _ok("monitor liquidates at 100% margin even without SL")
    if "check_brain_trail_lock" in (ROOT / "app/services/brain_trail_exit.py").read_text(encoding="utf-8"):
        _ok("brain_trail_exit 模块仍保留（结构出场后 BRAIN 不再调用）")
    adv = (ROOT / "app/services/deepseek_position_advisor.py").read_text(encoding="utf-8")
    if "advisor_suggest_only" not in adv:
        _fail("DeepSeek 持仓顾问未对 BRAIN/中线改为仅建议")
    elif "brain_ds_force_close" in adv:
        _fail("BRAIN 持仓顾问不得再 force-close")
    else:
        _ok("hold advisor suggest-only for BRAIN/midline")
    from app.services.position_advisor_impl import (
        HOLD_ADVISOR_JSON_SYSTEM_ZH,
        HOLD_ADVISOR_STRUCTURE_JSON_SYSTEM_ZH,
        PositionAdvisorCore,
    )
    if "4 小时交易窗口" not in HOLD_ADVISOR_JSON_SYSTEM_ZH:
        _fail("探索/预测持仓顾问仍须 4h 窗口")
    elif "不限持仓时长" not in HOLD_ADVISOR_STRUCTURE_JSON_SYSTEM_ZH:
        _fail("结构波段持仓顾问 system 未取消时长限制")
    elif "禁止因持仓小时数" not in HOLD_ADVISOR_STRUCTURE_JSON_SYSTEM_ZH:
        _fail("结构波段持仓顾问未禁止时长/回吐卖")
    elif "0.5%级碎盈" not in HOLD_ADVISOR_STRUCTURE_JSON_SYSTEM_ZH:
        _fail("结构波段持仓顾问未禁止碎盈卖")
    else:
        _ok("hold advisor structure rubric vs 4h explore rubric")
    ds_adv = (ROOT / "app/services/deepseek_position_advisor.py").read_text(encoding="utf-8")
    if "_temper_structure_swing_hold" not in ds_adv:
        _fail("DeepSeek tick 未接入 _temper_structure_swing_hold")
    elif "structure_hold" not in ds_adv:
        _fail("DeepSeek tick 未按结构仓跳过浮盈/亏损 temper")
    else:
        _ok("hold advisor tick skips profit/loss temper for structure")
    pos = {
        "entry_price": 100, "leverage": 5, "position_side": "LONG",
        "symbol": "BTC/USDT", "hold_hours": 8.0, "source": "brain_swing",
    }
    ctx = {
        "klines_15m": [], "klines_5m": [], "klines_1h": [],
        "structure_swing": True, "structure_status": "wait_stall",
        "structure_ready": False, "structure_why": "still_at_high",
        "structure_program_close": False, "big4_signal": "LONG",
        "narrative_15m": "", "narrative_1h": "",
    }
    p = PositionAdvisorCore._build_prompt(pos, 101.0, ctx)
    if "4 小时交易窗口" in p or "合适高点" not in p:
        _fail("BRAIN 持仓 prompt 仍是 4h 或缺少结构卖点")
    elif "顺向峰值≥0.40%" in p:
        _fail("结构持仓 prompt 仍用 0.40% 碎盈门槛")
    elif "顺向峰值≥1.80%" not in p:
        _fail("结构持仓 prompt 未对齐 1.80% 锁利门槛")
    else:
        _ok("BRAIN hold prompt is structure swing")
    pos_ds = dict(pos)
    pos_ds["source"] = "deepseek_explore"
    ctx_ds = dict(ctx)
    ctx_ds["structure_swing"] = False
    p_ds = PositionAdvisorCore._build_prompt(pos_ds, 101.0, ctx_ds)
    if "4 小时交易窗口" not in p_ds:
        _fail("DeepSeek 探索持仓 prompt 丢掉了 4h 窗口")
    else:
        _ok("explore hold prompt still 4h")
    hold_a, _ = PositionAdvisorCore._temper_structure_swing_hold(
        "sell", "浮盈回吐该卖",
        {"structure_swing": True, "structure_program_close": False, "structure_status": "wait_stall"},
    )
    if hold_a != "hold":
        _fail("结构点未到时 sell 应打回 hold")
    else:
        _ok("structure temper blocks early sell")
    obs_a, _ = PositionAdvisorCore._temper_structure_swing_hold(
        "hold", "仍顺向",
        {"structure_swing": True, "structure_program_close": True, "structure_status": "exhaustion_ready"},
    )
    if obs_a != "observe":
        _fail("结构点已到 hold 应升为 observe")
    else:
        _ok("structure temper observes when program close ready")
    regime_src = (ROOT / "app/services/brain_market_regime.py").read_text(encoding="utf-8")
    if "direction_open" not in regime_src:
        _fail("市场多空不再否决开仓")
    elif "regime_low_vol_no_trade" not in regime_src:
        _fail("Big4 疲软仍应影子、不开仓")
    else:
        _ok("market direction does not veto; low vol still shadows")
    trail_mod = (ROOT / "app/services/brain_trail_exit.py").read_text(encoding="utf-8")
    if "check_brain_trail_lock" not in trail_mod or "check_brain_soft_no_follow" not in trail_mod:
        _fail("brain_trail_exit 缺 trail/soft")
    elif "check_brain_max_loss_usd" not in trail_mod:
        _fail("brain_trail_exit 缺 max_loss_usd")
    elif "check_brain_5m_adverse" not in trail_mod:
        _fail("brain_trail_exit 缺 5m_adverse")
    else:
        _ok("brain_trail_exit")
    orch2 = (ROOT / "app/services/brain_strategy_orchestrator.py").read_text(encoding="utf-8")
    if "evaluate_brain_risk_params" not in orch2 or "rows_15m=" not in orch2:
        _fail("orchestrator 未接 brain_risk_params / rows_15m")
    else:
        _ok("orchestrator risk_params")

    if (
        "big4_short_blocks_long" in orch2
        or "short_needs_big4_short" in orch2
        or "_strong_token_short_override" in orch2
    ):
        _fail("orchestrator 未完整接入 A2/C1 受控补空门控")
    else:
        _ok("orchestrator controlled short gates")

    from app.services.brain_strategy_orchestrator import _fast_event_winprob_allowed
    c3 = {
        "playbook": "C3",
        "signals": ["h1_breakout_up", "impulse_up"],
    }
    ok_fast, reason_fast = _fast_event_winprob_allowed("LONG", c3, 0.56, 0.52)
    assert not ok_fast and reason_fast == "not_structure_book"
    b3 = {
        "playbook": "B3",
        "signals": ["exhaustion_up", "long_upper_wick"],
    }
    ok_b3, reason_b3 = _fast_event_winprob_allowed("SHORT", b3, 0.52, 0.40)
    assert ok_b3 and reason_b3 == "structure_winprob_waived", (ok_b3, reason_b3)
    bare_b3 = {"playbook": "B3", "signals": []}
    assert _fast_event_winprob_allowed("SHORT", bare_b3, 0.40, 0.40)[0] is False
    c1 = {"playbook": "C1", "signals": ["break_support", "impulse_down"]}
    ok_c1, reason_c1 = _fast_event_winprob_allowed("SHORT", c1, 0.70, 0.42)
    assert ok_c1 and reason_c1 == "structure_winprob_waived"
    a1_wp = {
        "playbook": "A1",
        "confirmed": True,
        "edge_score": 0.93,
        "signals": ["1h_trend_high_pullback", "ema_bull_align"],
        "features": {"trend_high_pullback_1h": True, "h1_side": "LONG"},
    }
    ok_a1, reason_a1 = _fast_event_winprob_allowed("LONG", a1_wp, 0.4146, 0.50)
    assert not ok_a1 and reason_a1 == "not_structure_book", (ok_a1, reason_a1)
    _ok("structure book waives winprob")

    orch2 = (ROOT / "app/services/brain_strategy_orchestrator.py").read_text(encoding="utf-8")
    if "compute_pullback_entry" not in orch2:
        _fail("orchestrator 未接入回调买入点")
    elif "rows_1h=" not in orch2:
        _fail("orchestrator 未接入 1h 回调入场")
    elif "auto_open_allowed" not in orch2:
        _fail("orchestrator 未接入多空剧本门")
    else:
        _ok("orchestrator pullback entry")


def test_brain_risk_params() -> None:
    from app.services.brain_risk_params import evaluate_brain_risk_params, atr_pct_from_rows
    from app.services.brain_config import (
        BRAIN_SL_MIN_PCT,
        BRAIN_SL_MAX_PCT,
        BRAIN_TP_MIN_PCT,
        BRAIN_TP_MAX_PCT,
        BRAIN_HOLD_MIN_HOURS,
        BRAIN_HOLD_MAX_HOURS,
        BRAIN_TRAIL_ENABLED,
        BRAIN_TRAIL_ACTIVATE_MIN_PCT,
        BRAIN_TRAIL_ACTIVATE_MAX_PCT,
    )
    assert BRAIN_TRAIL_ENABLED is True
    rows = []
    p = 100.0
    for i in range(30):
        p += 0.1
        rows.append({
            "open_price": p - 0.05,
            "high_price": p + 0.8,
            "low_price": p - 0.7,
            "close_price": p,
        })
    atr = atr_pct_from_rows(rows)
    assert atr is not None and atr > 0
    out = evaluate_brain_risk_params(
        playbook="B1", side="LONG", rows_15m=rows, win_prob=0.60, edge_score=0.7,
    )
    assert BRAIN_SL_MIN_PCT <= out["sl_pct"] <= BRAIN_SL_MAX_PCT
    assert BRAIN_TP_MIN_PCT <= out["tp_pct"] <= BRAIN_TP_MAX_PCT
    assert BRAIN_HOLD_MIN_HOURS <= out["hold_hours"] <= BRAIN_HOLD_MAX_HOURS
    assert out["sl_pct"] >= 1.0 and out["tp_pct"] >= 1.0  # 百分点非小数比例
    meta = out["risk_meta"]
    assert BRAIN_TRAIL_ACTIVATE_MIN_PCT <= meta["trail_activate_pct"] <= BRAIN_TRAIL_ACTIVATE_MAX_PCT
    from app.services.brain_config import BRAIN_SL_MIN_PCT as _slmin
    assert _slmin >= 2.5
    fb = evaluate_brain_risk_params(playbook="A1", side="LONG", rows_15m=[])
    assert fb["risk_fallback"] is True
    assert fb["sl_pct"] == 4.5 and fb["tp_pct"] == 8.0
    from app.services.brain_trail_exit import (
        check_brain_trail_lock,
        check_brain_soft_no_follow,
        trail_levels_from_sl_tp,
    )
    assert check_brain_trail_lock(0.01, 0.01) is None  # 未激活
    assert check_brain_trail_lock(0.012, 0.02, activate_pct=1.0, pullback_pct=0.45)
    from app.services.brain_config import (
        BRAIN_SOFT_NO_FOLLOW_ENABLED,
        BRAIN_SL_MAX_PCT,
        BRAIN_SOFT_NO_FOLLOW_MIN_AGE,
        BRAIN_SOFT_NO_FOLLOW_LOSS_PCT,
        BRAIN_SOFT_NO_FOLLOW_MAX_PEAK_PCT,
        BRAIN_MAX_LOSS_USD,
    )
    assert BRAIN_SL_MAX_PCT == 4.5
    assert BRAIN_SOFT_NO_FOLLOW_ENABLED is False
    assert BRAIN_MAX_LOSS_USD == 60.0
    from app.services.brain_trail_exit import check_brain_max_loss_usd
    # soft 关闭：即使满足旧条件也不砍
    assert check_brain_soft_no_follow(-0.015, 0.002, 30 * 60) is None
    assert check_brain_soft_no_follow(-0.02, 0.002, 3600) is None
    assert check_brain_max_loss_usd(-59.9) is None
    assert check_brain_max_loss_usd(-60.0)
    assert check_brain_max_loss_usd(-225.0)
    from app.services.brain_trail_exit import check_brain_5m_adverse
    from app.services.brain_config import (
        BRAIN_ADVERSE_5M_ENABLED,
        BRAIN_ADVERSE_5M_MIN_LOSS_USD,
        BRAIN_ADVERSE_5M_TRAIL_MIN,
    )
    assert BRAIN_ADVERSE_5M_ENABLED is True
    assert BRAIN_ADVERSE_5M_MIN_LOSS_USD == 40.0
    assert BRAIN_ADVERSE_5M_TRAIL_MIN == 4
    from app.services.brain_config import BRAIN_ADVERSE_5M_SKIP_PLAYBOOKS
    assert "A1" in BRAIN_ADVERSE_5M_SKIP_PLAYBOOKS
    assert check_brain_5m_adverse(-15.0, trail_against=5, against=5, favor=0, total=5) is None
    assert check_brain_5m_adverse(-25.0, trail_against=4, against=4, favor=1, total=5) is None  # 未到 40U
    assert check_brain_5m_adverse(-45.0, trail_against=3, against=3, favor=2, total=5) is None  # 连续不足
    assert check_brain_5m_adverse(-45.0, trail_against=4, against=4, favor=1, total=5)
    assert check_brain_5m_adverse(-45.0, trail_against=1, against=4, favor=1, total=5)
    # A1 豁免：即使深度逆势也不 5m 早撤
    assert check_brain_5m_adverse(
        -45.0, trail_against=5, against=5, favor=0, total=5, playbook="A1"
    ) is None
    assert check_brain_5m_adverse(
        -45.0, trail_against=5, against=5, favor=0, total=5, playbook="brain_A1"
    ) is None
    mon2 = (ROOT / "app/services/position_sl_tp_monitor.py").read_text(encoding="utf-8")
    if "check_brain_max_loss_usd" not in mon2:
        _fail("monitor 未接入 brain_max_loss_usd")
    if "structure_loss_cap_reason" not in mon2:
        _fail("monitor 未接入结构仓亏损上限")
    if "losing_long_candle_stop_reason" not in mon2:
        _fail("monitor 未接入亏损阴线止损")
    if "thesis_invalid_decision" not in mon2 or "loss_still_red_reason" not in mon2:
        _fail("monitor 未接入 4 小时仍亏平仓或进场理由失效")
    if "chase_stall_reason" not in mon2:
        _fail("monitor 未接入追高追空企稳平仓")
    if 'thesis_state == "unknown"' in mon2:
        _fail("5 分钟反向 K 线不得再等进场理由未知")
    if "close_spot_mirror_for_futures" not in mon2:
        _fail("monitor 未在 thesis_invalid 时平现货镜像")
    if "_skip_hard_stop" not in mon2 or "load_1h_rows" not in mon2:
        _fail("monitor 未接入牛市无硬SL / 1h 冲高回落")
    if "_check_brain_5m_adverse_exit" not in mon2 or "brain_5m_adverse" not in mon2:
        _fail("monitor 未接入 brain_5m_adverse")
    act8, pull8, _ = trail_levels_from_sl_tp(8.0, 12.0)
    assert act8 <= 1.0  # 宽仓激活≤1.0%，峰1.1%可锁
    assert check_brain_trail_lock(0.006, 0.011, activate_pct=act8, pullback_pct=pull8)
    act_bull, pull_bull, keep_bull = trail_levels_from_sl_tp(8.0, 12.0, bull_long=True)
    assert act_bull >= 2.0 and pull_bull >= 0.8 and keep_bull >= 0.5
    assert check_brain_trail_lock(0.008, 0.013, activate_pct=act_bull, pullback_pct=pull_bull) is None
    assert check_brain_trail_lock(0.015, 0.024, activate_pct=act_bull, pullback_pct=pull_bull)
    act_tight, _, _ = trail_levels_from_sl_tp(2.5, 3.0)
    assert BRAIN_TRAIL_ACTIVATE_MIN_PCT <= act_tight <= BRAIN_TRAIL_ACTIVATE_MAX_PCT
    # 新开仓 SL 不得再评估到 8%
    wide = evaluate_brain_risk_params(
        playbook="A1", side="LONG", atr_pct=5.0, win_prob=0.70, edge_score=0.8,
    )
    assert wide["sl_pct"] <= BRAIN_SL_MAX_PCT
    mon = (ROOT / "app/services/position_sl_tp_monitor.py").read_text(encoding="utf-8")
    if "max_profit_pct" not in mon or "db_peak" not in mon:
        _fail("monitor 未从 DB 恢复 peak")
    else:
        _ok("monitor peak restore from DB")
    _ok("brain_risk_params + trail_exit")


def test_scheduler_brain() -> None:
    src = (ROOT / "app/scheduler.py").read_text(encoding="utf-8")
    if "run_brain_tick" not in src:
        _fail("scheduler 未注册 BRAIN tick")
    else:
        _ok("scheduler brain tick")
    if "every(15).seconds" not in src and "every(15).second" not in src:
        # schedule API is every(15).seconds
        if "15).seconds" not in src:
            _fail("scheduler 未按 15s 调度 BRAIN")
        else:
            _ok("scheduler 15s")
    else:
        _ok("scheduler 15s")
    if "run_explore_round" in src or "run_predict_round" in src:
        _fail("scheduler 仍在调度已下线的 DeepSeek 探索/预测")
    else:
        _ok("scheduler DeepSeek explore/predict offline")


def test_tick_config() -> None:
    from app.services.brain_config import (
        BRAIN_TICK_BATCH_SIZE,
        BRAIN_TICK_INTERVAL_SECONDS,
    )
    assert BRAIN_TICK_BATCH_SIZE == 5
    assert BRAIN_TICK_INTERVAL_SECONDS == 15
    from app.services.brain_strategy_orchestrator import get_brain_live_status, run_brain_tick
    snap = get_brain_live_status()
    assert snap.get("batch_size") == 5
    assert callable(run_brain_tick)
    orch = (ROOT / "app/services/brain_strategy_orchestrator.py").read_text(encoding="utf-8")
    if "load_brain_universe" not in orch:
        _fail("BRAIN 未改扫市值前300")
    else:
        _ok("BRAIN universe market-cap top 300")
    _ok("tick config + live status")


def test_market_regime_page_uses_brain_gates() -> None:
    page = (ROOT / "templates/market_regime.html").read_text(encoding="utf-8")
    js = (ROOT / "static/js/market_regime_page.js").read_text(encoding="utf-8")
    api = (ROOT / "app/api/market_regime_api.py").read_text(encoding="utf-8")
    if "$62,400" in page or "Predict: Flat" in page:
        _fail("行情识别页仍是写死演示")
    if "/api/market-regime/live" not in js:
        _fail("行情识别 JS 未读 /live")
    if "evaluate_big4_gate" not in api or "evaluate_global_daily_regime" not in api:
        _fail("行情识别 API 未接 BRAIN 闸门")
    _ok("行情识别页接 BRAIN Big4 + 日线")


def test_playbook_classify() -> None:
    from app.services.brain_playbook import classify_playbook, extract_features

    # synthetic rising 1h + 15m
    rows_1h = []
    for i in range(180):
        p = 100 + i * 0.15
        rows_1h.append({
            "open_price": p - 0.05, "high_price": p + 0.2,
            "low_price": p - 0.2, "close_price": p, "volume": 1000 + i,
        })
    rows_15m = []
    for i in range(120):
        p = 120 + i * 0.05
        rows_15m.append({
            "open_price": p - 0.02, "high_price": p + 0.08,
            "low_price": p - 0.08, "close_price": p, "volume": 500,
        })
    big4 = {"big4_ok": True, "bias": "LONG"}
    out = classify_playbook(rows_1h, rows_15m, big4=big4, win_prob_long=0.6, win_prob_short=0.4)
    assert "playbook" in out and "signals" in out
    assert isinstance(out["signals"], list)
    _ok(f"playbook classify → {out['playbook']} side={out['side']} n_sig={len(out['signals'])}")


def test_playbook_impulse_c3() -> None:
    from app.services.brain_playbook import classify_playbook

    impulse_1h = []
    p = 100.0
    for i in range(120):
        if i == 119:
            p = 104.0
            vol = 9000
        else:
            p += 0.01
            vol = 1000
        impulse_1h.append({
            "open_price": p - 0.05, "high_price": p + 0.1,
            "low_price": p - 0.1, "close_price": p, "volume": vol,
        })

    impulse_15m = []
    q = 100.0
    for i in range(80):
        if i >= 76:
            q += 0.65
            vol = 2500
        else:
            q += 0.01
            vol = 500
        impulse_15m.append({
            "open_price": q - 0.03, "high_price": q + 0.08,
            "low_price": q - 0.08, "close_price": q, "volume": vol,
        })

    out = classify_playbook(
        impulse_1h,
        impulse_15m,
        big4={"big4_ok": False, "bias": "FLAT", "reason": "big4_weak"},
        win_prob_long=0.6,
        win_prob_short=0.4,
    )
    assert out["playbook"] == "C3", out
    assert out["side"] == "LONG"
    assert "impulse_up" in out["signals"]
    _ok("playbook impulse C3")


def _bar(p: float, vol: float = 500.0, hi: float = 0.08, lo: float = 0.08) -> dict:
    return {
        "open_price": p - 0.02,
        "high_price": p + hi,
        "low_price": p - lo,
        "close_price": p,
        "volume": vol,
    }


def test_playbook_bounce_is_not_a1() -> None:
    from app.services.brain_playbook import classify_playbook
    from app.services.entry_timing import compute_pullback_entry

    rows_1h = []
    p = 100.0
    for i in range(180):
        p += 0.12
        rows_1h.append(_bar(p, vol=1000 + i, hi=0.2, lo=0.2))

    rows_15m = []
    q = 118.0
    for _ in range(96):
        q += 0.04
        rows_15m.append(_bar(q, vol=800, hi=0.08, lo=0.06))
    for _ in range(8):
        q -= 0.35
        rows_15m.append(_bar(q, vol=1600, hi=0.04, lo=0.18))
    dump_low = q
    for _ in range(8):
        q += 0.22
        rows_15m.append(_bar(q, vol=350, hi=0.10, lo=0.03))
    assert q > dump_low

    out = classify_playbook(
        rows_1h,
        rows_15m,
        big4={"big4_ok": True, "bias": "LONG"},
        win_prob_long=0.62,
        win_prob_short=0.40,
    )
    assert "15m_bounce_from_low" in out["signals"], out["signals"]
    assert out["playbook"] != "A1", out
    assert out["side"] != "LONG" or out["playbook"] not in {"A1", "B4"}, out

    bounce_entry = compute_pullback_entry(
        "LONG",
        "A1",
        rows_15m,
        playbook_row={
            "signals": [
                "ema_bull_align", "hh_hl", "15m_higher_low",
                "volume_shrink_pullback", "15m_bounce_from_low",
            ]
        },
        ref_price=rows_15m[-1]["close_price"],
    )
    assert bounce_entry.ready is False, bounce_entry
    assert bounce_entry.reason == "bounce_not_pullback", bounce_entry
    _ok("dump+bounce is not A1 LONG; entry veto bounce_not_pullback")


def test_playbook_real_pullback_still_a1() -> None:
    from app.services.brain_playbook import classify_playbook

    rows_1h = []
    p = 100.0
    for i in range(180):
        p += 0.12
        rows_1h.append(_bar(p, vol=1000 + i, hi=0.2, lo=0.2))

    rows_15m = []
    q = 118.0
    for _ in range(88):
        q += 0.03
        rows_15m.append(_bar(q, vol=800, hi=0.08, lo=0.05))
    window_low = q
    for _ in range(8):
        q += 0.28
        rows_15m.append(_bar(q, vol=900, hi=0.10, lo=0.05))
    peak = q
    floor = peak * 0.985
    for i in range(10):
        q = peak - (peak - floor) * ((i + 1) / 10.0)
        rows_15m.append(_bar(q, vol=260, hi=0.04, lo=0.05))

    out = classify_playbook(
        rows_1h,
        rows_15m,
        big4={"big4_ok": True, "bias": "LONG"},
        win_prob_long=0.62,
        win_prob_short=0.40,
    )
    assert "15m_trend_high_pullback" in out["signals"], out["signals"]
    assert out["playbook"] == "A1", out
    assert out["side"] == "LONG", out
    _ok("real 15m pullback from high still A1")


def test_playbook_pullback_then_bounce_still_a1() -> None:
    """回踩后从回踩低点抬起仍是 A1，不能当成死猫跳否决。"""
    from app.services.brain_playbook import classify_playbook
    from app.services.entry_timing import compute_pullback_entry

    rows_1h = []
    p = 100.0
    for i in range(180):
        p += 0.12
        rows_1h.append(_bar(p, vol=1000 + i, hi=0.2, lo=0.2))

    rows_15m = []
    q = 118.0
    for _ in range(88):
        q += 0.03
        rows_15m.append(_bar(q, vol=800, hi=0.08, lo=0.05))
    for _ in range(8):
        q += 0.28
        rows_15m.append(_bar(q, vol=900, hi=0.10, lo=0.05))
    peak = q
    floor = peak * 0.985
    for i in range(8):
        q = peak - (peak - floor) * ((i + 1) / 8.0)
        rows_15m.append(_bar(q, vol=260, hi=0.04, lo=0.05))
    for _ in range(3):
        q += (peak - floor) * 0.10
        rows_15m.append(_bar(q, vol=280, hi=0.04, lo=0.06))

    out = classify_playbook(
        rows_1h,
        rows_15m,
        big4={"big4_ok": True, "bias": "LONG"},
        win_prob_long=0.62,
        win_prob_short=0.40,
    )
    assert "15m_trend_high_pullback" in out["signals"], out["signals"]
    assert "15m_bounce_from_low" in out["signals"], out["signals"]
    assert out["playbook"] == "A1", out
    assert out["side"] == "LONG", out

    ready_or_wait = compute_pullback_entry(
        "LONG",
        "A1",
        rows_15m,
        playbook_row={"signals": list(out["signals"])},
        ref_price=rows_15m[-1]["close_price"],
    )
    assert ready_or_wait.reason != "bounce_not_pullback", ready_or_wait
    _ok("trend-high pullback then bounce from pull low is still A1")


def _failed_retest_15m() -> list:
    rows = []
    q = 100.0
    for _ in range(40):
        q += 0.02
        rows.append(_bar(q, vol=700, hi=0.06, lo=0.04))
    for _ in range(8):
        q += 0.45
        rows.append(_bar(q, vol=1400, hi=0.12, lo=0.04))
    for _ in range(8):
        q -= 0.28
        rows.append(_bar(q, vol=1100, hi=0.04, lo=0.12))
    for i in range(6):
        q += 0.18
        rows.append(_bar(q, vol=380, hi=0.22 if i == 5 else 0.08, lo=0.03))
    return rows


def test_playbook_failed_retest_is_short() -> None:
    from app.services.brain_playbook import classify_playbook
    from app.services.entry_timing import compute_pullback_entry

    rows_1h = []
    p = 100.0
    for i in range(180):
        p += 0.08
        rows_1h.append(_bar(p, vol=1000 + i, hi=0.2, lo=0.2))
    rows_15m = _failed_retest_15m()

    out = classify_playbook(
        rows_1h,
        rows_15m,
        big4={"big4_ok": True, "bias": "LONG"},
        win_prob_long=0.62,
        win_prob_short=0.40,
    )
    assert "15m_failed_retest" in out["signals"], out["signals"]
    assert out["playbook"] != "A1", out
    assert out["playbook"] == "B3", out
    assert out["side"] == "SHORT", out

    a1_block = compute_pullback_entry(
        "LONG",
        "A1",
        rows_15m,
        playbook_row={"signals": ["ema_bull_align", "hh_hl", "15m_failed_retest"]},
        ref_price=rows_15m[-1]["close_price"],
    )
    assert a1_block.ready is False, a1_block
    assert a1_block.reason == "failed_retest_short", a1_block

    short_wait = compute_pullback_entry(
        "SHORT",
        "B3",
        rows_15m,
        playbook_row={"signals": ["15m_failed_retest", "15m_lower_high"]},
        ref_price=rows_15m[-1]["close_price"],
    )
    assert short_wait.ready is False, short_wait
    assert short_wait.status in {"wait_stall", "missed_high"}, short_wait

    peak = max(float(r["high_price"]) for r in rows_15m[-8:])
    reject_close = peak * (1.0 - 0.0035)
    rows_reject = list(rows_15m) + [{
        "open_price": peak * 0.999,
        "high_price": peak * 1.0004,
        "low_price": reject_close * 0.997,
        "close_price": reject_close,
        "volume": 520,
    }]
    short_ready = compute_pullback_entry(
        "SHORT",
        "B3",
        rows_reject,
        playbook_row={"signals": ["15m_failed_retest", "15m_lower_high", "long_upper_wick"]},
        ref_price=reject_close,
    )
    assert short_ready.ready is True, short_ready
    assert short_ready.status == "exhaustion_ready", short_ready
    _ok("prior high then lower high is B3 SHORT, not A1; reject K still opens")


def test_directional_gate() -> None:
    from app.services.brain_winrate import directional_open_allowed

    ok, reason = directional_open_allowed("LONG", 0.60, 0.50)
    assert ok, reason
    ok2, reason2 = directional_open_allowed("LONG", 0.56, 0.54)
    assert not ok2 and "rel_edge" in reason2
    ok3, _ = directional_open_allowed("SHORT", 0.40, 0.58)
    assert ok3
    _ok("directional_open_allowed")


def test_brain_market_regime() -> None:
    from app.services.brain_market_regime import (
        BEAR_TREND,
        BULL_TREND,
        CRASH_DOWN,
        GLOBAL_DAILY_BEAR_PROBE,
        LOW_VOL_NO_TRADE,
        PANIC_REBOUND,
        TOKEN_DIVERGENCE,
        brain_open_regime_decision,
        classify_global_daily_regime_from_rows,
    )

    a1 = {
        "side": "LONG",
        "playbook": "A1",
        "confirmed": True,
        "edge_score": 0.90,
        "features": {"h1_side": "LONG", "m15_side": "LONG"},
        "signals": ["ema_bull_align", "hh_hl", "15m_higher_low"],
    }
    c3 = {**a1, "playbook": "C3"}
    dec = brain_open_regime_decision(
        big4={"big4_ok": True, "bias": "LONG", "bull_count": 3, "bear_count": 0},
        playbook_row=c3,
        side="LONG",
        playbook="C3",
    )
    assert dec.regime == BULL_TREND and dec.margin_multiplier > 0

    dec2 = brain_open_regime_decision(
        big4={"big4_ok": True, "bias": "SHORT", "bull_count": 0, "bear_count": 3},
        playbook_row=c3,
        side="LONG",
        playbook="C3",
    )
    # Bear tape no longer vetoes a long playbook.
    assert dec2.regime == BEAR_TREND and dec2.margin_multiplier > 0
    assert "direction_open" in dec2.reason

    a1_pull = {
        **a1,
        "signals": list(a1["signals"]) + ["1h_trend_high_pullback"],
        "features": {**a1["features"], "trend_high_pullback_1h": True},
    }
    dec2_ok = brain_open_regime_decision(
        big4={"big4_ok": True, "bias": "SHORT", "bull_count": 0, "bear_count": 3},
        playbook_row={**a1_pull, "playbook": "C3"},
        side="LONG",
        playbook="C3",
    )
    assert dec2_ok.regime == BEAR_TREND and dec2_ok.margin_multiplier > 0
    assert "direction_open" in dec2_ok.reason

    c1 = {
        "side": "SHORT",
        "playbook": "C1",
        "confirmed": True,
        "edge_score": 0.85,
        "features": {"h1_side": "SHORT", "m15_side": "SHORT"},
        "signals": ["crash_spike", "break_support", "volume_expand_down"],
    }
    dec3 = brain_open_regime_decision(
        big4={"big4_ok": True, "bias": "FLAT", "bull_count": 1, "bear_count": 1},
        playbook_row=c1,
        side="SHORT",
        playbook="C1",
    )
    assert dec3.regime in (CRASH_DOWN, TOKEN_DIVERGENCE) and dec3.margin_multiplier > 0

    dec4 = brain_open_regime_decision(
        big4={"big4_ok": False, "bias": "FLAT", "reason": "big4_weak"},
        playbook_row=a1,
        side="LONG",
        playbook="A1",
    )
    assert dec4.regime == LOW_VOL_NO_TRADE and dec4.margin_multiplier == 0

    rebound_short = {
        "side": "SHORT",
        "playbook": "C1",
        "confirmed": True,
        "edge_score": 0.85,
        "features": {"h1_side": "SHORT", "m15_side": "SHORT"},
        "signals": ["crash_spike", "break_support", "long_lower_wick"],
    }
    dec5 = brain_open_regime_decision(
        big4={"big4_ok": True, "bias": "FLAT", "bull_count": 1, "bear_count": 1},
        playbook_row=rebound_short,
        side="SHORT",
        playbook="C1",
    )
    assert dec5.regime == PANIC_REBOUND and dec5.margin_multiplier > 0
    assert "direction_open" in dec5.reason

    def _daily_rows(closes):
        return [
            {
                "open_price": c,
                "high_price": c * 1.01,
                "low_price": c * 0.99,
                "close_price": c,
                "volume": 1000,
            }
            for c in closes
        ]

    bear_closes = [100 - i * 0.45 for i in range(120)]
    global_bear = classify_global_daily_regime_from_rows(
        _daily_rows(bear_closes),
        _daily_rows([80 - i * 0.35 for i in range(120)]),
    )
    assert global_bear["global_regime"] == GLOBAL_DAILY_BEAR_PROBE

    dec6 = brain_open_regime_decision(
        big4={"big4_ok": True, "bias": "LONG", "bull_count": 3, "bear_count": 0},
        playbook_row=c3,
        side="LONG",
        playbook="C3",
        global_regime=global_bear,
    )
    assert dec6.margin_multiplier > 0 and "direction_open" in dec6.reason

    dec6_flat = brain_open_regime_decision(
        big4={"big4_ok": True, "bias": "FLAT", "bull_count": 1, "bear_count": 1},
        playbook_row=c3,
        side="LONG",
        playbook="C3",
        global_regime=global_bear,
    )
    assert dec6_flat.margin_multiplier > 0 and "direction_open" in dec6_flat.reason

    dec6_token = brain_open_regime_decision(
        big4={"big4_ok": True, "bias": "FLAT", "bull_count": 1, "bear_count": 1},
        playbook_row={**a1_pull, "playbook": "C3"},
        side="LONG",
        playbook="C3",
        global_regime=global_bear,
    )
    assert dec6_token.margin_multiplier > 0 and "direction_open" in dec6_token.reason

    b3_exh = {
        "side": "SHORT",
        "playbook": "B3",
        "confirmed": True,
        "edge_score": 0.90,
        "features": {"h1_side": "LONG", "m15_side": "SHORT"},
        "signals": ["pump_spike", "long_upper_wick", "volume_diverge_bear", "exhaustion_up"],
    }
    dec_b3_bull = brain_open_regime_decision(
        big4={"big4_ok": True, "bias": "LONG", "bull_count": 3, "bear_count": 0},
        playbook_row=b3_exh,
        side="SHORT",
        playbook="B3",
    )
    assert dec_b3_bull.margin_multiplier > 0 and "direction_open" in dec_b3_bull.reason

    dec_b3_flat = brain_open_regime_decision(
        big4={"big4_ok": True, "bias": "FLAT", "bull_count": 1, "bear_count": 1},
        playbook_row=b3_exh,
        side="SHORT",
        playbook="B3",
    )
    assert dec_b3_flat.margin_multiplier > 0, dec_b3_flat

    b3_pause = {
        "side": "SHORT",
        "playbook": "B3",
        "confirmed": True,
        "edge_score": 0.90,
        "features": {"h1_side": "LONG", "m15_side": "LONG", "stall_at_high": True},
        "signals": ["pump_spike", "stall_at_high", "15m_stop_new_high", "near_7d_high"],
    }
    dec_b3_pause = brain_open_regime_decision(
        big4={"big4_ok": True, "bias": "LONG", "bull_count": 3, "bear_count": 0},
        playbook_row=b3_pause,
        side="SHORT",
        playbook="B3",
    )
    assert dec_b3_pause.margin_multiplier > 0 and "direction_open" in dec_b3_pause.reason

    dec_c1_vs_big4_long = brain_open_regime_decision(
        big4={"big4_ok": True, "bias": "LONG", "bull_count": 3, "bear_count": 0},
        playbook_row=c1,
        side="SHORT",
        playbook="C1",
        global_regime=global_bear,
    )
    assert (
        dec_c1_vs_big4_long.margin_multiplier > 0
        and "direction_open" in dec_c1_vs_big4_long.reason
    )

    a2_vs_bull = {
        "side": "SHORT",
        "playbook": "A2",
        "confirmed": True,
        "edge_score": 0.90,
        "features": {"h1_side": "SHORT", "m15_side": "SHORT"},
        "signals": ["ema_bear_align", "lh_ll", "15m_lower_high", "ema_reject"],
    }
    dec_a2_bull = brain_open_regime_decision(
        big4={"big4_ok": True, "bias": "LONG", "bull_count": 3, "bear_count": 0},
        playbook_row={**a2_vs_bull, "playbook": "C1"},
        side="SHORT",
        playbook="C1",
    )
    assert dec_a2_bull.margin_multiplier > 0 and "direction_open" in dec_a2_bull.reason

    a2 = {
        "side": "SHORT",
        "playbook": "A2",
        "confirmed": True,
        "edge_score": 0.86,
        "features": {"h1_side": "SHORT", "m15_side": "SHORT"},
        "signals": ["ema_bear_align", "lh_ll", "15m_lower_high", "ema_reject"],
    }
    dec7 = brain_open_regime_decision(
        big4={"big4_ok": True, "bias": "FLAT", "bull_count": 1, "bear_count": 1},
        playbook_row={**a2, "playbook": "C1"},
        side="SHORT",
        playbook="C1",
        global_regime=global_bear,
    )
    assert dec7.margin_multiplier > 0 and "direction_open" in dec7.reason

    c3_impulse = {
        "side": "LONG",
        "playbook": "C3",
        "confirmed": True,
        "edge_score": 0.95,
        "features": {"h1_side": "LONG", "m15_side": "LONG"},
        "signals": ["h1_breakout_up", "impulse_up", "pump_spike"],
    }
    dec8 = brain_open_regime_decision(
        big4={"big4_ok": False, "bias": "FLAT", "reason": "big4_weak"},
        playbook_row=c3_impulse,
        side="LONG",
        playbook="C3",
        global_regime=global_bear,
    )
    assert dec8.margin_multiplier > 0 and "direction_open" in dec8.reason

    dec8b = brain_open_regime_decision(
        big4={"big4_ok": True, "bias": "LONG", "bull_count": 3, "bear_count": 0},
        playbook_row=c3_impulse,
        side="LONG",
        playbook="C3",
    )
    assert dec8b.margin_multiplier > 0 and "direction_open" in dec8b.reason

    b3_exhaustion = {
        "side": "SHORT",
        "playbook": "B3",
        "confirmed": True,
        "edge_score": 0.86,
        "features": {"h1_side": "LONG", "m15_side": "SHORT"},
        "signals": ["pump_spike", "long_upper_wick", "volume_diverge_bear", "exhaustion_up"],
    }
    dec9 = brain_open_regime_decision(
        big4={"big4_ok": False, "bias": "FLAT", "reason": "big4_weak"},
        playbook_row=b3_exhaustion,
        side="SHORT",
        playbook="B3",
        global_regime=global_bear,
    )
    assert dec9.margin_multiplier > 0 and "direction_open" in dec9.reason

    _ok("brain_market_regime")


def test_orchestrator_syntax() -> None:
    for rel in (
        "app/services/brain_config.py",
        "app/services/brain_market_regime.py",
        "app/services/brain_risk_params.py",
        "app/services/brain_trail_exit.py",
        "app/services/brain_wick.py",
        "app/services/brain_market_analyzer.py",
        "app/services/brain_winrate.py",
        "app/services/brain_playbook.py",
        "app/services/brain_opportunity_store.py",
        "app/services/brain_strategy_orchestrator.py",
        "app/services/entry_timing.py",
        "app/services/structure_swing_exit.py",
        "app/services/position_sl_tp_monitor.py",
        "app/services/smart_exit_optimizer.py",
        "app/trading/futures_trading_engine.py",
        "smart_trader_service.py",
    ):
        path = ROOT / rel
        ast.parse(path.read_text(encoding="utf-8"))
        _ok(f"syntax {rel}")


def test_entry_timing_pullback() -> None:
    from app.services.entry_timing import compute_pullback_entry

    bars = []
    p = 100.0
    for i in range(36):
        p += 0.02
        bars.append({
            "open_price": p - 0.01,
            "high_price": p + 0.03,
            "low_price": p - 0.02,
            "close_price": p,
            "volume": 800,
        })
    spike = p
    for i in range(4):
        spike += 0.55
        bars.append({
            "open_price": spike - 0.10,
            "high_price": spike + 0.12,
            "low_price": spike - 0.08,
            "close_price": spike,
            "volume": 2800,
        })
    chase = compute_pullback_entry(
        "LONG", "C3", bars,
        playbook_row={"signals": ["impulse_up", "h1_breakout_up", "break_resistance"]},
        ref_price=bars[-1]["close_price"],
    )
    assert chase.ready is False, chase
    assert chase.status in {"wait_pullback", "wait_bounce"}, chase

    pull = list(bars)
    peak = pull[-1]["close_price"]
    for i, frac in enumerate((0.25, 0.45, 0.62, 0.72, 0.78)):
        p = peak - (peak - 101.30) * frac
        pull.append({
            "open_price": p + 0.04,
            "high_price": p + 0.05,
            "low_price": p - 0.03,
            "close_price": p,
            "volume": 350,
        })
    ready = compute_pullback_entry(
        "LONG", "C3", pull,
        playbook_row={"signals": ["break_resistance", "volume_shrink_pullback", "15m_higher_low"]},
        ref_price=pull[-1]["close_price"],
    )
    assert ready.ready is True, ready
    assert ready.status == "pullback_ready"

    grind = []
    g = 100.0
    for _ in range(40):
        g += 0.04
        grind.append({
            "open_price": g - 0.01,
            "high_price": g + 0.03,
            "low_price": g - 0.02,
            "close_price": g,
            "volume": 900,
        })
    a1_chase = compute_pullback_entry(
        "LONG", "A1", grind,
        playbook_row={"signals": ["ema_bull_align", "hh_hl", "15m_higher_low"]},
        ref_price=grind[-1]["close_price"],
    )
    assert a1_chase.ready is False, a1_chase
    assert a1_chase.status == "wait_pullback"

    shallow = list(grind)
    peak_g = shallow[-1]["close_price"]
    px = peak_g * 0.9955
    shallow.append({
        "open_price": peak_g - 0.02,
        "high_price": peak_g + 0.01,
        "low_price": px - 0.02,
        "close_price": px,
        "volume": 400,
    })
    a1_shallow = compute_pullback_entry(
        "LONG", "A1", shallow,
        playbook_row={"signals": ["ema_bull_align", "hh_hl", "15m_higher_low", "volume_shrink_pullback"]},
        ref_price=px,
    )
    assert a1_shallow.ready is False, a1_shallow
    assert a1_shallow.status in {"wait_pullback", "wait_bounce"}, a1_shallow

    a1_ready = compute_pullback_entry(
        "LONG", "A1", pull,
        playbook_row={"signals": ["ema_bull_align", "hh_hl", "volume_shrink_pullback", "15m_higher_low", "15m_trend_high_pullback"]},
        ref_price=pull[-1]["close_price"],
    )
    assert a1_ready.ready is True, a1_ready
    assert a1_ready.status == "pullback_ready"

    stall = compute_pullback_entry(
        "LONG", "A1", pull,
        playbook_row={
            "signals": [
                "ema_bull_align", "volume_shrink_pullback",
                "15m_stop_new_high", "15m_lower_high", "top_callback",
            ]
        },
        ref_price=pull[-1]["close_price"],
    )
    assert stall.ready is False, stall
    assert stall.reason == "stall_high_not_pullback", stall
    _ok("entry timing waits for C3 pullback then arms the limit")


def _pump_bars() -> list:
    bars = []
    p = 100.0
    for _ in range(36):
        p += 0.02
        bars.append({
            "open_price": p - 0.01,
            "high_price": p + 0.03,
            "low_price": p - 0.02,
            "close_price": p,
            "volume": 800,
        })
    for _ in range(4):
        p += 0.55
        bars.append({
            "open_price": p - 0.10,
            "high_price": p + 0.12,
            "low_price": p - 0.08,
            "close_price": p,
            "volume": 2800,
        })
    return bars, p


def test_entry_timing_exhaustion_short() -> None:
    from app.services.entry_timing import compute_pullback_entry

    bars, peak = _pump_bars()
    bars.append({
        "open_price": peak - 0.02,
        "high_price": peak + 0.45,
        "low_price": peak - 0.15,
        "close_price": peak - 0.08,
        "volume": 900,
    })
    ready = compute_pullback_entry(
        "SHORT", "B3", bars,
        playbook_row={"signals": ["pump_spike", "exhaustion_up", "long_upper_wick", "volume_diverge_bear"]},
        ref_price=bars[-1]["close_price"],
    )
    assert ready.ready is True, ready
    assert ready.status == "exhaustion_ready"
    assert ready.mode == "exhaustion"
    assert ready.limit_price is not None and ready.limit_price > bars[-1]["close_price"]

    accel, p = _pump_bars()
    accel.append({
        "open_price": p - 0.05,
        "high_price": p + 0.50,
        "low_price": p - 0.06,
        "close_price": p + 0.48,
        "volume": 3600,
    })
    waiting = compute_pullback_entry(
        "SHORT", "B3", accel,
        playbook_row={"signals": ["pump_spike"]},
        ref_price=accel[-1]["close_price"],
    )
    assert waiting.ready is False, waiting
    assert waiting.status in {"wait_stall", "invalidated"}, waiting

    dumped, peak2 = _pump_bars()
    dumped.append({
        "open_price": peak2 - 0.02,
        "high_price": peak2 + 0.20,
        "low_price": peak2 - 0.10,
        "close_price": peak2 - 0.08,
        "volume": 900,
    })
    dump_px = dumped[-1]["close_price"]
    for _ in range(4):
        dump_px -= 0.55
        dumped.append({
            "open_price": dump_px + 0.08,
            "high_price": dump_px + 0.10,
            "low_price": dump_px - 0.06,
            "close_price": dump_px,
            "volume": 1200,
        })
    missed = compute_pullback_entry(
        "SHORT", "B3", dumped,
        playbook_row={"signals": ["exhaustion_up", "long_upper_wick"]},
        ref_price=dumped[-1]["close_price"],
    )
    assert missed.ready is False, missed
    assert missed.status == "missed_high", missed

    sitting, peak3 = _pump_bars()
    tagged = max(b["high_price"] for b in sitting[-8:])
    sitting.append({
        "open_price": tagged - 0.02,
        "high_price": tagged,
        "low_price": tagged - 0.04,
        "close_price": tagged,
        "volume": 900,
    })
    waiting_cb = compute_pullback_entry(
        "SHORT", "B3", sitting,
        playbook_row={"signals": ["pump_spike", "long_upper_wick", "volume_diverge_bear", "exhaustion_up"]},
        ref_price=sitting[-1]["close_price"],
    )
    assert waiting_cb.ready is False, waiting_cb
    assert waiting_cb.status in {"wait_stall", "invalidated"}, waiting_cb

    pause, peak4 = _pump_bars()
    pause.append({
        "open_price": peak4 - 0.02,
        "high_price": peak4 + 0.05,
        "low_price": peak4 - 0.08,
        "close_price": peak4 - 0.03,
        "volume": 1100,
    })
    premature = compute_pullback_entry(
        "SHORT", "B3", pause,
        playbook_row={"signals": ["pump_spike", "stall_at_high", "15m_stop_new_high", "near_7d_high"]},
        ref_price=pause[-1]["close_price"],
    )
    assert premature.ready is False, premature
    assert premature.status in {"wait_stall", "invalidated"}, premature
    _ok("entry timing sells B3 first callback off the high, waits if still extending or no callback yet")


def test_entry_timing_c1_follow() -> None:
    from app.services.entry_timing import compute_pullback_entry

    bars = []
    for _ in range(48):
        bars.append({
            "open_price": 99.98,
            "high_price": 100.06,
            "low_price": 99.90,
            "close_price": 100.00,
            "volume": 700,
        })
    px = 100.0
    for _ in range(4):
        px -= 0.45
        bars.append({
            "open_price": px + 0.10,
            "high_price": px + 0.12,
            "low_price": px - 0.08,
            "close_price": px,
            "volume": 2600,
        })
    ready = compute_pullback_entry(
        "SHORT", "C1", bars,
        playbook_row={"signals": ["break_support", "volume_expand_down", "crash_spike", "impulse_down"]},
        ref_price=bars[-1]["close_price"],
    )
    assert ready.ready is True, ready
    assert ready.status == "breakdown_ready"
    assert ready.mode == "follow"
    assert ready.limit_price is not None and ready.limit_price > bars[-1]["close_price"]
    _ok("entry timing follows a fresh C1 breakdown instead of waiting for a bounce")


def test_entry_timing_a2_b2_wait_for_reject() -> None:
    from app.services.entry_timing import compute_pullback_entry

    dump = []
    px = 108.0
    for _ in range(40):
        px -= 0.06
        dump.append({
            "open_price": px + 0.03,
            "high_price": px + 0.05,
            "low_price": px - 0.02,
            "close_price": px,
            "volume": 900,
        })
    a2_dump = compute_pullback_entry(
        "SHORT", "A2", dump,
        playbook_row={"signals": ["ema_bear_align", "lh_ll", "volume_shrink_pullback", "15m_lower_high"]},
        ref_price=dump[-1]["close_price"],
    )
    assert a2_dump.ready is False, a2_dump

    bounce = list(dump)
    p = bounce[-1]["close_price"]
    for _ in range(3):
        p += 0.10
        bounce.append({
            "open_price": p - 0.04,
            "high_price": p + 0.01,
            "low_price": p - 0.05,
            "close_price": p,
            "volume": 400,
        })
    a2_no_reject = compute_pullback_entry(
        "SHORT", "A2", bounce,
        playbook_row={"signals": ["ema_bear_align", "lh_ll", "volume_shrink_pullback", "15m_lower_high"]},
        ref_price=bounce[-1]["close_price"],
    )
    assert a2_no_reject.ready is False, a2_no_reject

    reject = list(bounce)
    mid = reject[-1]["close_price"]
    reject.append({
        "open_price": mid + 0.01,
        "high_price": mid + 0.18,
        "low_price": mid - 0.06,
        "close_price": mid - 0.02,
        "volume": 500,
    })
    a2_ready = compute_pullback_entry(
        "SHORT", "A2", reject,
        playbook_row={"signals": ["ema_bear_align", "lh_ll", "ema_reject", "long_upper_wick"]},
        ref_price=reject[-1]["close_price"],
    )
    assert a2_ready.ready is True, a2_ready
    assert a2_ready.status == "pullback_ready"

    b2_dump = compute_pullback_entry(
        "SHORT", "B2", dump,
        playbook_row={"signals": ["break_support", "volume_expand_down", "ema_bear_align"]},
        ref_price=dump[-1]["close_price"],
    )
    assert b2_dump.ready is False, b2_dump
    assert b2_dump.reason == "need_bounce_before_fail"

    b2_bounce = list(dump)
    q = b2_bounce[-1]["close_price"]
    for _ in range(5):
        q += 0.18
        b2_bounce.append({
            "open_price": q - 0.04,
            "high_price": q + 0.02,
            "low_price": q - 0.05,
            "close_price": q,
            "volume": 400,
        })
    fail = list(b2_bounce)
    fail.append({
        "open_price": b2_bounce[-1]["close_price"],
        "high_price": b2_bounce[-1]["close_price"] + 0.04,
        "low_price": dump[-1]["close_price"] - 0.08,
        "close_price": dump[-1]["close_price"] - 0.05,
        "volume": 2200,
    })
    b2_ready = compute_pullback_entry(
        "SHORT", "B2", fail,
        playbook_row={"signals": ["break_support", "ema_reject", "15m_lower_high", "long_upper_wick"]},
        ref_price=fail[-1]["close_price"],
    )
    assert b2_ready.ready is True, b2_ready
    assert b2_ready.status == "breakdown_ready"
    _ok("A2/B2 wait for a bounce reject; do not short the first dump bar")


def test_entry_timing_c3_midline_follow() -> None:
    from app.services.entry_timing import compute_pullback_entry

    bars = []
    p = 100.0
    for _ in range(48):
        bars.append({
            "open_price": p - 0.01,
            "high_price": p + 0.04,
            "low_price": p - 0.03,
            "close_price": p,
            "volume": 600,
        })
        p += 0.01
    p += 0.50
    bars.append({
        "open_price": p - 0.08,
        "high_price": p + 0.10,
        "low_price": p - 0.06,
        "close_price": p,
        "volume": 2400,
    })
    sigs = ["impulse_up", "h1_breakout_up", "break_resistance", "volume_expand_up"]
    brain = compute_pullback_entry(
        "LONG", "C3", bars,
        playbook_row={"signals": sigs},
        ref_price=bars[-1]["close_price"],
    )
    assert brain.ready is False, brain
    follow = compute_pullback_entry(
        "LONG", "C3", bars,
        playbook_row={"signals": sigs},
        ref_price=bars[-1]["close_price"],
        follow_breakout=True,
    )
    assert follow.ready is True, follow
    assert follow.status == "breakout_ready"

    blow = compute_pullback_entry(
        "LONG", "C3", bars,
        playbook_row={"signals": sigs + ["rsi_extreme_high", "near_7d_high"]},
        ref_price=bars[-1]["close_price"],
        follow_breakout=True,
    )
    assert blow.ready is False, blow
    assert blow.status == "chase_blowoff", blow

    chase = []
    q = 100.0
    for _ in range(48):
        chase.append({
            "open_price": q - 0.01,
            "high_price": q + 0.04,
            "low_price": q - 0.03,
            "close_price": q,
            "volume": 600,
        })
        q += 0.01
    for _ in range(8):
        q += 0.40
        chase.append({
            "open_price": q - 0.08,
            "high_price": q + 0.10,
            "low_price": q - 0.06,
            "close_price": q,
            "volume": 2400,
        })
    missed = compute_pullback_entry(
        "LONG", "C3", chase,
        playbook_row={"signals": sigs},
        ref_price=chase[-1]["close_price"],
        follow_breakout=True,
    )
    assert missed.ready is False, missed
    assert missed.status == "missed_break", missed
    _ok("midline C3 follows a fresh break; blowoff/extended chase blocked; BRAIN C3 still waits")


def test_rsi_entry_timing() -> None:
    from app.services.entry_timing import long_rsi_entry_ok, short_exhaustion_rsi_ok

    hot = [100.0 + i * 0.6 for i in range(40)]
    ok, why = long_rsi_entry_ok(hot, [])
    assert ok is False and "rsi_still_hot" in why, (ok, why)

    cooled = list(hot)
    last = cooled[-1]
    for i in range(1, 10):
        cooled.append(last - i * 0.9)
    ok2, why2 = long_rsi_entry_ok(cooled, [])
    assert ok2 is True, (ok2, why2)

    falling = [80.0 - i * 0.8 for i in range(40)]
    sok, swhy = short_exhaustion_rsi_ok(falling, [])
    assert sok is False and "rsi_already_oversold" in swhy, (sok, swhy)

    rising = [100.0 + i * 0.7 for i in range(40)]
    rok, rwhy = short_exhaustion_rsi_ok(rising, [])
    assert rok is False and "rsi_still_rising" in rwhy, (rok, rwhy)

    turned = list(rising)
    peak = turned[-1]
    for i in range(1, 6):
        turned.append(peak - i * 1.2)
    tok, twhy = short_exhaustion_rsi_ok(turned, ["rsi_15m_turn_down"])
    assert tok is True, (tok, twhy)
    _ok("15m RSI gates long-hot / short-rising timing")


def test_thesis_invalid_exit() -> None:
    from datetime import datetime, timedelta

    from app.services.spot_paper_mirror import spot_reason_links_futures
    from app.services.structure_swing_exit import (
        THESIS_INVALID_MIN_HOLD_HOURS,
        thesis_invalid_decision,
    )

    assert THESIS_INVALID_MIN_HOLD_HOURS == 1.0
    held = THESIS_INVALID_MIN_HOLD_HOURS * 3600.0
    clock = datetime(2026, 11, 16, 12, 0, 0)

    def hours(closes):
        start = clock - timedelta(hours=len(closes))
        rows = []
        for i, close in enumerate(closes):
            rows.append({
                "open_price": close,
                "high_price": close,
                "low_price": close,
                "close_price": close,
                "open_time": start + timedelta(hours=i),
            })
        return rows

    rising = [100 + i * 0.4 for i in range(12)]
    state, reason = thesis_invalid_decision(
        "A1", "LONG", 0.01, rows_1h=hours(rising), now=clock, age_s=held,
    )
    assert state == "hold" and reason is None, (state, reason)

    falling = [100, 100, 100, 100] + [100 - i * 1.2 for i in range(8)]
    state, reason = thesis_invalid_decision(
        "A1", "LONG", 0.015, rows_1h=hours(falling), now=clock, age_s=held,
    )
    assert state == "exit" and "thesis_invalid:A1:1h_slope_still_falling" in (reason or ""), (state, reason)
    state, reason = thesis_invalid_decision(
        "A1", "LONG", 0.015, rows_1h=hours(falling), now=clock, age_s=held - 1,
    )
    assert state == "hold" and reason is None, (state, reason)
    state, reason = thesis_invalid_decision(
        "A1", "LONG", 0.015, rows_1h=hours(falling), now=clock, age_s=30,
    )
    assert state == "hold" and reason is None, (state, reason)

    state, reason = thesis_invalid_decision(
        "A1", "LONG", 0.022, rows_1h=hours(falling), now=clock, age_s=held,
    )
    assert state == "exit" and "thesis_invalid:A1" in (reason or ""), (state, reason)
    state, reason = thesis_invalid_decision(
        "A1", "LONG", 0.042, rows_1h=hours(falling), now=clock, age_s=held,
    )
    assert state == "hold" and reason is None, (state, reason)

    steep = [100, 100, 100, 100, 100, 108, 112, 116, 120, 124, 128, 130]
    state, reason = thesis_invalid_decision(
        "A1", "LONG", 0.018, rows_1h=hours(steep), now=clock, age_s=held,
    )
    assert state == "hold", (state, reason)

    state, reason = thesis_invalid_decision(
        "A2", "SHORT", 0.01, rows_1h=hours(rising), now=clock, age_s=held,
    )
    assert state == "exit" and (reason or "").startswith("thesis_invalid:A2:"), (state, reason)
    state, reason = thesis_invalid_decision(
        "A2", "SHORT", 0.01, rows_1h=hours(falling), now=clock, age_s=held,
    )
    assert state == "hold", (state, reason)

    state, reason = thesis_invalid_decision(
        "A1", "LONG", 0.01, rows_1h=hours([100, 101, 102]), now=clock, age_s=held,
    )
    assert state == "unknown" and reason is None, (state, reason)

    forming = hours(rising)
    forming.append({
        "open_price": 40, "high_price": 40, "low_price": 30, "close_price": 30,
        "open_time": clock,
    })
    state, reason = thesis_invalid_decision(
        "A1", "LONG", 0.01, rows_1h=forming, now=clock, age_s=held,
    )
    assert state == "hold", (state, reason)

    bars = []
    start = clock - timedelta(minutes=15 * 20)
    for i in range(20):
        px = 100.0 if i < 12 else 110.0
        close = 99.0 if i == 19 else px
        high = 110.0 if i >= 12 else 100.0
        bars.append({
            "open_price": px,
            "high_price": high,
            "low_price": min(px, close) * 0.99,
            "close_price": close,
            "open_time": start + timedelta(minutes=15 * i),
        })
    state, reason = thesis_invalid_decision(
        "C3", "LONG", 0.01, rows_15m=bars, now=clock, age_s=held,
    )
    assert state == "exit" and "breakout_reclaimed" in (reason or ""), (state, reason)
    state, reason = thesis_invalid_decision(
        "C3", "LONG", 0.01, rows_15m=bars, now=clock, age_s=60,
    )
    assert state == "hold" and reason is None, (state, reason)
    for row in bars:
        row["close_price"] = 110.0
    state, reason = thesis_invalid_decision(
        "C3", "LONG", 0.01, rows_15m=bars, now=clock, age_s=held,
    )
    assert state == "hold", (state, reason)

    exh = []
    start = clock - timedelta(minutes=15 * 12)
    for i in range(12):
        close = 102.0 if i == 11 else 100.0
        high = 102.5 if i == 11 else 101.0
        exh.append({
            "open_price": 100.0,
            "high_price": high,
            "low_price": 99.0,
            "close_price": close,
            "open_time": start + timedelta(minutes=15 * i),
        })
    state, reason = thesis_invalid_decision(
        "B3", "SHORT", 0.005, rows_15m=exh, now=clock, age_s=0,
    )
    assert state == "hold" and reason is None, (state, reason)
    state, reason = thesis_invalid_decision(
        "B3", "SHORT", 0.005, rows_15m=exh, now=clock, age_s=held,
    )
    assert state == "exit" and "new_high_accepted" in (reason or ""), (state, reason)
    state, reason = thesis_invalid_decision(
        "C4", "SHORT", 0.030, rows_15m=exh, now=clock, age_s=held,
    )
    assert state == "exit" and "new_high_accepted" in (reason or ""), (state, reason)
    state, reason = thesis_invalid_decision(
        "C4", "SHORT", 0.045, rows_15m=exh, now=clock, age_s=held,
    )
    assert state == "hold" and reason is None, (state, reason)

    from app.services.close_reason_text import explain_close_reason
    cn = explain_close_reason("thesis_invalid:A1:1h_slope_still_falling")
    assert cn.startswith("进场理由失效：A1"), cn
    assert "转跌" in cn
    assert explain_close_reason("structure_loss_cap:-200") == "浮亏达到200U，平仓"
    assert explain_close_reason("loss_4h_still_red:-30") == "持仓超过4小时仍亏损，平仓"
    assert explain_close_reason("loss_8h_still_red:-30") == "持仓超过8小时仍亏损，平仓"
    assert explain_close_reason("loss_2h_15m_yin:3") == "开仓满2小时，15分钟已收盘连续3根阴线"
    assert explain_close_reason("loss_2h_15m_against:3") == "开仓满2小时，15分钟已收盘连续3根阳线"
    assert explain_close_reason("loss_2h_15m_us_yin:2") == "美股开仓满2小时，最近3根15分钟里有2根阴线"
    assert explain_close_reason("loss_2h_15m_us_against:2") == "美股开仓满2小时，最近3根15分钟里有2根阳线"
    assert explain_close_reason("loss_2h_5m_yin:3") == "开仓满2小时，5分钟已收盘连续3根阴线"
    assert explain_close_reason("loss_2h_5m_against:3") == "开仓满2小时，5分钟已收盘连续3根阳线"
    assert explain_close_reason("loss_2h_5m_us_yin:2") == "美股开仓满2小时，最近3根5分钟里有2根阴线"
    assert explain_close_reason("loss_2h_5m_us_against:2") == "美股开仓满2小时，最近3根5分钟里有2根阳线"
    assert explain_close_reason("chase_stalled:C3") == "追高后满2小时行情企稳，先平仓"
    assert explain_close_reason("chase_stalled:C1") == "追空后满2小时行情企稳，先平仓"
    assert explain_close_reason("structure_profit_keep:peak=3%") == "峰值超过4.00%后回撤1.80个点，锁定利润"
    assert explain_close_reason(cn) == cn

    from app.services.structure_swing_exit import chase_stall_reason

    def _m15(closes, highs, lows, start):
        return [
            {
                "open_time": start + timedelta(minutes=15 * i),
                "open": closes[i],
                "high": highs[i],
                "low": lows[i],
                "close": closes[i],
            }
            for i in range(len(closes))
        ]

    flat_start = clock - timedelta(minutes=15 * 8)
    flat_px = [100.0, 100.1, 100.05, 100.2, 100.15, 100.1, 100.18, 100.12]
    flat_hi = [100.25, 100.3, 100.2, 100.35, 100.28, 100.22, 100.3, 100.2]
    flat_lo = [99.8, 99.9, 99.85, 99.95, 99.9, 99.88, 99.92, 99.9]
    flat_rows = _m15(flat_px, flat_hi, flat_lo, flat_start)
    assert chase_stall_reason("C3", "LONG", flat_rows, age_s=1.9 * 3600, now=clock) is None
    assert chase_stall_reason("A1", "LONG", flat_rows, age_s=3 * 3600, now=clock) is None
    assert chase_stall_reason("B3", "SHORT", flat_rows, age_s=3 * 3600, now=clock) is None
    assert chase_stall_reason("C3", "LONG", flat_rows, age_s=2 * 3600, now=clock) == "chase_stalled:C3"
    assert chase_stall_reason("C1", "SHORT", flat_rows, age_s=2.5 * 3600, now=clock) == "chase_stalled:C1"
    rising_px = [100, 100.4, 100.8, 101.2, 101.8, 102.4, 103.0, 103.6]
    rising_hi = [p + 0.2 for p in rising_px]
    rising_lo = [p - 0.2 for p in rising_px]
    rising_rows = _m15(rising_px, rising_hi, rising_lo, flat_start)
    assert chase_stall_reason("C3", "LONG", rising_rows, age_s=3 * 3600, now=clock) is None
    falling_px = [100, 99.6, 99.2, 98.8, 98.3, 97.8, 97.2, 96.6]
    falling_hi = [p + 0.15 for p in falling_px]
    falling_lo = [p - 0.25 for p in falling_px]
    falling_rows = _m15(falling_px, falling_hi, falling_lo, flat_start)
    assert chase_stall_reason("C1", "SHORT", falling_rows, age_s=3 * 3600, now=clock) is None
    forming = list(flat_rows) + [{
        "open_time": clock - timedelta(minutes=5),
        "open": 103.0, "high": 104.0, "low": 102.5, "close": 103.8,
    }]
    assert chase_stall_reason("C3", "LONG", forming, age_s=2 * 3600, now=clock) == "chase_stalled:C3"

    assert spot_reason_links_futures("mirror brain_swing A1 futures_pid=12 | hi", 12)
    assert not spot_reason_links_futures("mirror brain_swing A1 futures_pid=123 | hi", 12)
    assert not spot_reason_links_futures("no link", 12)
    mon_txt = (ROOT / "app/services/position_sl_tp_monitor.py").read_text(encoding="utf-8")
    if "THESIS_INVALID_MIN_HOLD_HOURS" not in mon_txt:
        _fail("monitor 未要求进场理由失效至少持仓1小时")
    _ok("thesis invalid waits 1h, then exits before the 4% lock and leaves steep trends")


def test_structure_swing_exit() -> None:
    from app.services.entry_timing import compute_structure_exit
    from app.services.structure_swing_exit import (
        check_structure_swing_exit,
        uses_structure_swing_hold,
    )

    assert uses_structure_swing_hold("brain_swing") is True
    assert uses_structure_swing_hold("midline_short") is True
    assert uses_structure_swing_hold("deepseek_explore") is False

    bars, peak = _pump_bars()
    bars.append({
        "open_price": peak - 0.02,
        "high_price": peak + 0.45,
        "low_price": peak - 0.15,
        "close_price": peak - 0.08,
        "volume": 900,
    })
    pb = {"signals": ["pump_spike", "exhaustion_up", "long_upper_wick", "volume_diverge_bear"]}
    px = bars[-1]["close_price"]
    sell = compute_structure_exit("LONG", bars, playbook_row=pb, ref_price=px)
    assert sell.ready is True, sell
    assert sell.status == "exhaustion_ready", sell
    assert check_structure_swing_exit(
        "LONG", bars, peak_pct=0.002, age_s=3600, ref_price=px, playbook_row=pb,
    ) is None
    assert check_structure_swing_exit(
        "LONG", bars, peak_pct=0.012, age_s=60, ref_price=px, playbook_row=pb,
    ) is None
    hit = check_structure_swing_exit(
        "LONG", bars, peak_pct=0.020, age_s=30 * 60, ref_price=px, playbook_row=pb,
    )
    assert hit and hit.startswith("structure_sell_high"), hit

    from app.services.structure_swing_exit import check_structure_profit_lock
    assert check_structure_profit_lock(0.006, 0.012, 1800) is None
    crumb = check_structure_profit_lock(
        0.008, 0.012, 1800, structure_status="missed_high",
    )
    assert crumb is None, crumb
    missed = check_structure_profit_lock(
        0.020, 0.022, 1800, structure_status="missed_high",
    )
    assert missed and missed.startswith("structure_missed_take"), missed
    follow_missed = check_structure_profit_lock(
        0.020, 0.022, 1800, structure_status="missed_low",
        playbook_row={"playbook": "C1"},
    )
    assert follow_missed is None, follow_missed
    assert check_structure_profit_lock(-0.002, 0.012, 1800) is None
    gave = check_structure_profit_lock(-0.002, 0.025, 1800)
    assert gave is None, gave
    gave_full = check_structure_profit_lock(-0.002, 0.042, 1800)
    assert gave_full and gave_full.startswith("structure_profit_to_loss"), gave_full
    early_trail = check_structure_profit_lock(0.016, 0.026, 1800, leverage=5)
    assert early_trail is None, early_trail
    # A 3% peak is not a full move. Hold it.
    early_peak = check_structure_profit_lock(0.0180, 0.0301, 2 * 3600 + 8 * 60, leverage=5)
    assert early_peak is None, early_peak
    # 4.20% peak, 1.80pp giveback locks. A smaller giveback stays open.
    kept = check_structure_profit_lock(0.0240, 0.0420, 3 * 3600, leverage=5)
    assert kept and kept.startswith("structure_profit_keep"), kept
    still_on = check_structure_profit_lock(0.0350, 0.0420, 1800, leverage=5)
    assert still_on is None, still_on
    bled = check_structure_profit_lock(0.0200, 0.0420, 1800, leverage=5)
    assert bled and bled.startswith("structure_profit_keep"), bled
    trail = check_structure_profit_lock(0.042, 0.052, 1800, leverage=5)
    assert trail and trail.startswith("structure_trail_"), trail
    low_lev = check_structure_profit_lock(0.042, 0.052, 1800, leverage=2)
    assert low_lev is None, low_lev
    assert check_structure_profit_lock(0.006, 0.006, 5 * 3600) is None
    # BSB 2026-10-23: first print of +1.5% after 7h is still the position high.
    # The clock must not sell it before a 1h giveback or a 2.20% pullback.
    at_high = check_structure_profit_lock(0.0152, 0.0152, 7.2 * 3600)
    assert at_high is None, at_high
    still_green = check_structure_profit_lock(0.0175, 0.0175, 7.6 * 3600)
    assert still_green is None, still_green
    loser = check_structure_profit_lock(-0.012, 0.002, 5 * 3600)
    assert loser is None, loser

    old_high = []
    for i in range(28):
        old_high.append({
            "open_price": 108.0,
            "high_price": 110.0,
            "low_price": 107.0,
            "close_price": 109.0,
            "volume": 800,
        })
    old_high.append({
        "open_price": 104.0,
        "high_price": 105.0,
        "low_price": 99.0,
        "close_price": 100.0,
        "volume": 700,
    })
    # +2% from entry, still ~8% under the pre-entry high. That high is the buy, not a sell.
    held = check_structure_swing_exit(
        "LONG", [], peak_pct=0.020, age_s=3 * 3600, ref_price=100.0,
        pnl_pct=0.020, rows_1h=old_high,
    )
    assert held is None, held
    # Same old high, but this position's own peak traded it, then left it while still green.
    missed_own = check_structure_swing_exit(
        "LONG", [], peak_pct=0.110, age_s=3 * 3600, ref_price=100.0,
        pnl_pct=0.020, rows_1h=old_high,
    )
    assert missed_own and missed_own.startswith("structure_missed_take"), missed_own

    dump = []
    p = 100.0
    for _ in range(36):
        p -= 0.18
        dump.append({
            "open_price": p + 0.06,
            "high_price": p + 0.08,
            "low_price": p - 0.10,
            "close_price": p,
            "volume": 900,
        })
    tagged_low = min(b["low_price"] for b in dump[-8:])
    bounce_px = tagged_low * 1.0045
    dump.append({
        "open_price": tagged_low + 0.04,
        "high_price": bounce_px + 0.06,
        "low_price": tagged_low,
        "close_price": bounce_px,
        "volume": 800,
    })
    cover = compute_structure_exit(
        "SHORT", dump,
        playbook_row={"signals": ["rsi_15m_turn_up", "long_lower_wick"]},
        ref_price=bounce_px,
    )
    assert cover.ready is True, cover
    assert cover.status == "bounce_low_ready", cover
    orch = (ROOT / "app/services/brain_strategy_orchestrator.py").read_text(encoding="utf-8")
    assert "planned_close_time=None" in orch
    assert "take_profit_pct=None" in orch
    assert "stop_loss_pct=None" in orch
    _ok("structure swing sells the high, then locks leftover profit")


def test_h1_bull_pullback() -> None:
    from app.services.entry_timing import compute_pullback_entry, compute_structure_exit

    rows = []
    p = 100.0
    for i in range(48):
        if i < 24:
            p += 0.20
        elif i < 36:
            p += 0.12
        else:
            p -= 0.28
        rows.append({
            "open_price": p - 0.04,
            "high_price": p + 0.10,
            "low_price": p - 0.22,
            "close_price": p,
            "volume": 800 if i < 36 else 400,
        })
    peak = max(r["high_price"] for r in rows)
    px = rows[-1]["close_price"]
    off = (peak - px) / peak * 100.0
    assert 1.20 <= off <= 8.00, off
    last = dict(rows[-1])
    last["low_price"] = px - 0.25
    last["close_price"] = px + 0.02
    rows[-1] = last
    falling = compute_pullback_entry(
        "LONG", "A1", rows[-24:],
        playbook_row={"signals": ["volume_shrink_pullback", "1h_trend_high_pullback", "rsi_15m_turn_up"]},
        ref_price=rows[-1]["close_price"],
        rows_1h=rows,
    )
    assert falling.ready is False, falling
    assert falling.reason == "1h_slope_still_falling", falling

    flat = [dict(r) for r in rows]
    bottom = flat[-1]["close_price"]
    for bar in flat[-9:]:
        bar["close_price"] = bottom
        bar["open_price"] = bottom
    ready = compute_pullback_entry(
        "LONG", "A1", flat[-24:],
        playbook_row={"signals": ["volume_shrink_pullback", "1h_trend_high_pullback", "rsi_15m_turn_up"]},
        ref_price=bottom,
        rows_1h=flat,
    )
    assert ready.ready is True, ready
    assert ready.status == "pullback_ready", ready

    from app.services.entry_timing import H1_SLOPE_MIN_PCT, H1_SLOPE_MAX_PCT
    assert H1_SLOPE_MIN_PCT == 0.0 and H1_SLOPE_MAX_PCT == 15.0, (
        H1_SLOPE_MIN_PCT, H1_SLOPE_MAX_PCT,
    )

    # Lower highs vs the prior 24 bars must not hard-reject (old HH gate).
    from app.services.entry_timing import _h1_pullback_view
    lh = []
    for i in range(24):
        p = 100.0 + i * 1.0
        lh.append({
            "open_price": p, "high_price": p + 1.0, "low_price": p - 0.4,
            "close_price": p, "volume": 800,
        })
    peak_lh = 110.0
    px_lh = peak_lh * 0.97
    # Peak early in the recent window, then hold flat under it (slope ~0).
    lh.append({
        "open_price": peak_lh - 1.0, "high_price": peak_lh, "low_price": peak_lh - 2.0,
        "close_price": peak_lh - 0.5, "volume": 900,
    })
    lh.append({
        "open_price": peak_lh - 0.8, "high_price": peak_lh - 0.2, "low_price": px_lh,
        "close_price": px_lh, "volume": 700,
    })
    for _ in range(22):
        lh.append({
            "open_price": px_lh, "high_price": px_lh * 1.001, "low_price": px_lh * 0.999,
            "close_price": px_lh, "volume": 500,
        })
    older_hi = max(r["high_price"] for r in lh[:24])
    recent_hi = max(r["high_price"] for r in lh[-24:])
    assert recent_hi < older_hi * 0.998, (recent_hi, older_hi)
    lh_view = _h1_pullback_view(lh, px_lh)
    assert lh_view.get("reason") != "not_1h_trend_high_pullback", lh_view
    assert lh_view.get("kind") == "pullback", lh_view
    lh_ready = compute_pullback_entry(
        "LONG", "A1", lh[-24:],
        playbook_row={"signals": ["1h_trend_high_pullback", "volume_shrink_pullback", "rsi_15m_turn_up"]},
        ref_price=px_lh,
        rows_1h=lh,
    )
    assert lh_ready.ready is True, lh_ready

    # 48h coarse h1_side=SHORT must not strip a valid A1 pullback.
    from app.services.brain_playbook import classify_playbook
    from app.services.entry_timing import _h1_pullback_view as _hv
    shortish = []
    for i in range(40):
        p = 130.0 - i * 0.5
        shortish.append({
            "open_price": p, "high_price": p + 0.6, "low_price": p - 0.5,
            "close_price": p, "volume": 800,
        })
    peak_s = 112.0
    shortish.append({
        "open_price": peak_s - 1.0, "high_price": peak_s, "low_price": peak_s - 2.0,
        "close_price": peak_s - 0.5, "volume": 900,
    })
    px_s = peak_s * 0.97
    shortish.append({
        "open_price": peak_s - 0.8, "high_price": peak_s - 0.2, "low_price": px_s,
        "close_price": px_s, "volume": 700,
    })
    for _ in range(22):
        shortish.append({
            "open_price": px_s, "high_price": px_s * 1.001, "low_price": px_s * 0.999,
            "close_price": px_s, "volume": 500,
        })
    rows_15_s = []
    for _ in range(64):
        rows_15_s.append({
            "open_price": px_s, "high_price": px_s * 1.002, "low_price": px_s * 0.998,
            "close_price": px_s, "volume": 300,
        })
    assert len(shortish) >= 48
    c0 = shortish[-48]["close_price"]
    assert (px_s - c0) / c0 * 100.0 <= -1.2, (px_s, c0)
    hv = _hv(shortish, px_s)
    assert hv.get("kind") == "pullback", hv
    pb_s = classify_playbook(
        shortish, rows_15m=rows_15_s, big4={"bias": "FLAT", "big4_ok": True},
    )
    assert (pb_s.get("features") or {}).get("h1_side") == "SHORT", pb_s.get("features")
    assert pb_s.get("evidence_summary") != "场景与1H方向冲突", pb_s
    if (pb_s.get("features") or {}).get("trend_high_pullback_1h"):
        assert pb_s.get("playbook") == "A1", pb_s

    still_3h = [dict(r) for r in flat]
    for bar in still_3h[-9:-4]:
        bar["close_price"] = bottom * 0.985
        bar["open_price"] = bottom * 0.985
    still_3h[-4]["close_price"] = bottom * 1.012
    still_3h[-4]["open_price"] = bottom * 1.012
    late_fall = compute_pullback_entry(
        "LONG", "A1", still_3h[-24:],
        playbook_row={"signals": ["volume_shrink_pullback", "1h_trend_high_pullback", "rsi_15m_turn_up"]},
        ref_price=bottom,
        rows_1h=still_3h,
    )
    assert late_fall.ready is False, late_fall
    assert late_fall.reason == "1h_slope_still_falling", late_fall

    hug = [dict(r) for r in rows]
    hug[-1] = {
        "open_price": peak - 0.02,
        "high_price": peak + 0.01,
        "low_price": peak - 0.05,
        "close_price": peak - 0.01,
        "volume": 900,
    }
    wait = compute_pullback_entry(
        "LONG", "A1", hug[-24:],
        playbook_row={"signals": ["1h_trend_high_pullback"]},
        ref_price=hug[-1]["close_price"],
        rows_1h=hug,
    )
    assert wait.ready is False, wait

    pump = [dict(r) for r in rows]
    hi = pump[-1]["high_price"] + 0.40
    pump.append({
        "open_price": hi - 0.30,
        "high_price": hi,
        "low_price": hi - 0.55,
        "close_price": hi - 0.42,
        "volume": 700,
    })
    sell = compute_structure_exit(
        "LONG", [], ref_price=pump[-1]["close_price"], rows_1h=pump,
    )
    assert sell.ready is True, sell
    assert sell.reason == "h1_pump_giveback", sell

    chase_rows = []
    px = 100.0
    for i in range(56):
        px += 0.15
        chase_rows.append({
            "open_price": px - 0.05,
            "high_price": px + 0.08,
            "low_price": px - 0.10,
            "close_price": px,
            "volume": 800,
        })
    peak_px = px
    for _ in range(4):
        px -= 0.55
        chase_rows.append({
            "open_price": px + 0.20,
            "high_price": px + 0.25,
            "low_price": px - 0.08,
            "close_price": px,
            "volume": 500,
        })
    dip = px
    for _ in range(3):
        px += (peak_px - dip) * 0.28
        chase_rows.append({
            "open_price": px - 0.15,
            "high_price": px + 0.10,
            "low_price": px - 0.20,
            "close_price": px,
            "volume": 900,
        })
    chased = compute_pullback_entry(
        "LONG", "A1", chase_rows[-24:],
        playbook_row={"signals": ["1h_trend_high_pullback", "ema_bull_align"]},
        ref_price=chase_rows[-1]["close_price"],
        rows_1h=chase_rows,
    )
    assert chased.ready is False, chased
    assert chased.reason == "1h_chase_not_pullback", chased
    _ok("1h A1 pullback + 1h pump-giveback TP; rally back to the high is not a pullback")


def test_h1_deep_pullback_tags_a1_without_15m_shallow() -> None:
    """A 1h 1.20–8% pullback must open even when the 15m window is deeper than 3.50%."""
    from app.services.brain_playbook import classify_playbook
    from app.services.entry_timing import compute_pullback_entry

    rows_1h = []
    p = 100.0
    for i in range(72):
        if i < 48:
            p += 0.05
        elif i < 61:
            p += 0.40
        else:
            p -= 0.38
        rows_1h.append(_bar(p, vol=900 if i < 61 else 400, hi=0.12, lo=0.10))
    peak = max(r["high_price"] for r in rows_1h[-24:])
    px = rows_1h[-1]["close_price"]
    off = (peak - px) / peak * 100.0
    assert 1.20 <= off <= 8.00, off
    still_falling = compute_pullback_entry(
        "LONG", "A1", rows_1h[-24:],
        playbook_row={"signals": ["1h_trend_high_pullback"]},
        ref_price=px,
        rows_1h=rows_1h,
    )
    assert still_falling.ready is False, still_falling
    assert still_falling.reason == "1h_slope_still_falling", still_falling
    for _ in range(9):
        rows_1h.append(_bar(px, vol=400, hi=0.08, lo=0.06))

    rows_15m = []
    q = px * 1.055
    for _ in range(70):
        q += 0.01
        rows_15m.append(_bar(q, vol=700, hi=0.05, lo=0.04))
    hi15 = q
    floor = hi15 * 0.940
    for i in range(12):
        q = hi15 - (hi15 - floor) * ((i + 1) / 12.0)
        rows_15m.append(_bar(q, vol=300, hi=0.03, lo=0.05))
    for _ in range(3):
        q += (hi15 - floor) * 0.06
        rows_15m.append(_bar(q, vol=280, hi=0.04, lo=0.02))
    off15 = (max(r["high_price"] for r in rows_15m[-16:]) - rows_15m[-1]["close_price"]) / max(
        r["high_price"] for r in rows_15m[-16:]
    ) * 100.0
    assert off15 > 3.50, off15

    out = classify_playbook(
        rows_1h,
        rows_15m,
        big4={"big4_ok": True, "bias": "LONG"},
        win_prob_long=0.62,
        win_prob_short=0.40,
    )
    assert "1h_trend_high_pullback" in out["signals"], out["signals"]
    assert "15m_trend_high_pullback" not in out["signals"], out["signals"]
    assert out["playbook"] == "A1", out
    assert out["side"] == "LONG", out

    ready = compute_pullback_entry(
        "LONG", "A1", rows_15m,
        playbook_row=out,
        ref_price=rows_1h[-1]["close_price"],
        rows_1h=rows_1h,
    )
    assert ready.reason != "bounce_not_pullback", ready
    assert ready.ready is True, ready
    assert ready.status == "pullback_ready", ready
    _ok("1h 1.20-8% pullback opens A1 without a shallow 15m tag")


def test_symbol_open_cap() -> None:
    from app.services.trading_gates import (
        MAX_OPEN_ORDERS_PER_SYMBOL,
        slots_reach_open_cap,
    )
    if MAX_OPEN_ORDERS_PER_SYMBOL != 3:
        _fail(f"每交易对开仓上限应为 3，实际 {MAX_OPEN_ORDERS_PER_SYMBOL}")
    elif slots_reach_open_cap(2) or not slots_reach_open_cap(3):
        _fail("开仓槽：2 单应放行，3 单应拒绝")
    else:
        _ok("同一交易对最多 3 单")
    gate = (ROOT / "app/services/paper_open_gate.py").read_text(encoding="utf-8")
    if "has_open_futures_position_same_side" not in gate:
        _fail("开仓闸门未走交易对开仓槽")
    else:
        _ok("开仓闸门走交易对开仓槽")


def main() -> int:
    print("=== validate_brain_req ===\n")
    test_imports_and_config()
    test_wick()
    test_trend_helpers()
    test_winrate_forward()
    test_playbook_classify()
    test_playbook_impulse_c3()
    test_playbook_bounce_is_not_a1()
    test_playbook_real_pullback_still_a1()
    test_playbook_pullback_then_bounce_still_a1()
    test_playbook_failed_retest_is_short()
    test_directional_gate()
    test_brain_market_regime()
    test_tick_config()
    test_market_regime_page_uses_brain_gates()
    test_ds_auto_open_available()
    test_paper_limit_brain_force()
    test_executor_brain_expire()
    test_cross_service_safety_guards()
    test_brain_skip_open_advisor()
    test_brain_risk_params()
    test_scheduler_brain()
    test_orchestrator_syntax()
    test_entry_timing_pullback()
    test_entry_timing_exhaustion_short()
    test_entry_timing_c1_follow()
    test_entry_timing_a2_b2_wait_for_reject()
    test_entry_timing_c3_midline_follow()
    test_rsi_entry_timing()
    test_thesis_invalid_exit()
    test_structure_swing_exit()
    test_symbol_open_cap()
    test_h1_bull_pullback()
    test_h1_deep_pullback_tags_a1_without_15m_shallow()
    print()
    if _fail_n:
        print(f"FAILED {_fail_n}")
        return 1
    print("ALL PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
