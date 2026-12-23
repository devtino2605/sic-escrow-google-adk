from __future__ import annotations

import json
from .adk_tools import build_adk_function_tools
from .guardrails import SicSafetyConfig

BASE_MAINNET_RPC = "https://mainnet.base.org"
BASE_MAINNET_ESCROW = "0x6a156bb17046cb941b79ac7691b242163f98a472"
BASE_MAINNET_USDC = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"


def read_live_base_mainnet_summary() -> dict:
    """Read live Base mainnet SICEscrow v0.3.0 state in strictly read-only mode (no private key)."""
    cfg = SicSafetyConfig(
        rpc_url=BASE_MAINNET_RPC,
        escrow_address=BASE_MAINNET_ESCROW,
        usdc_address=BASE_MAINNET_USDC,
        private_key=None,
        allow_writes=False,
        mainnet_enabled=True,
    )
    tools = {fn.__name__: fn for fn in build_adk_function_tools(cfg, role="readonly")}
    onchain_cfg = tools["sic_config"]()
    tasks = tools["sic_list_tasks"]()
    quote_25 = tools["sic_quote"]("25")
    return {
        "chainId": onchain_cfg.get("chainId"),
        "version": onchain_cfg.get("version"),
        "writesEnabled": onchain_cfg.get("writesEnabled"),
        "nextTaskId": onchain_cfg.get("nextTaskId"),
        "recordedTasksCount": len(tasks) if isinstance(tasks, list) else 0,
        "quote25UsdcWorkerNet": quote_25.get("workerNetUsdc"),
        "quote25UsdcFee": quote_25.get("feeUsdc"),
    }


if __name__ == "__main__":
    print(json.dumps(read_live_base_mainnet_summary(), indent=2))
