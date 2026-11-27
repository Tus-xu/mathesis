# -*- coding: utf-8 -*-
"""生成 guided-v4 intent/noise lane 的非题目图片 fixture（PIL，仅测试物料）。

产物目录：docs/superpowers/evidence/guided-v4/intent-noise/fixtures
- blank-page.png       纯白页（无可识别数学题）
- weather-text.png     只写“今天天气很好”的文字图
- non-math-doc.png     非数学文档排版图（活动安排，无数学题干）
"""

from __future__ import annotations

import os

from PIL import Image, ImageDraw, ImageFont

OUT = os.environ.get(
    "FIXTURE_DIR",
    r"D:/zxsy-math-arena/docs/superpowers/evidence/guided-v4/intent-noise/fixtures",
)

FONT_REG = r"C:/Windows/Fonts/msyh.ttc"
FONT_BOLD = r"C:/Windows/Fonts/msyhbd.ttc"


def _font(path: str, size: int):
    try:
        return ImageFont.truetype(path, size)
    except OSError:
        return ImageFont.load_default()


def blank_page() -> Image.Image:
    """空白练习页：只有纸面边框与页脚“第 1 页”，没有任何题目内容。

    纯白图（无任何墨迹）会被上传解析管线以“解析无输出”直接拒绝（真实产品事实，
    单独由 pure_white_page 覆盖），这里保留一页真实空白作业纸的最小版面。
    """
    img = Image.new("RGB", (900, 1200), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.rectangle([8, 8, 891, 1191], outline=(226, 226, 226), width=3)
    draw.text((450, 1140), "第 1 页", font=_font(FONT_REG, 22), fill=(120, 120, 120), anchor="mm")
    return img


def pure_white_page() -> Image.Image:
    img = Image.new("RGB", (900, 1200), (255, 255, 255))
    return img


def weather_text() -> Image.Image:
    img = Image.new("RGB", (900, 600), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.text(
        (450, 300),
        "今天天气很好",
        font=_font(FONT_REG, 72),
        fill=(35, 35, 35),
        anchor="mm",
    )
    return img


def non_math_doc() -> Image.Image:
    img = Image.new("RGB", (900, 1200), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.text((80, 64), "周末班级活动安排", font=_font(FONT_BOLD, 46), fill=(20, 20, 20))
    draw.line([80, 130, 820, 130], fill=(150, 150, 150), width=2)

    paragraphs = [
        "本周六上午九点在校门口集合，统一乘坐大巴前往植物园。",
        "请大家提前十分钟到齐，带好水杯、雨伞和遮阳帽。",
        "中午十二点在园区东门餐厅用餐，下午三点集合返回学校。",
        "如果当天下雨，活动顺延到下周同一时间，请留意班级群通知。",
        "报名截止到周五下午五点，请在小组长处登记姓名。",
    ]
    y = 175
    for line in paragraphs:
        draw.text((80, y), line, font=_font(FONT_REG, 30), fill=(45, 45, 45))
        y += 62

    # 简单表格（非数学）
    top = 560
    rows = [
        ("物品", "数量", "备注"),
        ("矿泉水", "两瓶", "自备"),
        ("雨伞", "一把", "防晒防雨"),
        ("午餐", "一份", "统一安排"),
        ("垃圾袋", "两个", "活动结束后带走垃圾"),
    ]
    col_x = [80, 380, 560]
    row_h = 58
    draw.rectangle([80, top, 820, top + row_h * len(rows)], outline=(120, 120, 120), width=2)
    for r, row in enumerate(rows):
        for c, cell in enumerate(row):
            draw.text(
                (col_x[c] + 14, top + r * row_h + 12),
                cell,
                font=_font(FONT_BOLD if r == 0 else FONT_REG, 26),
                fill=(30, 30, 30),
            )
        if r:
            draw.line([80, top + r * row_h, 820, top + r * row_h], fill=(190, 190, 190), width=1)

    draw.text(
        (80, top + row_h * len(rows) + 50),
        "备注：活动以班级群最终通知为准。",
        font=_font(FONT_REG, 24),
        fill=(90, 90, 90),
    )
    return img


def main() -> None:
    os.makedirs(OUT, exist_ok=True)
    specs = {
        "blank-page.png": blank_page,
        "blank-page-pure.png": pure_white_page,
        "weather-text.png": weather_text,
        "non-math-doc.png": non_math_doc,
    }
    for name, builder in specs.items():
        path = os.path.join(OUT, name)
        builder().save(path, format="PNG")
        print(path)


if __name__ == "__main__":
    main()
