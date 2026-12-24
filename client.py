"""MCP client for the Employee Management server. Import it in your chatbot, or run it to try it out.

Run with the project's virtual environment (the one that has the `mcp` package):

    python client.py tools
    python client.py call get_employee_by_id "{\\"employee_id\\": 3}"
    python client.py resources
    python client.py read employees://salary-stats
    python client.py prompts
    python client.py prompt department_summary "{\\"department\\": \\"Sales\\"}"
    python client.py                      (interactive menu: type the same commands)

In code:

    async with EmployeeClient() as client:
        rows = await client.call_tool("get_employees_by_department", {"department": "Finance"})

server.py (next to this file) is started for you and stopped when the `async with` block ends.
Set EMPLOYEE_DB_PATH to use a different database.
"""

import asyncio
import json
import os
import shlex
import sys
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from pydantic import AnyUrl

SERVER_SCRIPT = Path(__file__).resolve().parent / "server.py"


class ToolError(RuntimeError):
    """The server rejected a tool call (bad input, unknown id, and so on)."""


class EmployeeClient:
    def __init__(self, allow_write: bool = False):
        self.allow_write = allow_write  # create/update are refused unless this is True
        self._stack = AsyncExitStack()
        self._session: ClientSession | None = None
        self._tools: dict[str, Any] = {}

    async def __aenter__(self) -> "EmployeeClient":
        params = StdioServerParameters(command=sys.executable, args=[str(SERVER_SCRIPT)], env=dict(os.environ))
        # The server's log lines are hidden; set CLIENT_LOG=1 to see them.
        log = sys.stderr
        if os.environ.get("CLIENT_LOG") != "1":
            log = self._stack.enter_context(open(os.devnull, "w", encoding="utf-8"))
        try:
            read, write = await self._stack.enter_async_context(stdio_client(params, errlog=log))
            self._session = await self._stack.enter_async_context(ClientSession(read, write))
            await self._session.initialize()
            self._tools = {t.name: t for t in (await self._session.list_tools()).tools}
        except BaseException:
            await self._stack.aclose()
            raise
        return self

    async def __aexit__(self, *exc) -> None:
        await self._stack.aclose()

    # ---- tools ----

    def _read_only(self, name: str) -> bool:
        hints = self._tools[name].annotations
        return bool(hints and hints.readOnlyHint)

    def tools_for_llm(self) -> list[dict]:
        """Tool definitions in the Claude API `tools` format. Write tools are left out unless allowed."""
        return [
            {"name": t.name, "description": t.description or "", "input_schema": t.inputSchema}
            for t in self._tools.values()
            if self.allow_write or self._read_only(t.name)
        ]

    async def call_tool(self, name: str, arguments: dict | None = None) -> Any:
        if name not in self._tools:
            raise ToolError(f"unknown tool: {name}")
        if not (self.allow_write or self._read_only(name)):
            raise ToolError(f"{name} changes data; create the client with allow_write=True to use it")
        result = await self._session.call_tool(name, arguments or {})
        text = "\n".join(c.text for c in result.content if c.type == "text")
        if result.isError:
            raise ToolError(text)
        data = result.structuredContent
        if data is None:
            return text
        return data["result"] if set(data) == {"result"} else data

    # ---- resources ----

    async def list_resources(self) -> list[str]:
        fixed = (await self._session.list_resources()).resources
        templates = (await self._session.list_resource_templates()).resourceTemplates
        return [str(r.uri) for r in fixed] + [t.uriTemplate for t in templates]

    async def read_resource(self, uri: str) -> str:
        result = await self._session.read_resource(AnyUrl(uri))
        return "\n".join(c.text for c in result.contents if hasattr(c, "text"))

    # ---- prompts ----

    async def list_prompts(self) -> dict[str, list[str]]:
        prompts = (await self._session.list_prompts()).prompts
        return {p.name: [a.name for a in p.arguments or []] for p in prompts}

    async def get_prompt(self, name: str, arguments: dict[str, str] | None = None) -> str:
        """Return the prompt text; send it to your LLM as the user's message."""
        result = await self._session.get_prompt(name, arguments)
        return "\n".join(m.content.text for m in result.messages if m.content.type == "text")


# ---- command line ----

async def run(client: EmployeeClient, words: list[str]) -> None:
    command, rest = words[0], words[1:]
    args = json.loads(" ".join(rest[1:])) if len(rest) > 1 else {}
    if command == "tools":
        for tool in client.tools_for_llm():
            print(f"{tool['name']}  {list(tool['input_schema'].get('properties', {}))}")
    elif command == "call" and rest:
        print(json.dumps(await client.call_tool(rest[0], args), indent=2, ensure_ascii=False))
    elif command == "resources":
        print("\n".join(await client.list_resources()))
    elif command == "read" and rest:
        print(await client.read_resource(rest[0]))
    elif command == "prompts":
        for name, params in (await client.list_prompts()).items():
            print(f"{name}  {params}")
    elif command == "prompt" and rest:
        print(await client.get_prompt(rest[0], args))
    else:
        print("commands: tools | call NAME [JSON] | resources | read URI | prompts | prompt NAME [JSON] | exit")


def split_line(line: str) -> list[str]:
    """Split 'call NAME {json}' without breaking the JSON apart."""
    head = line.split(maxsplit=2)
    if len(head) == 3 and head[2].lstrip().startswith("{"):
        return head
    return shlex.split(line)


async def main(argv: list[str]) -> None:
    async with EmployeeClient(allow_write="--write" in argv) as client:
        words = [w for w in argv if w != "--write"]
        if words:
            try:
                await run(client, words)
            except Exception as exc:  # noqa: BLE001
                print(f"Error: {exc}")
            return
        print("Connected. Type 'help' for commands, 'exit' to quit.")
        while True:
            try:
                line = (await asyncio.to_thread(input, "> ")).strip()
                if line in ("exit", "quit"):
                    break
                if line:
                    await run(client, split_line(line))
            except (EOFError, KeyboardInterrupt):
                break
            except Exception as exc:  # noqa: BLE001
                print(f"Error: {exc}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    asyncio.run(main(sys.argv[1:]))
