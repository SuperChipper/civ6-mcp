"""One-shot visual MCP client. The normal MCP client can consume ImageContent directly."""

import argparse
import asyncio
import base64
import json
import sys
from pathlib import Path

from mcp import Client, StdioServerParameters


def unpack(reply):
    text, png = [], None
    for part in reply.content:
        if part.type == "text":
            text.append(part.text)
        elif part.type == "image" and part.mime_type == "image/png":
            png = base64.b64decode(part.data, validate=True)
    return "\n".join(text), png


async def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("tool", choices=["get_game_view", "search_settle_sites"])
    p.add_argument("args", nargs="?", type=json.loads, default={})
    p.add_argument("--out", required=True, type=Path, help="New local .png path")
    args = p.parse_args()
    if args.out.suffix.lower() != ".png" or args.out.exists():
        p.error("Choose a new .png path, not an existing file")
    start = StdioServerParameters(
        command=sys.executable,
        args=["-c", "from civ_mcp.server import main; main()"],
        env={"PYTHONUTF8": "1"},
    )
    async with Client(start, mode="legacy") as client:
        text, png = unpack(await client.call_tool(args.tool, args.args))
    print(text)
    if png is None:
        raise SystemExit("No image returned. No file created.")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("xb") as f:
        f.write(png)
    print("Image:", args.out.resolve())


if __name__ == "__main__":
    asyncio.run(main())
