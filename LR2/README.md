# ЛР2 — Реалізація блокчейн-частини DAO

Крок 2. Контракти. Основа: специфікація ЛР1 (розд. 2.5.8–2.5.10) та PZ2, коміт `d68525e860c94a00796502f49976f65110a18bd0`. Каталоги PZ2 і LR1 не змінюються.

## Склад

- `src/GovernanceToken.sol` — ERC-20 із фіксованою емісією та історичними балансами; без змін відносно ПЗ2.
- `src/Treasury.sol` — резервування і pull-payment, CEI, ReentrancyGuard, Pausable, BitMaps; без змін відносно ПЗ2.
- `src/DAOGovernance.sol` — розширені фази, фіксована версія моделі, початкові та скориговані підсумки, протокол аналізу, ротація оракула.
- `src/SybilRegistry.sol` — незмінні хеші версій моделей, активна версія, позначки груп у межах пропозиції.
- `test/Step2.t.sol` — 12 початкових приймальних тестів, зокрема контрольний сценарій із 30 позначками. Повний набір, покриття та інваріанти — крок 5.

## Підготовка (PowerShell, з каталогу LR2)

Використовуються наявні Foundry та Node.js. Нове Python-середовище не потрібне. Якщо залежності вже встановлені у PZ2, їх можна скопіювати:

```powershell
if (!(Test-Path node_modules/@openzeppelin/contracts/package.json)) {
    if (Test-Path ../PZ2/node_modules/@openzeppelin/contracts/package.json) {
        New-Item -ItemType Directory -Force node_modules/@openzeppelin | Out-Null
        Copy-Item ../PZ2/node_modules/@openzeppelin/contracts node_modules/@openzeppelin/contracts -Recurse
    } else { npm ci }
}
if (!(Test-Path lib/forge-std/src/Test.sol)) {
    if (Test-Path ../PZ2/lib/forge-std/src/Test.sol) {
        New-Item -ItemType Directory -Force lib | Out-Null
        Copy-Item ../PZ2/lib/forge-std lib/forge-std -Recurse
    } else { forge install foundry-rs/forge-std@v1.9.7 --no-git }
}
forge build --force
forge test --match-contract LR2Step2Test -vv
```

Контрольний запуск виконано з Forge 1.10.1, Solidity 0.8.28, EVM Cancun, оптимізатором на 200 запусків, OpenZeppelin Contracts 5.2.0 і forge-std 1.9.7. До Git не додавайте `node_modules`, `lib`, `out`, `cache`, `.env` і приватні ключі.

## Перевірка кроку 2

Пройдено всі 12 тестів, помилок і пропусків немає. Окремий запуск контрольного сценарію в локальній EVM не потребує RPC або гаманця.

```powershell
forge test --match-test testDemo30CorrectsOutcomeAndPays -vv
```

У журналі видно 32 розкриті голоси, 30 позначок, кворум 200 DGT, первинний підсумок 400 проти 600 DGT та скоригований підсумок 400 проти 240 DGT. Після затримки отримувач забирає 0,1 ETH з тестової скарбниці. Значення `gas` біля назви тесту охоплює весь тест з перевірками. Для оцінки окремих операцій потрібні окремі вимірювання.

У тестах SHA-256 обчислюється до `vm.prank` та `vm.expectRevert`. Виклик прекомпільованого контракту SHA-256 під час підготовки аргументів міг перехопити одноразову підміну відправника або перевірку відмови. Для повторно використовуваних хешів застосовано `immutable`.

### Попередження Forge

У контрольній збірці залишено увімкненими всі перевірки лінтера. Повний статичний аналіз передбачено на кроці 6.

| Перевірка | Кількість | Пояснення |
| --- | ---: | --- |
| `missing-events-access-control` | 1 | Після заміни ролі DAO генерує `OracleReplaced(previous, next)`. Тест ротації перевіряє відправника події та обидві адреси. |
| `block-timestamp` | 4 | Час блока визначає межі Commit, Reveal, Analysis і Timelock. Транзакція біля межі може потрапити в наступну фазу. |
| `calls-loop` | 1 | Пакет обмежено 30 записами. Для кожного викликається один і той самий реєстр за незмінною адресою. |
| `require-revert-in-loop` | 2 | Некоректна адреса, група або нерозкритий голос скасовують увесь пакет. Тест дубліката перевіряє відкат обох контрактів. |
| `reentrancy-events` | 1 | `VoteAdjusted` іде після успішного `recordFlag`. У цій реалізації реєстр не викликає інші контракти. Порядок подій залежить від коду прив’язаного реєстру. |
| `reentrancy-eth` | 1 | `claim` застосовує `nonReentrant`, оновлює резерв до виклику отримувача та перевіряє результат переказу. Відмова отримувача відкочує транзакцію. |

## Протокол контрактів

Розгортання: Token → Treasury → Registry → DAO; після цього `bindGovernance` у Treasury і Registry, реєстрація та активація моделі, розподіл токенів, поповнення Treasury. Пропозиція створюється після блока розподілу.

Стани (`state(id)`): 0 Commit, 1 Reveal, 2 AwaitingAnalysis, 3 AwaitingFinalization, 4 Queued, 5 Rejected, 6 Executed, 7 Expired. `getProposal().outcome` — внутрішній зафіксований результат, а не ефективна фаза; для фази використовувати `state(id)`. Expired виникає без додаткової транзакції, якщо аналіз не закрито до `analysisEnd`. Успішно закритий аналіз можна фіналізувати пізніше.

Оракул надсилає `beginAnalysis(id, version, dataHash, reportHash, marksHash, count)`, пакети `submitMarks(id, voters, groupIds)` по 1–30 пар та `completeAnalysis(id)`. Початкові підсумки залишаються незмінними; кожна позначка зменшує тільки скориговану вагу відповідного голосу до `floor(weight / 4)`. Кворум залишається 20% історичної емісії.

`dataHash` та `reportHash` — SHA-256 точних байтів файлів; `modelHash` — SHA-256 артефакту. Для впорядкованого списку позначок:

```
h0 = keccak256(abi.encode(chainId, dao, id, version, dataHash, reportHash, count))
hj = keccak256(abi.encode(h_previous, voter, groupId))
marksHash = h_last
```

Для нульової кількості позначок `marksHash = h0`. Сортування за числовим значенням адреси виконується поза ланцюгом; контракт перевіряє унікальність і відповідність зафіксованій послідовності. Звіт не включає власний `reportHash` або залежний від нього `marksHash`. Хеші не підтверджують правильність класифікації. Заглушка та SQLite реалізуються на наступних кроках.

`replaceOracle` атомарно відкликає попередню роль і призначає нову адресу; прямі grant/revoke для ORACLE_ROLE заборонено. Відмова від власної ролі блокує аналіз до заміни. Пауза DAO блокує створення, аналіз, виконання, не блокує голосування чи фіналізацію; пауза Treasury окремо блокує резервування та claim. Дедлайни не продовжуються.

Контрольний тест використовує локальні тестові адреси й детерміновані позначки; це перевірка контрактів, а не оцінка ML. На кроці 8 повний сценарій пов'язується з demo30 ЛР1 на Anvil, а Sepolia — з контрольованими тестовими гаманцями.
