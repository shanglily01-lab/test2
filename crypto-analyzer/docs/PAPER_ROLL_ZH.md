# 项目模拟滚仓

项目调度器每 20 秒检查一次行情。通过侧栏的“模拟滚仓”或 /paper_roll 查看账户。管理员可暂停和恢复新开仓，暂停期间已有仓位仍执行平仓规则。恢复后从下一个 5 分钟边界开始允许开仓。

仅运行本机模拟服务，在项目目录执行以下命令。

```powershell
python -m uvicorn app.paper_roll_app:app --host 127.0.0.1 --port 9020
```

访问 http://127.0.0.1:9020/paper_roll 。按 Ctrl+C 停止。本机未配置开机自启。重新启动后按已保存的进度补算。项目调度器已运行时无需再启动独立服务。不同主机使用各自本地文件，迁移前先停止旧实例并复制账户文件。

只读项目行情库和币安公开行情，模拟交易和提盈只在本地记账。账户保存在 `data/paper_roll.sqlite3`。通过 `python scripts/paper_roll.py status` 查看状态，`logs/paper_roll.json` 保存最近心跳。trading 为可滚仓资金，withdrawn 为累计提盈，closed_total 为已结算总资产。行情异常时回滚本轮并重试。使用 `python scripts/validate_paper_roll.py` 检查规则。

## 交易约定

按北京时间自然日，每日最多 3 笔，同币每天一次，开仓至少相隔 4 小时，单持仓。资金 100 U，10 倍逐仓，预留开仓费后全额模拟，按交易所数量步长取整。平仓后交易余额与累计提取之和首次达到 200、400、800 U 等阶梯时，分别从交易资金扣出 100、200、400 U 等，不再复投。每笔最多提取一档。

从 config.yaml 前 300 个交易对中筛选。BTC、ETH 和目标交易对最后完整 UTC 日收盘相对 7 日均线同向。只读完整数据，以 15 分钟 K 线聚合 1H。此前两段 6 小时高低点同向，随后 3 小时逆向回调或反弹。信号小时影线至少 30%，收盘靠有利方向 40% 区域，成交量达到前 20 小时均量，24 小时估算成交额至少 1000 万 U。排除信号小时和此前回调的 3 小时，取再之前 24 小时的极值作盈利空间参考。下一小时内首次 5 分钟收盘突破此前半小时高低点，空间至少 1.8R，按空间、成交额排序。以次根开盘加滑点模拟成交。程序等待交易 K 线收盘后按事件顺序记账，行情库入库延迟会推迟显示。

结构止损在信号极值外加收盘价的 0.1%，初始风险距离为 R，2R 止盈，达到 1R 后下一根移动到开仓价。满 2 小时未浮盈即退出，最长 24 小时。单边手续费 0.04%，单边滑点 0.05%，整点用历史结算费率和标记价格核算资金费。以 1% 维持保证金率近似，1 分钟标记价格检测，5 分钟内触及强平优先，其次止损。不能还原真实盘口、逐档保证金和撮合先后。

## Linux 缺少 _sqlite3 时

主站与行情调度可独立启动。若 Python 没有自带 SQLite 扩展，滚仓接口返回 503。使用服务的虚拟环境安装备用驱动，沿用同一份 SQLite 账本。

```bash
venv/bin/python -m pip install --only-binary=:all: pysqlite3-binary
venv/bin/python -c "from app.services.paper_roll import sqlite_driver; print(sqlite_driver().sqlite_version)"
sudo systemctl restart crypto-scheduler crypto-app-main
```
