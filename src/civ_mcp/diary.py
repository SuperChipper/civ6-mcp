"""Diary feature — structured per-turn reflections, always on.

Writes/reads JSONL diary files stored in ~/.civ6-mcp/.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from civ_mcp.lua.models import TurnSnapshot

DIARY_DIR = Path.home() / ".civ6-mcp"
_REFLECTION_FIELDS = ("tactical", "strategic", "tooling", "planning", "hypothesis")


def diary_path(civ: str, seed: int, run_id: str) -> Path:
    """Per-game diary file: diary_{civ}_{seed}_{run_id}.jsonl"""
    return DIARY_DIR / f"diary_{civ}_{seed}_{run_id}.jsonl"


def era_report_reminder(before: TurnSnapshot, after: TurnSnapshot) -> str | None:
    """Prompt the player at world-era rollover; the agent writes the report."""
    old, new = before.overview, after.overview
    if not old or not new or after.turn <= before.turn:
        return None
    if (
        before.game_identity
        and after.game_identity
        and before.game_identity != after.game_identity
    ):
        return None
    # ERA comes from Game.GetEras():GetCurrentEra(), not the player's tech era.
    if old.era_name == new.era_name or any(
        name in ("", "Unknown") for name in (old.era_name, new.era_name)
    ):
        return None

    filename = f"T{after.turn:04d}.md"
    if after.game_identity:
        civ, seed = after.game_identity
        target = str(DIARY_DIR / "reports" / f"{civ}_{seed}" / filename)
    else:
        target = f"本局战报目录下的 {filename}"
    return (
        f"[时代战报] T{after.turn} {old.era_name} → {new.era_name} | "
        f"{new.num_cities}城 {new.total_population}人口，科技 {new.science_yield:.1f}，"
        f"文化 {new.culture_yield:.1f}，金币 {new.gold_per_turn:+.1f}/回合。"
        f"换代前 T{before.turn} 时代分 {old.era_score}（黄金线 {old.era_golden_threshold}）；"
        f"当前 {new.era_score}（新黄金线 {new.era_golden_threshold}）。\n"
        "    下次 end_turn 前，请用 get_dedications 核实时代类型，参考 get_diary 写短战报："
        "局势、关键选择及理由、当时预期与实际结果、下一阶段的预测。"
        "没记录的预期别补编，可附已有截图或存档名。\n"
        f"    保存到 {target}（按需建目录，重名另存），并在聊天中贴出全文。"
        "若无法保存，仍贴全文并说明未保存。"
    )


def merge_agent_reflections(
    path: Path, turn: int, new_reflections: dict
) -> dict | None:
    """Merge new reflections into the most recent agent row for this turn.

    Finds the last is_agent=True row matching the given turn, appends each
    non-empty reflection field with ' | ' separator, and rewrites the file.
    Returns the merged row dict if successful, None otherwise.
    """
    if not path.exists():
        return None
    lines = path.read_text().strip().splitlines()
    target_idx = None
    for i in range(len(lines) - 1, -1, -1):
        try:
            row = json.loads(lines[i])
            if row.get("is_agent") and row.get("turn") == turn:
                target_idx = i
                break
        except json.JSONDecodeError:
            continue
    if target_idx is None:
        return None

    row = json.loads(lines[target_idx])
    existing = row.get("reflections") or {}
    for field in _REFLECTION_FIELDS:
        new_val = new_reflections.get(field, "").strip()
        old_val = existing.get(field, "").strip()
        if new_val and new_val != old_val:
            existing[field] = f"{old_val} | {new_val}" if old_val else new_val
    row["reflections"] = existing
    lines[target_idx] = json.dumps(row, separators=(",", ":"))

    with open(path, "w") as f:
        f.write("\n".join(lines) + "\n")
    return row


def read_diary_entries(path: Path) -> list[dict]:
    if not path.exists():
        return []
    entries = []
    for line in path.read_text().strip().splitlines():
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return entries


def format_diary_entry(e: dict) -> str:
    # New flat format (v2) — detected by "v" key
    if "v" in e:
        return _format_flat_entry(e)
    # Legacy nested format
    return _format_legacy_entry(e)


def _format_flat_entry(e: dict) -> str:
    """Format a v2 flat-key diary entry (one row per player, is_agent=True)."""
    t = e.get("turn", "?")
    r = e.get("reflections") or {}
    header = f"=== Turn {t} ==="
    score_line = (
        f"  Score: {e.get('score', '?')} | Cities: {e.get('cities', '?')} | "
        f"Pop: {e.get('pop', '?')} | "
        f"Sci: {e.get('science', '?')} | Cul: {e.get('culture', '?')} | "
        f"Gold: {e.get('gold', '?')} ({e.get('gold_per_turn', '?')}/t) | "
        f"Faith: {e.get('faith', '?')} | Favor: {e.get('favor', '?')} | "
        f"Explored: {e.get('exploration_pct', '?')}% | "
        f"Era: {e.get('era', '?')} ({e.get('era_score', '?')})"
    )
    stk = e.get("stockpiles")
    stk_line = ""
    if stk:
        parts = [f"{k}: {v}" for k, v in stk.items()]
        stk_line = "\n  Resources: " + ", ".join(parts)
    ref_lines = "\n".join(f"  {k}: {v}" for k, v in r.items())
    return f"{header}\n{score_line}{stk_line}\n{ref_lines}"


def _format_legacy_entry(e: dict) -> str:
    """Format a legacy nested-format diary entry."""
    t = e.get("turn", "?")
    s = e.get("score") or {}
    r = e.get("reflections") or {}
    header = f"=== Turn {t} ==="
    pop_str = f" Pop: {s['population']} |" if "population" in s else ""
    score_line = (
        f"  Score: {s.get('total', '?')} | Cities: {s.get('cities', '?')} |{pop_str} "
        f"Sci: {s.get('science', '?')} | Cul: {s.get('culture', '?')} | "
        f"Gold: {s.get('gold', '?')} ({s.get('gold_per_turn', '?')}/t) | "
        f"Faith: {s.get('faith', '?')} | Favor: {s.get('favor', '?')} | "
        f"Explored: {s.get('exploration_pct', '?')}% | "
        f"Era: {s.get('era', '?')} ({s.get('era_score', '?')})"
    )
    stk = s.get("stockpiles")
    stk_line = ""
    if stk:
        parts = []
        for name, v in stk.items():
            net = v.get("per_turn", 0) - v.get("demand", 0)
            parts.append(f"{name}: {v['amount']} ({net:+d}/t)")
        stk_line = "\n  Resources: " + ", ".join(parts)
    ref_lines = "\n".join(f"  {k}: {v}" for k, v in r.items())
    return f"{header}\n{score_line}{stk_line}\n{ref_lines}"
