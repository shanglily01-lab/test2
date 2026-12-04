"""
证券类交易对过滤器.

红黑天鹅榜 / Top 榜单 等不允许把代币化股票/ETF 类交易对当成加密标的分析,
否则 Gemini 会用加密叙事 (资金费拥挤/链上解锁/赛道催化) 去解读股票, 论点污染.

名单 (2026-05-04 由 diag_find_securities_pairs.py 在远程数据库扫出, 经人工核对):
- 27 个 base 是币安期货上的代币化股 / ETF
- DASH, DIA 是同名加密项目 (Dash 老币, DIAdata 预言机), 不能误伤

修改名单:
- 新增证券类: 加进 EXCLUDED_STOCK_BASES
- 同名加密被误伤: 加进 SAFE_OVERRIDE
- 改完不需要重启进程: 各 worker 60s reload system_settings, 但本模块是常量, 进程内 import 一次
"""
from __future__ import annotations


EXCLUDED_STOCK_BASES: frozenset[str] = frozenset({
    "AAPL", "AMZN", "AVGO", "BABA", "C", "CL", "COIN", "CVX", "F", "GOOGL",
    "HOOD", "INTC", "META", "MSFT", "MSTR", "MU", "NVDA", "PLTR", "QQQ",
    "SPY", "T", "TSLA", "TSM",
})

EXCLUDED_COMMODITY_BASES: frozenset[str] = frozenset({
    "XAG",   # silver
    "XAU",   # gold
    "PAXG",  # tokenized gold; exclude from strategy trading universe
})


SAFE_OVERRIDE: frozenset[str] = frozenset({
    "DASH",
    "DIA",
})

# 币安 U 本位 TRADIFI_PERPETUAL 且 underlyingType=EQUITY（2026-12-04 exchangeInfo）。
# 不含大宗、外汇、盘前，也不含港股/韩股/A股/台股。
US_EQUITY_BASES: frozenset[str] = frozenset({
    "AAOI", "AAPL", "ABBV", "ACN", "ADBE", "AGPU", "AKAM", "ALAB",
    "AMAT", "AMC", "AMD", "AMDL", "AMGN", "AMZN", "ANET", "ANT",
    "APLD", "APP", "ARM", "ARTY", "ASML", "ASTS", "AVGO", "AXTI",
    "BABA", "BAC", "BBX", "BE", "BITO", "BMNR", "BNC", "BOT",
    "BRKB", "BSP", "BWET", "BX", "CAT", "CBRS", "CCJ", "CEG",
    "CIEN", "COHR", "COIN", "COST", "CRCL", "CRDO", "CRM", "CRML",
    "CRWD", "CRWV", "CSCO", "CVNA", "CYPH", "DDOG", "DELL", "DIS",
    "DJT", "DKNG", "DRAM", "EBAY", "EIDO", "EQT", "ETN", "EWJ",
    "EWT", "EWY", "EWZ", "EWZS", "FLEX", "FLNC", "FRHC", "FWDI",
    "GDX", "GEV", "GLW", "GME", "GOOGL", "GPRO", "GS", "GTLB",
    "HD", "HIMS", "HOOD", "HPE", "HUT", "IBIT", "IBKR", "IBM",
    "IGV", "INTC", "INTW", "IONQ", "IREN", "IWM", "JNJ", "JPM",
    "KLAC", "KO", "KORU", "KSTR", "LITE", "LLY", "LRCX", "LYTE",
    "MARA", "MCD", "MDB", "MDT", "MELI", "META", "MP", "MRK",
    "MRNA", "MRVL", "MSFT", "MSTR", "MSTU", "MU", "MUU", "MVLL",
    "NBIS", "NET", "NFLX", "NIO", "NKE", "NOK", "NOW", "NU",
    "NVDA", "NVDL", "NVO", "OKLO", "ONDS", "ORCL", "OXY", "PANW",
    "PATH", "PAYP", "PDD", "PENG", "PFE", "PLTR", "PYPL", "QCOM",
    "QNTX", "QQQ", "RAM", "RDDT", "RDW", "RIVN", "RKLB", "RUM",
    "SECZ", "SHAZ", "SHOP", "SKDD", "SKHY", "SKUU", "SMCI", "SMH",
    "SMR", "SNDK", "SNOW", "SNPS", "SNXX", "SOFI", "SONY", "SOXL",
    "SOXS", "SOXX", "SPCX", "SPY", "SQQQ", "STM", "STRC", "STXX",
    "TBT", "TEAM", "TEM", "TER", "TMF", "TQQQ", "TSLA", "TSLL",
    "TSM", "TTWO", "TWST", "TXN", "TZA", "UBER", "UNH", "URNM",
    "USAR", "USDEX", "UVXY", "V", "VKTX", "VRT", "VST", "WDC",
    "WEN", "WMT", "XBI", "XLE", "XOM", "ZCSH", "ZM", "ZS",
})


def base_of(symbol: str) -> str:
    s = symbol.upper().strip()
    if "/" in s:
        return s.split("/")[0]
    if s.endswith("USDT"):
        return s[:-4]
    return s


def is_us_equity(symbol: str) -> bool:
    """币安美股永续。这些交易对允许进入扫描池和白名单。"""
    b = base_of(symbol)
    if b in SAFE_OVERRIDE:
        return False
    return b in US_EQUITY_BASES


def us_equity_symbols() -> list:
    return [f"{base}/USDT" for base in sorted(US_EQUITY_BASES)]


def is_security(symbol: str) -> bool:
    b = base_of(symbol)
    if b in SAFE_OVERRIDE or b in US_EQUITY_BASES:
        return False
    return b in EXCLUDED_STOCK_BASES or b in EXCLUDED_COMMODITY_BASES
