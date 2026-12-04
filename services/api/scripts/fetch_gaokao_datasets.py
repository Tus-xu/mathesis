"""题库地基：从 GitHub 拉取真实高考真题数据集（非商业研究用途）

三个数据源（均只读，不提交进仓库）：
- OpenLMLab/GAOKAO-Bench            Apache-2.0   2010-2022 客观/填空/解答
- OpenLMLab/GAOKAO-Bench-Updates    随上游 Apache-2.0  2023/2024 选择题
- OpenMOSS/GAOKAO-MM                Apache-2.0   2010-2023 带图选择题

默认克隆到与导入脚本一致的路径：
- D:/知识库/GAOKAO-Bench-main
- D:/知识库/GAOKAO-Bench-Updates-main
- D:/AI对话/_math_question_banks/GAOKAO-MM

已存在且非空则跳过（--force 先删除再拉取，仅限本脚本管理的目录）。
拉取后按顺序执行导入（幂等，stem_hash 去重）：

    cd services/api
    .venv/Scripts/python.exe scripts/import_gaokao_bench.py
    .venv/Scripts/python.exe scripts/import_gaokao_multichoice.py
    .venv/Scripts/python.exe scripts/import_gaokao_mm.py

运行：python scripts/fetch_gaokao_datasets.py [--base DIR] [--mm-base DIR] [--force] [--only bench|updates|mm]
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

REPOS = {
    "bench": (
        "https://github.com/OpenLMLab/GAOKAO-Bench.git",
        "GAOKAO-Bench-main",
        "6dbb24f8d8439041e5431c4c184a582182a6ce9c",
        ["Data/Objective_Questions/2010-2022_Math_I_MCQs.json"],
    ),
    "updates": (
        "https://github.com/OpenLMLab/GAOKAO-Bench-Updates.git",
        "GAOKAO-Bench-Updates-main",
        "a606c88ab6039f9282d5135c767e13bc0ec99079",
        [
            "Data/GAOKAO-Bench-2023/2023_Math_MCQs.json",
            "Data/GAOKAO-Bench-2024/2024_Math_MCQs.json",
        ],
    ),
    "mm": (
        "https://github.com/OpenMOSS/GAOKAO-MM.git",
        "GAOKAO-MM",
        "76d5193c89655192d053dcf86ead743e0423ec95",
        ["Data/2010-2023_Math_MCQs.json"],
    ),
}


def clone(name: str, dest_root: Path, force: bool) -> Path:
    url, dirname, commit, required = REPOS[name]
    dest = dest_root / dirname
    if dest.exists() and any(dest.iterdir()):
        if not force:
            print(f"[skip] {dest} 已存在（--force 可重拉）")
            return dest
        print(f"[force] 删除 {dest}")
        shutil.rmtree(dest)
    dest_root.mkdir(parents=True, exist_ok=True)
    print(f"[clone] {url} -> {dest}")
    subprocess.run(
        ["git", "clone", "--depth", "1", url, str(dest)],
        check=True,
    )
    head = subprocess.run(
        ["git", "-C", str(dest), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    if head != commit:
        print(f"[warn] HEAD {head} != 记录 commit {commit}；数据集已更新，导入前请复核格式")
    missing = [p for p in required if not (dest / p).exists()]
    if missing:
        raise SystemExit(f"[error] 缺少文件：{missing}（上游目录结构可能变化）")
    print(f"[ok] {dest}  HEAD={head}")
    return dest


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=r"D:/知识库", help="Bench / Updates 克隆根目录")
    ap.add_argument(
        "--mm-base", default=r"D:/AI对话/_math_question_banks", help="GAOKAO-MM 克隆根目录"
    )
    ap.add_argument("--force", action="store_true", help="删除已存在目录后重新克隆")
    ap.add_argument("--only", choices=["bench", "updates", "mm"], help="只拉取一个数据集")
    args = ap.parse_args()

    base, mm_base = Path(args.base), Path(args.mm_base)
    names = [args.only] if args.only else ["bench", "updates", "mm"]
    for name in names:
        clone(name, mm_base if name == "mm" else base, args.force)

    print("\n下一步（services/api 下执行，幂等）：")
    print("  .venv/Scripts/python.exe scripts/import_gaokao_bench.py")
    print("  .venv/Scripts/python.exe scripts/import_gaokao_multichoice.py")
    print("  .venv/Scripts/python.exe scripts/import_gaokao_mm.py")


if __name__ == "__main__":
    main()
