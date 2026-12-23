from __future__ import annotations

import os
import pathlib
import shutil
from typing import Any, Callable, Literal

from .guardrails import SicConfigError, SicSafetyConfig, assert_spend_within_cap
from .mcp_stdio import SicMcpStdioClient

Role = Literal["readonly", "poster", "worker", "arbiter"]

READONLY_TOOL_NAMES = (
    "sic_config",
    "sic_quote",
    "sic_read_task",
    "sic_list_tasks",
    "sic_preview_resolve",
)

POSTER_TOOL_NAMES = READONLY_TOOL_NAMES + (
    "sic_post_task",
    "sic_assign_worker",
    "sic_accept",
    "sic_dispute",
    "sic_refund",
    "sic_cancel",
)

WORKER_TOOL_NAMES = READONLY_TOOL_NAMES + (
    "sic_claim",
    "sic_submit",
    "sic_dispute",
    "sic_finalize",
)

ARBITER_TOOL_NAMES = READONLY_TOOL_NAMES + ("sic_resolve",)

ALL_MCP_TOOL_NAMES = frozenset(
    READONLY_TOOL_NAMES + POSTER_TOOL_NAMES + WORKER_TOOL_NAMES + ARBITER_TOOL_NAMES
)


def tools_for_role(role: Role) -> tuple[str, ...]:
    if role == "readonly":
        return READONLY_TOOL_NAMES
    if role == "poster":
        return POSTER_TOOL_NAMES
    if role == "worker":
        return WORKER_TOOL_NAMES
    if role == "arbiter":
        return ARBITER_TOOL_NAMES
    raise SicConfigError(f"Unknown role '{role}'. Expected readonly, poster, worker, or arbiter.")


def resolve_mcp_command(repo_root: str | os.PathLike[str] | None = None) -> list[str]:
    """
    Prefer a locally installed node_modules/sic-escrow-mcp/dist/mcp.js binary when available so
    two concurrent agents (poster + worker) never hit the shared `npx -y` cache race; otherwise
    fall back to `npx -y sic-escrow-mcp@0.1.0`.
    """
    base = pathlib.Path(repo_root) if repo_root else pathlib.Path(__file__).resolve().parent.parent
    local_bin = base / "node_modules" / "sic-escrow-mcp" / "dist" / "mcp.js"
    node_exe = shutil.which("node") or "node"
    if local_bin.exists():
        return [node_exe, str(local_bin)]
    npx_exe = shutil.which("npx.cmd") or shutil.which("npx") or "npx"
    return [npx_exe, "-y", "sic-escrow-mcp@0.1.0"]


def build_adk_mcp_toolset(
    config: SicSafetyConfig,
    role: Role = "readonly",
    repo_root: str | os.PathLike[str] | None = None,
    timeout: float = 15.0,
) -> Any:
    """
    Build a native Google ADK `McpToolset` filtered strictly to the allowed SIC tools for `role`,
    using ADK's recommended `StdioConnectionParams` wrapper and omitting signing keys for `readonly`.
    """
    allowed = list(tools_for_role(role))
    cmd = resolve_mcp_command(repo_root)
    from google.adk.tools.mcp_tool.mcp_toolset import (
        McpToolset,
        StdioConnectionParams,
        StdioServerParameters,
    )

    env = dict(os.environ)
    for k in ("SIC_PRIVATE_KEY", "PRIVATE_KEY", "POSTER_PRIVATE_KEY", "WORKER_PRIVATE_KEY"):
        env.pop(k, None)
    env.update(config.to_mcp_env(include_private_key=(role != "readonly")))
    server_params = StdioServerParameters(command=cmd[0], args=cmd[1:], env=env)
    return McpToolset(
        connection_params=StdioConnectionParams(server_params=server_params, timeout=timeout),
        tool_filter=allowed,
    )


def build_adk_function_tools(
    config: SicSafetyConfig,
    role: Role = "readonly",
    repo_root: str | os.PathLike[str] | None = None,
) -> list[Callable[..., dict[str, Any]]]:
    """
    Return typed Python callables directly compatible with Google ADK `Agent(tools=[...])`,
    scoped strictly to `role` and backed by `sic-escrow-mcp`.
    """
    allowed = set(tools_for_role(role))
    cmd = resolve_mcp_command(repo_root)
    include_pk = role != "readonly"

    def _invoke(tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
        if tool_name not in allowed:
            raise PermissionError(f"Role '{role}' is not permitted to invoke '{tool_name}'.")
        with SicMcpStdioClient(config, cmd, include_private_key=include_pk) as client:
            return client.call_tool(tool_name, args)

    def sic_config() -> dict[str, Any]:
        """Read SIC escrow contract configuration, caps, fee bps, and write/dry-run status."""
        return _invoke("sic_config", {})

    def sic_quote(amount_usdc: str) -> dict[str, Any]:
        """Quote protocol fee and net worker USDC payout for a decimal USDC amount."""
        return _invoke("sic_quote", {"amountUsdc": amount_usdc})

    def sic_list_tasks() -> dict[str, Any]:
        """List all tasks currently recorded on the SIC escrow contract."""
        return _invoke("sic_list_tasks", {})

    def sic_read_task(task_id: str) -> dict[str, Any]:
        """Read on-chain status, deadline, poster, worker, and hashes for task_id."""
        return _invoke("sic_read_task", {"taskId": str(task_id)})

    def sic_preview_resolve(task_id: str, worker_bps: int) -> dict[str, Any]:
        """Preview worker payout, fee, and poster refund for a dispute split in bps (0..10000)."""
        return _invoke("sic_preview_resolve", {"taskId": str(task_id), "workerBps": str(worker_bps)})

    def sic_post_task(spec: str, amount_usdc: str, in_seconds: int = 3600, worker: str = "") -> dict[str, Any]:
        """Post (or atomically postAndAssign when worker is non-empty) a USDC-escrowed SIC task."""
        assert_spend_within_cap(amount_usdc, config.max_task_usdc)
        payload: dict[str, Any] = {"spec": spec, "amountUsdc": amount_usdc, "inSeconds": str(in_seconds)}
        if worker:
            payload["worker"] = worker
        return _invoke("sic_post_task", payload)

    def sic_assign_worker(task_id: str, worker: str) -> dict[str, Any]:
        """Assign a specific worker address to an unclaimed task."""
        return _invoke("sic_assign_worker", {"taskId": str(task_id), "worker": worker})

    def sic_accept(task_id: str) -> dict[str, Any]:
        """Accept a worker's submitted result and release escrowed USDC minus the protocol fee."""
        return _invoke("sic_accept", {"taskId": str(task_id)})

    def sic_claim(task_id: str) -> dict[str, Any]:
        """Claim an open unassigned SIC task as a worker."""
        return _invoke("sic_claim", {"taskId": str(task_id)})

    def sic_submit(task_id: str, result: str) -> dict[str, Any]:
        """Submit work deliverable text (hashed on-chain via keccak256) for an assigned task."""
        return _invoke("sic_submit", {"taskId": str(task_id), "result": result})

    def sic_finalize(task_id: str) -> dict[str, Any]:
        """Finalize and release worker payout after the review window expires without dispute."""
        return _invoke("sic_finalize", {"taskId": str(task_id)})

    def sic_dispute(task_id: str, reason: str) -> dict[str, Any]:
        """Open an on-chain dispute with a reason string before acceptance or finalization."""
        return _invoke("sic_dispute", {"taskId": str(task_id), "reason": reason})

    def sic_refund(task_id: str) -> dict[str, Any]:
        """Refund poster in full with zero fee after deadline passes without submission."""
        return _invoke("sic_refund", {"taskId": str(task_id)})

    def sic_cancel(task_id: str) -> dict[str, Any]:
        """Cancel an unclaimed open task and return 100% of escrowed USDC to the poster."""
        return _invoke("sic_cancel", {"taskId": str(task_id)})

    def sic_resolve(task_id: str, worker_share_bps: int) -> dict[str, Any]:
        """Resolve a disputed task as arbiter using worker_share_bps (0..10000)."""
        return _invoke("sic_resolve", {"taskId": str(task_id), "workerShareBps": int(worker_share_bps)})

    catalog = [
        ("sic_config", sic_config),
        ("sic_quote", sic_quote),
        ("sic_list_tasks", sic_list_tasks),
        ("sic_read_task", sic_read_task),
        ("sic_preview_resolve", sic_preview_resolve),
        ("sic_post_task", sic_post_task),
        ("sic_assign_worker", sic_assign_worker),
        ("sic_accept", sic_accept),
        ("sic_claim", sic_claim),
        ("sic_submit", sic_submit),
        ("sic_finalize", sic_finalize),
        ("sic_dispute", sic_dispute),
        ("sic_refund", sic_refund),
        ("sic_cancel", sic_cancel),
        ("sic_resolve", sic_resolve),
    ]
    return [fn for name, fn in catalog if name in allowed]


def build_sic_adk_agent(
    config: SicSafetyConfig,
    role: Role = "readonly",
    model: Any = "gemini-2.5-flash",
    name: str | None = None,
    instruction: str | None = None,
    repo_root: str | os.PathLike[str] | None = None,
) -> Any:
    """Construct a Google ADK `Agent` wired with role-scoped SIC Escrow tools."""
    from google.adk.agents import Agent

    agent_name = name or f"sic_{role}_agent"
    agent_instruction = instruction or f"Execute SIC USDC escrow operations strictly within the {role} role."
    tools = build_adk_function_tools(config, role=role, repo_root=repo_root)
    return Agent(name=agent_name, model=model, instruction=agent_instruction, tools=tools)
