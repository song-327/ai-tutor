"""诊断模式 probe：问你几道题判断水平，不会的当场让模型讲。

流程（也是 Agent 的最小循环）：
    挑节点 → 出题 → 你回答 → 模型判分 → 更新掌握度
    → 报告 → 对没答好的：给学习计划 + 可选现场讲解

跑法：python core\probe.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import graph, store           # noqa: E402
from core.llm import llm               # noqa: E402

ROUNDS = 5                                    # 一次诊断问几题
DELTA = {"懂": 15, "半懂": 5, "不懂": -10}     # 每种判定对掌握度的影响

# 判卷规则放在 system 里而不是拼进 user：
# system 是"角色设定"，模型遵守得更稳；混进 user 容易被当成问题的一部分。
JUDGE_SYSTEM = """你是一名严格但公平的技术面试官，判断候选人对某个知识点的掌握程度。

只能从三个等级里选一个：
- 懂：讲清了原理，还提到了取舍、踩过的坑、或者具体数字
- 半懂：说出名词和大致方向，但没讲清原理，或者完全没有细节
- 不懂：答不上来、答非所问、或者明显在猜

只输出 JSON，不要任何解释：
{"verdict": "懂|半懂|不懂", "reason": "一句话说明为什么这么判"}
"""

# 讲解的固定五步。固定顺序是故意的——不固定的话，模型会一上来就甩定义，
# 听完你还是没有画面感。
TEACH_SYSTEM = """你是一名技术导师，正在给一个正在准备求职的应届生讲一个知识点。

必须按这个顺序讲，每步一句话到两句话，不要跳：
1. 现象：一个他可能真的遇到过的困惑场景
2. 类比：一个日常生活里的类比
3. 定义：精确的原理或公式
4. 例子：一个具体的、能联系到 RAG 或 Agent 项目的例子
5. 边界：一个最容易答错的边界情况

总字数控制在 400 字以内。不要写"首先""其次"这种过渡词堆砌，直接讲内容。
最后单独一行给一句总结，格式：【一句话记住】……"""


def pick_nodes(limit=ROUNDS):
    """挑要问的节点：前置已过的里面，掌握度最低 + 扇出最大优先。"""
    nodes = graph.load()
    index = graph.index_by_id(nodes)
    ready = [n for n in nodes if graph.prereq_ok(n, index)]
    ready.sort(key=lambda n: (n["mastery"], -graph.fanout(n["id"], nodes), n["level"]))
    return ready[:limit]


def judge(node, question, answer):
    """让模型判这次回答。返回 (verdict, reason, info)。"""
    user = (
        f"知识点：{node['name']}\n"
        f"问题：{question}\n"
        f"候选人的回答：{answer}\n"
    )
    data, info = llm.chat_json([
        {"role": "system", "content": JUDGE_SYSTEM},
        {"role": "user", "content": user},
    ])

    # 解析失败是预期内的事（模型偶尔不听话），按"半懂"兜底，不让流程崩
    if data is None:
        return "半懂", "格式解析失败，按半懂处理", info

    verdict = data.get("verdict", "半懂")
    if verdict not in DELTA:            # 模型返回了别的词，也兜底
        verdict = "半懂"
    return verdict, data.get("reason", ""), info


def explain(node):
    """就地问模型讲一遍这个知识点。不写库、不改掌握度。"""
    prompt = (
        f"知识点：{node['name']}\n"
        f"他的卡点：{node['hint']}\n\n"
        f"请开始讲。"
    )
    print("\n" + "-" * 46)
    print(f"讲解：{node['name']}")
    print("-" * 46 + "\n")

    text, info = llm.chat(
        [{"role": "system", "content": TEACH_SYSTEM},
         {"role": "user", "content": prompt}],
        temperature=0.6,
        max_tokens=1200,
    )
    print(text)
    print(f"\n（{info['total_tokens']} tokens，{info['latency_ms']} ms）")
    print("-" * 46)


def study_plan(results):
    """对没答好的节点：给卡点、验收标准，并问要不要现场讲一遍。"""
    weak = [(n, v, m) for n, v, m in results if v != "懂"]
    if not weak:
        return

    print("\n" + "=" * 46)
    print("该怎么补\n")

    for node, verdict, mastery in weak:
        print(f"【{node['id']}  {node['name']}】当前 {mastery} 分（{verdict}）")
        print(f"  卡在哪：{node['hint']}")

        qs = node["qs"][1:4]
        if qs:
            print("  学完的标准：能答出下面 3 题就算过")
            for q in qs:
                print(f"    · {q}")

        # 关键：问一句要不要讲。按 y 才调模型，避免每次都白花钱。
        choice = input("\n  现在讲一遍？(y 讲 / 回车跳过) ").strip().lower()
        if choice == "y":
            explain(node)
            print("  ✔ 讲完了。**掌握度不会因为听了讲解而变**——")
            print("     只有你再答一次题、答对了才涨。这是故意的：听过 ≠ 会。")
        print()

    print("=" * 46)


def run():
    targets = pick_nodes()
    if not targets:
        print("没有可问的节点。先跑 python scripts\\seed.py 确认库里有数据。")
        return

    print(f"本次诊断 {len(targets)} 题。答不出来直接按回车 → 记为不懂。\n")

    results = []
    for i, node in enumerate(targets, 1):
        qs = node["qs"]
        if not qs:
            continue
        question = qs[0]

        print(f"[{i}/{len(targets)}] {node['id']}  {node['name']}")
        print(f"问：{question}")
        answer = input("答：").strip()

        if not answer:
            verdict, reason, info = "不懂", "未作答", {}
        else:
            print("  （判卷中…）")
            verdict, reason, info = judge(node, question, answer)

        new_mastery = store.add_mastery(node["id"], DELTA[verdict])
        store.save_turn(None, node["id"], question, answer, verdict)
        if verdict == "不懂":
            store.save_gap(node["id"], reason[:40])

        tokens = info.get("total_tokens", 0)
        print(f"  → {verdict}（掌握度 {new_mastery}，{tokens} tokens）")
        if reason:
            print(f"    理由：{reason}")
        print()

        results.append((node, verdict, new_mastery))

    # ── 报告 ──
    print("=" * 46)
    print("诊断完成\n")
    for node, verdict, m in results:
        print(f"  {node['id']:<7} {verdict:<3}  {m:>3} 分  {node['name']}")

    weak = [r for r in results if r[1] != "懂"]
    if weak:
        print(f"\n最该补：{weak[0][0]['id']}  {weak[0][0]['name']}")
    else:
        print("\n全答对了，该升难度了。")

    # ── 学习计划 + 可选讲解 ──
    study_plan(results)

    print("\n看新的推荐排序：python core\\graph.py")


if __name__ == "__main__":
    run()
