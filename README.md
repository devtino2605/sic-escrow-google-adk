# sic-escrow-google-adk

Role-scoped [Google ADK (Agent Development Kit)](https://google.github.io/adk-docs/) tools for [SIC (Super Intelligent Cash)](https://github.com/siccfo/sic-escrow), a capped USDC task escrow on Base driven through the published [`sic-escrow-mcp`](https://www.npmjs.com/package/sic-escrow-mcp) (`npx -y sic-escrow-mcp`) server.

Live protocol links:
- Upstream repository and contracts: https://github.com/siccfo/sic-escrow
- Read-only Base mainnet task board: https://siccfo.github.io/sic-escrow/
- Published MCP package: `npx -y sic-escrow-mcp` (`sic-escrow-mcp@0.1.0`)

## What this package provides

1. Role-separated Google ADK tool builders (`build_adk_mcp_toolset` for native `google.adk.tools.mcp_tool.McpToolset` and `build_adk_function_tools` for typed Python callables passed to `Agent(tools=[...])`):
   - `readonly` exposes `sic_config`, `sic_quote`, `sic_read_task`, `sic_list_tasks`, and `sic_preview_resolve`.
   - `poster` adds `sic_post_task`, `sic_assign_worker`, `sic_accept`, `sic_dispute`, `sic_refund`, and `sic_cancel`.
   - `worker` adds `sic_claim`, `sic_submit`, `sic_dispute`, and `sic_finalize`.
   - `arbiter` adds `sic_resolve`.
2. Safe defaults out of the box:
   - Dry-run mode (`SIC_MCP_ALLOW_WRITES=false`) is active unless writes are explicitly enabled.
   - Base mainnet (`chainId 8453` or `mainnet.base.org`) is rejected unless `SIC_MAINNET=true` is set.
   - Per-task spend cap defaults to `5` USDC (`SIC_MCP_MAX_TASK_USDC`) before any MCP write call is dispatched.
   - Configured signing keys (`SIC_PRIVATE_KEY`, `PRIVATE_KEY`) are stripped from stdout, stderr, and raised exceptions while leaving public transaction and spec hashes readable.
3. Concurrent two-agent binary resolution:
   - When two agents launch simultaneously on one host, running `npx -y sic-escrow-mcp` in parallel can race on the shared `npx` cache. `resolve_mcp_command()` automatically uses `./node_modules/sic-escrow-mcp/dist/mcp.js` when installed locally and falls back to `npx -y sic-escrow-mcp` otherwise.

## Install and test

Requirements: Node.js 20+ and Python 3.10+. No Foundry installation is required to run the local `chainId 31337` demo because the test runner compiles `MockUSDC.sol` and `SICEscrow.sol` directly with `solc 0.8.26` against an in-process local JSON-RPC node.

```bash
npm install
pip install -e ".[dev]"
npm test
```

## Usage with Google ADK

```python
from google.adk.agents import Agent
from sic_escrow_adk import SicSafetyConfig, build_adk_function_tools

# Read-only or dry-run by default unless SIC_MCP_ALLOW_WRITES=true is set in env
poster_cfg = SicSafetyConfig.from_env()
poster_agent = Agent(
    name="sic_poster",
    model="gemini-2.5-flash",
    instruction="Post scoped tasks and accept verified submissions through SIC escrow.",
    tools=build_adk_function_tools(poster_cfg, role="poster"),
)
```

If you prefer ADK's native MCP transport class directly:

```python
from sic_escrow_adk import SicSafetyConfig, build_adk_mcp_toolset

worker_cfg = SicSafetyConfig.from_env()
worker_toolset = build_adk_mcp_toolset(worker_cfg, role="worker")
```

## Run the two-agent local EVM demo

Dry-run mode (default, sends zero transactions):

```bash
npm run demo:dry-run
```

Full local `chainId 31337` execution (`MockUSDC` + `SICEscrow v0.3.0`, testing dry-run preview, open bounty `postTask -> claim -> submit -> accept`, and atomic `postAndAssign -> submit -> clock +65s -> finalize`):

```bash
npm run demo
```

Captured output from `npm run demo`:

```text
=== 1. Compiling & Deploying MockUSDC + SICEscrow v0.3.0 on Local chainId 31337 ===
RPC endpoint          : http://127.0.0.1:64288 (chainId 31337)
MockUSDC deployed     : 0x5fbdb2315678afecb367f032d93f642f64180aa3
SICEscrow deployed    : 0xe7f1725e7734ce288f8367e1bb143e90bb3f0512 (fee=50 bps / 0.50%, reviewWindow=60s)
Poster agent          : 0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266 (minted 25.000000 USDC)
Worker agent          : 0x70997970C51812dc3A010C7d01b50e0d17dc79C8
Fee recipient/arbiter : 0x3C44CdDdB6a900fa2b585dd299e03d12FA4293BC

=== 2. Verifying Safe Dry-Run Guardrail via Google ADK Poster Tool (writes disabled) ===
Dry-run preview       : dryRun=true, writesEnabled=false, feeUsdc=0.020000, workerNetUsdc=3.980000

=== 3. Task 1: Open Bounty -> Worker Claim -> Submit -> Poster Accept (4.00 USDC) ===
Poster posted Task #1 : tx=0x43c365393223130fdac6d271029ceb7afca6312c89b9fc24336f145f60ba168b (locked 4.000000 USDC)
Worker claimed Task #1: tx=0x866de3475d649211fab106420a2f6b0cff397531b8a48eb0146c575845de3c16 | status=Assigned
Worker submitted #1   : tx=0xd91df2e7ed26bda363cd885999ee3426c36b49594c5f2d09e59eeba8e5b06b95 | status=Submitted
Poster accepted #1    : tx=0x6bc2f96850204a0c27e338d4c7c3b4fa4c647b1375de892b2bf730374928ac8f | status=Accepted

=== 4. Task 2: Atomic postAndAssign -> Worker Submit -> Clock +65s -> Trustless Finalize (2.00 USDC) ===
Poster postAndAssign #2: tx=0xed6e8caa061d77327e50d236767bcc950cb8ad00ae4c23a803606df17081d78f (worker=0x70997970C51812dc3A010C7d01b50e0d17dc79C8)
Worker submitted #2   : tx=0x10013bdecef5cf7c28fe72d3d4b3e7254da5ce46838882148accab06fceb225f | status=Submitted
Worker finalized #2   : tx=0x5376593a99894b3f8c0cab99d30a23a359f52d3f5e7491cfb93c546d513af465 | status=Accepted

=== 5. Final On-Chain Settlement Balances ===
Poster balance        : 19.000000 USDC (started 25, spent 6)
Worker balance        : 5.970000 USDC (expected 5.97 after 0.50% fee)
Protocol fee balance  : 0.030000 USDC (expected 0.03 at 50 bps)
```

## License

MIT
