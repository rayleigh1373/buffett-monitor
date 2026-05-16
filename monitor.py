#!/usr/bin/env python3
"""
巴菲特·芒格 价值投资监控系统 — 主入口

用法:
  python monitor.py --init                初始化数据库和股票池
  python monitor.py --scan                执行每日价格扫描
  python monitor.py --signals             生成交易信号
  python monitor.py --checklist           交互式检查清单
  python monitor.py --daemon              启动 24h 守护进程
  python monitor.py --add-stock SYMBOL    添加自定义标的
  python monitor.py --status              查看系统状态
"""

import argparse
import os
import sys
import sqlite3
import time
import signal as _signal
from datetime import datetime

# 确保项目根目录在 path 中
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config import STOCK_POOL, DB_PATH, LOG_PATH, DAEMON_SCAN_INTERVAL_HOURS
from scanners.price_scanner import PriceScanner, init_db as init_price_db
from scanners.market_sentiment import MarketSentiment, init_db as init_sentiment_db
from engine.signals import SignalGenerator, init_db as init_signals_db
from engine.checklist import (
    run_interactive_checklist,
    save_checklist_result,
    print_checklist_result,
    PRE_TRADE_CHECKLIST,
    MUNGER_BIAS_CHECKLIST,
)
from notifications.notifier import (
    print_banner,
    log_info, log_warn, log_error, log_success, log_debug, log_section,
    report_scan_results, report_signals, report_sentiment,
    report_checklist, report_system_status, push_entry_alert,
)

# ── 确保 data 目录存在 ──────────────────────────────────
os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)


# ══════════════════════════════════════════════════════════
# 命令实现
# ══════════════════════════════════════════════════════════

def cmd_init():
    """初始化数据库表 + 写入默认股票池"""
    log_section("初始化数据库")
    conn = sqlite3.connect(DB_PATH)

    init_price_db(conn)
    init_sentiment_db(conn)
    init_signals_db(conn)

    # checklist_log 表 (engine/checklist.py 使用)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS checklist_log (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol          TEXT    NOT NULL DEFAULT '',
            checklist_type  TEXT    NOT NULL,
            items_json      TEXT    NOT NULL,
            all_passed      INTEGER NOT NULL DEFAULT 0,
            created_at      TEXT    NOT NULL DEFAULT (datetime('now','localtime'))
        )
    """)

    # 写入股票池元数据
    for sym, info in STOCK_POOL.items():
        conn.execute(
            """INSERT OR REPLACE INTO stocks (symbol, name, market, sector, ak_code, yf_code)
               VALUES (?,?,?,?,?,?)""",
            (sym, info["name"], info["market"], info["sector"],
             info.get("ak_code"), info.get("yf_code"))
        )
    conn.commit()
    conn.close()

    log_success(f"数据库初始化完成 → {DB_PATH}")
    log_info(f"已写入 {len(STOCK_POOL)} 只默认标的")
    log_info(f"\n  下次运行: python monitor.py --scan")


def cmd_scan():
    """执行每日价格 + 情绪扫描"""
    print_banner()

    scanner = PriceScanner()
    sentiment = MarketSentiment()

    # 价格扫描
    log_section("价格扫描中...")
    try:
        results = scanner.scan_all()
        report_scan_results(results)
    except Exception as e:
        log_error(f"价格扫描失败: {e}")
        results = []
    finally:
        scanner.close()

    # 情绪扫描
    log_info("")
    try:
        sent = sentiment.scan_all()
        report_sentiment(sent)
    except Exception as e:
        log_error(f"情绪扫描失败: {e}")
    finally:
        sentiment.close()

    log_success("\n扫描完成")


def cmd_signals(moat_map=None, mgmt_map=None, circle_set=None):
    """生成交易信号"""
    print_banner()

    gen = SignalGenerator()
    try:
        signals = gen.generate_all(
            moat_map=moat_map,
            mgmt_map=mgmt_map,
            circle_set=circle_set,
        )
        report_signals(signals)

        # 再平衡检查
        rebalances = gen.check_rebalance()
        if rebalances:
            log_section("组合再平衡")
            for rb in rebalances:
                log_warn(rb["summary"])

        # 推送高优先级入场信号
        for sig in signals:
            if sig.get("signal_type") == "ENTRY":
                push_entry_alert(sig)

    finally:
        gen.close()


def cmd_checklist():
    """交互式检查清单"""
    print_banner()
    log_section("检查清单")

    print("  选择清单类型:")
    print("    1 — 交易前 7 项必检清单")
    print("    2 — 芒格 8 项认知偏误自检")
    choice = input("\n  请选择 (1/2): ").strip()

    if choice == "2":
        ctype = "munger_bias"
    else:
        ctype = "pre_trade"

    stock_name = input("  标的名称 (可选): ").strip()

    result = run_interactive_checklist(ctype, stock_name=stock_name)
    print_checklist_result(result)

    save_choice = input("\n  是否保存到数据库? (y/n): ").strip().lower()
    if save_choice in ("y", "yes", "是"):
        save_checklist_result(result, symbol=stock_name)
        log_success("已保存")


def cmd_add_stock(symbol: str):
    """添加自定义标的"""
    conn = sqlite3.connect(DB_PATH)

    print_banner()
    log_section(f"添加标的: {symbol}")

    name = input("  名称: ").strip()
    market = input("  市场 (A / HK / US): ").strip().upper()
    sector = input("  行业: ").strip()

    ak_code = input("  akshare 代码 (无则回车): ").strip() or None
    yf_code = input("  yfinance 代码 (无则回车): ").strip() or None

    conn.execute(
        """INSERT OR REPLACE INTO stocks (symbol, name, market, sector, ak_code, yf_code)
           VALUES (?,?,?,?,?,?)""",
        (symbol, name, market, sector, ak_code, yf_code)
    )
    conn.commit()

    # 同步更新内存 STOCK_POOL
    STOCK_POOL[symbol] = {
        "name": name, "market": market, "sector": sector,
        "ak_code": ak_code, "yf_code": yf_code,
    }

    conn.close()
    log_success(f"已添加: {symbol} ({name})")


def cmd_status():
    """查看系统状态"""
    print_banner()
    report_system_status(DB_PATH, LOG_PATH)


def cmd_daemon():
    """守护进程模式 — 定期执行扫描和信号检查"""
    import schedule

    print_banner()
    log_section("启动守护进程")
    log_info(f"扫描间隔: 每 {DAEMON_SCAN_INTERVAL_HOURS} 小时")
    log_info(f"日志文件: {LOG_PATH}")
    log_info("按 Ctrl+C 停止\n")

    def job():
        log_info(f"\n{'='*58}")
        log_info(f"🕐 定时任务触发 — {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        log_info(f"{'='*58}")

        # 价格 + 情绪扫描
        scanner = PriceScanner()
        sentiment = MarketSentiment()
        try:
            results = scanner.scan_all()
            report_scan_results(results)
        except Exception as e:
            log_error(f"扫描失败: {e}")
        finally:
            scanner.close()

        try:
            sent = sentiment.scan_all()
            report_sentiment(sent)
        except Exception as e:
            log_error(f"情绪扫描失败: {e}")
        finally:
            sentiment.close()

        # 信号生成
        gen = SignalGenerator()
        try:
            signals = gen.generate_all()
            report_signals(signals)
            for sig in signals:
                if sig.get("signal_type") == "ENTRY":
                    push_entry_alert(sig)
        except Exception as e:
            log_error(f"信号生成失败: {e}")
        finally:
            gen.close()

        log_info(f"\n下次扫描: 约 {DAEMON_SCAN_INTERVAL_HOURS} 小时后")

    # 立即执行一次
    job()

    # 定时调度
    schedule.every(DAEMON_SCAN_INTERVAL_HOURS).hours.do(job)

    # 优雅退出
    def shutdown(signum, frame):
        log_info("\n🛑 收到停止信号，守护进程退出")
        sys.exit(0)

    _signal.signal(_signal.SIGINT, shutdown)
    _signal.signal(_signal.SIGTERM, shutdown)

    while True:
        schedule.run_pending()
        time.sleep(60)


# ══════════════════════════════════════════════════════════
# CLI
# ══════════════════════════════════════════════════════════

def main():
    parser = argparse.ArgumentParser(
        description="巴菲特·芒格 价值投资监控系统",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python monitor.py --init              首次运行：初始化数据库
  python monitor.py --scan              每日价格+情绪扫描
  python monitor.py --signals           生成交易信号
  python monitor.py --checklist         交互式检查清单
  python monitor.py --daemon            启动守护进程
  python monitor.py --add-stock SYMBOL  添加自定义标的
  python monitor.py --status            查看系统状态
        """,
    )
    parser.add_argument("--init", action="store_true", help="初始化数据库和股票池")
    parser.add_argument("--scan", action="store_true", help="执行每日价格+情绪扫描")
    parser.add_argument("--signals", action="store_true", help="生成交易信号")
    parser.add_argument("--checklist", action="store_true", help="交互式检查清单")
    parser.add_argument("--daemon", action="store_true", help="启动 24h 守护进程")
    parser.add_argument("--add-stock", type=str, metavar="SYMBOL", help="添加自定义标的")
    parser.add_argument("--status", action="store_true", help="查看系统状态")

    args = parser.parse_args()

    # 如果没有任何参数，显示帮助
    if not any(vars(args).values()):
        print_banner()
        parser.print_help()
        return

    if args.init:
        cmd_init()
    elif args.add_stock:
        cmd_add_stock(args.add_stock)
    elif args.scan:
        cmd_scan()
    elif args.signals:
        cmd_signals()
    elif args.checklist:
        cmd_checklist()
    elif args.daemon:
        cmd_daemon()
    elif args.status:
        cmd_status()


if __name__ == "__main__":
    main()
