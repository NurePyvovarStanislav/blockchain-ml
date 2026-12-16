"""Public, allow-listed evidence. No passwords, key material, salts or RPC URLs."""

import getpass
import json
import os
import subprocess
import time
from urllib import parse, request

from web3 import Web3

from offchain.oracle import require
from .rpc import stage
from . import sources
from .network import ROOT, EXPLORER, SEPOLIA, NAMES, write_json, write_file

START = "<!-- LR2-SEPOLIA-START -->"
END = "<!-- LR2-SEPOLIA-END -->"


def audit(w, state):
    """Re-read each successful receipt and check it still belongs to the same block."""
    require(w.eth.chain_id == state["chainId"], "Wrong network for evidence")
    for k, tx in state["tx"].items():
        stage(w, "audit " + k)
        r = w.eth.get_transaction_receipt(tx["hash"])
        require(r.status == 1 and r.blockNumber == tx["block"] and Web3.to_hex(r.blockHash) == tx["blockHash"]
                and r.gasUsed == tx["gasUsed"] and r.gasUsed * r.effectiveGasPrice == tx["feeWei"]
                and r["from"] == state["roles"][tx["role"]], f"Receipt mismatch for {k}")
    for name in NAMES:
        info = state["contracts"][name]
        require(w.eth.get_transaction_receipt(info["tx"]).contractAddress == info["address"]
                and Web3.to_hex(Web3.keccak(w.eth.get_code(info["address"]))) == info["runtimeHash"],
                "Contract address or runtime code mismatch: " + name)


def publish(state, destination):
    is_public = state["chainId"] == SEPOLIA
    data = {k: state[k] for k in ("chainId", "proposalId", "roles", "hashes", "result")}
    data["contracts"] = {}
    for name in NAMES:
        item = state["contracts"][name]
        entry = {k: item[k] for k in ("address", "block", "tx", "runtimeHash")}
        if is_public:
            entry.update(verified=bool(item.get("verified")), url=f"{EXPLORER}/address/{item['address']}#code")
            if item.get("verification"):
                entry["verification"] = item["verification"]
        data["contracts"][name] = entry
    fields = ("role", "hash", "block", "blockHash", "gasUsed", "feeWei", "valueWei")
    data["transactions"] = {k: {f: t[f] for f in fields} for k, t in state["tx"].items()}
    data["totalGas"] = sum(t["gasUsed"] for t in data["transactions"].values())
    data["totalFeeWei"] = sum(t["feeWei"] for t in data["transactions"].values())
    write_json(destination, data)
    print(f"PUBLIC RESULTS | {len(data['transactions'])} tx | {data['totalGas']} gas | {destination.name}")
    if is_public:
        for action in ("submitMarks", "execute", "claim"):
            tx = data["transactions"][f"p{data['proposalId']}.{action}"]
            print(action, EXPLORER + "/tx/" + tx["hash"])
    return data


def explorer_source(address, key):
    query = parse.urlencode(dict(chainid=SEPOLIA, module="contract", action="getsourcecode",
                                 address=address, apikey=key))
    try:
        with request.urlopen("https://api.etherscan.io/v2/api?" + query, timeout=30) as res:
            reply = json.load(res)
    except (OSError, ValueError) as exc:
        raise ValueError("Etherscan API unavailable. Retry verification only.") from exc
    require(reply.get("status") == "1" and isinstance(reply.get("result"), list) and reply["result"],
            "Etherscan did not return source information. Check the API key or usage limit.")
    return reply["result"][0]


def verify_command(name, info):
    return ["forge", "verify-contract", info["address"], f"src/{name}.sol:{name}",
            "--verifier", "etherscan", "--chain", str(SEPOLIA), "--compiler-version", "v0.8.28+commit.7893614a",
            "--num-of-optimizations", "200", "--evm-version", "cancun",
            "--constructor-args", info["constructorArgs"]]


def verify(w, work, sourcify_only=False):
    path = work / "progress.json"
    require(path.is_file(), "Complete the Sepolia run first")
    state = json.loads(path.read_bytes())
    require(state["chainId"] == SEPOLIA and state.get("result", {}).get("state") == "Executed",
            "Finish the Sepolia scenario first")
    audit(w, state)
    sources.rebuild(w, state)
    key = None
    if not sourcify_only:
        key = getpass.getpass("New Etherscan API key (hidden), or Enter for Sourcify only: ").strip()
    verified = {}
    for name in NAMES:
        info = state["contracts"][name]
        info.pop("verified", None)
        info.pop("verification", None)
        print(f"{name}  {EXPLORER}/address/{info['address']}#code", flush=True)
        try:
            proof = sources.confirm(name, info, key, explorer_source, verify_command)
        except ValueError as exc:
            print(f"UNCONFIRMED | {name} | {exc}", flush=True)
            continue
        verified[name] = proof
        info.update(verified=True, verification=proof)
        print("SOURCE OK |", name, "|", sources.label(proof), "|", proof["sourceUrl"], flush=True)
        time.sleep(0.5)
    # Keep the original transaction journal unchanged even if a provider is down.
    write_json(work / "verification.json", {"chainId": SEPOLIA, "confirmed": verified})
    require(len(verified) == len(NAMES),
            f"Verified {len(verified)}/4. Retry verify only. No deployment or vote needed")
    target = ROOT / "deployments" / "11155111.json"
    report = publish(state, target)
    update_readme(ROOT / "README.md", report)
    print("VERIFIED 4/4 | deployments/11155111.json and README.md updated")


def update_readme(path, report):
    require(report["chainId"] == SEPOLIA and all(report["contracts"][n]["verified"] for n in NAMES),
            "Only confirmed Sepolia deployments belong in README")
    s = path.read_text(encoding="utf-8")
    require(s.count(START) == s.count(END) == 1, "Missing README markers")
    s = s.replace("Введіть ключ Etherscan у прихованому запиті або використайте вже встановлену змінну `ETHERSCAN_API_KEY`.",
                  "Для перевірки в Etherscan введіть ключ у прихованому запиті. "
                  "Без ключа виконайте `python -m step8 verify --sourcify`. "
                  "Якщо Etherscan повідомляє про Similar Match, скрипт окремо перевіряє цю адресу в Sourcify. "
                  "За відсутності запису сервісу може бути надіслано вихідні файли контракту. "
                  "Перевірка не створює транзакцій.")
    s = s.replace("LR2_Report.docx", "LR2_Step8_End_v2.docx").replace("LR2_FINAL.docx", "LR2_Step8_End_FILLED.docx")
    lines = [START, "### Sepolia (11155111)", "", "| Контракт | Адреса в Etherscan | Верифікація коду |",
             "|---|---|---|"]
    for name in NAMES:
        r = report["contracts"][name]
        proof = r["verification"]
        note = " (Etherscan – Similar Match)" if proof["etherscan"] == "similar" else ""
        lines.append(f"| {name} | [`{r['address']}`]({r['url']}) | "
                     f"[{sources.label(proof)}]({proof['sourceUrl']}){note} |")
    lines += ["", "Для кожної адреси звірено вхідні дані транзакції розгортання, аргументи конструктора "
              "та виконуваний код. Для Sourcify вказано тип збігу виконуваного коду. "
              "Докладні результати наведено у файлі deployments/11155111.json."]
    prefix = f"p{report['proposalId']}."
    lines += ["", "Підтверджені транзакції", ""]
    for act in ("propose", "beginAnalysis", "submitMarks", "completeAnalysis", "finalize", "execute", "claim"):
        h = report["transactions"][prefix + act]["hash"]
        lines.append(f"- [{act} – {h}]({EXPLORER}/tx/{h})")
    lines += ["", "[Адреси, витрати газу, хеші та підсумки](deployments/11155111.json)", END]
    new = s[:s.index(START)] + "\n".join(lines) + s[s.index(END)+len(END):]
    write_file(path, new.encode("utf-8"))
