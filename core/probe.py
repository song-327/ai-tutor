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

# 学习路径：和"讲解"不一样。讲解是把知识讲懂，学习路径是告诉他"接下来三天做什么"。
# 很多人卡住不是不懂概念，是不知道怎么把概念变成会做——所以这里强制要求"动手"那一段。
LEARN_SYSTEM = """你是技术导师。学生刚做完诊断，某个知识点没过。给他一份可执行的学习路径。

必须三段，每段都具体到"做什么动作"，禁止写"多练习""多看看""找些资料"这种废话：

【先补什么】
1-2 个必须先弄懂的概念，按优先级排，并说明为什么它优先。

【动手做什么】
一个 30-60 分钟能完成的具体动作。优先让他改自己项目里的一行代码、加一个对比实验、
或者复现一个最小例子，而不是"去看教程"。

【怎么算学会】
一句可验证的标准：能答出什么问题，或者能做出什么结果。

总字数 300 字以内。不要开场白，直接给三段。"""

# 多角度分析：这是 V1 的主功能。
# 和旧版"学习路径"的区别：旧版让他去做实验（适合缺实操的人），
# 这里只讲理论——定义、易混、原理、答法、错在哪，五个角度围着同一道题。
# 关键改进：输入带上"题目"和"他的原回答"，模型才不会跑题。
ANALYZE_SYSTEM = """你是技术导师，给一个准备面试的应届生讲清一道他答错的题。

他几乎零基础，答不出术语。所以宁可讲得幼稚，也不要讲得专业。
最重要的要求：**通俗**——看完要有"啊，原来是这么回事"的感觉。

语言硬规则：
- 每段第一句必须是大白话（像跟朋友聊天），之后才用准确表述
- 术语第一次出现，必须紧跟一句人话解释或者打个比方
- 禁用"鲁棒性 / 解耦 / 范式 / 赋能 / 量纲空间"
- 每段最多 3 句，讲透一件事，不要塞

严格按这 4 段写，标题一个字都不要改：

【一、原理】
这东西为什么存在？没有它之前，人会遇到什么麻烦？
先说麻烦（具体的、能想象出画面的那种），再说它是怎么把这个麻烦解决掉的。
不要背定义，要讲"它是被什么逼出来的"。

【二、举个例子】
一个具体场景，带具体数字。必须能想象出画面。
不许写"比如在项目中…"，要写成"你有一份 200 页的 PDF，翻到第 87 页有一张表格…"这样。

【三、一句话总结】
单独一行，20 字以内。要能直接背下来、面试时张嘴就说出来的那句。
格式：【一句话】……

【四、三个不知道】
开场先写一句：这次答不上来，就差在这三个问题上。
然后给 3 个自检问题，分别考这三层，不许换成别的角度：
  第 1 问 —— 它是什么（能不能一句话说出它干的那件事）
  第 2 问 —— 为什么必须这么设计（不这么做具体会出什么坏事）
  第 3 问 —— 什么场景下它就顶不住了（它解决不了的那类情况）。
             注意：这一问不是问"它和别的做法有什么区别"，是问"遇到什么情况它就不灵了"。
每行格式严格照抄，不要加别的符号：
1. 你知不知道 ______？ → 答案：______
2. 你知不知道 ______？ → 答案：______
3. 你知不知道 ______？ → 答案：______
这三行必须是「问句」：______ 里放的是问题的宾语，比如"什么是切分""为什么不能只按字数切"。
不许写成"你知不知道 XX 是为了 YY？"这种把答案藏进问句的判断题，也不许把答案写成"对，……"。
答案必须是一行大白话，能当场自问自答。不许出现"你理解了吗"这种空问题。

总字数 450 字以内。宁可少讲，不要堆。"""


def pick_question(node):
    """按"这个节点被问过几次"轮换题目。

    为什么不能固定问 qs[0]：
        L3-01 有 25 道题，只问第一道的话，剩下 24 道永远用不上，
        而且你练第二遍还是同一题，等于没练。
    """
    qs = node["qs"]
    if not qs:
        return None
    times = store.count_turns(node["id"])
    return qs[times % len(qs)]


def pick_nodes(limit=ROUNDS, ignore_prereq=False, by_id=False):
    """挑要问的节点。

    by_id=True   → 严格按 L1-01、L1-02 … L7-01 的顺序（摸底用，可预测、可复现）
    by_id=False  → 按"掌握度最低 + 扇出最大"推荐（日常学习用）

    ignore_prereq → 忽略前置依赖。摸底必须忽略，否则 19 个节点会被锁住问不到。
    """
    nodes = graph.load()
    index = graph.index_by_id(nodes)

    if ignore_prereq:
        ready = [n for n in nodes if n["mastery"] < graph.PASS_LINE]
    else:
        ready = [n for n in nodes if graph.prereq_ok(n, index)]

    if by_id:
        ready.sort(key=lambda n: (n["level"], n["id"]))       # 目录顺序
    else:
        ready.sort(key=lambda n: (n["mastery"], -graph.fanout(n["id"], nodes), n["level"]))

    return ready[:limit] if limit else ready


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


def learn_path(node, verdict, mastery):
    """生成"接下来怎么学"的三段路径。

    和 explain() 的分工：
        explain    → 把概念讲懂（听完可能还是不会做）
        learn_path → 给出接下来 1-3 天的具体动作（能直接照做）
    诊断之后先给路径、再问要不要讲，顺序别反——先给方向，再给解释。
    """
    prompt = (
        f"知识点：{node['name']}\n"
        f"诊断结果：{verdict}（掌握度 {mastery}/100）\n"
        f"他的卡点：{node['hint']}\n"
        f"他手上已有的项目：\n"
        f"  - 一个 RAG 知识库（Python + LangGraph + 向量库 + 混合检索）\n"
        f"  - 一个技术陪练工具（Streamlit + SQLite）\n"
    )
    text, info = llm.chat(
        [{"role": "system", "content": LEARN_SYSTEM},
         {"role": "user", "content": prompt}],
        temperature=0.5,
        max_tokens=800,
    )
    return text


def _normalize_titles(text):
    """把模型偶尔写歪的四个标题拉回统一格式。

    模型大部分时候乖乖照抄，但偶尔会漏掉序号写成【原理】【一句话总结】。
    标题不统一的话，扫读的时候容易被带偏——四段结构就失去意义了。
    """
    fix = {
        "【原理】": "【一、原理】",
        "【举个例子】": "【二、举个例子】",
        "【例子】": "【二、举个例子】",
        "【一句话总结】": "【三、一句话总结】",
        "【三个不知道】": "【四、三个不知道】",
    }
    for k, v in fix.items():
        text = text.replace(k, v)
    return text


def analyze_answer(node, question, answer, verdict):
    """针对这道题本身，固定讲四段：原理 / 举个例子 / 一句话总结 / 三个不知道。

    为什么必须传 question 和 answer：
        只传"知识点名字"，模型会讲整个知识点，和你答错的这道题脱节——
        这就是上一版"问的是 A、教的是乱七八糟"的原因。

    为什么是这四段（而不是原来那五段）：
        原来五段是"从不同角度看同一道题"，看完脑子是散的；
        现在四段是一条线：为什么有它 → 长什么样 → 一句话记住 → 我怎么自测。
        最后那段是唯一能让用户自己判断"会没会"的东西，前面都是给他垫脚的。
    """
    prompt = (
        f"知识点：{node['name']}\n"
        f"他答的题：{question}\n"
        f"他的原回答：{answer}\n"
        f"判定：{verdict}\n"
        f"诊断出的卡点：{node['hint']}\n"
    )
    text, info = llm.chat(
        [{"role": "system", "content": ANALYZE_SYSTEM},
         {"role": "user", "content": prompt}],
        temperature=0.4,
        max_tokens=1400,
    )
    return _normalize_titles(text)


def study_plan(results):
    """对没答好的题：针对这道题做多角度分析，再问要不要零基础讲解。

    results 每条是 (node, verdict, mastery, question, answer) 五元组——
    必须带 question 和 answer，否则模型不知道他答的是哪道题、答错在哪。
    """
    weak = [r for r in results if r[1] != "懂"]
    if not weak:
        return

    print("\n" + "=" * 46)
    print("怎么补\n")

    for node, verdict, mastery, question, answer in weak:
        print(f"【{node['id']}  {node['name']}】{verdict} · {mastery} 分")
        print(f"  考的是：{question}")
        if answer and answer != "（未作答）":
            print(f"  你答的：{answer}")
        print()

        # 主功能：针对这道题的多角度分析（理论优先）
        print(analyze_answer(node, question, answer, verdict))
        print()

        # 备选：如果还想要最基础的讲法，按 y
        choice = input("  还要一版零基础讲解吗？(y / 回车跳过) ").strip().lower()
        if choice == "y":
            explain(node)
            print("  ✔ 讲完了。掌握度不会因为听了讲解而变——只有再答一次、答对才涨。")
        print()

    print("=" * 46)


def run(full=True):
    """full=True（默认）走全面摸底：忽略前置，按 L1→L7 顺序把 24 个节点全问一遍。"""
    if full:
        targets = pick_nodes(limit=None, ignore_prereq=True, by_id=True)
    else:
        targets = pick_nodes(limit=ROUNDS, ignore_prereq=False)
    if not targets:
        print("没有可问的节点。先跑 python scripts\\seed.py 确认库里有数据。")
        return

    tag = "全面摸底（按顺序）" if full else "快速诊断"
    print(f"{tag}：本次 {len(targets)} 题。答不出来直接按回车 → 记为不懂。\n")

    results = []
    for i, node in enumerate(targets, 1):
        question = pick_question(node)          # 按轮次轮换，不再固定第一题
        if not question:
            continue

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

        results.append((node, verdict, new_mastery, question, answer or "（未作答）"))

    # ── 报告 ──
    print("=" * 46)
    print("诊断完成\n")
    for node, verdict, m, _q, _a in results:
        print(f"  {node['id']:<7} {verdict:<3}  {m:>3} 分  {node['name']}")

    weak = [r for r in results if r[1] != "懂"]
    if weak:
        print(f"\n最该补：{weak[0][0]['id']}  {weak[0][0]['name']}")
    else:
        print("\n全答对了，该升难度了。")

    # 全是"不懂"时，别急着逐题讲——那是地基问题，不是个别知识点问题。
    if results and all(r[1] == "不懂" for r in results):
        print("\n" + "!" * 46)
        print("这次全部是「不懂」。这通常不是某一条没学好，是底层概念还没通。")
        print("建议先花三天过 地基清单_8件事.md，回来再测。")
        print("继续讲 5 个知识点，效果不如先补 Token / 嵌入 / 检索这三件。")
        print("!" * 46)
        return

    # ── 逐题多角度分析 + 可选讲解 ──
    study_plan(results)

    print("\n看新的推荐排序：python core\\graph.py")


if __name__ == "__main__":
    # python core\probe.py            → 全面摸底（默认，24 题，按 L1→L7 顺序）
    # python core\probe.py --quick    → 快速 5 题
    run(full="--quick" not in sys.argv)
