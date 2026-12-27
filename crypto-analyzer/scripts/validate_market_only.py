"""Verify market-only entry without starting workers or placing orders."""
import sys
from inspect import signature
from pathlib import Path

from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.api.live_trading_api import OpenPositionRequest
from app.api.system_settings_api import TradingServicesUpdate
from app.trading.binance_futures_engine import BinanceFuturesEngine
from app.trading.futures_trading_engine import FuturesTradingEngine


def assert_rejected(model, **payload):
    try:
        model(**payload)
    except ValidationError:
        return
    raise AssertionError(f"{model.__name__} accepted {payload}")


def main():
    payload = dict(symbol="BTC/USDT", quantity=1, position_side="LONG")
    assert OpenPositionRequest(**payload).order_type == "MARKET"
    for old_param in ({"order_type": "LIMIT"}, {"limit_price": 1}, {"price": 1}):
        assert_rejected(OpenPositionRequest, **payload, **old_param)

    for key in ("paper_limit_entry_enabled", "spot_trading_enabled",
                "spot_live_enabled", "spot_close_enabled"):
        assert_rejected(TradingServicesUpdate, **{key: True})
    for engine in (FuturesTradingEngine, BinanceFuturesEngine):
        assert "limit_price" not in signature(engine.open_position).parameters
    print("Market-only entry checks passed")


if __name__ == "__main__":
    main()
