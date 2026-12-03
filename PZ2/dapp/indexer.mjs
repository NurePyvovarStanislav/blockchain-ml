// Read-only event index. The wallet never interacts with this service to sign.
import { mkdir, readFile, writeFile, rename } from "node:fs/promises";
import { dirname } from "node:path";

export function createIndexer({ provider, manifest, interfaces, file, chunkSize = 500 }) {
  const contracts = Object.entries(manifest.contracts);
  const firstBlock = Math.min(manifest.deploymentBlock, ...manifest.transactions.map(tx => tx.block));
  const identity = JSON.stringify([manifest.chainId, firstBlock, ...contracts]);
  const fresh = () => ({ identity, through: firstBlock - 1, anchor: null, events: [] });
  let data = fresh(), phase = "starting", error = null, current = null, running = null;
  async function load() {
    try {
      const previous = JSON.parse(await readFile(file, "utf8"));
      if (previous.identity === identity && Array.isArray(previous.events)) data = previous;
    } catch (err) {
      if (err.code !== "ENOENT" && !(err instanceof SyntaxError)) throw err;
    }
  }
  async function save(next) {
    await mkdir(dirname(file), { recursive: true });
    await writeFile(file + ".tmp", JSON.stringify(next, null, 2));
    await rename(file + ".tmp", file);
    data = next;
  }
  async function doSync() {
    phase = "syncing";
    error = null;
    try {
      const chain = await provider.getNetwork();
      if (Number(chain.chainId) !== manifest.chainId) throw new Error("RPC мережа не відповідає файлу розгортання.");
      const head = Number(BigInt(await provider.send("eth_blockNumber", [])));
      current = head;
      if (head < manifest.deploymentBlock) throw new Error("Розгортання відсутнє на цьому вузлі. Для Anvil розгорніть контракти повторно.");
      if (data.anchor) {
        const anchor = data.through <= head ? await provider.getBlock(data.through) : null;
        if (!anchor || anchor.hash !== data.anchor) await save(fresh()); // chain reset/reorg
      }
      for (const [, address] of contracts) {
        if (await provider.getCode(address) === "0x") throw new Error("Контракт відсутній за адресою " + address);
      }
      let start = data.through + 1;
      while (start <= head) {
        const end = Math.min(head, start + chunkSize - 1);
        const before = await provider.getBlock(end);
        const logs = await provider.getLogs({ address: contracts.map(([, a]) => a), fromBlock: start, toBlock: end });
        const after = await provider.getBlock(end);
        if (!before || !after || before.hash !== after.hash) throw new Error("Ланцюг змінився під час індексації; буде повторна спроба.");
        const found = [];
        for (const log of logs) {
          if (log.removed) continue;
          const contract = contracts.find(([, a]) => a.toLowerCase() === log.address.toLowerCase())?.[0];
          if (!contract) continue;
          const event = interfaces[contract].parseLog({ topics: log.topics, data: log.data });
          if (!event) continue;
          const args = Object.fromEntries(event.fragment.inputs.map((input, i) => [
            input.name || String(i), typeof event.args[i] === "bigint" ? event.args[i].toString() : event.args[i]
          ]));
          found.push({ contract, name: event.name, args, block: log.blockNumber, index: log.index, transaction: log.transactionHash });
        }
        const unique = new Map([...data.events, ...found].map(e => [e.transaction + ":" + e.index, e]));
        const events = [...unique.values()].sort((a, b) => a.block - b.block || a.index - b.index);
        await save({ identity, through: end, anchor: after.hash, events });
        start = end + 1;
      }
      phase = "ready";
    } catch (err) {
      phase = "error";
      error = err.shortMessage || err.message || "Помилка RPC";
      console.warn("Indexer:", error);
    }
  }
  function sync() {
    if (!running) running = doSync().finally(() => { running = null; });
    return running;
  }
  function history(offset = 0, limit = 20) {
    return {
      phase, error, head: current, indexedThrough: data.through, firstBlock, total: data.events.length,
      items: data.events.slice().reverse().slice(offset, offset + limit)
    };
  }
  return { load, sync, history };
}
