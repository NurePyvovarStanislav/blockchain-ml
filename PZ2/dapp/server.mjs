import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { JsonRpcProvider, Interface, isAddress } from "ethers";
import { createIndexer } from "./indexer.mjs";

const root = dirname(fileURLToPath(import.meta.url));
const chainId = Number(process.env.DAPP_CHAIN_ID || 11155111);
const network = {
  11155111: { name: "Sepolia", rpc: "https://ethereum-sepolia-rpc.publicnode.com", explorer: "https://sepolia.etherscan.io" },
  31337: { name: "Anvil", rpc: "http://127.0.0.1:8545", explorer: null }
}[chainId];
if (!network) throw new Error("DAPP_CHAIN_ID має бути 11155111 або 31337");
const port = Number(process.env.DAPP_PORT || 5173);
if (!Number.isInteger(port) || port < 1024 || port > 65535) throw new Error("Некоректний DAPP_PORT");

const manifest = JSON.parse(await readFile(resolve(root, "../deployments", chainId + ".json"), "utf8"));
if (manifest.chainId !== chainId || !Number.isSafeInteger(manifest.deploymentBlock) ||
    !manifest.transactions?.length || !manifest.transactions.every(t => Number.isSafeInteger(t.block)) ||
    !["DAOGovernance", "GovernanceToken", "Treasury"].every(k => isAddress(manifest.contracts?.[k]))) {
  throw new Error("Некоректний файл deployments/" + chainId + ".json");
}

const files = new Map([
  ["/", ["public/index.html", "text/html; charset=utf-8"]],
  ["/app.js", ["public/app.js", "text/javascript; charset=utf-8"]],
  ["/logic.js", ["public/logic.js", "text/javascript; charset=utf-8"]],
  ["/style.css", ["public/style.css", "text/css; charset=utf-8"]],
  ["/ethers.js", ["node_modules/ethers/dist/ethers.min.js", "text/javascript; charset=utf-8"]]
]);
const interfaces = {};
for (const name of ["DAOGovernance", "GovernanceToken", "Treasury"]) {
  const path = "public/abi/" + name + ".json";
  files.set("/abi/" + name + ".json", [path, "application/json"]);
  interfaces[name] = new Interface(JSON.parse(await readFile(resolve(root, path), "utf8")));
}
const provider = new JsonRpcProvider(process.env.DAPP_RPC_URL || network.rpc, undefined, { batchMaxCount: 1 });
const index = createIndexer({ provider, manifest, interfaces, file: resolve(root, ".index-data", chainId + ".json") });
await index.load();
void index.sync();
const timer = setInterval(() => void index.sync(), 5000);

const config = { chainId, network: network.name, explorer: network.explorer, walletRpc: network.rpc,
  contracts: manifest.contracts, deploymentBlock: manifest.deploymentBlock,
  deployer: manifest.deployer, secondVoter: manifest.secondVoter };
function sendJson(res, status, body) {
  res.writeHead(status, { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" });
  res.end(JSON.stringify(body));
}
const server = createServer(async (req, res) => {
  try {
    if (!["127.0.0.1:" + port, "localhost:" + port].includes(req.headers.host)) return sendJson(res, 403, { error: "Localhost only." });
    if (req.method !== "GET") return sendJson(res, 405, { error: "Read-only service." });
    const url = new URL(req.url, "http://127.0.0.1");
    if (url.pathname === "/api/config") return sendJson(res, 200, config);
    if (url.pathname === "/api/history") {
      const offset = Number(url.searchParams.get("offset") ?? 0), limit = Number(url.searchParams.get("limit") ?? 20);
      if (!Number.isSafeInteger(offset) || !Number.isSafeInteger(limit) || offset < 0 || limit < 1 || limit > 100)
        return sendJson(res, 400, { error: "Invalid pagination." });
      return sendJson(res, 200, index.history(offset, limit));
    }
    const asset = files.get(url.pathname);
    if (!asset) return sendJson(res, 404, { error: "Not found." });
    const bytes = await readFile(resolve(root, asset[0]));
    res.writeHead(200, { "Content-Type": asset[1], "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff" });
    res.end(bytes);
  } catch (err) {
    console.error("HTTP:", err.message);
    if (!res.headersSent) sendJson(res, 500, { error: "Internal server error." }); else res.end();
  }
});
server.listen(port, "127.0.0.1", () => console.log("DAO dApp:", "http://127.0.0.1:" + port, "|", network.name, chainId));
server.on("close", () => { clearInterval(timer); provider.destroy(); });
