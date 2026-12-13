'use strict';
const el = id => document.getElementById(id);
const lesson = JSON.parse(el('data').textContent);
const phrases = lesson.phrases;
const labels = {ref:'目标音', orig:'你的原唱', tuned:'修准示范', guitar:'原吉他', take:'本次重唱'};
const takes = new Map();
let phraseIndex = 0, wordIndex = null, firstNote = 0, lastNote = 0;
let context, decoding, generation = 0, stoppedTimer, animation, sources = [], timeline = [];
let capture, activeMode = '', chartCache;
const phrase = () => phrases[phraseIndex];
const word = () => wordIndex === null ? null : phrase().chars[wordIndex];
const selectedNotes = () => word().notes.slice(firstNote, lastNote + 1);

function option(value, text) {
  return new Option(text, String(value));
}
function node(tag, value, className) {
  const item = document.createElement(tag);
  if (value !== undefined) item.textContent = value;
  if (className) item.className = className;
  return item;
}
function segment(kind, entirePhrase=false) {
  const chars = phrase().chars;
  if (entirePhrase || !word()) {
    return kind === 'ref' ? [chars[0].start, chars.at(-1).end] :
      [chars[0].audioStart, chars.at(-1).audioEnd];
  }
  const w = word(), ns = selectedNotes();
  return [kind !== 'ref' && firstNote === 0 ? w.audioStart : ns[0].start,
    kind !== 'ref' && lastNote === w.notes.length - 1 ? w.audioEnd : ns.at(-1).end];
}
function infoText(n) {
  if (n.correctionStatus === 'backing_bleed') return '伴奏串音，已保留原声。请对照目标音试听。';
  if (n.ornament) return '短装饰音，按谱试听';
  if (n.delta == null) return n.variable ? '原唱有滑音，可看曲线' : '未测得可靠原唱音高';
  const d = Math.abs(n.delta);
  if (d <= .2) return '原唱接近目标';
  return (n.delta > 0 ? '原唱偏高，往下降' : '原唱偏低，往上提')+'约 '+d.toFixed(1)+' 个半音';
}
function render() {
  const p = phrase(), w = word();
  el('lines').value = String(phraseIndex);
  el('prev').disabled = phraseIndex === 0;
  el('next').disabled = phraseIndex === phrases.length - 1;
  el('title').textContent = p.text;
  el('selection').textContent = w ? '练这个字 · '+w.char : '练整句';
  el('all').classList.toggle('active',!w);
  el('words').replaceChildren(...p.chars.map((c,i)=>{
    const btn = node('button',undefined,'word');
    btn.append(node('b',c.char),node('small', c.notes.map(n=>n.degree).join('→')));
    btn.setAttribute('aria-pressed',i === wordIndex);
    btn.onclick = () => {
      stop(); wordIndex = i; firstNote = 0; lastNote = c.notes.length-1;
      render(); startPlayback('compare');
    };
    return btn;
  }));
  const [a,b] = segment('orig');
  el('clock').textContent = '原片 '+a.toFixed(2)+'–'+b.toFixed(2)+' 秒';
  el('infoTitle').textContent = w ? '“'+w.char+'”的音高' : '这句的简谱';
  el('range').hidden = !w || w.notes.length < 2;
  el('metrics').replaceChildren();
  el('guide').textContent = w ? w.comment || '单字的目标音会延长，方便听清转折。' :
    p.chars.map(c=>c.notes.map(n=>n.degree).join('→')).join('　');
  if (w) {
    for (const [id,index] of [['firstNote',firstNote],['lastNote',lastNote]]) {
      el(id).replaceChildren(...w.notes.map((n,j)=>option(j,(j+1)+' · '+n.degree)));
      el(id).value=String(index);
    }
    w.notes.forEach((n,j)=>{
      const box = node('div',undefined,'metric');
      if (w.notes.length>1 && (firstNote>0 || lastNote<w.notes.length-1))
        box.classList.toggle('selected',j>=firstNote && j<=lastNote);
      box.append(node('small','目标 · 简谱 '+n.degree),node('strong',n.name+'　'+n.hz.toFixed(1)+' Hz'));
      if (n.observedHz!=null) box.append(node('span','原唱约 '+n.observedHz.toFixed(1)+' Hz'));
      box.append(node('strong',infoText(n),Math.abs(n.delta||0)>.2?'warn':''));
      if(n.keepOriginal) box.append(node('small','已保留这段原唱'));
      const attempt=takes.get(phraseIndex);
      if(attempt) box.append(node('span',feedback(attempt.measurements[wordIndex][j],n)));
      el('metrics').append(box);
    });
  }
  const take=takes.get(phraseIndex);
  el('listenTake').disabled=!take;
  el('saveTake').hidden=!take;
  if(take) {
    el('saveTake').href=take.url;
    el('saveTake').download='第'+(phraseIndex+1)+'句-重唱.wav';
  }
  el('takeStatus').textContent=take ? '本句新录音已保存在当前页面。点一个字可查看重唱测量。' : '';
  el('status').textContent='三段对照按「目标音 → 原唱 → 修准示范」播放。';
  chartCache=null;
  draw(null);
}

function draw(cursor) {
  const canvas=el('plot'), w=canvas.clientWidth, h=canvas.clientHeight, scale=window.devicePixelRatio||1;
  if (!w || !h) return;
  const p=phrase(), x0=38,x1=w-10,y0=12,y1=h-23;
  const x=t=>x0+(x1-x0)*(t-p.start)/Math.max(.01,p.end-p.start);
  if(!chartCache || chartCache.width!==w || chartCache.height!==h || chartCache.scale!==scale) {
    canvas.width=Math.round(w*scale); canvas.height=Math.round(h*scale);
    const bg=document.createElement('canvas'); bg.width=canvas.width; bg.height=canvas.height;
    const g=bg.getContext('2d'); g.scale(scale,scale);
    g.fillStyle='#fffefa';g.fillRect(0,0,w,h);
    const allNotes=p.chars.flatMap(c=>c.notes);
    const curves=[[lesson.trace,'#b65d35',[]],[lesson.tunedTrace,'#526eb3',[3,3]],
      [takes.get(phraseIndex)?.trace||[],'#93528d',[]]].map(([arr,color,dash])=>[
        arr.filter(([t])=>t>=p.start && t<=p.end),color,dash]);
    const measured=curves.flatMap(([arr])=>arr.map(v=>v[1]).filter(v=>v!=null)).sort((a,b)=>a-b);
    const targets=allNotes.map(n=>n.target);
    const low=Math.floor(Math.min(...targets,measured[Math.floor(measured.length*.04)]??targets[0])-1);
    const high=Math.ceil(Math.max(...targets,measured[Math.floor(measured.length*.96)]??targets[0])+1);
    const y=m=>y1-(m-low)/(high-low)*(y1-y0);
    if(word()) {
      const [from,to]=segment('orig');
      g.fillStyle='#e8f1e6';g.fillRect(x(from),y0,x(to)-x(from),y1-y0);
    }
    const noteNames=['C','C♯','D','E♭','E','F','F♯','G','A♭','A','B♭','B'];
    const step=Math.max(2,Math.ceil((high-low)/5));
    g.font='11px sans-serif';g.textAlign='right';
    for(let m=Math.ceil(low/step)*step;m<=high;m+=step) {
      g.strokeStyle='#e5eae2';g.beginPath();g.moveTo(x0,y(m));g.lineTo(x1,y(m));g.stroke();
      g.fillStyle='#566a61';g.fillText(noteNames[(m%12+12)%12]+(Math.floor(m/12)-1),x0-4,y(m)+3);
    }
    g.save();g.beginPath();g.rect(x0,y0,x1-x0,y1-y0);g.clip();
    g.strokeStyle='#126453';g.lineWidth=3;
    for(const n of allNotes) {
      g.beginPath();g.moveTo(x(n.start),y(n.target));g.lineTo(x(n.end),y(n.target));g.stroke();
    }
    for(const [arr,color,pattern] of curves) {
      let pen=false;g.strokeStyle=color;g.lineWidth=1.6;g.setLineDash(pattern);g.beginPath();
      for(const [t,m] of arr) {
        if(m==null){pen=false;continue;}
        if(pen)g.lineTo(x(t),y(m));else g.moveTo(x(t),y(m));pen=true;
      }
      g.stroke();
    }
    g.restore();g.fillStyle='#526968';g.textAlign='left';g.fillText(p.start.toFixed(1)+' s',x0,h-4);
    g.textAlign='right';g.fillText(p.end.toFixed(1)+' s',x1,h-4);
    chartCache={bg,width:w,height:h,scale};
  }
  const g=canvas.getContext('2d');g.setTransform(1,0,0,1,0,0);g.drawImage(chartCache.bg,0,0);
  if(cursor!=null){
    g.scale(scale,scale);g.strokeStyle='#173839';g.beginPath();g.moveTo(x(cursor),y0);g.lineTo(x(cursor),y1);g.stroke();
  }
}
async function audioReady() {
  if(!context) context=new (window.AudioContext||window.webkitAudioContext)();
  await context.resume();
  if(!decoding) {
    const encoded=JSON.parse(el('sounds').textContent);
    decoding=Promise.all(Object.entries(encoded).map(async([k,v])=>{
      const bytes=Uint8Array.from(atob(v),ch=>ch.charCodeAt(0));
      return [k,await context.decodeAudioData(bytes.buffer)];
    })).then(entries=>Object.fromEntries(entries)).catch(error=>{decoding=null;throw error;});
  }
  return decoding;
}
function longReference() {
  const notes=selectedNotes(), rate=24000;
  const lengths=notes.map(n=>Math.round(rate*(notes.length===1 ? .8 : Math.max(n.ornament ? .12 : .19,Math.min(.85,1.45*(n.end-n.start))))));
  const samples=lengths.reduce((a,b)=>a+b,0);
  const buffer=context.createBuffer(1,samples,rate), signal=buffer.getChannelData(0), segments=[];
  let pos=0, phase=0;
  notes.forEach((n,i)=>{
    const start=pos/rate;
    for(let j=0;j<lengths[i];j++,pos++){
      const env=Math.max(0,Math.min(1,pos/180,(samples-1-pos)/350));
      signal[pos]=.15*env*(Math.sin(phase)+.32*Math.sin(2*phase)+.12*Math.sin(3*phase));
      phase+=2*Math.PI*n.hz/rate;
    }
    segments.push({start,end:pos/rate,note:n});
  });
  return {buffer,segments};
}
function schedule(buffers,kind,at,entire=false) {
  let [a,b]=segment(kind,entire);
  let src=buffers[kind], off=a, length=b-a, sub=null;
  if(kind==='ref' && word() && !entire) {
    const target=longReference();src=target.buffer;sub=target.segments;off=0;length=src.duration;
  }
  if(kind==='take'){src=takes.get(phraseIndex).buffer;off=0;length=src.duration;b=a+length;}
  const len=Math.min(src.duration-off,length);
  if(len<=0)throw Error('所选音段超出音轨。');
  const player=context.createBufferSource(), gain=context.createGain();player.buffer=src;
  player.connect(gain);gain.connect(context.destination);
  const fade=Math.min(.006,len/4);gain.gain.setValueAtTime(0,at);gain.gain.linearRampToValueAtTime(1,at+fade);
  gain.gain.setValueAtTime(1,at+len-fade);gain.gain.linearRampToValueAtTime(0,at+len);
  player.start(at,off,len);sources.push(player);timeline.push({kind,at,end:at+len,a,b,sub});
  return at+len;
}
function animate() {
  const now=context.currentTime, part=timeline.find(t=>t.at<=now && now<t.end);
  let cursor=null;
  if(part) {
    const elapsed=now-part.at;
    const s=part.sub?.find(v=>elapsed>=v.start && elapsed<v.end);
    cursor=s?s.note.start+(s.note.end-s.note.start)*(elapsed-s.start)/(s.end-s.start):part.a+elapsed;
    el('status').textContent=(activeMode==='record'?'正在录音 · ':'正在播放')+labels[part.kind];
  }
  phrase().chars.forEach((c,i)=>{
    const scoreTime=part?.kind==='ref';
    const lit=cursor!=null && cursor>=(scoreTime?c.start:c.audioStart) && cursor<(scoreTime?c.end:c.audioEnd);
    el('words').children[i].classList.toggle('playing',lit);
  });
  if(word()) word().notes.forEach((n,i)=>el('metrics').children[i].classList.toggle('sounding',cursor!=null && cursor>=n.start && cursor<n.end));
  draw(cursor);animation=requestAnimationFrame(animate);
}
function stop() {
  generation++;clearTimeout(stoppedTimer);cancelAnimationFrame(animation);
  const old=capture;capture=null;
  if(old) finishCapture(old);
  if(activeMode==='record' && !old)el('takeStatus').textContent='已取消录音。';
  for(const s of sources){try{s.stop();}catch{}}
  sources=[];timeline=[];activeMode='';
  el('stop').disabled=true;
  document.querySelectorAll('.on,.playing,.sounding').forEach(x=>x.classList.remove('on','playing','sounding'));
  draw(null);el('status').textContent='已停止。';
}
async function startPlayback(mode) {
  stop();const token=generation;activeMode=mode;el('stop').disabled=false;el(mode==='take'?'listenTake':mode).classList.add('on');
  el('status').textContent='正在准备音频…';
  try{
    const buffers=await audioReady();if(token!==generation)return;
    let at=context.currentTime+.045;
    const parts=mode==='compare'?['ref','orig','tuned']:[mode];
    for(const kind of parts) at=schedule(buffers,kind,at,kind==='take'||kind==='guitar')+.34;
    animate();stoppedTimer=setTimeout(()=>{
      if(token!==generation)return;
      if(el('repeat').checked)startPlayback(mode);else{stop();el('status').textContent='播放完毕。';}
    },(at-context.currentTime-.28)*1000);
  }catch(e){if(token===generation){stop();el('status').textContent='音频播放失败，请用浏览器打开。'+e.message;}}
}

// Conservative YIN-style detector for a dry, monophonic microphone take.
function pitchAt(x, from, rate) {
  const size=256, maxLag=Math.ceil(rate/65), minLag=Math.floor(rate/740);
  if(from<0 || from+size+maxLag>=x.length)return null;
  let energy=0;
  for(let j=0;j<size;j++)energy+=x[from+j]**2;
  if(energy/size<.00005)return null;
  const d=new Float32Array(maxLag+1);
  let cumulative=0;
  for(let lag=1;lag<=maxLag;lag++){
    let sum=0;
    for(let j=0;j<size;j++)sum+=(x[from+j]-x[from+j+lag])**2;
    cumulative+=sum;d[lag]=cumulative?sum*lag/cumulative:1;
  }
  for(let lag=minLag;lag<maxLag-1;lag++){
    if(d[lag]>.13)continue;
    while(lag<maxLag-1 && d[lag+1]<d[lag])lag++;
    const l=d[lag-1], m=d[lag], r=d[lag+1];
    const offset=(l-r)/(2*(l-2*m+r)||1);
    return rate/(lag+Math.max(-.5,Math.min(.5,offset)));
  }
  return null;
}
function measure(buffer,p,origin) {
  const signal=buffer.getChannelData(0), rate=8000;
  const ratio=buffer.sampleRate/rate, x=new Float32Array(Math.floor(signal.length/ratio));
  for(let i=0;i<x.length;i++){
    const a=Math.floor(i*ratio),b=Math.max(a+1,Math.floor((i+1)*ratio));
    for(let j=a;j<b;j++)x[i]+=signal[j]||0;
    x[i]/=b-a;
  }
  const trace=[];
  for(let i=0;i+380<x.length;i+=120) {
    const hz=pitchAt(x,i,rate);
    trace.push([origin+(i+170)/rate,hz==null?null:69+12*Math.log2(hz/440)]);
  }
  const measurements=p.chars.map(c=>c.notes.map(n=>{
    if(n.ornament || n.variable || n.end-n.start<.105)return null;
    const margin=Math.min(.065,(n.end-n.start)*.19);
    const frames=trace.filter(([t,m])=>t>=n.start+margin && t<n.end-margin && m!=null)
      .map(v=>v[1]).sort((a,b)=>a-b);
    if(frames.length<4)return null;
    if(frames[Math.floor(frames.length*.8)]-frames[Math.floor(frames.length*.2)]>1.35)return null;
    return frames[Math.floor(frames.length/2)]-n.target;
  }));
  return {trace,measurements};
}
function feedback(d,n) {
  if(d==null)return '重唱未测到稳定音，可回听核对。';
  let text=Math.abs(d)<=.2?'重唱接近目标':'重唱偏'+(d>0?'高 ':'低 ')+Math.abs(d).toFixed(1)+' 个半音';
  if(n.delta!=null){
    const change=Math.abs(n.delta)-Math.abs(d);
    text+=Math.abs(change)<.1?'，与原唱接近':'，比原唱'+(change>0?'更接近':'更偏离')+'目标 '+Math.abs(change).toFixed(1)+' 个半音';
  }
  return text+'。';
}
function wavUrl(buffer) {
  const x=buffer.getChannelData(0), bytes=new ArrayBuffer(44+2*x.length), v=new DataView(bytes);
  const tag=(p,s)=>{for(let j=0;j<s.length;j++)v.setUint8(p+j,s.charCodeAt(j));};
  tag(0,'RIFF');v.setUint32(4,bytes.byteLength-8,true);tag(8,'WAVE');tag(12,'fmt ');
  v.setUint32(16,16,true);v.setUint16(20,1,true);v.setUint16(22,1,true);
  v.setUint32(24,buffer.sampleRate,true);v.setUint32(28,2*buffer.sampleRate,true);v.setUint16(32,2,true);
  v.setUint16(34,16,true);tag(36,'data');v.setUint32(40,2*x.length,true);
  for(let i=0;i<x.length;i++)v.setInt16(44+2*i,Math.round(32767*Math.max(-1,Math.min(1,x[i]))),true);
  return URL.createObjectURL(new Blob([bytes],{type:'audio/wav'}));
}
function finishCapture(c) {
  c.input.disconnect();c.tap.disconnect();c.mute.disconnect();
  c.stream.getTracks().forEach(t=>t.stop());
  const n=Math.min(c.pcm.length,c.recordedEnd);
  if(n<context.sampleRate*.08)return;
  const audio=context.createBuffer(1,n,context.sampleRate);audio.getChannelData(0).set(c.pcm.subarray(0,n));
  const old=takes.get(c.pi);if(old)URL.revokeObjectURL(old.url);
  const metrics=measure(audio,phrases[c.pi],c.origin);
  takes.set(c.pi,{buffer:audio,url:wavUrl(audio),...metrics});
  if(c.pi===phraseIndex)render();
}
async function recordPhrase() {
  stop();const token=generation;activeMode='record';el('stop').disabled=false;
  el('takeStatus').textContent='等待麦克风权限…';
  let stream;
  try {
    if(!navigator.mediaDevices?.getUserMedia)throw Error('请使用 Chrome、Edge 或 Safari，并通过 localhost 或 HTTPS 打开练习页。');
    const buffers=await audioReady();if(generation!==token)return;
    stream=await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:false,noiseSuppression:false,autoGainControl:false}});
    if(generation!==token){stream.getTracks().forEach(t=>t.stop());return;}
    await context.resume();
    if(generation!==token){stream.getTracks().forEach(t=>t.stop());return;}
    const [a,b]=segment('orig',true), rate=context.sampleRate;
    const input=context.createMediaStreamSource(stream);
    // ScriptProcessor is available in offline file pages where an external audio
    // worklet module cannot load. Timestamp every buffer against guitar playback.
    const tap=context.createScriptProcessor(1024,1,1), mute=context.createGain();
    mute.gain.value=0;
    const at=context.currentTime+.45;
    const state={stream,input,tap,mute,pcm:new Float32Array(Math.ceil((b-a)*rate)),recordedEnd:0,pi:phraseIndex,origin:a};
    capture=state;
    tap.onaudioprocess=e=>{
      if(capture!==state)return;
      const samples=e.inputBuffer.getChannelData(0);
      const offset=Math.round((e.playbackTime-at)*rate);
      const left=Math.max(0,-offset),right=Math.min(samples.length,state.pcm.length-offset);
      if(right<=left)return;
      state.pcm.set(samples.subarray(left,right),offset+left);
      state.recordedEnd=Math.max(state.recordedEnd,offset+right);
    };
    input.connect(tap);tap.connect(mute);mute.connect(context.destination);
    const until=schedule(buffers,'guitar',at,true);animate();
    el('takeStatus').textContent='听原吉他，唱完这一句后自动保存。';
    stoppedTimer=setTimeout(()=>{if(generation===token)stop();},(until-context.currentTime+.24)*1000);
  }catch(e){
    if(stream)stream.getTracks().forEach(t=>t.stop());
    if(generation===token){stop();el('takeStatus').textContent='录音未开始。请允许麦克风，或用 localhost 打开。 '+e.message;}
  }
}
function selectPhrase(index) {
  stop();phraseIndex=index;wordIndex=null;render();
}
el('key').textContent=lesson.tonicHz?'本次定调　简谱 1 = '+lesson.tonicHz.toFixed(1)+' Hz':'按确认后的曲谱定调';
el('lines').replaceChildren(...phrases.map((p,i)=>option(i,(i+1)+' / '+phrases.length+'　'+p.text)));
el('lines').onchange=e=>selectPhrase(Number(e.target.value));
el('prev').onclick=()=>selectPhrase(phraseIndex-1);
el('next').onclick=()=>selectPhrase(phraseIndex+1);
el('all').onclick=()=>{stop();wordIndex=null;render();};
for(const id of ['compare','ref','orig','tuned','guitar'])el(id).onclick=()=>startPlayback(id);
el('firstNote').onchange=e=>{stop();firstNote=Number(e.target.value);lastNote=Math.max(firstNote,lastNote);render();};
el('lastNote').onchange=e=>{stop();lastNote=Number(e.target.value);firstNote=Math.min(firstNote,lastNote);render();};
el('record').onclick=recordPhrase;
el('listenTake').onclick=()=>startPlayback('take');
el('stop').onclick=stop;
window.addEventListener('resize',()=>draw(null));
render();
