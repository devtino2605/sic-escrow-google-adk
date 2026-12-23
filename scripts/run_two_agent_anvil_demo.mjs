import fs from "node:fs";
import httpServerMod from "node:http";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { spawn } from "node:child_process";
import solc from "solc";
import ganache from "ganache";
import { createPublicClient, createWalletClient, defineChain, http } from "viem";
import { privateKeyToAccount } from "viem/accounts";
import { formatUnitsExact } from "sic-escrow-mcp";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const ROOT = path.resolve(__dirname, "..");

// Deterministic local development keys (chainId 31337 only, zero real funds)
const POSTER_PK = "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80";
const WORKER_PK = "0x59c6995e998f97a5a0044966f0945389dc9e86dae88c7a8412f4603b6b78690d";
const TREASURY_PK = "0x5de4111afa1a4b94908f83103eb1f1706367c2e68ca870fc3fb9a804cdab365a";

function compileContracts() {
  const contractsDir = path.join(ROOT, "contracts");
  const sources = {};
  for (const file of ["MockUSDC.sol", "SicSupportedChain.sol", "SICEscrow.sol"]) {
    sources[file] = { content: fs.readFileSync(path.join(contractsDir, file), "utf8") };
  }
  function findImports(importPath) {
    if (importPath.startsWith("@openzeppelin/")) {
      const full = path.join(ROOT, "node_modules", importPath);
      if (fs.existsSync(full)) return { contents: fs.readFileSync(full, "utf8") };
    }
    const local = path.join(contractsDir, importPath.replace(/^\.\//, ""));
    if (fs.existsSync(local)) return { contents: fs.readFileSync(local, "utf8") };
    return { error: `File not found: ${importPath}` };
  }
  const input = {
    language: "Solidity",
    sources,
    settings: {
      evmVersion: "shanghai",
      optimizer: { enabled: true, runs: 200 },
      outputSelection: { "*": { "*": ["abi", "evm.bytecode.object"] } },
    },
  };
  const output = JSON.parse(solc.compile(JSON.stringify(input), { import: findImports }));
  const errs = (output.errors || []).filter((e) => e.severity === "error");
  if (errs.length > 0) {
    throw new Error("Solidity compile error: " + errs.map((e) => e.formattedMessage).join("\n"));
  }
  return {
    mockUsdc: output.contracts["MockUSDC.sol"]["MockUSDC"],
    sicEscrow: output.contracts["SICEscrow.sol"]["SICEscrow"],
  };
}

function startLocalJsonRpcServer() {
  const provider = ganache.provider({
    chain: { chainId: 31337, hardfork: "shanghai" },
    wallet: {
      accounts: [
        { secretKey: POSTER_PK, balance: "0x56BC75E2D63100000" },
        { secretKey: WORKER_PK, balance: "0x56BC75E2D63100000" },
        { secretKey: TREASURY_PK, balance: "0x56BC75E2D63100000" },
      ],
    },
    logging: { quiet: true },
  });

  const srv = httpServerMod.createServer((req, res) => {
    let body = "";
    req.on("data", (chunk) => { body += chunk.toString("utf8"); });
    req.on("end", async () => {
      try {
        const parsed = JSON.parse(body);
        const handleOne = async (rpcReq) => {
          try {
            const result = await provider.request({ method: rpcReq.method, params: rpcReq.params || [] });
            return { jsonrpc: "2.0", id: rpcReq.id, result };
          } catch (err) {
            return { jsonrpc: "2.0", id: rpcReq.id, error: { code: err.code || -32000, message: err.message || String(err), data: err.data } };
          }
        };
        const out = Array.isArray(parsed) ? await Promise.all(parsed.map(handleOne)) : await handleOne(parsed);
        res.writeHead(200, { "Content-Type": "application/json", "Connection": "close" });
        res.end(JSON.stringify(out));
      } catch (e) {
        res.writeHead(400, { "Content-Type": "application/json", "Connection": "close" });
        res.end(JSON.stringify({ error: String(e) }));
      }
    });
  });

  return new Promise((resolve) => {
    srv.listen(0, "127.0.0.1", () => {
      const port = srv.address().port;
      resolve({
        rpcUrl: `http://127.0.0.1:${port}`,
        close: async () => {
          srv.closeAllConnections?.();
          await new Promise((r) => srv.close(() => r()));
          await provider.disconnect?.();
        },
      });
    });
  });
}

const PYTHON_BIN = process.env.SIC_PYTHON_BIN || "python";

function startPersistentAdkWorker() {
  const workerScript = path.join(ROOT, "scripts", "adk_agent_worker.py");
  const child = spawn(PYTHON_BIN, ["-u", workerScript], {
    cwd: ROOT,
    env: { ...process.env },
    windowsHide: true,
  });
  let buf = "";
  let stderrBuf = "";
  const pending = [];
  child.stderr.on("data", (d) => { stderrBuf += d.toString("utf8"); });
  child.stdout.on("data", (chunk) => {
    buf += chunk.toString("utf8");
    let nl;
    while ((nl = buf.indexOf("\n")) >= 0) {
      const line = buf.slice(0, nl).trim();
      buf = buf.slice(nl + 1);
      if (!line.startsWith("__ADK_JSON__")) continue;
      const jsonPart = line.slice("__ADK_JSON__".length);
      const waiter = pending.shift();
      if (waiter) {
        try {
          const parsed = JSON.parse(jsonPart);
          if (parsed.ok) waiter.resolve(parsed.res);
          else waiter.reject(new Error(parsed.err));
        } catch (e) {
          waiter.reject(e);
        }
      }
    }
  });
  child.on("close", (code) => {
    while (pending.length > 0) {
      const w = pending.shift();
      w.reject(new Error(`ADK worker exited (${code}): ${stderrBuf}`));
    }
  });
  return {
    invoke(envOverrides, role, toolName, toolArgs) {
      return new Promise((resolve, reject) => {
        pending.push({ resolve, reject });
        child.stdin.write(JSON.stringify({ env: envOverrides, role, toolName, toolArgs }) + "\n");
      });
    },
    close() {
      try { child.stdin.end(); child.kill(); } catch {}
    },
  };
}

export async function runDemo({ execute = false, quiet = false } = {}) {
  const log = (...args) => {
    if (!quiet) console.log(...args);
  };

  const posterAcc = privateKeyToAccount(POSTER_PK);
  const workerAcc = privateKeyToAccount(WORKER_PK);
  const treasuryAcc = privateKeyToAccount(TREASURY_PK);

  if (!execute) {
    log("=== SIC Escrow x Google ADK Demo (SAFE DRY-RUN DEFAULT) ===");
    log(`Poster agent address  : ${posterAcc.address}`);
    log(`Worker agent address  : ${workerAcc.address}`);
    log("No transactions broadcast because --execute (or SIC_DEMO_EXECUTE=true) was not passed.");
    return { dryRunOnly: true, poster: posterAcc.address, worker: workerAcc.address };
  }

  const { rpcUrl, close } = await startLocalJsonRpcServer();
  const adkWorker = startPersistentAdkWorker();
  const invokeAdkAgentTool = (env, role, tool, args) => adkWorker.invoke(env, role, tool, args);

  try {
    const localChain = defineChain({
      id: 31337,
      name: "Anvil Local 31337",
      nativeCurrency: { name: "Ether", symbol: "ETH", decimals: 18 },
      rpcUrls: { default: { http: [rpcUrl] } },
    });

    const pub = createPublicClient({ chain: localChain, transport: http(rpcUrl) });
    const posterWallet = createWalletClient({ account: posterAcc, chain: localChain, transport: http(rpcUrl) });

    log("=== 1. Compiling & Deploying MockUSDC + SICEscrow v0.3.0 on Local chainId 31337 ===");
    const { mockUsdc, sicEscrow } = compileContracts();

    const usdcTx = await posterWallet.deployContract({
      abi: mockUsdc.abi,
      bytecode: `0x${mockUsdc.evm.bytecode.object}`,
    });
    const usdcRcpt = await pub.waitForTransactionReceipt({ hash: usdcTx });
    const usdcAddr = usdcRcpt.contractAddress;

    const escrowTx = await posterWallet.deployContract({
      abi: sicEscrow.abi,
      bytecode: `0x${sicEscrow.evm.bytecode.object}`,
      args: [usdcAddr, treasuryAcc.address, treasuryAcc.address, 50, 60n, false],
    });
    const escrowRcpt = await pub.waitForTransactionReceipt({ hash: escrowTx });
    const escrowAddr = escrowRcpt.contractAddress;

    const mintHash = await posterWallet.writeContract({
      address: usdcAddr,
      abi: mockUsdc.abi,
      functionName: "mint",
      args: [posterAcc.address, 25_000_000n],
    });
    await pub.waitForTransactionReceipt({ hash: mintHash });

    log(`RPC endpoint          : ${rpcUrl} (chainId 31337)`);
    log(`MockUSDC deployed     : ${usdcAddr}`);
    log(`SICEscrow deployed    : ${escrowAddr} (fee=50 bps / 0.50%, reviewWindow=60s)`);
    log(`Poster agent          : ${posterAcc.address} (minted 25.000000 USDC)`);
    log(`Worker agent          : ${workerAcc.address}`);
    log(`Fee recipient/arbiter : ${treasuryAcc.address}`);

    const baseEnv = {
      SIC_RPC_URL: rpcUrl,
      SIC_ESCROW_ADDRESS: escrowAddr,
      SIC_USDC_ADDRESS: usdcAddr,
      SIC_MCP_MAX_TASK_USDC: "10",
      SIC_MAINNET: "false",
    };

    log("\n=== 2. Verifying Safe Dry-Run Guardrail via Google ADK Poster Tool (writes disabled) ===");
    const dryPreview = await invokeAdkAgentTool(
      { ...baseEnv, SIC_PRIVATE_KEY: POSTER_PK, SIC_MCP_ALLOW_WRITES: "false" },
      "poster",
      "sic_post_task",
      { spec: "Audit OpenAPI specification", amount_usdc: "4" }
    );
    log(`Dry-run preview       : dryRun=${dryPreview.dryRun}, writesEnabled=${dryPreview.writesEnabled}, feeUsdc=${dryPreview.feeUsdc}, workerNetUsdc=${dryPreview.workerNetUsdc}`);

    log("\n=== 3. Task 1: Open Bounty -> Worker Claim -> Submit -> Poster Accept (4.00 USDC) ===");
    const post1 = await invokeAdkAgentTool(
      { ...baseEnv, SIC_PRIVATE_KEY: POSTER_PK, SIC_MCP_ALLOW_WRITES: "true" },
      "poster",
      "sic_post_task",
      { spec: "Task 1: Verify JSON schema compatibility across v1 and v2", amount_usdc: "4", in_seconds: 3600 }
    );
    log(`Poster posted Task #${post1.taskId} : tx=${post1.tx} (locked ${post1.amountUsdc} USDC)`);

    const claim1 = await invokeAdkAgentTool(
      { ...baseEnv, SIC_PRIVATE_KEY: WORKER_PK, SIC_MCP_ALLOW_WRITES: "true" },
      "worker",
      "sic_claim",
      { task_id: "1" }
    );
    log(`Worker claimed Task #1: tx=${claim1.tx} | status=${claim1.status}`);

    const sub1 = await invokeAdkAgentTool(
      { ...baseEnv, SIC_PRIVATE_KEY: WORKER_PK, SIC_MCP_ALLOW_WRITES: "true" },
      "worker",
      "sic_submit",
      { task_id: "1", result: "Verified 14 endpoints; zero breaking field removals in v2." }
    );
    log(`Worker submitted #1   : tx=${sub1.tx} | status=${sub1.status}`);

    const acc1 = await invokeAdkAgentTool(
      { ...baseEnv, SIC_PRIVATE_KEY: POSTER_PK, SIC_MCP_ALLOW_WRITES: "true" },
      "poster",
      "sic_accept",
      { task_id: "1" }
    );
    log(`Poster accepted #1    : tx=${acc1.tx} | status=${acc1.status}`);

    log("\n=== 4. Task 2: Atomic postAndAssign -> Worker Submit -> Clock +65s -> Trustless Finalize (2.00 USDC) ===");
    const post2 = await invokeAdkAgentTool(
      { ...baseEnv, SIC_PRIVATE_KEY: POSTER_PK, SIC_MCP_ALLOW_WRITES: "true" },
      "poster",
      "sic_post_task",
      { spec: "Task 2: Generate deterministic CSV diff summary", amount_usdc: "2", in_seconds: 3600, worker: workerAcc.address }
    );
    log(`Poster postAndAssign #${post2.taskId}: tx=${post2.tx} (worker=${post2.worker})`);

    const sub2 = await invokeAdkAgentTool(
      { ...baseEnv, SIC_PRIVATE_KEY: WORKER_PK, SIC_MCP_ALLOW_WRITES: "true" },
      "worker",
      "sic_submit",
      { task_id: "2", result: "Summary complete: 128 rows added, 4 rows normalized." }
    );
    log(`Worker submitted #2   : tx=${sub2.tx} | status=${sub2.status}`);

    await pub.request({ method: "evm_increaseTime", params: [65] });
    await pub.request({ method: "evm_mine", params: [] });

    const fin2 = await invokeAdkAgentTool(
      { ...baseEnv, SIC_PRIVATE_KEY: WORKER_PK, SIC_MCP_ALLOW_WRITES: "true" },
      "worker",
      "sic_finalize",
      { task_id: "2" }
    );
    log(`Worker finalized #2   : tx=${fin2.tx} | status=${fin2.status}`);

    log("\n=== 4b. Task 3 (Dispute -> Arbiter 50/50 Split) & Task 4 (Unclaimed Cancel 0% Fee) ===");
    const post3 = await invokeAdkAgentTool(
      { ...baseEnv, SIC_PRIVATE_KEY: POSTER_PK, SIC_MCP_ALLOW_WRITES: "true" },
      "poster",
      "sic_post_task",
      { spec: "Task 3: Partial delivery dispute test", amount_usdc: "4", in_seconds: 3600, worker: workerAcc.address }
    );
    const sub3 = await invokeAdkAgentTool(
      { ...baseEnv, SIC_PRIVATE_KEY: WORKER_PK, SIC_MCP_ALLOW_WRITES: "true" },
      "worker",
      "sic_submit",
      { task_id: "3", result: "Partial output delivered." }
    );
    const disp3 = await invokeAdkAgentTool(
      { ...baseEnv, SIC_PRIVATE_KEY: POSTER_PK, SIC_MCP_ALLOW_WRITES: "true" },
      "poster",
      "sic_dispute",
      { task_id: "3", reason: "Half of requested endpoints covered." }
    );
    const res3 = await invokeAdkAgentTool(
      { ...baseEnv, SIC_PRIVATE_KEY: TREASURY_PK, SIC_MCP_ALLOW_WRITES: "true" },
      "arbiter",
      "sic_resolve",
      { task_id: "3", worker_share_bps: 5000 }
    );
    log(`Arbiter resolved #3   : tx=${res3.tx} | status=${res3.status} (50/50 split: 2 USDC refunded, 1.99 USDC worker, 0.01 USDC fee)`);

    const post4 = await invokeAdkAgentTool(
      { ...baseEnv, SIC_PRIVATE_KEY: POSTER_PK, SIC_MCP_ALLOW_WRITES: "true" },
      "poster",
      "sic_post_task",
      { spec: "Task 4: Unclaimed task cancellation test", amount_usdc: "3", in_seconds: 3600 }
    );
    const can4 = await invokeAdkAgentTool(
      { ...baseEnv, SIC_PRIVATE_KEY: POSTER_PK, SIC_MCP_ALLOW_WRITES: "true" },
      "poster",
      "sic_cancel",
      { task_id: "4" }
    );
    log(`Poster cancelled #${post4.taskId}  : tx=${can4.tx} | status=${can4.status} (100% refunded, 0 fee)`);

    const posterBal = await pub.readContract({ address: usdcAddr, abi: mockUsdc.abi, functionName: "balanceOf", args: [posterAcc.address] });
    const workerBal = await pub.readContract({ address: usdcAddr, abi: mockUsdc.abi, functionName: "balanceOf", args: [workerAcc.address] });
    const feeBal = await pub.readContract({ address: usdcAddr, abi: mockUsdc.abi, functionName: "balanceOf", args: [treasuryAcc.address] });

    const escrowBal = await pub.readContract({ address: usdcAddr, abi: mockUsdc.abi, functionName: "balanceOf", args: [escrowAddr] });
    const summary = {
      adkRunnerActive: Boolean(post1._adkRunner),
      dryRunVerified: dryPreview.dryRun === true,
      task1Status: acc1.status,
      task2Status: fin2.status,
      task3Status: res3.status,
      task4Status: can4.status,
      posterUsdc: formatUnitsExact(posterBal, 6),
      workerUsdc: formatUnitsExact(workerBal, 6),
      feeRecipientUsdc: formatUnitsExact(feeBal, 6),
      escrowResidualUsdc: formatUnitsExact(escrowBal, 6),
      txHashes: {
        post1: post1.tx,
        claim1: claim1.tx,
        submit1: sub1.tx,
        accept1: acc1.tx,
        post2: post2.tx,
        submit2: sub2.tx,
        finalize2: fin2.tx,
        post3: post3.tx,
        submit3: sub3.tx,
        dispute3: disp3.tx,
        resolve3: res3.tx,
        post4: post4.tx,
        cancel4: can4.tx,
      },
    };

    log("\n=== 5. Final On-Chain Settlement Balances ===");
    log(`Poster balance        : ${summary.posterUsdc} USDC (started 25, net spent 8 after 2 refund + 3 cancel)`);
    log(`Worker balance        : ${summary.workerUsdc} USDC (expected 7.960000 across Tasks 1, 2, 3)`);
    log(`Protocol fee balance  : ${summary.feeRecipientUsdc} USDC (expected 0.040000 at 50 bps)`);
    return summary;
  } finally {
    adkWorker.close();
    await close();
  }
}

const isMain = process.argv[1] && path.basename(process.argv[1]) === "run_two_agent_anvil_demo.mjs";
if (isMain) {
  const execute = process.argv.includes("--execute") || process.env.SIC_DEMO_EXECUTE === "true";
  const jsonOutIdx = process.argv.indexOf("--write-report");
  const reportPath = jsonOutIdx >= 0 ? process.argv[jsonOutIdx + 1] : null;
  runDemo({ execute })
    .then((summary) => {
      if (reportPath) {
        fs.mkdirSync(path.dirname(path.resolve(reportPath)), { recursive: true });
        fs.writeFileSync(path.resolve(reportPath), JSON.stringify(summary, null, 2) + "\n", "utf8");
      }
      process.exit(0);
    })
    .catch((err) => {
      console.error(err.message || err);
      process.exit(1);
    });
}
