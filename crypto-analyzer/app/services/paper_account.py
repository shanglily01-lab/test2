# 模拟盘默认账户
PAPER_ACCOUNT_ID = 2


def is_paper_futures_account(account_id: int) -> bool:
    """模拟合约账户：不冻结保证金，开仓不校验可用余额。"""
    return int(account_id) == PAPER_ACCOUNT_ID
