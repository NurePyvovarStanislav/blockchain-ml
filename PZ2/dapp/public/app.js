import { BrowserProvider, Contract, Interface, ZeroAddress, ZeroHash, getAddress,
  parseEther, formatEther, randomBytes, hexlify, id as hashId, toBeHex } from "./ethers.js";
import { ballotKey, commitment, phaseLabel, explainError } from "./logic.js";

const $ = id => document.getElementById(id);
const set = (key, value) => { $(key).textContent = String(value); };
const element = (tag, value, klass) => { const n = document.createElement(tag); if (value !== undefined) n.textContent = value; if (klass) n.className = klass; return n; };
const short = x => x ? x.slice(0, 8) + "…" + x.slice(-6) : "—";
const amount = x => formatEther(x);
const date = x => Number(x) ? new Date(Number(x) * 1000).toLocaleString("uk-UA") : "—";
const pageSize = 5, historySize = 10;
const PROPOSER = hashId("PROPOSER_ROLE"), PAUSER = hashId("PAUSER_ROLE");
let config, abis, interfaces, wallet, provider, contracts, account = "", chain = 0;
let count = 0, offset = 0, selected = null, state = null, detail = null, epoch = 0, busy = false;
let stateFlight = false, stateAgain = false, historyFlight = false, historyOffset = 0, historyTotal = 0;
let secretBound = "";
const announced = new Map();
window.addEventListener("eip6963:announceProvider", e => {
  if (e.detail?.provider && e.detail?.info?.rdns) announced.set(e.detail.info.rdns, e.detail.provider);
});
window.dispatchEvent(new Event("eip6963:requestProvider"));
function metaMask() {
  return announced.get("io.metamask") ||
    window.ethereum?.providers?.find(p => p.isMetaMask && !p.isRabby) ||
    (window.ethereum?.isMetaMask && !window.ethereum?.isRabby ? window.ethereum : null);
}
async function getJSON(url) {
  const res = await fetch(url, { cache: "no-store" });
  if (!res.ok) throw new Error("Не вдалося отримати дані від локального сервісу.");
  return res.json();
}
function notice(message, kind = "") { set("notice", message); $("notice").className = "notice " + kind; }
function txStatus(message, kind = "", txHash = "", extra = "") {
  set("tx-status", message); $("tx-status").className = "notice " + kind;
  $("tx-hash").replaceChildren();
  if (txHash) $("tx-hash").append(explorerLink(txHash, "tx", txHash));
  set("tx-info", extra);
}
function explorerLink(value, type, label) {
  if (!config.explorer) return element("span", label);
  const a = element("a", label);
  a.href = config.explorer + "/" + type + "/" + value;
  a.target = "_blank"; a.rel = "noopener noreferrer"; return a;
}
function errorMessage(err) { return explainError(err, Object.values(interfaces || {})); }
function clearDetail() {
  detail = null; set("selected-title", "Оберіть пропозицію"); set("phase", "—"); $("phase").className = "pill";
  $("detail").replaceChildren(element("p", "Спочатку створіть або виберіть пропозицію.", "muted"));
  $("vote-actions").hidden = true;
  set("ballot-status", "—"); clearSecretFields(); updateButtons();
}
function clearSecretFields() {
  secretBound = ""; $("salt").value = ""; $("salt").type = "password";
  $("reveal-choice").value = "yes"; $("secret-details").open = false;
}
function clearState() {
  state = null; count = 0; offset = 0; selected = null;
  for (const key of ["roles", "tokens", "supply", "treasury", "reserved", "claimable", "chain-block", "pause-state", "page"]) set(key, "—");
  $("proposals").replaceChildren(element("p", "Немає даних.", "muted"));
  clearDetail();
}
function attachWallet(p) {
  if (wallet === p) return;
  if (wallet) { wallet.removeListener?.("accountsChanged", handleContext); wallet.removeListener?.("chainChanged", handleContext); wallet.removeListener?.("disconnect", handleContext); }
  wallet = p;
  wallet.on?.("accountsChanged", handleContext);
  wallet.on?.("chainChanged", handleContext);
  wallet.on?.("disconnect", handleContext);
}
function handleContext() { void readContext().catch(e => notice(errorMessage(e), "bad")); }
async function readContext() {
  const generation = ++epoch;
  clearState(); provider = null; contracts = null; account = ""; chain = 0;
  set("account", "—"); set("network", config.network + " · очікування"); $("network").className = "pill"; $("switch").hidden = true;
  if (!wallet) { notice("MetaMask не знайдено. Установіть розширення.", "bad"); return; }
  const [accounts, chainHex] = await Promise.all([
    wallet.request({ method: "eth_accounts" }), wallet.request({ method: "eth_chainId" })
  ]);
  if (generation !== epoch) return;
  chain = Number(BigInt(chainHex)); account = accounts.length ? getAddress(accounts[0]) : "";
  set("account", account ? short(account) : "—"); $("account").title = account;
  $("network").className = chain === config.chainId ? "pill" : "pill bad";
  set("network", chain === config.chainId ? config.network + " · " + chain : "Інша мережа · " + chain);
  $("switch").hidden = chain === config.chainId;
  if (chain !== config.chainId) { notice("Невірна мережа. Перемкніть MetaMask на " + config.network + ".", "bad"); return; }
  if (!account) { notice("Підключіть MetaMask для роботи з контрактами."); return; }
  provider = new BrowserProvider(wallet);
  // Use the deployed addresses from the manifest, never user-supplied addresses.
  const candidate = provider;
  const entries = Object.entries(config.contracts);
  const codes = await Promise.all(entries.map(([, addr]) => candidate.getCode(addr)));
  if (generation !== epoch) return;
  if (codes.some(code => code === "0x")) {
    provider = null; notice("Контракти відсутні у цій мережі. Для Anvil спочатку виконайте розгортання.", "bad"); return;
  }
  contracts = Object.fromEntries(entries.map(([name, addr]) => [name, new Contract(addr, abis[name], candidate)]));
  if (!$("recipient").value) $("recipient").value = config.secondVoter;
  if (!$("transfer-to").value) $("transfer-to").value = config.secondVoter;
  notice("Підключено " + short(account) + " до " + config.network + ".", "good");
  await refreshState();
}
async function connect() {
  if (!config) return;
  try {
    const p = metaMask();
    if (!p) throw new Error("MetaMask не знайдено. Установіть розширення або увімкніть його.");
    attachWallet(p);
    await p.request({ method: "eth_requestAccounts" });
    await readContext();
  } catch (e) { notice(errorMessage(e), "bad"); }
}
async function switchNetwork() {
  try {
    const chainId = toBeHex(config.chainId).replace(/^0x0+(?=[0-9a-f])/, "0x");
    try { await wallet.request({ method: "wallet_switchEthereumChain", params: [{ chainId }] }); }
    catch (e) {
      if (e.code !== 4902 && e?.data?.originalError?.code !== 4902) throw e;
      const network = { chainId, chainName: config.network, nativeCurrency: { name: "Ether", symbol: "ETH", decimals: 18 }, rpcUrls: [config.walletRpc] };
      if (config.explorer) network.blockExplorerUrls = [config.explorer];
      await wallet.request({ method: "wallet_addEthereumChain", params: [network] });
      await wallet.request({ method: "wallet_switchEthereumChain", params: [{ chainId }] });
    }
    await readContext();
  } catch (e) { notice(errorMessage(e), "bad"); }
}
function currentKey() { return account && selected !== null ? ballotKey(config.chainId, config.contracts.DAOGovernance, account, selected) : ""; }
function stored(key = currentKey()) {
  if (!key) return null;
  try {
    const r = JSON.parse(localStorage.getItem(key));
    if (!r || typeof r.support !== "boolean" || !/^0x[\da-f]{64}$/i.test(r.salt)) return null;
    return r;
  } catch { return null; }
}
function loadSecret() {
  const s = stored();
  if (!s) { notice("У браузері немає збереженого голосу. Введіть резервну копію вручну."); return; }
  $("salt").value = s.salt; $("reveal-choice").value = s.support ? "yes" : "no"; secretBound = currentKey();
}
function showSecretIfChanged() {
  if (secretBound !== currentKey()) {
    clearSecretFields(); secretBound = currentKey();
    if (stored()) loadSecret();
  }
}
function updateButtons() {
  const can = Boolean(contracts && account && chain === config?.chainId && state && !busy);
  const phase = detail?.phase, ballot = detail?.ballot, existing = ballot?.commitment !== undefined && ballot.commitment !== ZeroHash;
  const permissions = {
    propose: can && state.proposer && !state.daoPaused,
    claim: can && state.claimable > 0n && !state.treasuryPaused,
    deposit: can, transfer: can,
    commit: can && phase === 0 && !existing && detail?.weight > 0n,
    reveal: can && phase === 1 && existing && !ballot.revealed,
    finalize: can && phase === 2,
    execute: can && phase === 3 && Number(detail.proposal.readyAt) <= state.timestamp && !state.daoPaused && !state.treasuryPaused,
    "dao-pause": can && state.daoPauser && !state.daoPaused,
    "dao-unpause": can && state.daoPauser && state.daoPaused,
    "treasury-pause": can && state.treasuryPauser && !state.treasuryPaused,
    "treasury-unpause": can && state.treasuryPauser && state.treasuryPaused
  };
  document.querySelectorAll("[data-action]").forEach(b => b.disabled = !permissions[b.dataset.action]);
  $("prev").disabled = !state || offset <= 0; $("next").disabled = !state || offset + pageSize >= count;
}
function renderState() {
  set("roles", [state.admin && "Адміністратор", state.proposer && "Ініціатор", (state.daoPauser || state.treasuryPauser) && "Оператор паузи", state.tokens > 0n && "Виборець"].filter(Boolean).join(" · ") || "Учасник");
  set("tokens", amount(state.tokens)); set("supply", "Емісія: " + amount(state.supply) + " DGT");
  set("treasury", amount(state.available)); set("reserved", "Вільно · зарезервовано: " + amount(state.reserved) + " ETH");
  set("claimable", amount(state.claimable)); set("chain-block", "Блок " + state.block);
  set("pause-state", "DAO: " + (state.daoPaused ? "пауза" : "активний") + " · Скарбниця: " + (state.treasuryPaused ? "пауза" : "активна"));
}
function renderProposals(page) {
  $("proposals").replaceChildren();
  set("page", count ? (offset + 1) + "–" + Math.min(offset+pageSize, count) + " / " + count : "0");
  if (!page.length) $("proposals").append(element("p", "Ще немає пропозицій.", "muted"));
  page.forEach((p, i) => {
    const n = offset + i + 1, b = element("button", "#" + n + " · " + p.description, "proposal" + (selected === n ? " selected" : ""));
    b.append(element("small", amount(p.amount) + " ETH → " + short(p.recipient)));
    b.addEventListener("click", () => { selected = n; detail = null; clearSecretFields(); updateButtons(); void refreshState(); });
    $("proposals").append(b);
  });
}
function renderDetail() {
  if (!detail) return clearDetail();
  const { proposal:p, phase, ballot, weight } = detail;
  set("selected-title", "Пропозиція #" + selected); set("phase", phaseLabel(phase)); $("phase").className = "pill" + (phase === 4 ? " bad" : "");
  const dl = element("dl");
  const deadline = phase === 0 ? p.commitEnd : phase === 1 ? p.revealEnd : phase === 3 ? p.readyAt : 0n;
  const fields = [["Опис", p.description], ["Отримувач", p.recipient], ["Сума", amount(p.amount) + " ETH"],
    ["Знімок", p.snapshotBlock], ["Ваша вага", amount(weight) + " DGT"], ["Кворум", amount(p.quorum) + " DGT"],
    ["Commit до", date(p.commitEnd)], ["Reveal до", date(p.revealEnd)], ["Виконання після", date(p.readyAt)],
    ["До межі фази", deadline ? Math.max(0, Number(deadline) - state.timestamp) + " с (за блоком)" : "—"]];
  for (const [label, val] of fields) { dl.append(element("dt", label), element("dd", String(val))); }
  $("detail").replaceChildren(dl); $("vote-actions").hidden = false;
  set("for-votes", amount(p.forVotes)); set("against-votes", amount(p.againstVotes));
  const total = p.forVotes + p.againstVotes;
  $("for-bar").style.width = total ? Number(p.forVotes * 100n / total) + "%" : "0";
  $("against-bar").style.width = total ? Number(p.againstVotes * 100n / total) + "%" : "0";
  set("ballot-status", ballot.revealed ? "Ваш голос розкрито та враховано." : ballot.commitment !== ZeroHash ? "Зобов'язання підтверджено. Розкрийте голос у фазі Reveal." : "Ви ще не подали зобов'язання.");
  showSecretIfChanged(); updateButtons();
}
async function refreshState() {
  if (!contracts || !provider || !account) return;
  if (stateFlight) { stateAgain = true; return; }
  stateFlight = true;
  const generation = epoch, a = account, cp = contracts, bp = provider;
  try {
    const { DAOGovernance: d, Treasury:t, GovernanceToken:g } = cp;
    const block = await bp.getBlock("latest");
    if (!block) throw new Error("Не вдалося прочитати останній блок.");
    const at = { blockTag: block.number };
    const [tokens,supply,available,reserved,claimable,proposer,admin,daoPauser,treasuryPauser,daoPaused,treasuryPaused,n] = await Promise.all([
      g.balanceOf(a, at), g.totalSupply(at), t.availableBalance(at), t.totalClaimable(at), t.claimable(a, at),
      d.hasRole(PROPOSER,a,at), d.hasRole(ZeroHash,a,at), d.hasRole(PAUSER,a,at), t.hasRole(PAUSER,a,at), d.paused(at), t.paused(at), d.proposalCount(at)
    ]);
    if (generation !== epoch) return;
    count = Number(n);
    if (!Number.isSafeInteger(count)) throw new Error("Завеликий список пропозицій.");
    if (selected !== null && selected > count) selected = null;
    if (!selected && count) { selected = count; offset = Math.floor((count - 1)/pageSize)*pageSize; }
    if (offset >= count) offset = count ? Math.floor((count - 1)/pageSize)*pageSize : 0;
    const chosen = selected, currentOffset = offset;
    const [page, details] = await Promise.all([
      d.getProposals(currentOffset,pageSize,at),
      chosen === null ? Promise.resolve(null) : Promise.all([d.getProposal(chosen,at),d.state(chosen,at),d.getBallot(chosen,a,at),d.votingWeight(chosen,a,at)])
    ]);
    if (generation !== epoch || chosen !== selected || currentOffset !== offset) { stateAgain = true; return; }
    state = { tokens,supply,available,reserved,claimable,proposer,admin,daoPauser,treasuryPauser,daoPaused,treasuryPaused,block:block.number,timestamp:block.timestamp };
    detail = details ? { proposal:details[0],phase:Number(details[1]),ballot:details[2],weight:details[3] } : null;
    renderState(); renderProposals(page); renderDetail(); updateButtons();
    if ($("notice").classList.contains("bad")) notice("Підключено " + short(account) + " до " + config.network + ".", "good");
  } catch (err) {
    if (generation === epoch) { state = null; detail = null; updateButtons(); notice("Не вдалося оновити стан. " + errorMessage(err), "bad"); }
  } finally {
    stateFlight = false;
    if (stateAgain) { stateAgain = false; void refreshState(); }
  }
}
function positive(input) { const x = parseEther($(input).value.trim().replace(",", ".")); if (x <= 0n) throw new Error("Сума має бути більшою за нуль."); return x; }
function address(input) { const addr = getAddress($(input).value.trim()); if (addr === ZeroAddress) throw new Error("Нульова адреса недопустима."); return addr; }
async function openTx(label, action) {
  if (busy || !contracts || !state) return;
  busy = true; updateButtons(); txStatus("Очікує підпису в MetaMask: " + label, "pending");
  const generation = epoch, a = account, bp = provider, sel = selected;
  let tx;
  try {
    const actualChain = Number(BigInt(await wallet.request({ method:"eth_chainId" })));
    const actualAccounts = await wallet.request({ method:"eth_accounts" });
    if (actualChain !== config.chainId || actualAccounts[0]?.toLowerCase() !== a.toLowerCase() || generation !== epoch)
      throw new Error("Акаунт або мережу змінено. Підключіть гаманець повторно.");
    const signer = await bp.getSigner(a);
    if (generation !== epoch) throw new Error("Акаунт змінено. Повторіть дію.");
    const signed = Object.fromEntries(Object.entries(contracts).map(([name,c]) => [name,c.connect(signer)]));
    tx = await action(signed, { a, sel, generation });
    txStatus("Очікує підтвердження: " + label, "pending", tx.hash);
    const receipt = await tx.wait(1, 120000);
    if (!receipt || receipt.status !== 1) throw new Error("Транзакцію не підтверджено успішно.");
    txStatus("Підтверджено: " + label, "good", receipt.hash, "Блок " + receipt.blockNumber + " · газ " + receipt.gasUsed);
    if (generation === epoch && label === "Створення пропозиції") { selected = null; offset = 0; }
  } catch (err) {
    if (err.code === "TRANSACTION_REPLACED" && !err.cancelled && err.receipt?.status === 1) {
      txStatus("Підтверджено замінену транзакцію: " + label, "good", err.receipt.hash);
    } else if (tx && (err.code === "TIMEOUT" || err.code === "NETWORK_ERROR" || err.code === "SERVER_ERROR")) {
      txStatus("Очікує: підтвердження ще не отримано. Перевірте транзакцію в гаманці.", "pending", tx.hash);
    } else txStatus("Помилка: " + errorMessage(err), "bad", tx?.hash || "");
  } finally { busy = false; updateButtons(); void refreshState(); void refreshHistory(); }
}
function submit(form, label, fn) { $(form).addEventListener("submit", e => { e.preventDefault(); void openTx(label,fn); }); }
function click(action, label, fn) { document.querySelector('[data-action="' + action + '"]').addEventListener("click", () => void openTx(label,fn)); }
submit("propose-form","Створення пропозиції", async ({DAOGovernance:d}) => {
  const description = $("description").value.trim();
  if (!description || new TextEncoder().encode(description).length > 256) throw new Error("Опис повинен містити від 1 до 256 байтів UTF-8.");
  return d.propose(address("recipient"),positive("amount"),description);
});
submit("commit-form","Commit", async ({DAOGovernance:d},{a,sel}) => {
  const support = $("support").value === "yes", key = ballotKey(config.chainId,config.contracts.DAOGovernance,a,sel);
  const old = stored(key);
  if (old && old.support !== support) throw new Error("Збережено інший вибір для цієї пропозиції. Використайте його для повторної спроби Commit.");
  const secret = old || { support, salt:hexlify(randomBytes(32)) };
  const hash = commitment(config.chainId,config.contracts.DAOGovernance,sel,a,secret.support,secret.salt);
  localStorage.setItem(key,JSON.stringify(secret)); // Save BEFORE asking the wallet to sign.
  if (key === currentKey()) loadSecret();
  return d.commitVote(sel,hash);
});
click("reveal","Reveal", async ({DAOGovernance:d},{a,sel,generation}) => {
  const support = $("reveal-choice").value === "yes", salt = $("salt").value.trim();
  const hash = commitment(config.chainId,config.contracts.DAOGovernance,sel,a,support,salt);
  const ballot = await d.getBallot(sel,a);
  if (generation !== epoch) throw new Error("Акаунт або мережу змінено.");
  if (hash.toLowerCase() !== ballot.commitment.toLowerCase()) throw new Error("Вибір або сіль не відповідають зобов'язанню.");
  return d.revealVote(sel,support,salt);
});
click("finalize","Фіналізація",({DAOGovernance:d},{sel}) => d.finalize(sel));
click("execute","Виконання",({DAOGovernance:d},{sel}) => d.execute(sel));
click("claim","Отримання виплати",({Treasury:t}) => t.claim());
submit("deposit-form","Поповнення",({Treasury:t}) => t.deposit({value:positive("deposit-amount")}));
submit("transfer-form","Переказ DGT",({GovernanceToken:g}) => g.transfer(address("transfer-to"),positive("transfer-amount")));
click("dao-pause","Пауза DAO",({DAOGovernance:d}) => d.pause());
click("dao-unpause","Відновлення DAO",({DAOGovernance:d}) => d.unpause());
click("treasury-pause","Пауза скарбниці",({Treasury:t}) => t.pause());
click("treasury-unpause","Відновлення скарбниці",({Treasury:t}) => t.unpause());
$("connect").addEventListener("click", connect); $("switch").addEventListener("click", switchNetwork);
$("prev").addEventListener("click",()=>{offset=Math.max(0,offset-pageSize);void refreshState();});
$("next").addEventListener("click",()=>{offset+=pageSize;void refreshState();});
$("show-secret").addEventListener("click",()=>{$("salt").type=$("salt").type==="password"?"text":"password";});
$("copy-secret").addEventListener("click",async()=>{try{if (!$("salt").value) throw new Error("Немає солі для копіювання."); await navigator.clipboard.writeText($("salt").value); notice("Сіль скопійовано. Зберігайте її приватно до Reveal.");}catch(e){notice(errorMessage(e),"bad");}});
$("load-secret").addEventListener("click",loadSecret);
function eventData(event) {
  const a = event.args;
  switch (event.name) {
    case "ProposalCreated": return "#" + a.id + " · " + a.description + " · " + amount(a.amount) + " ETH";
    case "VoteCommitted": return "#" + a.id + " · " + short(a.voter) + " · хеш подано";
    case "VoteRevealed": return "#" + a.id + " · " + short(a.voter) + " · " + (a.support ? "За" : "Проти") + " · " + amount(a.weight) + " DGT";
    case "ProposalFinalized": return "#" + a.id + " · " + (a.passed ? "Прийнято" : "Відхилено") + " · За " + amount(a.forVotes) + " / Проти " + amount(a.againstVotes);
    case "ProposalExecuted": case "PaymentReserved": return "#" + (a.id ?? a.proposalId) + " · " + short(a.recipient) + " · " + amount(a.amount) + " ETH";
    case "PaymentClaimed": return short(a.recipient) + " · " + amount(a.amount) + " ETH";
    case "Deposited": return short(a.sender) + " · " + amount(a.amount) + " ETH";
    case "Transfer": return short(a.from) + " → " + short(a.to) + " · " + amount(a.value) + " DGT";
    case "RoleGranted": case "RoleRevoked": return short(a.account) + " · роль " + short(a.role);
    case "GovernanceBound": return short(a.governance);
    case "Paused": case "Unpaused": return short(a.account);
    default: return Object.entries(a).map(([k,v])=>k+": "+String(v)).join(" · ");
  }
}
async function refreshHistory() {
  if (!config || historyFlight) return;
  historyFlight = true;
  try {
    const requested = historyOffset;
    const data = await getJSON("/api/history?offset="+requested+"&limit="+historySize);
    if (historyOffset !== requested) return;
    historyTotal = data.total;
    if (historyOffset >= historyTotal && historyOffset > 0) { historyOffset = 0; return; }
    set("index-status",data.phase==="ready"?"Синхронізовано":data.phase==="error"?"Помилка RPC":"Індексується");
    $("index-status").className="pill"+(data.phase==="error"?" bad":"");
    set("index-info", "Подій: "+data.total+" · проіндексовано до блока "+data.indexedThrough+" · вершина "+(data.head??"—")+(data.phase==="error"?" · Дані можуть бути застарілими.":""));
    $("history-rows").replaceChildren();
    for (const event of data.items) {
      const tr=element("tr"), kind=element("td"); kind.append(element("strong",event.name),element("div",event.contract,"muted"));
      const tx=element("td");tx.append(explorerLink(event.transaction,"tx",short(event.transaction)));
      tr.append(element("td",String(event.block)),kind,element("td",eventData(event)),tx);$("history-rows").append(tr);
    }
    if (!data.items.length) { const tr=element("tr"),td=element("td","Немає проіндексованих подій.","muted");td.colSpan=4;tr.append(td);$("history-rows").append(tr); }
    set("hist-page",historyTotal?(historyOffset+1)+"–"+Math.min(historyOffset+historySize,historyTotal)+" / "+historyTotal:"0");
    $("hist-prev").disabled=historyOffset===0; $("hist-next").disabled=historyOffset+historySize>=historyTotal;
  } catch { set("index-status","Сервіс недоступний"); $("index-status").className="pill bad"; }
  finally {historyFlight=false;}
}
$("hist-prev").addEventListener("click",()=>{historyOffset=Math.max(0,historyOffset-historySize);void refreshHistory();});
$("hist-next").addEventListener("click",()=>{historyOffset+=historySize;void refreshHistory();});
async function init() {
  config=await getJSON("/api/config");
  abis=Object.fromEntries(await Promise.all(Object.keys(config.contracts).map(async name=>[name,await getJSON("/abi/"+name+".json")])));
  interfaces=Object.fromEntries(Object.entries(abis).map(([name,abi])=>[name,new Interface(abi)]));
  set("network",config.network+" · "+config.chainId);
  $("connect").disabled = false;
  for (const [name,addr] of Object.entries(config.contracts)) {
    const div=element("div");div.append(element("strong",name+" · "),explorerLink(addr,"address",addr));$("contracts").append(div);
  }
  await refreshHistory();
  const p=metaMask();
  if (p) {attachWallet(p);await readContext();} else notice("Підключіть MetaMask. Історія доступна без гаманця.");
  setInterval(()=>{void refreshState();void refreshHistory();},5000);
}
init().catch(e=>notice(errorMessage(e),"bad"));
