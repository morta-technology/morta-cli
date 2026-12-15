"""Start `<program> mcp`, initialise it over stdio as an MCP client does, and check it lists its tools.

Run by release.yml on each platform's program: python .github/scripts/mcp-smoke.py ./morta-<platform> [count]
"""

import json
import os
import subprocess
import sys
import threading
from typing import Any

TIMEOUT_SECONDS = 60
EXPECTED_TOOLS = 9


def main(argv: list[str]) -> int:
    program = os.path.abspath(argv[1])
    expected = int(argv[2]) if len(argv) > 2 else EXPECTED_TOOLS
    server = subprocess.Popen(
        [program, "mcp"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    timer = threading.Timer(TIMEOUT_SECONDS, server.kill)
    timer.start()
    try:
        return _check(server, expected)
    finally:
        timer.cancel()
        if server.stdin:
            server.stdin.close()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()


def _send(server: subprocess.Popen[str], message: dict[str, Any]) -> None:
    assert server.stdin is not None
    server.stdin.write(json.dumps(message) + "\n")
    server.stdin.flush()


def _answer(server: subprocess.Popen[str], request_id: int) -> dict[str, Any]:
    assert server.stdout is not None
    for line in server.stdout:
        message = json.loads(line)
        if message.get("id") == request_id:
            return message
    raise SystemExit(f"morta mcp ended (or took over {TIMEOUT_SECONDS}s) before answering request {request_id}")


def _check(server: subprocess.Popen[str], expected: int) -> int:
    client = {"name": "release-smoke-test", "version": "1"}
    _send(
        server,
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": client},
        },
    )
    started = _answer(server, 1)
    if "result" not in started:
        print(f"initialize failed: {started}", file=sys.stderr)
        return 1
    _send(server, {"jsonrpc": "2.0", "method": "notifications/initialized"})
    _send(server, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    tools = [tool["name"] for tool in _answer(server, 2).get("result", {}).get("tools", [])]
    print(f"morta mcp lists {len(tools)} tools: {', '.join(tools)}")
    if len(tools) != expected:
        print(f"expected {expected} tools", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
