"""Streamlit 界面：诊断 + 面试两个页面。

跑法：streamlit run app.py
（不要用 python app.py）

设计说明
--------
1. 两个页面共用 core 里的逻辑，界面只负责"显示"和"收集输入"
2. 交互流程靠 st.session_state 记状态——Streamlit 每次点击都会重跑整个脚本，
   不存状态的话，你答完第一题就回到起点了
3. 模型调用都在 core 里，这里不直接调，方便以后换界面（比如换 Gradio）
"""

import sys
from collections import Counter
from pathlib import Path

import streamlit as st


ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from core import graph, interview, probe, store   # noqa: E402
from core.llm import llm                          # noqa: E402

st.set_page_config(page_title="AI 技术陪练", page_icon="🎯", layout="wide")


# ══════════════════════ 公共组件 ══════════════════════

def mastery_table():
    """12 条知识点的掌握度概览，按层分组。"""
    nodes = graph.load()
    by_level = {}
    for n in nodes:
        by_level.setdefault(n["level"], []).append(n)

    for lv in sorted(by_level):
        group = by_level[lv]
        avg = sum(n["mastery"] for n in group) / len(group)
        st.markdown(f"**L{lv}** · 平均 {avg:.0f} 分  （{len(group)} 条）")
        for n in group:
            c1, c2 = st.columns([5, 1])
            with c1:
                st.progress(n["mastery"] / 100, text=f"{n['id']}　{n['name']}")
            with c2:
                st.caption(f"{n['mastery']} 分")


def usage_box():
    """侧边栏显示本次会话用量——面试问"一次多少钱"，这就是数据。"""
    u = llm.usage()
    # 防呆：浏览器翻译会重写 DOM 节点，导致 React 渲染崩溃、页面花掉。
    # 根因是 Streamlit 默认 <html lang="en">，浏览器才误判这是英文页面去提示翻译。
    st.sidebar.caption("⚠️ 若浏览器提示「翻译此页」，请点「不翻译」，否则界面会显示异常")
    st.sidebar.divider()
    st.sidebar.caption(f"本次会话：**{u['calls']}** 次调用")
    st.sidebar.caption(f"累计 **{u['total']}** tokens")


def verdict_box(verdict, reason, mastery):
    """按判定结果选颜色显示。"""
    text = f"**{verdict}** · 掌握度 {mastery} 分"
    if verdict == "懂":
        st.success(text)
    elif verdict == "半懂":
        st.warning(text)
    else:
        st.error(text)
    if reason:
        st.caption(f"理由：{reason}")


# ══════════════════════ 页面 1：诊断 ══════════════════════

def page_diagnose():
    st.title("诊断")
    st.caption("一次 5 题，判断你哪条真会、哪条只是听过。答不上来直接空着提交。")

    st.session_state.setdefault("diag", None)
    d = st.session_state.diag

    # ── 还没开始 ──
    if d is None:
        mastery_table()
        st.divider()
        c1, c2 = st.columns([1, 2])
        with c1:
            scope = st.radio("范围", ["全面摸底（按顺序）", "快速 5 题"], index=0)
        with c2:
            st.caption("全面＝忽略前置、按 L1→L7 顺序把 24 个知识点全问一遍（默认，约 20 分钟）；"
                       "快速＝只抽 5 题")

        if st.button("开始诊断", type="primary"):
            full = scope.startswith("全面")
            targets = (probe.pick_nodes(limit=None, ignore_prereq=True, by_id=True)
                       if full else probe.pick_nodes(limit=probe.ROUNDS))
            if not targets:
                st.error("没有可问的节点。先跑 scripts/seed.py 确认库里有数据。")
                return
            st.session_state.diag = {"queue": targets, "idx": 0, "results": [], "last": None}
            st.rerun()
        return

    total = len(d["queue"])
    idx = d["idx"]

    # ── 已经答完 ──
    if idx >= total:
        st.success("诊断完成")
        for node, verdict, m, _q, _a in d["results"]:
            st.write(f"`{node['id']}`　{verdict}　{m} 分　{node['name']}")

        weak = [r for r in d["results"] if r[1] != "懂"]
        if not weak:
            st.balloons()
            if st.button("再来一轮"):
                st.session_state.diag = None
                st.rerun()
            return

        # 对每个答错/半懂的题：就这道题做多角度分析（理论优先）
        st.divider()
        st.subheader("逐题拆解")
        st.caption("针对你答错的那道题，固定讲四段：**原理 → 举个例子 → 一句话总结 → 三个不知道**。最后那段是给你自检用的：三个都答不上来，就是没会。")
        st.session_state.setdefault("paths", {})

        for node, verdict, m, question, answer in weak:
            with st.container(border=True):
                st.markdown(f"**{node['id']}　{node['name']}**　`{verdict}`　{m} 分")
                st.caption(f"考的是：{question}")
                if answer and answer != "（未作答）":
                    st.caption(f"你答的：{answer}")

                if node["id"] in st.session_state.paths:
                    st.markdown(st.session_state.paths[node["id"]])
                    st.info(
                        "**「三个不知道」怎么用**：不看文档，3 个都能答出来 → 这块你会了；"
                        "能答 1-2 个 → 半懂，下周再测；一个都答不上 → 就是没会，先别往下学。"
                    )
                elif st.button("拆开讲讲这道题", key=f"lp_{node['id']}"):
                    with st.spinner("分析中…"):
                        st.session_state.paths[node["id"]] = probe.analyze_answer(
                            node, question, answer, verdict)
                    st.rerun()

        st.divider()
        col1, col2 = st.columns([1, 2])
        with col1:
            if st.button("再来一轮"):
                st.session_state.diag = None
                st.session_state.paths = {}
                st.rerun()
        with col2:
            st.caption("补完可以用「面试」页对同一条深挖 3 层，验证是真会还是假会。")
        return

    # ── 正在答题 ──
    node = d["queue"][idx]
    st.progress(idx / total, text=f"第 {idx + 1} / {total} 题　·　{node['id']} {node['name']}")

    if d["last"]:
        verdict_box(d["last"]["verdict"], d["last"]["reason"], d["last"]["mastery"])
        st.divider()

    # 按轮次轮换题目，避免每次都问第一道
    question = probe.pick_question(node) or node["qs"][0]
    st.markdown(f"**问：** {question}")

    with st.form(key=f"diag_{idx}", clear_on_submit=True):
        answer = st.text_area("你的回答", height=120, placeholder="答不上来就留空，直接提交")
        submitted = st.form_submit_button("提交")

    if submitted:
        if answer.strip():
            with st.spinner("判卷中…"):
                verdict, reason, _ = probe.judge(node, question, answer)
        else:
            verdict, reason = "不懂", "未作答"

        m = store.add_mastery(node["id"], probe.DELTA[verdict])
        store.save_turn(None, node["id"], question, answer, verdict)
        if verdict == "不懂":
            store.save_gap(node["id"], reason[:40])

        d["results"].append((node, verdict, m, question, answer or "（未作答）"))
        d["last"] = {"verdict": verdict, "reason": reason, "mastery": m}
        d["idx"] += 1
        st.rerun()


# ══════════════════════ 页面 2：面试 ══════════════════════

def page_interview():
    st.title("面试")
    st.caption("一个知识点追问 3 层，按 架构 / 指标 / 取舍 / 边界 打分。")

    st.session_state.setdefault("iv", None)
    iv = st.session_state.iv
    nodes = graph.load()

    # ── 选知识点 ──
    if iv is None:
        options = [f"{n['id']}　{n['name']}（{n['mastery']} 分）" for n in nodes]
        picked = st.selectbox("选一个知识点", options=options)
        if st.button("开始面试", type="primary"):
            nid = picked.split("　")[0]
            node = next(n for n in nodes if n["id"] == nid)
            st.session_state.iv = {
                "node": node,
                "depth": 1,
                "question": probe.pick_question(node) or node["qs"][0],
                "history": [],
                "best": {dm: 0 for dm in interview.DIMS},
                "tags": [],
                "last": None,
                "done": False,
            }
            st.rerun()
        return

    node = iv["node"]
    st.subheader(f"{node['id']}　{node['name']}")

    # ── 复盘 ──
    if iv["done"]:
        st.success("面试结束")
        for dm in interview.DIMS:
            v = iv["best"][dm]
            st.progress(v / 3, text=f"{dm}　{v}/3")

        avg = sum(iv["best"].values()) / len(interview.DIMS)
        st.metric("综合", f"{avg:.1f} / 3.0", help="满分 3.0")

        if iv["tags"]:
            cnt = Counter(iv["tags"])
            st.write("短板标签：" + "、".join(f"{t}×{c}" for t, c in cnt.items()))
            store.save_gap(node["id"], cnt.most_common(1)[0][0])

        st.info(f"该补的方向：{node['hint']}")

        if st.button("换一个知识点"):
            st.session_state.iv = None
            st.rerun()
        return

    # ── 正在面试 ──
    st.progress((iv["depth"] - 1) / interview.MAX_DEPTH,
                text=f"第 {iv['depth']} / {interview.MAX_DEPTH} 层")

    if iv["last"]:
        sc = iv["last"]["scores"]
        st.caption("上一轮得分：" + "　".join(f"{dm}{sc.get(dm, 0)}" for dm in interview.DIMS)
                   + f"　最弱：{iv['last']['weakest']}")
        st.divider()

    st.markdown(f"**问：** {iv['question']}")

    with st.form(key=f"iv_{iv['depth']}", clear_on_submit=True):
        answer = st.text_area("你的回答", height=120)
        submitted = st.form_submit_button("提交")

    if submitted:
        with st.spinner("评估中…"):
            data, _ = llm.chat_json([
                {"role": "system", "content": interview.INTERVIEWER_SYSTEM},
                {"role": "user", "content": interview.build_prompt(
                    node, iv["history"], iv["question"], answer.strip() or "（未作答）")},
            ])

        if data is None:
            data = {"scores": {}, "weakest": "架构", "followup": "", "gap_tag": "没讲原理"}

        scores = {dm: int(data.get("scores", {}).get(dm, 0)) for dm in interview.DIMS}
        weakest = data.get("weakest", "架构")
        followup = (data.get("followup") or "").strip()
        tag = data.get("gap_tag", "没讲原理")
        if tag not in interview.GAP_TAGS:
            tag = "没讲原理"

        for dm in interview.DIMS:
            iv["best"][dm] = max(iv["best"][dm], scores[dm])
        iv["tags"].append(tag)

        store.save_turn(None, node["id"], iv["question"],
                        answer.strip() or "（未作答）", f"第{iv['depth']}层")

        iv["history"].append({"depth": iv["depth"], "question": iv["question"],
                              "answer": answer, "scores": scores})
        iv["last"] = {"scores": scores, "weakest": weakest}

        # 三个停止条件
        stop = (iv["depth"] >= interview.MAX_DEPTH
                or not followup
                or (iv["best"][weakest] >= 2 and iv["depth"] >= 2))

        if stop:
            iv["done"] = True
        else:
            iv["depth"] += 1
            iv["question"] = followup
        st.rerun()


# ══════════════════════ 入口 ══════════════════════

def main():

    with st.sidebar:
        st.title("🎯 AI 技术陪练")
        st.caption("诊断 + 面试，共用一张 12 条的能力图谱")
        page = st.radio("模式", ["诊断", "面试"], label_visibility="collapsed")
        usage_box()

    if page == "诊断":
        page_diagnose()
    else:
        page_interview()


main()
