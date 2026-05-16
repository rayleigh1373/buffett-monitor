"""
市场情绪扫描器

使用 yfinance 获取 VIX 及全球市场情绪指标
计算恐惧/贪婪综合指数，辅助逆向投资决策
"""

import sqlite3
import time
from datetime import datetime, date
from typing import Optional, Dict, Any

import yfinance as yf

from config import DB_PATH, THRESHOLDS, API_DELAY_SECONDS, MAX_RETRIES

# ── 情绪指标标的 ─────────────────────────────────────────
SENTIMENT_SYMBOLS = {
    "^VIX":    {"name": "VIX 恐慌指数",    "type": "volatility"},
    "^GSPC":   {"name": "标普500",         "type": "equity_index"},
    "^HSI":    {"name": "恒生指数",         "type": "equity_index"},
    "000300.SS": {"name": "沪深300",       "type": "equity_index"},
    "^TNX":    {"name": "美国10年期国债收益率", "type": "bond"},
}

# ── DB 初始化 ────────────────────────────────────────────
SCHEMA = """
CREATE TABLE IF NOT EXISTS sentiment_history (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol      TEXT    NOT NULL,
    value       REAL,
    captured_at TEXT    NOT NULL DEFAULT (datetime('now','localtime'))
);
"""


def init_db(conn: Optional[sqlite3.Connection] = None) -> None:
    should_close = conn is None
    if should_close:
        conn = sqlite3.connect(DB_PATH)
    conn.executescript(SCHEMA)
    conn.commit()
    if should_close:
        conn.close()


def _retry(func, *args, max_retries=MAX_RETRIES, **kwargs):
    last_err = None
    for attempt in range(max_retries):
        try:
            return func(*args, **kwargs)
        except Exception as e:
            last_err = e
            if attempt < max_retries - 1:
                time.sleep(API_DELAY_SECONDS * (attempt + 1))
    raise last_err


class MarketSentiment:
    """市场情绪扫描器 — VIX + 恐惧/贪婪指数"""

    def __init__(self, conn: Optional[sqlite3.Connection] = None):
        self._own_conn = conn is None
        self.conn = conn or sqlite3.connect(DB_PATH)

    def close(self):
        if self._own_conn:
            self.conn.close()

    # ── VIX ──────────────────────────────────────────────
    def get_vix(self) -> float:
        """获取当前 VIX 值"""
        try:
            tk = yf.Ticker("^VIX")
            info = tk.info or {}
            vix = info.get("regularMarketPrice") or info.get("previousClose") or 0
            if vix == 0:
                # 用 fast_info 再试
                fi = tk.fast_info
                vix = getattr(fi, "lastPrice", 0) or getattr(fi, "regularMarketPreviousClose", 0)
            return float(vix)
        except Exception:
            return 0

    # ── 恐惧/贪婪综合指数 (0-100, 越低越恐惧) ──────────────
    def get_fear_greed_index(self) -> Dict[str, Any]:
        """
        综合市场情绪指数:
          - VIX 水平 (权重 40%)
          - 标普500 距52周高点距离 (权重 30%)
          - 美债收益率变化 (权重 30%)

        返回值: {score: 0-100, label: "极度恐惧"/"恐惧"/"中性"/"贪婪"/"极度贪婪", vix: float, ...}
        """
        result = {"score": 50, "label": "中性", "vix": 0, "sp500_pct": 0, "tnx_yield": 0}

        # 1) VIX 评分 (越高越恐惧 → 逆向得分越低)
        vix = self.get_vix()
        result["vix"] = vix
        if vix >= THRESHOLDS["vix_extreme_fear"]:
            vix_score = 0    # 极度恐惧
        elif vix >= THRESHOLDS["vix_fear"]:
            vix_score = 20
        elif vix >= 20:
            vix_score = 40
        elif vix >= 15:
            vix_score = 60
        elif vix >= 12:
            vix_score = 80
        else:
            vix_score = 100  # 极度贪婪

        # 2) 标普500 距52周高点距离
        sp500_pct = 0
        try:
            tk = yf.Ticker("^GSPC")
            info = tk.info or {}
            price = info.get("regularMarketPrice") or info.get("previousClose") or 0
            high_52 = info.get("fiftyTwoWeekHigh", price)
            if high_52 > 0:
                sp500_pct = (price - high_52) / high_52
            result["sp500_pct"] = round(sp500_pct, 4)
            # 跌幅越大，越恐惧，分数越低
            if sp500_pct <= -0.15:
                sp_score = 0
            elif sp500_pct <= -0.10:
                sp_score = 20
            elif sp500_pct <= -0.05:
                sp_score = 35
            elif sp500_pct <= 0:
                sp_score = 50
            elif sp500_pct <= 0.05:
                sp_score = 70
            else:
                sp_score = 100
        except Exception:
            sp_score = 50

        # 3) 10Y 美债收益率 (高位 = 紧缩/恐惧)
        tnx_score = 50
        tnx_yield = 0
        try:
            tk = yf.Ticker("^TNX")
            info = tk.info or {}
            tnx_yield = info.get("regularMarketPrice") or info.get("previousClose") or 0
            result["tnx_yield"] = tnx_yield
            if tnx_yield >= 5.0:
                tnx_score = 20
            elif tnx_yield >= 4.5:
                tnx_score = 35
            elif tnx_yield >= 3.5:
                tnx_score = 50
            else:
                tnx_score = 70
        except Exception:
            pass

        # 加权综合
        score = vix_score * 0.40 + sp_score * 0.30 + tnx_score * 0.30
        result["score"] = round(score, 1)

        if score <= 10:
            result["label"] = "极度恐惧 — 强烈逆向买入信号"
        elif score <= 25:
            result["label"] = "恐惧 — 适合分批建仓"
        elif score <= 45:
            result["label"] = "偏恐惧 — 可关注"
        elif score <= 55:
            result["label"] = "中性"
        elif score <= 70:
            result["label"] = "偏贪婪 — 谨慎买入"
        elif score <= 85:
            result["label"] = "贪婪 — 不建议新仓"
        else:
            result["label"] = "极度贪婪 — 考虑减仓"

        return result

    # ── 获取所有情绪指标 ──────────────────────────────────
    def scan_all(self) -> Dict[str, Any]:
        """扫描所有情绪指标并写入 DB"""
        result = {
            "captured_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "fear_greed": self.get_fear_greed_index(),
            "indicators": {},
        }

        for sym, meta in SENTIMENT_SYMBOLS.items():
            try:
                tk = yf.Ticker(sym)
                info = tk.info or {}
                value = info.get("regularMarketPrice") or info.get("previousClose") or 0
                result["indicators"][sym] = {
                    "name": meta["name"],
                    "type": meta["type"],
                    "value": float(value),
                }
                self.conn.execute(
                    "INSERT INTO sentiment_history (symbol, value) VALUES (?,?)",
                    (sym, float(value))
                )
                time.sleep(0.5)
            except Exception:
                result["indicators"][sym] = {
                    "name": meta["name"], "type": meta["type"], "value": None
                }

        self.conn.commit()
        return result


def sentiment_label_to_score(label: str) -> float:
    """情绪标签 → 市场心理评分 (0-100)，恐惧 = 高分(逆向)"""
    mapping = {
        "极度恐惧 — 强烈逆向买入信号": 95,
        "恐惧 — 适合分批建仓": 80,
        "偏恐惧 — 可关注": 65,
        "中性": 50,
        "偏贪婪 — 谨慎买入": 35,
        "贪婪 — 不建议新仓": 20,
        "极度贪婪 — 考虑减仓": 5,
    }
    for key, score in mapping.items():
        if key in label:
            return score
    return 50
