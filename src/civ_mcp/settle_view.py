"""Visual output for settlement search and the current Windows game viewport."""

import base64
import math
import os
import sys
from io import BytesIO
from pathlib import Path

from mcp.types import CallToolResult, ImageContent, TextContent

from civ_mcp.settlement import distance, in_sector, offset


def image_result(text, image):
    parts = [TextContent(type="text", text=text)]
    if image is not None:
        buf = BytesIO()
        image.save(buf, format="PNG")
        parts.append(
            ImageContent(
                type="image",
                mime_type="image/png",
                data=base64.b64encode(buf.getvalue()).decode(),
            )
        )
    return CallToolResult(content=parts)


def current_view():
    """Never take a desktop screenshot, activate windows, or accept caller HWNDs."""
    if sys.platform != "win32":
        raise ValueError("Current viewport needs the Windows launcher extra")
    import win32api
    import win32gui
    import win32process

    from civ_mcp import game_launcher as launcher

    win = launcher._find_game_window_win32()
    if not win or win32gui.IsIconic(win.window_id):
        raise ValueError("No unminimized Civ VI window found")
    # Launcher uses a title substring; reject browser windows and title collisions.
    process = win32api.OpenProcess(0x410, False, win.pid)
    try:
        exe = Path(win32process.GetModuleFileNameEx(process, 0)).name
        if exe.casefold() not in {name.casefold() for name in launcher._PROCESS_NAMES}:
            raise ValueError("Window does not belong to the game")
        if win32process.GetWindowThreadProcessId(win.window_id)[1] != win.pid:
            raise ValueError("Game window changed")
        image = launcher._capture_window_win32(win.window_id)
    finally:
        process.Close()
    if max(hi - lo for lo, hi in image.getextrema()) < 4:
        raise ValueError("Game capture blank; restore the window")
    image.thumbnail((1600, 1200))
    return image


def board(turn, origin, width, tiles, radius, direction, selected):
    from PIL import Image, ImageDraw, ImageFont

    navy, paper, gold, sea = "#112E3C", "#FAF7EE", "#FFC85C", "#57849F"
    img = Image.new("RGB", (1600, 1120), navy)
    dr = ImageDraw.Draw(img)
    chinese = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/msyhbd.ttc"
    zh = chinese.is_file()
    fonts = {}

    def label(x, y, text, n=22, color=paper, anchor="lm"):
        if n not in fonts:
            try:
                fonts[n] = ImageFont.truetype(
                    str(chinese) if zh else "DejaVuSans-Bold.ttf", n
                )
            except OSError:
                fonts[n] = ImageFont.load_default(size=n)
        dr.text((x, y), str(text), font=fonts[n], fill=color, anchor=anchor)

    def dot(x, y, r, fill, edge=navy):
        dr.ellipse((x - r, y - r, x + r, y + r), fill=fill, outline=edge, width=2)

    label(36, 47, ("候选城址   /   " if zh else "SETTLEMENT   /   ") + direction, 36)
    header = (
        f"T{turn}    |    原点 {origin}    |    Y 向上增加"
        if zh
        else f"T{turn}    |    Origin {origin}    |    +Y up"
    )
    label(1064, 46, header, 23, "#AFDBD7", "rm")
    dr.rounded_rectangle((26, 89, 1073, 1048), 24, fill="#213F4C")
    # Fit revealed geography and the coordinate halo in the local map pane.
    cells = [
        (t, *offset(origin, t.pos, width))
        for t in tiles
        if distance(origin, t.pos, width) <= radius + 2
    ]
    left, right = min(v[1] for v in cells), max(v[1] for v in cells)
    top, bottom = max(v[2] for v in cells), min(v[2] for v in cells)
    pitch = min(79, 1005 / (right - left + 1.35), 910 / ((top - bottom) * 0.866 + 1.5))

    def xy(q, r):
        return (
            round(550 + pitch * (q - (left + right) / 2)),
            round(569 - 0.866 * pitch * (r - (bottom + top) / 2)),
        )

    markers = {s.tile.pos: i for i, (s, _) in enumerate(selected, 1)}
    for t, q, r in cells:
        x, y = xy(q, r)
        size = pitch * 0.56
        corners = [
            (
                round(x + size * math.cos(math.radians(30 + 60 * i))),
                round(y + size * math.sin(math.radians(30 + 60 * i))),
            )
            for i in range(6)
        ]
        base = t.terrain.split("_")[0]
        fill = {
            "GRASS": "#A6C884",
            "PLAINS": "#D7BD80",
            "DESERT": "#E4CC9E",
            "COAST": sea,
            "OCEAN": "#395F80",
        }.get(base, "#D7DCD5")
        if t.feature in ("FOREST", "JUNGLE"):
            fill = "#619781"
        if t.kind == "wonder":
            fill = "#BA99DF"
        if t.kind == "blocked" and base not in ("OCEAN", "COAST"):
            fill = "#839298"
        inside = distance(origin, t.pos, width) <= radius and in_sector(
            origin, t.pos, width, direction
        )
        if not inside:
            fill = tuple(
                round(c * 0.58 + u * 0.42)
                for c, u in zip(bytes.fromhex(fill[1:]), (22, 50, 62))
            )
        dr.polygon(corners, fill=fill, outline=navy, width=1)
        if t.river:
            dr.line(
                (x - size * 0.65, y + size * 0.44, x + size * 0.55, y + size * 0.44),
                fill="#0B719C",
                width=3,
            )
        if t.state == "fog":
            dot(x + int(0.53 * size), y - int(0.4 * size), 3, "#F2F4F4")
        if t.pos in markers:
            dot(x, y, round(min(pitch * 0.43, 20)), gold)
            label(x, y, markers[t.pos], int(min(25, pitch * 0.65)), navy, "mm")
        elif t.pos == origin or t.state in ("city", "own_city"):
            dot(x, y, round(min(pitch * 0.38, 20)), navy, paper)
            label(
                x,
                y,
                "O" if t.pos == origin else ("+" if t.state == "own_city" else "C"),
                int(min(21, pitch * 0.48)),
                paper,
                "mm",
            )
        elif t.kind == "wonder":
            label(x, y, "W", int(pitch * 0.43), navy, "mm")
        elif t.resource:
            dot(
                x,
                y,
                round(pitch * 0.13),
                "#FFDC85" if t.resource.endswith(("+", "*")) else paper,
            )
        elif t.hill:
            label(x, y, "^", int(pitch * 0.4), navy, "mm")
    label(1105, 47, "选址对照" if zh else "FIELD NOTES", 30, gold)
    label(
        1105,
        94,
        "按位置编号，不是排名" if zh else "Markers are not ranks",
        22,
        "#AFDBD7",
    )
    goals = {
        "food": "粮食",
        "production": "产能",
        "resources": "资源",
        "defense": "地势",
        "near": "近距",
        "explore": "补探",
    }
    water = {"fresh": "淡水", "dry": "无水", "coast": "沿海"}
    for i, (s, goal) in enumerate(selected, 1):
        y = 146 + (i - 1) * 113
        t = s.tile
        dr.line((1105, y - 19, 1563, y - 19), fill="#36606D", width=2)
        label(
            1105,
            y + 7,
            f"#{i}   ({t.x},{t.y})    {goals[goal] if zh else goal.upper()}",
            25,
            gold,
        )
        fp = "?" if s.food is None else f"{s.food}/{s.production}"
        if zh:
            status = "待探" if t.state == "fog" else "待核"
            label(
                1105,
                y + 41,
                f"{s.steps} 格   {water[t.water]}   {status}    粮/锤 {fp}",
                21,
            )
            label(
                1105,
                y + 72,
                f"资源 {len(s.resources)} 种    奇观 {s.nearby_wonders}    未探 {s.missing} 格",
                20,
                "#AFDBD7",
            )
        else:
            label(
                1105,
                y + 41,
                f"d={s.steps}   {t.water}    "
                + ("SCOUT" if t.state == "fog" else "CHECK"),
                21,
            )
            label(
                1105,
                y + 72,
                f"F/P {fp}    R {len(s.resources)}    gaps {s.missing}",
                21,
                "#AFDBD7",
            )
    legend = (
        "O 原点    + 我城    C 他城    W 自然奇观    ^ 丘陵    圆点 资源    蓝线 临河    空白 未知或图外    粮/锤分别取一环已知两格最优和"
        if zh
        else "O origin    + own city    C city    W wonder    ^ hills    dots: resources    blue: river    blank: unknown / outside scan"
    )
    label(36, 1083, legend, 21)
    return img
