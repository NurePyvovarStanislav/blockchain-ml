// Local adapter. Retain LR3's wallet dialog, vote form, salt, commit and reveal.
let view;
const draw = render;
render = async function() {
  view = await api("view", {id:pid, user:user??null});
  latest = view.latest;
  $("proposal").innerHTML = '<option value="'+pid+'">Пропозиція №'+pid+'</option>';
  logs = view.events;
  await draw();
};
read = async function(key, name) {
  if (name==="claimable" || name==="votingWeight") return BigInt(view[name]);
  return view[name];
};
poll = async function(force=false) {
  if (!force && phase!==2) return;
  await render();
};
send = async function(key,method,args) {
  const session = cfg.accounts.find(a=>a.address===user).session;
  const values = args.map(v=>typeof v==="bigint"?v.toString():v);
  if (method==="claim") values.push(pid);
  const result=await api("command",{session,method,args:values});
  // The E04 recorder recognizes this method name. The ID is a local SQL row ID.
  const receipt=await rpc("eth_getTransactionReceipt",result.id);
  if (receipt.method!==method) throw Error("Квитанція не відповідає запиту");
  pid=result.proposal;
  message("SQLite · "+method,result.id);
};
async function startSQLite(){
  cfg=await api("config");
  $("network").textContent="SQLite · локальний облік";
  $("height").textContent="Тестовий стенд";
  await poll(true);
  document.addEventListener("click",e=>click(e).catch(problem));
  setInterval(()=>{if(!busy)poll().catch(problem)},2500);
}
startSQLite().catch(problem);
