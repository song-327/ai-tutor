"""SQLite 数据层：知识点、掌握度、诊断记录、短板。

为什么用 SQLite 而不是 MySQL：
    它是 Python 自带的（import sqlite3 就行），数据就是 data/progress.db 一个文件。
    备份 = 复制文件，删除 = 删文件，不用起服务、不用配密码、不用开端口。

为什么不用 ORM（SQLAlchemy 之类）：
    这个项目总共 8 个查询，ORM 只会多一层需要额外学的东西。
    等你表超过 10 张再考虑。
"""

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

# 数据库位置：core/ 的上一级 → 项目根 → data/progress.db
DB_PATH = Path(__file__).resolve().parent.parent / "data" / "progress.db"


def _connect():
    """建一个原始连接（内部用，外面请用 db()）。"""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)   # data/ 不存在就顺手建
    c = sqlite3.connect(DB_PATH)
    # row_factory 让查询结果能按列名取值：row["name"]，而不是 row[1]
    c.row_factory = sqlite3.Row
    return c


@contextmanager
def db():
    """上下文管理器：自动提交 + 出错回滚 + 一定关闭。

    为什么必须有它：
        Python 里 `with sqlite3.connect(...) as c:` 只负责提交事务，
        **不会关闭连接**。每次操作漏一个连接，跑几千次就报
        "too many open files"。这里用 finally 保证 close 一定执行。

    用法：
        with db() as c:
            c.execute("...")
    """
    c = _connect()
    try:
        yield c
        c.commit()          # 正常走完 → 提交
    except Exception:
        c.rollback()        # 中途出错 → 回滚，不留半截数据
        raise               # 异常继续往外抛，不吞掉
    finally:
        c.close()           # 成功失败都关


def init_db():
    """建 4 张表。

    用 IF NOT EXISTS，所以重复跑不会报错，也不会清掉已有数据。
    建表只做一次（seed.py 里调）。
    """
    with db() as c:
        c.executescript("""
        -- 知识点：从 knowledge.yaml 导入，mastery 是唯一会变的字段
        CREATE TABLE IF NOT EXISTS nodes (
            id       TEXT PRIMARY KEY,      -- 如 L3-03，别的主表靠它关联
            name     TEXT NOT NULL,
            level    INTEGER NOT NULL,      -- 2 模型基础 / 3 RAG / 4 Agent
            prereq   TEXT,                  -- JSON 数组字符串，如 ["L3-01","L3-02"]
            qs       TEXT,                  -- JSON 数组字符串，6 道面试题
            hint     TEXT,                  -- 卡点提示（答错时给模型的纠正方向）
            mastery  INTEGER DEFAULT 0,     -- 0-100，诊断时加减
            updated  TEXT
        );

        -- 一次诊断/面试会话
        CREATE TABLE IF NOT EXISTS sessions (
            id       INTEGER PRIMARY KEY AUTOINCREMENT,
            mode     TEXT,                  -- probe / interview
            node_id  TEXT,
            started  TEXT
        );

        -- 每一轮问答，诊断和面试都往这里写
        CREATE TABLE IF NOT EXISTS turns (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER,             -- 属于哪次会话
            node_id    TEXT,
            question   TEXT,
            answer     TEXT,
            verdict    TEXT,                -- 懂 / 半懂 / 不懂
            ts         TEXT
        );

        -- 短板聚合：同一个短板出现多次就 count+1
        CREATE TABLE IF NOT EXISTS gaps (
            node_id  TEXT,
            weakness TEXT,
            count    INTEGER DEFAULT 1,
            PRIMARY KEY (node_id, weakness)
        );
        """)


def insert_nodes(nodes):
    """把 YAML 里的节点批量写入。

    每次先 DELETE FROM nodes：保证导入是"整体替换"。
    否则你改了一条 YAML，库里还留着旧版本，查出来会莫名其妙。
    """
    with db() as c:
        c.execute("DELETE FROM nodes")
        for n in nodes:
            c.execute(
                "INSERT INTO nodes (id, name, level, prereq, qs, hint) VALUES (?,?,?,?,?,?)",
                (
                    n["id"],
                    n["name"],
                    n["level"],
                    # ensure_ascii=False：中文不转成 \uXXXX，直接存中文，方便你打开看
                    json.dumps(n.get("prereq", []), ensure_ascii=False),
                    json.dumps(n.get("interview_qs", []), ensure_ascii=False),
                    n.get("stuck_hint", ""),
                ),
            )


def get_nodes():
    """全部节点，按层再按 id 排序。返回 list[dict]。"""
    with db() as c:
        rows = c.execute("SELECT * FROM nodes ORDER BY level, id").fetchall()
    return [dict(r) for r in rows]


def get_node(node_id):
    """按 id 取一个节点；不存在返回 None（不抛异常，调用方好处理）。"""
    with db() as c:
        row = c.execute("SELECT * FROM nodes WHERE id = ?", (node_id,)).fetchone()
    return dict(row) if row else None


def add_mastery(node_id, delta):
    """加减掌握度，自动卡在 0-100。返回新值。

    例：答对 +10，答错 -15。任何调用方都改不了这个范围，
    避免出现 -20 分或者 130 分这种脏数据。
    """
    node = get_node(node_id)
    if not node:
        return 0
    new_value = max(0, min(100, node["mastery"] + delta))
    with db() as c:
        c.execute(
            "UPDATE nodes SET mastery = ?, updated = datetime('now') WHERE id = ?",
            (new_value, node_id),
        )
    return new_value


def weakest(limit=3):
    """掌握度最低的几个知识点。probe 靠它决定先问什么。"""
    with db() as c:
        rows = c.execute(
            "SELECT id, name, level, mastery FROM nodes "
            "ORDER BY mastery ASC, level ASC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def save_turn(session_id, node_id, question, answer, verdict):
    """记一轮问答。probe 每答一题调一次，将来回看诊断过程全靠这张表。"""
    with db() as c:
        c.execute(
            "INSERT INTO turns (session_id, node_id, question, answer, verdict, ts) "
            "VALUES (?,?,?,?,?,datetime('now'))",
            (session_id, node_id, question, answer, verdict),
        )


def save_gap(node_id, weakness):
    """记一个短板。

    ON CONFLICT ... DO UPDATE 是 SQLite 的"有就更新、没有就插入"：
    同一个知识点同一个短板第二次出现，count 自动 +1，
    这样"哪些短板反复出现"一目了然。
    """
    with db() as c:
        c.execute(
            "INSERT INTO gaps (node_id, weakness, count) VALUES (?,?,1) "
            "ON CONFLICT(node_id, weakness) DO UPDATE SET count = count + 1",
            (node_id, weakness),
        )


def top_gaps(limit=3):
    """出现次数最多的短板，给复盘用。"""
    with db() as c:
        rows = c.execute(
            "SELECT node_id, weakness, count FROM gaps ORDER BY count DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def count_turns(node_id):
    """这个知识点被问过几次。

    用途：让题目轮换——第 N 次诊断问第 N 道题，而不是每次都问第一道。
    没有这个，25 道题里只有第 1 道永远被用到。
    """
    with db() as c:
        row = c.execute(
            "SELECT COUNT(*) AS n FROM turns WHERE node_id = ?", (node_id,)
        ).fetchone()
    return row["n"] if row else 0