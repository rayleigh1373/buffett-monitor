"""
巴菲特-芒格价值投资监控系统 — 全局配置
"""

import os

# ── 默认股票池 ───────────────────────────────────────────
# 键 = 完整代码，ak_code = akshare 用，yf_code = yfinance 用
STOCK_POOL = {
    # A股 (上证 .SH / 深证 .SZ)
    "600519.SH": {"name": "贵州茅台",   "market": "A",  "sector": "消费/白酒",
                  "ak_code": "600519", "yf_code": "600519.SS"},
    "600036.SH": {"name": "招商银行",   "market": "A",  "sector": "金融/银行",
                  "ak_code": "600036", "yf_code": "600036.SS"},
    "000333.SZ": {"name": "美的集团",   "market": "A",  "sector": "消费/家电",
                  "ak_code": "000333", "yf_code": "000333.SZ"},
    "300750.SZ": {"name": "宁德时代",   "market": "A",  "sector": "新能源/电池",
                  "ak_code": "300750", "yf_code": "300750.SZ"},
    "601318.SH": {"name": "中国平安",   "market": "A",  "sector": "金融/保险",
                  "ak_code": "601318", "yf_code": "601318.SS"},
    # 港股
    "00700.HK": {"name": "腾讯控股",    "market": "HK", "sector": "科技/互联网",
                  "ak_code": "00700", "yf_code": "0700.HK"},
    "09988.HK": {"name": "阿里巴巴",    "market": "HK", "sector": "科技/电商",
                  "ak_code": "09988", "yf_code": "9988.HK"},
    # 美股
    "BRK-B":  {"name": "Berkshire Hathaway", "market": "US", "sector": "综合/保险",
               "ak_code": None, "yf_code": "BRK-B"},
    "AAPL":   {"name": "Apple",             "market": "US", "sector": "科技/消费电子",
               "ak_code": None, "yf_code": "AAPL"},
    "KO":     {"name": "Coca-Cola",         "market": "US", "sector": "消费/饮料",
               "ak_code": None, "yf_code": "KO"},
    "V":      {"name": "Visa",              "market": "US", "sector": "金融/支付",
               "ak_code": None, "yf_code": "V"},
    "COST":   {"name": "Costco",            "market": "US", "sector": "消费/零售",
               "ak_code": None, "yf_code": "COST"},
    "AMZN":   {"name": "Amazon",            "market": "US", "sector": "科技/电商云",
               "ak_code": None, "yf_code": "AMZN"},
}

# ── 阈值配置 ─────────────────────────────────────────────
THRESHOLDS = {
    "mos_min": 0.30,              # 安全边际最低要求 >= 30%
    "moat_min": 4,                # 护城河最低要求 >= 4/5
    "roic_wacc_spread": 0.05,     # ROIC-WACC 差 >= 5%
    "mgmt_min": 4,                # 管理层最低信任 >= 4/5
    "vix_fear": 25,               # VIX 恐惧区
    "vix_extreme_fear": 35,       # 极度恐惧
    "sell_overvalue": 0.20,       # 超内在价值 20% 触发卖出
    "rebalance_tolerance": 0.10,  # 权重偏离 +/-10% 触发再平衡
    "batch_count": 3,             # 分批建仓次数
    "batch_interval": 0.15,       # 批间价格变化 >= 15%
    "min_hold_years": 4,          # 最低持有年限
    "concentration_min": 5,       # 最少仓位数
    "concentration_max": 20,      # 最多仓位数
}

# ── 六大维度评分权重 ─────────────────────────────────────
SCORING_WEIGHTS = {
    "mos": 0.25,            # 安全边际
    "moat": 0.20,           # 护城河
    "capital_alloc": 0.15,  # 资本配置
    "management": 0.15,     # 管理层
    "sentiment": 0.15,      # 市场心理
    "risk": 0.10,           # 风险保护
}

# ── 护城河类型 ───────────────────────────────────────────
MOAT_TYPES = [
    "品牌护城河",
    "网络效应",
    "转换成本",
    "成本优势",
    "规模经济",
    "法定壁垒",
    "咽喉要道",
    "无护城河",
]

# ── 系统路径 ─────────────────────────────────────────────
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "data", "monitor.db")
LOG_PATH = os.path.join(BASE_DIR, "monitors.log")

# ── API 配置 ─────────────────────────────────────────────
API_DELAY_SECONDS = 2          # API 调用间隔（秒）
MAX_RETRIES = 3
API_TIMEOUT = 15               # 单次 API 超时（秒）

# ── 守护进程配置 ─────────────────────────────────────────
DAEMON_SCAN_INTERVAL_HOURS = 6  # 扫描间隔
