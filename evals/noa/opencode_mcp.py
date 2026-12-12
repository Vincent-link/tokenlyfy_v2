"""Dependency-free stdio MCP bridge for the opt-in OpenCode frozen eval.

This child has no production imports, provider credentials or fixture files.
The parent broker is the sole tool executor and source of execution evidence.
MCP stdio uses one JSON-RPC message per line (not Content-Length framing).
"""

from __future__ import annotations

import json
import sys
import urllib.request

MAX_MESSAGE_BYTES = 1_048_576


def serve(url: str, token: str) -> None:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def broker(route: str, payload: dict) -> dict:
        request = urllib.request.Request(
            url + route,
            data=json.dumps(payload).encode(),
            headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
            method="POST",
        )
        with opener.open(request, timeout=10) as response:
            return json.loads(response.read(MAX_MESSAGE_BYTES + 1))

    while True:
        line = sys.stdin.buffer.readline(MAX_MESSAGE_BYTES + 1)
        if not line:
            return
        if len(line) > MAX_MESSAGE_BYTES:
            return
        request_id = None
        try:
            request = json.loads(line)
            if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
                raise ValueError("invalid JSON-RPC message")
            request_id = request.get("id")
            if request_id is None:  # initialized/cancelled notifications
                continue
            method = request.get("method")
            params = request.get("params") or {}
            if method == "initialize":
                result = {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "noa-frozen-fixtures", "version": "1.0"},
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = broker("/fixtures/list", {})
            elif method == "tools/call":
                result = broker("/fixtures/call", params)
            else:
                response = {
                    "jsonrpc": "2.0", "id": request_id,
                    "error": {"code": -32601, "message": "Method not supported"},
                }
                print(json.dumps(response), flush=True)
                continue
            response = {"jsonrpc": "2.0", "id": request_id, "result": result}
        except Exception:
            # Do not echo credentials, provider errors, or arbitrary input.
            response = {
                "jsonrpc": "2.0", "id": request_id,
                "error": {"code": -32603, "message": "Frozen fixture bridge failed"},
            }
        print(json.dumps(response, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: opencode_mcp.py LOCAL_BROKER_URL BROKER_TOKEN")
    serve(sys.argv[1], sys.argv[2])
