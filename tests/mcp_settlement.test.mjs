import test from "node:test";
import assert from "node:assert/strict";
import { runDemo } from "../scripts/run_two_agent_anvil_demo.mjs";

test("default run stays in safe dry-run mode without broadcasting", async () => {
  const res = await runDemo({ execute: false, quiet: true });
  assert.equal(res.dryRunOnly, true);
});

test("two Google ADK role-scoped agents settle both accept and finalize flows via sic-escrow-mcp", async () => {
  const res = await runDemo({ execute: true, quiet: true });
  assert.equal(res.dryRunVerified, true);
  assert.equal(res.task1Status, "Accepted");
  assert.equal(res.task2Status, "Accepted");
  assert.equal(res.posterUsdc, "17.000000");
  assert.equal(res.workerUsdc, "7.960000");
  assert.equal(res.feeRecipientUsdc, "0.040000");
});
