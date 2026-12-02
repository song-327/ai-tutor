"""
知识图谱：依赖关系与掌握度计算。

这个文件**不调模型**，只做一件事：根据 12 条知识点的 prereq 和 mastery，
回答三个问题：
    1. 我现在最该补哪一条？
    2. 哪几条被它卡住了（学完能解锁多少）？
    3. 哪些现在还不能碰（前置没过）？

跑法：python core\graph.py
"""

import json
import sys
from pathlib import Path

# 允许直接 python core\graph.py 运行（把项目根加进搜索路径）
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import store          # noqa: E402

PASS_LINE = 60                  # 掌握度 >= 60 算"过了"


def load():
    """读所有节点，把 prereq 和 qs 从 JSON 字符串解析成 list。"""
    nodes = store.get_nodes()
    for n in nodes:
        n["prereq"] = json.loads(n["prereq"] or "[]")
        n["qs"] = json.loads(n["qs"] or "[]")
    return nodes


def index_by_id(nodes):
    """{id: node}，方便按 id 查。"""
    return {n["id"]: n for n in nodes}


def prereq_ok(node, index):
    """这个节点的前置是不是都过了。

    前置里出现不认识的 id（比如 YAML 里拼错了），一律当没通过——
    宁可保守，也不要让一个写错的依赖悄悄失效。
    """
    for pid in node["prereq"]:
        p = index.get(pid)
        if p is None or p["mastery"] < PASS_LINE:
            return False
    return True


def fanout(node_id, nodes):
    """有多少节点直接依赖它。扇出越大，学完解锁的东西越多。"""
    return sum(1 for n in nodes if node_id in n["prereq"])


def next_to_learn(nodes):
    """最该学的下一个。

    排序规则：掌握度最低 → 扇出最大 → 层级最低
      - 掌握度低：差得多的先补
      - 扇出大：先学能解锁最多下游的那个
      - 层级低：同样条件下先打地基

    返回 (node, 被它卡住的下游列表)。
    """
    index = index_by_id(nodes)
    ready = [n for n in nodes if prereq_ok(n, index) and n["mastery"] < PASS_LINE]
    if not ready:
        return None, []

    ready.sort(key=lambda n: (n["mastery"], -fanout(n["id"], nodes), n["level"]))
    pick = ready[0]

    downstream = [n for n in nodes
                  if pick["id"] in n["prereq"] and n["mastery"] < PASS_LINE]
    return pick, downstream


def blocked(nodes):
    """所有"前置没过、现在不能学"的节点。"""
    index = index_by_id(nodes)
    return [n for n in nodes if not prereq_ok(n, index)]


def report():
    """打印诊断报告。这是你以后每天开工前该看的一屏。"""
    nodes = load()
    index = index_by_id(nodes)
    print(f"知识点共 {len(nodes)} 条，及格线 {PASS_LINE} 分\n")

    # ── 分层概览 ──
    by_level = {}
    for n in nodes:
        by_level.setdefault(n["level"], []).append(n)
    print("=== 分层掌握度 ===")
    for lv in sorted(by_level):
        group = by_level[lv]
        avg = sum(n["mastery"] for n in group) / len(group)
        print(f"  L{lv}: {len(group):>2} 条   平均 {avg:>5.1f} 分")

    # ── 最该补的那一条 ──
    pick, downstream = next_to_learn(nodes)
    print("\n=== 现在最该补 ===")
    if pick is None:
        print("  全部达标，没有待补项。")
    else:
        print(f"  {pick['id']}  {pick['name']}（掌握度 {pick['mastery']}）")
        if downstream:
            print(f"  学完它能解锁 {len(downstream)} 条：" +
                  "、".join(d["id"] for d in downstream))
        else:
            print("  它没有下游，学它是为了自己。")

    # ── 现在不能碰的 ──
    b = blocked(nodes)
    if b:
        print(f"\n=== 前置没过，暂时别碰（{len(b)} 条）===")
        for n in b:
            missing = [p for p in n["prereq"]
                       if p not in index or index[p]["mastery"] < PASS_LINE]
            print(f"  {n['id']}  {n['name']}  ← 缺 {', '.join(missing)}")


if __name__ == "__main__":
    report()