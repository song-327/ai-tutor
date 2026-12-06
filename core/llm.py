"""
模型调用统一出口。

单例在 Python 里不需要魔术方法：模块只会被导入一次，
所以顶层的 llm = LLM() 天然就是全局唯一。别自己再 LLM()，直接用 llm。

换模型：改 .env 里的 AGNES_MODEL，代码不动。
"""

import json
import os
import time
from pathlib import Path

from openai import OpenAI

ROOT = Path(__file__).resolve().parent.parent


def load_env(path=ROOT / ".env"):
    """把 .env 读进环境变量。手写十行，不额外依赖 python-dotenv。"""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)          # 只按第一个等号切
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


load_env()


class LLM:
    """很薄的包装：连接、模型名、累计用量。"""
    def __init__(self):
        self.client = OpenAI(
            api_key=os.getenv("AGNES_API_KEY", ""),
            base_url=os.getenv("AGNES_BASE_URL", "https://api.agnes-ai.cn/v1"),
            timeout=90,        # 超过 90 秒算超时
            max_retries=2,     # 网络抖动自动重试 2 次
        )
        self.model = os.getenv("AGNES_MODEL", "agnes-3.0-flash")
        # 累计用量：后面算"一次诊断多少钱"就用这个
        self.stats = {"calls": 0, "prompt": 0, "completion": 0, "total": 0, "ms": 0}

    def chat(self, messages, temperature=0.5, max_tokens=1500):
        """一次对话，返回 (文本, info)。"""
        t0 = time.time()
        r = self.client.chat.completions.create(
            model=self.model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        text = r.choices[0].message.content or ""
        info = {
            "prompt_tokens": r.usage.prompt_tokens,
            "completion_tokens": r.usage.completion_tokens,
            "total_tokens": r.usage.total_tokens,
            "latency_ms": int((time.time() - t0) * 1000),
        }
        # 顺手累加，别的地方不用管统计
        self.stats["calls"] += 1
        self.stats["prompt"] += info["prompt_tokens"]
        self.stats["completion"] += info["completion_tokens"]
        self.stats["total"] += info["total_tokens"]
        self.stats["ms"] += info["latency_ms"]

        # 慢调用告警：超过 10 秒就喊一声。
        # 为什么要它——用户感知的"卡"就是延迟，不记下来你永远不知道哪一步慢。
        if info["latency_ms"] > 10000:
            print(f"   ⚠️ 慢调用: {info['latency_ms']} ms")

        return text, info

    def chat_json(self, messages, temperature=0.2, max_tokens=800):
        """要 JSON 并解析。解析失败返回 None，不抛异常。"""
        text, info = self.chat(messages, temperature, max_tokens)
        raw = text.strip().strip("`")       # 剥掉可能的 ``` 围栏
        if raw.startswith("json"):
            raw = raw[4:]
        try:
            return json.loads(raw), info
        except Exception:
            return None, info

    def usage(self):
        """累计用量汇总。"""
        return dict(self.stats)

    def avg_tokens(self):
        """平均每次调用多少 token。

        除零防护是必须的：还没调用过时 calls = 0，直接除会崩。
        这种"边界情况"是面试爱问的点——你说过它，就不算新手。
        """
        if self.stats["calls"] == 0:
            return 0
        return round(self.stats["total"] / self.stats["calls"], 1)


# 模块级唯一实例：全项目共用这一个
llm = LLM()


if __name__ == "__main__":
    # 自检：python core\llm.py
    text, info = llm.chat([{"role": "user", "content": "用一句话说明什么是 Agent"}])
    print("回答:", text)
    print("token:", info["total_tokens"], "| 延迟:", info["latency_ms"], "ms")

    data, _ = llm.chat_json(
        [{"role": "user", "content": '只输出 JSON 不要解释：{"verdict": "半懂"}'}]
    )
    print("JSON:", data)
    print("累计:", llm.usage())
    print("平均每次:", llm.avg_tokens(), "tokens  |  调用次数:", llm.stats["calls"])