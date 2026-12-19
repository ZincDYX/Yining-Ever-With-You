// One editor per field. Transcripts are private until a writer explicitly adopts a version.
let voiceSession=null;
function releaseVoice(){
  const v=voiceSession;
  if(!v) return;
  voiceSession=null;
  clearInterval(v.clock);
  v.controller.abort();
  v.stream?.getTracks().forEach(track=>track.stop());
  if(v.recorder?.state==="recording") v.recorder.stop();
  v.recognition?.abort();
}
window.addEventListener("pagehide",releaseVoice);
document.addEventListener("visibilitychange",()=>{
  if(document.hidden && voiceSession?.listening) voiceSession.stop();
});

function tidySpeech(input,f){
  const s=input.trim().replace(/\r\n?/g,"\n");
  if(f.id==="age"){
    const age=ageDigits(s).match(/^(?:(?:她|以宁|以寧)?(?:现在|現在|今年|年龄|年齡)?(?:是|刚满|剛滿)?)?(\d{1,3})[岁歲]?[。.!！]?$/);
    return age?age[1]:s;
  }
  if(f.id==="duration") return s;
  const lines=s.split("\n").map(line=>{
    const clean=line.trim().replace(/([一-鿿]) +(?=[一-鿿])/g,"$1")
      .replace(/([一-鿿])[,，] *(?=[一-鿿])/g,"$1，")
      .replace(/([一-鿿])\?$/g,"$1？").replace(/([一-鿿])!$/g,"$1！")
      .replace(/([一-鿿])\.$/g,"$1。").replace(/([，。！？])\1+/g,"$1")
      .replace(/(?:^|(?<=[。！？；]))(?:嗯+|呃+|额+|那个那个)[，、 ]+/g,"")
      .replace(/^(?:我想说的是|我想說的是|怎么说呢|怎麼說呢)[，、 ]+/,"")
      .replace(/(?:然后|然後)[， ]*(?:然后|然後)(?=[， ])/g,"然后")
      .replace(/，(?=[。！？])/g,"");
    if(!clean || f.kind==="prop" || f.kind==="ending" || f.kind==="list" || f.kind==="append" ||
      ["day","home","names","interests"].includes(f.id)) return clean;
    return clean.replace(/([一-鿿\d])$/,(_,last)=>last+(/[吗嗎呢]$/.test(last)?"？":"。"));
  });
  return lines.join("\n");
}

async function audioPCM(blob){
  const ctx=new OfflineAudioContext(1,1,16000);
  const decoded=await ctx.decodeAudioData(await blob.arrayBuffer());
  if(decoded.duration<.22 || decoded.duration>50) throw Error("请录制 1 到 45 秒的一段中文。");
  const mix=new OfflineAudioContext(1,Math.ceil(decoded.duration*16000),16000);
  const source=mix.createBufferSource();
  source.buffer=decoded;
  source.connect(mix.destination);
  source.start();
  const samples=(await mix.startRendering()).getChannelData(0);
  const raw=new Uint8Array(samples.length*2), data=new DataView(raw.buffer);
  let peak=0;
  for(let i=0;i<samples.length;i++){
    peak=Math.max(peak,Math.abs(samples[i]));
    data.setInt16(i*2,Math.round(Math.min(1,Math.max(-1,samples[i]))*32767),true);
  }
  if(peak<.002) throw Error("这段几乎没有声音，请检查麦克风、输入音量或静音键。");
  let binary="";
  for(let i=0;i<raw.length;i+=16384) binary+=String.fromCharCode(...raw.subarray(i,i+16384));
  return btoa(binary);
}

function voiceDesk(id,dictate){
  const f=current().fields.find(x=>x.id===id);
  if(!f) return;
  const original=answer(id).text;
  const browserSpeech=window.SpeechRecognition||window.webkitSpeechRecognition;
  const local=connected && toolsInfo.windows && navigator.mediaDevices?.getUserMedia && window.MediaRecorder;
  const opts=(local && toolsInfo.whisper?'<option value="whisper">Whisper · 本机中文</option>':"")+
    (local?'<option value="windows">Windows 离线中文</option>':"")+
    (browserSpeech && !f.private?'<option value="zh-CN">浏览器 · 普通话</option><option value="zh-TW">浏览器 · 台湾华语</option>':"");
  const canModel=connected && toolsInfo.connection && eligible.has(id);
  modal(dictate?"口述一段设定":"整理与润色",`<div class="voiceBox">
    <p class="voiceTitle">${esc(f.title)}</p>
    ${dictate && opts?`<div class="listenRow"><button id="micButton" class="solid">${icon("mic")}开始说话</button>
      <select aria-label="识别方式" id="speechMode">${opts}</select></div><p id="voicePrivacy"></p>`:""}
    ${dictate && !opts?"<p>暂时没有可用的听写引擎。可在下方粘贴原话，或用系统输入法听写。</p>":""}
    <div id="listenState" role="status"></div>
    <label for="rawSpeech">${dictate?"口述原文 · 私人备份保留":"原文 · 可修改工作副本"}</label>
    <textarea rows="5" id="rawSpeech" placeholder="${dictate?"按开始说话，停下后检查转写。也可以直接打字。":"把需要润色的文字写在这里。"}"></textarea>
    <div class="toolbar"><button id="tidy" class="border">${icon("star")}本机整理</button>
    ${canModel?'<button id="aiPolish" class="border">模型润色</button>':""}
    ${dictate?'<button id="eraseRaw">清空口述</button>':""}</div>
    <p class="small">本机只整理标点、空格和部分口头重复。${canModel?`模型润色需确认后单独发送给 ${esc(toolsInfo.host)}，可能计费。`:eligible.has(id)?"在仓库版连接写作模型后可深度润色。":"此题不提供外部模型润色。"}</p>
    <div id="revisionArea" hidden><label for="revisionText" id="revisionLabel">整理稿</label>
    <textarea rows="5" id="revisionText"></textarea><p id="revisionQuestion"></p></div>
    <div class="toolbar"><button id="adoptRaw" class="border">采用原文</button>
    <button class="solid" id="adoptEdit" hidden>采用修改稿</button>
    ${original?`<select id="writeMode" aria-label="写入位置"><option value="append">追加在末尾</option><option value="replace">替换本题正文</option></select>`:""}</div>
    <p>采用后只写入本题的私人草稿。请核对「他／她」、人名、年龄、否定词与时间顺序。</p></div>`);
  const v=voiceSession={controller:new AbortController(),listening:false};
  const raw=el("rawSpeech"),status=el("listenState"),mode=el("speechMode"),mic=el("micButton");
  const alive=()=>voiceSession===v && el("dialog").open;
  raw.value=dictate?(book.dictation[id]||""):original;
  function changed(){
    el("revisionArea").hidden=el("adoptEdit").hidden=true;
    if(dictate){
      if(raw.value) book.dictation[id]=raw.value; else delete book.dictation[id];
      save();
      if(blocked) status.textContent="本机保存失败。请复制原话，稍后下载私人备份。";
    }
  }
  raw.oninput=changed;
  function append(text){
    if(!alive()||!text.trim()) return;
    raw.value+=(raw.value.trim()?"\n":"")+text.trim();
    changed();
    raw.scrollTop=raw.scrollHeight;
  }
  function busy(on){
    for(const name of ["tidy","aiPolish","eraseRaw","adoptRaw","adoptEdit","speechMode","micButton"]){
      if(el(name)) el(name).disabled=on;
    }
    raw.readOnly=on;
  }
  function done(message){
    if(!alive()) return;
    clearInterval(v.clock);
    v.stream?.getTracks().forEach(t=>t.stop());
    v.listening=false;
    if(mic) mic.innerHTML=icon("mic")+"开始说话";
    busy(false);
    status.textContent=message;
  }
  function listening(stop,seconds){
    const start=Date.now();
    v.listening=true;
    v.stop=()=>{
      if(!v.listening) return;
      v.listening=false;
      clearInterval(v.clock);
      mic.disabled=true;
      status.textContent="正在转写，请稍候…";
      stop();
    };
    mic.disabled=false;
    mic.innerHTML=icon("stop")+"停止并转写";
    status.textContent="正在听，请开始说话…";
    v.clock=setInterval(()=>{
      const spent=Math.floor((Date.now()-start)/1000);
      mic.innerHTML=icon("stop")+"停止 · "+spent+"s";
      if(spent>=seconds) v.stop();
    },500);
  }
  async function capture(){
    const chunks=[];
    const stream=await navigator.mediaDevices.getUserMedia({audio:{channelCount:1},video:false});
    if(!alive()){stream.getTracks().forEach(t=>t.stop());return;}
    v.stream=stream;
    const r=v.recorder=new MediaRecorder(stream);
    r.ondataavailable=e=>{if(e.data.size) chunks.push(e.data);};
    r.onstop=async()=>{
      stream.getTracks().forEach(t=>t.stop());
      clearInterval(v.clock);
      v.listening=false;
      if(!alive()) return;
      try{
        const pcm=await audioPCM(new Blob(chunks,{type:r.mimeType}));
        if(!alive()) return;
        const result=await studioTool("dictate",{pcm,engine:mode.value},v.controller.signal);
        if(!alive()) return;
        append(result.text);
        done(result.text?"转写完成。可以修改，也可以继续说下一段。":"没听清楚，请靠近麦克风重试。");
      }catch(err){
        done(err.message.includes("麦克风")?err.message:"本机听写失败。请检查语音组件，或切换到另一种本机识别方式。");
      }
    };
    r.onerror=()=>done("录音失败，请检查麦克风。");
    r.start();
    listening(()=>{if(r.state==="recording")r.stop();stream.getTracks().forEach(t=>t.stop());},45);
  }
  function webSpeech(){
    if(!confirm("浏览器语音识别可能把音频发送给浏览器服务商。确认使用该方式吗？")){done("已取消。");return;}
    const r=v.recognition=new browserSpeech();
    r.lang=mode.value;
    r.continuous=true;
    r.interimResults=true;
    let error="",heard=false;
    const committed=new Set();
    r.onresult=e=>{
      if(!alive()||v.recognition!==r)return;
      let preview="";
      for(let i=e.resultIndex;i<e.results.length;i++){
        const piece=e.results[i];
        if(piece.isFinal&&!committed.has(i)){
          committed.add(i);append(piece[0].transcript);heard=true;
        }else if(!piece.isFinal)preview+=piece[0].transcript;
      }
      status.textContent=preview||"已记下，继续说吧。";
    };
    r.onerror=e=>{error=({"not-allowed":"未获得麦克风权限。","network":"浏览器语音服务连接失败。","no-speech":"没有听到声音。"})[e.error]||"浏览器识别中断。";};
    r.onend=()=>{if(v.recognition===r)done(error||(heard?"转写完成，请核对原话。":"没有识别到文字，请重试。"));};
    r.start();
    listening(()=>r.stop(),60);
  }
  if(mic){
    mode.onchange=()=>el("voicePrivacy").textContent=["windows","whisper"].includes(mode.value)?
      "每段最多 45 秒。只在本机转写，不保存音频。停止后可继续追加。":
      "最长 60 秒。浏览器可能向其语音服务发送音频，请勿口述隐私。";
    mode.onchange();
    mic.onclick=async()=>{
      if(v.listening){v.stop();return;}
      busy(true);
      status.textContent="请允许本页使用麦克风。";
      try{
        if(["windows","whisper"].includes(mode.value)) await capture(); else webSpeech();
      }catch(e){done(e.name==="NotAllowedError"?"没有麦克风权限。请在地址栏的网站设置中允许使用。":"无法开始听写，请检查输入设备和浏览器权限。");}
    };
  }
  function preview(text,question,label){
    el("revisionLabel").textContent=label;
    el("revisionText").value=text;
    el("revisionQuestion").textContent=question;
    el("revisionArea").hidden=el("adoptEdit").hidden=false;
    el("adoptEdit").scrollIntoView({block:"nearest"});
  }
  el("tidy").onclick=()=>{
    if(!raw.value.trim()){status.textContent="先写下或说一段原话。";return;}
    preview(tidySpeech(raw.value,f),"请核对语意和标点，修改稿可以直接编辑。","本机整理稿");
  };
  if(canModel) el("aiPolish").onclick=async()=>{
    if(!raw.value.trim()||len(raw.value)>3000){status.textContent="每次请提供 1 至 3000 字。";return;}
    if(!confirm("只将上方这段文字和题目编号交给 "+toolsInfo.host+" 的 "+toolsInfo.model+" 润色一次，可能计费。确认发送？"))return;
    busy(true);
    status.textContent="正在润色，原话不会被改动。";
    try{
      const r=await studioTool("polish",{field:id,text:raw.value,connection:toolsInfo.connection},v.controller.signal);
      if(alive()) {preview(r.text,r.question,"模型建议稿");done("请核对原话与修改稿。");}
    }catch(e){done(e.message);}
  };
  if(dictate) el("eraseRaw").onclick=()=>{
    if(raw.value && confirm("清空这道题的口述原文？正文仍保留。")){raw.value="";changed();}
  };
  function adopt(value){
    if(!value.trim()||blocked){status.textContent=blocked?"请先解决手记的保存冲突。":"还没有可写入的文字。";return;}
    const node=el("text-"+id);
    if(!node || node.value!==original){status.textContent="本题内容有更新，请重新打开。";return;}
    const add=el("writeMode")?.value==="append";
    const adopted=add?original.trimEnd()+"\n"+value.trim():value.trim();
    if(adopted===original){closeDialog();notify("文字没有变化，保留原确认状态。");return;}
    node.value=adopted;
    updateField(node);
    closeDialog();
    node.focus({preventScroll:true});
    node.scrollIntoView({block:"center"});
    if(!blocked) notify("已写入私人草稿，未修改项目定稿。");
  }
  el("adoptRaw").onclick=()=>adopt(raw.value);
  el("adoptEdit").onclick=()=>adopt(el("revisionText").value);
  if(!dictate && original) el("tidy").click();
}
