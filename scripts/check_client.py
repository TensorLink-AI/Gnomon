"""Exercise a real MCP client against a temporary shop. No model calls."""

import asyncio
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def check(shop):
    def run(action, *options):
        p = subprocess.run(
            [sys.executable, "-m", "gnomon", action, str(shop), *options],
            capture_output=True,
            text=True,
            check=False,
        )
        assert p.returncode == (1 if action == "refresh" else 0), p.stderr
        return json.loads(p.stdout)

    run("demo")
    cfg = run("config", *sys.argv[1:])["mcpServers"]["gnomon-business"]
    async with (
        stdio_client(StdioServerParameters(**cfg)) as streams,
        ClientSession(*streams) as client,
    ):
        init = await client.initialize()
        tools = await client.list_tools()
        assert len(tools.tools) == 4

        async def get(tool, **args):
            reply = await client.call_tool("gnomon_" + tool, args)
            assert not reply.isError
            return reply.structuredContent

        receipt = (await get("metrics"))["receipt"]
        params = {"metric": "revenue", "expected_receipt": receipt}
        assert (await get("investigate", **params))["comparison"]["change_pct"] == -12
        assert (await get("outlook", **params))["folds"] == 4
        assert (await get("check_change", percent=-12, **params))[
            "verdict"
        ] == "verified"
        cfgfile = shop / "business.toml"
        cfgfile.write_text(cfgfile.read_text().replace("true", "false"))
        run("refresh")
        assert (await get("check_change", percent=-12, **params))[
            "reason"
        ] == "revision_conflict"
        params["expected_receipt"] = (await get("metrics"))["receipt"]
        assert (await get("investigate", **params))["contributions"] == {}
        print(
            init.serverInfo,
            init.protocolVersion,
            "discovery, four tools and revision pin passed",
        )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        asyncio.run(check(Path(tmp) / "shop"))
