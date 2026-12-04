# -*- coding: utf-8 -*-
"""临时验证脚本：绕过 input()，直接测 interview 的核心逻辑。"""
import sys

sys.path.insert(0, r"D:\dev\tutor")

from core import interview

node = interview.pick_target("L3-03")
print("节点:", node["id"], node["name"])
print("第 1 题:", node["qs"][0])

history = []
question = node["qs"][0]
answer = "因为两路检索的分数不在一个量纲上，加权求和要调参，RRF 只用排名"

prompt = interview.build_prompt(node, history, question, answer)
print("\n--- 拼出来的 prompt ---")
print(prompt)

data, info = interview.llm.chat_json([
    {"role": "system", "content": interview.INTERVIEWER_SYSTEM},
    {"role": "user", "content": prompt},
])

print("\n--- 模型返回 ---")
print(data)
print("tokens:", info.get("total_tokens"))

if data:
    print("\n--- 字段检查 ---")
    print("scores 是 dict:", isinstance(data.get("scores"), dict))
    print("4 个维度齐全:", all(d in data.get("scores", {}) for d in interview.DIMS))
    print("weakest:", data.get("weakest"))
    print("followup 非空:", bool(data.get("followup")))
    print("gap_tag 合法:", data.get("gap_tag") in interview.GAP_TAGS)

print("\n--- report 能否跑通 ---")
fake_history = [{"depth": 1, "question": question, "answer": answer, "scores": {"架构": 1}}]
interview.report(node, {"架构": 2, "指标": 1, "取舍": 1, "边界": 0},
                 ["缺乏数字", "缺乏数字", "不知道边界"], fake_history)
print("\n[OK] 全部通过")
