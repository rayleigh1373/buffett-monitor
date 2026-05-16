"""
六大核心评估维度评分引擎

安全边际(MoS) 25% + 护城河(Moat) 20% + 资本配置 15%
+ 管理层 15% + 市场心理 15% + 风险保护 10%
"""

from dataclasses import dataclass, field
from typing import Optional
import math

from config import SCORING_WEIGHTS, THRESHOLDS, MOAT_TYPES


@dataclass
class DimensionScore:
    """单个维度评分结果"""
    name: str           # 维度名称
    weight: float       # 权重
    score: float        # 0-100 分
    raw_value: float    # 原始计算值
    label: str          # 定性标签
    detail: str = ""    # 详细说明


@dataclass
class CompositeScore:
    """综合评分结果"""
    total: float = 0.0                    # 综合得分 0-100
    dimensions: list = field(default_factory=list)
    grade: str = ""                        # 评级 A/B/C/D/F
    recommendation: str = ""               # 建议

    def __post_init__(self):
        if self.total >= 85:
            self.grade = "A — 卓越"
        elif self.total >= 70:
            self.grade = "B — 优秀"
        elif self.total >= 55:
            self.grade = "C — 合格"
        elif self.total >= 40:
            self.grade = "D — 关注"
        else:
            self.grade = "F — 回避"


def _score_to_label(score: float) -> str:
    if score >= 85: return "优秀"
    if score >= 70: return "良好"
    if score >= 55: return "一般"
    if score >= 40: return "较差"
    return "差"


# ── 1. 安全边际评分 (25%) ──────────────────────────────────
def score_margin_of_safety(
    current_price: float,
    intrinsic_value: Optional[float] = None,
    pe_ratio: Optional[float] = None,
    pb_ratio: Optional[float] = None,
    eps: Optional[float] = None,
    bvps: Optional[float] = None,
) -> DimensionScore:
    """
    安全边际 = (内在价值 - 当前价格) / 内在价值

    若用户未提供内在价值，使用格雷厄姆公式估算:
      内在价值 ≈ sqrt(22.5 × EPS × BVPS)
    """
    if intrinsic_value is None or intrinsic_value <= 0:
        if eps and bvps and eps > 0 and bvps > 0:
            intrinsic_value = math.sqrt(22.5 * eps * bvps)
            detail = f"内在价值(格雷厄姆公式) = {intrinsic_value:.2f}"
        else:
            return DimensionScore(
                name="安全边际 (MoS)", weight=SCORING_WEIGHTS["mos"],
                score=30, raw_value=0, label="数据不足",
                detail="无法估算内在价值，请手动设置"
            )
    else:
        detail = f"内在价值(用户设定) = {intrinsic_value:.2f}"

    if current_price <= 0:
        return DimensionScore(
            name="安全边际 (MoS)", weight=SCORING_WEIGHTS["mos"],
            score=0, raw_value=0, label="无效价格", detail="当前价格无效"
        )

    mos = (intrinsic_value - current_price) / intrinsic_value
    detail += f" | 当前价格 = {current_price:.2f} | MoS = {mos:.1%}"

    # 评分映射：MoS >= 30% → 100, MoS >= 0 → 50-100, MoS < 0 → 0-50
    if mos >= THRESHOLDS["mos_min"]:
        score = min(100, 70 + (mos - 0.30) * 100)
        label = "足够安全边际"
    elif mos >= 0:
        score = 50 + (mos / 0.30) * 20
        label = "安全边际不足"
    else:
        score = max(0, 50 + mos * 100)
        label = "无安全边际"

    return DimensionScore(
        name="安全边际 (MoS)", weight=SCORING_WEIGHTS["mos"],
        score=round(score, 1), raw_value=round(mos, 4),
        label=label, detail=detail
    )


# ── 2. 护城河评分 (20%) ────────────────────────────────────
def score_moat(
    moat_type: Optional[str] = None,
    moat_strength: Optional[int] = None,  # 1-5
) -> DimensionScore:
    """
    护城河评估：类型 + 强度等级

    品牌/网络效应 > 转换成本/咽喉要道 > 成本优势/规模经济 > 法定壁垒 > 无护城河
    """
    if moat_strength is None:
        return DimensionScore(
            name="护城河 (Moat)", weight=SCORING_WEIGHTS["moat"],
            score=40, raw_value=0, label="未评估",
            detail="护城河类型和强度尚未评估，请手动设置"
        )

    # 护城河类型加权
    moat_type_bonus = {
        "品牌护城河": 1.0,
        "网络效应": 1.0,
        "转换成本": 0.9,
        "咽喉要道": 0.9,
        "成本优势": 0.8,
        "规模经济": 0.8,
        "法定壁垒": 0.7,
        "无护城河": 0.2,
    }
    bonus = moat_type_bonus.get(moat_type, 0.5) if moat_type else 0.5

    raw_score = moat_strength * bonus * 20  # max = 5 * 1.0 * 20 = 100
    score = min(100, raw_score)

    label = "优秀" if moat_strength >= 4 else ("一般" if moat_strength >= 2 else "脆弱")
    detail = (
        f"护城河类型: {moat_type or '未分类'} | "
        f"强度: {moat_strength}/5 | "
        f"衰退风险: {'低' if moat_strength >= 4 else '中' if moat_strength >= 2 else '高'}"
    )

    return DimensionScore(
        name="护城河 (Moat)", weight=SCORING_WEIGHTS["moat"],
        score=round(score, 1), raw_value=moat_strength,
        label=label, detail=detail
    )


# ── 3. 资本配置评分 (15%) ──────────────────────────────────
def score_capital_allocation(
    roic: Optional[float] = None,
    wacc: Optional[float] = None,
    roe: Optional[float] = None,
    buyback_yield: Optional[float] = None,
) -> DimensionScore:
    """
    资本配置能力 = f(ROIC-WACC 差, ROE, 回购收益率)
    """
    detail_parts = []
    score = 50  # 默认中性分
    has_data = False

    if roic is not None and wacc is not None:
        spread = roic - wacc
        has_data = True
        detail_parts.append(f"ROIC-WACC = {spread:.1%}")
        if spread >= THRESHOLDS["roic_wacc_spread"]:
            score = max(score, 70 + min(30, (spread - 0.05) * 300))
        elif spread > 0:
            score = max(score, 50 + spread * 200)
        else:
            score = max(0, 50 + spread * 200)

    if roe is not None:
        has_data = True
        detail_parts.append(f"ROE = {roe:.1%}")
        if roe >= 0.20:
            score = max(score, min(100, 70 + (roe - 0.20) * 100))
        elif roe >= 0.10:
            score = max(score, 50 + (roe - 0.10) * 200)

    if buyback_yield is not None and buyback_yield > 0:
        has_data = True
        detail_parts.append(f"回购收益率 = {buyback_yield:.1%}")
        score = min(100, score + buyback_yield * 200)

    if not has_data:
        return DimensionScore(
            name="资本配置", weight=SCORING_WEIGHTS["capital_alloc"],
            score=40, raw_value=0, label="数据不足",
            detail="ROIC/ROE/回购数据不可用，请手动评估"
        )

    label = _score_to_label(score)
    return DimensionScore(
        name="资本配置", weight=SCORING_WEIGHTS["capital_alloc"],
        score=round(score, 1), raw_value=roic or 0,
        label=label, detail=" | ".join(detail_parts)
    )


# ── 4. 管理层评分 (15%) ────────────────────────────────────
def score_management(
    trust: Optional[int] = None,       # 诚信度 1-5
    ability: Optional[int] = None,     # 能力 1-5
    alignment: Optional[int] = None,   # 利益对齐 1-5
) -> DimensionScore:
    """
    管理层质量 = 诚信度 × 0.4 + 能力 × 0.35 + 利益对齐 × 0.25
    """
    if any(v is None for v in (trust, ability, alignment)):
        return DimensionScore(
            name="管理层", weight=SCORING_WEIGHTS["management"],
            score=40, raw_value=0, label="未评估",
            detail="管理层三项指标尚未完整评估，请手动设置"
        )

    score = trust * 8 + ability * 7 + alignment * 5  # max = 40+35+25 = 100
    score = min(100, score)

    avg = (trust + ability + alignment) / 3
    label = "优秀" if avg >= 4 else ("良好" if avg >= 3 else "需关注")
    detail = (
        f"诚信度: {trust}/5 | 能力: {ability}/5 | "
        f"利益对齐: {alignment}/5 | 综合: {avg:.1f}/5"
    )

    return DimensionScore(
        name="管理层", weight=SCORING_WEIGHTS["management"],
        score=round(score, 1), raw_value=round(avg, 1),
        label=label, detail=detail
    )


# ── 5. 市场心理评分 (15%) ──────────────────────────────────
def score_market_sentiment(
    vix: Optional[float] = None,
    price_change_1m: Optional[float] = None,
    price_change_3m: Optional[float] = None,
    volume_ratio: Optional[float] = None,  # 当前量 / 均量
) -> DimensionScore:
    """
    逆向投资信号：市场越恐惧，得分越高
    """
    detail_parts = []
    score = 50

    if vix is not None:
        detail_parts.append(f"VIX = {vix:.1f}")
        if vix >= THRESHOLDS["vix_extreme_fear"]:
            score += 35
        elif vix >= THRESHOLDS["vix_fear"]:
            score += 20
        elif vix <= 12:
            score -= 20
        else:
            score += 5

    if price_change_3m is not None:
        detail_parts.append(f"3月涨跌 = {price_change_3m:+.1%}")
        # 大跌 → 逆向得分高
        if price_change_3m <= -0.30:
            score += 25
        elif price_change_3m <= -0.15:
            score += 12
        elif price_change_3m >= 0.50:
            score -= 15

    if price_change_1m is not None:
        detail_parts.append(f"1月涨跌 = {price_change_1m:+.1%}")

    if volume_ratio is not None:
        detail_parts.append(f"量比 = {volume_ratio:.1f}")
        if volume_ratio >= 2.0:
            score += 10  # 放量恐慌

    score = max(0, min(100, score))
    label = (
        "极端恐惧(逆向买入)" if score >= 80 else
        "恐惧" if score >= 65 else
        "中性" if score >= 40 else
        "贪婪(谨慎)"
    )

    return DimensionScore(
        name="市场心理", weight=SCORING_WEIGHTS["sentiment"],
        score=round(score, 1), raw_value=vix or 0,
        label=label, detail=" | ".join(detail_parts) if detail_parts else "无数据"
    )


# ── 6. 风险保护评分 (10%) ──────────────────────────────────
def score_risk_protection(
    debt_to_equity: Optional[float] = None,
    current_ratio: Optional[float] = None,
    beta: Optional[float] = None,
    has_compliance_risk: bool = False,
) -> DimensionScore:
    """
    风险保护 = f(负债率, 流动比率, 贝塔, 合规风险)
    """
    detail_parts = []
    score = 70  # 默认中等偏上
    deductions = 0

    if has_compliance_risk:
        deductions += 40
        detail_parts.append("⚠ 存在合规/监管风险")

    if debt_to_equity is not None:
        detail_parts.append(f"负债权益比 = {debt_to_equity:.1f}")
        if debt_to_equity > 2.0:
            deductions += 20
        elif debt_to_equity > 1.0:
            deductions += 5

    if current_ratio is not None:
        detail_parts.append(f"流动比率 = {current_ratio:.1f}")
        if current_ratio < 1.0:
            deductions += 15
        elif current_ratio < 1.5:
            deductions += 5

    if beta is not None:
        detail_parts.append(f"Beta = {beta:.1f}")
        if beta > 1.5:
            deductions += 10

    score = max(0, min(100, score - deductions))
    label = "安全" if score >= 80 else ("可接受" if score >= 60 else "需关注" if score >= 40 else "高风险")

    return DimensionScore(
        name="风险保护", weight=SCORING_WEIGHTS["risk"],
        score=round(score, 1), raw_value=0,
        label=label, detail=" | ".join(detail_parts) if detail_parts else "无风险数据"
    )


# ── 综合评分 ───────────────────────────────────────────────
def compute_composite(dimensions: list) -> CompositeScore:
    """加权计算综合评分"""
    total = 0
    total_weight = 0
    for d in dimensions:
        total += d.score * d.weight
        total_weight += d.weight
    if total_weight > 0:
        total = total / total_weight

    total = round(total, 1)

    rec = ""
    if total >= 85:
        rec = "强烈推荐 — 高质量企业，安全边际充足，可考虑建仓"
    elif total >= 70:
        rec = "推荐关注 — 等待安全边际扩大或恐惧信号强化后入场"
    elif total >= 55:
        rec = "继续观察 — 部分维度未达标，需等待条件改善"
    elif total >= 40:
        rec = "暂不建议 — 多个关键维度未通过最低标准"
    else:
        rec = "回避 — 不满足价值投资核心条件"

    return CompositeScore(
        total=total,
        dimensions=dimensions,
        recommendation=rec,
    )
