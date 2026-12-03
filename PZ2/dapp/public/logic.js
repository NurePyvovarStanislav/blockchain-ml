import { AbiCoder, keccak256, isHexString, getAddress, formatEther } from "./ethers.js";

export const PHASES = ["Commit", "Reveal", "Очікує фіналізації", "У черзі", "Відхилено", "Виконано"];
export const phaseLabel = value => PHASES[Number(value)] ?? "Невідомий стан";
export function ballotKey(chainId, dao, account, id) {
  return ["pz2-ballot", chainId, dao.toLowerCase(), account.toLowerCase(), String(id)].join(":");
}
export function commitment(chainId, dao, id, voter, support, salt) {
  if (typeof support !== "boolean" || !isHexString(salt, 32)) throw new Error("Потрібна випадкова сіль з 32 байтів.");
  return keccak256(AbiCoder.defaultAbiCoder().encode(
    ["uint256", "address", "uint256", "address", "bool", "bytes32"],
    [chainId, getAddress(dao), id, getAddress(voter), support, salt]
  ));
}
const explanations = {
  InvalidConfiguration: "Некоректна конфігурація контракту.",
  InvalidProposalInput: "Некоректні отримувач, сума або опис пропозиції.",
  ProposalNotFound: "Пропозиції з таким номером не існує.",
  EmptySnapshot: "Немає токенів для знімка голосування.",
  WrongPhase: args => "Дія недоступна: потрібно «" + phaseLabel(args[0]) + "», поточний стан «" + phaseLabel(args[1]) + "».",
  InvalidCommitment: "Некоректне зобов'язання.",
  AlreadyCommitted: "Цей акаунт уже подав зобов'язання.",
  NoVotingWeight: "На блоці знімка в акаунта не було голосів.",
  MissingCommitment: "Спочатку потрібно подати зобов'язання.",
  AlreadyRevealed: "Цей голос уже розкрито.",
  CommitmentMismatch: "Вибір або сіль не відповідають збереженому зобов'язанню.",
  TimelockActive: args => "Ще діє затримка виконання до " + new Date(Number(args[0]) * 1000).toLocaleString("uk-UA") + ".",
  InvalidPageSize: "Некоректний розмір сторінки пропозицій.",
  InvalidAddress: "Некоректна адреса.",
  ZeroAmount: "Сума має бути більшою за нуль.",
  GovernanceAlreadyBound: "Контракт скарбниці вже прив'язано.",
  NotGovernance: "Цю дію може викликати лише контракт DAO.",
  AlreadyReserved: "Виплату за цією пропозицією вже зарезервовано.",
  InsufficientAvailable: args => "Недостатньо вільних коштів: " + formatEther(args[0]) + " ETH доступно, потрібно " + formatEther(args[1]) + " ETH.",
  NothingToClaim: "Наразі немає доступної для отримання виплати.",
  PaymentFailed: "Отримувач не прийняв ETH. Виплата залишається зарезервованою.",
  AccessControlUnauthorizedAccount: "Цей акаунт не має потрібної ролі.",
  AccessControlBadConfirmation: "Потрібне правильне підтвердження ролі.",
  EnforcedPause: "Контракт призупинено адміністратором.",
  ExpectedPause: "Контракт не призупинено.",
  ReentrancyGuardReentrantCall: "Повторний вхід у функцію заблоковано.",
  InvalidInitialSupply: "Некоректна початкова емісія.",
  FutureLookup: "Запит знімка можливий тільки для минулого блока.",
  ERC20InsufficientBalance: "Недостатньо DGT для переказу.",
  ERC20InsufficientAllowance: "Недостатній дозвіл на переказ DGT.",
  ERC20InvalidReceiver: "Некоректний отримувач токенів.",
  ERC20InvalidSender: "Некоректний відправник токенів."
};
function dataCandidates(obj, seen = new Set(), depth = 0) {
  if (depth > 7 || obj == null) return [];
  if (typeof obj === "string") return isHexString(obj) && obj.length >= 10 ? [obj] : [];
  if (typeof obj !== "object" || seen.has(obj)) return [];
  seen.add(obj);
  return ["data", "error", "info", "cause", "originalError", "result", "revert"].flatMap(k => dataCandidates(obj[k], seen, depth + 1));
}
export function explainError(err, interfaces = []) {
  if (err?.code === 4001 || err?.code === "ACTION_REJECTED" || err?.info?.error?.code === 4001)
    return "Дію відхилено у гаманці.";
  if (err?.code === "INSUFFICIENT_FUNDS") return "Недостатньо тестового ETH для платежу та комісії.";
  if (err?.code === "NETWORK_ERROR" || err?.code === "SERVER_ERROR") return "Помилка мережі або RPC. Перевірте підключення.";
  const decoded = (name, args) => {
    const val = explanations[name];
    return typeof val === "function" ? val(args) : val;
  };
  if (err?.revert?.name && explanations[err.revert.name]) return decoded(err.revert.name, err.revert.args || []);
  for (const data of dataCandidates(err)) {
    for (const iface of interfaces) {
      try {
        const parsed = iface.parseError(data);
        if (parsed && explanations[parsed.name]) return decoded(parsed.name, parsed.args);
      } catch { /* not this ABI */ }
    }
  }
  if (err?.code === "CALL_EXCEPTION") return "Контракт відхилив дію. Перевірте фазу, права, баланс та параметри.";
  if (err?.code === "INVALID_ARGUMENT" || err?.code === "NUMERIC_FAULT") return "Некоректний формат адреси або числа.";
  return err?.code === undefined && err instanceof Error && !/0x[0-9a-f]{8,}/i.test(err.message)
    ? err.message : "Не вдалося виконати дію. Перевірте гаманець, мережу та параметри.";
}
