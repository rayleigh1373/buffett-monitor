"""
信号生成器

综合评分引擎 + 决策树 → 入场/卖出/再平衡信号
信号类型: ENTRY, SELL, REDUCE, REBALANCE, FOREVER_HOLD, MONITOR
"""

import sqlite3
import math
from datetime import datetime, date
from typing import Optional, Dict, Any, List

from config import STOCK_POOL, DB_PATH, THRESHOLDS, SCORING_WEIGHTS
from engine.scoring import (
    score_margin_of_safety,
    score_moat,
    score_capital_allocation,
    score_management,
    score_market_sentiment,
    score_risk_protection,
    compute_composite,
)
from engine.decision_tree import check_entry, check_exit


# ── DB 初始化 ────────────────────────────────────────────
SIGNAL_SCHEMA = """
CREATE TABLE IF NOT EXISTS signals (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol        TEXT    NOT NULL,
    signal_type   TEXT    NOT NULL,
    priority      TEXT    NOT NULL DEFAULT 'MEDIUM',
    summary       TEXT,
    detail        TEXT,
    composite_score REAL,
    grade         TEXT,
    triggered_at  TEXT    NOT NULL DEFAULT (datetime('now','localtime')),
    acknowledged  INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS portfolio (
    symbol        TEXT PRIMARY KEY,
    shares        REAL    NOT NULL DEFAULT 0,
    cost_basis    REAL    NOT NULL DEFAULT 0,
    target_weight REAL    NOT NULL DEFAULT 0.05,
    added_at      TEXT    NOT NULL DEFAULT (datetime('now','localtime'))
);
"""


def init_db(conn: Optional[sqlite3.Connection] = None) -> None:
    should_close = conn is None
    if should_close:
        conn = sqlite3.connect(DB_PATH)
    conn.executescript(SIGNAL_SCHEMA)
    conn.commit()
    if should_close:
        conn.close()


# ── 内在价值估算 ───────────────────────────────────────────
def estimate_intrinsic_value(
    pe_ttm: float,
    pb: float,
    ev_ebitda: float,
    close: float,
    eps: Optional[float] = None,
    bvps: Optional[float] = None,
) -> float:
    """
    内在价值综合估算:
      1) 格雷厄姆公式: sqrt(22.5 * EPS * BVPS)
      2) PE 估值法: 行业合理PE * EPS (简化用 15x)
      3) EV/EBITDA 法: 行业均值 * EBITDA (简化)

    取均值（排除异常值）
    """
    estimates = []

    # 格雷厄姆公式
    if eps and bvps and eps > 0 and bvps > 0:
        g = math.sqrt(22.5 * eps * bvps)
        if g > 0:
            estimates.append(g)

    # PE 法: 合理 PE = max(10, min(pe_ttm * 0.7, 25))
    if eps is None and pe_ttm > 0:
        eps = close / pe_ttm
    if eps and eps > 0:
        fair_pe = 15  # 长期合理 PE
        pe_est = fair_pe * eps
        if pe_est > 0:
            estimates.append(pe_est)

    # PB 法: 合理 PB = 1.5
    if pb is not None and pb > 0:
        bv_per_share = close / pb
        if bv_per_share > 0:
            pb_est = 1.5 * bv_per_share
            if pb_est > 0:
                estimates.append(pb_est)

    # EV/EBITDA 法
    if ev_ebitda and ev_ebitda > 0 and ev_ebitda < 100:
        # 反推每股价值: (EV - 净负债) / 股数
        # 简化处理: 假设 EV/EBITDA 合理值为 10x
        fair_ev_ebitda = 8  # 价值投资合理倍数
        ev_adjusted = close * (fair_ev_ebitda / ev_ebitda)
        if ev_adjusted > 0:
            estimates.append(ev_adjusted)

    if not estimates:
        return 0

    # 去掉最高最低取平均
    if len(estimates) >= 3:
        estimates.sort()
        estimates = estimates[1:-1]
    return sum(estimates) / len(estimates)


# ── EPS / BVPS 估算 ──────────────────────────────────────
def _estimate_eps_bvps(close: float, pe_ttm: float, pb: float):
    eps = None
    bvps = None
    if pe_ttm and pe_ttm > 0:
        eps = close / pe_ttm
    if pb and pb > 0:
        bvps = close / pb
    return eps, bvps


# ── 信号生成 ──────────────────────────────────────────────
class SignalGenerator:
    """从评分+决策树生成交易信号"""

    def __init__(self, conn: Optional[sqlite3.Connection] = None):
        self._own_conn = conn is None
        self.conn = conn or sqlite3.connect(DB_PATH)

    def close(self):
        if self._own_conn:
            self.conn.close()

    # ── 获取股票最新数据 ──────────────────────────────────
    def _get_latest_data(self, symbol: str) -> Dict[str, Any]:
        row = self.conn.execute(
            """SELECT close, pe_ttm, pb, ev_ebitda, market_cap, dividend_yield,
                      high_52w, low_52w
               FROM valuation_snapshot WHERE symbol = ?""",
            (symbol,)
        ).fetchone()

        if not row:
            return {}
        return {
            "close": row[0] or 0,
            "pe_ttm": row[1] or 0,
            "pb": row[2] or 0,
            "ev_ebitda": row[3] or 0,
            "market_cap": row[4] or 0,
            "dividend_yield": row[5] or 0,
            "high_52w": row[6] or 0,
            "low_52w": row[7] or 0,
        }

    def _get_sentiment_score(self) -> float:
        """获取最新市场情绪得分"""
        row = self.conn.execute(
            "SELECT value FROM sentiment_history WHERE symbol='^VIX' ORDER BY captured_at DESC LIMIT 1"
        ).fetchone()
        vix = float(row[0]) if row else 0
        return vix

    # ── 生成单只股票信号 ──────────────────────────────────
    def generate(self, symbol: str, moat_strength: int = 3,
                 moat_type: str = "无护城河", mgmt_trust: int = 3,
                 mgmt_ability: int = 3, mgmt_alignment: int = 3,
                 in_circle: bool = True,
                 user_intrinsic_value: Optional[float] = None) -> Dict[str, Any]:
        """
        为单只股票生成完整信号

        参数:
          - moat_strength: 护城河强度 1-5
          - moat_type: 护城河类型
          - mgmt_trust: 管理层诚信 1-5
          - mgmt_ability: 管理层能力 1-5
          - mgmt_alignment: 管理层利益对齐 1-5
          - in_circle: 是否在能力圈内
          - user_intrinsic_value: 用户手动设定的内在价值 (None = 自动估算)
        """
        info = STOCK_POOL.get(symbol, {})
        name = info.get("name", symbol)
        market = info.get("market", "?")
        sector = info.get("sector", "")

        data = self._get_latest_data(symbol)
        if not data:
            return {
                "symbol": symbol, "name": name,
                "signal_type": "NO_DATA",
                "priority": "LOW",
                "summary": f"{name} 无价格数据，请先执行 --scan",
            }

        close = data["close"]
        pe_ttm = data["pe_ttm"]
        pb = data["pb"]
        ev_ebitda = data["ev_ebitda"]

        eps, bvps = _estimate_eps_bvps(close, pe_ttm, pb)

        # 内在价值估算
        intrinsic = user_intrinsic_value or estimate_intrinsic_value(
            pe_ttm, pb, ev_ebitda, close, eps, bvps
        )

        vix = self._get_sentiment_score()

        # ── 六大维度评分 ────────────────────────────────
        dims = []

        d1 = score_margin_of_safety(
            current_price=close,
            intrinsic_value=intrinsic if intrinsic > 0 else None,
            pe_ratio=pe_ttm, pb_ratio=pb, eps=eps, bvps=bvps,
        )
        dims.append(d1)

        d2 = score_moat(moat_type=moat_type, moat_strength=moat_strength)
        dims.append(d2)

        roic = None
        # 简化: ROIC ≈ 1/PE (大致代理)
        if pe_ttm and pe_ttm > 0:
            roic = 1.0 / pe_ttm
        d3 = score_capital_allocation(roic=roic, wacc=0.08, roe=None, buyback_yield=None)
        dims.append(d3)

        d4 = score_management(trust=mgmt_trust, ability=mgmt_ability, alignment=mgmt_alignment)
        dims.append(d4)

        # 价格动量 (用 52 周高低做近似)
        price_change_3m = None
        if close > 0 and data.get("low_52w", 0) > 0:
            price_change_3m = (close - data["low_52w"]) / data["low_52w"] - 0.3

        d5 = score_market_sentiment(vix=vix if vix > 0 else None,
                                     price_change_3m=price_change_3m)
        dims.append(d5)

        # 风险 (仅用 PB 做简单评估)
        debt_to_equity = None
        if pb and pb > 0 and pb < 10:
            debt_to_equity = max(0, (pb - 1.0))  # 粗糙代理

        d6 = score_risk_protection(debt_to_equity=debt_to_equity, has_compliance_risk=False)
        dims.append(d6)

        composite = compute_composite(dims)

        # ── 决策树 ──────────────────────────────────────
        mos_value = d1.raw_value if d1 else 0
        mos_reliable = intrinsic > 0 and close > 0
        sentiment_fear = (vix >= THRESHOLDS["vix_fear"]) if vix > 0 else False
        risk_ok = d6.score >= 60 if d6 else False

        entry = check_entry(
            in_circle_of_competence=in_circle,
            mos=mos_value,
            mos_reliable=mos_reliable,
            moat_strength=moat_strength,
            moat_declining=False,
            capital_alloc_score=d3.score,
            mgmt_trust=mgmt_trust,
            mgmt_alignment=(mgmt_alignment >= 4),
            sentiment_fear=sentiment_fear,
            vix=vix,
            risk_ok=risk_ok,
            stock_name=name,
        )

        # 出场检查
        price_vs_intrinsic = (close / intrinsic) if intrinsic > 0 else 1.0
        exit_forever = (moat_strength >= 4.5 and mgmt_trust >= 4.5 and d3.score >= 85)
        exit_decision = check_exit(
            moat_strength=moat_strength,
            moat_declined_significantly=False,
            roic=roic,
            wacc=0.08,
            mgmt_trust=mgmt_trust,
            capital_alloc_bad=(d3.score < 40),
            price_vs_intrinsic=price_vs_intrinsic,
            hold_years=0,
            forever_hold_quality=exit_forever,
            stock_name=name,
        )

        # ── 最终信号判定 ─────────────────────────────────
        signal_type = "MONITOR"
        priority = "LOW"
        summary = ""

        if entry.is_enter:
            signal_type = "ENTRY"
            priority = "HIGH"
            summary = f"✅ 【入场信号】{name} ({sector}) 通过全部 7 级决策树"
        elif exit_decision.decision in ("SELL", "REDUCE"):
            signal_type = exit_decision.decision
            priority = "HIGH"
            summary = f"⚠ 【{'卖出' if exit_decision.decision == 'SELL' else '减仓'}信号】{name} — {exit_decision.trigger_reason}"
        elif exit_decision.decision == "FOREVER_HOLD":
            signal_type = "FOREVER_HOLD"
            priority = "LOW"
            summary = f"🏛 【永久持有】{name} — 伯克希尔模式"
        elif composite.total >= 70:
            signal_type = "WATCH"
            priority = "MEDIUM"
            summary = f"👀 【关注】{name} 综合评分 {composite.total:.0f}/100 ({composite.grade})"
        else:
            priority = "LOW"
            summary = f"📊 {name} 综合评分 {composite.total:.0f}/100 ({composite.grade}) — 继续监控"

        # 构建详细报告
        detail_lines = [
            f"标的: {name} ({symbol})",
            f"市场: {market} | 行业: {sector}",
            f"当前价格: {close:.2f}",
            f"内在价值(估算): {intrinsic:.2f}" if intrinsic > 0 else "内在价值: 无法估算",
            f"安全边际: {mos_value:.1%}",
            f"PE(TTM): {pe_ttm:.1f} | PB: {pb:.2f} | EV/EBITDA: {ev_ebitda:.1f}" if ev_ebitda else "",
            f"VIX: {vix:.1f}" if vix > 0 else "",
            f"护城河: {moat_type} ({moat_strength}/5)",
            f"管理层: 诚信{mgmt_trust}/5 能力{mgmt_ability}/5 对齐{mgmt_alignment}/5",
            "",
            "── 六大维度评分 ──",
        ]
        for d in dims:
            detail_lines.append(f"  {d.name}: {d.score:.0f}/100 ({d.label}) — {d.detail}")
        detail_lines.append(f"  综合: {composite.total:.0f}/100 [{composite.grade}]")
        detail_lines.append(f"  建议: {composite.recommendation}")
        detail_lines.append("")
        detail_lines.append("── 决策树结果 ──")
        detail_lines.append(entry.path_summary)

        detail = "\n".join(detail_lines)

        # 持久化信号
        self.conn.execute(
            """INSERT INTO signals (symbol, signal_type, priority, summary, detail,
                                    composite_score, grade)
               VALUES (?,?,?,?,?,?,?)""",
            (symbol, signal_type, priority, summary, detail, composite.total, composite.grade)
        )
        self.conn.commit()

        return {
            "symbol": symbol,
            "name": name,
            "market": market,
            "sector": sector,
            "close": close,
            "intrinsic_value": round(intrinsic, 2),
            "mos": round(mos_value, 4),
            "signal_type": signal_type,
            "priority": priority,
            "summary": summary,
            "detail": detail,
            "composite_score": composite.total,
            "grade": composite.grade,
            "entry_decision": entry,
            "exit_decision": exit_decision,
            "dimensions": [
                {"name": d.name, "score": d.score, "label": d.label}
                for d in dims
            ],
        }

    # ── 批量生成 ──────────────────────────────────────────
    def generate_all(self, moat_map: Optional[Dict[str, int]] = None,
                     mgmt_map: Optional[Dict[str, Dict[str, int]]] = None,
                     circle_set: Optional[set] = None) -> List[Dict[str, Any]]:
        """
        为全部股票池生成信号

        moat_map: {symbol: moat_strength}
        mgmt_map: {symbol: {trust, ability, alignment}}
        circle_set: 在能力圈内的 symbols
        """
        results = []
        for sym in STOCK_POOL:
            moat_str = moat_map.get(sym, 3) if moat_map else 3
            mgmt = mgmt_map.get(sym, {"trust": 3, "ability": 3, "alignment": 3}) if mgmt_map else {"trust": 3, "ability": 3, "alignment": 3}
            in_circle = sym in circle_set if circle_set else True

            r = self.generate(
                symbol=sym,
                moat_strength=moat_str,
                mgmt_trust=mgmt.get("trust", 3),
                mgmt_ability=mgmt.get("ability", 3),
                mgmt_alignment=mgmt.get("alignment", 3),
                in_circle=in_circle,
            )
            results.append(r)
        return results

    # ── 再平衡检查 ──────────────────────────────────────
    def check_rebalance(self) -> List[Dict[str, Any]]:
        """检查组合是否需要再平衡"""
        rows = self.conn.execute(
            "SELECT symbol, shares, cost_basis, target_weight FROM portfolio"
        ).fetchall()

        if not rows:
            return []

        # 计算总市值
        total_value = 0
        positions = []
        for sym, shares, cost, target_w in rows:
            data = self._get_latest_data(sym)
            close = data.get("close", 0)
            market_value = shares * close
            total_value += market_value
            positions.append({
                "symbol": sym, "shares": shares, "cost_basis": cost,
                "target_weight": target_w, "close": close,
                "market_value": market_value,
            })

        if total_value <= 0:
            return []

        alerts = []
        for pos in positions:
            actual_w = pos["market_value"] / total_value
            drift = actual_w - pos["target_weight"]
            if abs(drift) >= THRESHOLDS["rebalance_tolerance"]:
                direction = "超配" if drift > 0 else "低配"
                alerts.append({
                    "symbol": pos["symbol"],
                    "signal_type": "REBALANCE",
                    "priority": "MEDIUM",
                    "actual_weight": round(actual_w, 4),
                    "target_weight": pos["target_weight"],
                    "drift": round(drift, 4),
                    "summary": f"⚖ 【再平衡】{pos['symbol']} {direction} {abs(drift):.1%} "
                               f"(实际{actual_w:.1%} vs 目标{pos['target_weight']:.1%})",
                })

                self.conn.execute(
                    """INSERT INTO signals (symbol, signal_type, priority, summary, detail)
                       VALUES (?,?,?,?,?)""",
                    (pos["symbol"], "REBALANCE", "MEDIUM",
                     alerts[-1]["summary"],
                     f"实际权重: {actual_w:.2%} | 目标: {pos['target_weight']:.2%} | 偏离: {drift:+.2%}")
                )
        self.conn.commit()
        return alerts
