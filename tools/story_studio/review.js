// Instant checks run in this tab. A model may review a saved edition only after explicit opt-in.
let toolsInfo={},reviewTimer,autoReview="",deep=null,reviewSequence=0;
async function studioTool(path,data,signal){
  const res=await fetch("/"+path,{method:"POST",headers:{"Content-Type":"application/json","X-Yining-Editor":"1"},
    body:JSON.stringify(data),signal});
  if(!res.ok) throw Error(({409:"模型连接或项目定稿已更新。请备份手记后刷新核对。",429:"正在处理另一项请求，请稍后再试。",
    422:"请检查输入长度和格式。",403:"此创作台服务尚未更新，请重启仓库版。"})[res.status]||"请求未完成。请检查服务、模型或网络设置。");
  return res.json();
}
async function connectTools(){
  if(!connected)return;
  try{toolsInfo=await studioTool("tools",{});}catch{toolsInfo={unavailable:true};}
  if(autoReview && autoReview!==toolsInfo.connection) autoReview="";
}
function ageDigits(text){
  return text.replace(/[一二三四五六七八九两兩]?十[一二三四五六七八九]?(?=岁|歲|$)/g,value=>{
    const [tens,ones]=value.replace(/[两兩]/g,"二").split("十");
    const digits="〇一二三四五六七八九";
    return String((tens?digits.indexOf(tens):1)*10+(ones?digits.indexOf(ones):0));
  });
}
function quickCheck(values){
  const issues=[],gaps=[],mentioned=new Map();
  const add=(ids,note,quotes=[])=>issues.push({ids,note,quotes});
  const noteFact=(key,value,id,quote)=>{if(!mentioned.has(key))mentioned.set(key,[]);mentioned.get(key).push({value,id,quote});};
  const simp=t=>t.normalize("NFKC").replace(/\s+/g,"").replace(/[歲週兩臺來過姊獨現從親與]/g,
    c=>({"歲":"岁","週":"周","兩":"两","臺":"台","來":"来","過":"过","姊":"姐","獨":"独","現":"现","從":"从","親":"亲","與":"与"})[c]);
  for(const f of officialFields){
    const text=values[f.id]?.trim();
    if(!text)continue;
    const msg=issue(f,text);
    if(msg)add([f.id],msg);
    if(f.kind==="ending")continue;
    // Incorrect player examples and mutually exclusive endings are not biography.
    const content=f.kind==="prop"?text.split("\n").slice(0,2).join("\n"):text;
    if(f.id==="age" && /^\d{1,3}$/.test(text)) noteFact("年龄",Number(text),f.id,text);
    if(f.id==="home" && text.length<=12)noteFact("故乡",simp(text).replace(/[市县縣]$/,""),f.id,text);
    if(!["lines","choice","correction","conflict","doubt","arc","farewell","return","fragile"].includes(f.id)){
      for(const sentence of content.split(/[\n。！？!?；;]+/).filter(Boolean)){
        const t=ageDigits(simp(sentence));
        const quote=sentence.trim().slice(0,140);
        if(/假如|如果|曾经|曾經|小时候|小時候|当时|當時|那年|那时|那時|将来|將來|假设|假設/.test(t))continue;
        const age=t.match(/(?:她|以寧|以宁|现在|今年|现年|年龄|年齡)(?:今年|现在|是|刚满|剛滿|才|已經|已经|为|為|:|：)*(\d{1,3})岁(?!时|時|那年)/);
        if(age&&!/玩家|男友|妈妈|媽媽|朋友/.test(t)){
          noteFact("年龄",+age[1],f.id,quote);
          if(+age[1]<18)add([f.id],"当前角色为成年女性。这里是回忆，还是需要调整现在的年龄？",[quote]);
        }
        const home=t.match(/(?:她|以宁|以寧)?(?:的)?(?:故乡|故鄉|家乡|家鄉|老家)(?:在|是|:|：)(台北|台中|台南|高雄|新北|桃园|桃園|新竹|花莲|花蓮|屏东|屏東|宜蘭|宜兰|基隆|嘉義|嘉义)/);
        if(home)noteFact("故乡",home[1],f.id,quote);
        if(/(?:交往|在一起|恋爱|戀愛)(?:已经|已經|整整|满|滿|了|第|有)*([一二两三四五六七八九十\d]+)(?:个|個)?(?:周年|年|月)/.test(t)){
          const duration=t.match(/(?:交往|在一起|恋爱|戀愛)(?:已经|已經|整整|满|滿|了|第|有)*([一二两三四五六七八九十\d]+)(?:个|個)?(周年|年|月)/);
          if(!(duration[2]==="月"?["12","十二"]:["1","一"]).includes(duration[1]) && f.id!=="duration")
            add([f.id],"开场是交往一周年，这段指的是现在、过去还是另一段关系？",[quote]);
        }
        if(/(?:玩家|你|他|对方|對方)(?:以前|之前|早就|曾|已經|已经|上次|常常|经常|經常|又|也)*(?:来|去|到)过(?:她|我|以宁|以寧)(?:的)?家|(?:第二|第2|再次|又一)次(?:来|到)(?:她|我)(?:的)?家/.test(t)&&
          !/没|沒|不曾|從未|从未|第一次|下次/.test(t))
          add([f.id],"一周年当天是第一次到她家。这里的到访发生在哪一天？",[quote]);
        if(/独生女|没有兄弟姐妹|沒有兄弟姐妹/.test(t))noteFact("手足","独生",f.id,quote);
        else if(/(?:她|我|以寧|以宁)(?:的|有一[个個位]|有)?(?:姐姐|哥哥|弟弟|妹妹)|(?:亲|親)(?:姐|哥|妹|弟)/.test(t)&&
          !/不是|没有|沒有|表姐|堂姐|像|玩家/.test(t))noteFact("手足","有手足",f.id,quote);
        if(/(?:独居|一个人住|一個人住)/.test(t)&& !/并非|並非|不是|以前|之前|不再/.test(t))noteFact("居住安排","独居",f.id,quote);
        if(/(?:和|跟|与)(?:父母|爸妈|爸媽|家人|室友|姐姐|母亲|妈妈|媽媽)(?:一起)?(?:同住|住在一起|合租|住)/.test(t))
          noteFact("居住安排","同住",f.id,quote);
        if(!/玩家|男友|恋人|戀人/.test(t)){
          for(const match of t.matchAll(/(?:她|以宁|以寧)(从不喝|從不喝|不喝|不喜欢喝|不喜歡喝|喜欢喝|喜歡喝|最爱喝|最愛喝|每天喝)(红茶|紅茶|烏龍茶|乌龙茶|咖啡|奶茶|绿茶|綠茶)/g)){
            const drink=match[2].replace("紅","红").replace("綠","绿").replace("烏龍","乌龙");
            noteFact(drink+"偏好",match[1].includes("不")?"不喝":"常喝",f.id,quote);
          }
        }
      }
    }
    if(f.kind==="prop"){
      const parts=text.split("\n").map(simp);
      if(parts.length===4 && parts[2]===parts[3])add([f.id],"记对和记错两句相同，玩家该说错哪个细节？");
    }
  }
  for(const [key,entries] of mentioned){
    const a=entries[0],b=entries.find(item=>item.value!==a.value);
    if(b)add([...new Set([a.id,b.id])],`${key}有两种写法。指的是同一个人、同一时期吗？`,[a.quote,b.quote]);
  }
  if(mentioned.get("手足")?.some(m=>m.value==="独生")&&!values.prop_book_01 && base.dates.objects.book_01?.[0].includes("姊姊"))
    add([mentioned.get("手足")[0].id,"prop_book_01"],"她是独生女，但第一本书的游戏示例写着姊姊送书。要换成别的赠书人吗？");
  const prompts={
    meeting:"哪一件小事让他们有了第二次见面的理由？",turning:"哪一刻，两个人确认了彼此的心意？",
    invite:"为什么交往满一年，她才第一次邀请玩家到家里？",firstLine:"门一开，她真正说出口的第一句话是什么？",
    day:"来访前的工作日，她刚结束了怎样的一天？",goals:"除了恋爱，她最近最想为自己做成什么？",
    flaw:"她哪种讨人喜欢的习惯，偶尔会让她陷入麻烦？",repair:"听完澄清后，她还需要看到怎样的行动？",
    limits:"哪些事会让她不安，哪些事会让她明确拒绝？",canon:"哪些往事已经由双方确认，能进入游戏前史？",
    return:"下一次见面，她会主动提起今天的哪件小事？",
    prop_book_01:"第一次介绍书的来历时，能埋下什么下次才说的细节？"
  };
  const order=[];
  if(values.meeting)order.push("turning","canon");
  if(values.invite)order.push("firstLine","door");
  if(values.flaw||values.conflict||values.doubt)order.push("limits","repair");
  if(values.books)order.push("prop_book_01");
  if(values.routine)order.push("day","interests");
  order.push("invite","day","meeting","goals","flaw","limits","repair",...core.map(f=>f.id));
  for(const id of new Set(order)){
    if(!values[id]?.trim() && eligible.has(id))gaps.push({id,note:prompts[id]||eligible.get(id).prompt});
  }
  return {issues,gaps};
}
function checkScope(edition){
  const values=edition?published.finals:Object.fromEntries(officialFields.map(f=>[f.id,answer(f.id).text]));
  return quickCheck(values);
}
function queueReview(){
  clearTimeout(reviewTimer);
  reviewTimer=setTimeout(paintReview,260);
}
function paintReview(){
  const {issues,gaps}=checkScope(false);
  const activeIssue=issues.find(i=>i.ids.some(id=>current().fields.some(f=>f.id===id)))||issues[0];
  const strip=el("reviewStrip");
  strip.classList.toggle("caution",!!activeIssue);
  strip.innerHTML=`<button id="checkStory">${icon("book")}<span>设定检查</span><b>${issues.length?issues.length+" 处待核对":"本机"}</b>
    <span class="gapLabel">待补 ${gaps.length}</span>${icon("right")}</button>
    <div id="reviewHint" aria-live="polite">${esc(activeIssue?.note||(gaps[0]?"下一笔 · "+gaps[0].note:"关键问题已填写。仍需人工核对细节。"))}</div>
    ${deep?`<button id="editionCheck">${esc(deep.status)} · 查看定稿</button>`:""}`;
  el("checkStory").onclick=()=>openReview(false);
  if(el("editionCheck"))el("editionCheck").onclick=()=>openReview(true);
  for(const f of current().fields){
    const flag=el("check-"+f.id);
    if(!flag) continue;
    const item=issues.find(i=>i.ids.includes(f.id)&&i.note!==issue(f,answer(f.id).text));
    flag.hidden=!item;
    flag.textContent=item?"待核对 · "+item.note:"";
    flag.onclick=()=>openReview(false);
  }
}
function reviewJump(id){
  if(!eligible.has(id))return "";
  return `<button class="jumpField" data-check-field="${id}">${esc(eligible.get(id).title)} ${icon("arrow")}</button>`;
}
function reviewRow(item){
  return `<article class="finding"><b>${esc(item.note)}</b>
    ${(item.quotes||[]).map(q=>`<blockquote>${esc(q)}</blockquote>`).join("")}
    ${item.ids.map(reviewJump).join("")}</article>`;
}
function openReview(edition){
  const {issues,gaps}=checkScope(edition);
  const ai=edition?deep?.answer:null;
  const findings=ai?.conflicts.map(c=>reviewRow({ids:[...new Set([c.first,c.second])],quotes:[c.quote,c.other],note:c.question})).join("");
  modal("设定检查",`<div id="reviewBody" data-edition="${edition}">
    <div class="toolbar tabs"><button id="deskCheck" aria-pressed="${!edition}">手记草稿</button>
    <button id="savedCheck" aria-pressed="${edition}">项目定稿 v${published.revision}</button></div>
    <p>${edition?"只看已写入项目的版本。跳转后如果有新草稿，请先对照。":"含手记中的定稿、讨论和草稿。自由页与「仅自己」不参加检查。"}
    本机核对格式、年龄、家庭、居住、到访与周年等线索，提示可能有误，不会自动改写。</p>
    ${!edition?`<div class="toolbar"><button id="pickReview" class="border">留一份给 Codex 审阅</button>
      <button id="modelOptions">保存后深度审阅</button></div>`:""}
    ${edition?`<section class="modelReview">
    <b>${esc(deep?.status||"深度审阅")}</b>
    ${toolsInfo.connection?`<p>${esc(toolsInfo.host)} · ${esc(toolsInfo.model)}。每次只发送项目定稿，可能计费。</p>
      <label><input type="checkbox" id="autoReview" ${autoReview?"checked":""}> 本页每次保存定稿后自动送审</label>
      <button class="border" id="aiCheck" ${deep?.busy?"disabled":""}>审阅这版定稿</button>`:modelHelp()}
    ${findings||""}${ai?.gaps.map(g=>reviewRow({ids:[g.field],note:g.question})).join("")||""}
    </section>`:""}
    <h3>待核对 · ${issues.length}</h3>${issues.map(reviewRow).join("")||"<p>当前未发现明确冲突，隐含的动机或时间差仍值得再读一遍。</p>"}
    <h3>值得补写 · ${gaps.length}</h3>${gaps.slice(0,4).map(g=>reviewRow({ids:[g.id],note:g.note})).join("")}
    ${gaps.length>4?`<details><summary>展开其余 ${gaps.length-4} 条</summary>${gaps.slice(4).map(g=>reviewRow({ids:[g.id],note:g.note})).join("")}</details>`:""}
    </div>`);
  el("deskCheck").onclick=()=>openReview(false);
  el("savedCheck").onclick=()=>openReview(true);
  el("reviewBody").querySelectorAll("[data-check-field]").forEach(b=>b.onclick=()=>{closeDialog();goTo(b.dataset.checkField);});
  if(el("pickReview"))el("pickReview").onclick=pickReview;
  if(el("modelOptions"))el("modelOptions").onclick=()=>openReview(true);
  if(el("reloadTools"))el("reloadTools").onclick=async()=>{await connectTools();if(el("reviewBody"))openReview(true);};
  if(el("autoReview"))el("autoReview").onchange=e=>{
    if(e.target.checked&&!confirm("本页每次成功保存项目定稿后，将这版全部定稿发送到 "+toolsInfo.host+" 审阅一次，可能产生费用。草稿和原始转写不发送。确定开启吗？"))e.target.checked=false;
    autoReview=e.target.checked?toolsInfo.connection:"";
  };
  if(el("aiCheck"))el("aiCheck").onclick=()=>{
    if(confirm("将这版全部项目定稿发送给 "+toolsInfo.host+" 审阅一次，可能计费。继续吗？"))runDeepReview();
  };
}
function modelHelp(){
  return connected?`<p>使用 scripts/model.cmd，勾选加密保存并测试连接后，点下方重新检测。本机检查可直接使用。</p>
    <button class="border" id="reloadTools">重新检测模型</button>`:"<p>用 scripts/studio.cmd 打开仓库版后可连接模型。</p>";
}
async function runDeepReview(){
  const sequence=++reviewSequence,edition=published;
  function update(value){
    if(sequence!==reviewSequence || edition!==published)return;
    deep=value;
    paintReview();
    if(el("dialog").open && el("reviewBody")?.dataset.edition==="true")openReview(true);
  }
  const size=Object.values(edition.finals).reduce((n,t)=>n+len(t),0);
  if(!size||size>24000){update({status:"深度审阅需要 1 至 24000 字定稿"});return;}
  update({busy:true,status:"正在审阅 v"+edition.revision});
  try{
    const answer=await studioTool("review",{edition,connection:toolsInfo.connection});
    update({answer,status:`模型建议 · ${answer.conflicts.length} 处疑点，${answer.gaps.length} 条补写`});
  }catch(e){update({status:"模型审阅未完成。"+e.message});}
}
function afterEdition(){
  reviewSequence++;
  const audit=checkScope(true);
  deep={status:`定稿 v${published.revision} · ${audit.issues.length} 处待核对，${audit.gaps.length} 条待补`};
  paintReview();
  notify("本地已保存，未上传 GitHub。"+deep.status);
  if(autoReview && autoReview===toolsInfo.connection)runDeepReview();
}
function pickReview(){
  const items=officialFields.filter(f=>filled(f));
  modal("留一份给 Codex 审阅",`<p>只把勾选的正文写入本机 big_proj 文件夹的「创作台审阅稿.json」，再次保存会替换上一份。自由页、仅自己、口述原文均不导出。文件未加密，未提交 GitHub。</p>
    <p>保存后在对话里说「帮我看审阅稿」。Codex 不会在后台自动读取。</p>
    ${items.map(f=>`<label class="change"><input type="checkbox" data-pick="${f.id}">${esc(f.title)} · ${stageNames[answer(f.id).stage]}
      <span>${esc(answer(f.id).text)}</span></label>`).join("")||"<p>请先写一条设定。</p>"}
    <button id="writeReview" class="solid" ${!connected||!items.length?"disabled":""}>保存选中的正文到本机</button>
    <p id="handoffStatus" role="status">${connected?"":"请通过 scripts/studio.cmd 打开仓库版。"}</p>`);
  el("writeReview").onclick=async e=>{
    const fields=Object.fromEntries(Array.from(document.querySelectorAll("[data-pick]:checked"),b=>[b.dataset.pick,answer(b.dataset.pick).text]));
    const status=el("handoffStatus");
    if(!Object.keys(fields).length){status.textContent="请勾选要审阅的题目。";return;}
    e.target.disabled=true;
    try{
      const r=await studioTool("handoff",{fields});
      status.textContent=`已留存 ${r.count} 条。可以在对话中请 Codex 看审阅稿了。`;
    }catch(err){status.textContent=err.message;}
    finally{e.target.disabled=false;}
  };
}
