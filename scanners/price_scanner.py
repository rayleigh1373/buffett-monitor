"""
每日价格/估值扫描器

A股 + 港股 → akshare 主数据源
美股 → yfinance 主数据源
计算 PE / PB / EV-EBITDA 估值比率，写入 SQLite
"""

import sqlite3
import time
from datetime import datetime, date, timedelta
from typing import Optional, Dict, Any

import akshare as ak
import yfinance as yf

from config import STOCK_POOL, DB_PATH, API_DELAY_SECONDS, MAX_RETRIES, API_TIMEOUT

# ── DB 初始化 ────────────────────────────────────────────
SCHEMA = """
CREATE TABLE IF NOT EXISTS stocks (
    symbol      TEXT PRIMARY KEY,
    name        TEXT    NOT NULL,
    market      TEXT    NOT NULL,
    sector      TEXT,
    ak_code     TEXT,
    yf_code     TEXT,
    added_at    TEXT    NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS price_history (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol      TEXT    NOT NULL,
    trade_date  TEXT    NOT NULL,
    close       REAL,
    open        REAL,
    high        REAL,
    low         REAL,
    volume      REAL,
    pe_ttm      REAL,
    pb          REAL,
    ev_ebitda   REAL,
    market_cap  REAL,
    dividend_yield REAL,
    UNIQUE(symbol, trade_date)
);

CREATE TABLE IF NOT EXISTS valuation_snapshot (
    symbol      TEXT PRIMARY KEY,
    close       REAL,
    pe_ttm      REAL,
    pb          REAL,
    ev_ebitda   REAL,
    market_cap  REAL,
    dividend_yield REAL,
    high_52w    REAL,
    low_52w     REAL,
    updated_at  TEXT    NOT NULL DEFAULT (datetime('now','localtime'))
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
    """带重试的 API 调用"""
    last_err = None
    for attempt in range(max_retries):
        try:
            return func(*args, **kwargs)
        except Exception as e:
            last_err = e
            if attempt < max_retries - 1:
                time.sleep(API_DELAY_SECONDS * (attempt + 1))
    raise last_err


class PriceScanner:
    """每日价格/估值扫描器"""

    def __init__(self, conn: Optional[sqlite3.Connection] = None):
        self._own_conn = conn is None
        self.conn = conn or sqlite3.connect(DB_PATH)

    def close(self):
        if self._own_conn:
            self.conn.close()

    # ── A股扫描 (akshare) ───────────────────────────────
    def scan_a_share(self, symbol: str) -> Dict[str, Any]:
        """扫描单只 A 股，返回 {symbol, close, pe_ttm, pb, ...}"""
        info = STOCK_POOL.get(symbol)
        if not info:
            return {"symbol": symbol, "error": "不在股票池中"}

        ak_code = info["ak_code"]
        yf_code = info["yf_code"]
        result = {"symbol": symbol, "name": info["name"], "market": "A"}

        # 1) akshare 获取日线价格
        try:
            end_date = date.today().strftime("%Y%m%d")
            start_date = (date.today() - timedelta(days=60)).strftime("%Y%m%d")
            df = _retry(ak.stock_zh_a_hist, symbol=ak_code, period="daily",
                        start_date=start_date, end_date=end_date, adjust="qfq")
            if df is not None and not df.empty:
                latest = df.iloc[-1]
                result["close"] = float(latest["收盘"])
                result["open"] = float(latest["开盘"])
                result["high"] = float(latest["最高"])
                result["low"] = float(latest["最低"])
                result["volume"] = float(latest.get("成交量", 0))
                trade_date = str(latest.get("日期", date.today()))
                result["trade_date"] = trade_date

                # 52 周高低
                if len(df) >= 2:
                    result["high_52w"] = float(df["最高"].max())
                    result["low_52w"] = float(df["最低"].min())
        except Exception as e:
            result["ak_price_error"] = str(e)

        # 2) akshare 获取 PE / PB 估值指标
        try:
            lg = _retry(ak.stock_a_lg_indicator, symbol=ak_code)
            if lg is not None and not lg.empty:
                row = lg.iloc[-1]
                result["pe_ttm"] = float(row.get("pe", row.get("市盈率", 0)) or 0)
                result["pb"] = float(row.get("pb", row.get("市净率", 0)) or 0)
        except Exception:
            pass

        # 3) yfinance 补充 (PE / PB / EV-EBITDA / 市值 / 股息率)
        if "pe_ttm" not in result or "pb" not in result:
            try:
                tk = yf.Ticker(yf_code)
                yf_info = tk.info or {}
                result.setdefault("pe_ttm", yf_info.get("trailingPE") or yf_info.get("forwardPE") or 0)
                result.setdefault("pb", yf_info.get("priceToBook") or 0)
                result.setdefault("ev_ebitda", yf_info.get("enterpriseToEbitda") or 0)
                result.setdefault("market_cap", yf_info.get("marketCap") or 0)
                result.setdefault("dividend_yield", yf_info.get("dividendYield") or 0)
                if "high_52w" not in result:
                    result["high_52w"] = yf_info.get("fiftyTwoWeekHigh", 0)
                if "low_52w" not in result:
                    result["low_52w"] = yf_info.get("fiftyTwoWeekLow", 0)
            except Exception:
                pass

        result.setdefault("close", 0)
        result.setdefault("pe_ttm", 0)
        result.setdefault("pb", 0)
        result.setdefault("ev_ebitda", 0)
        result.setdefault("market_cap", 0)
        result.setdefault("dividend_yield", 0)
        result.setdefault("trade_date", str(date.today()))
        return result

    # ── 港股扫描 (akshare + yfinance) ───────────────────
    def scan_hk_stock(self, symbol: str) -> Dict[str, Any]:
        """扫描单只港股"""
        info = STOCK_POOL.get(symbol)
        if not info:
            return {"symbol": symbol, "error": "不在股票池中"}

        ak_code = info["ak_code"]
        yf_code = info["yf_code"]
        result = {"symbol": symbol, "name": info["name"], "market": "HK"}

        # 1) akshare 港股日线
        try:
            end_date = date.today().strftime("%Y%m%d")
            start_date = (date.today() - timedelta(days=60)).strftime("%Y%m%d")
            df = _retry(ak.stock_hk_hist, symbol=ak_code, period="daily",
                        start_date=start_date, end_date=end_date, adjust="qfq")
            if df is not None and not df.empty:
                latest = df.iloc[-1]
                result["close"] = float(latest["收盘"])
                result["open"] = float(latest["开盘"])
                result["high"] = float(latest["最高"])
                result["low"] = float(latest["最低"])
                result["volume"] = float(latest.get("成交量", 0))
                result["trade_date"] = str(latest.get("日期", date.today()))
        except Exception as e:
            result["ak_price_error"] = str(e)

        # 2) yfinance 补充估值
        try:
            tk = yf.Ticker(yf_code)
            yf_info = tk.info or {}
            result.setdefault("close", yf_info.get("previousClose") or yf_info.get("currentPrice") or 0)
            result.setdefault("pe_ttm", yf_info.get("trailingPE") or yf_info.get("forwardPE") or 0)
            result.setdefault("pb", yf_info.get("priceToBook") or 0)
            result.setdefault("ev_ebitda", yf_info.get("enterpriseToEbitda") or 0)
            result.setdefault("market_cap", yf_info.get("marketCap") or 0)
            result.setdefault("dividend_yield", yf_info.get("dividendYield") or 0)
            result.setdefault("high_52w", yf_info.get("fiftyTwoWeekHigh", 0))
            result.setdefault("low_52w", yf_info.get("fiftyTwoWeekLow", 0))
        except Exception:
            pass

        result.setdefault("close", 0)
        result.setdefault("pe_ttm", 0)
        result.setdefault("pb", 0)
        result.setdefault("ev_ebitda", 0)
        result.setdefault("market_cap", 0)
        result.setdefault("dividend_yield", 0)
        result.setdefault("trade_date", str(date.today()))
        return result

    # ── 美股扫描 (yfinance) ─────────────────────────────
    def scan_us_stock(self, symbol: str) -> Dict[str, Any]:
        """扫描单只美股"""
        info = STOCK_POOL.get(symbol)
        if not info:
            return {"symbol": symbol, "error": "不在股票池中"}

        yf_code = info["yf_code"]
        result = {"symbol": symbol, "name": info["name"], "market": "US"}

        try:
            tk = yf.Ticker(yf_code)
            yf_info = tk.info or {}

            result["close"] = yf_info.get("currentPrice") or yf_info.get("previousClose") or 0
            result["open"] = yf_info.get("open") or 0
            result["high"] = yf_info.get("dayHigh") or 0
            result["low"] = yf_info.get("dayLow") or 0
            result["volume"] = yf_info.get("volume") or 0
            result["pe_ttm"] = yf_info.get("trailingPE") or yf_info.get("forwardPE") or 0
            result["pb"] = yf_info.get("priceToBook") or 0
            result["ev_ebitda"] = yf_info.get("enterpriseToEbitda") or 0
            result["market_cap"] = yf_info.get("marketCap") or 0
            result["dividend_yield"] = (yf_info.get("dividendYield") or 0) * 100  # yfinance 返回小数
            result["high_52w"] = yf_info.get("fiftyTwoWeekHigh", 0)
            result["low_52w"] = yf_info.get("fiftyTwoWeekLow", 0)
            result["trade_date"] = str(date.today())

            # yfinance dividendYield 已经是百分比形式(如 0.03 = 3%)，保持原值
        except Exception as e:
            result["error"] = str(e)
            result.setdefault("close", 0)

        result.setdefault("pe_ttm", 0)
        result.setdefault("pb", 0)
        result.setdefault("ev_ebitda", 0)
        result.setdefault("market_cap", 0)
        result.setdefault("dividend_yield", 0)
        result.setdefault("trade_date", str(date.today()))
        return result

    # ── 扫描入口 ─────────────────────────────────────────
    def scan_one(self, symbol: str) -> Dict[str, Any]:
        """扫描单只股票，自动选择数据源"""
        info = STOCK_POOL.get(symbol)
        if not info:
            return {"symbol": symbol, "error": "不在股票池中"}

        market = info["market"]
        if market == "A":
            return self.scan_a_share(symbol)
        elif market == "HK":
            return self.scan_hk_stock(symbol)
        else:
            return self.scan_us_stock(symbol)

    def scan_all(self, symbols: Optional[list] = None) -> list:
        """扫描全部或指定股票，结果写入 DB"""
        if symbols is None:
            symbols = list(STOCK_POOL.keys())

        results = []
        for sym in symbols:
            r = self.scan_one(sym)
            results.append(r)
            self._save_result(r)
            # 确保股票元数据存在
            info = STOCK_POOL.get(sym)
            if info:
                self.conn.execute(
                    """INSERT OR REPLACE INTO stocks (symbol, name, market, sector, ak_code, yf_code)
                       VALUES (?,?,?,?,?,?)""",
                    (sym, info["name"], info["market"], info["sector"],
                     info.get("ak_code"), info.get("yf_code"))
                )
            time.sleep(API_DELAY_SECONDS)

        self.conn.commit()
        return results

    # ── 持久化 ───────────────────────────────────────────
    def _save_result(self, r: Dict[str, Any]) -> None:
        trade_date = r.get("trade_date", str(date.today()))
        self.conn.execute(
            """INSERT OR REPLACE INTO price_history
               (symbol, trade_date, close, open, high, low, volume,
                pe_ttm, pb, ev_ebitda, market_cap, dividend_yield)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (r["symbol"], trade_date,
             r.get("close"), r.get("open"), r.get("high"), r.get("low"), r.get("volume"),
             r.get("pe_ttm"), r.get("pb"), r.get("ev_ebitda"),
             r.get("market_cap"), r.get("dividend_yield"))
        )
        self.conn.execute(
            """INSERT OR REPLACE INTO valuation_snapshot
               (symbol, close, pe_ttm, pb, ev_ebitda, market_cap, dividend_yield,
                high_52w, low_52w, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,datetime('now','localtime'))""",
            (r["symbol"], r.get("close"), r.get("pe_ttm"), r.get("pb"),
             r.get("ev_ebitda"), r.get("market_cap"), r.get("dividend_yield"),
             r.get("high_52w"), r.get("low_52w"))
        )
