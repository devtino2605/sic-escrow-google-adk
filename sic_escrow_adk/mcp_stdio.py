from __future__ import annotations

import json
import os
import subprocess
from typing import Any

from .guardrails import SicSafetyConfig, assert_chain_allowed, probe_rpc_chain_id, redact_secrets


class SicMcpStdioClient:
    """Synchronous JSON-RPC 2.0 stdio client for sic-escrow-mcp used by Google ADK FunctionTool wrappers."""

    def __init__(self, config: SicSafetyConfig, command: list[str], include_private_key: bool = True) -> None:
        self._config = config
        self._command = list(command)
        self._include_private_key = include_private_key
        self._proc: subprocess.Popen[bytes] | None = None
        self._next_id = 1

    def __enter__(self) -> "SicMcpStdioClient":
        self.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def start(self) -> None:
        if self._proc is not None:
            return
        if not self._config.mainnet_enabled:
            cid = probe_rpc_chain_id(self._config.rpc_url, timeout=1.5)
            if cid is not None:
                assert_chain_allowed(cid, mainnet_enabled=False)
        child_env = dict(os.environ)
        for k in ("SIC_PRIVATE_KEY", "PRIVATE_KEY", "POSTER_PRIVATE_KEY", "WORKER_PRIVATE_KEY"):
            child_env.pop(k, None)
        child_env.update(self._config.to_mcp_env(include_private_key=self._include_private_key))
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self._proc = subprocess.Popen(
            self._command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=child_env,
            creationflags=flags,
        )
        self._request(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "sic-escrow-google-adk", "version": "0.1.0"},
            },
        )
        self._notify("notifications/initialized", {})

    def close(self) -> None:
        if self._proc is None:
            return
        try:
            if self._proc.stdin:
                self._proc.stdin.close()
            self._proc.terminate()
            self._proc.wait(timeout=3)
        except Exception:
            self._proc.kill()
        finally:
            self._proc = None

    def _notify(self, method: str, params: dict[str, Any]) -> None:
        assert self._proc and self._proc.stdin
        msg = json.dumps({"jsonrpc": "2.0", "method": method, "params": params}) + "\n"
        self._proc.stdin.write(msg.encode("utf-8"))
        self._proc.stdin.flush()

    def _request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        assert self._proc and self._proc.stdin and self._proc.stdout
        req_id = self._next_id
        self._next_id += 1
        msg = json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}) + "\n"
        self._proc.stdin.write(msg.encode("utf-8"))
        self._proc.stdin.flush()
        while True:
            raw_line = self._proc.stdout.readline()
            if not raw_line:
                err_out = ""
                if self._proc.stderr:
                    err_out = redact_secrets(
                        self._proc.stderr.read().decode("utf-8", errors="replace"),
                        self._config.to_mcp_env(include_private_key=True),
                    )
                raise RuntimeError(f"sic-escrow-mcp exited unexpectedly: {err_out}")
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            payload = json.loads(line)
            if payload.get("id") == req_id:
                if "error" in payload:
                    safe_err = redact_secrets(
                        json.dumps(payload["error"]),
                        self._config.to_mcp_env(include_private_key=True),
                    )
                    raise RuntimeError(f"MCP error on {method}: {safe_err}")
                return payload.get("result", {})

    def inspect_tools(self) -> list[dict[str, Any]]:
        self.start()
        res = self._request("tools/list", {})
        return list(res.get("tools", []))

    def list_tools(self) -> list[str]:
        return [t["name"] for t in self.inspect_tools()]

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        self.start()
        res = self._request("tools/call", {"name": name, "arguments": arguments or {}})
        content = res.get("content", [])
        text = content[0].get("text", "") if content else ""
        safe_text = redact_secrets(text, self._config.to_mcp_env(include_private_key=True))
        if res.get("isError"):
            return {"isError": True, "error": safe_text}
        try:
            return json.loads(safe_text)
        except json.JSONDecodeError:
            return {"raw": safe_text}
