"""Identify historical manual orders for existing position and risk rules."""

WATCHLIST_SOURCES = frozenset({"manual_watchlist"})


def is_watchlist_source(source: str) -> bool:
    return (source or "").strip().lower() in WATCHLIST_SOURCES
