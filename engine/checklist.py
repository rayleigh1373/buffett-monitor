"""
检查清单引擎

1. 芒格 8 项认知偏误自检清单
2. 交易前 7 项必检清单
"""

from dataclasses import dataclass, field
from typing import List, Optional, Callable
import json
import sqlite3
from datetime import datetime

from config import DB_PATH


@dataclass
class ChecklistItem:
    id: int
    question: str
    passed: Optional[bool] = None   # None = 未检查
    note: str = ""


@dataclass
class ChecklistResult:
    checklist_type: str          # munger_bias / pre_trade
    items: List[ChecklistItem] = field(default_factory=list)
    all_passed: bool = False
    passed_count: int = 0
    total_count: int = 0

    def __post_init__(self):
        self.total_count = len(self.items)
        checked = [it for it in self.items if it.passed is not None]
        self.passed_count = sum(1 for it in checked if it.passed)
        self.all_passed = (
            len(checked) == self.total_count
            and all(it.passed for it in checked)
        )


# ── 芒格 8 项认知偏误自检清单 ─────────────────────────────
MUNGER_BIAS_CHECKLIST = [
    "损失厌恶 — 会不会因为害怕亏损而错过机会？",
    "确认偏误 — 是否只在找支持自己判断的信息？",
    "锚定效应 — 是否被某个历史价格锚定住了？",
    "沉没成本 — 是否因为已投入太多而不愿卖出？",
    "权威偏误 — 是否过度相信某个人/机构的判断？",
    "社会认同 — 是否大家都在买所以才跟着买？",
    "过度自信 — 是否觉得自己比别人懂得多？",
    "激励偏误 — 个人利益是否与投资决策一致？",
]

# ── 交易前 7 项必检清单 ───────────────────────────────────
PRE_TRADE_CHECKLIST = [
    "能力圈内？— 我是否真正理解这家企业？",
    "安全边际 ≥ 30%？— 当前价格是否低于内在价值至少30%？",
    "护城河 ≥ 4/5 级？— 竞争优势是否可持续？",
    "ROIC > WACC ≥ 5%？— 资本配置是否创造价值？",
    "管理层信任 ≥ 4/5？— 诚信、能力、利益对齐？",
    "极端恐惧信号？— 市场是否在悲观/恐慌中？",
    "无重大风险？— 财务稳健，无合规/监管隐患？",
]


def create_checklist(checklist_type: str) -> list:
    """创建指定类型的空检查清单"""
    questions = (
        MUNGER_BIAS_CHECKLIST if checklist_type == "munger_bias"
        else PRE_TRADE_CHECKLIST
    )
    return [ChecklistItem(id=i + 1, question=q) for i, q in enumerate(questions)]


def run_interactive_checklist(
    checklist_type: str,
    stock_name: str = "",
    input_fn: Optional[Callable] = None,
) -> ChecklistResult:
    """
    交互式执行检查清单

    Args:
        checklist_type: 'munger_bias' 或 'pre_trade'
        stock_name: 标的名称
        input_fn: 输入函数(用于测试)，默认使用 input()
    """
    items = create_checklist(checklist_type)
    get_input = input_fn or input

    type_label = "芒格偏误自检" if checklist_type == "munger_bias" else "交易前必检"
    header = f"\n{'='*60}\n  {type_label}清单"
    if stock_name:
        header += f" — {stock_name}"
    header += f"\n{'='*60}"
    print(header)

    for item in items:
        print(f"\n  [{item.id}] {item.question}")
        while True:
            answer = get_input("  通过? (y/n/备注): ").strip().lower()
            if answer in ("y", "yes", "是"):
                item.passed = True
                break
            elif answer in ("n", "no", "否"):
                item.passed = False
                note = get_input("  原因: ").strip()
                item.note = note if note else "未记录"
                break
            elif answer == "":
                item.passed = True  # 默认通过
                break
            else:
                # 可能是备注
                item.passed = False
                item.note = answer
                break

    result = ChecklistResult(checklist_type=checklist_type, items=items)
    return result


def save_checklist_result(
    result: ChecklistResult,
    symbol: str = "",
    conn: Optional[sqlite3.Connection] = None,
) -> int:
    """保存检查清单结果到数据库"""
    should_close = conn is None
    if should_close:
        conn = sqlite3.connect(DB_PATH)

    items_json = json.dumps([
        {"id": it.id, "question": it.question,
         "passed": it.passed, "note": it.note}
        for it in result.items
    ], ensure_ascii=False)

    cur = conn.execute(
        """INSERT INTO checklist_log (symbol, checklist_type, items_json, all_passed)
           VALUES (?, ?, ?, ?)""",
        (symbol or "", result.checklist_type, items_json, int(result.all_passed))
    )
    conn.commit()
    row_id = cur.lastrowid

    if should_close:
        conn.close()
    return row_id


def print_checklist_result(result: ChecklistResult) -> None:
    """格式化输出检查清单结果"""
    type_label = "芒格偏误自检" if result.checklist_type == "munger_bias" else "交易前必检"
    status = "✅ 全部通过" if result.all_passed else f"⚠ {result.passed_count}/{result.total_count} 通过"

    print(f"\n  📋 {type_label} 结果: {status}")
    for item in result.items:
        icon = "✅" if item.passed else ("❌" if item.passed is False else "⬜")
        note_str = f" — {item.note}" if item.note else ""
        print(f"    {icon} [{item.id}] {item.question}{note_str}")

    if not result.all_passed and result.passed_count >= result.total_count * 0.7:
        print(f"\n  💡 建议: 多数项目通过，但仍有未通过项，请确认是否继续交易")
    elif result.passed_count < result.total_count * 0.5:
        print(f"\n  🛑 警告: 半数以上项目未通过，强烈建议暂缓交易")
