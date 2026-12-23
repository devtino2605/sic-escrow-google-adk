import pytest
from sic_escrow_adk import (
    POSTER_TOOL_NAMES,
    READONLY_TOOL_NAMES,
    WORKER_TOOL_NAMES,
    SicConfigError,
    SicSafetyConfig,
    assert_chain_allowed,
    assert_spend_within_cap,
    build_adk_function_tools,
    redact_secrets,
    resolve_mcp_command,
    tools_for_role,
)


def test_role_separation_enforced():
    assert "sic_post_task" not in READONLY_TOOL_NAMES
    assert "sic_post_task" in POSTER_TOOL_NAMES
    assert "sic_post_task" not in WORKER_TOOL_NAMES
    assert "sic_claim" in WORKER_TOOL_NAMES
    assert "sic_claim" not in POSTER_TOOL_NAMES
    assert "sic_accept" in POSTER_TOOL_NAMES
    assert "sic_accept" not in WORKER_TOOL_NAMES
    assert tools_for_role("readonly") == READONLY_TOOL_NAMES


def test_base_mainnet_refused_without_opt_in():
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


def test_safe_dry_run_default_and_spend_cap():
    cfg = SicSafetyConfig.from_env({
        "SIC_RPC_URL": "http://127.0.0.1:8545",
        "SIC_ESCROW_ADDRESS": "0x0000000000000000000000000000000000000001",
        "SIC_USDC_ADDRESS": "0x0000000000000000000000000000000000000002",
    })
    assert cfg.allow_writes is False
    assert cfg.mainnet_enabled is False
    assert cfg.to_mcp_env()["SIC_MCP_ALLOW_WRITES"] == "false"

    assert str(assert_spend_within_cap("4.25", "5")) == "4.25"
    with pytest.raises(SicConfigError, match="exceeds"):
        assert_spend_within_cap("5.01", "5")
    with pytest.raises(SicConfigError, match="greater than zero"):
        assert_spend_within_cap("0", "5")


def test_private_key_redaction_preserves_public_hashes():
    fake_pk = "0x" + "ab" * 32
    tx_hash = "0x" + "cd" * 32
    env = {"SIC_PRIVATE_KEY": fake_pk}
    msg = f"error signing with {fake_pk} and bare {'ab'*32} on tx {tx_hash}"
    cleaned = redact_secrets(msg, env)
    assert "abababab" not in cleaned
    assert "[redacted]" in cleaned
    assert tx_hash in cleaned


def test_function_tool_surface_and_local_mcp_binary_resolution():
    cfg = SicSafetyConfig.from_env({
        "SIC_RPC_URL": "http://127.0.0.1:8545",
        "SIC_ESCROW_ADDRESS": "0x0000000000000000000000000000000000000001",
        "SIC_USDC_ADDRESS": "0x0000000000000000000000000000000000000002",
    })
    worker_fns = {f.__name__: f for f in build_adk_function_tools(cfg, role="worker")}
    assert "sic_submit" in worker_fns
    assert "sic_post_task" not in worker_fns
    cmd = resolve_mcp_command()
    assert any("mcp.js" in part or "sic-escrow-mcp" in part for part in cmd)


def test_arbiter_role_surface():
    cfg = SicSafetyConfig.from_env({
        "SIC_RPC_URL": "http://127.0.0.1:8545",
        "SIC_ESCROW_ADDRESS": "0x0000000000000000000000000000000000000001",
        "SIC_USDC_ADDRESS": "0x0000000000000000000000000000000000000002",
    })
    arb_fns = {f.__name__: f for f in build_adk_function_tools(cfg, role="arbiter")}
    assert "sic_resolve" in arb_fns
    assert "sic_preview_resolve" in arb_fns
    assert "sic_post_task" not in arb_fns
    assert "sic_claim" not in arb_fns
