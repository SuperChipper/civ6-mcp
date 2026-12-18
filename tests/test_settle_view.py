"""Regression tests for player-view site selection and native MCP images."""

import asyncio
import base64
from dataclasses import replace
from io import BytesIO
from unittest.mock import AsyncMock, Mock

import pytest
from lupa import lua51
from mcp import Client
from mcp.server.mcpserver import MCPServer
from PIL import Image

from civ_mcp import server, settle_view
from civ_mcp.lua.settle_scan import build_site_scan
from civ_mcp.settlement import (
    Site,
    Tile,
    distance,
    in_sector,
    inventory,
    parse_scan,
    shortlist,
    validate,
)


def tile(x, y, **kwargs):
    return replace(
        Tile(x, y, "GRASS", "-", "land", "dry", False, "", "free", 2, 1), **kwargs
    )


def test_lua_uses_player_visibility_and_resource_gate():
    lua = lua51.LuaRuntime()
    # Unknown cells, foreign units and live fog occupancy are traps, not stubbed values.
    lua.execute("""
        log={};print=function(s) table.insert(log,s) end
        Game={GetLocalPlayer=function() return 0 end,GetCurrentGameTurn=function() return 32 end}
        Players={[0]={GetTechs=function() return {HasTech=function() return false end} end}}
        PlayersVisibility={[0]={IsRevealed=function(_,i) return i<4 end,
                              IsVisible=function(_,i) return i~=1 end}}
        GameInfo={Terrains={[0]={TerrainType='TERRAIN_GRASS'}},
            Features={[4]={FeatureType='FEATURE_PEAK',NaturalWonder=true}},
            Resources={[3]={ResourceType='RESOURCE_IRON',PrereqTech='IRON'},
                       [4]={ResourceType='RESOURCE_SALT',ResourceClassType='RESOURCECLASS_LUXURY'}},
            Technologies={IRON={Index=0}}}
        Map={GetGridSize=function() return 8,1 end,
             GetPlotDistance=function(a,b,x,y) return math.abs(x-a) end}
        function Map.GetPlot(x,y)
            assert(x<4,'unrevealed plot read')
            return {GetTerrainType=function() return 0 end,
                IsWater=function() return false end, IsMountain=function() return false end,
                IsImpassable=function() return false end, IsRiver=function() return false end,
                GetFeatureType=function() return x==3 and 4 or -1 end,
                IsFreshWater=function() return true end, IsCoastalLand=function() return false end,
                GetResourceType=function() return x==2 and 4 or 3 end,
                GetOwner=function() assert(x~=1);return -1 end,
                IsCity=function() return false end, GetDistrictType=function() return -1 end,
                GetYield=function(_,n) assert(x~=1);return 2-n end}
        end
    """)
    lua.execute(build_site_scan(0, 0, 5))
    lines = list(lua.globals().log.values())
    assert lines.pop() == "---END---"
    turn, width, ts = parse_scan(lines)
    assert (turn, width, len(ts)) == (32, 8, 4)
    assert ts[1].state == "fog" and ts[1].food is None
    assert ts[2].resource == "SALT+" and ts[3].kind == "wonder"
    assert "IRON" not in str(lines)
    with pytest.raises(ValueError, match="incomplete"):
        parse_scan(lines[:-1])
    lua.execute("log={}")
    lua.execute(build_site_scan(7, 0, 1))
    with pytest.raises(ValueError, match="revealed origin"):
        parse_scan(list(lua.globals().log.values()))


def test_hex_geometry_and_sector_wrap():
    for x, y in [(0, 0), (5, 3)]:
        assert (
            sum(
                distance((x, y), (i, j), 0) == 1
                for i in range(x - 1, x + 2)
                for j in range(y - 1, y + 2)
            )
            == 6
        )
    assert distance((0, 4), (63, 4), 64) == 1
    assert in_sector((0, 4), (63, 4), 64, "W")
    assert in_sector((19, 20), (24, 15), 64, "SE")
    assert not in_sector((19, 20), (24, 15), 64, "NW")
    assert distance((19, 20), (24, 15), 64) == 8


def test_sector_filter_before_shortlist_unknown_yield_not_zero():
    ts = [
        tile(7, 7, state="own_city"),
        tile(10, 7),
        tile(11, 7, water="fresh"),
        tile(12, 7, water="fresh", state="taken"),
        tile(13, 7, kind="blocked"),
        tile(14, 7, water="fresh", state="fog", food=None, production=None),
        tile(15, 7, kind="wonder"),
    ]
    ts.extend(
        tile(i, j, food=10, production=10) for i in range(4) for j in range(5, 10)
    )
    east = inventory(ts, (7, 7), 0, 8, "E", "fresh", True)
    assert [p.tile.pos for p in east] == [(11, 7), (14, 7)]
    assert east[0].food is None and east[1].nearby_wonders == 1
    assert len(inventory(ts, (7, 7), 0, 8, "E", "fresh", False)) == 1
    assert len(inventory(ts, (7, 7), 0, 8, "E", "any", True)) == 2
    assert not shortlist(east, ["food"], 1)
    assert shortlist(east, ["near"], 1)[0][0].tile.pos == (11, 7)


def test_each_goal_gets_a_pick_not_a_total_score():
    food = Site(tile(2, 0), 2, (), 8, 1, 4, 0, 0)
    iron = Site(tile(7, 3), 7, ("IRON*",), 2, 3, 6, 0, 0)
    picks = shortlist([food, iron], ["food", "resources"], 2)
    assert picks == [(iron, "resources"), (food, "food")]
    with pytest.raises(ValueError):
        validate(10, ["near", "near"], 2)
    with pytest.raises(ValueError):
        validate(13, ["food"], 1)
    with pytest.raises(ValueError):
        validate(8, ["food", "resources"], 1)


def test_images_roundtrip_through_mcp(monkeypatch):
    gs = Mock()
    gs.settlement_snapshot = AsyncMock(
        return_value=(22, 64, [tile(5, 5, state="own_city"), tile(10, 5)])
    )
    monkeypatch.setattr(server, "_get_game", lambda ctx: gs)

    async def local_log(ctx, name, params, fn):
        return await fn()

    monkeypatch.setattr(server, "_logged", local_log)
    monkeypatch.setattr(
        settle_view, "current_view", lambda: Image.new("RGB", (32, 17), "blue")
    )
    app = MCPServer("test")
    app.tool()(server.search_settle_sites)
    app.tool()(server.get_game_view)

    async def call():
        async with Client(app, mode="legacy") as cl:
            params = {
                "origin_x": 5,
                "origin_y": 5,
                "direction": "E",
                "priorities": ["near"],
            }
            out = await cl.call_tool("search_settle_sites", params)
            assert [x.type for x in out.content] == ["text", "image"]
            assert "#1 (10,5)" in out.content[0].text
            assert Image.open(BytesIO(base64.b64decode(out.content[1].data))).size == (
                1600,
                1120,
            )
            text = await cl.call_tool(
                "search_settle_sites", dict(params, with_map=False)
            )
            assert (
                len(text.content) == 1 and text.content[0].text == out.content[0].text
            )
            snap = await cl.call_tool("get_game_view", {})
            assert Image.open(BytesIO(base64.b64decode(snap.content[1].data))).size == (
                32,
                17,
            )

    asyncio.run(call())
