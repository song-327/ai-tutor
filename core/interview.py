"""
面试模式 interview：对一个知识点追问最多 3 层，按 4 个维度打分。

和 probe 的区别：
    probe     一次一题，横向扫，判"懂 / 半懂 / 不懂"
    interview 一题挖到底，纵向深，判"哪里虚"

跑法：
    python core\interview.py            # 自动挑最该补的节点
    python core\interview.py L3-03      # 指定节点
"""

import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import graph, probe, store        # noqa: E402
from core.llm import llm             # noqa: E402

MAX_DEPTH = 3                        # 最多追问几层
DIMS = ["架构", "指标", "取舍", "边界"]
# 短板标签必须从这几项里选——好处是后面能聚合统计，
# 否则模型每次写一句自由文本，"同一个短板"永远统计不出来。
GAP_TAGS = ["缺乏数字", "没讲原理", "没有取舍", "不知道边界", "概念混淆", "没有例子"]

INTERVIEWER_SYSTEM = """你是资深技术面试官，正在就一个知识点深挖候选人。

每一轮做两件事：
1. 按 4 个维度给这一轮回答打分（0-3 的整数）：
   - 架构：能不能说清整体怎么设计的
   - 指标：有没有具体数字（准确率 / 延迟 / 成本）
   - 取舍：有没有说"为什么不用另一种方案"
   - 边界：知不知道自己方案的局限
2. 挑最弱的那个维度，出一个针对它的追问，并给出短板标签

短板标签只能从这些里选：缺乏数字 / 没讲原理 / 没有取舍 / 不知道边界 / 概念混淆 / 没有例子

只输出 JSON，不要任何解释：
{"scores": {"架构": 0, "指标": 0, "取舍": 0, "边界": 0},
 "weakest": "指标",
 "followup": "你的追问，一句话",
 "gap_tag": "缺乏数字"}
"""


def pick_target(target_id=None):
    """选要面哪个节点：指定了用指定的，否则用 graph 推荐的最该补的。"""
    nodes = graph.load()
    if target_id:
        node = next((n for n in nodes if n["id"].upper() == target_id.upper()), None)
        if node is None:
            print(f"找不到 {target_id}。可用：{', '.join(n['id'] for n in nodes)}")
        return node
    best, _ = graph.next_to_learn(nodes)
    return best


def build_prompt(node, history, question, answer):
    """把"知识点 + 前面几轮 + 这一轮"拼成一段给模型看。

    为什么要带上历史：面试的价值就在于"接着上一句往下问"，
    不给模型历史，它每轮都会问差不多的东西。
    """
    lines = [
        f"知识点：{node['name']}",
        f"这一轮的问题：{question}",
        f"候选人的回答：{answer}",
    ]
    if history:
        lines.append("\n此前几轮：")
        for h in history:
            lines.append(f"  第{h['depth']}层 问：{h['question']}")
            lines.append(f"  第{h['depth']}层 答：{h['answer']}")
            lines.append(f"  该层得分：{h['scores']}")
    return "\n".join(lines)


def fmt(scores):
    """把 4 个维度的分数排成一行。"""
    return "  ".join(f"{d}{scores.get(d, 0)}" for d in DIMS)


def report(node, best_scores, gap_tags, history):
    """出复盘报告。"""
    avg = sum(best_scores.values()) / len(DIMS)

    print("=" * 46)
    print("面试复盘\n")
    for d in DIMS:
        bar = "█" * best_scores[d] + "·" * (3 - best_scores[d])
        print(f"  {d}  {bar}  {best_scores[d]}/3")

    print(f"\n  综合 {avg:.1f} / 3.0    共追问 {len(history)} 层")

    weakest = min(DIMS, key=lambda d: best_scores[d])
    print(f"  最弱维度：{weakest}（{best_scores[weakest]}/3）")

    if gap_tags:
        cnt = Counter(gap_tags)
        print("\n  短板标签：" + "、".join(f"{t}×{c}" for t, c in cnt.items()))
        top_tag = cnt.most_common(1)[0][0]
        store.save_gap(node["id"], top_tag)
        print(f"  （已记入 gaps 表：{node['id']} / {top_tag}）")

    print(f"\n  该补的方向：{node['hint']}")
    print("\n换下一个：python core\\interview.py L3-03")


def run(target_id=None):
    node = pick_target(target_id)
    if node is None:
        return

    print(f"\n{'=' * 46}")
    print(f"面试：{node['id']}  {node['name']}")
    print(f"{'=' * 46}")
    print("规则：最多追问 3 层，答不上来直接回车。\n")

    question = probe.pick_question(node) or node["qs"][0]
    history = []
    best_scores = {d: 0 for d in DIMS}
    gap_tags = []

    for depth in range(1, MAX_DEPTH + 1):
        print(f"[第 {depth} 层] {question}")
        answer = input("答：").strip() or "（未作答）"

        print("  （评估中…）")
        data, info = llm.chat_json([
            {"role": "system", "content": INTERVIEWER_SYSTEM},
            {"role": "user", "content": build_prompt(node, history, question, answer)},
        ])

        # 解析失败兜底：全 0 分，继续问，不让整个面试崩掉
        if data is None:
            data = {"scores": {}, "weakest": "架构", "followup": "", "gap_tag": "没讲原理"}

        scores = {d: int(data.get("scores", {}).get(d, 0)) for d in DIMS}
        weakest = data.get("weakest", "架构")
        followup = (data.get("followup") or "").strip()
        tag = data.get("gap_tag", "没讲原理")
        if tag not in GAP_TAGS:
            tag = "没讲原理"
        gap_tags.append(tag)

        # 每维取"历史最高"——他可能第 3 层才说清，不能因为第 1 层差就定死
        for d in DIMS:
            best_scores[d] = max(best_scores[d], scores[d])

        store.save_turn(None, node["id"], question, answer, f"第{depth}层")
        print(f"  本轮：{fmt(scores)}    最弱：{weakest}\n")

        history.append({"depth": depth, "question": question,
                        "answer": answer, "scores": scores})

        # 三个停止条件
        if depth == MAX_DEPTH:
            break
        if not followup:
            print("  （没有可追问的方向了）\n")
            break
        if best_scores[weakest] >= 2 and depth >= 2:
            print(f"  （{weakest} 已挖到 2 分，不必再追）\n")
            break

        question = followup

    report(node, best_scores, gap_tags, history)


if __name__ == "__main__":
    run(sys.argv[1] if len(sys.argv) > 1 else None)