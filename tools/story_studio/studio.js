const paths={
  mic:"M9 5a3 3 0 0 1 6 0v7a3 3 0 0 1-6 0zM5 11a7 7 0 0 0 14 0M12 18v4m-4 0h8",
  stop:"M6 6h12v12H6z",
  door:"M3 21h18M5 21V4h14v17M8 21V5l8-2v18M12 12v1",
  sun:"M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5 M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0",
  heart:"M12 21 4 13C-3 5 7 0 12 7 17 0 27 5 20 13Z",
  threads:"M13 9a5 5 0 1 1-6-2m4 8a5 5 0 1 1 6 2",
  lamp:"M4 13l4-10h8l4 10zM12 13v7m-5 1h10m-1-8v4",
  sound:"M2 10v4m4-8v12m4-16v20m4-15v10m4-13v16m4-11v6",
  cloud:"M6 18a5 5 0 1 1 0-10 7 7 0 0 1 13 2 4 4 0 0 1 0 8z",
  moon:"M20.5 15.5A9 9 0 0 1 8.5 3.4 9.2 9.2 0 1 0 20.5 15.5Z M17 3v6m-3-3h6",
  page:"M5 3h10l4 4v14H5z M14 3v6h5M8 13h8m-8 4h6",
  pen:"M4 20l6-1L21 8l-5-5L5 14zM13 6l5 5M4 20l4-4",
  folder:"M3 6a2 2 0 0 1 2-2h5l3 3h6a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2zM3 10h18",
  team:"M15 8a4 4 0 1 1-8 0 4 4 0 0 1 8 0M3 20v-1a5 5 0 0 1 5-5h6a5 5 0 0 1 5 5v1m-1-16q5 4 0 8m2 3q3 1 3 5",
  focus:"M3 9V3h6m6 0h6v6m0 6v6h-6m-6 0H3v-6",
  share:"M12 15V3m-5 5 5-5 5 5M4 13v7h16v-7",
  check:"m5 12 4 4 10-10",
  done:"M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M7 12l3 3 7-7",
  star:"M10 3q0 9 9 9-9 0-9 9 0-9-9-9 9 0 9-9ZM19 2v6m-3-3h6",
  arrow:"M4 12h16m-6-6 6 6-6 6",
  left:"M15 5l-7 7 7 7",right:"M9 5l7 7-7 7",down:"M6 9l6 6 6-6",plus:"M12 4v16M4 12h16",
  refresh:"M3 5v6h6M4 10a8 8 0 1 1 1 7",x:"M5 5l14 14M5 19 19 5",menu:"M3 6h18M3 12h18M3 18h18",
  lock:"M5 10h14v11H5zM8 10V7a4 4 0 1 1 8 0v3m-4 4v3",
  save:"M12 3v12m-5-5 5 5 5-5M4 15v6h16v-6",
  book:"M2 5q5-2 10 1 5-3 10-1v15q-5-2-10 1-5-3-10-1zM12 6v15"
};
const icon = name=>`<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${paths[name]}"/></svg>`;
const el = id=>document.getElementById(id);
document.querySelectorAll("[data-icon]").forEach(x=>x.insertAdjacentHTML("afterbegin",icon(x.dataset.icon)));
let active=0, card=0, role="all", discussions=true, timer, last=null, blocked=false;
let book=fresh();
const current=()=>pages(book)[active];
const answer=id=>book.answers[id] || {stage:"draft",text:""};
const filled=f=>!!answer(f.id).text.trim();
const count=fields=>fields.filter(filled).length;
const confirmed=()=>Object.values(book.answers).filter(a=>a.stage==="final").length;
function notify(message) {
  clearTimeout(timer);
  el("toast").textContent=message;
  timer=setTimeout(()=>el("toast").textContent="",3400);
}
function problem(message) {
  el("alert").hidden=false;
  el("alert").textContent=message+" 请在「文件」中下载私人备份。";
  el("saved").textContent="未保存";
  blocked=true;
}
function load() {
  try {
    last=localStorage.getItem(key);
    if(last) {
      const raw=JSON.parse(last);
      book=validate(raw);
      if(Object.keys(raw.answers).some(id=>raw.answers[id].stage!==book.answers[id].stage))
        notify("部分旧定稿与新规则冲突，文字已保留为私人草稿。");
    }
    active=Math.max(0,Math.min(Number.parseInt(localStorage.getItem(key+".page"),10)||0,pages(book).length-1));
    el("saved").innerHTML=icon("done")+(last?"已存本机":"本机自动保存");
  } catch {
    problem("浏览器存储无法使用或旧草稿损坏，已暂停自动保存。");
  }
}
function save() {
  book.revision++;
  if(blocked) return;
  try {
    if(localStorage.getItem(key)!==last) return problem("另一个窗口已修改手记，本窗口暂停写入。");
    const json=JSON.stringify(book);
    localStorage.setItem(key,json);
    last=json;
    el("saved").innerHTML=icon("done")+"已存本机";
    queueReview();
  } catch { problem("浏览器无法写入或存储已满。"); }
}
window.addEventListener("storage",event=>{
  if((event.key===key || event.key===null) && event.newValue!==last)
    problem("另一个窗口已更改草稿，请先备份当前文字再刷新。");
});
window.addEventListener("beforeunload",e=>{
  if(blocked && book.revision){e.preventDefault();e.returnValue=true;}
});
function progress() {
  const all=allFields(book),done=count(all);
  el("total").textContent=`已写 ${done} / ${all.length}`;
  el("meter").style.width=done*100/all.length+"%";
  pages(book).forEach((c,i)=>{
    const n=count(c.fields);
    el("count"+i).innerHTML=n===c.fields.length?icon("done"):n+"/"+c.fields.length;
  });
  el("summary").textContent=`关键问题 ${count(core)}/${core.length}　定稿 ${confirmed()}`;
  el("next").innerHTML=icon("arrow")+(count(core)===core.length?"查看团队对齐":"下一个关键问题");
}
function drawer(show) {
  document.body.classList.toggle("open",show);
  el("shade").hidden=!show;
  el("menu").setAttribute("aria-expanded",show);
  if(show) el("closeMenu").focus();
}
function sidebar() {
  el("chapters").innerHTML=pages(book).map((c,i)=>`<button data-go="${i}" ${active===i?'aria-current="page"':""}>
     ${icon(c.icon)}<span>${esc(c.name)}</span><small id="count${i}"></small></button>`).join("");
  progress();
}
function showCard(n) {
  const cards=current().prompts;
  card=n%cards.length;
  const [title,text]=cards[card];
  el("spark").innerHTML=`<h3>${esc(title)}</h3><p>${esc(text)}</p>`;
  el("dots").innerHTML=cards.map((_,i)=>`<button data-card="${i}" aria-label="灵感 ${i+1}" aria-pressed="${i===card}"></button>`).join("");
}
function notesForPage() {
  const items=[
    "和玩家已是恋人。初次到访指的是来她家，初遇可以写在第四章。",
    "她是虚构的台湾成年女性。年龄可留白，模型尺寸和角色设定身高可分别记录。",
    "原有目标是让来访的恋人自在，一起探索身边事物，同时保有自己的生活步调。",
    "只有双方认可的虚构前史才适合放进开场配置。尚未发生的事，留给玩家选择。",
    "原型可注视、查看、指向物品和切换台灯。日记不开放操作。其他动作可先记为提案。",
    base.character.language.style,
    "尊重离开和现实社交。她可以不安和生气，也能先问清楚、说出界线，给彼此空间。",
    "约好一起看书和一起看过书要分开。共同经历需要有效的场景回执和共同参与证据。"
  ];
  el("notes").innerHTML=`<b>${icon("book")} 写作参考</b>
    <p>${esc(items[active]||"自由页和标题默认保密。把正文改为待讨论或已定稿，标题会一起分享。")}</p>
    <button id="tips">${icon("lock")} 哪些内容会给队友看？</button>`;
  el("tips").onclick=privacy;
  // Bring the author's own lines back into view without copying them to another answer.
  const links=[
    ["meeting","names","duration"],["invite","door"],["day","routine","interests"],
    ["invite","flaw","anchors"],["door","home","routine","interests"],["firstLine","names","flaw"],
    ["canon","flaw","names"],["firstLine","door","choice","repair","books","lamp","invite"]
  ];
  const fields=allFields(book);
  const earlier=(links[active]||[]).map(id=>fields.find(f=>f.id===id)).filter(filled);
  if(earlier.length){
    const aside=document.createElement("section");
    aside.className="echo";
    el("notes").prepend(aside);
    function show(n) {
      const f=earlier[n];
      const a=answer(f.id);
      aside.innerHTML=`<b>${icon("threads")} 可以呼应的细节</b>
        <div>${esc(f.title)}</div><p>${esc(a.text.trim())}</p>
        <div class="row"><button id="revisit">查看原文</button>
        ${earlier.length>1?'<button id="another">换一条</button>':""}</div>`;
      el("revisit").onclick=()=>modal(f.title,`<p class="verbatim">${esc(a.text)}</p><p>来源 · ${stageNames[a.stage]}</p>`);
      if(el("another")) el("another").onclick=()=>show((n+1)%earlier.length);
    }
    show(0);
  }
}
function statusHTML(f,a) {
  if(f.private) return `<span class="status">${icon("lock")}仅自己</span>`;
  return `<div class="status" id="state-${f.id}" data-stage="${a.stage}">
    <span>${stageNames[a.stage]}</span>${icon("down")}
    <select aria-label="${esc(f.title)}的分享状态" data-state="${f.id}">
    ${Object.entries(stageNames).map(([k,t])=>`<option value="${k}" ${k===a.stage?"selected":""}>${t}</option>`).join("")}
    </select></div>`;
}
function fieldHTML(f) {
  const a=answer(f.id);
  const help=f.private?"仅保存在私人手记和备份":roleList(f.roles)+(f.custom?"":"　·　"+mapping(f));
  const sample=f.sample?`<details class="example"><summary>查看游戏当前台词</summary>
    <div>${esc(published.finals[f.id]||f.sample)}</div><button data-sample="${f.id}">以这版为起点</button></details>`:"";
  const objects=f.objects?`<div class="small intro">${f.objects.join("　·　")}</div>`:"";
  return `<section class="entry" id="entry-${f.id}">
    <div class="row"><label for="text-${f.id}">${f.core?'<span class="core">关键</span>':""}${esc(f.title)}</label>${statusHTML(f,a)}</div>
    ${sample}<textarea id="text-${f.id}" data-field="${f.id}" rows="${f.lines || 4}" ${f.kind==="age"?'inputmode="numeric"':""}
       aria-describedby="help-${f.id} err-${f.id}" placeholder="${esc(f.prompt)}"></textarea>
    <div class="meta"><span id="help-${f.id}">${icon(f.private?"lock":"team")}${help}</span>
      <div class="fieldTools"><button data-speak="${f.id}">${icon("mic")}口述</button>
      <button data-refine="${f.id}">${icon("star")}润色</button><span id="size-${f.id}"></span></div></div>
    ${objects}<div class="warning" id="err-${f.id}" role="alert" hidden></div>
    <button class="reviewFlag" id="check-${f.id}" hidden></button>
  </section>`;
}
function resize(node) {
  if(!node.offsetWidth) return;
  node.style.height="auto";
  node.style.height=(node.scrollHeight+2)+"px";
}
function indicators(f) {
  const a=answer(f.id),msg=issue(f,a.text),err=el("err-"+f.id);
  err.hidden=!msg;
  err.textContent=msg;
  el("size-"+f.id).textContent=len(a.text.trim())+" 字";
  if(!f.private) {
    const node=el("state-"+f.id);
    node.dataset.stage=a.stage;
    node.querySelector("span").textContent=stageNames[a.stage];
    node.querySelector("select").value=a.stage;
  }
}
function editor(i,jump) {
  active=i;
  const c=current(),free=i>=chaptersCount;
  view(false);
  try {localStorage.setItem(key+".page",i);} catch {}
  sidebar();
  el("chapterNo").innerHTML=free?"自由页":`<em>CHAPTER ${String(i+1).padStart(2,"0")}</em> / ${c.name}`;
  el("heading").innerHTML=`<h1>${esc(c.title)}</h1><p>${esc(c.lead)}</p>${free?'<button id="rename">修改标题</button>':""}`;
  if(free) el("rename").onclick=()=>freePage(c.fields[0].id);
  el("questions").innerHTML=c.fields.map(fieldHTML).join("");
  for(const f of c.fields){
    const input=el("text-"+f.id);
    input.value=answer(f.id).text;
    indicators(f);
    resize(input);
  }
  el("turn").innerHTML=`${i?`<button data-go="${i-1}">${icon("left")} 上一章</button>`:"<span></span>"}
    ${i+1<pages(book).length?`<button class="solid" data-go="${i+1}">下一章　${esc(pages(book)[i+1].name)} ${icon("arrow")}</button>`:
    '<button class="solid" id="toTeam">查看团队对齐</button>'}`;
  if(el("toTeam")) el("toTeam").onclick=()=>teamView();
  showCard(0);
  notesForPage();
  paintReview();
  window.scrollTo(0,0);
  if(jump){
    el("entry-"+jump).scrollIntoView({block:"start"});
    el("text-"+jump).focus({preventScroll:true});
  }
}
function goTo(id) {
  const i=pages(book).findIndex(c=>c.fields.some(f=>f.id===id));
  if(i>=0) editor(i,id);
}
function updateField(node) {
  const id=node.dataset.field;
  if(!id) return;
  const f=current().fields.find(f=>f.id===id);
  const prior=answer(id);
  if(node.value===prior.text) return;
  if(prior.stage!=="draft") notify("文字已变化，已转回私人草稿。分享前请重新确认。");
  book.answers[id]={text:node.value,stage:"draft"};
  resize(node);
  indicators(f);
  progress();
  save();
}
el("questions").addEventListener("input",e=>updateField(e.target));
el("questions").addEventListener("change",e=>{
  const id=e.target.dataset.state;
  if(!id) return;
  const a=answer(id),f=current().fields.find(x=>x.id===id);
  const stage=e.target.value;
  if(stage!=="draft" && !a.text.trim()) notify("请先写下内容。");
  else if(stage==="final" && issue(f,a.text)) notify(issue(f,a.text));
  else {
    a.stage=stage;
    save();
    progress();
    notify(stage==="draft"?"已从团队版移除":stage==="final"?"已加入团队版定稿":"已标记为待讨论，团队版中可见");
  }
  indicators(f);
});
el("next").onclick=()=>{
  const next=core.find(f=>!filled(f));
  if(next) goTo(next.id); else teamView();
};
function view(team) {
  drawer(false);
  el("rehearse").hidden=true;
  el("dates").setAttribute("aria-pressed",false);
  el("workspace").hidden=team;
  el("brief").hidden=!team;
  el("write").setAttribute("aria-pressed",!team);
  el("team").setAttribute("aria-pressed",team);
  el("menu").disabled=team;
  if(team) setZen(false);
}
function teamView(filter="all",include=true) {
  view(true);
  role=filter;
  discussions=include;
  const data=shared(book,role,include);
  el("brief").innerHTML=`<div class="eyebrow">EVER WITH YOU · 团队对齐</div>
    <h1>沈以寧的故事</h1>
    <p class="intro">私人草稿只留在写作台。按分工查看定稿、讨论项和仍未确认的关键问题。</p>
    <div class="pills">${Object.entries(roles).map(([r,t])=>`<button data-role="${r}" aria-pressed="${r===role}">${t}</button>`).join("")}</div>
    <div class="row"><label><input type="checkbox" id="include" ${include?"checked":""}> 包含待讨论</label>
    <button id="print">打印 / 存为 PDF</button></div>
    ${briefBody(data,role,true)}`;
  el("include").onchange=e=>teamView(role,e.target.checked);
  el("print").onclick=()=>window.print();
  window.scrollTo(0,0);
}
function modal(title,body) {
  releaseVoice();
  el("dlgTitle").textContent=title;
  el("content").innerHTML=body;
  if(!el("dialog").open) el("dialog").showModal();
  el("dialog").scrollTop=0;
}
function closeDialog(){releaseVoice(); el("dialog").close();}
el("dialog").addEventListener("cancel",releaseVoice);
function option(id,name,label,info) {
  return `<button class="option" id="${id}">${icon(name)}<span><b>${label}</b><small>${info}</small></span></button>`;
}
function download(filename,body,type) {
  const url=URL.createObjectURL(new Blob([body],{type:type+";charset=utf-8"}));
  const link=document.createElement("a");
  link.href=url;
  link.download=filename;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(()=>URL.revokeObjectURL(url),30000);
}
const fileTime=()=>stamp().replace(/[: ]/g,"-");
function shareDialog() {
  const filter=el("brief").hidden?"all":role, include=el("brief").hidden?true:discussions;
  modal("导出团队版",`<p>只导出已有设定、已选文字和未确认的关键问题。自由页正文共享时，标题也会共享。</p>
    <label>交给谁<select id="audience">${Object.entries(roles).map(([r,t])=>`<option value="${r}" ${r===filter?"selected":""}>${t}</option>`).join("")}</select></label>
    <label><input type="checkbox" id="withTalk" ${include?"checked":""}>包含「待讨论」文字</label>
    <p id="shareCount"></p>
    ${option("preview","book","预览这份对齐稿","确认队友可见的内容，再决定是否导出。")}
    ${option("html","share","下载离线网页","直接发给队友。全组版可以切换 A、B、C 视角，无需安装。")}
    ${option("md","page","下载 Markdown","便于放进团队文档，或对比两次定稿。")}
    <p>只在本机生成文件，不会自动发送或同步。</p>`);
  const audience=el("audience"),check=el("withTalk");
  const counts=()=>{
    const entries=shared(book,audience.value,check.checked).sections.flatMap(c=>c.entries);
    const n=entries.filter(a=>a.stage==="final").length;
    el("shareCount").textContent=`本次含 ${n} 条定稿，${entries.length-n} 条待讨论。私人草稿不导出。`;
  };
  counts();
  audience.onchange=check.onchange=counts;
  el("preview").onclick=()=>{closeDialog();teamView(audience.value,check.checked);};
  for(const type of ["html","md"]) el(type).onclick=()=>{
    const make=type==="html"?shareHTML:shareMarkdown;
    download("以寧-对齐稿-"+audience.value+"-"+fileTime()+"."+type,make(book,audience.value,check.checked,stamp()),type==="html"?"text/html":"text/markdown");
    closeDialog();
    notify("已请求下载对齐稿，请查看浏览器下载列表。");
  };
}
function privacy() {
  modal("写作和分享",`<p>各章可以任意跳着写。标「关键」的是建议优先写的题，其他想法都可以慢慢补。</p>
    <h3>每一题单独决定</h3>
    <p>私人草稿只有本机和私人备份里可见。待讨论可以给队友提意见。已定稿可作为制作依据。改字后，该条会自动转回草稿。</p>
    <p>问题下方的 A、B、C 分别代表角色与记忆、场景交互、语音表演。自由页定稿或提交讨论后面向全组。</p>
    <h3>记得做一份私人备份</h3>
    <p>自动保存使用当前浏览器的本地存储。换浏览器、移动手记、清理数据或关闭隐私窗口可能丢失进度。文件未加密，请使用虚构信息。</p>
    <p>发给队友请用「导出团队版」。已经下载的旧稿不会随手记变化。</p>
    ${option("fileHelp","folder","文件与备份","备份、恢复手记或下载配置。")}`);
  el("fileHelp").onclick=files;
}
function profile() {
  modal("沈以寧 · 已有设定",`<p>来自项目中的角色、情境配置和设定底稿。</p>${facts()}
    <h3>房间还在打样</h3><p>${esc(objectInfo())}</p>
    <p>道具是原型中的交互样品。演示用的茶饮偏好和共同阅读不属于两人的前史。明信片上的场景仅供联想。</p>
    ${option("toBio","pen","补充她的日常","职业、故乡、兴趣和生活习惯")}`);
  el("toBio").onclick=()=>{closeDialog();editor(1);};
}
function freePage(id,inspiration) {
  const page=book.extra.find(p=>p.id===id);
  drawer(false);
  modal(page?"修改自由页标题":"新建自由页",`<label>标题<input type="text" id="freeTitle" maxlength="80" placeholder="例如，台风天没有寄出的信"></label>
    ${inspiration?`<p>灵感提示 · ${esc(inspiration[1])}</p><p>提示只在写作台显示，不会自动写入正文。</p>`:""}
    <p>正文默认为私人草稿。分享正文后，标题也会进入团队版。</p>
    <div class="toolbar"><button class="solid" id="create">${page?"保存标题":"开始写作"}</button></div>`);
  const input=el("freeTitle");
  input.value=page?.title||inspiration?.[0]||"";
  input.focus();
  el("create").onclick=()=>{
    const title=input.value.trim();
    if(!title) {input.focus();input.setCustomValidity("请为这一页取一个标题");input.reportValidity();return;}
    if(page){
      if(title!==page.title && book.answers[id]) {
        book.answers[id].stage="draft";
        notify("标题已修改，整页已转回私人草稿。");
      }
      page.title=title;
    } else {
      id="free_"+crypto.randomUUID();
      book.extra.push({id,title,seed:inspiration?.[1]});
    }
    save();
    closeDialog();
    goTo(id);
  };
  input.oninput=()=>input.setCustomValidity("");
  input.onkeydown=e=>{if(e.key==="Enter" && !e.isComposing) el("create").click();};
}
function files() {
  let previous=false;
  try {previous=!!localStorage.getItem(key+".previous");} catch {}
  modal("文件与备份",`<p>手记保存在当前浏览器。换设备、移动文件或清理浏览器前，请下载一份备份。</p>
    ${option("backup","save","下载私人备份 · JSON","包含全部草稿、私人页和确认状态，请勿作为团队版发送。")}
    ${option("restore","folder","从备份恢复","选择此前下载的私人 JSON 文件，确认后再替换。")}
    ${previous?option("previous","refresh","找回上次导入前的手记","保留最近一次导入前的版本。"):""}
    ${option("saveSettings","save","保存定稿到项目","包含游戏台词、物品、结局与角色设定。")}
    ${option("settings","book","另存基础角色与情境","兼容旧版的独立文件，不含约会脚本。")}
    ${option("guide","lock","使用与隐私","自动保存、草稿状态和团队版的区别。")}<p id="fileErr" class="warning" role="alert"></p>`);
  el("backup").onclick=()=>{
    download("以寧-私人备份-"+fileTime()+".json",JSON.stringify(book,null,2),"application/json");
    closeDialog();
    notify("已请求下载私人备份，请妥善保存。");
  };
  el("restore").onclick=()=>el("import").click();
  if(previous) el("previous").onclick=()=>loadBackup(localStorage.getItem(key+".previous"));
  el("settings").onclick=configDialog;
  el("saveSettings").onclick=syncDialog;
  el("guide").onclick=privacy;
}
function loadBackup(raw) {
  let restored;
  try {restored=validate(JSON.parse(raw));}
  catch {
    el("fileErr").textContent="无法读取这份手记，请选择完整的以寧私人备份 JSON。现有文字未改变。";
    return;
  }
  const n=allFields(restored).filter(f=>restored.answers[f.id]?.text.trim()).length;
  modal("确认恢复手记",`<p>选中的备份有 ${n} 条文字，${restored.extra.length} 个自由页。恢复将替换当前 ${count(allFields(book))} 条文字。</p>
    <p>将保留导入前的版本，可在「文件」中找回。与一周年或字幕限制冲突的旧定稿将保留为草稿。</p>
    <div class="toolbar"><button id="cancelImport">取消</button><button id="confirmImport" class="solid">确认替换</button></div><p id="fileErr" role="alert"></p>`);
  el("cancelImport").onclick=files;
  el("confirmImport").onclick=()=>{
    try {
      if(blocked || localStorage.getItem(key)!==last) throw Error();
      localStorage.setItem(key+".previous",JSON.stringify(book));
      const raw=JSON.stringify(restored);
      localStorage.setItem(key,raw);
      last=raw;
    } catch {
      el("fileErr").textContent="暂时无法安全地替换手记，请备份当前文字后检查浏览器存储。";
      return;
    }
    book=restored;
    closeDialog();
    editor(0);
    notify("手记已恢复。");
  };
}
el("import").onchange=async e=>{
  const file=e.target.files[0];
  e.target.value="";
  if(!file) return;
  try {const raw=await file.text(); if(el("fileErr")) loadBackup(raw);}
  catch {if(el("fileErr")) el("fileErr").textContent="文件读取失败，现有文字未改变。";}
};
function configDialog() {
  const {config,changes}=exportedConfig(book);
  modal("导出 Agent 配置",`<p>只使用此手记随附的项目底稿和以下定稿字段。覆盖项包括身份、兴趣、交往时长和共同前史。目标、边界与口吻为补充项。</p>
    ${changes.length?`<ul>${changes.map(x=>`<li><code>${x}</code></li>`).join("")}</ul>`:"<p>暂无可写入的定稿，当前导出的是原始配置。</p>"}
    <p>导出前请核对虚构前史。普通剧情、私人草稿和待讨论内容不会被写入配置。</p>
    <p>文件仅下载到本机。与项目最新的 config 目录对比后再合入并重启服务。规则模式不会自动演出剧情，启用远端聊天时配置可能发给模型服务。</p>
    ${["character","scenario"].map(name=>option(name,"save",name+".json",name==="character"?"角色、兴趣、目标、边界与语言":"交往时长与双方确认的前史")).join("")}`);
  for(const name of ["character","scenario"]) el(name).onclick=()=>download(name+".json",JSON.stringify(config[name],null,2)+"\n","application/json");
}
function setZen(on) {
  document.body.classList.toggle("zen",on);
  el("focus").innerHTML=icon(on?"x":"focus")+(on?"退出专注":"专注写作");
  el("focus").setAttribute("aria-pressed",on);
}
const mobile=window.matchMedia("(max-width:760px)");
function adapt(){
  if(mobile.matches) el("mobileIdea").append(el("idea"));
  else el("rail").prepend(el("idea"));
  if(window.innerWidth>1010) drawer(false);
}
document.addEventListener("click",e=>{
  const button=e.target.closest("button");
  if(!button) return;
  const {go,card:idx,jump,role:r,sample}=button.dataset;
  if(button.dataset.speak) voiceDesk(button.dataset.speak,true);
  if(button.dataset.refine) voiceDesk(button.dataset.refine,false);
  if(sample) {
    const node=el("text-"+sample);
    if(node.value.trim() && !confirm("将用当前游戏台词替换本题文字，继续吗？")) return;
    node.value=published.finals[sample]||eligible.get(sample).sample;
    updateField(node);
    node.focus();
  }
  if(go!==undefined) editor(Number(go));
  if(idx!==undefined) showCard(Number(idx));
  if(jump) goTo(jump);
  if(r) teamView(r,discussions);
});
el("shuffle").onclick=()=>showCard(card+1);
el("fromCard").onclick=()=>freePage(undefined,current().prompts[card]);
el("write").onclick=()=>{if(el("workspace").hidden) editor(active);};
el("team").onclick=()=>teamView();
el("dates").onclick=()=>{rehearse();window.scrollTo(0,0);};
el("sync").onclick=syncDialog;
el("profile").onclick=profile;
el("file").onclick=files;
el("share").onclick=shareDialog;
el("add").onclick=()=>freePage();
el("close").onclick=closeDialog;
el("menu").onclick=()=>drawer(true);
el("shade").onclick=el("closeMenu").onclick=()=>drawer(false);
el("focus").onclick=()=>setZen(!document.body.classList.contains("zen"));
document.addEventListener("keydown",e=>{
  if(e.key==="Escape" && !el("dialog").open){
    if(document.body.classList.contains("open")) drawer(false);
    else setZen(false);
  }
});
window.addEventListener("resize",adapt);
new ResizeObserver(()=>document.querySelectorAll(".entry textarea").forEach(resize)).observe(el("paper"));
load();
seedSettings();
adapt();
editor(active);
connectTools();
