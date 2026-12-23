# sic-escrow-google-adk

Role-scoped [Google ADK (Agent Development Kit)](https://google.github.io/adk-docs/) integration for [SIC (Super Intelligent Cash)](https://github.com/siccfo/sic-escrow), a capped USDC task escrow on Base driven through the published `npx -y sic-escrow-mcp` (`sic-escrow-mcp@0.1.0`) server.

## Install

```bash
npm ci --omit=optional
pip install -e ".[dev]"   # Python 3.11-3.13, installs google-adk + mcp + pytest
```

## 10-line Google ADK quickstart

```python
from google.adk.agents import Agent
from sic_escrow_adk import SicSafetyConfig, build_adk_function_tools

cfg = SicSafetyConfig.from_env({
    "SIC_RPC_URL": "http://127.0.0.1:8545",
    "SIC_ESCROW_ADDRESS": "0x5FbDB2315678afecb367f032d93F642f64180aa3",
    "SIC_USDC_ADDRESS": "0xe7f1725E7734CE288F8367e1Bb143E90bb3F0512",
})
poster_agent = Agent(
    name="sic_poster",
    model="gemini-2.5-flash",
    tools=build_adk_function_tools(cfg, role="poster"),
)
```

For native MCP session streaming inside ADK, pass `tools=[build_adk_mcp_toolset(cfg, role="poster")]` instead.

## Safety defaults

- Dry-run by default (`SIC_MCP_ALLOW_WRITES=false`); writes only execute when `allow_writes=True` or `SIC_MCP_ALLOW_WRITES=true` is explicitly supplied.
- Base mainnet (`chainId 8453` or `https://mainnet.base.org`) is refused unless `SIC_MAINNET=true`, verified both on URL strings and via live `eth_chainId` JSON-RPC probing so custom proxy URLs cannot bypass the gate.
- Per-role tool isolation across all 15 `sic-escrow-mcp@0.1.0` tools (`readonly` = 5 read tools with private keys stripped from the child environment; `poster` = +6 write tools; `worker` = +4 write tools; `arbiter` = +`sic_resolve`).
- Client-side `SIC_MCP_MAX_TASK_USDC` spend cap (default `5` USDC) checked before any `sic_post_task` call reaches the MCP child process, plus private-key redaction across stdout, stderr, and raised exceptions.

## Local deterministic verification (no model API key required)

Run the full four-task on-chain settlement demo and test suite locally against an ephemeral `chainId 31337` EVM node compiling upstream `MockUSDC.sol` and `SICEscrow.sol` (`solc 0.8.26`):

```bash
npm run demo          # deterministic ADK InMemoryRunner two-agent settlement (no LLM API key needed)
npm test              # node on-chain settlement tests + pytest ADK & MCP schema suite
```

Every write step executes inside a real `google.adk.agents.Agent` driven by `google.adk.runners.InMemoryRunner` with a deterministic local `BaseLlm` planner (`adkRunnerActive: true`), exercising all four settlement outcomes on `SICEscrow.sol`:

1. Open bounty (`4.00 USDC`): `poster` posts Task #1 -> `worker` claims -> `worker` submits -> `poster` accepts (`3.980000 USDC` worker, `0.020000 USDC` fee).
2. Atomic `postAndAssign` (`2.00 USDC`): `poster` assigns Task #2 -> `worker` submits -> review window `+65s` -> `worker` calls `sic_finalize` (`1.990000 USDC` worker, `0.010000 USDC` fee).
3. Dispute and arbiter split (`4.00 USDC`): `poster` disputes Task #3 -> `arbiter` calls `sic_resolve(5000)` (`2.000000 USDC` refunded to poster, `1.990000 USDC` worker, `0.010000 USDC` fee).
4. Unclaimed cancellation (`3.00 USDC`): `poster` posts Task #4 -> `poster` cancels (`3.000000 USDC` refunded, `0.000000 USDC` fee, `0.000000 USDC` residual in escrow).

Recorded outputs and SHA-256 digests are stored in [`verification-report/`](verification-report/).

## Protocol links

- Upstream repository and contracts: https://github.com/siccfo/sic-escrow
- Live Base mainnet task board: https://siccfo.github.io/sic-escrow/
- Published MCP server: `npx -y sic-escrow-mcp` (`sic-escrow-mcp@0.1.0`)
- Bounty P1 issue: https://github.com/siccfo/sic-escrow/issues/111
- README integration PR: https://github.com/siccfo/sic-escrow/pull/139

## License

MIT
