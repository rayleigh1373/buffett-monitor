"""
通知模块

控制台彩色输出 + monitors.log 文件日志
所有输出均为中文
"""

import os
import sys
import logging
from datetime import datetime
from typing import Optional, Dict, Any, List

from config import LOG_PATH

# ── Logger 配置 ──────────────────────────────────────────
_logger = logging.getLogger("buffett-monitor")
_logger.setLevel(logging.DEBUG)

# 文件 handler — 全量日志
_fh = logging.FileHandler(LOG_PATH, encoding="utf-8")
_fh.setLevel(logging.DEBUG)
_fh.setFormatter(logging.Formatter(
    "%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
))
_logger.addHandler(_fh)

# 控制台 handler — INFO 以上
_ch = logging.StreamHandler(sys.stdout)
_ch.setLevel(logging.INFO)
_ch.setFormatter(logging.Formatter("%(message)s"))
_logger.addHandler(_ch)


# ── 颜色代码 (ANSI) ─────────────────────────────────────
class Color:
    RED = "\033[91m"
    GREEN = "\033[92m"
    YELLOW = "\033[93m"
    BLUE = "\033[94m"
    MAGENTA = "\033[95m"
    CYAN = "\033[96m"
    WHITE = "\033[97m"
    BOLD = "\033[1m"
    RESET = "\033[0m"


def _c(text: str, color: str) -> str:
    """给文本加 ANSI 颜色"""
    return f"{color}{text}{Color.RESET}"


# ── 横幅 ─────────────────────────────────────────────────
BANNER = r"""
╔══════════════════════════════════════════════════════════╗
║    巴菲特·芒格 价值投资监控系统 v1.0                      ║
║    Buffett-Munger Value Investing Monitor               ║
╚══════════════════════════════════════════════════════════╝
"""


def print_banner():
    print(_c(BANNER, Color.CYAN))


# ── 公共日志接口 ─────────────────────────────────────────
def log_info(msg: str):
    _logger.info(msg)


def log_warn(msg: str):
    _logger.warning(_c(f"⚠ {msg}", Color.YELLOW))


def log_error(msg: str):
    _logger.error(_c(f"✗ {msg}", Color.RED))


def log_success(msg: str):
    _logger.info(_c(f"✓ {msg}", Color.GREEN))


def log_debug(msg: str):
    _logger.debug(msg)


def log_section(title: str):
    """打印分隔标题"""
    line = "─" * 58
    _logger.info(f"\n{_c(line, Color.BLUE)}")
    _logger.info(_c(f"  {title}", Color.BOLD + Color.BLUE))
    _logger.info(_c(line, Color.BLUE))


# ── 扫描报告 ─────────────────────────────────────────────
def report_scan_results(results: list) -> None:
    """格式化输出扫描结果"""
    log_section("每日价格扫描报告")

    if not results:
        log_warn("无扫描结果")
        return

    success = sum(1 for r in results if "error" not in r or not r.get("error"))
    failed = len(results) - success
    log_info(f"扫描完成: {_c(str(success), Color.GREEN)} 成功, "
             f"{_c(str(failed), Color.RED) if failed else '0'} 失败\n")

    for r in results:
        name = r.get("name", r["symbol"])
        if r.get("error"):
            log_error(f"  {name:12s} 错误: {r['error']}")
            continue

        close = r.get("close", 0)
        pe = r.get("pe_ttm", 0)
        pb = r.get("pb", 0)
        ev = r.get("ev_ebitda", 0)
        mcap = r.get("market_cap", 0)

        mcap_str = f"{mcap / 1e8:.0f}亿" if mcap > 1e8 else (f"{mcap / 1e8:.2f}亿" if mcap > 0 else "-")
        pe_str = f"PE={pe:.1f}" if pe else "PE=-"
        pb_str = f"PB={pb:.2f}" if pb else "PB=-"
        ev_str = f"EV/EBITDA={ev:.1f}" if ev else ""

        log_info(f"  {_c(name, Color.BOLD):14s} "
                 f"{_c(f'¥{close:.2f}', Color.GREEN if close > 0 else Color.RED):>10s}  "
                 f"{pe_str:8s} {pb_str:8s} {ev_str:14s}  "
                 f"市值: {mcap_str}")


# ── 信号告警 ─────────────────────────────────────────────
def report_signals(signals: list) -> None:
    """格式化输出信号"""
    log_section("交易信号报告")

    if not signals:
        log_info("无信号")
        return

    # 按优先级排序
    priority_order = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}
    signals_sorted = sorted(signals, key=lambda s: priority_order.get(s.get("priority", "LOW"), 99))

    for sig in signals_sorted:
        stype = sig.get("signal_type", "?")
        summary = sig.get("summary", "")
        priority = sig.get("priority", "LOW")

        icon_color = {
            "ENTRY": Color.GREEN,
            "SELL": Color.RED,
            "REDUCE": Color.YELLOW,
            "REBALANCE": Color.MAGENTA,
            "FOREVER_HOLD": Color.CYAN,
            "WATCH": Color.BLUE,
            "MONITOR": Color.WHITE,
        }.get(stype, Color.WHITE)

        priority_str = {
            "HIGH": _c("🔴 高", Color.RED),
            "MEDIUM": _c("🟡 中", Color.YELLOW),
            "LOW": _c("🟢 低", Color.GREEN),
        }.get(priority, priority)

        _logger.info(f"\n{_c('━' * 58, icon_color)}")
        _logger.info(f"  [{priority_str}] {_c(summary, icon_color)}")

        if sig.get("composite_score"):
            score = sig["composite_score"]
            grade = sig.get("grade", "")
            _logger.info(f"  综合评分: {score:.0f}/100 [{grade}]")

        if sig.get("close"):
            _logger.info(f"  价格: ¥{sig['close']:.2f}  |  "
                         f"内在价值: ¥{sig.get('intrinsic_value', 0):.2f}  |  "
                         f"安全边际: {sig.get('mos', 0):.1%}")

        if sig.get("dimensions"):
            dim_str = "  ".join(
                f"{d['name']}: {d['score']:.0f}" for d in sig["dimensions"]
            )
            _logger.info(f"  {dim_str}")


# ── 情绪报告 ─────────────────────────────────────────────
def report_sentiment(sentiment: Dict[str, Any]) -> None:
    """格式化输出情绪扫描结果"""
    log_section("市场情绪报告")

    fg = sentiment.get("fear_greed", {})
    score = fg.get("score", 50)
    label = fg.get("label", "")

    if score <= 20:
        color = Color.GREEN
    elif score <= 45:
        color = Color.CYAN
    elif score <= 55:
        color = Color.WHITE
    elif score <= 70:
        color = Color.YELLOW
    else:
        color = Color.RED

    log_info(f"  恐惧/贪婪指数: {_c(f'{score:.0f}/100', color)}")
    log_info(f"  判断: {_c(label, color)}")
    vix = fg.get("vix", 0)
    if vix:
        log_info(f"  VIX: {vix:.1f}")
    sp500 = fg.get("sp500_pct", 0)
    if sp500:
        log_info(f"  标普500距52周高点: {sp500:+.1%}")

    indicators = sentiment.get("indicators", {})
    if indicators:
        log_info("")
        for sym, meta in indicators.items():
            name = meta.get("name", sym)
            value = meta.get("value")
            if value is not None:
                log_info(f"  {name:20s}: {value:.2f}")
            else:
                log_info(f"  {name:20s}: 获取失败")


# ── 检查清单报告 ─────────────────────────────────────────
def report_checklist(result) -> None:
    """输出检查清单结果 (from engine.checklist)"""
    from engine.checklist import print_checklist_result
    print_checklist_result(result)


# ── 系统状态 ─────────────────────────────────────────────
def report_system_status(db_path: str, log_path: str) -> None:
    """输出系统状态摘要"""
    log_section("系统状态")
    log_info(f"  数据库: {db_path}")
    log_info(f"  日志文件: {log_path}")

    import sqlite3
    try:
        conn = sqlite3.connect(db_path)
        stocks = conn.execute("SELECT COUNT(*) FROM stocks").fetchone()[0]
        prices = conn.execute("SELECT COUNT(*) FROM price_history").fetchone()[0]
        sigs = conn.execute("SELECT COUNT(*) FROM signals").fetchone()[0]
        conn.close()
        log_info(f"  股票池: {stocks} 只")
        log_info(f"  价格记录: {prices} 条")
        log_info(f"  历史信号: {sigs} 条")
    except Exception:
        log_warn("  数据库未初始化或不可读")


# ── 通知：入场信号推送 ──────────────────────────────────
def push_entry_alert(signal: Dict[str, Any]) -> None:
    """推送入场信号 (格式参照 TRADING_SYSTEM.md §5.4)"""
    name = signal.get("name", signal["symbol"])
    sector = signal.get("sector", "")
    close = signal.get("close", 0)
    intrinsic = signal.get("intrinsic_value", 0)
    mos = signal.get("mos", 0)

    msg = (
        f"\n{_c('═' * 58, Color.GREEN)}\n"
        f"{_c('[价值投资交易系统]', Color.BOLD + Color.GREEN)}\n"
        f"{_c('⚠️ 入场信号: ' + name + ' [' + sector + ']', Color.BOLD + Color.GREEN)}\n"
        f"   当前价格: ¥{close:.2f}\n"
        f"   内在价值: ¥{intrinsic:.2f}\n"
        f"   安全边际: {mos:.1%}\n"
        f"{_c('═' * 58, Color.GREEN)}"
    )
    _logger.info(msg)
    # 文件日志也记录一份不带颜色
    _logger.debug(
        f"\n[价值投资交易系统]\n"
        f"⚠️ 入场信号: {name} [{sector}]\n"
        f"   当前价格: ¥{close:.2f}\n"
        f"   内在价值: ¥{intrinsic:.2f}\n"
        f"   安全边际: {mos:.1%}"
    )
