from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
REPORT_DIR = ROOT / "verification-report"


def sha256_file(path: pathlib.Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["SIC_PYTHON_BIN"] = sys.executable
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    settlement_json = REPORT_DIR / "settlement-summary.json"
    transcript_txt = REPORT_DIR / "demo-transcript.txt"

    proc = subprocess.run(
        [
            "node",
            str(ROOT / "scripts" / "run_two_agent_anvil_demo.mjs"),
            "--execute",
            "--write-report",
            str(settlement_json),
        ],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        creationflags=flags,
    )
    if proc.returncode != 0:
        sys.stderr.write(proc.stderr or proc.stdout)
        return proc.returncode

    clean_out = re.sub(r"http://127\.0\.0\.1:\d+", "http://127.0.0.1:<ephemeral-port>", proc.stdout)
    clean_out = "\n".join(clean_out.splitlines()) + "\n"
    transcript_txt.write_bytes(clean_out.encode("utf-8"))

    sys.path.insert(0, str(ROOT))
    from sic_escrow_adk import ALL_MCP_TOOL_NAMES, SicMcpStdioClient, SicSafetyConfig, resolve_mcp_command

    cfg = SicSafetyConfig(
        rpc_url="http://127.0.0.1:8545",
        escrow_address="0x0000000000000000000000000000000000000001",
        usdc_address="0x0000000000000000000000000000000000000002",
    )
    with SicMcpStdioClient(cfg, resolve_mcp_command(ROOT), include_private_key=False) as client:
        tools = client.inspect_tools()
    schema_report = {
        "package": "sic-escrow-mcp@0.1.0",
        "toolCount": len(tools),
        "all15Matched": set(t["name"] for t in tools) == set(ALL_MCP_TOOL_NAMES),
        "tools": [
            {
                "name": t["name"],
                "properties": sorted(((t.get("inputSchema") or {}).get("properties") or {}).keys()),
            }
            for t in sorted(tools, key=lambda x: x["name"])
        ],
    }
    schema_json = REPORT_DIR / "mcp-schema-parity.json"
    schema_json.write_bytes((json.dumps(schema_report, indent=2) + "\n").encode("utf-8"))

    tracked = [
        "pyproject.toml",
        "package.json",
        "sic_escrow_adk/__init__.py",
        "sic_escrow_adk/adk_tools.py",
        "sic_escrow_adk/guardrails.py",
        "sic_escrow_adk/mcp_stdio.py",
        "sic_escrow_adk/verify_mainnet.py",
        "scripts/adk_agent_worker.py",
        "scripts/run_two_agent_anvil_demo.mjs",
        "tests/test_adk_tools.py",
        "tests/mcp_settlement.test.mjs",
        "verification-report/mcp-schema-parity.json",
    ]
    manifest = {
        "framework": "google-adk",
        "mcpServer": "sic-escrow-mcp@0.1.0",
        "deterministicNoApiKey": True,
        "files": [
            {"path": rel, "bytes": (ROOT / rel).stat().st_size, "sha256": sha256_file(ROOT / rel)}
            for rel in tracked
        ],
    }
    (REPORT_DIR / "sha256-manifest.json").write_bytes((json.dumps(manifest, indent=2) + "\n").encode("utf-8"))
    summary_obj = json.loads(settlement_json.read_text(encoding="utf-8"))
    print("VERIFICATION_REPORT_GENERATED: adkRunnerActive=", summary_obj.get("adkRunnerActive"), "escrowResidualUsdc=", summary_obj.get("escrowResidualUsdc"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
