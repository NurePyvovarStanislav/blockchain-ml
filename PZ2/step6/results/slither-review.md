# Крок 6 — результати Slither

Кількість повідомлень: 8.
Обсяг: основні контракти, без тестових та сторонніх залежностей у звіті.
Пояснення нижче попередні; остаточне рішення приймається за конкретним шляхом виконання.

## 1. incorrect-equality (Medium; High)

DAOGovernance.propose(address,uint256,string) (src/DAOGovernance.sol#103-124) uses a dangerous strict equality:
	- block.number == 0 (src/DAOGovernance.sol#109)

src/DAOGovernance.sol:103,104,105,106,107,108,109,110,111,112,113,114,115,116,117,118,119,120,121,122,123,124 — propose
src/DAOGovernance.sol:109 — block.number == 0

Потребує окремого ручного аналізу та рішення (виправити або аргументовано залишити).

## 2. incorrect-equality (Medium; High)

DAOGovernance.propose(address,uint256,string) (src/DAOGovernance.sol#103-124) uses a dangerous strict equality:
	- supply == 0 (src/DAOGovernance.sol#112)

src/DAOGovernance.sol:103,104,105,106,107,108,109,110,111,112,113,114,115,116,117,118,119,120,121,122,123,124 — propose
src/DAOGovernance.sol:112 — supply == 0

Потребує окремого ручного аналізу та рішення (виправити або аргументовано залишити).

## 3. unused-return (Medium; Medium)

GovernanceToken._update(address,address,uint256) (src/GovernanceToken.sol#41-49) ignores return value by _balancesAt[to].push(key,SafeCast.toUint208(balanceOf(to))) (src/GovernanceToken.sol#45)

src/GovernanceToken.sol:41,42,43,44,45,46,47,48,49 — _update
src/GovernanceToken.sol:45 — _balancesAt[to].push(key,SafeCast.toUint208(balanceOf(to)))

Потребує окремого ручного аналізу та рішення (виправити або аргументовано залишити).

## 4. unused-return (Medium; Medium)

GovernanceToken._update(address,address,uint256) (src/GovernanceToken.sol#41-49) ignores return value by _balancesAt[from].push(key,SafeCast.toUint208(balanceOf(from))) (src/GovernanceToken.sol#44)

src/GovernanceToken.sol:41,42,43,44,45,46,47,48,49 — _update
src/GovernanceToken.sol:44 — _balancesAt[from].push(key,SafeCast.toUint208(balanceOf(from)))

Потребує окремого ручного аналізу та рішення (виправити або аргументовано залишити).

## 5. unused-return (Medium; Medium)

GovernanceToken._update(address,address,uint256) (src/GovernanceToken.sol#41-49) ignores return value by _supplyAt.push(key,SafeCast.toUint208(totalSupply())) (src/GovernanceToken.sol#47)

src/GovernanceToken.sol:41,42,43,44,45,46,47,48,49 — _update
src/GovernanceToken.sol:47 — _supplyAt.push(key,SafeCast.toUint208(totalSupply()))

Потребує окремого ручного аналізу та рішення (виправити або аргументовано залишити).

## 6. timestamp (Low; Medium)

DAOGovernance._state(DAOGovernance.StoredProposal) (src/DAOGovernance.sol#136-141) uses timestamp for comparisons
	Dangerous comparisons:
	- block.timestamp < p.commitEnd (src/DAOGovernance.sol#138)
	- block.timestamp < p.revealEnd (src/DAOGovernance.sol#139)

src/DAOGovernance.sol:136,137,138,139,140,141 — _state
src/DAOGovernance.sol:138 — block.timestamp < p.commitEnd
src/DAOGovernance.sol:139 — block.timestamp < p.revealEnd

Ручна перевірка: час використовується для фаз та timelock, а не як джерело випадковості. Залежність від моменту включення транзакції зберігається; для реального DAO потрібні достатні часові вікна.

## 7. timestamp (Low; Medium)

DAOGovernance.execute(uint256) (src/DAOGovernance.sol#234-242) uses timestamp for comparisons
	Dangerous comparisons:
	- block.timestamp < p.readyAt (src/DAOGovernance.sol#237)

src/DAOGovernance.sol:234,235,236,237,238,239,240,241,242 — execute
src/DAOGovernance.sol:237 — block.timestamp < p.readyAt

Ручна перевірка: час використовується для фаз та timelock, а не як джерело випадковості. Залежність від моменту включення транзакції зберігається; для реального DAO потрібні достатні часові вікна.

## 8. low-level-calls (Informational; High)

Low level call in Treasury.claim() (src/Treasury.sol#88-97):
	- (success,None) = address(msg.sender).call{value: amount}() (src/Treasury.sol#95)

src/Treasury.sol:88,89,90,91,92,93,94,95,96,97 — claim
src/Treasury.sol:95 — (success,None) = address(msg.sender).call{value: amount}()

Ручна перевірка: call потрібний для виплати ETH контрактам. Результат перевіряється; CEI та nonReentrant діють до зовнішнього виклику, а невдала виплата відкочує облік.
