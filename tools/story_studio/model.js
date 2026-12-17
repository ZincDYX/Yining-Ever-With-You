const chaptersCount = chapters.length;
const stageNames = {draft:"私人草稿",talk:"待讨论",final:"已定稿"};
const roles = {all:"全组",A:"A · 角色与记忆",B:"B · 场景交互",C:"C · 语音表演"};
const notes = {
  all:"先读已有设定，再对照开场、房间和重逢。待讨论的文字供大家提意见。",
  A:"用定稿确认人物口吻、前史和边界。游玩后的共同回忆需要实际参与证据，不能从剧本预写。",
  B:"对照物品位置、可达范围和视线，确认每个动作的成功条件。拿取、移动和坐下仍需另外实现。",
  C:"用定稿试读语速、停顿、情绪和打断。真实台湾华语音色需要另行试听，当前原型的模拟语音不能代表定稿。"
};
const key = "yining.story.v1";
const fresh = () => ({format:key, revision:0, extra:[], answers:{}, dictation:{}});
const esc = s => String(s).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const len = s => Array.from(s).length;
const textLines = s => s.split(/\r?\n/).map(x=>x.trim()).filter(Boolean);
const core = chapters.flatMap(c=>c.fields).filter(f=>f.core);
const freePrompts = [
  ["一个没有说出口的版本","把这一幕写两遍。第一次只听她说了什么，第二次写她心里想的、手里做的事。"],
  ["留下一件证物","如果这页只能剩下一件物品，选什么？让一个不认识她的人捡到它，猜一猜发生过什么。"],
  ["换到门外","镜头留在走廊上。观众只能听见屋里的动静，他们能猜出哪句话改变了两个人的关系？"]
];
function pages(state) {
  return chapters.concat(state.extra.map(({id,title,seed})=>({
    name:title,title,icon:"page",lead:seed ? "灵感提示 · "+seed : "这里可以写完整的故事、分支对白，或还没找到位置的想法。",prompts:freePrompts,
    fields:[q(id,"自由书写","从脑中最清楚的一帧开始……","ABC",{lines:12,custom:true})]
  })));
}
const allFields = state => pages(state).flatMap(c=>c.fields);
function issue(f, value) {
  const s=value.trim();
  if(!s) return "";
  if(f.id==="duration" && !["一年","1年","一周年","一週年"].includes(s)) return "开场是一周年，请保留一年或留空。";
  if(f.kind==="age" && s.length>3) return "请填写合理的成年年龄。";
  if(f.kind==="prop" && (s.split("\n").length!==4 || s.split("\n").some(x=>!x.trim() || len(x.trim())>64)))
    return "每件物品需写四行，每行 1 到 64 字。";
  if(f.kind==="ending" && !/^[^｜\n]{1,10}｜[^｜\n]+$/.test(s)) return "请按「标题｜台词」写一行，标题不超过 10 字。";
  if(f.sample && f.kind!=="prop" && len(s)>64) return "游戏字幕最多 64 字。";
  if(!f.custom && !f.private && len(s)>6000) return "定稿最多 6000 字，长文可写在自由页。";
  if(f.kind==="age" && (!/^[1-9][0-9]*$/.test(s) || !Number.isSafeInteger(Number(s)) || Number(s)<18))
    return "年龄须是 18 或以上的整数，也可以留白。";
  if(["list","append"].includes(f.kind) && textLines(s).some(x=>len(x)>600))
    return "每行最多 600 字，请把较长的内容拆成多行。";
  if(f.kind==="style" && len(base.character.language.style+" "+s)>600)
    return "加上原有风格后超过 600 字，请缩短补充内容。";
  return "";
}
function validate(raw) {
  const invalid = () => { throw new Error("备份格式或内容有误，原手记保持不变。"); };
  if(!raw || raw.format!==key || !Array.isArray(raw.extra) || !raw.answers ||
     typeof raw.answers!=="object" || Array.isArray(raw.answers) || !Number.isSafeInteger(raw.revision)) invalid();
  const out=fresh();
  const ids=new Set();
  for(const item of raw.extra) {
    if(!item || typeof item.id!=="string" || !/^free_[a-z0-9_-]{1,60}$/.test(item.id) || ids.has(item.id) ||
       typeof item.title!=="string" || !item.title.trim() || item.title.length>80) invalid();
    ids.add(item.id);
    if(item.seed!==undefined && (typeof item.seed!=="string" || item.seed.length>600)) invalid();
    out.extra.push({id:item.id,title:item.title,seed:item.seed});
  }
  const known=new Map(allFields(out).map(f=>[f.id,f]));
  for(const [id,value] of Object.entries(raw.dictation||{})){
    if(!known.has(id) || typeof value!=="string") invalid();
    out.dictation[id]=value;
  }
  for(const [id,a] of Object.entries(raw.answers)) {
    const f=known.get(id);
    if(!f || !a || typeof a.text!=="string" || !["draft","talk","final"].includes(a.stage) ||
       (f.private && a.stage!=="draft") || (a.stage!=="draft" && !a.text.trim())) invalid();
    // Keep every word when an older notebook predates the anniversary and subtitle limits.
    const needsReview=a.stage==="final" && issue(f,a.text);
    out.answers[id]={text:a.text,stage:needsReview?"draft":a.stage};
  }
  out.revision=raw.revision;
  return out;
}
function exportedConfig(state) {
  const config={character:structuredClone(base.character),scenario:structuredClone(base.scenario)};
  const changes=[];
  for(const f of allFields(state)) {
    const a=state.answers[f.id];
    if(!f.bind || a?.stage!=="final" || !a.text.trim()) continue;
    const s=a.text.trim();
    if(issue(f,s)) throw new Error(issue(f,s));
    const path=f.bind.split("."), field=path.pop();
    const target=path.reduce((o,k)=>o[k],config);
    switch(f.kind) {
      case "age": target[field]=Number(s); break;
      case "list": target[field]=textLines(s); break;
      case "append": target[field]=[...new Set([...target[field],...textLines(s)])]; break;
      case "style": target[field]+=" "+s; break;
      default: target[field]=s;
    }
    changes.push(f.bind);
  }
  return {config,changes};
}
function shared(state, role="all", discussions=true) {
  const sections=[],pending=[];
  for(const c of pages(state)) {
    const entries=[];
    for(const f of c.fields) {
      if(f.private || (role!=="all" && !f.roles.includes(role))) continue;
      const a=state.answers[f.id];
      if(a?.text.trim() && (a.stage==="final" || (discussions && a.stage==="talk"))){
        entries.push({id:f.id, title:f.custom ? "正文" : f.title, stage:a.stage, text:a.text.trim(),
                      roles:f.roles,objects:f.objects});
      } else if(f.core) pending.push({id:f.id,title:f.title,roles:f.roles});
    }
    // A free page title can be personal too. Include it only with a shared body.
    if(entries.length) sections.push({name:c.title,entries});
  }
  return {sections,pending};
}
function existing() {
  const {identity:i,language,goals,boundaries,interests}=base.character;
  const s=base.scenario;
  const known = [
    "沈以寧（Shen Yining）是虚构的台湾成年女性。她和玩家已是恋人，这是玩家第一次来她家，玩家性别不限。",
    "繁体中文 · 台湾华语。"+language.style,
    ...goals,...boundaries
  ];
  const values=[["年龄",i.age],["家乡",i.hometown],["职业",i.occupation],["兴趣",interests.join("、")],
    ["交往时长",s.relationship_duration],["开场前的往事",s.canonical_backstory.join("；")]];
  for(const [name,value] of values) if(value) known.push(name+" · "+value);
  return known;
}
function objectInfo() {
  return base.objects.items.map(o=>o.name+" ("+o.id+")").join("、");
}
