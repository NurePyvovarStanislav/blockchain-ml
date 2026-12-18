"use strict";
const $ = id => document.getElementById(id);
const esc = x => String(x).replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;").replaceAll('"',"&quot;");
const abbr = s => s.slice(0,8)+"…"+s.slice(-6);
const money = n => ethers.formatEther(n).replace(/\.0$/, "");
const num = (v,n=3) => v.toFixed(n).replace(".",",");
const label = ["Фіксація","Розкриття","Аналіз оракула","Підбиття підсумків","Очікування виплати","Відхилено","Виконано","Час вичерпано"];
const txLink = h => h ? '<a class="mono" href="#tx" data-tx="'+h+'">'+abbr(h)+' ↗</a>' : '—';
const line = (a,b) => '<div class="row line"><span class="muted">'+a+'</span><span>'+b+'</span></div>';
const stat = (k,v) => '<div><small>'+k+'</small><b>'+v+'</b></div>';
const page = $("page");
let cfg, abi, user, injected=false, pid=1, tab="model", p, phase, logs=[], seen=-1, latest=1;
let current, revision=0, busy=false, polling=false;
const eventNames={ProposalCreated:"Пропозицію створено",VoteCommitted:"Голос зафіксовано",VoteRevealed:"Голос розкрито",
  AnalysisStarted:"Аналіз розпочато",VoteAdjusted:"Вагу голосу змінено",AnalysisCompleted:"Аналіз завершено",
  ProposalFinalized:"Підсумки затверджено",ProposalExecuted:"Виплату зарезервовано",PaymentClaimed:"Виплату отримано"};

async function api(path, obj) {
  const res=await fetch("/api/"+path,obj?{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(obj)}:{});
  const json=await res.json();
  if(!res.ok) throw Error(json.error);
  return json;
}
const rpc=async(method,...params)=>(await api("rpc",{method,params})).result;
async function read(key,method,...args){
  const data=abi[key].encodeFunctionData(method,args);
  const result=await rpc("eth_call",{to:cfg[key],data},"latest");
  return abi[key].decodeFunctionResult(method,result)[0];
}
function message(text,hash){
  $("notice").hidden=false;
  $("notice").innerHTML=esc(text)+" "+txLink(hash);
}
function problem(e){
  if($("dialog").open) $("dialog").close();
  $("alert").hidden=false;
  $("alert").textContent=e.code===4001?"Підпис скасовано в гаманці.":
    e instanceof TypeError?"Немає зв’язку із сервісом. Перевірте запуск dapp.":e.message;
}
function modal(html){
  $("body").innerHTML=html;
  $("dialog").showModal();
}
$("close").onclick=()=>$("dialog").close();
async function receipt(hash){
  const r=await rpc("eth_getTransactionReceipt",hash);
  if(!r)throw Error("Квитанція ще не доступна");
  modal('<h2>Транзакція в Anvil</h2><code>'+hash+'</code>'+
    line("Статус",Number(r.status)?"Підтверджено":"Відхилено")+line("Блок",Number(r.blockNumber))+
    line("Витрачено газу",Number(r.gasUsed))+line("Відправник",'<code>'+r.from+'</code>')+
    line("Контракт",'<code>'+r.to+'</code>')+'<p>Мережа 31337 · локальна квитанція</p>');
}

async function events(from,to){
  const raw=await rpc("eth_getLogs",{address:[cfg.dao,cfg.treasury],fromBlock:ethers.toQuantity(from),toBlock:ethers.toQuantity(to)});
  return raw.flatMap(l=>{
    const e=abi[l.address.toLowerCase()===cfg.dao.toLowerCase()?"dao":"treasury"].parseLog(l);
    if(!e || !eventNames[e.name])return [];
    return [{name:e.name, args:e.args, id:Number(e.args.id||0), block:Number(l.blockNumber), hash:l.transactionHash}];
  });
}
const findEvent=(name,id=pid,voter)=>logs.find(e=>e.id===id && e.name===name &&
  (!voter || e.args.voter.toLowerCase()===voter.toLowerCase()));
function eventRow(e){
  const heading=(e.id?"№"+e.id+" · ":"")+eventNames[e.name];
  return '<div class="row line"><div>'+heading+'<br><small>Блок '+e.block+' · '+e.name+'</small></div>'+txLink(e.hash)+'</div>';
}
$("bell").onclick=()=>{
  $("bell").classList.remove("unread");
  modal("<h2>Сповіщення</h2><small>Події DAO та скарбниці · Anvil</small>"+[...logs].reverse().map(eventRow).join(""));
};
async function poll(force=false){
  if(polling){
    if(!force)return;
    while(polling)await new Promise(resolve=>setTimeout(resolve,50));
  }
  polling=true;
  try{
    const top=Number(await rpc("eth_blockNumber"));
    if(top>seen){
      const add=await events(Math.max(cfg.startBlock,seen+1),top);
      logs.push(...add);
      if(seen>=0 && add.length){
        $("bell").classList.add("unread");
        const last=add.at(-1);
        message((last.id?"№"+last.id+" · ":"")+eventNames[last.name],last.hash);
      }
      seen=top;
      $("height").textContent="Anvil · блок "+top;
      latest=logs.filter(e=>e.name==="ProposalCreated").at(-1)?.id||1;
      $("proposal").innerHTML=Array.from({length:latest},(_,i)=>'<option value="'+(latest-i)+'">Пропозиція №'+(latest-i)+'</option>').join("");
      if(current==="propose")pid=latest;
      $("proposal").value=pid;
      force=true;
    }
    if(force)await render();
  }finally{polling=false}
}
$("proposal").onchange=()=>{pid=Number($("proposal").value); render().catch(problem)};
async function render(){
  const ticket=++revision;
  const [proposal,state]=await Promise.all([read("dao","getProposal",pid),read("dao","state",pid)]);
  if(ticket!==revision)return;
  p=proposal; phase=Number(state);
  document.querySelectorAll("nav button").forEach(b=>{
    b.classList.toggle("active",b.dataset.tab===tab);
    if(b.dataset.tab===tab)$("title").textContent=b.textContent;
  });
  const html=await ({model:modelScreen,audit:auditScreen,vote:voteScreen})[tab]();
  if(ticket===revision) page.innerHTML=html;
}
const features={
 tx_count:"Кількість переказів",tx_per_day:"Перекази за день",age_days:"Вік адреси",median_gap_hours:"Інтервал між переказами",
 counterparty_count:"Кількість контрагентів",first_source_size:"Розмір групи джерела",amount_median:"Медіана суми",
 amount_iqr:"Розкид сум",fee_median:"Медіана комісії",vote_count:"Кількість голосувань",vote_delay_median_hours:"Медіана затримки голосу",
 vote_delay_iqr_hours:"Розкид затримок голосу",counterparty_ratio:"Частка контрагентів",shared_hour_rate:"Спільні години активності",
 source_delay_std:"Розкид затримок у групі",source_vote_agreement:"Збіг голосів у групі",source_amount_std:"Розкид сум у групі",
 large_nonservice:"Група від трьох адрес",source_service:"Сервісне джерело",source_unknown:"Невідоме джерело",
 gap_missing:"Немає інтервалу",fee_missing:"Немає комісії",no_votes:"Без історії голосів"
};
let selected;
async function modelScreen(){
  if(!p.analysis.completed)return '<section class="card"><h2>'+label[phase]+'</h2><p>Рішення з’являться після повного аналізу розкритих голосів.</p></section>';
  const d=await api("decisions/"+pid);
  if(!d.voters.length)return '<section class="card">Немає розкритих голосів. Аналіз завершено без позначок.</section>';
  const rows=d.voters.sort((a,b)=>b.score-a.score);
  const v=rows.find(x=>x.voter===selected)||rows[0];
  const adjusted=findEvent("VoteAdjusted",pid,v.voter), end=findEvent("AnalysisCompleted");
  const old=findEvent("VoteRevealed",pid,v.voter).args.weight;
  if(Boolean(adjusted)!==Boolean(v.group))throw Error("Статус позначки не збігається з подіями DAO");
  const options=rows.map(x=>'<option value="'+x.voter+'" '+(v===x?"selected":"")+'>'+abbr(x.voter)+" · "+num(100*x.score,1)+'%</option>').join("");
  const all=Object.entries(v.shap).sort((a,b)=>Math.abs(b[1])-Math.abs(a[1]));
  const mx=Math.max(...all.map(x=>Math.abs(x[1])))||1;
  const bar=([k,val])=>`<div class="bar"><span title="${esc(k)}">${esc(features[k]||k)}</span><span class="axis"><i class="${val<0?"low":""}" style="width:${49*Math.abs(val)/mx}%"></i></span><code>${val>0?"+":""}${num(val)}</code></div>`;
  const sum=all.reduce((s,a)=>s+a[1],0);
  return `<div class="lanes"><section class="card focus">
    <div class="row"><span class="tag">${ethers.decodeBytes32String(p.modelVersion)}</span><select id="voter" aria-label="Виборець">${options}</select></div>
    <div class="meter"><div class="ring" style="--val:${100*v.score}%"><div><b>${num(100*v.score,1)}%</b><small>Оцінка LR</small></div></div>
    <div><span class="pill ${v.group?"warn":""}">${v.group?"Є позначка":"Без позначки"}</span>
    <h2>${v.group?"Вагу голосу зменшено":"Вагу голосу збережено"}</h2><p>${v.group?"DBSCAN відніс профіль до групи.":v.candidate?"DBSCAN не підтвердив групу.":"Оцінка нижча за поріг LR."}</p></div></div>
    <div class="stats">${stat("Поріг LR",num(d.threshold,2))}${stat("До аналізу",money(old)+" DGT")}${stat("Після аналізу",money(adjusted?.args.newWeight??old)+" DGT")}</div></section>
    <section class="card"><div class="row"><h2>Голосування №${pid}</h2><span class="tag">${label[phase]}</span></div>
    ${line("Розкрито голосів",p.revealedCount)}${line("Позначено адрес",p.analysis.appliedCount)}
    ${line("За · DGT",money(p.rawFor)+" → <b>"+money(p.adjustedFor)+"</b>")}
    ${line("Проти · DGT",money(p.rawAgainst)+" → <b>"+money(p.adjustedAgainst)+"</b>")}
    ${line(adjusted?"Зміна ваги":"Завершення аналізу",txLink((adjusted||end).hash))}</section></div>
    <div class="lanes"><section class="card"><div class="row"><h2>Внески ознак · SHAP</h2><div class="legend"><span>Знижують</span><span>Підвищують</span></div></div>
    <p>П’ять найбільших впливів на логіт LR</p><div class="chart">${all.slice(0,5).map(bar).join("")}</div>
    <details><summary>Ще 18 ознак</summary>${all.slice(5).map(bar).join("")}</details></section>
    <section class="card"><h2>Як отримано оцінку</h2>
    ${line("Базовий логіт · train",num(d.base))}${line("Сума 23 внесків",(sum>0?"+":"")+num(sum))}${line("Логіт профілю",num(d.base+sum))}
    <p>Сигмоїда перетворює логіт на оцінку ризику Sybil. SHAP пояснює оцінку LR. Групу визначає DBSCAN за історією зв’язків і голосувань.</p>
    <details><summary>Адреса, профіль і група</summary><code>Гаманець ${v.voter}<br>Профіль ${v.profile}<br>Група ${v.group||"—"}</code></details></section></div>`;
}
document.addEventListener("change",e=>{if(e.target.id==="voter"){selected=e.target.value;render().catch(problem)}});

async function auditScreen(){
  // These records come only from eth_getLogs. SQLite is not the source of the audit trail.
  const rows=logs.filter(e=>e.name==="AnalysisCompleted").reverse().map(e=>{
    const a=findEvent("AnalysisStarted",e.id);
    return `<tr><td><button data-open="${e.id}">№${e.id}</button></td><td>${esc(ethers.decodeBytes32String(a.args.version))}</td>
      <td>${e.args.count}</td><td>${money(e.args.adjustedFor)} / ${money(e.args.adjustedAgainst)}</td>
      <td>${e.block}</td><td>${txLink(e.hash)}</td></tr>`;
  });
  const table=`<section class="card"><div class="row"><h2>Історія рішень</h2><span class="pill">Події DAOGovernance</span></div>
    <div class="table"><table><thead><tr><th>Пропозиція</th><th>Версія</th><th>Позначок</th><th>За / проти · DGT</th><th>Блок</th><th>Транзакція</th></tr></thead>
    <tbody>${rows.join("")}</tbody></table></div></section>`;
  const history=logs.filter(e=>e.id===pid);
  const primary=history.filter(e=>!["VoteCommitted","VoteRevealed","VoteAdjusted"].includes(e.name));
  const extra=history.filter(e=>!primary.includes(e));
  const details='<section class="card"><h2>Події №'+pid+'</h2>'+primary.map(eventRow).join("")+
    '<details><summary>Події голосів ('+extra.length+')</summary>'+extra.map(eventRow).join("")+'</details></section>';
  if(!p.analysis.completed)return table+details;
  const fileLinks=["input","report","model"].map((k,i)=>'<a href="/api/'+k+'/'+pid+'" download="p'+pid+'-'+k+'.json">'+["Дані ↓","Звіт ↓","Модель ↓"][i]+'</a>');
  return table+`<div class="lanes"><section class="card"><h2>Перевірка SHA-256 · №${pid}</h2>
    <p>Браузер порівнює байти файлів із хешами DAO та SybilRegistry. Локальний файл залишається у браузері.</p>
    <div class="actions">${fileLinks.join("")}</div><div class="actions"><button class="primary" id="verify">Перевірити три файли</button></div>
    <div id="verified"></div><details><summary>Перевірити власну копію</summary>
    <label>Тип файлу<select id="kind"><option value="input">Знімок даних</option><option value="report">Звіт</option><option value="model">Модель</option></select></label>
    <input id="file" type="file"><button id="verifyLocal">Порівняти</button></details></section>${details}</div>`;
}
async function verify(local){
  const id=pid, a=findEvent("AnalysisStarted",id).args;
  const expected={input:a.dataHash,report:a.reportHash,model:await read("registry","modelHash",a.version)};
  const output=$("verified"); output.innerHTML="";
  for(const kind of (local?[$("kind").value]:Object.keys(expected))){
    let blob;
    if(local){
      blob=$("file").files[0]; if(!blob)throw Error("Оберіть локальний файл");
    }else{
      const res=await fetch("/api/"+kind+"/"+id);
      if(!res.ok)throw Error((await res.json()).error);
      blob=await res.blob();
    }
    const hash=ethers.hexlify(new Uint8Array(await crypto.subtle.digest("SHA-256",await blob.arrayBuffer())));
    const ok=hash===expected[kind];
    output.innerHTML+='<div class="result '+(ok?"val":"fail")+'"><b>'+({input:"Дані",report:"Звіт",model:"Модель"})[kind]+
      (ok?" · Хеш збігається":" · Хеш не збігається")+'</b><br><code>'+hash+'</code>'+
      (ok?"":"<br>У контракті<br><code>"+expected[kind]+"</code>")+'</div>';
  }
}

function wallets(){
  modal(`<h2>Підключити гаманець</h2><p>Виберіть тестовий акаунт Anvil. Операції виконує локальний вузол.</p>
    <label>Тестовий гаманець<select id="local">${cfg.accounts.map((a,i)=>'<option value="'+i+'">'+a.name+' · '+abbr(a.address)+'</option>').join("")}</select></label>
    <button id="connect" class="primary">Підключити Anvil</button>
    <div class="sep"><h3>Зовнішній гаманець</h3><p>Мережа Anvil · 31337<br><code>${esc(cfg.rpc)}</code></p>
    <div class="actions"><button id="metamask">MetaMask</button>${user?'<button id="disconnect">Від’єднати</button>':""}</div></div>`);
}
async function setUser(address,external=false){
  $("dialog").close(); injected=external; user=address;
  $("wallet").textContent=user?abbr(user)+" ▾":"Підключити гаманець";
  if(user)tab="vote";
  await render();
}
async function checkWallet(){
  if(Number(await rpc("eth_chainId"))!==31337)throw Error("Неправильна мережа сервера");
  if(!injected)return;
  const eth=window.ethereum;
  const ask=(method,params=[])=>eth.request({method,params});
  if(Number(await ask("eth_chainId"))!==31337)throw Error("Перемкніть MetaMask на локальну мережу Anvil 31337.");
  const block=ethers.toQuantity(cfg.startBlock);
  const remote=await ask("eth_getBlockByNumber",[block,false]);
  if(!remote||remote.hash!==(await rpc("eth_getBlockByNumber",block,false)).hash)
    throw Error("Інший вузол Anvil. Оновіть RPC у MetaMask.");
}
async function external(){
  if(!window.ethereum)throw Error("Розширення MetaMask не знайдено. Доступні гаманці Anvil.");
  const [a]=await window.ethereum.request({method:"eth_requestAccounts"});
  await setUser(null);
  injected=true;
  try{await checkWallet(); await setUser(ethers.getAddress(a),true)}
  catch(e){injected=false; throw e}
}
function secretKey(){return [cfg.run,cfg.dao,pid,user].join("/")}
function action(name,title,primary=false){
  return '<button data-act="'+name+'" class="'+(primary?"primary":"")+'">'+title+'</button>';
}
async function voteScreen(){
  const header=`<section class="card"><div class="row"><h2>№${pid} · ${esc(p.description)}</h2><span class="tag">${label[phase]}</span></div>
    <div class="stats">${stat("За · DGT",money(p.adjustedFor))}${stat("Проти · DGT",money(p.adjustedAgainst))}${stat("Кворум",money(p.quorum)+" DGT")}</div>
    ${line("Сума виплати",money(p.amount)+" ETH")}${line("Отримувач",'<code>'+p.recipient+'</code>')}
    ${line("Розкрито голосів",p.revealedCount)}${line("Створення",txLink(findEvent("ProposalCreated").hash))}
    ${p.analysis.completed?line("Аналіз",txLink(findEvent("AnalysisCompleted").hash)):""}
    <div class="actions"><button data-tab="audit">Аудит пропозиції</button>${p.analysis.completed?'<button data-tab="model">Рішення моделі</button>':""}</div></section>`;
  let panel="";
  if(!user)panel='<h2>Участь у голосуванні</h2><p>Підключіть гаманець, щоб побачити доступні дії.</p><div class="actions"><button id="choose">Вибрати гаманець</button></div>';
  else{
    const author=await read("dao","hasRole",ethers.id("PROPOSER_ROLE"),user);
    const claim=await read("treasury","claimable",user);
    const weight=await read("dao","votingWeight",pid,user);
    const b=await read("dao","getBallot",pid,user);
    const committed=b.commitment!==ethers.ZeroHash;
    const recipient=user===cfg.accounts[1].address;
    panel='<h2>'+(author?"Автор пропозицій":recipient?"Отримувач виплати":weight?"Виборець":"Спостерігач")+'</h2><p class="mono">'+user+'</p>';
    if(author && phase>=5 && pid===latest){
      panel+='<label>Опис пропозиції<input id="description" maxlength="120" value="Фінансування аудиту DAO"></label>'+
      '<label>Виплата отримувачу Anvil, ETH<input id="amount" value="0.01" inputmode="decimal"></label><p>Отримувач · '+abbr(cfg.accounts[1].address)+'</p><div class="actions">'+action("propose","Створити пропозицію",true)+'</div>';
    }
    if(recipient||claim)panel+=line("Доступно",money(claim)+" ETH")+(claim?'<div class="actions">'+action("claim","Отримати виплату",true)+'</div>':"");
    if(weight){
      panel+=line("Вага за знімком",money(weight)+" DGT");
      if(phase===0&&!committed)panel+='<p>Збережіть вкладку до розкриття. Сіль зберігається лише в цій сесії браузера.</p><div class="actions">'+action("yes","Голос за",true)+action("no","Голос проти")+'</div>';
      if(committed)panel+=line("Фіксація",txLink(findEvent("VoteCommitted",pid,user)?.hash));
      if(b.revealed)panel+=line("Розкриття",txLink(findEvent("VoteRevealed",pid,user)?.hash));
      if(phase===1&&committed&&!b.revealed)panel+='<div class="actions">'+action("reveal","Розкрити голос",true)+'</div>';
    }
    if(!author&&!weight&&!recipient&&!claim)panel+='<p>Немає DGT на момент знімка або ролі автора.</p>';
    if(phase===2)panel+='<div class="info">Очікуємо на оракула. Сторінка оновиться автоматично.</div>';
    if(phase===3)panel+='<div class="actions">'+action("finalize","Підбити підсумки",true)+'</div>';
    const now=Number((await rpc("eth_getBlockByNumber","latest",false)).timestamp);
    if(phase===4 && now>=p.readyAt)panel+='<div class="actions">'+action("execute","Виконати рішення",true)+'</div>';
    if(pid===latest && (phase<2||phase===4&&now<p.readyAt)){
      panel+='<div class="info">Тестовий час Anvil. Перехід завершує фазу для всіх гаманців.<div class="actions">'+
        action("advance",["Завершити фіксацію","Завершити розкриття"][phase]||"Завершити затримку")+'</div></div>';
    }
  }
  return '<div class="lanes">'+header+'<section class="card">'+panel+'</section></div>';
}

async function send(key,method,args){
  await checkWallet();
  const data=abi[key].encodeFunctionData(method,args);
  const params=[{from:user,to:cfg[key],data}];
  message("Очікуємо на підтвердження гаманця");
  const methodName="eth_sendTransaction";
  const hash=injected
    ? await window.ethereum.request({method:methodName,params})
    : await rpc(methodName,...params);
  message("Транзакцію надіслано",hash);
  for(let i=0;i<60;i++){
    const r=await rpc("eth_getTransactionReceipt",hash);
    if(r){
      if(!Number(r.status)){
        message("Транзакцію відхилено",hash);
        throw Error("Контракт відхилив дію. Перевірте роль, фазу та баланс скарбниці.");
      }
      message("Підтверджено · "+method,hash);
      return;
    }
    await new Promise(resolve=>setTimeout(resolve,1000));
  }
  throw Error("Квитанція ще не надійшла. Перевірте хеш перед наступною спробою.");
}
async function transact(act){
  if(!user||busy)return;
  busy=true;current=act;
  document.querySelectorAll("button,select").forEach(b=>b.disabled=true);
  try{
    if(act==="propose"){
      const desc=$("description").value.trim(), amount=$("amount").value.replace(",",".");
      if(!desc||ethers.toUtf8Bytes(desc).length>256||!/^\d+(\.\d{1,18})?$/.test(amount)||ethers.parseEther(amount)<=0n)
        throw Error("Введіть опис до 256 байтів і додатну суму в ETH.");
      await send("dao",act,[cfg.accounts[1].address,ethers.parseEther(amount),desc]);
    }else if(act==="yes"||act==="no"){
      const key=secretKey();
      const vote=JSON.parse(sessionStorage.getItem(key))||{support:act==="yes",salt:ethers.hexlify(ethers.randomBytes(32))};
      if(vote.support!==(act==="yes"))throw Error("Попередню сіль збережено. Перевірте попередню спробу голосування.");
      sessionStorage.setItem(key,JSON.stringify(vote));
      const types=["uint256","address","uint256","address","bool","bytes32"];
      const preimage=ethers.AbiCoder.defaultAbiCoder().encode(types,
          [31337,cfg.dao,pid,user,vote.support,vote.salt]);
      const commitment=ethers.keccak256(preimage);
      try{await send("dao","commitVote",[pid,commitment])}
      catch(e){if(e.code===4001)sessionStorage.removeItem(key);throw e}
    }else if(act==="reveal"){
      const key=secretKey(), vote=JSON.parse(sessionStorage.getItem(key));
      if(!vote)throw Error("Немає солі. Відкрийте вкладку, у якій ви голосували.");
      await send("dao","revealVote",[pid,vote.support,vote.salt]);
      sessionStorage.removeItem(key);
    }else if(act==="advance")await api("advance",{id:pid});
    else if(act==="claim")await send("treasury","claim",[]);
    else if(["finalize","execute"].includes(act))await send("dao",act,[pid]);
    await poll(true);
  }finally{
    current=null;busy=false;
    document.querySelectorAll("button,select").forEach(b=>b.disabled=false);
  }
}
async function click(evt){
  const b=evt.target.closest("button,a");
  if(!b||busy)return;
  $("alert").hidden=true;
  const d=b.dataset;
  if(d.tx){evt.preventDefault();await receipt(d.tx)}
  if(d.tab){tab=d.tab;await render()}
  if(d.open){pid=Number(d.open);$("proposal").value=pid;await render()}
  if(d.act)await transact(d.act);
  if(b.id==="wallet"||b.id==="choose")wallets();
  if(b.id==="connect")await setUser(cfg.accounts[$("local").value].address);
  if(b.id==="disconnect")await setUser(null);
  if(b.id==="metamask")await external();
  if(b.id==="verify"||b.id==="verifyLocal")await verify(b.id==="verifyLocal");
}
async function init(){
  cfg=await api("config");
  abi=Object.fromEntries(Object.entries(cfg.abi).map(([k,v])=>[k,new ethers.Interface(v)]));
  await checkWallet();
  await poll(true);
  document.addEventListener("click",e=>click(e).catch(problem));
  for(const name of ["chainChanged","accountsChanged"])window.ethereum?.on?.(name,()=>{
    if(injected)setUser(null).then(()=>message("Мережу або гаманець змінено. Підключіться знову.")).catch(problem);
  });
  setInterval(()=>{if(!busy&&!polling)poll().catch(problem)},2500);
}
init().catch(problem);
