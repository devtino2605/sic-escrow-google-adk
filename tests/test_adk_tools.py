from __future__ import annotations

import asyncio
import http.server
import json
import threading
from typing import AsyncGenerator

import pytest

from sic_escrow_adk import (
    ALL_MCP_TOOL_NAMES,
    ARBITER_TOOL_NAMES,
    POSTER_TOOL_NAMES,
    READONLY_TOOL_NAMES,
    WORKER_TOOL_NAMES,
    SicConfigError,
    SicMcpStdioClient,
    SicSafetyConfig,
    assert_chain_allowed,
    assert_spend_within_cap,
    build_adk_function_tools,
    build_adk_mcp_toolset,
    build_sic_adk_agent,
    redact_secrets,
    resolve_mcp_command,
    tools_for_role,
)


def test_role_separation_covers_all_15_tools():
    assert len(ALL_MCP_TOOL_NAMES) == 15
    assert "sic_post_task" not in READONLY_TOOL_NAMES
    assert "sic_post_task" in POSTER_TOOL_NAMES
    assert "sic_post_task" not in WORKER_TOOL_NAMES
    assert "sic_claim" in WORKER_TOOL_NAMES
    assert "sic_claim" not in POSTER_TOOL_NAMES
    assert "sic_accept" in POSTER_TOOL_NAMES
    assert "sic_accept" not in WORKER_TOOL_NAMES
    assert "sic_resolve" in ARBITER_TOOL_NAMES
    assert "sic_resolve" not in POSTER_TOOL_NAMES
    assert "sic_resolve" not in WORKER_TOOL_NAMES
    assert tools_for_role("readonly") == READONLY_TOOL_NAMES


def test_base_mainnet_refused_by_url_and_live_eth_chain_id_probe():
    assert_chain_allowed(31337, mainnet_enabled=False)
    assert_chain_allowed(84532, mainnet_enabled=False)
    with pytest.raises(SicConfigError, match="SIC_MAINNET=true"):
        assert_chain_allowed(8453, mainnet_enabled=False)
    assert_chain_allowed(8453, mainnet_enabled=True)

    with pytest.raises(SicConfigError, match="SIC_MAINNET=true"):
        SicSafetyConfig.from_env({
            "SIC_RPC_URL": "https://mainnet.base.org",
            "SIC_ESCROW_ADDRESS": "0x6a156bb17046cb941b79ac7691b242163f98a472",
            "SIC_USDC_ADDRESS": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
        })

    # Masked custom RPC URL returning chainId 0x2105 (8453) must also be refused
    class _MainnetRpcHandler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(length)
            body = json.dumps({"jsonrpc": "2.0", "id": 1, "result": "0x2105"}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            return

    srv = http.server.HTTPServer(("127.0.0.1", 0), _MainnetRpcHandler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        masked_url = f"http://127.0.0.1:{srv.server_port}/custom-proxy"
        with pytest.raises(SicConfigError, match="SIC_MAINNET=true"):
            SicSafetyConfig.from_env(
                {
                    "SIC_RPC_URL": masked_url,
                    "SIC_ESCROW_ADDRESS": "0x6a156bb17046cb941b79ac7691b242163f98a472",
                    "SIC_USDC_ADDRESS": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
                },
                verify_rpc_chain=True,
            )
    finally:
        srv.shutdown()
        srv.server_close()


def test_safe_dry_run_default_spend_cap_and_readonly_key_isolation():
    secret = "0x4c0883a69102937d6231471b5dbb6204fe5129617082792ae468d01a3f362318"
    cfg = SicSafetyConfig.from_env({
        "SIC_RPC_URL": "http://127.0.0.1:8545",
        "SIC_ESCROW_ADDRESS": "0x0000000000000000000000000000000000000001",
        "SIC_USDC_ADDRESS": "0x0000000000000000000000000000000000000002",
        "SIC_PRIVATE_KEY": secret,
    })
    assert cfg.allow_writes is False
    assert cfg.mainnet_enabled is False
    assert cfg.to_mcp_env()["SIC_MCP_ALLOW_WRITES"] == "false"
    assert "SIC_PRIVATE_KEY" not in cfg.to_mcp_env(include_private_key=False)
    assert assert_spend_within_cap("4.50", cfg.max_task_usdc) == assert_spend_within_cap("4.5", "5")
    with pytest.raises(SicConfigError, match="exceeds configured"):
        assert_spend_within_cap("5.01", cfg.max_task_usdc)


def test_private_key_redaction_preserves_tx_hashes():
    secret = "0x4c0883a69102937d6231471b5dbb6204fe5129617082792ae468d01a3f362318"
    tx_hash = "0x8ea6660e0d08eda190e46a6ab3902e4b093d874dcafaf5caca50af816a106bb5"
    env = {"SIC_PRIVATE_KEY": secret}
    raw = f"Signer {secret} failed while checking tx {tx_hash}"
    cleaned = redact_secrets(raw, env)
    assert secret not in cleaned
    assert secret[2:] not in cleaned
    assert "[redacted]" in cleaned
    assert tx_hash in cleaned


def test_live_mcp_schema_parity_15_of_15_tools():
    cfg = SicSafetyConfig(
        rpc_url="http://127.0.0.1:8545",
        escrow_address="0x0000000000000000000000000000000000000001",
        usdc_address="0x0000000000000000000000000000000000000002",
    )
    with SicMcpStdioClient(cfg, resolve_mcp_command(), include_private_key=False) as client:
        live_tools = {t["name"]: t for t in client.inspect_tools()}
    assert set(live_tools.keys()) == set(ALL_MCP_TOOL_NAMES)
    assert "workerShareBps" in live_tools["sic_resolve"]["inputSchema"]["properties"]
    assert "workerBps" in live_tools["sic_preview_resolve"]["inputSchema"]["properties"]
    assert "amountUsdc" in live_tools["sic_post_task"]["inputSchema"]["properties"]


def test_poster_tool_enforces_spend_cap_before_mcp_call():
    cfg = SicSafetyConfig(
        rpc_url="http://127.0.0.1:8545",
        escrow_address="0x0000000000000000000000000000000000000001",
        usdc_address="0x0000000000000000000000000000000000000002",
        max_task_usdc="3",
    )
    tools = {fn.__name__: fn for fn in build_adk_function_tools(cfg, role="poster")}
    with pytest.raises(SicConfigError, match="exceeds configured"):
        tools["sic_post_task"]("Spec", "3.50")


def test_native_google_adk_mcp_toolset_and_in_memory_runner():
    pytest.importorskip("google.adk")
    from google.adk.models.base_llm import BaseLlm
    from google.adk.models.llm_request import LlmRequest
    from google.adk.models.llm_response import LlmResponse
    from google.adk.runners import InMemoryRunner
    from google.genai import types

    class _Local31337RpcHandler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            raw = json.loads(self.rfile.read(length).decode("utf-8"))
            reqs = raw if isinstance(raw, list) else [raw]
            out = []
            for r in reqs:
                m = r.get("method")
                if m == "eth_chainId":
                    res = "0x7a69"
                elif m == "eth_blockNumber":
                    res = "0x1"
                else:
                    res = "0x" + "00" * 32
                out.append({"jsonrpc": "2.0", "id": r.get("id", 1), "result": res})
            payload = json.dumps(out if isinstance(raw, list) else out[0]).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format, *args):
            return

    rpc_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Local31337RpcHandler)
    threading.Thread(target=rpc_srv.serve_forever, daemon=True).start()

    cfg = SicSafetyConfig(
        rpc_url=f"http://127.0.0.1:{rpc_srv.server_port}",
        escrow_address="0x0000000000000000000000000000000000000001",
        usdc_address="0x0000000000000000000000000000000000000002",
        private_key="0x4c0883a69102937d6231471b5dbb6204fe5129617082792ae468d01a3f362318",
    )

    class _DryConfigLlm(BaseLlm):
        model: str = "deterministic-adk-unit"
        seen_response: dict = {}

        async def generate_content_async(
            self, llm_request: LlmRequest, stream: bool = False
        ) -> AsyncGenerator[LlmResponse, None]:
            done = 0
            for c in llm_request.contents or []:
                for p in c.parts or []:
                    if getattr(p, "function_response", None) is not None:
                        done += 1
                        self.seen_response = dict(p.function_response.response or {})
            if done == 0:
                yield LlmResponse(
                    content=types.Content(
                        role="model",
                        parts=[types.Part.from_function_call(name="sic_list_tasks", args={})],
                    )
                )
            else:
                yield LlmResponse(
                    content=types.Content(role="model", parts=[types.Part.from_text(text="VERIFIED")])
                )

    async def _exercise():
        toolset = build_adk_mcp_toolset(cfg, role="readonly")
        try:
            exposed = sorted(t.name for t in await toolset.get_tools())
            assert exposed == sorted(READONLY_TOOL_NAMES)
        finally:
            await toolset.close()

        llm = _DryConfigLlm()
        agent = build_sic_adk_agent(cfg, role="readonly", model=llm)
        runner = InMemoryRunner(agent=agent, app_name="sic_adk_unit")
        try:
            await runner.run_debug("Inspect SIC config", quiet=True)
            assert llm.seen_response == {"result": []}
            assert "isError" not in llm.seen_response
        finally:
            await runner.close()

    try:
        asyncio.run(_exercise())
    finally:
        rpc_srv.shutdown()
        rpc_srv.server_close()
