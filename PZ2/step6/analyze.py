"""Run Slither on production contracts and export every reported finding.
Run from PZ2: python step6/analyze.py (requires pip install slither-analyzer).
"""
from pathlib import Path
import json
import shutil
import subprocess
import os

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "step6" / "results"


def review(check, names, desc):
    # These are preliminary source-specific explanations, not automatic dismissal.
    if check == "timestamp" and ("DAOGovernance" in desc or "DAOGovernance.sol" in names):
        return ("Ручна перевірка: час використовується для фаз та timelock, а не як джерело випадковості. "
                "Залежність від моменту включення транзакції зберігається; для реального DAO потрібні достатні часові вікна.")
    if check == "low-level-calls" and "Treasury.claim" in desc:
        return ("Ручна перевірка: call потрібний для виплати ETH контрактам. Результат перевіряється; "
                "CEI та nonReentrant діють до зовнішнього виклику, а невдала виплата відкочує облік.")
    if check in {"reentrancy-eth", "reentrancy-no-eth", "reentrancy-benign", "reentrancy-events"}:
        return ("Перевірити наведений шлях викликів окремо. Для claim застосовано CEI та nonReentrant; "
                "execute змінює стан до виклику довіреної скарбниці. Це не універсальне спростування детектора.")
    if check == "solc-version":
        return ("Версія компілятора зафіксована на 0.8.28. Звірити перелік відомих помилок Solidity "
                "та їх застосовність до Cancun, optimizer=200 і фактичних конструкцій проєкту; не ігнорувати автоматично.")
    if check == "naming-convention":
        return "Перевірити конкретне ім’я та причину відхилення від стилю; саме по собі найменування не доводить вразливість."
    return "Потребує окремого ручного аналізу та рішення (виправити або аргументовано залишити)."


def main():
    exe = shutil.which("slither")
    if not exe:
        raise SystemExit("Slither not found. Run: python -m pip install slither-analyzer")
    OUT.mkdir(parents=True, exist_ok=True)
    dest = OUT / "slither.json"
    # Slither refuses to overwrite an existing JSON report; only remove this generated artifact.
    dest.unlink(missing_ok=True)
    (OUT / "slither-version.txt").write_text(subprocess.check_output([exe, "--version"], text=True), encoding="utf-8")
    args = [exe, ".", "--compile-force-framework", "foundry", "--filter-paths",
            r"node_modules|forge-std|test[/\\]", "--json", str(dest)]
    p = subprocess.run(args, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       env=dict(os.environ, NO_COLOR="1"))
    output = p.stdout.decode("utf-8", errors="replace")
    (OUT / "slither.txt").write_text(output, encoding="utf-8")
    print(output)
    if not dest.exists():
        raise SystemExit(f"No JSON produced (exit {p.returncode}). Read slither.txt; this is not a clean scan.")
    data = json.loads(dest.read_text(encoding="utf-8"))
    if not data.get("success"):
        raise SystemExit(f"Analysis failed: {data.get('error')}")
    findings = data.get("results", {}).get("detectors", [])
    lines = ["# Крок 6 — результати Slither", "", f"Кількість повідомлень: {len(findings)}.",
             "Обсяг: основні контракти, без тестових та сторонніх залежностей у звіті.",
             "Пояснення нижче попередні; остаточне рішення приймається за конкретним шляхом виконання.", ""]
    for i, f in enumerate(findings, 1):
        check = f.get("check", "unknown")
        desc = f.get("description", "")
        locations = []
        for el in f.get("elements", []):
            loc = el.get("source_mapping", {})
            file = loc.get("filename_relative") or loc.get("filename_short") or "?"
            nums = loc.get("lines", [])
            locations.append(f"{file}:{','.join(map(str, nums))} — {el.get('name', '')}")
        names = "\n".join(dict.fromkeys(locations))
        lines.extend([f"## {i}. {check} ({f.get('impact')}; {f.get('confidence')})", "", desc,
                      names, "", review(check, names, desc), ""])
    (OUT / "slither-review.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"Slither completed: {len(findings)} findings; see {dest} and slither-review.md")

if __name__ == "__main__":
    main()
