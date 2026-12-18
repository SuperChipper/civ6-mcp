"""Exercise the actual snapshot, turn-diff and report paths without a game."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from civ_mcp import autosave, diary, lua as lq
from civ_mcp.game_state import GameState


def overview(turn, era):
    lines = [
        f"{turn}|0|Scotland|Robert|200|27|70.3|64.2|12|Printing|Guilds|7|9|124|5|2|36"
    ]
    if era:
        lines.append(f"ERA|{era}")
    return lines


def test_era_report_in_end_turn(monkeypatch, tmp_path):
    turn = 82
    blocked = True

    async def read(code):
        if "TURN_STATE|" in code:
            return [f"TURN_STATE|{turn}|0|0"]
        if "GetCurrentGameTurn" in code:
            return [str(turn)]
        return []

    async def write(code):
        nonlocal turn, blocked
        if code == lq.build_end_turn_blocking_query() and blocked:
            blocked = False
            return ["BLOCKING|ENDTURN_BLOCKING_RESEARCH|Choose research"]
        if code == lq.build_end_turn():
            turn += 1
        if code == lq.build_overview_query():
            era = "中世纪|51|48|59" if turn == 82 else "文艺复兴|51|63|76"
            return overview(turn, era)
        return []

    monkeypatch.setattr(autosave, "saves_work_on_this_platform", lambda: False)
    monkeypatch.setattr(diary, "DIARY_DIR", tmp_path)
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    gs = GameState(SimpleNamespace(execute_read=read, execute_write=write))
    gs._game_identity = ("scotland", 123)
    gs.check_game_over = AsyncMock(return_value=None)
    gs.get_diplomacy_sessions = AsyncMock(return_value=[])
    gs.get_pending_deals = AsyncMock(return_value=[])
    gs.dismiss_popup = AsyncMock(return_value="No popups")
    gs.get_world_congress = AsyncMock(
        return_value=SimpleNamespace(turns_until_next=7, is_in_session=False)
    )

    blocker = asyncio.run(gs.end_turn())
    assert "Choose research" in blocker and "时代战报" not in blocker
    report = asyncio.run(gs.end_turn())
    assert report.startswith("Turn 82 -> 83 | Score: 124")
    assert report.count("[时代战报]") == 1
    assert "中世纪 → 文艺复兴" in report
    assert "换代前 T82 时代分 51（黄金线 59）" in report
    assert "当前 51（新黄金线 76）" in report
    assert "70.3" in report and "64.2" in report
    path = tmp_path / "reports" / "scotland_123" / "T0083.md"
    assert str(path) in report and not path.exists()
    assert "保存" in report and "聊天" in report and "全文" in report
    assert "预期" in report and "get_dedications" in report
    following = asyncio.run(gs.end_turn())
    assert following.startswith("Turn 83 -> 84") and "时代战报" not in following


@pytest.mark.parametrize(
    "era_before,era_after,turn",
    [
        ("古典|10|8|15", "古典|16|8|15", 43),  # score crossed; world era didn't
        (None, "中世纪|16|20|30", 43),
        ("古典|10|8|15", None, 43),
        ("Unknown|10|8|15", "中世纪|16|20|30", 43),
        ("古典|10|8|15", "中世纪|16|20|30", 42),
        ("古典|10|8|15", "远古|1|8|15", 12),
    ],
)
def test_no_spurious_era_report(era_before, era_after, turn):
    conn = SimpleNamespace(
        execute_read=AsyncMock(return_value=[]), execute_write=AsyncMock(return_value=[])
    )
    gs = GameState(conn)

    def snapshot(t, era):
        ov = lq.parse_overview_response(overview(t, era))
        return asyncio.run(gs._take_snapshot(ov))

    events = gs._diff_snapshots(snapshot(42, era_before), snapshot(turn, era_after))
    assert not any("时代战报" in e.message for e in events)


def test_different_game_does_not_trigger_report():
    gs = GameState(AsyncMock())
    gs.conn.execute_read.return_value = []
    gs.conn.execute_write.return_value = []
    gs._game_identity = ("scotland", 123)
    old = lq.parse_overview_response(overview(42, "古典|10|8|15"))
    before = asyncio.run(gs._take_snapshot(old))
    gs._game_identity = ("scotland", 456)
    new = lq.parse_overview_response(overview(43, "中世纪|16|20|30"))
    after = asyncio.run(gs._take_snapshot(new))
    assert not gs._diff_snapshots(before, after)
