"""Fill the LR2 Word report with the verified deployment manifest and two explorer screenshots."""

import argparse
import json
import re
from decimal import Decimal
from pathlib import Path

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.shared import Cm, RGBColor
from web3 import Web3

from offchain.oracle import require
from . import sources
from .network import EXPLORER, NAMES, PAYMENT, ROOT, SEPOLIA, VAULT_WEI


def fields(data, include_proofs=False):
    require(data["chainId"] == SEPOLIA, "Expected Sepolia")
    result = data["result"]
    checks = dict(state="Executed", rawFor=400, rawAgainst=600, adjustedFor=400,
                  adjustedAgainst=150, marks=2, paymentWei=PAYMENT, treasuryWei=VAULT_WEI-PAYMENT)
    require(all(result.get(k) == v for k, v in checks.items()), "Unexpected scenario result")
    txs = data["transactions"]
    required = {"deploy." + name for name in NAMES}
    required.update(("bind.Treasury", "bind.SybilRegistry", "registerModel", "setActiveModelVersion", "deposit"))
    for actor in ("alice", "bob", "carol"):
        required.update(("transfer." + actor, "fund." + actor))
    required.add("fund.oracle")
    prefix = f"p{data['proposalId']}."
    required.update(prefix + op for op in ("propose", "beginAnalysis", "submitMarks",
                                         "completeAnalysis", "finalize", "execute", "claim"))
    required.update(prefix + op + "." + actor for op in ("commit", "reveal")
                    for actor in ("alice", "bob", "carol"))
    require(required <= txs.keys() and txs[prefix + "submitMarks"]["role"] == "oracle"
            and txs[prefix + "claim"]["role"] == "alice", "Incomplete public scenario")
    require(sum(v["gasUsed"] for v in txs.values()) == data["totalGas"]
            and sum(v["feeWei"] for v in txs.values()) == data["totalFeeWei"], "Inconsistent totals")
    require(len({v["hash"] for v in txs.values()}) == len(txs) and
            all(re.fullmatch(r"0x[0-9a-fA-F]{64}", v["hash"]) and v["block"] > 0
                and v["gasUsed"] > 0 for v in txs.values()), "Invalid receipts")
    out = {}
    for i, name in enumerate(NAMES):
        item = data["contracts"][name]
        addr = item["address"]
        creation = txs["deploy." + name]
        require(item["verified"] is True and Web3.is_checksum_address(addr)
                and (item["block"], item["tx"]) == (creation["block"], creation["hash"]),
                "Missing verification or deployment receipt for " + name)
        proof = item.get("verification", {})
        method = proof.get("provider")
        require(proof.get("creationInputChecked") is True and proof.get("runtimeChecked") is True
                and ((method == "Etherscan" and proof.get("etherscan") == "verified")
                     or (method == "Sourcify" and proof.get("runtimeMatch") in sources.MATCHES)),
                f"Missing source evidence for {name}. Run the updated verifier first")
        url = sources.source_url(addr, method)
        if include_proofs:
            out[f"proof{i}"] = (sources.label(proof), url)
        out[f"address{i}"] = (addr, f"{EXPLORER}/address/{addr}#code" if include_proofs else url)
        out[f"block{i}"] = (str(item["block"]), EXPLORER + "/tx/" + item["tx"])
    pid = data["proposalId"]
    for op in ("propose", "submitMarks", "execute", "claim"):
        tx = txs[f"p{pid}.{op}"]
        h = tx["hash"]
        out[op] = (h[:16] + "…" + h[-12:], EXPLORER + "/tx/" + h)
        out[op+"Block"] = (str(tx["block"]), None)
    gas = f'{data["totalGas"]:,}'.replace(",", "\u00a0")
    fee = format(Decimal(data["totalFeeWei"]) / 10**18, "f").rstrip("0").rstrip(".").replace(".", ",")
    providers = {c["verification"]["provider"] for c in data["contracts"].values()}
    names = " та ".join(sorted(providers))
    out["run"] = (f"Код чотирьох контрактів підтверджено через {names}. "
                  f"Для пропозиції № {pid} отримано стан Executed. За квитанціями всього запуску "
                  f"({len(txs)} транзакцій) витрачено {gas} одиниць газу. Комісії становили {fee} тестового ETH "
                  "без урахування переказів між адресами.", None)
    out["conclusion"] = (f"У Sepolia оракул передав дві позначки для пропозиції № {pid}. "
                         "Після коригування підсумок становив 400 проти 150 DGT. "
                         "Виплату 0,0001 тестового ETH підтверджено подією PaymentClaimed.", None)
    out["checked"] = ("4 контракти верифіковано. Адреси та транзакції наведено в README і табл. 25–26.", None)
    return out


def fill(source, marks, claim, manifest, output):
    require(source.is_file() and source.suffix.lower() == ".docx", "Use LR2_Step8_End.docx or the original LR2_Report.docx")
    require(not output.exists(), f"Refusing to overwrite {output}. Move the previous result first.")
    for image in (marks, claim):
        require(image.is_file() and image.suffix.lower() in (".png", ".jpg", ".jpeg"),
                "Provide both Etherscan screenshots as PNG or JPEG")
    require(marks.read_bytes() != claim.read_bytes(), "Provide two different transaction screenshots")
    require(manifest.is_file(), "Complete python -m step8 verify first")
    doc = Document(source)
    data = json.loads(manifest.read_bytes())
    proofs = bool(doc._element.xpath('.//w:bookmarkStart[@w:name="LR2slot_proof0"]'))
    values = fields(data, proofs)
    pictures = {"marksImage": marks, "claimImage": claim}
    paragraphs = list(doc.paragraphs) + [p for t in doc.tables for row in t.rows
                                         for cell in row.cells for p in cell.paragraphs]
    seen = set()
    for p in paragraphs:
        bookmarks = p._p.xpath('./w:bookmarkStart')
        for b in bookmarks:
            name = b.get(qn("w:name"), "")
            if not name.startswith("LR2slot_"):
                continue
            tag = name[8:]
            require(tag not in seen and tag in (values.keys() | pictures.keys()), "Unexpected field " + tag)
            seen.add(tag)
            require(p.runs, "Empty report field " + tag)
            if proofs and tag.startswith("address"):
                require(p.text.strip().lower() == values[tag][0].lower(),
                        "Template and deployment have different addresses")
            r = p.runs[0]
            for old in p.runs[1:]:
                p._p.remove(old._r)
            r.clear()
            r.font.highlight_color = None
            if tag in pictures:
                shape = r.add_picture(str(pictures[tag]), width=Cm(16.4))
                if shape.height > Cm(9.3):
                    shape.width = round(shape.width * Cm(9.3) / shape.height)
                    shape.height = Cm(9.3)
            else:
                r.text, url = values[tag]
                if url:
                    a = OxmlElement("w:hyperlink")
                    a.set(qn("r:id"), doc.part.relate_to(url, RT.HYPERLINK, is_external=True))
                    r.underline = True
                    r.font.color.rgb = RGBColor.from_string("164C67")
                    p._p.insert(p._p.index(r._r), a)
                    a.append(r._r)
            for end in p._p.xpath('./w:bookmarkEnd'):
                if end.get(qn("w:id")) == b.get(qn("w:id")):
                    p._p.remove(end)
            p._p.remove(b)
    require(seen == values.keys() | pictures.keys(), "Missing report fields. Use the unedited template.")
    doc.save(output)
    print("Created", output)
    print("Check both transaction screenshots and page breaks in Word before submission.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("source", "marks", "claim"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    try:
        fill(args.source, args.marks, args.claim, ROOT / "deployments/11155111.json",
             args.source.with_name("LR2_Step8_End_FILLED.docx" if "Step8_End" in args.source.stem else "LR2_FINAL.docx"))
    except (OSError, KeyError, ValueError) as exc:
        parser.error(str(exc))
