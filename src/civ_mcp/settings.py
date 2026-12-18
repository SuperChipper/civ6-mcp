"""Environment-variable switches shared across the server.

Anything that deletes files, kills processes or opens a network listener
is opt-in. The benchmark harness sets the opt-ins it needs
in ``evals/civbench.py``; an interactive user gets the conservative default.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Literal

_FALSE_VALUES = frozenset({"", "0", "false", "no", "off"})
_LUA_RECOVER_VALUES = frozenset({"lua", "soft", "reload"})


def env_flag(name: str, environ: Mapping[str, str] | None = None) -> bool:
    """True when ``name`` is set to anything other than ''/0/false/no/off."""
    env = os.environ if environ is None else environ
    return env.get(name, "").strip().lower() not in _FALSE_VALUES


AUTO_RECOVER_ENV = "CIV_MCP_AUTO_RECOVER"
END_TURN_STALL_TIMEOUT_ENV = "CIV_MCP_END_TURN_STALL_TIMEOUT"
DEFAULT_END_TURN_STALL_TIMEOUT = 90.0


def auto_recover_mode(
    environ: Mapping[str, str] | None = None,
) -> Literal["off", "lua", "restart"]:
    """Auto-recovery mode for AI turn hangs and repeated connection failures.

    - ``off`` (default): never kill, relaunch, or load a save automatically.
    - ``lua`` (``lua`` / ``soft`` / ``reload``): try a fast in-game Lua reload
      of the current-turn autosave first (~10s, no restart), falling back to
      ``restart_and_load`` if the session stays stuck, and return control at
      start-of-turn so the caller can replay that turn's actions.
    - ``restart`` (``1`` / ``true`` / ``restart``): legacy full restart-and-retry
      recovery used by unattended benchmark runs.
    """
    env = os.environ if environ is None else environ
    raw = env.get(AUTO_RECOVER_ENV, "").strip().lower()
    if raw in _FALSE_VALUES:
        return "off"
    if raw in _LUA_RECOVER_VALUES:
        return "lua"
    return "restart"


def auto_recover_enabled(environ: Mapping[str, str] | None = None) -> bool:
    """Whether the server may kill and relaunch the game without being asked.

    Covers the two automatic recovery paths: repeated connection failures in
    any tool, and an AI-turn hang in end_turn. Off by default — both force-
    kill the game process and load a save over whatever was on screen. The
    explicit kill_game / restart_and_load tools are not affected.
    """
    return auto_recover_mode(environ) != "off"


def end_turn_stall_timeout(environ: Mapping[str, str] | None = None) -> float:
    """Seconds an unchanged AI turn slot may stall before triggering Phase 3 checks.

    Defaults to 90s so deadlocked AI turns surface well inside typical MCP
    client timeouts while active multi-AI turns still get the full ~9 min window.
    Set ``CIV_MCP_END_TURN_STALL_TIMEOUT=0`` to disable early stall cutoff.
    """
    env = os.environ if environ is None else environ
    raw = env.get(END_TURN_STALL_TIMEOUT_ENV, "").strip()
    if not raw:
        return DEFAULT_END_TURN_STALL_TIMEOUT
    try:
        val = float(raw)
    except ValueError:
        return DEFAULT_END_TURN_STALL_TIMEOUT
    return val if val >= 0 else DEFAULT_END_TURN_STALL_TIMEOUT


PRUNE_OLD_SAVES_ENV = "CIV_MCP_PRUNE_OLD_SAVES"


def prune_old_saves_enabled(environ: Mapping[str, str] | None = None) -> bool:
    """Whether 0_MCP_* saves this process did not write may be deleted.

    Off by default: per-turn cleanup then only rotates the saves written by
    the running server, and auto-boot leaves existing saves alone. On, the
    per-turn cleanup keeps the newest eight 0_MCP_* saves from any run and
    auto-boot deletes them all before loading its scenario.
    """
    return env_flag(PRUNE_OLD_SAVES_ENV, environ)
