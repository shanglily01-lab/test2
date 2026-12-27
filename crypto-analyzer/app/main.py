"""
加密货币交易分析系统 - 主程序
FastAPI后端服务
"""

import sys
import os
from pathlib import Path

# 添加项目根目录到Python路径
project_root = Path(__file__).parent.parent
if str(project_root) not in sys.path:
    sys.path.insert(0, str(project_root))

# 同服务器多版本部署时，系统环境变量可能被另一个版本污染（如 DB_NAME=dimesion）。
# 只针对 DB 相关 key，从本项目 .env 显式覆盖，其他变量不动。
try:
    from dotenv import dotenv_values as _dv
    _local = _dv(project_root / '.env')
    for _k in ('DB_HOST', 'DB_PORT', 'DB_USER', 'DB_PASSWORD', 'DB_NAME'):
        if _local.get(_k):
            os.environ[_k] = _local[_k]
    del _dv, _local, _k
except Exception:
    pass

import asyncio
import faulthandler
import subprocess
import threading
import time
from datetime import datetime
from typing import Optional
from fastapi import FastAPI, HTTPException, Request
from fastapi import Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, FileResponse, RedirectResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from contextlib import asynccontextmanager
from loguru import logger
import yaml

from app.web.template_pages import render_desktop_page, render_desktop_html

# 配置日志文件（按天轮转）
log_dir = project_root / "logs"
log_dir.mkdir(exist_ok=True)

# 移除默认的控制台处理器，避免重复输出
logger.remove()

# 添加控制台输出（INFO级别以上，带颜色）
logger.add(
    sys.stderr,
    format="<green>{time:YYYY-MM-DD HH:mm:ss}</green> | <level>{level: <8}</level> | <level>{message}</level>",
    level="INFO",
    colorize=True
)

# 添加文件输出（按天轮转，保留30天）
logger.add(
    log_dir / "main_{time:YYYY-MM-DD}.log",
    rotation="00:00",  # 每天午夜轮转
    retention="30 days",  # 保留30天的日志
    level="DEBUG",  # 文件记录DEBUG级别以上的所有日志
    format="{time:YYYY-MM-DD HH:mm:ss.SSS} | {level: <8} | {name}:{function}:{line} | {message}",
    encoding="utf-8",
    enqueue=True,  # 异步写入，提高性能
    backtrace=True,  # 记录异常堆栈
    diagnose=True  # 记录变量值
)

# 延迟导入：注释掉模块级别的import，改为在使用时才导入
# 避免某些模块在导入时的初始化代码导致Windows崩溃
# from app.collectors.price_collector import MultiExchangeCollector
# from app.collectors.mock_price_collector import MockPriceCollector
# from app.collectors.news_collector import NewsAggregator
# from app.analyzers.technical_indicators import TechnicalIndicators
# from app.analyzers.sentiment_analyzer import SentimentAnalyzer
# from app.api.enhanced_dashboard_cached import EnhancedDashboardCached as EnhancedDashboard
from app.services.price_cache_service import init_global_price_cache, stop_global_price_cache


    # 全局变量
config = {}
price_collector = None
news_aggregator = None
technical_analyzer = None
sentiment_analyzer = None
enhanced_dashboard = None
price_cache_service = None  # 价格缓存服务
futures_monitor_service = None  # 合约止盈止损监控服务（已废弃，由 sl_tp_monitor 替代）
sl_tp_monitor = None              # 止盈止损监控服务（负责所有模拟盘SL/TP检查）


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期管理"""
    bg_tasks: list[asyncio.Task] = []

    def spawn(coro) -> asyncio.Task:
        task = asyncio.create_task(coro)
        bg_tasks.append(task)

        def _on_done(t: asyncio.Task) -> None:
            try:
                bg_tasks.remove(t)
            except ValueError:
                pass

        task.add_done_callback(_on_done)
        return task

    # 禁用 uvicorn 访问日志（无论通过何种方式启动都生效）
    import logging
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)

    # 启动时初始化
    logger.info("🚀 启动加密货币交易分析系统...")

    global config, price_collector, news_aggregator
    global technical_analyzer, sentiment_analyzer, enhanced_dashboard, price_cache_service
    global futures_monitor_service, live_order_monitor
    global sl_tp_monitor

    # 加载配置（支持环境变量）
    from app.utils.config_loader import load_config, get_config_summary
    config = load_config(project_root / "config.yaml")

    if not config:
        logger.warning("⚠️ config.yaml 不存在，使用默认配置")
        config = {
            'exchanges': {
                'binance': {'enabled': True}
            },
            'symbols': ['BTC/USDT', 'ETH/USDT']
        }
    else:
        # 输出配置摘要（敏感信息已掩码）
        summary = get_config_summary(config)
        logger.debug(f"配置摘要: {summary}")

    _boot_t0 = time.monotonic()

    async def _deferred_main_startup() -> None:
        global config, price_collector, news_aggregator
        global technical_analyzer, sentiment_analyzer, enhanced_dashboard, price_cache_service
        global futures_monitor_service, live_order_monitor
        global sl_tp_monitor
        logger.info(f"[启动] 后台模块初始化开始 (+{time.monotonic() - _boot_t0:.1f}s)")

        # 使用延迟导入，避免模块级别的初始化代码
        try:
            from app.collectors.price_collector import MultiExchangeCollector
            from app.collectors.mock_price_collector import MockPriceCollector
            from app.collectors.news_collector import NewsAggregator
            from app.analyzers.technical_indicators import TechnicalIndicators
            from app.analyzers.sentiment_analyzer import SentimentAnalyzer
            # 启用缓存版Dashboard，提升性能
            from app.api.enhanced_dashboard_cached import EnhancedDashboardCached as EnhancedDashboard

            logger.info("🔄 开始初始化分析模块...")

            # 初始化价格采集器
            # 使用真实API从Binance和Gate.io获取数据
            USE_REAL_API = True  # True=真实API, False=模拟数据

            if USE_REAL_API:
                try:
                    price_collector = MultiExchangeCollector(config)
                    logger.info("✅ 价格采集器初始化成功（真实API模式 - Binance ）")
                except Exception as e:
                    logger.error(f"❌ 真实API初始化失败: {e}，切换到模拟模式")
                    price_collector = MockPriceCollector('binance_demo', config)
                    logger.info("✅ 价格采集器初始化成功（模拟模式 - 降级）")
            else:
                price_collector = MockPriceCollector('binance_demo', config)
                logger.info("✅ 价格采集器初始化成功（模拟模式）")

            # 初始化新闻采集器（可能在Windows上导致问题）
            try:
                news_aggregator = NewsAggregator(config)
                logger.info("✅ 新闻采集器初始化成功")
            except Exception as e:
                logger.warning(f"⚠️  新闻采集器初始化失败: {e}")
                news_aggregator = None

            # 初始化技术分析器
            try:
                technical_analyzer = TechnicalIndicators(config)
                logger.info("✅ 技术分析器初始化成功")
            except Exception as e:
                logger.warning(f"⚠️  技术分析器初始化失败: {e}")
                technical_analyzer = None

            # 初始化情绪分析器
            try:
                sentiment_analyzer = SentimentAnalyzer()
                logger.info("✅ 情绪分析器初始化成功")
            except Exception as e:
                logger.warning(f"⚠️  情绪分析器初始化失败: {e}")
                sentiment_analyzer = None

            # 初始化 EnhancedDashboard（缓存版）
            try:
                # EnhancedDashboard 需要完整的 config（它内部会提取 database 部分）
                enhanced_dashboard = EnhancedDashboard(config, price_collector=price_collector)
                logger.info("✅ EnhancedDashboard（缓存版）初始化成功")
            except Exception as e:
                logger.warning(f"⚠️  EnhancedDashboard初始化失败: {e}")
                enhanced_dashboard = None

            # 初始化价格缓存服务
            try:
                from app.utils.config_loader import get_db_config
                db_config = get_db_config()
                price_cache_service = init_global_price_cache(db_config, update_interval=3)
                logger.info("[OK] 价格缓存服务初始化成功（每3秒更新）")
            except Exception as e:
                logger.warning(f"[WARN] 价格缓存服务初始化失败: {e}")
                price_cache_service = None

            # 初始化 BinanceDataHub - 统一币安数据网关 (60s 后台拉取全市场 ticker + premiumIndex)
            # 所有业务代码必须通过 hub 取价/K线/资金费率, 禁止直连 binance REST
            try:
                from app.services.binance_data_hub import init_global_data_hub
                from app.utils.config_loader import get_db_config
                db_cfg_for_hub = get_db_config()
                data_hub = init_global_data_hub(db_config=db_cfg_for_hub)
                await data_hub.start()
                logger.info("[OK] BinanceDataHub 已启动 (60s 拉一次全市场, 200 req/min 令牌桶)")
            except Exception as e:
                logger.error(f"[FAIL] BinanceDataHub 启动失败: {e}")
                import traceback
                traceback.print_exc()

            # 反 import 扫描: 仅告警, 不阻塞启动 (防止后续代码偷偷直连 Binance REST)
            try:
                from pathlib import Path
                from scripts.check_no_direct_binance import run_check
                n = run_check(project_root=Path(project_root), fail_hard=False)
                if n == 0:
                    logger.info("[OK] 反直连扫描通过 - 无业务代码直连 Binance REST")
            except Exception as e:
                logger.debug(f"反直连扫描执行异常 (不影响启动): {e}")

            # 初始化实盘交易引擎
            live_engine = None
            try:
                from app.trading.binance_futures_engine import BinanceFuturesEngine
                db_config = config.get('database', {}).get('mysql', {})
                live_engine = BinanceFuturesEngine(db_config)
                logger.info("✅ 实盘交易引擎初始化成功")
            except Exception as e:
                logger.warning(f"⚠️  实盘交易引擎初始化失败: {e}")
                import traceback
                traceback.print_exc()

            # 初始化Telegram通知服务（需要先初始化，供其他服务使用）
            try:
                from app.services.trade_notifier import init_trade_notifier
                trade_notifier = init_trade_notifier(config)
                logger.info("✅ Telegram通知服务初始化成功")
            except Exception as e:
                logger.warning(f"⚠️  Telegram通知服务初始化失败: {e}")
                trade_notifier = None
            # 合约止盈止损监控服务已停用 — 改用独立 PositionSLTPMonitor
            # SmartExitOptimizer 只对非多策略持仓有效 (AI 策略等被跳过 SL/TP),
            # 因此需要 PositionSLTPMonitor 兜底所有模拟盘的硬 SL/TP 检查
            futures_monitor_service = None

            # 止盈止损监控服务（独立于 SmartExitOptimizer）
            # 负责所有模拟盘 (futures_positions) 的硬 SL/TP 检查
            # 覆盖范围: gemini_explore, gemini_predict, 及其他所有 source
            # SmartExitOptimizer 会跳过部分 AI 策略的 SL/TP, 所以此处必须启动
            sl_tp_monitor = None
            try:
                from app.services.position_sl_tp_monitor import init_sl_tp_monitor
                sl_tp_monitor = init_sl_tp_monitor(
                    interval_seconds=5.0,
                    source_filter='%',
                    api_base='http://localhost:9020',
                )
                logger.info("✅ 止盈止损监控服务初始化成功")
            except Exception as e:
                logger.warning(f"⚠️  止盈止损监控服务初始化失败: {e}")
                import traceback
                traceback.print_exc()
                sl_tp_monitor = None

            # 初始化实盘订单监控服务（限价单成交后自动设置止损止盈）
            try:
                from app.services.live_order_monitor import init_live_order_monitor

                db_config = config.get('database', {}).get('mysql', {})
                live_order_monitor = init_live_order_monitor(db_config, live_engine)
                logger.info("✅ 实盘订单监控服务初始化成功")
            except Exception as e:
                logger.warning(f"⚠️  实盘订单监控服务初始化失败: {e}")
                import traceback
                traceback.print_exc()
                live_order_monitor = None

            # Telegram通知服务已在前面初始化

            # 初始化用户认证服务
            try:
                from app.auth.auth_service import init_auth_service
                db_config = config.get('database', {}).get('mysql', {})
                jwt_config = config.get('auth', {})
                init_auth_service(db_config, jwt_config)
                logger.info("✅ 用户认证服务初始化成功")
            except Exception as e:
                logger.warning(f"⚠️  用户认证服务初始化失败: {e}")
                import traceback
                traceback.print_exc()

            # 初始化API密钥管理服务
            try:
                from app.services.api_key_service import init_api_key_service
                db_config = config.get('database', {}).get('mysql', {})
                init_api_key_service(db_config)
                logger.info("✅ API密钥管理服务初始化成功")
            except Exception as e:
                logger.warning(f"⚠️  API密钥管理服务初始化失败: {e}")
                import traceback
                traceback.print_exc()

            # 初始化用户交易引擎管理器
            try:
                from app.services.user_trading_engine_manager import init_engine_manager
                db_config = config.get('database', {}).get('mysql', {})
                init_engine_manager(db_config)
                logger.info("✅ 用户交易引擎管理器初始化成功")
            except Exception as e:
                logger.warning(f"⚠️  用户交易引擎管理器初始化失败: {e}")
                import traceback
                traceback.print_exc()

            logger.info("🎉 分析模块初始化完成！")

        except Exception as e:
            logger.error(f"❌ 模块初始化失败: {e}")
            import traceback
            traceback.print_exc()
            # 降级模式：所有模块设为None
            price_collector = None
            news_aggregator = None
            technical_analyzer = None
            sentiment_analyzer = None
            enhanced_dashboard = None
            price_cache_service = None
            futures_monitor_service = None
            live_order_monitor = None
            logger.warning("⚠️  系统以降级模式运行")

        logger.info("🚀 FastAPI 启动完成")
    
        try:
            from app.services.paper_fill_sync_service import init_paper_fill_sync_service
            _paper_sync = init_paper_fill_sync_service(interval_seconds=10.0)
            _paper_sync.start()
            logger.info("✅ 模拟盘成交实盘同步服务已启动（每10秒）")
        except Exception as e:
            logger.warning(f"⚠️  启动模拟盘实盘同步服务失败: {e}")

        # 启动止盈止损监控服务（每5秒检查模拟盘硬SL/TP）
        if sl_tp_monitor:
            try:
                sl_tp_monitor.start()
                logger.info("✅ 止盈止损监控服务已启动（每5秒检查）")
            except Exception as e:
                logger.warning(f"⚠️  启动止盈止损监控服务失败: {e}")
                sl_tp_monitor = None

        # 启动实盘订单监控服务（限价单成交后自动设置止损止盈）
        if live_order_monitor:
            try:
                live_order_monitor.start()
                logger.info("✅ 实盘订单监控服务已启动（每10秒检查限价单成交状态）")
            except Exception as e:
                logger.warning(f"⚠️  启动实盘订单监控任务失败: {e}")
                live_order_monitor = None

        try:
            import schedule

            # 定义12小时复盘分析任务
            def run_12h_retrospective():
                """执行12小时复盘分析"""
                try:
                    logger.info("=" * 80)
                    logger.info("🔍 开始执行12小时复盘分析...")
                    logger.info("=" * 80)

                    import subprocess
                    result = subprocess.run(
                        [sys.executable, str(project_root / 'app' / '12h_retrospective_analysis.py')],
                        capture_output=True,
                        text=True,
                        timeout=300,
                        encoding='utf-8',
                        errors='ignore'
                    )

                    if result.returncode == 0:
                        logger.info("✅ 12小时复盘分析完成")

                        # 保存分析结果
                        from datetime import datetime
                        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
                        report_dir = project_root / 'logs' / 'retrospective'
                        report_dir.mkdir(parents=True, exist_ok=True)

                        report_file = report_dir / f'analysis_{timestamp}.txt'
                        with open(report_file, 'w', encoding='utf-8') as f:
                            f.write(result.stdout)

                        logger.info(f"分析报告已保存: {report_file}")
                    else:
                        logger.error(f"❌ 12小时复盘分析失败: {result.stderr}")

                except subprocess.TimeoutExpired:
                    logger.error("❌ 12小时复盘分析超时")
                except Exception as e:
                    logger.error(f"❌ 12小时复盘分析失败: {e}")
                    import traceback
                    logger.error(traceback.format_exc())

            # 配置12小时复盘分析：每天00:00和12:00执行
            schedule.every().day.at("00:05").do(run_12h_retrospective)  # 错峰 UTC 00:00 整点 DB 高峰
            schedule.every().day.at("12:00").do(run_12h_retrospective)

            # 每日复盘报告：每天00:00 UTC 执行，通过 Telegram 推送
            def run_daily_review():
                """每日复盘报告——市场涨跌榜 + 开单表现 + 策略诊断，Telegram推送"""
                try:
                    logger.info("📊 开始执行每日复盘报告...")
                    result = subprocess.run(
                        [sys.executable, str(project_root / 'app' / 'daily_review_report.py')],
                        capture_output=True,
                        text=True,
                        timeout=120,
                        encoding='utf-8',
                        errors='ignore',
                        cwd=str(project_root),
                    )
                    if result.returncode == 0:
                        logger.info("✅ 每日复盘报告已发送至 Telegram")
                    else:
                        logger.error(f"❌ 每日复盘报告失败: {result.stderr[:300]}")
                except subprocess.TimeoutExpired:
                    logger.error("❌ 每日复盘报告超时")
                except Exception as e:
                    logger.error(f"❌ 每日复盘报告异常: {e}")

            schedule.every().day.at("00:12").do(run_daily_review)  # 错峰，避免与 12h 复盘同秒抢 DB

            # 盈亏日终任务已移至 scheduler.py (每天 02:05 统一执行 TOP50 + 评级)
            # 本文件不再重复注册，避免双重触发

            # ── AI 任务已移至 scheduler.py（统一调度引擎），每任务用独立后台线程运行 ──
            # 不在 main.py 重复注册，避免双重触发 + 阻塞 schedule_runner 主循环
            logger.info("[AI任务] Gemini/DeepSeek 探索/预测/情绪 由 scheduler.py 统一调度")


            # ── 独立子进程周期任务（与 FastAPI 主进程完全隔离）──────────────────────────
            # 每个存储过程调用都在独立 OS 子进程中运行；
            # asyncio.sleep 期间事件循环可自由处理 HTTP 请求；
            # 子进程慢/卡不会占用主进程线程池，也不影响其他任务。
            _call_proc_script = str(project_root / "scripts" / "call_proc.py")

            async def _periodic(proc_name, interval_seconds, name):
                """独立周期后台任务：sleep → 子进程执行存储过程 → sleep → ..."""
                proc = None
                try:
                    while True:
                        await asyncio.sleep(interval_seconds)
                        try:
                            proc = await asyncio.create_subprocess_exec(
                                sys.executable, _call_proc_script, proc_name,
                                stdout=asyncio.subprocess.DEVNULL,
                                stderr=asyncio.subprocess.PIPE,
                                cwd=str(project_root)
                            )
                            _, stderr = await asyncio.wait_for(proc.communicate(), timeout=300)
                            if proc.returncode != 0 and stderr:
                                logger.warning(f"⚠️ 周期任务 [{name}]: {stderr.decode(errors='replace')[:300]}")
                            else:
                                logger.debug(f"✅ 周期任务 [{name}] 完成")
                        except asyncio.TimeoutError:
                            logger.warning(f"⚠️ 周期任务 [{name}] 超时，已终止")
                            if proc is not None and proc.returncode is None:
                                try:
                                    proc.kill()
                                    await asyncio.wait_for(proc.wait(), timeout=5.0)
                                except Exception:
                                    pass
                        except Exception as e:
                            logger.error(f"❌ 周期任务 [{name}] 异常: {e}")
                        finally:
                            proc = None
                except asyncio.CancelledError:
                    if proc is not None and proc.returncode is None:
                        try:
                            proc.kill()
                            await asyncio.wait_for(proc.wait(), timeout=5.0)
                        except Exception:
                            pass
                    raise

            # coin_scores 已下线（migration 025）：不再调度 update_all_coin_scores / calculate_coin_score
            if os.getenv("ENABLE_APP_COIN_SCORE_PROC", "0").strip().lower() in ("1", "true", "yes", "on"):
                logger.warning(
                    "[评分更新] ENABLE_APP_COIN_SCORE_PROC=1 已忽略：coin_scores 已下线，"
                    "请 unset 该环境变量"
                )
            else:
                logger.info("[评分更新] coin_scores 已下线（无 EVENT / 无周期任务）")
            spawn(_periodic("update_technical_signals_cache",    15 * 60,  "技术信号缓存(15m)"))
            spawn(_periodic("update_dashboard_hyperliquid_cache",30 * 60,  "Dashboard聪明钱(30m)"))
            spawn(_periodic("update_data_management_stats_cache",2 * 3600, "数据管理统计(2h)"))
            spawn(_periodic("update_collection_status_cache",    2 * 3600, "数据采集情况(2h)"))

            # Dashboard 快照预计算（每5分钟，前端一次调用即可获取全部数据）
            async def _dashboard_snapshot_loop():
                await asyncio.sleep(30)  # 等待服务启动稳定
                while True:
                    try:
                        from app.services.dashboard_snapshot_service import update_dashboard_snapshot
                        loop = asyncio.get_event_loop()
                        await loop.run_in_executor(None, update_dashboard_snapshot)
                    except Exception as e:
                        logger.error(f"[dashboard_snapshot] loop error: {e}")
                    await asyncio.sleep(5 * 60)

            spawn(_dashboard_snapshot_loop())
            logger.info("Dashboard快照预计算任务已启动（每5分钟更新）")

            # watchdog 已移除 — fast_collector_service 和 ws_kline_collector_service
            # 改由 systemd 管理 (见 deploy/*.service)
            # 进程自愈逻辑已在 binance_ws_kline_collector.py 内置 (recv timeout 重连)

            # ── WS K线数据新鲜度监控 ─────────────────────────────────────────────
            # 每 5 分钟检查 kline_data 中 5m/15m 最新 timestamp.
            # 超过阈值未更新 -> WS 可能卡死, TG 告警.
            # 阈值: 5m K线 close + 落盘 ~1-2s, 留 2 分钟缓冲 = 7 分钟.
            # 告警去重: 同 timeframe 4 小时内只告警一次, 避免 TG 刷屏.
            async def _ws_kline_health_check_loop():
                import pymysql as _pymysql
                from app.services.trade_notifier import get_trade_notifier as _get_notifier

                _STALE_THRESHOLD_MIN = {'5m': 7, '15m': 17}  # 周期 + 2min 缓冲
                _CHECK_INTERVAL_S = 5 * 60
                _ALERT_COOLDOWN_S = 4 * 3600  # 4 小时冷却, 避免 TG 刷屏

                last_alert_at: dict = {}
                in_alert_state: dict = {}

                mysql_cfg = config.get('database', {}).get('mysql', {})
                db_cfg = {
                    'host': mysql_cfg.get('host'),
                    'port': int(mysql_cfg.get('port', 3306)),
                    'user': mysql_cfg.get('user'),
                    'password': mysql_cfg.get('password'),
                    'database': mysql_cfg.get('database'),
                    'charset': 'utf8mb4',
                    'connect_timeout': 5,
                    'read_timeout': 10,
                    'write_timeout': 10,
                }

                await asyncio.sleep(120)  # 启动延迟, 等 ws_kline_collector 完成 hydration

                import time as _time
                while True:
                    try:
                        conn = _pymysql.connect(**db_cfg)
                        try:
                            with conn.cursor() as cur:
                                cur.execute(
                                    """
                                    SELECT timeframe, MAX(`timestamp`) AS latest,
                                           TIMESTAMPDIFF(SECOND, MAX(`timestamp`), NOW()) AS stale_sec
                                    FROM kline_data
                                    WHERE exchange = 'binance_futures'
                                      AND timeframe IN ('5m', '15m')
                                      AND `timestamp` > NOW() - INTERVAL 2 HOUR
                                    GROUP BY timeframe
                                    """
                                )
                                rows = cur.fetchall()
                        finally:
                            conn.close()

                        now = _time.time()
                        seen_tfs = set()
                        for row in rows:
                            tf, latest, stale_sec = row[0], row[1], int(row[2] or 0)
                            seen_tfs.add(tf)
                            threshold_sec = _STALE_THRESHOLD_MIN.get(tf, 7) * 60
                            is_stale = stale_sec > threshold_sec
                            stale_min = stale_sec / 60.0

                            if is_stale:
                                last_at = last_alert_at.get(tf, 0)
                                if now - last_at > _ALERT_COOLDOWN_S:
                                    last_alert_at[tf] = now
                                    msg = (
                                        f"[WS 告警] kline_data {tf} 数据 {stale_min:.1f} 分钟未更新\n"
                                        f"最新时间: {latest}\n"
                                        f"可能 WS 卡死, 请检查 ws_kline_collector_service 日志"
                                    )
                                    logger.warning(msg)
                                    # 不再发送 TG 通知，避免过多告警
                                in_alert_state[tf] = True
                            else:
                                if in_alert_state.get(tf):
                                    msg = f"[WS 恢复] kline_data {tf} 数据已恢复 (stale={stale_min:.1f}min)"
                                    logger.info(msg)
                                    # 不再发送 TG 通知
                                    in_alert_state[tf] = False

                        # 完全没查到记录的 timeframe (2 小时内零数据) 也算告警
                        for tf in _STALE_THRESHOLD_MIN.keys():
                            if tf not in seen_tfs:
                                last_at = last_alert_at.get(tf, 0)
                                if now - last_at > _ALERT_COOLDOWN_S:
                                    last_alert_at[tf] = now
                                    msg = (
                                        f"[WS 告警] kline_data {tf} 2 小时内零数据\n"
                                        f"WS 可能完全未连接, 请检查 ws_kline_collector_service"
                                    )
                                    logger.warning(msg)
                                    # 不再发送 TG 通知
                                in_alert_state[tf] = True

                    except Exception as e:
                        logger.error(f"[WS HEALTH] 健康检查异常: {e}")

                    await asyncio.sleep(_CHECK_INTERVAL_S)

            spawn(_ws_kline_health_check_loop())
            logger.info("WS K线数据新鲜度监控已启动 (每 5 分钟检查 5m/15m, 阈值 7/17 min)")

            # schedule 仅保留用于定时点任务（每天00:00和12:00的复盘分析）
            async def schedule_runner():
                """运行 schedule 中的定时点任务（复盘分析等），在线程池执行避免阻塞"""
                loop = asyncio.get_event_loop()
                while True:
                    try:
                        await loop.run_in_executor(None, schedule.run_pending)
                    except Exception as e:
                        logger.error(f"[调度主循环] run_pending 异常: {e}", exc_info=True)
                    # 智能休眠: 用 idle_seconds 动态调节
                    _idle = schedule.idle_seconds()
                    if _idle is None or _idle <= 0:
                        _sleep = 30
                    elif _idle > 120:
                        _sleep = 120
                    else:
                        _sleep = max(int(_idle) + 1, 5)
                    await asyncio.sleep(_sleep)

            spawn(schedule_runner())
            logger.info("✅ 12小时复盘分析服务已启动（每天 00:05/12:00 UTC 执行）")
            logger.info("✅ 子进程周期调度已启动：技术信号15m / Dashboard聪明钱30m / 数据管理&采集情况2h")

        except Exception as e:
            logger.warning(f"⚠️  启动后台定时任务失败: {e}")
            import traceback
            traceback.print_exc()

        # data_cache 初始同步 (后台线程, 不阻塞启动)
        try:
            from app.services.data_cache_service import sync_settings_cache
            import threading as _t
            _t.Thread(target=sync_settings_cache, daemon=True, name="InitSettingsCache").start()
            logger.info("[data_cache] settings_cache 初始同步已提交 (后台)")
        except Exception as e:
            logger.warning(f"[data_cache] 初始同步失败: {e}")

        async def _event_loop_lag_watchdog() -> None:
            """记录 FastAPI 事件循环卡顿，帮助定位 main 假死。"""
            interval = 1.0
            warn_threshold = float(os.getenv("MAIN_LOOP_LAG_WARN_S", "5"))
            dump_threshold = float(os.getenv("MAIN_LOOP_LAG_DUMP_S", "15"))
            dump_cooldown = float(os.getenv("MAIN_LOOP_LAG_DUMP_COOLDOWN_S", "300"))
            next_expected = time.monotonic() + interval
            last_dump_at = 0.0
            while True:
                await asyncio.sleep(interval)
                now = time.monotonic()
                lag = now - next_expected
                next_expected = now + interval
                if lag < warn_threshold:
                    continue
                logger.warning(f"[MAIN WATCHDOG] FastAPI 事件循环卡顿 {lag:.2f}s")
                if lag < dump_threshold or (now - last_dump_at) < dump_cooldown:
                    continue
                last_dump_at = now
                dump_path = log_dir / f"main_hang_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}.dump"
                try:
                    with open(dump_path, "w", encoding="utf-8") as fp:
                        faulthandler.dump_traceback(file=fp, all_threads=True)
                    logger.warning(f"[MAIN WATCHDOG] 已写入线程栈: {dump_path}")
                except Exception as e:
                    logger.warning(f"[MAIN WATCHDOG] 写入线程栈失败: {e}")

        spawn(_event_loop_lag_watchdog())
        logger.info("✅ FastAPI 事件循环卡顿监控已启动")


        logger.info(f"[启动] 后台模块初始化完成 (+{time.monotonic() - _boot_t0:.1f}s)")

    spawn(_deferred_main_startup())
    logger.info(f"[启动] HTTP 端口即将开放 (+{time.monotonic() - _boot_t0:.1f}s)，重量级服务后台加载")

    yield

    # 关闭时的清理工作
    logger.info("👋 关闭系统...")

    async def _await_cancelled_task(task, name: str, timeout: float = 5.0) -> None:
        """等待已取消的后台任务退出，避免 systemd stop 被悬挂任务拖到超时."""
        if not task or task.done():
            return
        try:
            await asyncio.wait_for(task, timeout=timeout)
        except asyncio.CancelledError:
            pass
        except asyncio.TimeoutError:
            logger.warning(f"⚠️  {name} 停止等待超时({timeout:.0f}s)，继续关闭")
        except Exception as e:
            logger.warning(f"⚠️  {name} 停止时异常: {e}")

    async def _cancel_background_tasks() -> None:
        pending = [t for t in bg_tasks if not t.done()]
        for task in pending:
            task.cancel()
        if not pending:
            return
        _done, still_pending = await asyncio.wait(pending, timeout=8.0)
        if still_pending:
            logger.warning(
                f"⚠️  {len(still_pending)} 个后台任务取消后仍未退出，继续关闭"
            )

    try:
        await _cancel_background_tasks()
        logger.info("✅ 后台周期任务已取消")
    except Exception as e:
        logger.warning(f"⚠️  后台任务取消异常: {e}，继续关闭")

    try:
        from app.services.paper_fill_sync_service import get_paper_fill_sync_service
        _paper_sync_svc = get_paper_fill_sync_service()
        if _paper_sync_svc:
            _paper_sync_svc.stop()
            await _await_cancelled_task(
                getattr(_paper_sync_svc, "_task", None),
                "模拟盘实盘同步服务",
                timeout=5.0,
            )
            logger.info("✅ 模拟盘实盘同步服务已停止")
    except Exception as e:
        logger.warning(f"⚠️  停止模拟盘实盘同步服务失败: {e}")

    # 停止合约止盈止损监控服务
    if futures_monitor_service:
        try:
            futures_monitor_service.stop_monitor()
            logger.info("✅ 合约止盈止损监控服务已停止")
        except Exception as e:
            logger.warning(f"⚠️  停止合约止盈止损监控服务失败: {e}")

    # 停止实盘订单监控服务
    if live_order_monitor:
        try:
            live_order_monitor.stop()
            await _await_cancelled_task(
                getattr(live_order_monitor, "task", None),
                "实盘订单监控服务",
                timeout=5.0,
            )
            logger.info("✅ 实盘订单监控服务已停止")
        except Exception as e:
            logger.warning(f"⚠️  停止实盘订单监控服务失败: {e}")

    # 停止止盈止损监控服务
    if sl_tp_monitor:
        try:
            sl_tp_monitor.stop()
            await _await_cancelled_task(
                getattr(sl_tp_monitor, "_task", None),
                "止盈止损监控服务",
                timeout=5.0,
            )
            logger.info("✅ 止盈止损监控服务已停止")
        except Exception as e:
            logger.warning(f"⚠️  停止止盈止损监控服务失败: {e}")

    # 停止价格缓存服务
    if price_cache_service:
        try:
            stop_global_price_cache()
        except Exception as e:
            logger.warning(f"停止价格缓存服务失败: {e}")

    # 停止 BinanceDataHub
    try:
        from app.services.binance_data_hub import stop_global_data_hub
        await asyncio.wait_for(stop_global_data_hub(), timeout=8.0)
        logger.info("[OK] BinanceDataHub 已停止")
    except asyncio.TimeoutError:
        logger.warning("停止 BinanceDataHub 超时(8s)，继续关闭")
    except Exception as e:
        logger.warning(f"停止 BinanceDataHub 失败: {e}")

    try:
        from app.database.connection_pool import close_global_pool
        close_global_pool()
        logger.info("[OK] API 连接池已关闭")
    except Exception as e:
        logger.warning(f"关闭 API 连接池失败: {e}")

    # Windows兼容性：简化关闭逻辑，不调用可能阻塞的close()方法
    # 让Python的垃圾回收机制自动清理资源
    logger.info("🎉 FastAPI 已关闭")


# 创建FastAPI应用
app = FastAPI(
    title="加密货币交易分析系统",
    description="基于技术指标和新闻情绪的交易信号生成系统",
    version="1.0.0",
    lifespan=lifespan
)

# 配置CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # 生产环境应限制具体域名
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 挂载静态文件目录（必须在这里挂载，因为通过 uvicorn -m 启动时 if __name__ == "__main__" 不会执行）
try:
    static_dir = project_root / "static"
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")
    logger.info(f"✅ 静态文件目录已挂载: /static -> {static_dir}")
except Exception as e:
    logger.error(f"❌ 静态文件挂载失败: {e}")
    import traceback
    traceback.print_exc()

# 注册用户认证API路由
try:
    from app.api.auth_api import router as auth_router
    app.include_router(auth_router, prefix="/api")
    logger.info("✅ 用户认证API路由已注册 (/api/auth)")
except Exception as e:
    logger.warning(f"⚠️  用户认证API路由注册失败: {e}")
    import traceback
    traceback.print_exc()

# 注册API密钥管理路由
try:
    from app.api.api_keys_api import router as api_keys_router
    app.include_router(api_keys_router)
    logger.info("✅ API密钥管理路由已注册 (/api/api-keys)")
except Exception as e:
    logger.warning(f"⚠️  API密钥管理路由注册失败: {e}")
    import traceback
    traceback.print_exc()

from app.api.paper_roll_api import router as paper_roll_router
app.include_router(paper_roll_router)

# 注册 BinanceDataHub HTTP 接口 (供独立进程跨进程访问 hub)
try:
    from app.api.datahub_api import router as datahub_router
    app.include_router(datahub_router)
    logger.info("[OK] BinanceDataHub HTTP 接口已注册 (/api/datahub/*)")
except Exception as e:
    logger.warning(f"BinanceDataHub HTTP 接口注册失败: {e}")
    import traceback
    traceback.print_exc()

# 交易记录和模拟账户的只读查询
from app.api.trade_history_api import router as trade_history_router
app.include_router(trade_history_router)
# 注册系统配置API路由
try:
    from app.api.system_settings_api import router as system_settings_router
    app.include_router(system_settings_router)
    logger.info("✅ 系统配置API路由已注册 (/api/system)")
except Exception as e:
    logger.warning(f"⚠️  系统配置API路由注册失败: {e}")
    import traceback
    traceback.print_exc()

# 注册实盘交易API路由
try:
    from app.api.live_trading_api import router as live_trading_router
    app.include_router(live_trading_router)
    logger.info("✅ 实盘交易API路由已注册")
except Exception as e:
    logger.warning(f"⚠️  实盘交易API路由注册失败: {e}")
    import traceback
    traceback.print_exc()

# 注册复盘合约API路由
try:
    from app.api.futures_review_api import router as futures_review_router
    app.include_router(futures_review_router)
    logger.info("✅ 复盘合约API路由已注册")
except Exception as e:
    logger.warning(f"⚠️  复盘合约API路由注册失败: {e}")
    import traceback
    traceback.print_exc()

# 注册 Big4 分析 API 路由
try:
    from app.api.big4_analysis_api import deepseek_big4_router
    app.include_router(deepseek_big4_router)
    logger.info("[Big4分析] API路由已注册 (DeepSeek；Gemini Big4 已下线)")
except Exception as e:
    logger.warning(f"[Big4分析] API路由注册失败: {e}")
    import traceback
    traceback.print_exc()

# 注册 AI Shadow 对比 API 路由
try:
    from app.api.ai_shadow_api import router as ai_shadow_router
    app.include_router(ai_shadow_router)
    logger.info("[AI Shadow] API路由已注册")
except Exception as e:
    logger.warning(f"[AI Shadow] API路由注册失败: {e}")
    import traceback
    traceback.print_exc()

try:
    from app.api.advisor_api import router as advisor_router
    app.include_router(advisor_router)
    logger.info("[顾问审核] API路由已注册 (/api/advisor)")
except Exception as e:
    logger.warning(f"[顾问审核] API路由注册失败: {e}")

# 注册企业金库监控API路由
ENABLE_CORPORATE_TREASURY = True  # 启用企业金库API

if ENABLE_CORPORATE_TREASURY:
    try:
        from app.api.corporate_treasury import router as corporate_treasury_router
        app.include_router(corporate_treasury_router)
        logger.info("✅ 企业金库监控API路由已注册")
    except Exception as e:
        logger.warning(f"⚠️  企业金库监控API路由注册失败: {e}")
        import traceback
        traceback.print_exc()
else:
    logger.warning("⚠️  企业金库监控API已禁用（ENABLE_CORPORATE_TREASURY=False）")

# 注册ETF数据API路由
try:
    from app.api.etf_api import router as etf_router
    app.include_router(etf_router)
    logger.info("✅ ETF数据API路由已注册")
except Exception as e:
    logger.warning(f"⚠️  ETF数据API路由注册失败: {e}")
    import traceback
    traceback.print_exc()

# 注册区块链Gas统计API路由
try:
    from app.api.blockchain_gas_api import router as blockchain_gas_router
    app.include_router(blockchain_gas_router)
    logger.info("✅ 区块链Gas统计API路由已注册")
except Exception as e:
    logger.warning(f"⚠️  区块链Gas统计API路由注册失败: {e}")
    import traceback
    traceback.print_exc()

# 注册数据管理API路由
try:
    from app.api.data_management_api import router as data_management_router
    app.include_router(data_management_router)
    logger.info("✅ 数据管理API路由已注册")
except Exception as e:
    logger.warning(f"⚠️  数据管理API路由注册失败: {e}")
    import traceback
    traceback.print_exc()


# 注册主API路由（包含价格、分析等通用接口）
try:
    from app.api.routes import router as main_router
    app.include_router(main_router)
    logger.info("✅ 主API路由已注册（/api/prices, /api/news 等）")
except Exception as e:
    logger.warning(f"⚠️  主API路由注册失败: {e}")
    import traceback
    traceback.print_exc()

# 盈亏分析和复盘共用的统计
from app.api.top50_api import router as top50_router
app.include_router(top50_router)
try:
    from app.api.binance_news_api import router as binance_news_router
    app.include_router(binance_news_router)
    logger.info("Binance 公告监控API路由已注册（/api/binance-news）")
except Exception as e:
    logger.warning("Binance 公告监控API路由注册失败: %s", e)
    import traceback
    traceback.print_exc()

# 注册操作手册API路由
try:
    from app.api.trading_manual_api import router as trading_manual_router
    from app.api.trading_manual_api import init_tables
    app.include_router(trading_manual_router)
    init_tables()  # 建表 + 初始数据（幂等）
    logger.info("✅ 操作手册API路由已注册（/api/trading-manual）")
except Exception as e:
    logger.warning("⚠️  操作手册API路由注册失败: %s", e)
    import traceback
    traceback.print_exc()

# 注册 data_cache API 路由 (性能优化缓存)
try:
    from app.api.data_cache_api import router as data_cache_router
    app.include_router(data_cache_router)
    logger.info("✅ data_cache API路由已注册 (/api/data-cache)")
except Exception as e:
    logger.warning(f"⚠️  data_cache API路由注册失败: {e}")

# ==================== API路由 ====================

@app.get("/")
async def root():
    """首页 - 返回主页HTML"""
    index_path = project_root / "templates" / "index.html"
    if index_path.exists():
        return FileResponse(str(index_path))
    else:
        return {
            "name": "加密货币交易分析系统",
            "version": "1.0.0",
            "status": "running",
            "docs": "/docs",
            "endpoints": {
                "价格查询": "/api/price/{symbol}",
                "新闻情绪": "/api/news/{symbol}",
            }
        }


@app.get("/login")
async def login_page():
    """登录页面"""
    login_path = project_root / "templates" / "login.html"
    if login_path.exists():
        return FileResponse(str(login_path))
    else:
        raise HTTPException(status_code=404, detail="登录页面未找到")


@app.get("/register")
async def register_page():
    """注册页面"""
    register_path = project_root / "templates" / "register.html"
    if register_path.exists():
        return FileResponse(str(register_path))
    else:
        raise HTTPException(status_code=404, detail="注册页面未找到")


@app.get("/api-keys")
async def api_keys_page(request: Request):
    """API密钥管理页面"""
    return await _serve_desktop_template(request, "api-keys.html", "API密钥管理页面未找到")


@app.get("/favicon.ico")
async def favicon():
    """返回 favicon - 使用AlphaFlow Logo"""
    # 优先使用Logo作为favicon
    logo_path = project_root / "static" / "images" / "logo" / "alphaflow-logo-minimal.svg"
    if logo_path.exists():
        return FileResponse(str(logo_path), media_type="image/svg+xml")
    # 如果有 favicon.ico 文件，返回它
    favicon_path = project_root / "static" / "favicon.ico"
    if favicon_path.exists():
        return FileResponse(str(favicon_path))
    # 否则返回 204 No Content，浏览器会使用默认图标
    from fastapi.responses import Response
    return Response(status_code=204)


@app.get("/HYPERLIQUID_INDICATORS_GUIDE.md")
async def hyperliquid_guide():
    """返回 Hyperliquid 指标说明文档"""
    guide_path = project_root / "HYPERLIQUID_INDICATORS_GUIDE.md"
    if guide_path.exists():
        return FileResponse(str(guide_path), media_type="text/markdown")
    else:
        raise HTTPException(status_code=404, detail="文档未找到")


@app.get("/corporate-treasury")
@app.get("/corporate_treasury")
async def corporate_treasury_page(request: Request):
    """企业金库监控页面"""
    return await _serve_desktop_template(request, "corporate_treasury.html", "Page not found")

@app.get("/blockchain-gas")
@app.get("/blockchain_gas")
async def blockchain_gas_page(request: Request):
    """区块链Gas统计页面"""
    return await _serve_desktop_template(request, "blockchain_gas.html", "Page not found")



@app.get("/data_management")
@app.get("/data-management")
async def data_management_page(request: Request):
    """数据管理页面"""
    return await _serve_desktop_template(request, "data_management.html", "数据管理页面未找到")


def _parse_mobile_session(request: Request):
    """解析 mobile_session cookie，返回 (user_id, role) 或 (None, None)"""
    import hmac as _hmac, os as _os
    token = request.cookies.get("mobile_session", "")
    if not token:
        return None, None
    parts = token.split(":")
    if len(parts) != 3:
        return None, None
    user_id, role, sig = parts
    secret = _os.getenv('SECRET_KEY', 'mobile_secret_2026').encode()
    payload = f"{user_id}:{role}"
    expected = _hmac.new(secret, payload.encode(), 'sha256').hexdigest()
    if not _hmac.compare_digest(sig, expected):
        return None, None
    return int(user_id), role


def _check_admin_cookie(request: Request) -> bool:
    """验证是否为admin：优先检查 mobile_session(role=admin)，其次检查旧 admin_token"""
    # 方式1：mobile_session cookie（新登录方式）
    user_id, role = _parse_mobile_session(request)
    if user_id is not None and role == 'admin':
        return True
    # 方式2：旧 admin_token cookie（system_settings.admin_password）
    import hashlib, pymysql, os
    token = request.cookies.get("admin_token", "")
    if not token:
        return False
    try:
        conn = pymysql.connect(
            host=os.getenv("DB_HOST", "localhost"),
            port=int(os.getenv("DB_PORT", 3306)),
            user=os.getenv("DB_USER", "root"),
            password=os.getenv("DB_PASSWORD", ""),
            database=os.getenv("DB_NAME", "binance-data"),
            cursorclass=pymysql.cursors.DictCursor,
        )
        cur = conn.cursor()
        cur.execute("SELECT setting_value FROM system_settings WHERE setting_key='admin_password'")
        row = cur.fetchone()
        cur.close()
        conn.close()
        if not row:
            return False
        expected = hashlib.sha256(row["setting_value"].encode()).hexdigest()
        return token == expected
    except Exception:
        return False


async def _serve_desktop_template(request: Request, template_name: str, not_found: str = "Page not found"):
    """Render desktop page with shared sidebar partial (Jinja2)."""
    p = project_root / "templates" / template_name
    if not p.exists():
        raise HTTPException(status_code=404, detail=not_found)
    return render_desktop_page(request, template_name)


@app.get("/m/login")
async def mobile_login_page():
    """手机端管理员登录页"""
    p = project_root / "templates" / "mobile_login.html"
    if p.exists():
        return FileResponse(str(p))
    raise HTTPException(status_code=404, detail="mobile_login.html not found")


@app.get("/m/settings")
async def mobile_settings_page(request: Request):
    """手机端系统设置页面（仅admin可访问）"""
    if not _check_admin_cookie(request):
        return RedirectResponse(url="/m/login?next=/m/settings", status_code=302)
    p = project_root / "templates" / "mobile_settings.html"
    if p.exists(): return FileResponse(str(p))
    raise HTTPException(status_code=404, detail="mobile_settings.html not found")


@app.get("/m/live")
async def mobile_live_page(request: Request):
    """手机端实盘合约页面（需登录，admin可见所有账号）"""
    user_id, role = _parse_mobile_session(request)
    if user_id is None:
        return RedirectResponse(url="/m/login?next=/m/live", status_code=302)
    p = project_root / "templates" / "mobile_live.html"
    if not p.exists():
        raise HTTPException(status_code=404, detail="mobile_live.html not found")
    # 同时生成 JWT token 注入页面，确保 authFetch 有效
    from app.auth.auth_service import get_auth_service
    import pymysql as _pymysql, os as _os
    try:
        _conn = _pymysql.connect(
            host=_os.getenv("DB_HOST","localhost"), port=int(_os.getenv("DB_PORT",3306)),
            user=_os.getenv("DB_USER","root"), password=_os.getenv("DB_PASSWORD",""),
            database=_os.getenv("DB_NAME","binance-data"), cursorclass=_pymysql.cursors.DictCursor)
        _cur = _conn.cursor()
        _cur.execute("SELECT id, username, role FROM users WHERE id=%s", (user_id,))
        _u = _cur.fetchone(); _cur.close(); _conn.close()
        _auth = get_auth_service()
        access_token = _auth.create_access_token(user_id=_u['id'], username=_u['username'], role=_u['role']) if _u else ''
    except Exception:
        access_token = ''
    html = p.read_text(encoding="utf-8")
    inject = (f'<script>window.__USER_ID__={user_id};window.__USER_ROLE__="{role}";'
              f'window.__ACCESS_TOKEN__="{access_token}";</script>')
    html = html.replace("</head>", inject + "\n</head>", 1)
    from fastapi.responses import HTMLResponse
    return HTMLResponse(html)


@app.get("/m/manual")
async def mobile_manual_page(request: Request):
    """手机端交易操作手册页面"""
    return await _serve_desktop_template(request, "trading_manual.html", "trading_manual.html not found")


@app.get("/health")
async def health_check():
    """健康检查（starting=端口已开但后台模块仍在加载）"""
    ready = price_cache_service is not None and enhanced_dashboard is not None
    return {
        "status": "healthy" if ready else "starting",
        "modules": {
            "price_collector": price_collector is not None,
            "news_aggregator": news_aggregator is not None,
            "technical_analyzer": technical_analyzer is not None,
            "sentiment_analyzer": sentiment_analyzer is not None,
            "enhanced_dashboard": enhanced_dashboard is not None,
            "price_cache": price_cache_service is not None,
        },
    }


@app.get("/dashboard")
async def dashboard_page(request: Request):
    """
    增强版仪表盘页面
    """
    return await _serve_desktop_template(request, "dashboard.html", "Dashboard page not found")




@app.get("/dashboard_new")
async def dashboard_new_page():
    """
    新版仪表盘页面（Gate.io风格）
    """
    dashboard_path = project_root / "templates" / "dashboard_new.html"
    if dashboard_path.exists():
        return FileResponse(str(dashboard_path))
    else:
        raise HTTPException(status_code=404, detail="New dashboard page not found")


@app.get("/system-settings")
async def system_settings_page(request: Request):
    """
    系统配置页面
    """
    return await _serve_desktop_template(request, "system_settings.html", "System settings page not found")


@app.get("/etf-data")
@app.get("/etf_data")
async def etf_data_page(request: Request):
    """
    ETF数据监控页面
    """
    return await _serve_desktop_template(request, "etf_data.html", "ETF data page not found")


@app.get("/strategy")
async def strategy_manager_page():
    """
    策略管理页面
    """
    strategy_path = project_root / "app" / "web" / "templates" / "strategy_manager.html"
    if strategy_path.exists():
        return FileResponse(str(strategy_path))
    else:
        raise HTTPException(status_code=404, detail="Strategy manager page not found")


@app.get("/templates/dashboard.html")
async def dashboard_page_alt(request: Request):
    """
    增强版仪表盘页面 (备用路径)
    """
    return await _serve_desktop_template(request, "dashboard.html", "Dashboard page not found")


@app.get("/top50")
async def top50_page(request: Request):
    """盈亏分析页面（TOP50盈利 / 白名单 / 亏损）"""
    return await _serve_desktop_template(request, "top50.html", "TOP100 page not found")


@app.get("/binance-news")
async def binance_news_page(request: Request):
    """Binance 公告监控页面"""
    return await _serve_desktop_template(request, "binance_news.html", "Binance news page not found")


@app.get("/trading-manual")
@app.get("/trading_manual")
async def trading_manual_page(request: Request):
    """交易操作手册页面"""
    return await _serve_desktop_template(request, "trading_manual.html", "Trading manual page not found")


@app.get("/coin_futures_trading")
async def coin_futures_trading_page(request: Request):
    """
    交易记录页面（U本位历史成交）
    """
    return await _serve_desktop_template(request, "coin_futures_trading.html", "Coin futures trading page not found")


@app.get("/live_trading")
async def live_trading_page(request: Request):
    """
    实盘合约交易页面（注入JWT token供前端API鉴权）
    """
    live_path = project_root / "templates" / "live_trading.html"
    if not live_path.exists():
        raise HTTPException(status_code=404, detail="Live trading page not found")
    access_token = ''
    try:
        auth_header = request.headers.get('Authorization', '')
        if auth_header.startswith('Bearer '):
            access_token = auth_header[7:]
        if not access_token:
            user_id, role = _parse_mobile_session(request)
            if user_id:
                import pymysql as _pymysql, os as _os
                from app.auth.auth_service import get_auth_service as _get_auth_service
                _conn = _pymysql.connect(
                    host=_os.getenv("DB_HOST", "localhost"), port=int(_os.getenv("DB_PORT", 3306)),
                    user=_os.getenv("DB_USER", "root"), password=_os.getenv("DB_PASSWORD", ""),
                    database=_os.getenv("DB_NAME", "binance-data"), cursorclass=_pymysql.cursors.DictCursor)
                _cur = _conn.cursor()
                _cur.execute("SELECT id, username, role FROM users WHERE id=%s", (user_id,))
                _u = _cur.fetchone(); _cur.close(); _conn.close()
                if _u:
                    access_token = _get_auth_service().create_access_token(
                        user_id=_u['id'], username=_u['username'], role=_u['role'])
    except Exception:
        pass
    html = render_desktop_html(request, "live_trading.html")
    inject = f'<script>window.__ACCESS_TOKEN__="{access_token}";</script>'
    html = html.replace("</head>", inject + "\n</head>", 1)
    return HTMLResponse(html)


@app.get("/futures_review")
async def futures_review_page(request: Request):
    """
    复盘合约(24H)页面
    """
    return await _serve_desktop_template(request, "futures_review.html", "Futures review page not found")


@app.get("/gemini_explore")
@app.get("/brain_strategy")
@app.get("/midline_strategy")
async def retired_strategy_page():
    from fastapi.responses import RedirectResponse
    return RedirectResponse(url="/paper_roll")


@app.get("/ai_shadow_compare")
async def ai_shadow_compare_page(request: Request):
    """AI Shadow 对比 — Teacher vs 规则引擎 (不开仓)."""
    return await _serve_desktop_template(request, "ai_shadow_compare.html", "AI Shadow compare page not found")


@app.get("/advisor_reviews")
async def advisor_reviews_page(request: Request):
    """顾问审核记录 — 开仓 / 持仓（当前以 DeepSeek / GPT 为主）。"""
    return await _serve_desktop_template(request, "advisor_reviews.html", "Advisor reviews page not found")


@app.get("/gemini_advisor_reviews")
async def gemini_advisor_reviews_page():
    """兼容旧入口：Gemini 顾问审核页已更名。"""
    from fastapi.responses import RedirectResponse
    return RedirectResponse(url="/advisor_reviews")


@app.get("/strategy_analyzer")
async def strategy_analyzer_page():
    """
    48小时策略分析与参数优化页面
    """
    analyzer_path = project_root / "templates" / "strategy_analyzer.html"
    if analyzer_path.exists():
        return FileResponse(str(analyzer_path))
    else:
        raise HTTPException(status_code=404, detail="Strategy analyzer page not found")


@app.get("/strategy_manager")
async def strategy_manager_page_alt():
    """
    策略管理页面（备用路径）
    """
    strategy_path = project_root / "app" / "web" / "templates" / "strategy_manager.html"
    if strategy_path.exists():
        return FileResponse(str(strategy_path))
    else:
        raise HTTPException(status_code=404, detail="Strategy manager page not found")


@app.get("/api/price/{symbol:path}")
async def get_price(symbol: str):
    """
    获取实时价格

    Args:
        symbol: 交易对，如 BTC/USDT 或 BTC-USDT（支持URL编码的斜杠）
    """
    try:
        # URL解码，然后替换URL中的符号
        from urllib.parse import unquote
        symbol = unquote(symbol)
        symbol = symbol.replace('-', '/')

        if not price_collector:
            raise HTTPException(status_code=503, detail="价格采集器未初始化")

        price_data = await price_collector.fetch_best_price(symbol)

        if not price_data:
            raise HTTPException(status_code=404, detail=f"未找到价格数据: {symbol}")

        return price_data

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"获取价格失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/news/{symbol}")
async def get_news_sentiment(
    symbol: str,
    hours: int = 24
):
    """
    获取新闻情绪

    Args:
        symbol: 币种代码，如 BTC
        hours: 统计过去多少小时的新闻
    """
    try:
        # 提取币种代码
        if '/' in symbol:
            symbol = symbol.split('/')[0]
        symbol = symbol.replace('-', '').upper()

        # 采集新闻
        sentiment = await news_aggregator.get_symbol_sentiment(symbol, hours)

        return sentiment

    except Exception as e:
        logger.error(f"获取新闻情绪失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/config")
async def get_config():
    """获取当前配置"""
    try:
        # 确保 symbols 是列表
        symbols = config.get('symbols', [])
        if not isinstance(symbols, list):
            symbols = list(symbols) if symbols else []

        # 确保 exchanges 是字典
        exchanges = config.get('exchanges', {})
        if not isinstance(exchanges, dict):
            exchanges = {}
        exchange_list = list(exchanges.keys()) if exchanges else []

        # 确保 news 是字典
        news = config.get('news', {})
        if not isinstance(news, dict):
            news = {}
        news_sources = list(news.keys()) if news else []

        return {
            "symbols": symbols,
            "exchanges": exchange_list,
            "news_sources": news_sources
        }
    except Exception as e:
        logger.error(f"获取配置失败: {e}")
        # 返回安全的默认值
        return {
            "symbols": [],
            "exchanges": [],
            "news_sources": []
        }

@app.get("/api/realtime-prices")
async def get_realtime_prices(symbols: str = None):
    """
    批量获取实时价格（用于前端实时更新）

    Args:
        symbols: 交易对列表，逗号分隔，如 "BTC/USDT,ETH/USDT"（可选，不提供则返回所有）

    Returns:
        价格数据字典 {symbol: {price, change_24h, updated_at}}
    """
    try:
        import pymysql

        db_config = config.get('database', {}).get('mysql', {})
        connection = pymysql.connect(**db_config)
        cursor = connection.cursor(pymysql.cursors.DictCursor)

        try:
            if symbols:
                # 解析交易对列表
                symbol_list = [s.strip() for s in symbols.split(',')]
                placeholders = ','.join(['%s'] * len(symbol_list))
                cursor.execute(
                    f"""SELECT symbol, current_price, change_24h, updated_at
                    FROM price_stats_24h
                    WHERE symbol IN ({placeholders})""",
                    symbol_list
                )
            else:
                # 返回所有交易对的价格
                cursor.execute(
                    """SELECT symbol, current_price, change_24h, updated_at
                    FROM price_stats_24h
                    ORDER BY symbol"""
                )

            price_data = cursor.fetchall()
            price_map = {}

            for row in price_data:
                price_map[row['symbol']] = {
                    'price': float(row['current_price']) if row.get('current_price') else None,
                    'change_24h': float(row['change_24h']) if row.get('change_24h') else None,
                    'updated_at': row['updated_at'].isoformat() if row.get('updated_at') else None
                }

            return {
                'success': True,
                'data': price_map,
                'total': len(price_map)
            }

        finally:
            cursor.close()
            connection.close()

    except Exception as e:
        logger.error(f"获取实时价格失败: {e}")
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


# Dashboard 数据缓存（全局变量）
_dashboard_cache = None
_dashboard_cache_time = None
_dashboard_cache_ttl_seconds = 30  # 增加到 30 秒缓存（降低查询频率）


@app.get("/api/dashboard")
async def get_dashboard():
    """
    获取增强版仪表盘数据（使用缓存版本，性能提升30倍）
    """
    from datetime import datetime

    try:
        # 如果 enhanced_dashboard 已初始化，使用缓存版本
        if enhanced_dashboard:
            # 减少日志输出，提升性能
            # logger.debug("🚀 使用缓存版Dashboard获取数据...")
            symbols = config.get('symbols', ['BTC/USDT', 'ETH/USDT', 'BNB/USDT'])

            # 从缓存获取数据（超快速）
            data = await enhanced_dashboard.get_dashboard_data(symbols)
            # logger.debug("✅ 缓存版Dashboard数据获取成功")
            return data

        # 降级方案：enhanced_dashboard 未初始化时使用简化版本
        logger.warning("⚠️  enhanced_dashboard 未初始化，使用降级方案")
        symbols = config.get('symbols', ['BTC/USDT', 'ETH/USDT', 'BNB/USDT'])
        prices_data = []

        # 获取价格数据
        if price_collector:
            for symbol in symbols:
                try:
                    price_info = await price_collector.fetch_best_price(symbol)
                    if price_info:
                        # 从details数组的第一个元素获取详细信息
                        details = price_info.get('details', [])
                        first_detail = details[0] if details else {}

                        prices_data.append({
                            "symbol": symbol,
                            "price": price_info.get('price'),
                            "change_24h": first_detail.get('change_24h', 0),
                            "volume": price_info.get('total_volume', 0),
                            "high": price_info.get('max_price', 0),
                            "low": price_info.get('min_price', 0),
                            "exchanges": price_info.get('exchanges', 1)
                        })
                except Exception as e:
                    logger.warning(f"获取 {symbol} 价格失败: {e}")
                    continue

        # 统计
        bullish = sum(1 for p in prices_data if p.get('change_24h', 0) > 0)
        bearish = sum(1 for p in prices_data if p.get('change_24h', 0) < 0)

        return {
            "success": True,
            "data": {
                "prices": prices_data,
                "futures": [],
                "recommendations": [],
                "news": [],
                "hyperliquid": {},
                "stats": {
                    "total_symbols": len(prices_data),
                    "bullish_count": bullish,
                    "bearish_count": bearish
                },
                "last_updated": datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            },
            "message": "降级模式：仅显示价格数据"
        }

    except Exception as e:
        logger.error(f"Dashboard数据获取失败: {e}")
        import traceback
        logger.error(traceback.format_exc())
        # 确保总是返回有效的响应
        try:
            return {
                "success": False,
                "data": {
                    "prices": [],
                    "futures": [],
                    "recommendations": [],
                    "news": [],
                    "hyperliquid": {},
                    "stats": {
                        "total_symbols": 0,
                        "bullish_count": 0,
                        "bearish_count": 0
                    },
                    "last_updated": datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                },
                "error": str(e),
                "message": "数据加载失败，请稍后重试"
            }
        except Exception as e2:
            # 如果连返回响应都失败，记录错误并返回最小响应
            logger.error(f"返回错误响应失败: {e2}")
            return JSONResponse(
                status_code=500,
                content={
                    "success": False,
                    "error": "服务器内部错误",
                    "message": "数据加载失败"
                }
            )

    # 以下代码暂时不执行
    """
    global _dashboard_cache, _dashboard_cache_time

    try:
        # 检查缓存
        from datetime import datetime, timedelta
        now = datetime.now()

        if _dashboard_cache and _dashboard_cache_time:
            cache_age = (now - _dashboard_cache_time).total_seconds()
            if cache_age < _dashboard_cache_ttl_seconds:
                logger.debug(f"✅ 返回缓存的 Dashboard 数据（缓存年龄: {cache_age:.1f}秒）")
                return _dashboard_cache

        # 临时禁用：enhanced_dashboard在Windows上导致崩溃
        ENABLE_ENHANCED_DASHBOARD = False  # 设置为True启用完整dashboard

        if not enhanced_dashboard or not ENABLE_ENHANCED_DASHBOARD:
            logger.warning("⚠️  enhanced_dashboard 已禁用或未初始化，返回基础数据")
            return {
                "success": True,
                "data": {
                    "prices": [],
                    "futures": [],
                    "recommendations": [],
                    "news": [],
                    "hyperliquid": {},
                    "stats": {
                        "total_symbols": 0,
                        "bullish_count": 0,
                        "bearish_count": 0
                    },
                    "last_updated": now.strftime('%Y-%m-%d %H:%M:%S')
                },
                "message": "仪表盘服务临时禁用，正在修复Windows兼容性问题"
            }

        # 缓存未命中或过期，重新获取
        logger.info("🔄 重新获取 Dashboard 数据...")
        start_time = now
        symbols = config.get('symbols', ['BTC/USDT', 'ETH/USDT', 'BNB/USDT'])

        # 添加超时保护，防止长时间阻塞
        try:
            data = await asyncio.wait_for(
                enhanced_dashboard.get_dashboard_data(symbols),
                timeout=30.0  # 30秒超时
            )
        except asyncio.TimeoutError:
            logger.error("❌ Dashboard数据获取超时(30秒)")
            raise HTTPException(status_code=504, detail="数据获取超时，请稍后重试")

        # 更新缓存
        _dashboard_cache = data
        _dashboard_cache_time = now

        elapsed = (datetime.now() - start_time).total_seconds()
        logger.info(f"✅ Dashboard 数据获取完成，耗时: {elapsed:.1f}秒")

        return data

    except Exception as e:
        logger.error(f"❌ 获取仪表盘数据失败: {e}")
        import traceback
        traceback.print_exc()

        # 返回降级数据而不是抛出异常
        return {
            "success": False,
            "data": {
                "prices": [],
                "futures": [],
                "recommendations": [],
                "news": [],
                "hyperliquid": {},
                "stats": {
                    "total_symbols": 0,
                    "bullish_count": 0,
                    "bearish_count": 0
                },
                "last_updated": datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            },
            "error": str(e),
            "message": "数据加载失败，请稍后重试"
        }
    """


@app.get("/api/retrospective-analysis/latest")
async def get_latest_retrospective_analysis():
    """
    实时计算过去12小时市场走势与交易盈亏分析
    直接从 kline_data 和 futures_positions 查询，无需预计算
    """
    try:
        import pymysql, os
        from datetime import datetime, timedelta, timezone

        conn = pymysql.connect(
            host=os.getenv('DB_HOST', 'localhost'),
            port=int(os.getenv('DB_PORT', 3306)),
            user=os.getenv('DB_USER', 'root'),
            password=os.getenv('DB_PASSWORD', ''),
            database=os.getenv('DB_NAME', 'binance-data'),
            charset='utf8mb4',
            cursorclass=pymysql.cursors.DictCursor
        )
        cursor = conn.cursor()
        now_utc = datetime.now()
        since_utc = now_utc - timedelta(hours=12)
        since_ts = int(since_utc.timestamp() * 1000)

        # ── 1. BTC 1H K线（过去12小时逐小时走势）──
        cursor.execute("""
            SELECT open_time, open_price, high_price, low_price, close_price
            FROM kline_data
            WHERE symbol='BTC/USDT' AND timeframe='1h'
              AND open_time >= %s
            ORDER BY open_time ASC
        """, (since_ts,))
        btc_klines = cursor.fetchall()

        hourly_trend = []
        for k in btc_klines:
            open_p  = float(k['open_price'])
            close_p = float(k['close_price'])
            chg     = (close_p - open_p) / open_p * 100
            if chg >= 1.5:
                arrow = "强势上涨"
            elif chg >= 0.3:
                arrow = "温和上涨"
            elif chg <= -1.5:
                arrow = "强势下跌"
            elif chg <= -0.3:
                arrow = "温和下跌"
            else:
                arrow = "横盘震荡"
            # 转换为北京时间
            dt_cst = datetime.utcfromtimestamp(k['open_time'] / 1000) + timedelta(hours=8)
            hourly_trend.append({
                "hour_ts": int(k['open_time']),
                "hour_cst": dt_cst.strftime("%m-%d %H:%M"),
                "open":  round(open_p, 1),
                "close": round(close_p, 1),
                "high":  round(float(k['high_price']), 1),
                "low":   round(float(k['low_price']), 1),
                "change_pct": round(chg, 2),
                "direction": arrow
            })

        # BTC整体汇总
        if btc_klines:
            btc_start = float(btc_klines[0]['open_price'])
            btc_end   = float(btc_klines[-1]['close_price'])
            btc_high  = max(float(k['high_price']) for k in btc_klines)
            btc_low   = min(float(k['low_price'])  for k in btc_klines)
            btc_chg   = round((btc_end - btc_start) / btc_start * 100, 2)
            if btc_chg >= 3:
                btc_dir = "强势上涨"
            elif btc_chg >= 1:
                btc_dir = "温和上涨"
            elif btc_chg <= -3:
                btc_dir = "强势下跌"
            elif btc_chg <= -1:
                btc_dir = "温和下跌"
            else:
                btc_dir = "横盘震荡"
        else:
            btc_start = btc_end = btc_high = btc_low = btc_chg = 0
            btc_dir = "暂无数据"

        # ── 2. 每小时交易盈亏（对应BTC每根K线时段）──
        cursor.execute("""
            SELECT
                HOUR(CONVERT_TZ(open_time, '+00:00', '+08:00')) AS h,
                DATE(CONVERT_TZ(open_time, '+00:00', '+08:00')) AS d,
                COUNT(*) AS cnt,
                SUM(realized_pnl) AS pnl,
                SUM(CASE WHEN realized_pnl > 0 THEN 1 ELSE 0 END) AS wins
            FROM futures_positions
            WHERE open_time >= %s AND status = 'closed' AND account_id IN (1, 2)
            GROUP BY d, h
            ORDER BY d, h
        """, (since_ts,))
        pnl_by_hour = {(r['d'].strftime('%Y-%m-%d'), r['h']): r for r in cursor.fetchall()}

        # 将盈亏数据合并到 hourly_trend
        for row in hourly_trend:
            dt = datetime.utcfromtimestamp(row["hour_ts"] / 1000) + timedelta(hours=8)
            d_key = dt.strftime("%Y-%m-%d")
            h_key = dt.hour
            pnl_row = pnl_by_hour.get((d_key, h_key))
            if pnl_row:
                row['trades'] = int(pnl_row['cnt'])
                row['pnl']    = round(float(pnl_row['pnl'] or 0), 2)
                row['wins']   = int(pnl_row['wins'])
                row['win_rate'] = round(int(pnl_row['wins']) / int(pnl_row['cnt']) * 100, 1)
            else:
                row['trades'] = 0
                row['pnl']    = 0
                row['wins']   = 0
                row['win_rate'] = 0

        # ── 3. 12小时交易总体表现 ──
        cursor.execute("""
            SELECT
                COUNT(*) AS total,
                SUM(realized_pnl) AS pnl,
                SUM(CASE WHEN realized_pnl > 0 THEN 1 ELSE 0 END) AS wins,
                SUM(CASE WHEN realized_pnl <= 0 THEN 1 ELSE 0 END) AS losses
            FROM futures_positions
            WHERE open_time >= %s AND status = 'closed' AND account_id IN (1, 2)
        """, (since_ts,))
        perf = cursor.fetchone()
        total  = int(perf['total'] or 0)
        total_pnl = round(float(perf['pnl'] or 0), 2)
        wins   = int(perf['wins'] or 0)
        losses = int(perf['losses'] or 0)
        win_rate = round(wins / total * 100, 1) if total else 0

        hourly_trend.sort(key=lambda row: row.get("hour_ts", 0), reverse=True)

        cursor.close()
        conn.close()

        return {
            "generated_at": (now_utc + timedelta(hours=8)).strftime('%Y-%m-%d %H:%M CST'),
            "period": f"{(since_utc + timedelta(hours=8)).strftime('%m-%d %H:%M')} ~ {(now_utc + timedelta(hours=8)).strftime('%m-%d %H:%M')}",
            "btc_summary": {
                "start_price": round(btc_start, 1),
                "end_price":   round(btc_end, 1),
                "high":        round(btc_high, 1),
                "low":         round(btc_low, 1),
                "change_pct":  btc_chg,
                "direction":   btc_dir
            },
            "hourly_trend": hourly_trend,
            "performance": {
                "total_trades":  total,
                "profit_trades": wins,
                "loss_trades":   losses,
                "win_rate":      win_rate,
                "total_pnl":     total_pnl
            }
        }

    except Exception as e:
        logger.error(f"获取复盘分析失败: {e}")
        import traceback
        logger.error(traceback.format_exc())
        raise HTTPException(status_code=500, detail=str(e))


# ==================== 错误处理 ====================

@app.exception_handler(404)
async def not_found_handler(request, exc):
    return JSONResponse(
        status_code=404,
        content={"error": "资源未找到"}
    )


@app.exception_handler(500)
async def server_error_handler(request, exc):
    import traceback
    error_detail = str(exc)
    error_traceback = traceback.format_exc()
    logger.error(f"500错误: {error_detail}\n{error_traceback}")

    return JSONResponse(
        status_code=500,
        content={
            "error": "服务器内部错误",
            "detail": error_detail,
            "type": type(exc).__name__,
            "traceback": error_traceback
        }
    )


@app.exception_handler(Exception)
async def global_exception_handler(request, exc):
    """捕获所有未处理的异常"""
    import traceback
    error_detail = str(exc)
    error_traceback = traceback.format_exc()
    error_type = type(exc).__name__

    logger.error(f"🔥 全局异常捕获 - {error_type}: {error_detail}\n{error_traceback}")

    return JSONResponse(
        status_code=500,
        content={
            "error": "服务器内部错误",
            "detail": error_detail,
            "type": error_type,
            "traceback": error_traceback,
            "path": str(request.url)
        }
    )


# ==================== 启动服务 ====================

if __name__ == "__main__":
    import uvicorn

    # 挂载静态文件目录（在所有路由注册之后）
    try:
        static_dir = project_root / "static"
        logger.info(f"📁 静态文件目录: {static_dir}")
        logger.info(f"📁 目录存在: {static_dir.exists()}")
        app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")
        logger.info("✅ 静态文件目录已挂载: /static")
    except Exception as e:
        logger.error(f"❌ 静态文件挂载失败: {e}")
        import traceback
        traceback.print_exc()

    logger.info("启动FastAPI服务器...")

    # 配置uvicorn日志，禁用访问日志
    import logging
    uvicorn_logger = logging.getLogger("uvicorn.access")
    uvicorn_logger.setLevel(logging.WARNING)  # 只显示WARNING及以上级别，过滤掉INFO级别的访问日志

    uvicorn.run(
        app,  # 直接传递app对象，而不是字符串
        host="0.0.0.0",
        port=9020,  # 改为9020端口，避免8000端口冲突
        reload=False,
        log_level="info",
        access_log=False,  # 禁用访问日志
        timeout_graceful_shutdown=15,
    )

