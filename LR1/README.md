# Sybil-aware DAO: Голосування з виявленням пов'язаних адрес (ЛР1)

Проєкт із дисципліни **«Технологія блокчейн та машинне навчання»** (ХНУРЕ, гр. ПЗПІ-23-9, Пивовар С. Є.).  
Система поєднує двофазне голосування DAO (`Commit–Reveal`) на базі смарт-контрактів Ethereum із позаланцюговим ML-аналізом (класифікація + кластеризація) для виявлення Sybil-груп і коригування ваги голосів до фіналізації рішення.

## Структура репозиторію

* `PZ1/`, `PZ2/` — попередні практичні роботи (базова система голосування `GovernanceToken`, `DAOGovernance`, `Treasury`, взята за технічну основу).
* `LR1/` — поточний етап (аналіз предметної області, проєктування, підготовка даних та EDA):
  * `data/synthetic/` — синтетичний датасет (6 000 адрес, перекази, голоси, джерела, ознаки, мітки та `manifest.json` із SHA-256).
  * `data/snapshot/` — вибірка реальних голосувань простору `ens.eth` із Snapshot Hub GraphQL API.
  * `scripts/` — скрипти генерації (`generate.py`), завантаження Snapshot (`fetch_snapshot.py`), перевірки цілісності (`check_data.py`, `test_snapshot.py`) та збірки ноутбука (`build_notebook.py`).
  * `notebooks/01_eda.ipynb` — виконаний первинний аналіз даних (EDA).
  * `results/` — згенеровані графіки (`01_balance.png` — `10_snapshot_delay.png`) та зведені JSON-звіти.
  * `requirements-step6.txt` — зафіксовані залежності Python.
  * `.env.example` — шаблон змінних середовища для майбутнього індексатора, оракула та деплою.
* `LR2/` *(заплановано)* — смарт-контракти (`GovernanceToken`, `DAOGovernance`, `Treasury`, `SybilRegistry`), тести Foundry, оптимізація газу та розгортання в Anvil / Sepolia.
* `LR3/` *(заплановано)* — конвеєр навчання ML-моделей (`Baseline`, `LR`, `RF` + `DBSCAN`/`HDBSCAN`), Python worker (індексатор + оракул), FastAPI та вебінтерфейс (dApp).
* `LR4/` *(заплановано)* — експериментальні дослідження, вимірювання газу, затримок, якості ML та моделювання атак/відмов.

## Швидкий старт (відтворення результатів ЛР1)

1. Активуйте віртуальне середовище Python та встановіть залежності:
   ```bash
   python -m venv .venv
   # Windows:
   .venv\Scripts\activate
   # Linux/macOS:
   source .venv/bin/activate

   pip install -r requirements-step6.txt
   ```

2. Скопіюйте шаблон налаштувань (для локального EDA секрети не потрібні):
   ```bash
   cp .env.example .env
   ```

3. Перевірте цілісність даних та запустіть генерацію ноутбука й графіків:
   ```bash
   python scripts/check_data.py
   python scripts/test_snapshot.py
   python scripts/build_notebook.py
   ```
   Детальний опис кроків відтворення даних див. у [README_step6.md](README_step6.md).
