from __future__ import annotations

import json
import os
import re
import urllib.request
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Mapping

BASE_MAINNET_CHAIN_ID = 8453
SUPPORTED_CHAIN_IDS = frozenset({31337, 1337, 84532, BASE_MAINNET_CHAIN_ID})


class SicConfigError(ValueError):
    pass


def _env_bool(env: Mapping[str, str], key: str, default: bool = False) -> bool:
    raw = env.get(key, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes"}


def redact_secrets(text: str, env: Mapping[str, str] | None = None) -> str:
    """Strip configured private keys from logs or exceptions while leaving tx and spec hashes readable."""
    source = env if env is not None else os.environ
    out = text
    for key_name in ("SIC_PRIVATE_KEY", "PRIVATE_KEY", "POSTER_PRIVATE_KEY", "WORKER_PRIVATE_KEY"):
        secret = source.get(key_name, "").strip()
        if len(secret) >= 8:
            bare = secret[2:] if secret.lower().startswith("0x") else secret
            pattern = re.compile(r"(?:0x)?" + re.escape(bare), re.IGNORECASE)
            out = pattern.sub("[redacted]", out)
    return out


def assert_chain_allowed(chain_id: int, mainnet_enabled: bool = False) -> None:
    if chain_id not in SUPPORTED_CHAIN_IDS:
        raise SicConfigError(f"Unsupported chain id {chain_id}. Allowed: {sorted(SUPPORTED_CHAIN_IDS)}.")
    if chain_id == BASE_MAINNET_CHAIN_ID and not mainnet_enabled:
        raise SicConfigError("Refusing Base mainnet (chain 8453) because SIC_MAINNET=true is not set.")


def probe_rpc_chain_id(rpc_url: str, timeout: float = 2.0) -> int | None:
    """Best-effort JSON-RPC eth_chainId probe so masked Base mainnet URLs cannot bypass SIC_MAINNET."""
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "eth_chainId", "params": []}).encode("utf-8")
    req = urllib.request.Request(rpc_url, data=body, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
            raw = payload.get("result")
            if isinstance(raw, str) and raw.startswith("0x"):
                return int(raw, 16)
    except Exception:
        return None
    return None


def assert_spend_within_cap(amount_usdc: str | Decimal, max_task_usdc: str | Decimal = "5") -> Decimal:
    try:
        amt = Decimal(str(amount_usdc))
        cap = Decimal(str(max_task_usdc))
    except InvalidOperation as exc:
        raise SicConfigError(f"Invalid USDC decimal amount: {amount_usdc}") from exc
    if amt <= 0:
        raise SicConfigError("Task amount must be greater than 0 USDC.")
    if amt.as_tuple().exponent < -6:
        raise SicConfigError("USDC supports at most 6 decimal places.")
    if amt > cap:
        raise SicConfigError(f"Task amount {amt} USDC exceeds configured SIC_MCP_MAX_TASK_USDC cap ({cap} USDC).")
    return amt


@dataclass(frozen=True)
class SicSafetyConfig:
    rpc_url: str
    escrow_address: str
    usdc_address: str
    private_key: str | None = None
    allow_writes: bool = False
    mainnet_enabled: bool = False
    max_task_usdc: str = "5"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None, verify_rpc_chain: bool = False) -> "SicSafetyConfig":
        source = env if env is not None else os.environ
        rpc_url = source.get("SIC_RPC_URL", "").strip()
        escrow = source.get("SIC_ESCROW_ADDRESS", "").strip()
        usdc = source.get("SIC_USDC_ADDRESS", "").strip()
        if not rpc_url or not escrow or not usdc:
            raise SicConfigError("SIC_RPC_URL, SIC_ESCROW_ADDRESS, and SIC_USDC_ADDRESS are required.")
        pk = source.get("SIC_PRIVATE_KEY", "").strip() or None
        allow_writes = _env_bool(source, "SIC_MCP_ALLOW_WRITES", default=False)
        mainnet = _env_bool(source, "SIC_MAINNET", default=False)
        if "mainnet.base.org" in rpc_url.lower() and not mainnet:
            raise SicConfigError("Refusing Base mainnet RPC URL unless SIC_MAINNET=true is set.")
        if verify_rpc_chain:
            cid = probe_rpc_chain_id(rpc_url)
            if cid is not None:
                assert_chain_allowed(cid, mainnet_enabled=mainnet)
        max_usdc = source.get("SIC_MCP_MAX_TASK_USDC", "5").strip() or "5"
        return cls(
            rpc_url=rpc_url,
            escrow_address=escrow,
            usdc_address=usdc,
            private_key=pk,
            allow_writes=allow_writes,
            mainnet_enabled=mainnet,
            max_task_usdc=max_usdc,
        )

    def to_mcp_env(self, include_private_key: bool = True) -> dict[str, str]:
        env = {
            "SIC_RPC_URL": self.rpc_url,
            "SIC_ESCROW_ADDRESS": self.escrow_address,
            "SIC_USDC_ADDRESS": self.usdc_address,
            "SIC_MCP_ALLOW_WRITES": "true" if self.allow_writes else "false",
            "SIC_MAINNET": "true" if self.mainnet_enabled else "false",
            "SIC_MCP_MAX_TASK_USDC": self.max_task_usdc,
        }
        if include_private_key and self.private_key:
            env["SIC_PRIVATE_KEY"] = self.private_key
        return env
