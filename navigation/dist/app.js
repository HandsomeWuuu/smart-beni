const el=id=>document.getElementById(id);
const modes=[...document.querySelectorAll('input[name="mode"]')];
const mode=()=>modes.find(x=>x.checked).value;
const runModes={observe:'真机观察',drive:'真机导航'};
const statuses={running:'运行中',finished:'上次任务已完成',stopped:'上次任务已停止',blocked:'上次任务已中止'};
const exitGoal='沿当前过道寻找通向室外的出口。到门前确认门外是室外，穿过敞开的出口后停下。';
const lanes={
  agent:{input:el('goal'),button:el('start-agent'),draftKey:'beni-navigation-goal',label:'Agent + NAV'},
  direct:{input:el('nav-goal'),button:el('start-direct'),draftKey:'beni-navigation-direct',label:'直测 NAV'},
  agent_only:{input:el('agent-only-goal'),button:el('start-agent_only'),draftKey:'beni-navigation-agent-only',label:'纯 Agent'},
};
const buttonSuffix={observe:'并观察',drive:'并真机执行'};
let socket, pending=false, stopping=false, online=false, live=false, mission={};
let sdkIssue=null;
let device={}, linkPending=false, linkSubmitted=false;
let linkRevision=0;
let cameraPending=false, cameraError='';
let postureRequest=null, postureError='';
let ownedRunId=null;
const running=()=>mission.state==='running';

function controls(){
  const selected=mode();
  const busy=Boolean(pending)||running();
  postureControls(busy);
  const needsConfirmation=selected==='drive'&&!el('confirm').checked;
  let blocked='';
  if(busy)blocked='当前任务正在运行。';
  else if(!online)blocked='正在连接导航服务。';
  else if(linkPending==='disconnect')blocked='正在断开 BENI，请稍候。';
  else if(linkPending||device.linkMode==='connecting')blocked='正在连接 BENI，请稍候。';
  else if(!live)blocked='请先用右上角「连接 BENI」连接真机。';
  else if(postureRequest)blocked='等待机身动作完成。';
  else if(selected==='drive'&&sdkIssue)blocked=sdkIssue;
  else if(needsConfirmation)blocked='还差一步：勾选上方「启动真机前请勾选」。';
  for(const [planner,lane] of Object.entries(lanes)){
    lane.button.textContent=pending===planner?'正在启动…':lane.label+buttonSuffix[selected];
    const note=el('start-'+planner+'-reason');
    const reason=blocked||(lane.input.value.trim()?'':'请先填写上方输入框。');
    lane.button.disabled=Boolean(reason);
    note.hidden=!reason;
    note.textContent=reason;
  }
  el('stop').disabled=!busy||!online||stopping;
  el('stop').textContent=stopping?'正在停止…':'■ 停止导航';
  [el('confirm'),el('vehicle-avoidance'),el('record-run'),...modes].forEach(x=>x.disabled=busy);
  el('goal-help').hidden=!busy;
  el('ack').hidden=selected!=='drive';
  el('avoidance-control').hidden=selected!=='drive';
  connectionControls();
  cameraControls(busy);
}

function postureControls(busy){
  const states={0:'已收纳',1:'正在起身',2:'正在收纳',3:'活动'};
  if(postureRequest&&!postureRequest.submitting){
    const arrived=postureRequest.action==='sit'?device.posture===0:device.standing;
    if(arrived||!live)postureRequest=null;
    else if(Date.now()>=postureRequest.expires){
      postureError='未收到机身动作完成的回报，可重试。';
      postureRequest=null;
    }
  }
  const action=postureRequest?.action??(device.standing||device.posture===2?'sit':'stand');
  const label=action==='sit'?'坐下':'起身';
  const issue=action==='sit'?device.sitIssue:device.standIssue;
  const moving=device.posture===1||device.posture===2;
  el('posture-control').hidden=!live;
  el('posture-state').textContent=postureError
    ||(postureRequest?.submitting?'正在发送'+label+'指令'
      : postureRequest&&!moving?'已请求'+label+'，等待机身回报'
      : issue&&!moving?issue:states[device.posture]??'等待机身回报');
  el('posture-state').classList.toggle('error',Boolean(postureError));
  el('posture-action').textContent=postureRequest||moving?label+'中…':label;
  el('posture-action').disabled=!live||busy||linkPending||Boolean(postureRequest)||Boolean(issue);
}

el('posture-action').onclick=async()=>{
  const action=device.standing?'sit':'stand';
  const label=action==='sit'?'坐下':'起身';
  postureRequest={action,submitting:true};
  postureError='';
  controls();
  try{
    const reply=await fetch('/api/device/'+action,{method:'POST'});
    const result=await reply.json();
    if(!reply.ok||!result.ok)throw Error(result.error||label+'请求未完成');
    postureRequest={action,submitting:false,expires:Date.now()+9000};
  }catch(error){
    postureRequest=null;
    postureError=error.message;
  }finally{
    controls();
  }
};

function connectionControls(){
  const hasProfile=device.canReconnect;
  const hasDefault=device.hasDefaultCredentials;
  const file=el('connection-file').files[0];
  el('open-connection').textContent=live?'连接设置':'连接 BENI';
  el('link-stage').textContent=device.linkStage||
    (device.sdkAvailable===false?'本机导航服务暂不可用':'正在读取连接状态');
  el('link-stage').classList.toggle('error',Boolean(device.linkError));
  el('pairing-hint').textContent=hasProfile?'已有配对记录，可直接重连。更换配对时请导入 JSON。'
    : hasDefault?'已找到本机默认配对文件。留空即可使用，也可以选其他文件。'
    : '本机还没有默认配对文件，请选择 Mondo App 导出的 JSON。';
  el('connect-device').textContent=linkPending==='connect'?'正在提交…':device.linkMode==='connecting'?'正在连接…'
    : !file&&hasProfile?'使用已有配对重连':!file&&hasDefault?'使用默认配对连接':'连接真机';
  el('connect-device').disabled=linkPending||device.linkMode==='connecting'||device.sdkAvailable!==true
    ||pending||running()||(!file&&!hasProfile&&!hasDefault);
  el('connection-ip').disabled=linkPending;
  el('connection-file').disabled=linkPending;
  const disconnect=el('disconnect-device');
  disconnect.hidden=!(live||device.linkMode==='connecting'||linkPending==='disconnect');
  disconnect.disabled=Boolean(linkPending||pending||running());
  disconnect.textContent=linkPending==='disconnect'?'正在断开…':'断开连接';
  el('disconnect-hint').hidden=disconnect.hidden||!(pending||running());
}

function connectionFeedback(message,error=false){
  const note=el('connection-feedback');
  note.hidden=!message;
  note.textContent=message;
  note.classList.toggle('error',error);
}
el('open-connection').onclick=()=>{
  if(!el('connection-ip').value&&device.ip)el('connection-ip').value=device.ip;
  el('connection-dialog').showModal();
  connectionControls();
};
el('camera-connect').onclick=()=>el('open-connection').click();
el('close-connection').onclick=()=>el('connection-dialog').close();
el('connection-dialog').onclose=()=>{
  el('connection-file').value='';
  connectionFeedback('');
};
el('connection-file').onchange=()=>{
  connectionFeedback('');
  connectionControls();
};
el('connection-ip').oninput=()=>connectionFeedback('');
el('connection-form').onsubmit=async event=>{
  event.preventDefault();
  if(el('connect-device').disabled)return;
  const ip=el('connection-ip').value.trim();
  const file=el('connection-file').files[0];
  linkPending='connect';
  connectionFeedback('');
  connectionControls();
  try{
    const data={ip};
    if(file){
      if(file.size>32_768)throw Error('请选择 Mondo App 导出的配对 JSON。');
      try{
        data.credentials=JSON.parse((await file.text()).replace(/^\uFEFF/,''));
        if(!data.credentials||Array.isArray(data.credentials)||typeof data.credentials!=='object')throw Error();
      }catch{throw Error('无法读取配对文件，请选择 Mondo App 导出的 JSON。')}
    }
    const reply=await fetch('/api/device/connect',{
      method:'POST', headers:{'Content-Type':'application/json'},body:JSON.stringify(data),
    });
    const result=await reply.json();
    if(!reply.ok||!result.ok)throw Error(result.error||'连接请求失败。');
    linkRevision++;
    cameraError='';
    el('connection-file').value='';
    device={...device,linkMode:'connecting',linkStage:'正在与 BENI 协商连接',linkError:false};
    linkSubmitted=true;
    live=false;
    el('health').textContent='正在连接 BENI';
  }catch(error){
    connectionFeedback(error.message||'连接失败',true);
  }finally{
    linkPending=false;
    controls();
  }
};
el('disconnect-device').onclick=async()=>{
  if(el('disconnect-device').disabled||el('disconnect-device').hidden)return;
  linkPending='disconnect';
  connectionFeedback('');
  controls();
  try{
    const reply=await fetch('/api/device/disconnect',{method:'POST'});
    const result=await reply.json();
    if(!reply.ok||!result.ok)throw Error(result.error||'断开请求失败。');
    linkRevision++;
    cameraError='';
    linkSubmitted=false;
    live=false;
    device={...device,linkMode:'offline',linkStage:'已断开连接',linkError:false};
    el('health').textContent='BENI 未连接';
    el('health').title='';
    el('health').classList.remove('live');
    el('chassis-speed').hidden=true;
    connectionFeedback('已断开 BENI，可以使用原配对重新连接。');
  }catch(error){
    connectionFeedback(error.message||'断开请求失败。',true);
  }finally{
    linkPending=false;
    controls();
  }
};
function cameraControls(busy){
  const state=el('camera-state');
  state.textContent=live
    ? device.preview?'正在接收 BENI 画面':cameraError||device.cameraIssue||'等待主摄画面'
    : device.linkMode==='connecting'?'正在建立连接':'等待连接 BENI';
  el('live-empty-title').textContent=live?'等待主摄画面':'等待 BENI 接入';
  el('live-empty-text').textContent=live
    ? cameraError||device.cameraIssue||'连接已建立，正在等待视频流。'
    : '连接后即可在这里查看实时主摄。';
  el('camera-connect').hidden=live;
  el('camera-connect').disabled=Boolean(linkPending||device.linkMode==='connecting');
  const retry=el('camera-retry');
  retry.hidden=!live||Boolean(device.preview);
  retry.disabled=Boolean(cameraPending||busy||linkPending);
  retry.textContent=cameraPending?'正在开启…':'重新开启主摄';
  if(!live||!device.preview){
    el('live-frame').hidden=true;
    el('live-empty').hidden=false;
  }
}
el('camera-retry').onclick=async()=>{
  cameraPending=true;
  cameraError='';
  controls();
  try{
    const reply=await fetch('/api/device/camera',{method:'POST'});
    const result=await reply.json();
    if(!reply.ok)throw Error(result.error||'主摄未能开启');
  }catch(error){
    cameraError=error.message;
  }finally{
    cameraPending=false;
    controls();
  }
};
function log(text){
  const row=document.createElement('p'), t=document.createElement('time');
  t.textContent=new Date().toLocaleTimeString('zh-CN',{hour12:false});
  row.append(t,document.createTextNode(text));
  el('log').prepend(row);
  while(el('log').children.length>80)el('log').lastChild.remove();
}
function phase(text,error=false,logText=text){
  el('phase').textContent=text;
  el('phase').classList.toggle('error',error);
  log(logText);
}
function showMission(update){
  if(!update?.updatedAt||update.updatedAt<=(mission.updatedAt??0))return;
  const stepsChanged=JSON.stringify(update.steps)!==JSON.stringify(mission.steps);
  mission=update;
  if(!running())stopping=false;
  const detail=statuses[update.state]+' · '+update.detail;
  el('previous-outcome').hidden=running();
  el('previous-outcome').textContent=running()?'':[detail,update.archiveError].filter(Boolean).join(' · ');
  phase(running()?detail:'当前无导航任务运行',false,detail);
  el('run-status').dataset.state=update.state;
  el('run-goal').hidden=false;
  const lane=lanes[update.planner];
  const avoidance=update.mode==='drive'&&typeof update.avoidance==='boolean'
    ? '车载避障'+(update.avoidance?'开启':'关闭') : '';
  el('run-goal').textContent=[runModes[update.mode],lane?.label,avoidance,update.goal].filter(Boolean).join(' · ');
  showRecording(update.recording);
  if(stepsChanged){
    el('steps').replaceChildren(...update.steps.map(text=>{
      const li=document.createElement('li');li.textContent=text;return li;
    }));
  }
  [...el('steps').children].forEach((li,i)=>li.classList.toggle('current',i===update.step));
  controls();
}
function drawPath(canvas, points, selected=-1){
  const ctx=canvas.getContext('2d'),w=canvas.clientWidth,h=canvas.clientHeight;
  if(!h||!w)return;
  const dpr=window.devicePixelRatio||1;
  canvas.width=Math.round(w*dpr);canvas.height=Math.round(h*dpr);ctx.scale(dpr,dpr);
  const behind=Math.max(.18,...points.map(p=>-p[0])),ahead=Math.max(.8,...points.map(p=>p[0]));
  const wide=Math.max(.65,...points.map(p=>Math.abs(p[1])));
  const scale=Math.min(Math.max(24,w-72)/(wide*2),Math.max(24,h-44)/(behind+ahead)),ox=w/2,oy=h-14-behind*scale;
  ctx.fillStyle='#0e1523';ctx.fillRect(0,0,w,h);
  const tick=scale>150?.25:scale>48?.5:Math.max(1,Math.ceil(24/scale));
  const grid=tick*scale;ctx.lineWidth=1;ctx.strokeStyle='#22324a';ctx.beginPath();
  for(let x=ox%grid;x<w;x+=grid){ctx.moveTo(x,0);ctx.lineTo(x,h)}
  for(let y=oy%grid;y<h;y+=grid){ctx.moveTo(0,y);ctx.lineTo(w,y)}ctx.stroke();
  ctx.fillStyle='#9eafc8';ctx.font='12px sans-serif';ctx.fillText('前方 ↑',12,20);
  ctx.fillText('每格 '+tick+' m',12,h-10);
  if(points.length){
    ctx.beginPath();ctx.moveTo(ox,oy);
    for(const [f,l] of points)ctx.lineTo(ox-l*scale,oy-f*scale);
    ctx.strokeStyle='#72e4d4';ctx.lineWidth=3;ctx.stroke();
    for(const [f,l] of points){ctx.beginPath();ctx.arc(ox-l*scale,oy-f*scale,3,0,2*Math.PI);ctx.fillStyle='#72e4d4';ctx.fill()}
  }
  ctx.beginPath();ctx.moveTo(ox,oy-9);ctx.lineTo(ox-7,oy+6);ctx.lineTo(ox+7,oy+6);ctx.closePath();
  ctx.fillStyle='#8ea6c1';ctx.fill();
  if(points.length){
    const [f,l,yaw]=points[selected]??points.at(-1);
    const x=ox-l*scale,y=oy-f*scale;
    ctx.save();ctx.translate(x,y);ctx.rotate(-yaw);
    ctx.fillStyle='#f7bd79';ctx.beginPath();
    ctx.moveTo(0,-26);ctx.lineTo(-7,-13);ctx.lineTo(-2,-14);
    ctx.lineTo(-2,0);ctx.lineTo(2,0);ctx.lineTo(2,-14);ctx.lineTo(7,-13);
    ctx.closePath();ctx.fill();ctx.restore();
  }
}
function receive(m){
  showMission(m.mission);
  switch(m.type){
    case 'snapshot':
      if(!m.mission?.updatedAt&&mission.updatedAt){
        mission={};stopping=false;phase('导航服务已重启，等待启动');
        el('run-goal').hidden=true;el('run-status').dataset.state='';
        el('previous-outcome').hidden=true;
        el('steps').replaceChildren();
        showRecording(null);
      }
      break;
    case 'started':
      pending=false;ownedRunId=m.runId;
      reviewRun='';
      currentTrace={id:m.runId,version:0};
      syncTrace().catch(()=>{});
      break;
    case 'prediction':
      log(m.engine==='agent'?'Agent 决策 · '+m.agent.label+' · '+m.ms+' ms'
        :'模型返回 '+m.points.length+' 个轨迹点 · '+m.ms+' ms');break;
    case 'motion':
      if(Number.isFinite(m.odometry))log('本段里程回报 '+m.odometry+' cm');
      break;
    case 'end':case 'error':
      pending=false;stopping=false;ownedRunId=null;el('confirm').checked=false;break;
    case 'rejected':
      pending=false;log(m.text);
      if(!running())phase(m.text,true);
      break;
  }
  controls();
}
function connect(){
  socket=new WebSocket('ws://'+location.host+'/api/session');
  socket.onopen=()=>{online=true;controls()};
  socket.onmessage=e=>receive(JSON.parse(e.data));
  socket.onclose=()=>{
    online=false;pending=false;stopping=false;el('confirm').checked=false;
    if(running())phase('导航服务连接中断，等待状态同步',true);
    controls();setTimeout(connect,1500);
  };
}
function send(data){if(socket?.readyState===WebSocket.OPEN)socket.send(JSON.stringify(data))}
function stop(){
  if(el('stop').disabled)return;
  stopping=true;controls();send({op:'stop'});
}
for(const [planner,lane] of Object.entries(lanes)){
  const tab=el('tab-'+planner);
  tab.onclick=()=>selectLane(planner);
  tab.onkeydown=e=>{
    if(e.key==='ArrowLeft'||e.key==='ArrowRight'){
      e.preventDefault();
      const items=Object.keys(lanes), offset=e.key==='ArrowRight'?1:-1;
      const next=items[(items.indexOf(planner)+offset+items.length)%items.length];
      selectLane(next);el('tab-'+next).focus();
    }
  };
  try{
    const draft=localStorage.getItem(lane.draftKey);
    if(draft!==null)lane.input.value=draft.slice(0,400);
  }catch{}
  lane.input.oninput=()=>{
    try{localStorage.setItem(lane.draftKey,lane.input.value)}catch{}
    controls();
  };
  lane.button.onclick=()=>{
    if(lane.button.disabled)return;
    el('log').replaceChildren();pending=planner;controls();
    send({op:'start',mode:mode(),goal:lane.input.value,planner,frontConfirmed:el('confirm').checked,
      avoidance:el('vehicle-avoidance').checked,record:el('record-run').checked});
  };
}
el('stop').onclick=stop;
function leaveNavigation(){
  if(ownedRunId){
    const body=new Blob([JSON.stringify({runId:ownedRunId})],{type:'application/json'});
    navigator.sendBeacon('/api/session/leave',body);
  }
  send({op:'leave'});
}
document.addEventListener('visibilitychange',()=>{if(document.hidden)leaveNavigation()});
window.addEventListener('pagehide',leaveNavigation);
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!el('connection-dialog').open)stop()});
function selectLane(selected){
  for(const planner of Object.keys(lanes)){
    const tab=el('tab-'+planner);
    tab.setAttribute('aria-selected',String(planner===selected));
    tab.tabIndex=planner===selected?0:-1;
    el('lane-'+planner).hidden=planner!==selected;
  }
  el('privacy').textContent=selected==='agent_only'
    ?'纯 Agent 将主摄画面交给当前登录的 Codex 决策，不连接 LightNav。'
    :'启动后会将主摄画面与指令发送给 LightNav。';
  try{localStorage.setItem('beni-navigation-lane',selected)}catch{}
}
try{
  const preferred=localStorage.getItem('beni-navigation-lane');
  if(Object.hasOwn(lanes,preferred))selectLane(preferred);
}catch{}
for(const m of modes)m.onchange=()=>{el('confirm').checked=false;controls()};
el('exit-goal').onclick=()=>{
  if(!running()&&!pending){
    modes.find(item=>item.value==='drive').checked=true;
    el('confirm').checked=false;
  }
  lanes.agent.input.value=exitGoal;
  lanes.agent.input.dispatchEvent(new Event('input'));
  lanes.agent.input.focus();
};
el('confirm').onchange=controls;

function showRecording(recording){
  el('record-status').hidden=!recording;
  if(!recording)return;
  const names={waiting:'等待主摄录制',recording:'正在录制主摄',saving:'正在保存 MP4',saved:'录制已保存',failed:'录制失败'};
  el('record-status').dataset.state=recording.state;
  el('record-state').textContent=[names[recording.state],recording.detail].filter(Boolean).join(' · ');
  el('record-download').hidden=!recording.url;
  if(recording.url)el('record-download').href=recording.url;
}

let trace={id:null,version:0,rounds:[]}, roundIndex=-1, followLatest=true, traceLoading=null, traceSource=null;
let currentTrace={id:null,version:0}, reviewRun='', lastReview='', runs=[], runsVersion=-1, runsLoading=false;
let historyView=false;
const selectedRun=()=>runs.find(row=>row.id===reviewRun);
const replay=createReplay(el,()=>{
  runsVersion=-1;
  syncRuns((device.historyVersion??0)+1).catch(()=>{});
});
function formatElapsed(seconds){
  const total=Math.max(0,Math.floor(seconds));
  return String(Math.floor(total/60)).padStart(2,'0')+':'+String(total%60).padStart(2,'0');
}
function roundTime(row){
  const run=selectedRun();
  const start=run?.recording?.startedAt??run?.started??trace.started??trace.rounds[0]?.time??row.time;
  return Math.max(0,row.time-start);
}
function updateHistoryStats(){
  const run=selectedRun();
  if(!run)return;
  const rows=trace.id===run.id?trace.rounds:[];
  const times=rows.map(row=>row.prediction?.ms).filter(Number.isFinite);
  const count=rows.map(row=>row.motion?.completed).filter(Number.isInteger);
  el('history-inference').textContent=times.length
    ? (times.reduce((total,value)=>total+value,0)/times.length/1000).toFixed(2)+' s':'—';
  el('history-executed').textContent=count.length?String(count.reduce((total,value)=>total+value,0)):'—';
}
function showRound(){
  const row=trace.rounds[roundIndex];
  el('round-empty').hidden=Boolean(row);
  el('round-frame').hidden=!row;
  el('round-controls').hidden=!row;
  el('round-strip').hidden=!row;
  el('timeline-tools').hidden=!row||!historyView;
  el('round-detail').hidden=!row;
  if(!row){
    el('frame').textContent='待取帧';
    el('round-model').textContent='等待模型返回';
    el('round-position').textContent=reviewRun?'这趟任务没有录到轨迹':'启动任务后，按轮查看预测和执行';
    el('round-model-title').textContent='预测轨迹';
    el('round-model-source').textContent='机身坐标 · m';
    el('round-agent').hidden=true;
    el('round-path').hidden=false;
    drawPath(el('round-path'),[]);
    return;
  }
  el('round-position').textContent=(reviewRun?'历史回放':followLatest?'最新':'回放')+' · 第 '+(roundIndex+1)+' / '+trace.rounds.length+' 轮';
  const time=new Date(row.time*1000).toLocaleTimeString('zh-CN',{hour12:false,timeZone:'Asia/Shanghai'});
  el('frame').textContent='输入帧 '+(row.seq+1)+' · '+time;
  el('round-picker').value=String(roundIndex);
  const scrub=el('round-scrub');
  scrub.max=String(trace.rounds.length-1);
  scrub.value=String(roundIndex);
  scrub.setAttribute('aria-valuetext','第 '+(roundIndex+1)+' 轮 · '+formatElapsed(roundTime(row)));
  scrub.style.setProperty('--playhead',(roundIndex/Math.max(1,trace.rounds.length-1)*100)+'%');
  el('round-elapsed').textContent=formatElapsed(roundTime(row));
  el('round-prev').disabled=roundIndex===0;
  el('round-next').disabled=roundIndex===trace.rounds.length-1;
  el('round-live').setAttribute('aria-pressed',String(followLatest));
  el('round-live').hidden=Boolean(reviewRun);
  const strip=el('round-strip');
  for(const [i,button] of Array.from(strip.children).entries()){
    button.setAttribute('aria-current',String(i===roundIndex));
  }
  const active=strip.children[roundIndex];
  if(active){
    const outer=strip.getBoundingClientRect(), inner=active.getBoundingClientRect();
    if(inner.right>outer.right-12)strip.scrollLeft+=inner.right-outer.right+12;
    if(inner.left<outer.left+12)strip.scrollLeft-=outer.left+12-inner.left;
  }
  el('round-instruction').textContent=row.instruction;
  const frameUrl='/api/trace/'+trace.id+'/'+row.seq+'.jpg';
  if(el('round-frame').getAttribute('src')!==frameUrl)el('round-frame').src=frameUrl;
  const pred=row.prediction, decision=row.decision, receipt=row.motion;
  const pure=row.engine==='agent'||pred?.engine==='agent';
  const agent=pred?.agent;
  el('round-path').hidden=pure;
  el('round-agent').hidden=!pure;
  el('round-waypoint-data').hidden=pure;
  el('round-model-title').textContent=pure?'Agent 决策':'预测轨迹';
  el('round-model-source').textContent=pure?'Codex 视觉':'机身坐标 · m';
  el('round-instruction-label').textContent=pure?'Agent 的任务目标':'本轮发给 LightNav 的指令';
  el('round-agent-action').textContent=agent?.label??'等待 Agent 决策';
  el('round-agent-evidence').textContent=agent?.reason??'';
  el('round-agent-target').textContent=agent
    ?[agent.distance_cm?agent.distance_cm+' cm':'',agent.turn_degrees?agent.turn_degrees+'°':''].filter(Boolean).join(' · '):'';
  const visible=pred?.visible===true?'模型报告可见':pred?.visible===false?'模型报告不可见':'未返回可见性';
  el('round-model').textContent=pred
    ? (pure?'看图耗时 ':pred.points.length+' 点 · ')+pred.ms+' ms · '
      +(pure?'':'停止 '+(pred.stop?'是':'否')+' · ')+visible
    : '等待模型返回';
  el('round-action').textContent=decision?.label??'等待执行判断';
  el('round-reason').textContent=decision?.reason??'';
  el('round-delivered-label').textContent=pure?'下发动作':'下发点数';
  el('round-delivered').textContent=Number.isInteger(receipt?.completed)
    ? receipt.completed+' / '+(decision?.segments?.length??pred?.points?.length??receipt.completed):'—';
  el('round-duration').textContent=Number.isFinite(receipt?.seconds)?receipt.seconds.toFixed(2)+' s':'—';
  el('round-distance').textContent=Number.isFinite(receipt?.odometry)?receipt.odometry+' cm':'—';
  const target=Number.isInteger(decision?.waypoint)?' · 选第 '+(decision.waypoint+1)+' 点':'';
  const segments=decision?.segments;
  el('round-sticks').textContent=pure&&segments?.length
    ? 'SDK 前后 '+segments[0].forward+' · 转向 '+segments[0].turn+' · '+decision.seconds.toFixed(2)+' 秒'
      +' · 车载避障'+(decision.avoidance?'开启':'关闭')
    : segments?.length
    ? '计划 '+decision.seconds.toFixed(2)+' 秒 · 车载避障'+(decision.avoidance?'开启':'关闭')
    : Number.isFinite(decision?.forward)
      ? (decision.suppressed||decision.preview?'拟定值 · ':'')+'前进 '+decision.forward+' · 转向 '+decision.turn+
        ' · '+decision.seconds.toFixed(2)+' 秒上限'+target
      : '';
  let result='';
  if(Number.isFinite(receipt?.updates)){
    result='SDK 接受 '+receipt.updates+' 次控制更新';
    if(Number.isInteger(receipt.historyFrames)){
      result+=' · 已同步 '+receipt.historyFrames+' 帧历史 · 停车后收尾 '+receipt.historyWaitSeconds.toFixed(2)+' 秒';
    }
  }else if(decision?.preview){
    result='真机观察，仅显示拟定动作。';
  }else if(decision?.suppressed){
    result='本轮未下发运动指令。';
  }else if(segments?.length||Number.isFinite(decision?.forward)){
    result=running()?'等待 SDK 执行回报。':'本轮未取得 SDK 执行回报。';
  }
  el('round-result').textContent=result;
  el('waypoints').replaceChildren(...(pred?.points??[]).map(([f,l,yaw],i)=>{
    const tr=document.createElement('tr');
    if(i===decision?.waypoint)tr.dataset.target='true';
    const at=Number.isFinite(pred.dt)?((i+1)*pred.dt).toFixed(2)+' s':'—';
    const segment=segments?.[i];
    for(const value of [String(i+1),at,f.toFixed(3),l.toFixed(3),(yaw*180/Math.PI).toFixed(1),
      segment?.forward??'—',segment?.turn??'—',segment?segment.seconds.toFixed(2)+' s':'—']){
      const td=document.createElement('td');td.textContent=value;tr.append(td);
    }
    return tr;
  }));
  const meta=[];
  if(Number.isFinite(pred?.serverMs))meta.push('模型服务耗时 '+pred.serverMs+' ms');
  if(Number.isFinite(pred?.historyStep))meta.push('模型历史步 '+pred.historyStep);
  if(pred?.rawText)meta.push(pred.rawText);
  el('round-raw').hidden=!meta.length;
  el('round-raw').textContent=meta.join('\n');
  drawPath(el('round-path'),pred?.points??[],decision?.waypoint);
}
async function syncTrace(){
  const selection=reviewRun;
  const wanted=selection||currentTrace.id;
  if(historyView&&!selection)return;
  const key=selection?'archive:'+selection:'live:'+wanted+':'+currentTrace.version;
  if(traceLoading===key)return;
  if(traceSource===key){
    if(roundIndex<0&&trace.rounds.length)roundIndex=selection?0:trace.rounds.length-1;
    showRound();
    return;
  }
  traceLoading=key;
  try{
    const response=await fetch(selection?'/api/history/'+encodeURIComponent(selection):'/api/trace');
    if(!response.ok)throw Error('暂时无法读取这趟轨迹。');
    const next=await response.json();
    if(reviewRun!==selection||traceLoading!==key||(historyView&&!selection))return;
    if(next.id!==trace.id||selection||traceSource?.startsWith('archive:')){
      followLatest=true;
      el('round-strip').replaceChildren();
    }
    trace=next;
    traceSource=key;
    if(followLatest)roundIndex=selection?0:trace.rounds.length-1;
    const strip=el('round-strip');
    el('round-picker').replaceChildren(...trace.rounds.map((row,i)=>{
      const label=row.decision?.label??(row.prediction?'已返回轨迹':'正在推理');
      let button=strip.children[i];
      if(!button){
        button=document.createElement('button');button.type='button';
        const number=document.createElement('span');
        number.textContent='第 '+(i+1)+' 轮 · '+formatElapsed(roundTime(row));
        button.append(number,document.createElement('strong'));
        button.onclick=()=>chooseRound(i);strip.append(button);
      }
      const motion=row.motion;
      button.lastChild.textContent=row.engine==='agent'?label
        : Number.isInteger(motion?.completed)&&Number.isFinite(motion?.odometry)
        ? motion.completed+' 点 · '+motion.odometry+' cm'
        : row.decision?.preview?'观察 · '+row.prediction.points.length+' 点':label;
      button.title='第 '+(i+1)+' 轮 · '+label;
      return new Option('第 '+(i+1)+' 轮',String(i));
    }));
    showRound();
    updateHistoryStats();
  }finally{
    if(traceLoading===key)traceLoading=null;
  }
}

const runFormat=new Intl.DateTimeFormat('zh-CN',{
  timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false,
});
const historyStates={finished:'已完成',stopped:'手动停止',blocked:'已中止'};
function renderRunList(){
  el('history-count').hidden=!runs.length;
  el('history-count').textContent=String(runs.length);
  el('library-count').textContent=runs.length+' 趟';
  el('history-empty').hidden=Boolean(runs.length);
  el('run-list').replaceChildren(...runs.map(run=>{
    const item=document.createElement('button');
    item.className='run-card';
    item.type='button';
    item.dataset.run=run.id;
    item.setAttribute('aria-pressed',String(run.id===reviewRun));
    const cover=document.createElement('div');
    cover.className='run-cover';
    if(Number.isInteger(run.cover)){
      const photo=document.createElement('img');
      photo.alt='';
      photo.loading='lazy';
      photo.src='/api/trace/'+run.id+'/'+run.cover+'.jpg';
      cover.append(photo);
    }
    const copy=document.createElement('div');
    copy.className='run-card-copy';
    const moment=document.createElement('time');
    moment.dateTime=new Date(run.started*1000).toISOString();
    moment.textContent=runFormat.format(run.started*1000);
    const goal=document.createElement('strong');
    goal.textContent=run.goal||'导航任务';
    const meta=document.createElement('span');
    meta.textContent=[historyStates[run.state],run.roundCount+' 轮',run.thirdView?'双视角':run.recording?.url?'有录像':''].filter(Boolean).join(' · ');
    copy.append(moment,goal,meta);
    item.append(cover,copy);
    item.onclick=()=>showRun(run.id);
    return item;
  }));
}
function showHistorySelection(){
  const row=selectedRun();
  el('run-overview').hidden=!row||!historyView;
  el('rounds').hidden=historyView&&!row;
  for(const item of el('run-list').children){
    item.setAttribute('aria-pressed',String(item.dataset.run===reviewRun));
  }
  replay.select(historyView?row:null);
  if(!row)return;
  el('history-date').textContent=runFormat.format(row.started*1000);
  el('history-planner').textContent=[lanes[row.planner]?.label,runModes[row.mode]].filter(Boolean).join(' · ');
  el('history-status').textContent=historyStates[row.state]||'已归档';
  el('history-status').dataset.state=row.state;
  el('history-goal').textContent=row.goal||'导航任务';
  el('history-summary').textContent=row.detail||'';
  el('history-rounds').textContent=String(row.roundCount);
  updateHistoryStats();
}
function showRun(id){
  const changed=reviewRun!==id;
  reviewRun=id;
  if(id)lastReview=id;
  showHistorySelection();
  if(changed){
    roundIndex=-1;
    showRound();
  }
  syncTrace().catch(error=>{
    if(id&&reviewRun===id)el('history-summary').textContent=error.message;
  });
}
function selectView(){
  historyView=location.hash==='#history'||location.hash==='#rounds';
  el('workbench').dataset.view=historyView?'history':'live';
  el('tab-live').setAttribute('aria-current',historyView?'false':'page');
  el('tab-history').setAttribute('aria-current',historyView?'page':'false');
  el('page-title').textContent=historyView?'任务历史':'视觉导航';
  el('page-description').textContent=historyView
    ? '回看每一轮看到的画面、模型给出的轨迹，以及 BENI 实际执行的动作。'
    : '看实时主摄、设定任务，并检查每轮预测和执行。';
  el('live-camera').hidden=historyView;
  el('mission').hidden=historyView;
  el('activity').hidden=historyView;
  el('history-library').hidden=!historyView;
  if(historyView){
    showRun(runs.some(run=>run.id===lastReview)?lastReview:runs[0]?.id??'');
  }else{
    showRun('');
  }
}
async function syncRuns(version){
  if(runsLoading||runsVersion===version)return;
  runsLoading=true;
  try{
    const response=await fetch('/api/history');
    if(!response.ok)return;
    runs=(await response.json()).runs;
    runsVersion=version;
    renderRunList();
    if(historyView)showRun(selectedRun()?.id??runs[0]?.id??'');
  }finally{runsLoading=false}
}
function chooseRound(index){
  if(!Number.isInteger(index)||index<0||index>=trace.rounds.length)return;
  followLatest=false;
  roundIndex=index;
  showRound();
  if(reviewRun)replay.seek(roundTime(trace.rounds[index]));
}
window.addEventListener('hashchange',selectView);
el('round-scrub').oninput=()=>chooseRound(Number(el('round-scrub').value));
el('round-picker').onchange=()=>chooseRound(Number(el('round-picker').value));
el('round-prev').onclick=()=>chooseRound(roundIndex-1);
el('round-next').onclick=()=>chooseRound(roundIndex+1);
el('round-live').onclick=()=>{
  followLatest=true;
  roundIndex=trace.rounds.length-1;
  showRound();
};

async function health(){
  const revision=linkRevision;
  try{
    const info=await (await fetch('/api/status')).json();
    if(revision!==linkRevision)return;
    live=info.live;sdkIssue=info.issue;device=info;
    showMission(info.mission);
    currentTrace={id:info.traceId,version:info.traceVersion};
    syncRuns(info.historyVersion??0).catch(()=>{});
    if(!historyView)syncTrace().catch(()=>{});
    el('health').textContent=live?'BENI 在线 · '+info.ip:info.linkMode==='connecting'?'正在连接 BENI':'BENI 未连接';
    el('health').title=info.issue||'SDK 会话已建立';
    const range=info.distance;
    const distance=Number.isFinite(range)&&range!==65535?range+' cm':'未取得';
    el('telemetry').textContent=info.issue||
      ('设备回报'+(info.avoidance?'已生效':'未生效')+' · '+distance);
    el('chassis-speed').hidden=!live||!Number.isFinite(info.velocity);
    el('chassis-speed').textContent=Number.isFinite(info.velocity)?'底盘速度 '+info.velocity+' cm/s':'';

    if(linkSubmitted&&info.linkMode!=='connecting'){
      linkSubmitted=false;
      if(live)connectionFeedback('已连接，可以关闭窗口并启动导航。');
    }
  }catch{
    if(revision!==linkRevision)return;
    live=false;device={sdkAvailable:false};el('health').textContent='导航服务离线';
    el('chassis-speed').hidden=true;
  }finally{
    el('health').classList.toggle('live',live);controls();setTimeout(health,1200);
  }
}
new ResizeObserver(()=>{
  const row=trace.rounds[roundIndex];
  drawPath(el('round-path'),row?.prediction?.points??[],row?.decision?.waypoint);
}).observe(el('round-path'));
setInterval(()=>{if(!document.hidden)send({op:'ping'})},700);
let liveImageUrl='';
async function refreshCameraFrame(){
  const revision=linkRevision;
  try{
    if(live&&device.preview&&!historyView&&!document.hidden){
      const response=await fetch('/api/device/frame');
      if(response.ok){
        const image=await response.blob();
        if(revision===linkRevision&&live&&device.preview&&!historyView&&!document.hidden){
          const url=URL.createObjectURL(image);
          const frame=el('live-frame');
          frame.src=url;
          frame.hidden=false;
          el('live-empty').hidden=true;
          if(liveImageUrl)URL.revokeObjectURL(liveImageUrl);
          liveImageUrl=url;
        }
      }
    }
  }catch{}finally{setTimeout(refreshCameraFrame,190)}
}
selectView();connect();health();controls();refreshCameraFrame();
