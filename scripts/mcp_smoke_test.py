"""MCP stdio 冒烟测试。

启动真实的 `diarag mcp` 子进程（临时数据目录 + hash 嵌入，不碰真实数据），
依次验证：initialize / list_tools / import_history / recall（未命中→检索）/
save_qa / recall（命中）/ stats。

用法：
    .venv/Scripts/python.exe scripts/mcp_smoke_test.py
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from pathlib import Path

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "samples" / "sample_chatgpt_export.zip"


def _payload(result) -> dict:  # noqa: ANN001
    structured = getattr(result, "structuredContent", None)
    if structured:
        return structured
    for block in result.content:
        text = getattr(block, "text", None)
        if text:
            try:
                return json.loads(text)
            except ValueError:
                return {"text": text}
    return {}


async def main() -> None:
    if not SAMPLE.exists():
        raise SystemExit(f"缺少示例文件: {SAMPLE}")

    with tempfile.TemporaryDirectory() as tmp:
        env = {
            "DIARAG_DATA_DIR": tmp,
            "DIARAG_EMBED_PROVIDER": "hash",
            "DIARAG_EMBED_MODEL": "hash",
            "DIARAG_USER_ID": "local",
            "PYTHONIOENCODING": "utf-8",
            "PYTHONPATH": str(ROOT / "src"),
        }
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "diarag.cli", "mcp"],
            env=env,
            cwd=str(ROOT),
        )
        log_path = Path(tmp) / "mcp-server.log"
        with log_path.open("w", encoding="utf-8") as errlog:
            async with stdio_client(params, errlog=errlog) as (read, write):
                async with ClientSession(read, write) as session:
                    init = await session.initialize()
                    info = init.server_info
                    print(f"server: {info.name} {info.version}")

                    tools = await session.list_tools()
                    print("tools:", ", ".join(tool.name for tool in tools.tools))

                    imported = _payload(
                        await session.call_tool(
                            "import_history", {"path": str(SAMPLE)}
                        )
                    )
                    print("import:", imported.get("report"))

                    found = _payload(
                        await session.call_tool(
                            "recall", {"question": "uvicorn", "limit": 3}
                        )
                    )
                    print(
                        "recall (miss→search):",
                        found.get("decision"),
                        "hits:",
                        len(found.get("hits") or []),
                    )

                    saved = _payload(
                        await session.call_tool(
                            "save_qa",
                            {
                                "question": "MCP 冒烟测试的问题？",
                                "answer": "MCP 冒烟测试的回答：通过 stdio 调用 save_qa 写回。",
                            },
                        )
                    )
                    print("save_qa:", saved)

                    lookup = _payload(
                        await session.call_tool(
                            "recall",
                            {"question": "MCP 冒烟测试的问题？"},
                        )
                    )
                    print(
                        "recall (hit):",
                        lookup.get("decision"),
                        lookup.get("similarity"),
                        lookup.get("status"),
                    )

                    stats = _payload(await session.call_tool("stats", {}))
                    print("stats:", stats.get("counts"))

        if log_path.exists():
            log = log_path.read_text(encoding="utf-8", errors="replace").strip()
            if log:
                print("\n--- server stderr ---")
                print(log[-1500:])


if __name__ == "__main__":
    asyncio.run(main())
