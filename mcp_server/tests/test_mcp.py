import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[2]


async def test_real_stdio_initialization_and_tools(connection_config, tmp_path):
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "mcp_server/src")
    env["KSP_BRIDGE_CONFIG"] = str(connection_config)
    params = StdioServerParameters(command=sys.executable, args=["-m", "ksp_assistant.server"], env=env)
    async with stdio_client(params) as streams:
        async with ClientSession(*streams) as session:
            await session.initialize()
            tools = await session.list_tools()
            assert len(tools.tools) == 22
            assert all(t.annotations.readOnlyHint for t in tools.tools if t.name not in {"start_flight_recording", "stop_flight_recording"})
            status = await session.call_tool("get_connection_status", {})
            assert not status.isError
            assert status.structuredContent["connected"] is True
            craft = await session.call_tool("get_editor_craft", {})
            assert craft.structuredContent["data"]["wet_mass_kg"] == 1000
            compare = await session.call_tool("compare_craft_variants", {"variants": [{"wet_mass_kg": 1000, "dry_mass_kg": 200, "isp_s": 250}]})
            assert compare.structuredContent["variants"][0]["ideal_delta_v_m_s"] > 3900
