"""Tests for HANG recovery and post-load civ verification.

Tests the autosave cleanup logic and GameState hang guard field.
"""

import os
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from lupa import lua51

from civ_mcp import end_turn as end_turn_mod
from civ_mcp import game_launcher, game_lifecycle, server
from civ_mcp.game_lifecycle import cleanup_old_autosaves
from civ_mcp.settings import (
    AUTO_RECOVER_ENV,
    END_TURN_STALL_TIMEOUT_ENV,
    auto_recover_enabled,
    auto_recover_mode,
    end_turn_stall_timeout,
)


# ---------------------------------------------------------------------------
# cleanup_old_autosaves
# ---------------------------------------------------------------------------


class TestCleanupAutosaves:
    """Rotation across every 0_MCP_* save in the directory — the behaviour
    with CIV_MCP_PRUNE_OLD_SAVES=1. The default (own saves only) is covered
    in test_save_cleanup.py."""

    @pytest.fixture(autouse=True)
    def _prune_all(self, monkeypatch):
        monkeypatch.setenv("CIV_MCP_PRUNE_OLD_SAVES", "1")

    def test_keeps_n_most_recent(self, tmp_path, monkeypatch):
        """With 12 saves and keep=8, the 4 oldest are deleted."""
        monkeypatch.setattr("civ_mcp.game_launcher.SINGLE_SAVE_DIR", str(tmp_path))
        # Create 12 fake saves with staggered mtimes
        for i in range(12):
            p = tmp_path / f"0_MCP_{i:04d}.Civ6Save"
            p.write_text("x")
            os.utime(p, (1000 + i, 1000 + i))

        cleanup_old_autosaves(keep=8)

        remaining = sorted(p.name for p in tmp_path.glob("0_MCP_*.Civ6Save"))
        assert len(remaining) == 8
        # The 8 newest (highest mtime) should survive
        expected = sorted(f"0_MCP_{i:04d}.Civ6Save" for i in range(4, 12))
        assert remaining == expected

    def test_no_delete_when_under_limit(self, tmp_path, monkeypatch):
        monkeypatch.setattr("civ_mcp.game_launcher.SINGLE_SAVE_DIR", str(tmp_path))
        for i in range(5):
            (tmp_path / f"0_MCP_{i:04d}.Civ6Save").write_text("x")

        cleanup_old_autosaves(keep=8)
        assert len(list(tmp_path.glob("0_MCP_*.Civ6Save"))) == 5

    def test_exactly_at_limit(self, tmp_path, monkeypatch):
        monkeypatch.setattr("civ_mcp.game_launcher.SINGLE_SAVE_DIR", str(tmp_path))
        for i in range(8):
            (tmp_path / f"0_MCP_{i:04d}.Civ6Save").write_text("x")

        cleanup_old_autosaves(keep=8)
        assert len(list(tmp_path.glob("0_MCP_*.Civ6Save"))) == 8


# ---------------------------------------------------------------------------
# GameState._hang_retry_active guard
# ---------------------------------------------------------------------------


class TestHangRetryGuard:
    def test_initial_state(self):
        """GameState starts with _hang_retry_active = False."""
        from unittest.mock import MagicMock

        from civ_mcp.game_state import GameState

        conn = MagicMock()
        gs = GameState(conn)
        assert gs._hang_retry_active is False


# ---------------------------------------------------------------------------
# Turn-state Lua query & settings
# ---------------------------------------------------------------------------


class TestTurnStateAndSettings:
    def test_lua_turn_state_query_emits_only_slots(self):
        lua = lua51.LuaRuntime()
        lua.execute(
            """
            log = {}
            print = function(s) table.insert(log, s) end
            Game = {
                GetLocalPlayer = function() return 0 end,
                GetCurrentGameTurn = function() return 60 end,
            }
            Players = {
                [0] = { IsAlive = function() return true end, IsTurnActive = function() return false end },
                [1] = { IsAlive = function() return true end, IsTurnActive = function() return true end },
                [2] = { IsAlive = function() return false end, IsTurnActive = function() return true end },
            }
            """
        )
        lua.execute(end_turn_mod._build_turn_state_query())
        lines = list(lua.globals().log.values())
        assert lines[-1] == "---END---"
        turn, local_p, active = end_turn_mod._parse_turn_state(lines)
        assert (turn, local_p, active) == (60, 0, (1,))

    def test_auto_recover_modes_and_stall_timeout(self):
        assert auto_recover_mode({}) == "off"
        assert auto_recover_mode({AUTO_RECOVER_ENV: "0"}) == "off"
        assert auto_recover_mode({AUTO_RECOVER_ENV: "lua"}) == "lua"
        assert auto_recover_mode({AUTO_RECOVER_ENV: "soft"}) == "lua"
        assert auto_recover_mode({AUTO_RECOVER_ENV: "reload"}) == "lua"
        assert auto_recover_mode({AUTO_RECOVER_ENV: "1"}) == "restart"
        assert auto_recover_enabled({AUTO_RECOVER_ENV: "lua"}) is True

        assert end_turn_stall_timeout({}) == 90.0
        assert end_turn_stall_timeout({END_TURN_STALL_TIMEOUT_ENV: "45"}) == 45.0
        assert end_turn_stall_timeout({END_TURN_STALL_TIMEOUT_ENV: "0"}) == 0.0
        assert end_turn_stall_timeout({END_TURN_STALL_TIMEOUT_ENV: "bad"}) == 90.0
        assert end_turn_stall_timeout({END_TURN_STALL_TIMEOUT_ENV: "-5"}) == 90.0


# ---------------------------------------------------------------------------
# End-turn stall detection & mid-AI-turn re-entry guard
# ---------------------------------------------------------------------------


def _make_fake_gs(read_replies):
    replies = list(read_replies)
    conn = MagicMock()

    async def fake_read(lua, *args, **kwargs):
        if "TURN_STATE|" in lua:
            return [replies.pop(0)] if len(replies) > 1 else [replies[0]]
        if "GetCurrentGameTurn" in lua:
            return ["60"]
        return []

    conn.execute_read = AsyncMock(side_effect=fake_read)
    conn.execute_write = AsyncMock(return_value=["NONE"])

    gs = MagicMock()
    gs.conn = conn
    gs._run_aborted = False
    gs._pending_end_turn = False
    gs._pending_end_turn_from = None
    gs._last_snapshot = None
    gs._last_game_over = None
    gs._high_water_turn = 60
    gs.check_game_over = AsyncMock(return_value=None)
    gs.get_diplomacy_sessions = AsyncMock(return_value=[])
    gs.get_pending_deals = AsyncMock(return_value=[])
    gs.dismiss_popup = AsyncMock(return_value="No popups to dismiss")
    gs.get_world_congress = AsyncMock(
        return_value=SimpleNamespace(turns_until_next=10, is_in_session=False, resolutions=[], favor=0)
    )
    gs._take_snapshot = AsyncMock(return_value=SimpleNamespace(turn=60))
    return gs


class TestEndTurnStallDetection:
    def test_reentry_during_ai_turn_skips_ingame_and_cuts_off_on_stall(
        self, monkeypatch
    ):
        slept: list[float] = []

        async def fake_sleep(dt):
            slept.append(dt)

        monkeypatch.setattr(asyncio, "sleep", fake_sleep)
        monkeypatch.setenv(END_TURN_STALL_TIMEOUT_ENV, "30")
        monkeypatch.setattr("civ_mcp.autosave._IS_LINUX", False)

        # Local slot 0 inactive, AI slot 1 frozen on T60 throughout
        gs = _make_fake_gs(["TURN_STATE|60|0|1"])
        result = asyncio.run(end_turn_mod.execute_end_turn(gs))

        assert result.startswith("HANG:60:0_MCP_0060|")
        assert "(AI slot 1 unchanged for 30s)" in result
        # Mid-AI-turn re-entry must NOT send duplicate ACTION_ENDTURN or pre-turn dismiss
        gs.dismiss_popup.assert_awaited_once()  # only the single Phase 3 post-timeout check
        action_writes = [
            call.args[0]
            for call in gs.conn.execute_write.call_args_list
            if "ACTION_ENDTURN" in call.args[0]
        ]
        assert action_writes == []
        # Stopped way earlier than the 550s full timeout
        assert sum(slept) < 60.0

    def test_rotating_ai_slots_reset_stall_timer_and_advance(self, monkeypatch):
        async def no_sleep(_):
            return None

        monkeypatch.setattr(asyncio, "sleep", no_sleep)
        monkeypatch.setenv(END_TURN_STALL_TIMEOUT_ENV, "20")

        # Slot rotates 1 -> 2 -> 3 before T61 finishes, never stalling >= 20s on one slot
        gs = _make_fake_gs(
            [
                "TURN_STATE|60|0|0",  # entry: local turn active
                "TURN_STATE|60|0|1",  # +2s
                "TURN_STATE|60|0|1",  # +4s
                "TURN_STATE|60|0|2",  # +3s (reset!)
                "TURN_STATE|60|0|2",  # +3s
                "TURN_STATE|60|0|3",  # +5s (reset!)
                "TURN_STATE|60|0|3",  # +5s
                "TURN_STATE|61|0|0",  # turn advanced!
            ]
        )
        # Stub post-turn narration path after advancement
        gs._take_snapshot = AsyncMock(
            side_effect=[
                SimpleNamespace(turn=60, cities={}, stockpiles={}),
                SimpleNamespace(turn=61, cities={}, stockpiles={}),
            ]
        )
        gs._diff_snapshots = MagicMock(return_value=[])
        gs._build_turn_report = lambda tb, ta, *a, **k: f"Turn {tb} -> {ta}"
        monkeypatch.setattr(
            end_turn_mod, "_check_victory_proximity", AsyncMock(return_value=[])
        )
        monkeypatch.setattr(
            end_turn_mod, "_check_save_scumming", lambda *a, **k: ([], False)
        )
        monkeypatch.setattr(
            end_turn_mod, "save_game", AsyncMock(return_value="OK")
        )
        monkeypatch.setattr(end_turn_mod, "cleanup_old_autosaves", lambda *a, **k: None)
        gs.get_game_overview = AsyncMock(return_value="Turn 61 overview")
        gs._load_history = []
        gs._game_identity = None

        result = asyncio.run(end_turn_mod.execute_end_turn(gs))
        assert result == "Turn 60 -> 61"
        assert not result.startswith("HANG:")

    def test_local_player_still_active_breaks_early_for_blocker_check(
        self, monkeypatch
    ):
        slept: list[float] = []

        async def fake_sleep(dt):
            slept.append(dt)

        monkeypatch.setattr(asyncio, "sleep", fake_sleep)
        monkeypatch.setenv(END_TURN_STALL_TIMEOUT_ENV, "90")

        # Local player stays active on T60 (ACTION_ENDTURN didn't advance)
        gs = _make_fake_gs(["TURN_STATE|60|0|0"])
        # Simulate blocker surfacing on Phase 3 check
        def write_side_effect(lua, *a, **k):
            if "EndTurnBlockingTypes" in lua and sum(slept) >= 15.0:
                return ["BLOCKING|ENDTURN_BLOCKING_UNITS|Unit needs orders"]
            return ["NONE"]

        gs.conn.execute_write = AsyncMock(side_effect=write_side_effect)
        result = asyncio.run(end_turn_mod.execute_end_turn(gs))
        assert "End turn blocked (turn 60)" in result
        assert sum(slept) < 40.0


# ---------------------------------------------------------------------------
# Two-tier Lua-first auto-recovery (CIV_MCP_AUTO_RECOVER=lua)
# ---------------------------------------------------------------------------


class TestLuaFirstAutoRecover:
    REFLECTIONS = dict.fromkeys(
        ["tactical", "strategic", "tooling", "planning", "hypothesis"], "x"
    )
    HANG = (
        "HANG:60:0_MCP_0060|End turn requested (turn is still 60). "
        "AI turn processing appears stuck (AI slot 1 unchanged for 90s)."
    )

    def _make_ctx(self, monkeypatch, tmp_path):
        auto = tmp_path / "auto"
        auto.mkdir()
        monkeypatch.setattr(game_launcher, "SAVE_DIR", str(auto))
        monkeypatch.setattr(game_launcher, "SINGLE_SAVE_DIR", str(tmp_path))
        monkeypatch.setattr("civ_mcp.autosave._IS_LINUX", False)
        monkeypatch.setattr(server.heartbeat, "write", lambda *a, **k: None)
        monkeypatch.setenv(AUTO_RECOVER_ENV, "lua")

        async def no_sleep(_):
            return None

        monkeypatch.setattr(asyncio, "sleep", no_sleep)
        (tmp_path / "0_MCP_0060.Civ6Save").touch()

        conn = SimpleNamespace(gamecore_index=1, reconnect=AsyncMock())
        game = MagicMock()
        game.conn = conn
        game._hang_retry_active = False
        game._end_turn_blocked = False
        game._pending_end_turn = True
        game._pending_end_turn_from = 60
        game._game_identity = None
        game._last_game_over = None
        game.check_game_over = AsyncMock(return_value=None)
        game.end_turn = AsyncMock(return_value=self.HANG)
        logger = MagicMock()
        logger._turn = 60
        logger.log_error = AsyncMock()
        logger.log_tool_call = AsyncMock()
        spatial = MagicMock()
        spatial.record = AsyncMock()
        app = SimpleNamespace(
            game=game,
            logger=logger,
            spatial=spatial,
            camera=MagicMock(),
            watchdog=MagicMock(),
            map_capture=MagicMock(),
        )
        ctx = SimpleNamespace(request_context=SimpleNamespace(lifespan_context=app))
        return ctx, game, conn

    def test_lua_mode_uses_fast_reload_without_restart(self, monkeypatch, tmp_path):
        ctx, game, conn = self._make_ctx(monkeypatch, tmp_path)
        restart_mock = AsyncMock(return_value="restarted")
        lua_mock = AsyncMock(return_value=True)
        monkeypatch.setattr(game_launcher, "restart_and_load", restart_mock)
        monkeypatch.setattr(game_lifecycle, "try_lua_hang_reload", lua_mock)

        result = asyncio.run(server.end_turn(ctx, **self.REFLECTIONS))
        assert "AUTO-RECOVERED from AI turn hang at T60 via lua_reload" in result
        assert "0_MCP_0060" in result
        lua_mock.assert_awaited_once_with(conn, "0_MCP_0060")
        restart_mock.assert_not_awaited()
        conn.reconnect.assert_awaited()
        assert game._pending_end_turn is False
        assert game.end_turn.await_count == 1  # does NOT auto-skip T60 actions

    def test_lua_mode_falls_back_to_restart_when_lua_fails(
        self, monkeypatch, tmp_path
    ):
        ctx, game, conn = self._make_ctx(monkeypatch, tmp_path)
        restart_mock = AsyncMock(return_value="restarted")
        lua_mock = AsyncMock(return_value=False)
        monkeypatch.setattr(game_launcher, "restart_and_load", restart_mock)
        monkeypatch.setattr(game_lifecycle, "try_lua_hang_reload", lua_mock)

        result = asyncio.run(server.end_turn(ctx, **self.REFLECTIONS))
        assert "AUTO-RECOVERED from AI turn hang at T60 via restart_and_load" in result
        lua_mock.assert_awaited_once_with(conn, "0_MCP_0060")
        restart_mock.assert_awaited_once_with("0_MCP_0060")
        assert game._pending_end_turn is False

    def test_hang_help_includes_slot_and_fast_load_hint(self):
        msg = server._hang_help(self.HANG, True)
        assert "(AI slot 1 unchanged for 90s)" in msg
        assert 'load_game_save("0_MCP_0060")' in msg
        assert 'restart_and_load("0_MCP_0060")' in msg

    def test_try_lua_hang_reload_verifies_session_exit(self, monkeypatch):
        from test_load_game_save import FakeConn

        async def no_sleep(_):
            return None

        monkeypatch.setattr(asyncio, "sleep", no_sleep)
        monkeypatch.delenv("CIV_MCP_LINUX_SKIP_LUA_LOAD", raising=False)

        # Found + old session marker cleared => True
        conn_ok = FakeConn(query="FOUND", marker=["MARKER|FOUND", "MARKER|nil"])
        assert asyncio.run(game_lifecycle.try_lua_hang_reload(conn_ok, "0_MCP_0060", polls=3)) is True

        # Found + old session stayed alive => False (caller should fall back to restart)
        conn_stuck = FakeConn(query="FOUND", marker=["MARKER|FOUND", "MARKER|FOUND", "MARKER|FOUND"])
        assert asyncio.run(game_lifecycle.try_lua_hang_reload(conn_stuck, "0_MCP_0060", polls=3)) is False

        # Save not found => False
        conn_missing = FakeConn(query="NOT_FOUND")
        assert asyncio.run(game_lifecycle.try_lua_hang_reload(conn_missing, "0_MCP_0060", polls=3)) is False
