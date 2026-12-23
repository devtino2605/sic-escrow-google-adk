from __future__ import annotations

import os
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Mapping

BASE_MAINNET_CHAIN_ID = 8453
SUPPORTED_CHAIN_IDS = frozenset({31337, 1337, 84532, BASE_MAINNET_CHAIN_ID})

_HEX_KEY_RE = re.compile(r"(?:0x)?[0-9a-fA-F]{64}")


class SicConfigError(ValueError):
    pass


def _env_bool(env: Mapping[str, str], key: str, default: bool = False) -> bool:
    raw = env.get(key, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes"}


def redact_secrets(text: str, env: Mapping[str, str] | None = None) -> str:
    """Strip configured private keys from logs or exceptions without touching tx/spec hashes unless matched."""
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


def assert_spend_within_cap(amount_usdc: str | Decimal, max_task_usdc: str | Decimal = "5") -> Decimal:
    try:
        amt = Decimal(str(amount_usdc))
        cap = Decimal(str(max_task_usdc))
    except InvalidOperation as exc:
        raise SicConfigError("Task amount and spend cap must be valid decimal USDC values.") from exc
    if amt <= Decimal("0"):
        raise SicConfigError("amount_usdc must be greater than zero.")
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
    def from_env(cls, env: Mapping[str, str] | None = None) -> "SicSafetyConfig":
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

    def to_mcp_env(self) -> dict[str, str]:
        env = {
            "SIC_RPC_URL": self.rpc_url,
            "SIC_ESCROW_ADDRESS": self.escrow_address,
            "SIC_USDC_ADDRESS": self.usdc_address,
            "SIC_MCP_ALLOW_WRITES": "true" if self.allow_writes else "false",
            "SIC_MAINNET": "true" if self.mainnet_enabled else "false",
            "SIC_MCP_MAX_TASK_USDC": self.max_task_usdc,
        }
        if self.private_key:
            env["SIC_PRIVATE_KEY"] = self.private_key
        return env
