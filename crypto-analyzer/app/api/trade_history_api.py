"""Read-only account and trade history for the remaining reports."""
import threading
from datetime import datetime
from decimal import Decimal

import pymysql
from fastapi import APIRouter, HTTPException
from loguru import logger

from app.utils.config_loader import get_db_config
from app.utils.position_time import calc_holding_minutes

router = APIRouter(prefix="/api/trade-history", tags=["交易记录"])

# One PyMySQL connection per worker thread. A single process-wide connection
# is not thread-safe when the page fires concurrent API requests.
_connection_state = threading.local()


def get_db_connection():
    """Get a reusable DB connection scoped to the current worker thread."""
    connection = getattr(_connection_state, 'connection', None)
    try:
        if connection and connection.open:
            connection.ping(reconnect=True)
            connection.commit()
            return connection
    except Exception:
        try:
            if connection:
                connection.close()
        except Exception:
            pass
        _connection_state.connection = None

    db_config = dict(get_db_config(), autocommit=True, init_command="SET SESSION TRANSACTION READ ONLY")
    connection = pymysql.connect(**db_config)
    _connection_state.connection = connection
    return connection


@router.get('/account/{account_id}')
def get_account(account_id: int):
    """获取账户信息"""
    try:
        connection = get_db_connection()
        cursor = connection.cursor(pymysql.cursors.DictCursor)

        sql = """
        SELECT
            id as account_id,
            account_name,
            'futures' as account_type,
            initial_balance,
            current_balance,
            frozen_balance,
            unrealized_pnl,
            realized_pnl,
            total_equity,
            total_profit_loss_pct,
            total_trades,
            winning_trades,
            losing_trades,
            win_rate,
            status
        FROM futures_trading_accounts
        WHERE id = %s
        """

        cursor.execute(sql, (account_id,))
        account = cursor.fetchone()

        if not account:
            cursor.close()
            raise HTTPException(status_code=404, detail=f'Account {account_id} not found')

        cursor.execute(
            """
            SELECT COALESCE(SUM(realized_pnl), 0) AS pnl_24h
            FROM futures_positions
            WHERE account_id = %s
              AND status = 'closed'
              AND close_time >= DATE_SUB(NOW(), INTERVAL 24 HOUR)
            """,
            (account_id,),
        )
        wl_row = cursor.fetchone() or {}
        account['pnl_24h'] = float(wl_row.get('pnl_24h') or 0)
        cursor.close()
        # connection.close()  # Thread-local connection is reused.

        # 转换 Decimal
        for key, value in account.items():
            if isinstance(value, Decimal):
                account[key] = float(value)

        # 计算可用余额（模拟盘不冻结，全额可用）
        from app.services.paper_account import is_paper_futures_account
        if is_paper_futures_account(account_id):
            account['frozen_balance'] = 0.0
            account['available_balance'] = account['current_balance']
        else:
            account['available_balance'] = account['current_balance'] - account['frozen_balance']

        return {
            'success': True,
            'data': account
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get account {account_id}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get('/trades')
def get_trades(account_id: int = 2, limit: int = 50, page: int = 1, page_size: int = 10):
    """
    获取交易历史记录

    - **account_id**: 账户ID（默认2）
    - **limit**: 返回记录数（默认50，用于兼容旧代码）
    - **page**: 页码（默认1）
    - **page_size**: 每页记录数（默认10）
    """
    try:
        connection = get_db_connection()
        cursor = connection.cursor(pymysql.cursors.DictCursor)

        # 先获取总数（只统计平仓交易）
        count_sql = """
        SELECT COUNT(*) as total
        FROM futures_trades t
        WHERE t.account_id = %s AND t.side IN ('CLOSE_LONG', 'CLOSE_SHORT')
        """
        cursor.execute(count_sql, (account_id,))
        total_count = cursor.fetchone()['total']

        # 计算分页
        if page_size > 0:
            offset = (page - 1) * page_size
            actual_limit = page_size
        else:
            # 兼容旧代码，使用limit参数
            offset = 0
            actual_limit = limit

        sql = """
        SELECT
            t.id,
            t.trade_id,
            t.position_id,
            t.order_id,
            t.symbol,
            t.side,
            t.price,
            t.quantity,
            t.notional_value,
            t.leverage,
            t.margin,
            t.fee,
            t.realized_pnl,
            t.pnl_pct,
            t.roi,
            t.entry_price,
            t.trade_time,
            COALESCE(o.order_source, 'manual') as order_source,
            o.notes as close_reason,
            p.notes as entry_reason,
            p.source as entry_source,
            p.entry_signal_type,
            p.signal_components,
            p.stop_loss_price,
            p.take_profit_price,
            p.open_time,
            p.close_time,
            p.created_at
        FROM futures_trades t
        LEFT JOIN futures_orders o ON t.order_id = o.order_id
        LEFT JOIN futures_positions p ON t.position_id = p.id
        WHERE t.account_id = %s AND t.side IN ('CLOSE_LONG', 'CLOSE_SHORT')
        ORDER BY t.trade_time DESC
        LIMIT %s OFFSET %s
        """

        cursor.execute(sql, (account_id, actual_limit, offset))
        trades = cursor.fetchall()
        cursor.close()
        # connection.close()  # 复用连接，不关闭

        # 转换 Decimal 为 float，datetime 为字符串（UTC naive，前端按 UTC+8 展示）
        from app.services.close_reason_text import explain_close_reason
        from app.services.strategy_display_names import format_entry_signal_cn
        for trade in trades:
            holding_minutes = calc_holding_minutes(
                trade.get('open_time'),
                trade.get('close_time'),
                created_at=trade.get('created_at'),
                trade_time=trade.get('trade_time'),
            )
            if holding_minutes is not None:
                trade['holding_minutes'] = holding_minutes
            raw_close = trade.get('close_reason') or ''
            trade['close_reason'] = explain_close_reason(raw_close) or raw_close
            trade['entry_signal_cn'] = format_entry_signal_cn(
                source=trade.get('entry_source'),
                entry_signal_type=trade.get('entry_signal_type'),
                entry_reason=trade.get('entry_reason'),
                signal_components=trade.get('signal_components'),
            )
            for key, value in trade.items():
                if isinstance(value, Decimal):
                    trade[key] = float(value)
                elif isinstance(value, datetime):
                    trade[key] = value.strftime('%Y-%m-%d %H:%M:%S')

        # 计算总页数
        total_pages = (total_count + page_size - 1) // page_size if page_size > 0 else 1

        return {
            'success': True,
            'data': trades,
            'count': len(trades),
            'total_count': total_count,
            'page': page,
            'page_size': page_size if page_size > 0 else limit,
            'total_pages': total_pages
        }

    except Exception as e:
        logger.exception(f"获取交易历史失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
