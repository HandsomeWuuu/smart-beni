import React from "react";
import {AbsoluteFill, Img, OffthreadVideo, staticFile, useCurrentFrame, useVideoConfig} from "remotion";
import {ReplayGuide} from "./replay-guide";
import record from "../replay-record.json";
import alignedTimeline from "../timeline-v4.json";

const ui={
  ink:"#f8f6ff", dim:"#b9b4d0", dark:"#171327", panel:"#211b35", line:"#403858",
  violet:"#cbbaff", mint:"#93efd6", amber:"#ffc786",
};
const font='"PingFang SC","Hiragino Sans GB","Microsoft YaHei", sans-serif';
const number='"Menlo", "Courier New", monospace';
const asset=name=>staticFile("footage/"+name);
const fixed=(value, digits=1)=>value.toFixed(digits);

function clock(time){
  const tenths=Math.max(0, Math.floor((time+.001)*10));
  const elapsed=Math.floor(tenths/10);
  return Math.floor(elapsed/60)+":"+String(elapsed%60).padStart(2,"0")+"."+tenths%10;
}

const rounds=record.rounds.map(row=>{
  let end=0;
  const segments=row.segments.map(segment=>{
    end+=segment.seconds;
    return {...segment,end};
  });
  return {...row,segments,planSeconds:end};
});

function modelState(time){
  const index=rounds.findLastIndex(row=>time>=row.time);
  if(index<0)return { index,point:-1,phase:"规划并等待首轮取帧" };
  const row=rounds[index];
  const executionTime=time-row.time-row.predictionMs/1000;
  if(executionTime<0)return {index,row,point:-1,phase:"LightNav 推理中",inferring:true};
  const point=row.segments.findIndex(item=>executionTime<item.end);
  if(point>=0)return {index,row,point,segment:row.segments[point],phase:"本轮计划执行"};
  return {index,row,point:-1,phase:"已收到执行回报",hasReceipt:true};
}

function LaneHeader({title,tag,time,duration,done=false,note}){
  return <div style={{
    display:"flex",alignItems:"center",justifyContent:"space-between",gap:10,
    height:49,padding:"0 15px",position:"relative",background:"#211a34",
  }}>
    <div style={{display:"flex",alignItems:"center",gap:9,fontSize:22,fontWeight:720,whiteSpace:"nowrap"}}>
      {title}
      {tag&&<span style={{fontWeight:550,fontSize:16,color:ui.dim}}>{tag}</span>}
    </div>
    <div style={{fontFamily:number,fontSize:17,color:done?ui.mint:ui.violet,whiteSpace:"nowrap"}}>
      {note??(done?"已播完":clock(time))} / {clock(duration)}
    </div>
    <div style={{position:"absolute",bottom:0,left:0,right:0,height:2,background:ui.line}}>
      <div style={{height:"100%",width:(Math.min(1,time/duration)*100)+"%",background:ui.violet}}/>
    </div>
  </div>;
}

const panel={
  border:"1px solid "+ui.line,borderRadius:17,overflow:"hidden",background:ui.panel,
};
const mediaStyle={
  display:"block",width:"100%",height:"100%",objectFit:"contain",
};
function Clip({file,title,tag,time,duration,width,height,poster,graphicsOnly,waiting=false,holding=false}){
  const done=time>=duration;
  return <div style={{...panel,width}}>
    <LaneHeader title={title} tag={tag} time={Math.min(time,duration)} duration={duration} done={done}
      note={waiting?"待起点":holding?`停帧 ${clock(time)}`:undefined}/>
    <div style={{height,background:"#0c0a14",display:"grid",placeItems:"center"}}>
      {waiting?<span style={{color:ui.dim,fontSize:24}}>等待第三视角起点</span>
      :graphicsOnly?null:done&&poster
        ? <Img src={asset(poster)} style={mediaStyle}/>
        : <OffthreadVideo src={asset(file)} playbackRate={1} muted style={mediaStyle}/>}
    </div>
  </div>;
}

function alignedField(frame, fps){
  const {delayFrames,holds}=alignedTimeline.alignment;
  let source=frame-delayFrames;
  if(source<0)return {time:0,waiting:true,holding:false};
  for(const {sourceFrame,frames} of holds){
    if(source<sourceFrame)break;
    if(source<sourceFrame+frames)return {time:(sourceFrame-1)/fps,waiting:false,holding:true};
    source-=frames;
  }
  return {time:source/fps,waiting:false,holding:false};
}

function RoundTimeline({current,time,width=760}){
  const duration=record.onboardDuration;
  const fraction=value=>(Math.min(1,value/duration)*100)+"%";
  return <div style={{...panel,width,marginTop:15,padding:"14px 17px 15px"}}>
    <div style={{display:"flex",justifyContent:"space-between",alignItems:"baseline",color:ui.dim,fontSize:18}}>
      <span style={{fontWeight:700,color:ui.ink}}>主摄任务时间线</span><span>完整录像 · {clock(duration)}</span>
    </div>
    <div style={{position:"relative",height:51,margin:"15px 18px 0 0"}}>
      <div style={{position:"absolute",top:10,left:0,right:0,height:3,borderRadius:2,background:ui.line}}/>
      <div style={{position:"absolute",top:10,left:0,width:fraction(time),height:3,background:ui.violet}}/>
      {rounds.map((row,i)=><div key={row.time} style={{
        position:"absolute",left:fraction(row.time),top:3,transform:"translateX(-50%)",
        display:"grid",justifyItems:"center",gap:5,fontFamily:number,fontSize:17,fontWeight:700,
        color:i===current?ui.mint:ui.dim,
      }}>
        <div style={{height:16,width:16,borderRadius:9,border:"2px solid currentColor",
          background:i===current?ui.mint:ui.panel}}/>{String(i+1).padStart(2,"0")}
      </div>)}
      <div style={{position:"absolute",left:fraction(time),top:0,height:22,width:2,background:ui.ink}}/>
    </div>
  </div>;
}

const origin={x:281,y:322};
const scale=168;
const project=([front,left])=>[origin.x-left*scale,origin.y-front*scale];
function TrajectoryPlot({row,point,hasReceipt,inferring}){
  const points=row?.points??[];
  const screenPoints=points.map(project);
  const target=points.at(-1);
  const active=screenPoints[point];
  const base=[[origin.x,origin.y],...screenPoints].map(([x,y])=>x+","+y).join(" ");
  const past=screenPoints.slice(0,hasReceipt?points.length:Math.max(0,point))
    .map(([x,y])=>x+","+y).join(" ");
  return <svg viewBox="0 0 562 358" width="100%" height="348" role="img" aria-label="LightNav 预测路径，机身坐标">
    <rect width="562" height="358" rx="14" fill="#141323"/>
    {[-1.5,-1.25,-1,-.75,-.5,-.25,0,.25,.5,.75,1,1.25,1.5].map(left=>{
      const [x]=project([0,left]);
      return <line key={left} x1={x} x2={x} y1="18" y2="339"
        stroke={left===0?"#51496d":"#2c2942"} strokeWidth={left===0?1.4:1}/>;
    })}
    {[0,.25,.5,.75,1,1.25,1.5,1.75].map(front=>{
      const [,y]=project([front,0]);
      return <line key={front} y1={y} y2={y} x1="18" x2="544" stroke="#2c2942"/>;
    })}
    <text x="20" y="30" fill={ui.dim} fontSize="18">前方</text>
    <text x="523" y="32" fill={ui.dim} fontSize="17" textAnchor="end">每格 0.25 m</text>
    <text x="20" y="334" fill={ui.dim} fontSize="17">机身坐标</text>
    <path d={`M${origin.x} ${origin.y-8}l-6 13h12z`} fill="#ded7ff"/>
    {points.length===0
      ? <text x="281" y="167" fill={ui.dim} fontSize="22" textAnchor="middle">
        {inferring?"LightNav 正在推理":"等待第一轮轨迹"}
      </text>
      : <>
        <polyline points={base} fill="none" stroke={ui.violet} opacity=".78" strokeWidth="3.5" strokeLinejoin="round"/>
        {past&&<polyline points={origin.x+","+origin.y+" "+past} fill="none"
          stroke={ui.mint} strokeWidth="4" strokeLinejoin="round"/>}
        {screenPoints.map(([x,y],i)=><circle key={i} cx={x} cy={y} r="4" fill={i<point||hasReceipt?ui.mint:ui.violet}/>)}
        {target&&<g transform={`translate(${project(target)[0]},${project(target)[1]}) rotate(${-target[2]*180/Math.PI})`}>
          <path d="M0 -19l-6 10 4 -2v9h4v-9l4 2z" fill={ui.amber}/>
        </g>}
        {active&&<g>
          <circle cx={active[0]} cy={active[1]} r="11" fill={ui.amber} opacity=".2"/>
          <circle cx={active[0]} cy={active[1]} r="6" fill={ui.amber}/>
        </g>}
      </>}
  </svg>;
}

function Stick({label,value,color}){
  const magnitude=Number.isFinite(value)?(value-1000)/20:0;
  const left=Math.min(50,50+magnitude);
  return <div style={{background:"#1a162c",border:"1px solid "+ui.line,borderRadius:10,padding:"9px 12px",minWidth:0}}>
    <div style={{display:"flex",justifyContent:"space-between",gap:4,color:ui.dim,fontSize:17}}>
      {label}<strong style={{fontFamily:number,color:ui.ink,fontSize:23}}>{value??"—"}</strong>
    </div>
    <div style={{position:"relative",background:"#3a324f",height:5,marginTop:7,borderRadius:3}}>
      <div style={{position:"absolute",left:"50%",top:-3,height:11,width:1,background:"#bfb2d9"}}/>
      {magnitude!==0&&<div style={{position:"absolute",left:left+"%",height:5,width:Math.abs(magnitude)+"%",background:color,borderRadius:3}}/>}
    </div>
  </div>;
}

function StatusPanel({state,time,guided}){
  const {row,index,point,phase,segment,hasReceipt,inferring}=state;
  const reportedRound=rounds.findLastIndex(entry=>time>=entry.time+entry.predictionMs/1000+entry.planSeconds);
  const reported=rounds[reportedRound];
  const completed=reported?.receipt.completed;
  const result=reported
    ? [
      [Number.isInteger(completed)?completed+"/"+reported.points.length:"—","回报点数"],
      [Number.isFinite(reported.receipt.seconds)?fixed(reported.receipt.seconds,2)+" s":"—","执行耗时"],
      [Number.isFinite(reported.receipt.odometry)?fixed(reported.receipt.odometry,1)+" cm":"—","里程回报"],
    ] : [["—","回报点数"],["—","执行耗时"],["—","里程回报"]];
  return <div style={{...panel,width:608,padding:"15px 19px 17px"}}>
    <div style={{display:"flex",alignItems:"baseline",justifyContent:"space-between",gap:6,marginBottom:10}}>
      <strong style={{fontSize:23}}>{guided?"LightNav-0.5":"LightNav"} 预测轨迹</strong>
      <span style={{color:ui.violet,fontSize:17}}>{row?"第 "+(index+1)+" / "+rounds.length+" 轮":"等待首轮"}</span>
    </div>
    <TrajectoryPlot row={inferring?null:row} point={point} hasReceipt={hasReceipt} inferring={inferring}/>
    <div style={{display:"flex",alignItems:"baseline",justifyContent:"space-between",gap:8,margin:"8px 0 9px"}}>
      <strong style={{fontSize:23}}>SDK 动作输出</strong>
      <span style={{fontSize:17,color:hasReceipt?ui.mint:ui.dim}}>{phase}</span>
    </div>
    <div style={{display:"flex",alignItems:"center",justifyContent:"space-between",minHeight:26,color:ui.dim,fontSize:17}}>
      <span>{row&&!inferring?`${guided?"请求往返":"模型耗时"} ${row.predictionMs} ms`:"等待导航任务返回轨迹"}</span>
      <span>{segment?`计划点 ${point+1} / ${row.segments.length} · ${fixed(segment.seconds,2)} s`:"摇杆中位 1000"}</span>
    </div>
    <div style={{display:"grid",gridTemplateColumns:"1fr 1fr",gap:8,margin:"7px 0 12px"}}>
      <Stick label="前后杆" value={segment?.forward} color={ui.mint}/>
      <Stick label="转向杆" value={segment?.turn} color={ui.amber}/>
    </div>
    <div style={{paddingTop:9,borderTop:"1px solid "+ui.line,fontSize:16,color:ui.dim,marginBottom:4}}>
      {reported?"最近回报 · 第 "+(reportedRound+1)+" 轮":"等待首次执行回报"}
    </div>
    <div style={{display:"grid",gridTemplateColumns:"1fr 1fr 1.15fr",gap:8}}>
      {result.map(([amount,label])=><div key={label}>
        <div style={{fontFamily:number,fontSize:22,color:reported?ui.mint:ui.dim}}>{amount}</div>
        <div style={{color:ui.dim,fontSize:16}}>{label}</div>
      </div>)}
    </div>
  </div>;
}

export function FullReplay({graphicsOnly=false,single=false,aligned=false,guided=false}){
  const {fps}=useVideoConfig();
  const frame=useCurrentFrame();
  const time=frame/fps;
  const field=aligned?alignedField(frame,fps):{time};
  const state=modelState(time);
  return <AbsoluteFill style={{
    background:"radial-gradient(ellipse at 55% 5%,#34264c,transparent 73%), "+ui.dark,
    color:ui.ink,fontFamily:font,padding:"39px 47px",overflow:"hidden",
  }}>
    <header style={{height:128,display:"flex",alignItems:"flex-start",justifyContent:"space-between"}}>
      <div>
        <div style={{color:ui.violet,fontSize:22,fontWeight:680,marginBottom:4}}>Beni · 自由探索导航</div>
        <div style={{fontSize:52,fontWeight:780,letterSpacing:-2,lineHeight:1.14}}>完整任务回放</div>
      </div>
      <div style={{display:"flex",alignItems:"center",gap:14,marginTop:28}}>
        {!single&&<span style={{color:ui.dim,fontSize:20}}>{aligned?"双机位 · 按路标对齐":"两路独立录像"}</span>}
        <strong style={{padding:"8px 17px",border:"1px solid #625383",borderRadius:20,color:ui.violet,fontSize:24}}>
          1× 原速 · 无倍速
        </strong>
      </div>
    </header>
    <div style={{display:"grid",gridTemplateColumns:single?"1120px 608px":"760px 375px 608px",gap:24,alignItems:"start"}}>
      <section>
        <Clip file="onboard.mp4" title="Beni 主摄" tag="历史任务" time={time} duration={record.onboardDuration}
          width={single?1120:760} height={single?650:568} graphicsOnly={graphicsOnly}/>
        <RoundTimeline current={state.index} time={time} width={single?1120:760}/>
      </section>
      {!single&&<section>
        <Clip file="field.mp4" title="第三视角" tag="现场" {...field} duration={record.fieldDuration}
          width={375} height={663} poster="field-end.jpg" graphicsOnly={graphicsOnly}/>
        <p style={{color:ui.dim,fontSize:18,margin:"12px 2px 0"}}>{aligned?"门槛、转弯、亮砖入口 · 分段对齐":"现场录像 · 独立时间轴"}</p>
      </section>}
      <section>
        <StatusPanel state={state} time={time} guided={guided}/>
        <p style={{color:ui.dim,fontSize:17,margin:"12px 2px 0",lineHeight:1.45}}>
          轨迹和杆量取自主摄任务归档，时间按轮次估算。
        </p>
      </section>
    </div>
    {guided&&<ReplayGuide time={time}/>}
    <footer style={{
      display:"flex",position:"absolute",left:47,right:47,bottom:25,
      gap:10,justifyContent:"space-between",color:ui.dim,fontSize:19,
    }}>
      <span>任务目标 · 找到茶水间，在门前停下</span>
      <span>主摄任务归档 · {record.run}{time>record.onboardDuration-.35&&record.state==="blocked"?" · 已中止":""}</span>
    </footer>
  </AbsoluteFill>;
}

export function FieldReplay({graphicsOnly=false}){
  const {fps}=useVideoConfig();
  const time=useCurrentFrame()/fps;
  return <AbsoluteFill style={{
    background:"radial-gradient(ellipse at 78% 50%,#3a2b51,transparent 72%), "+ui.dark,
    color:ui.ink,fontFamily:font,overflow:"hidden",
  }}>
    <div style={{position:"absolute",left:110,top:320}}>
      <div style={{color:ui.violet,fontSize:29,fontWeight:650,marginBottom:18}}>Beni · 自由探索导航</div>
      <div style={{fontSize:91,fontWeight:770,letterSpacing:-4}}>现场第三视角</div>
      <p style={{fontSize:29,color:ui.dim,margin:"12px 0 26px"}}>跟拍录像 · 完整播放</p>
      <strong style={{padding:"9px 17px",border:"1px solid #625383",borderRadius:20,color:ui.violet,fontSize:24}}>
        1× 原速 · 无倍速
      </strong>
    </div>
    <div style={{position:"absolute",left:1212,top:87}}>
      <Clip file="field.mp4" title="第三视角" tag="现场" time={time} duration={record.fieldDuration}
        width={476} height={842} graphicsOnly={graphicsOnly}/>
    </div>
  </AbsoluteFill>;
}
