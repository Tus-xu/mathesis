#!/usr/bin/env python3
"""学生端单 Agent 演示数据（幂等）：真实入库一篇讲义 + 一个小知识图谱。

用途：让「知识库查询」「知识图谱/前置查询」在真实环境可验证，而不是空库返回空。

用法：
  services/api/.venv/Scripts/python.exe tools/seed_student_agent_demo.py

- 知识库：调用真实 /api/v1/kb/ingest-text（切块 + 向量化 + scope=student + uploader=本人）。
- 图谱：直接写 knowledge_points + kp_prerequisites(approved) 四条边。
不写真实密钥；密码为本地演示口令。
"""

from __future__ import annotations

import asyncio
import uuid

import asyncpg
import httpx

API = "http://127.0.0.1:8000"
PHONE = "13800001001"
PASSWORD = "MathArenaDemo2026!"
DB = dict(host="127.0.0.1", port=54329, user="postgres", password="postgres", database="math_arena")

CONTENT = """一元二次方程 $ax^2+bx+c=0$ 的求根公式是 $x=\\frac{-b\\pm\\sqrt{b^2-4ac}}{2a}$。

判别式 $\\Delta=b^2-4ac$ 决定实根个数：$\\Delta>0$ 有两个不相等的实根，$\\Delta=0$ 有两个相等的实根，$\\Delta<0$ 没有实根。

因式分解法适合可以分解为两个一次因式乘积的情形，例如 $x^2-5x+6=(x-2)(x-3)$，因此方程 $x^2-5x+6=0$ 的解是 $x=2$ 或 $x=3$。
"""

KPS = [
    ("KP-QE", "一元二次方程"),
    ("KP-FACTOR", "因式分解"),
    ("KP-REAL", "实数运算"),
    ("KP-QUAD", "一元二次方程求根公式"),
]
EDGES = [
    ("KP-QE", "KP-FACTOR", 0.9),
    ("KP-QE", "KP-REAL", 0.8),
    ("KP-QUAD", "KP-FACTOR", 0.9),
    ("KP-QUAD", "KP-REAL", 0.7),
]


async def seed_graph() -> None:
    conn = await asyncpg.connect(**DB)
    try:
        ids: dict[str, uuid.UUID] = {}
        for code, name in KPS:
            row = await conn.fetchrow("select id from knowledge_points where code=$1", code)
            if row:
                ids[code] = row["id"]
            else:
                kid = uuid.uuid4()
                await conn.execute(
                    "insert into knowledge_points (id, code, name, aliases) values ($1,$2,$3,'{}')",
                    kid, code, name,
                )
                ids[code] = kid
        for kp, pre, conf in EDGES:
            exists = await conn.fetchrow(
                "select 1 from kp_prerequisites where kp_code=$1 and prereq_code=$2", kp, pre
            )
            if not exists:
                await conn.execute(
                    "insert into kp_prerequisites (kp_code, prereq_code, source, confidence, status) "
                    "values ($1,$2,'seed',$3,'approved')",
                    kp, pre, conf,
                )
        print(f"[graph] kps={len(ids)} edges={len(EDGES)}")
    finally:
        await conn.close()


def seed_kb() -> None:
    r = httpx.post(f"{API}/api/auth/login/password", json={
        "phone": PHONE, "password": PASSWORD, "preferred_role": "student",
    }, timeout=20).json()
    token = (r.get("data") or {}).get("token")
    if not token:
        raise SystemExit(f"login failed: {r}")
    res = httpx.post(f"{API}/api/v1/kb/ingest-text", headers={"Authorization": f"Bearer {token}"},
                     json={"title": "一元二次方程求根公式讲义", "content": CONTENT,
                           "purpose": "textbook", "source_file_id": "demo-uq-formula-v1"},
                     timeout=60).json()
    print("[kb]", res.get("status"), "doc_id=", res.get("doc_id"), "chunks=", res.get("chunk_count"), "reason=", res.get("reason"))


if __name__ == "__main__":
    seed_kb()
    asyncio.run(seed_graph())
