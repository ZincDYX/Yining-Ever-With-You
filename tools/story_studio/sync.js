// The browser submits a reviewed, allowlisted patch. No drafts, player saves or arbitrary paths.
const connected = location.protocol==="http:" && location.hostname==="127.0.0.1";
const officialFields = chapters.flatMap(c=>c.fields).filter(f=>!f.private);
const eligible = new Map(officialFields.map(f=>[f.id,f]));
let published=base.story, handle=null, trial="remember", object="book_01";
function seedSettings(){
  if(!connected){
    try {
      const saved=JSON.parse(localStorage.getItem(key+".published"));
      if(saved?.format===base.story.format && saved.revision>published.revision) published=saved;
    } catch {}
  }
  for(const [id,text] of Object.entries(published.finals)){
    if(eligible.has(id) && !book.answers[id]) book.answers[id]={text,stage:"final"};
  }
}
function mapping(f){
  if(f.bind) return f.bind;
  if(f.kind==="prop") return "dates.objects."+f.id.slice(5);
  if(f.kind==="ending") return "dates.endings."+f.id.slice(7);
  if(f.sample) return "dates."+f.id;
  if(["routine","anchors","flaw","names","bio","voice"].includes(f.id)) return "聊天模型参考";
  if(f.id==="invite") return "邀请缘由问答";
  return "团队剧情参考";
}
function sameVersion(a,b){
  return a?.format===b.format && a.revision===b.revision && a.finals &&
      Object.keys(a.finals).length===Object.keys(b.finals).length &&
      Object.entries(b.finals).every(([k,v])=>v===a.finals[k]);
}
function validateEdition(edition){
  const phrases=new Set();
  for(const [id,text] of Object.entries(edition.finals)){
    const f=eligible.get(id);
    if(!f || typeof text!=="string" || !text.trim() || issue(f,text)) throw Error("请检查定稿字段 "+id+" 的格式。");
  }
  for(const [id,values] of Object.entries(base.dates.objects)){
    const lines=edition.finals["prop_"+id]?.split("\n")||values;
    for(const phrase of lines.slice(2)){
      const normalized=phrase.trim().normalize("NFKC").replace(/\s|[。.！!]+$/g,"");
      if(phrases.has(normalized)) throw Error("不同物件的记对、记错示例必须能区分。");
      phrases.add(normalized);
    }
  }
}
const changedMessage="仓库定稿有更新，本次没有覆盖。请先备份手记，再重新打开仓库版对照。";
async function saveEdition(next){
  validateEdition(next);
  if(connected){
    const result=await fetch("/save",{method:"POST",headers:{"Content-Type":"application/json","X-Yining-Editor":"1"},
      body:JSON.stringify({previous:published,candidate:next})});
    if(result.status===409) throw Error(changedMessage);
    if(!result.ok) throw Error("仓库拒绝了本次保存，请检查台词长度、年龄和重复的物件陈述。");
  } else {
    if(!window.showOpenFilePicker) throw Error("请用桌面 Chrome、Edge，或双击仓库中的 scripts/studio.cmd。");
    if(!handle) [handle]=await window.showOpenFilePicker({multiple:false,types:[{description:"story.json",accept:{"application/json":[".json"]}}]});
    if(handle.name!=="story.json"){handle=null;throw Error("请只选择仓库 config 目录下的 story.json。");}
    const writer=await handle.createWritable({mode:"exclusive"});
    try {
      const previous=JSON.parse(await (await handle.getFile()).text());
      if(!sameVersion(previous,published)) throw Error(changedMessage);
      await writer.write(JSON.stringify(next,null,2)+"\n");
      await writer.close();
    }catch(e){await writer.abort().catch(()=>{});handle=null;throw e;}
    try {localStorage.setItem(key+".published",JSON.stringify(next));} catch {}
  }
  published=next;
}
function syncDialog(){
  const changes=officialFields.filter(f=>answer(f.id).stage==="final" &&
    answer(f.id).text.trim() && answer(f.id).text.trim()!==published.finals[f.id]);
  const previous=Object.keys(published.finals).filter(id=>eligible.has(id));
  modal("保存到项目仓库",`<p>当前定稿 v${published.revision} · ${connected?"已连接项目。":"离线手记。首次保存需选择仓库内的 config/story.json，或双击 scripts/studio.cmd 打开仓库版。"}</p>
    <p>只写入勾选的定稿。私人草稿、讨论项和自由页均不写入。未勾选的旧版定稿继续生效。</p>
    <h3>待保存 · ${changes.length} 项</h3>
    ${changes.map(f=>`<label class="change"><input type="checkbox" data-put="${f.id}" checked>${esc(f.title)}
      <small>${esc(mapping(f))}</small>
      ${published.finals[f.id]?`<del>${esc(published.finals[f.id])}</del>`:""}
      <span>${esc(answer(f.id).text.trim())}</span></label>`).join("")}
    ${!changes.length?"<p>在写作台把一条答案标为「已定稿」，再回到这里。</p>":""}
    ${previous.length?`<details><summary>查看或撤下已有定稿</summary>
      ${previous.map(id=>`<label class="change"><input type="checkbox" data-remove="${id}">撤下 · ${esc(eligible.get(id).title)}<span>${esc(published.finals[id])}</span></label>`).join("")}</details>`:""}
    <p>保存后，Agent 在下一次请求读取定稿。开场和结局在对应场景生效。远端聊天模型可能收到角色信息。GitHub 仓库公开，上传前请另行检查。</p>
    <div class="toolbar"><button id="doSync" class="solid">写入 config/story.json</button>
    <button id="syncHelp">如何同步 GitHub</button></div><p id="syncError" class="warning" role="alert"></p>`);
  el("syncHelp").onclick=()=>modal("同步 GitHub",`<p>先保存到本地仓库，再双击项目里的 scripts/sync-story.cmd。检查差异并输入 PUSH 后，脚本只提交 config/story.json 到当前功能分支。不会直接改 main。</p>
    <p>团队在相应分支拉取，或等 PR 合并后更新 main。未定稿的想法请用「导出团队版」分享。</p>`);
  el("doSync").onclick=async e=>{
    const btn=e.currentTarget;
    const put=Array.from(document.querySelectorAll("[data-put]:checked"),x=>x.dataset.put);
    const remove=Array.from(document.querySelectorAll("[data-remove]:checked"),x=>x.dataset.remove);
    if(!put.length && !remove.length){el("syncError").textContent="请先选择要保存或撤下的定稿。";return;}
    if(put.some(id=>remove.includes(id))){el("syncError").textContent="同一条定稿不能同时更新和撤下。";return;}
    const next=structuredClone(published);
    next.revision++;
    for(const id of put) next.finals[id]=answer(id).text.trim();
    for(const id of remove) delete next.finals[id];
    btn.disabled=true;
    try{
      await saveEdition(next);
      for(const id of remove) if(book.answers[id]) book.answers[id].stage="draft";
      save();
      closeDialog();
      if(!el("workspace").hidden) editor(active);
      else if(!el("brief").hidden) teamView(role,discussions);
      else rehearse();
      notify("本地仓库已保存 v"+published.revision+"，尚未上传 GitHub。");
      afterEdition();
    }catch(err){
      if(el("syncError")) el("syncError").textContent=err.name==="AbortError"?"已取消，本次没有写入。":err.message;
    }finally{btn.disabled=false;}
  };
}
const choices={
  remember:["记得细节","正确复述会让她感到被在意。"],repeat:["重复询问","听过再问会有轻微失落。没听清请求复述不会计入。"],
  wrong:["记混细节","只有和已讲过的错误示例相符时才记混，不会扣信任。"],
  friend:["普通社交","正常社交不改变信任。"],uncertain:["对他人心动","产生疑虑，仍会先问清楚。"],
  repair:["澄清误会","撤回最近的误会，重新计算心理状态。"],edge:["坦承背叛","信任跌至临界值，隔夜后不安加深。"],
  end:["连续两次坦承","信任跌破下限，剧情结束。"]
};
function rehearsed(id,defaultValue){
  const a=answer(id);
  return (a.stage==="final" && a.text.trim()) || published.finals[id] || defaultValue;
}
function rehearse(){
  view(false);
  el("workspace").hidden=true;
  el("rehearse").hidden=false;
  el("write").setAttribute("aria-pressed",false);
  el("dates").setAttribute("aria-pressed",true);
  el("menu").disabled=true;
  setZen(false);
  const res=base.trials[trial], ending=res.ending;
  const line=rehearsed("ending_"+ending,base.dates.endings[ending]);
  const [fact,echo,right,wrong]=rehearsed("prop_"+object,base.dates.objects[object].join("\n")).split("\n");
  const asks={remember:right,repeat:base.objects.items.find(o=>o.id===object).name+"有什麼故事？",wrong,
    friend:"我和朋友去吃飯。",uncertain:"我好像喜歡上別人了。",repair:"我好像喜歡上別人了。 → 我沒有喜歡別人。",edge:"我出軌了。",end:"我出軌了。 → 我出軌了。"};
  const usesObject=["remember","repeat","wrong"].includes(trial);
  const stages=[["之前",res.before],["此刻",res.after],["下次见面",res.next]];
  el("rehearse").innerHTML=`<div class="eyebrow">EVER WITH YOU　/　约会预演</div>
    <h1>同一句话，明天还记得吗？</h1>
    <p class="intro">${esc(rehearsed("opening",base.dates.opening))}</p>
    <div class="pills">${Object.entries(choices).map(([id,[name]])=>`<button data-trial="${id}" aria-pressed="${trial===id}">${name}</button>`).join("")}</div>
    <article class="sample">
     ${usesObject?`<div class="row"><label>物件　<select id="propPick">${Object.keys(base.dates.objects).map(id=>`<option value="${id}" ${id===object?"selected":""}>${esc(base.objects.items.find(o=>o.id===id).name)}</option>`).join("")}</select></label>
       <button data-jump="prop_${object}">修改物品故事 ↗</button></div>
       <p>以寧　${esc(fact)}</p>`:""}
     <p class="playerLine">玩家　${esc(asks[trial])}</p>
     <p>${choices[trial][1]}</p>
    </article>
    <h2>三层心理</h2>
    <p class="intro">人格层稳定。依恋焦虑 ${base.psychology.traits.attachment_anxiety}，依恋回避 ${base.psychology.traits.attachment_avoidance}。下方显示关系层和即时情绪层。</p>
    <div class="stats"><span></span>${stages.map(([s])=>`<b>${s}</b>`).join("")}
    ${[["信任","trust"],["疑虑","concern"],["心情","mood"]].map(([label,k])=>`<b>${label}</b>${stages.map(([,v])=>v?`<div><i style="width:${v[k]*100}%"></i><span>${Math.round(v[k]*100)}</span></div>`:"<span>—</span>").join("")}`).join("")}</div>
    <article class="result"><div class="row"><h3>${esc(line.split("｜")[0])}</h3><button data-jump="ending_${ending}">改写这段收尾 ↗</button></div>
    <p>${esc(line.split("｜")[1]||"")}</p>
    ${res.next?`<p>下次见面　${esc(ending==="edge"?rehearsed("fragile",base.dates.fragile):rehearsed("return",usesObject?"你來啦。還想聊聊之前提過的"+base.objects.items.find(o=>o.id===object).name+"嗎？":base.dates.return))}</p>`:"<p>这是终局，重新开始需重置存档。</p>"}
    ${usesObject?`<p>再看这件物品　${esc(echo)}</p>`:""}</article>
    <p class="intro">固定示例由项目的心理模块在独立内存中计算，按百分制展示。物品场景假设已共同观察并听完介绍。文案优先预览手记定稿，数值不随改字变化。不会读取玩家存档。</p>`;
  if(el("propPick")) el("propPick").onchange=e=>{object=e.target.value;rehearse();};
  el("rehearse").querySelectorAll("[data-trial]").forEach(b=>b.onclick=()=>{trial=b.dataset.trial;rehearse();});
}
