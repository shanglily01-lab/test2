"""Lazy position engine for internal stop monitoring and close synchronization."""
from loguru import logger

from app.trading.futures_trading_engine import FuturesTradingEngine
from app.utils.config_loader import load_config

try:
    from app.trading.binance_futures_engine import BinanceFuturesEngine
except ImportError:
    BinanceFuturesEngine = None

config = load_config()

db_config = dict(config['database']['mysql'])
db_config.setdefault('charset', 'utf8mb4')
db_config.setdefault('connect_timeout', 5)
db_config.setdefault('read_timeout', 10)
db_config.setdefault('write_timeout', 10)

# 初始化实盘引擎（用于同步平仓）
live_engine = None


def _get_live_engine():
    """懒加载实盘引擎，避免路由 import 阶段被 DB/API 初始化拖住。"""
    global live_engine
    if live_engine is not None:
        return live_engine
    if not BinanceFuturesEngine:
        return None
    try:
        live_engine = BinanceFuturesEngine(db_config)
        logger.info("✅ Position engine: 实盘引擎已初始化")
    except Exception as e:
        logger.warning(f"⚠️ Position engine: 实盘引擎初始化失败: {e}")
        live_engine = None
    return live_engine

# 初始化交易引擎（模拟盘开/平仓 TG 走 get_trade_notifier 单例；传入 live_engine 以便平仓同步）
# 不在模块导入时强制连接 DB，避免 main 路由注册阶段被数据库抖动拖死。
engine = None


def get_position_engine() -> FuturesTradingEngine:
    global engine
    if engine is None:
        engine = FuturesTradingEngine(db_config, trade_notifier=None, live_engine=_get_live_engine())
    return engine
