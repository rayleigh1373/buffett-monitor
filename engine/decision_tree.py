"""
入场/出场决策树引擎

入场: 7 级决策树
出场: 4 级出场标准
"""

from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class DecisionNode:
    level: int
    question: str
    passed: bool
    detail: str = ""


@dataclass
class EntryDecision:
    """入场决策结果"""
    decision: str               # ENTER / WAIT / PASS
    passed_nodes: list = field(default_factory=list)
    failed_node: Optional[DecisionNode] = None
    path_summary: str = ""
    batch_plan: str = ""

    @property
    def is_enter(self) -> bool:
        return self.decision == "ENTER"


@dataclass
class ExitDecision:
    """出场决策结果"""
    decision: str               # HOLD / SELL / REDUCE / FOREVER_HOLD
    trigger_reason: str = ""
    details: list = field(default_factory=list)


# ── 入场决策树 (7级) ──────────────────────────────────────
def check_entry(
    *,
    in_circle_of_competence: bool,
    mos: float,                # 安全边际比率
    mos_reliable: bool,        # 内在价值估算可靠?
    moat_strength: int,        # 护城河强度 1-5
    moat_declining: bool,      # 护城河在衰退?
    capital_alloc_score: float, # 资本配置评分 0-100
    mgmt_trust: int,           # 管理层信任 1-5
    mgmt_alignment: bool,      # 管理层利益对齐?
    sentiment_fear: bool,      # 市场在极度恐惧区?
    vix: Optional[float] = None,
    risk_ok: bool,             # 风险保护层通过?
    stock_name: str = "",
) -> EntryDecision:
    """执行 7 级入场决策树"""
    nodes = []
    failed = None

    # Q1: 能力圈
    n1 = DecisionNode(1, "是否在能力圈内？", in_circle_of_competence,
                      "在能力圈内" if in_circle_of_competence else "不在能力圈内 → EXIT")
    nodes.append(n1)
    if not n1.passed:
        failed = n1
        return EntryDecision(
            decision="PASS",
            passed_nodes=[n for n in nodes if n.passed],
            failed_node=failed,
            path_summary=f"❌ Q1 不通过: {stock_name or '标的'}不在能力圈内 → 永远不买"
        )

    # Q2: 安全边际 >= 30%
    mos_ok = mos >= 0.30
    n2 = DecisionNode(2, f"安全边际 ≥ 30%? (当前: {mos:.1%})", mos_ok,
                      f"安全边际 = {mos:.1%}" + (" ✓" if mos_ok else " ✗ 不足"))
    nodes.append(n2)
    if not n2.passed:
        failed = n2
        return EntryDecision(
            decision="WAIT",
            passed_nodes=[n for n in nodes if n.passed],
            failed_node=failed,
            path_summary=f"⏳ Q2 不通过: 安全边际 {mos:.1%} < 30% → 等待更好价格"
        )

    # Q3: 内在价值估算可靠?
    n3 = DecisionNode(3, "内在价值估算是否可靠？", mos_reliable,
                      "估算可靠" if mos_reliable else "估算不可靠")
    nodes.append(n3)
    if not n3.passed:
        failed = n3
        return EntryDecision(
            decision="WAIT",
            passed_nodes=[n for n in nodes if n.passed],
            failed_node=failed,
            path_summary="⏳ Q3 不通过: 内在价值估算不可靠 → 需进一步研究"
        )

    # Q4: 护城河 >= 4/5 且未衰退
    moat_ok = moat_strength >= 4 and not moat_declining
    n4 = DecisionNode(4, f"护城河 ≥ 4/5 且未衰退? (强度: {moat_strength}/5, 衰退: {moat_declining})",
                      moat_ok,
                      f"护城河 {moat_strength}/5" + (" 衰退中" if moat_declining else " 稳定"))
    nodes.append(n4)
    if not n4.passed:
        failed = n4
        reason = "护城河衰退中 → 等待企稳" if moat_declining else f"护城河仅 {moat_strength}/5 → 不满足最低要求"
        return EntryDecision(
            decision="WAIT",
            passed_nodes=[n for n in nodes if n.passed],
            failed_node=failed,
            path_summary=f"⏳ Q4 不通过: {reason}"
        )

    # Q5: 资本配置 >= 4/5 (score >= 70)
    cap_ok = capital_alloc_score >= 70
    n5 = DecisionNode(5, f"资本配置能力 ≥ 70分? (当前: {capital_alloc_score:.0f})",
                      cap_ok,
                      f"资本配置 {capital_alloc_score:.0f}/100")
    nodes.append(n5)
    if not n5.passed:
        failed = n5
        return EntryDecision(
            decision="WAIT",
            passed_nodes=[n for n in nodes if n.passed],
            failed_node=failed,
            path_summary=f"⏳ Q5 不通过: 资本配置 {capital_alloc_score:.0f}/100 → 需改善"
        )

    # Q6: 市场在极度恐惧区?
    n6 = DecisionNode(6, f"市场是否在极端恐惧区? (VIX: {vix})", sentiment_fear,
                      f"VIX = {vix}, " + ("恐惧区 ✓" if sentiment_fear else "非恐惧区"))
    nodes.append(n6)
    if not n6.passed:
        failed = n6
        return EntryDecision(
            decision="WAIT",
            passed_nodes=[n for n in nodes if n.passed],
            failed_node=failed,
            path_summary=f"⏳ Q6 不通过: 市场尚未进入恐惧区 → 耐心等待"
        )

    # Q7: 风险保护层
    n7 = DecisionNode(7, "风险保护层是否通过?", risk_ok,
                      "通过" if risk_ok else "未通过")
    nodes.append(n7)
    if not n7.passed:
        failed = n7
        return EntryDecision(
            decision="WAIT",
            passed_nodes=[n for n in nodes if n.passed],
            failed_node=failed,
            path_summary="⏳ Q7 不通过: 风险保护层未通过 → 暂不进场"
        )

    # 全部通过！
    batch_count = 3
    return EntryDecision(
        decision="ENTER",
        passed_nodes=nodes,
        path_summary=(
            f"✅ 全部 7 级通过! {stock_name} 满足入场条件\n"
            f"   安全边际: {mos:.1%} | 护城河: {moat_strength}/5 | "
            f"VIX: {vix}\n"
            f"   → 建议分 {batch_count} 批建仓，每批间隔 15% 价格变化"
        ),
        batch_plan=(
            f"分批建仓计划 ({batch_count}批):\n"
            f"  第1批: 当前价格建仓 30%\n"
            f"  第2批: 价格下跌 15% 后建仓 30%\n"
            f"  第3批: 价格再跌 15% 后建仓 40%"
        )
    )


# ── 出场决策树 (4级) ──────────────────────────────────────
def check_exit(
    *,
    moat_strength: int,
    moat_declined_significantly: bool,
    roic: Optional[float] = None,
    wacc: Optional[float] = None,
    mgmt_trust: int = 3,
    capital_alloc_bad: bool = False,
    price_vs_intrinsic: float,     # 当前价格 / 内在价值
    hold_years: float = 0,
    forever_hold_quality: bool = False,  # 三者均 >= 4.5/5?
    stock_name: str = "",
) -> ExitDecision:
    """执行 4 级出场决策树"""
    details = []

    # 永久持有检查 (最高优先级)
    if forever_hold_quality:
        return ExitDecision(
            decision="FOREVER_HOLD",
            trigger_reason="护城河+管理层+资本配置 三者均 ≥ 4.5/5",
            details=["🏛 伯克希尔模式: 永久持有，如可口可乐/苹果"]
        )

    # Q1: 基本面恶化 > 30%?
    fundamental_breakdown = (
        (moat_strength <= 2 and moat_declined_significantly)
        or (roic is not None and wacc is not None and roic < wacc)
        or mgmt_trust < 3
        or capital_alloc_bad
    )
    if fundamental_breakdown:
        reasons = []
        if moat_strength <= 2 and moat_declined_significantly:
            reasons.append(f"护城河衰退至 {moat_strength}/5")
        if roic is not None and wacc is not None and roic < wacc:
            reasons.append(f"ROIC({roic:.1%}) < WACC({wacc:.1%})")
        if mgmt_trust < 3:
            reasons.append(f"管理层信任降至 {mgmt_trust}/5")
        if capital_alloc_bad:
            reasons.append("资本配置决策明显失误")
        detail_str = " | ".join(reasons)
        details.append(f"❌ Q1 触发: {detail_str}")
        return ExitDecision(
            decision="SELL",
            trigger_reason=f"基本面恶化: {detail_str}",
            details=details
        )

    details.append(f"✓ Q1 通过: 基本面未恶化")

    # Q2: 安全边际消失?
    if price_vs_intrinsic >= 1.20:
        details.append(f"⚠ Q2 触发: 价格/内在价值 = {price_vs_intrinsic:.2f} ≥ 1.20")
        return ExitDecision(
            decision="SELL" if price_vs_intrinsic >= 1.50 else "REDUCE",
            trigger_reason=f"安全边际消失: 价格超出内在价值 {(price_vs_intrinsic - 1) * 100:.0f}%",
            details=details
        )
    details.append(f"✓ Q2 通过: 价格/内在价值 = {price_vs_intrinsic:.2f}")

    # Q3: 更好的机会? (需要外部比较，此处仅做标记)
    details.append(f"○ Q3: 需人工比较机会成本")

    # Q4: 时间检验
    if hold_years >= 4:
        details.append(f"✓ Q4 通过: 已持有 {hold_years:.0f} 年 ≥ 4 年")
    else:
        details.append(f"○ Q4: 持有仅 {hold_years:.1f} 年，未满 4 年测试期")

    return ExitDecision(
        decision="HOLD",
        trigger_reason="无卖出触发条件",
        details=details
    )
