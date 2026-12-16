"""平仓原因的中文说明。机器码仍给程序用，页面和持仓备注看中文。"""
from __future__ import annotations

_THESIS_DETAIL = {
    "1h_slope_still_falling": "近8小时已转跌，或近3根1小时仍在下跌",
    "1h_slope_turned_up": "近8小时已转涨，或近3根1小时仍在反弹",
    "breakout_reclaimed": "价格回到了突破前的高点下面",
    "breakdown_reclaimed": "价格回到了跌破前的低点上面",
    "failed_bounce_reclaimed": "失败的反抽被买回去了",
    "new_high_accepted": "价格被接受到前高之上，衰竭不再成立",
}

_PREFIX_CN = (
    ("thesis_invalid:", None),
    ("structure_loss_cap", "浮亏达到200U，平仓"),
    ("loss_8h_still_red", "持仓超过8小时仍亏损，平仓"),
    ("loss_4h_still_red", "持仓超过4小时仍亏损，平仓"),
    ("loss_2h_15m_us_yin", "美股开仓满2小时，最近3根15分钟里有2根阴线"),
    ("loss_2h_15m_us_against", "美股开仓满2小时，最近3根15分钟里有2根阳线"),
    ("loss_2h_15m_yin", "开仓满2小时，15分钟已收盘连续3根阴线"),
    ("loss_2h_15m_against", "开仓满2小时，15分钟已收盘连续3根阳线"),
    ("loss_2h_5m_us_yin", "美股开仓满2小时，最近3根5分钟里有2根阴线"),
    ("loss_2h_5m_us_against", "美股开仓满2小时，最近3根5分钟里有2根阳线"),
    ("loss_2h_5m_yin", "开仓满2小时，5分钟已收盘连续3根阴线"),
    ("loss_2h_5m_against", "开仓满2小时，5分钟已收盘连续3根阳线"),
    ("chase_stalled:c3", "追高后满2小时行情企稳，先平仓"),
    ("chase_stalled:c1", "追空后满2小时行情企稳，先平仓"),
    ("loss_15m_yin", "亏损满8小时，15分钟已收盘连续3根阴线"),
    ("loss_5m_yin", "亏损满12小时，5分钟已收盘连续3根阴线"),
    ("loss_15m_against", "亏损满8小时，15分钟已收盘连续3根阳线"),
    ("loss_5m_against", "亏损满12小时，5分钟已收盘连续3根阳线"),
    ("structure_sell_high", "1小时冲高回落，本仓到过的高点滞涨"),
    ("structure_cover_low", "空单在低点反弹，回补"),
    ("structure_profit_keep", "峰值超过4.00%后回撤1.80个点，锁定利润"),
    ("structure_profit_to_loss", "峰值超过4.00%后又跌回成本附近"),
    ("structure_missed_take", "错过结构高低点，利润还在，落袋"),
    ("structure_trail_", "价格走出5%后回撤，移动止盈"),
)

_CN_CODES = (
    ("进场理由失效", "thesis_invalid"),
    ("浮亏达到200U", "structure_loss_cap"),
    ("持仓超过8小时仍亏损", "loss_8h_still_red"),
    ("持仓超过4小时仍亏损", "loss_4h_still_red"),
    ("开仓满2小时，15分钟已收盘连续3根阴线", "loss_2h_15m_yin"),
    ("开仓满2小时，15分钟已收盘连续3根阳线", "loss_2h_15m_against"),
    ("美股开仓满2小时，最近3根15分钟里有2根阴线", "loss_2h_15m_us_yin"),
    ("美股开仓满2小时，最近3根15分钟里有2根阳线", "loss_2h_15m_us_against"),
    ("开仓满2小时，5分钟已收盘连续3根阴线", "loss_2h_5m_yin"),
    ("开仓满2小时，5分钟已收盘连续3根阳线", "loss_2h_5m_against"),
    ("美股开仓满2小时，最近3根5分钟里有2根阴线", "loss_2h_5m_us_yin"),
    ("美股开仓满2小时，最近3根5分钟里有2根阳线", "loss_2h_5m_us_against"),
    ("追高后满2小时行情企稳", "chase_stalled"),
    ("追空后满2小时行情企稳", "chase_stalled"),
    ("亏损满8小时，15分钟已收盘连续3根阴线", "loss_15m_yin"),
    ("亏损满12小时，5分钟已收盘连续3根阴线", "loss_5m_yin"),
    ("亏损满8小时，15分钟已收盘连续3根阳线", "loss_15m_against"),
    ("亏损满12小时，5分钟已收盘连续3根阳线", "loss_5m_against"),
    ("1小时冲高回落", "structure_sell_high"),
    ("空单在低点反弹", "structure_cover_low"),
    ("峰值超过4.00%后回撤", "structure_profit_keep"),
    ("峰值超过2.20%后回撤", "structure_profit_keep"),
    ("峰值超过4.00%后又跌回", "structure_profit_to_loss"),
    ("峰值超过2.20%后又跌回", "structure_profit_to_loss"),
    ("错过结构高低点", "structure_missed_take"),
    ("价格走出5%后回撤", "structure_trail"),
)


def explain_close_reason(reason: str) -> str:
    """把结构平仓代码换成中文。认不出的原文返回。"""
    text = (reason or "").strip()
    if not text:
        return ""
    for prefix, _code in _CN_CODES:
        if text.startswith(prefix):
            return text
    low = text.lower()
    if low.startswith("thesis_invalid:"):
        parts = text.split(":")
        playbook = parts[1] if len(parts) > 1 else ""
        key = parts[2] if len(parts) > 2 else ""
        detail = _THESIS_DETAIL.get(key, "进场时的结构已经不成立")
        label = f"{playbook} " if playbook else ""
        return f"进场理由失效：{label}{detail}"
    for prefix, chinese in _PREFIX_CN:
        if prefix == "thesis_invalid:":
            continue
        if low.startswith(prefix):
            return chinese or text
    return text


def close_reason_code(reason: str) -> str:
    """归类用的短代码。中文说明和英文代码都能认。"""
    text = (reason or "").strip()
    if not text:
        return "unknown"
    for prefix, code in _CN_CODES:
        if text.startswith(prefix):
            return code
    low = text.lower()
    if low.startswith("chase_stalled"):
        return "chase_stalled"
    if low.startswith("thesis_invalid"):
        return "thesis_invalid"
    for prefix, _chinese in _PREFIX_CN:
        if prefix == "thesis_invalid:":
            continue
        if low.startswith(prefix):
            return prefix.rstrip("_").rstrip(":")
    head = text.split(":", 1)[0].strip()
    return head or "other"
