"""教材切片配图解析（只读、受限路径）。

教材切片正文中的 `![...](images/xxx.jpg)` 指向
`引导式解题研究和实验/教材切片数据/batches/{batch_id}/images/`。
本模块把已授权切片里的图片转成 data URI，供课堂引用/知识卡按真实来源展示；
不复制、不伪造图片，找不到文件或超过大小上限时返回空。
"""

from __future__ import annotations

import base64
import mimetypes
import os
import re
from functools import lru_cache
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[4]
_DEFAULT_ROOT = _REPO_ROOT / "引导式解题研究和实验" / "教材切片数据" / "batches"
_CORPUS_ROOT = Path(os.environ.get("TEXTBOOK_CORPUS_DIR", str(_DEFAULT_ROOT)))
_IMAGE_RE = re.compile(r"!\[[^\]]*\]\((images/[^)\s]+)\)")
_MAX_IMAGE_BYTES = 1_200_000


@lru_cache(maxsize=256)
def _data_uri(path_str: str) -> str | None:
    path = Path(path_str)
    try:
        if not path.is_file() or path.stat().st_size > _MAX_IMAGE_BYTES:
            return None
        mime = mimetypes.guess_type(path.name)[0] or "image/jpeg"
        return f"data:{mime};base64,{base64.b64encode(path.read_bytes()).decode()}"
    except OSError:
        return None


def resolve_chunk_images(
    content: str | None,
    batch_id: str | None,
    *,
    max_images: int = 1,
) -> list[str]:
    """解析切片正文中的图片引用并返回 data URI（最多 max_images 张）。"""
    if not content or not batch_id or max_images <= 0:
        return []
    root = _CORPUS_ROOT.resolve()
    images: list[str] = []
    for ref in _IMAGE_RE.findall(str(content)):
        candidate = (root / str(batch_id) / ref).resolve()
        try:
            candidate.relative_to(root)
        except ValueError:
            continue
        uri = _data_uri(str(candidate))
        if uri:
            images.append(uri)
        if len(images) >= max_images:
            break
    return images
