// Sharing is rebuilt from approved fields. Never serialize the editor DOM or private state.
const stamp = (date=new Date()) => new Intl.DateTimeFormat("sv-SE",{
  year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",second:"2-digit"
}).format(date);
const tag = a => `<span class="tag ${a.stage}">${stageNames[a.stage]}</span>`;
const roleList = s => s.split("").join(" · ");
const intro = "团队对齐稿 · 项目底稿和作者定稿供制作参考，剧情里的动作仍需在 Unity 和 Agent 中实现。";
const facts = () => `<ul>${existing().map(line=>`<li>${esc(line)}</li>`).join("")}</ul>`;
function briefBody(data,role,edit) {
  const jump = f => edit ? `<button data-jump="${f.id}">去写作台 ↗</button>` : "";
  return `<p class="intro">${notes[role]}</p>
    <article class="baseline"><h2>已有设定</h2>${facts()}
    ${role==="C"?"":`<p>当前原型道具 · ${esc(objectInfo())}</p>`}</article>
    ${data.sections.map(c=>`<article><h2>${esc(c.name)}</h2>
      ${c.entries.map(a=>`<section>
        <div class="row"><h3>${tag(a)}${esc(a.title)}</h3>${jump(a)}</div>
        <p>${esc(a.text)}</p>
        <small class="intro">${roleList(a.roles)}${a.objects?"　"+a.objects.join(" · "):""}</small>
      </section>`).join("")}</article>`).join("")}
    ${!data.sections.length?`<p class="intro">还没有选入这份对齐稿的文字。${edit?"在写作台把答案设为「待讨论」或「已定稿」即可加入。":""}</p>`:""}
    ${data.pending.length?`<article><h2>还需确认的问题</h2>
      <ul>${data.pending.map(f=>`<li>${esc(f.title)} <small>${roleList(f.roles)}</small> ${jump(f)}</li>`).join("")}</ul></article>`:""}`;
}
function shareHTML(state, filter, discussions, date) {
  const options=filter==="all"?Object.keys(roles):[filter];
  return `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
  <title>沈以寧 · 团队对齐稿</title><style>${document.querySelector("style").textContent}
  .role{margin:15px 5px 15px 0;accent-color:var(--wine)}
  .role+label{margin-right:18px;cursor:pointer;font-size:14px}
  .role:checked+label{color:var(--wine);font-weight:600}
  .version{display:none}
  ${options.map(r=>`#show-${r}:checked~#view-${r}{display:block}`).join("\n")}
  @media print{.role,.role+label{display:none}}</style></head><body>
  <main id="brief"><div class="eyebrow">EVER WITH YOU · ${date}</div><h1>沈以寧的故事</h1>
    <p class="intro">${intro} ${discussions?"含待讨论内容。":"仅收录定稿。"} </p>
    ${options.map((r,i)=>`<input class="role" name="role" id="show-${r}" type="radio" ${i?"":"checked"}><label for="show-${r}">${roles[r]}</label>`).join("")}
    ${options.map(r=>`<div class="version" id="view-${r}">${briefBody(shared(state,r,discussions),r,false)}</div>`).join("")}
  </main></body></html>`;
}
function shareMarkdown(state,role,discussions,date) {
  const plain = s => s.replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;")
    .replace(/([\\`*_{}[\]()!#|~])/g,"\\$1").replace(/\n/g,"\n> ");
  const data=shared(state,role,discussions);
  const lines=["# 沈以寧的故事 · "+roles[role],date, intro,notes[role],"## 已有设定",
    existing().map(x=>"- "+plain(x)).join("\n")];
  if(role!=="C") lines.push("原型道具 · "+plain(objectInfo()));
  for(const c of data.sections) {
    lines.push("## "+plain(c.name));
    for(const a of c.entries) {
      lines.push("### "+stageNames[a.stage]+" · "+plain(a.title)+"　"+roleList(a.roles),"> "+plain(a.text));
      if(a.objects) lines.push(a.objects.map(x=>"`"+x+"`").join(" · "));
    }
  }
  if(data.pending.length) lines.push("## 还需确认的问题",data.pending.map(f=>"- "+f.title+"　"+roleList(f.roles)).join("\n"));
  return lines.join("\n\n")+"\n";
}
