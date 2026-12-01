"""把 data/knowledge.yaml 导入 SQLite。

跑法：python scripts\seed.py
可以重复跑：每次先清空 nodes 表再导入，不会重复也不会残留旧数据。
"""

import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent

# 把项目根目录塞进 sys.path。
# 原因：这个文件在 scripts/ 里，直接跑时 Python 只认 scripts/ 为自己的目录，
# 找不到 core 包。插一行路径就能 import core 了。
sys.path.insert(0, str(ROOT))

from core import store               # noqa: E402  （放 import 后面是为了先改 sys.path）


def main():
    yaml_path = ROOT / "data" / "knowledge.yaml"

    # 1. 读 YAML
    nodes = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    print(f"读到 {len(nodes)} 条知识点")

    # 2. 建表（幂等，表已存在就跳过）+ 导入（先清空再写）
    store.init_db()
    store.insert_nodes(nodes)

    # 3. 回读验证：不是"我写进去了"，而是"从库里查出来确实在"
    rows = store.get_nodes()
    print(f"入库 {len(rows)} 条：")
    for r in rows:
        print(f"  {r['id']:<7} L{r['level']}  掌握度 {r['mastery']:>3}  {r['name']}")

    # 4. 顺手看下最弱的三个——这是明天 graph.py 要用的
    print("\n最弱的 3 个：")
    for w in store.weakest(3):
        print(f"  {w['id']:<7} {w['mastery']:>3} 分  {w['name']}")


if __name__ == "__main__":
    main()