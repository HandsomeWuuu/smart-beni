import React from "react";
import {
  AbsoluteFill, Audio, Composition, Easing, Img, OffthreadVideo,
  Sequence, interpolate, registerRoot, staticFile, useCurrentFrame,
} from "remotion";
import timeline from "../timeline.json";
import fullTimeline from "../timeline-v2.json";
import separateTimeline from "../timeline-v3.json";
import alignedTimeline from "../timeline-v4.json";
import {FieldReplay, FullReplay} from "./full-replay";

const FONT = '"PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif';
const ease = Easing.bezier(.2,.78,.25,1);
const move = (frame, range, value) => interpolate(frame, range, value, {
  extrapolateLeft:"clamp", extrapolateRight:"clamp", easing:ease,
});
const file = (name) => staticFile("footage/" + name);
const C = {
  night:"#19142b", lilac:"#bbb0ff", paper:"#f5f2fc", ink:"#241b3b",
  muted:"#635676", white:"#fff", darkTeal:"#122830", mint:"#a9edd9",
};

function Text({kicker, title, detail, light=false, width=800, top=285}){
  const frame=useCurrentFrame();
  return <div style={{
    position:"absolute",left:110,top,width,fontFamily:FONT,
    color:light?C.ink:C.white,
    opacity:move(frame,[0,12],[0,1]), transform:"translateY("+move(frame,[0,23],[25,0])+"px)",
  }}>
    <div style={{fontSize:29,fontWeight:620,color:light?"#5541b6":C.lilac,marginBottom:27}}>{kicker}</div>
    <div style={{fontSize:92,letterSpacing:-4,lineHeight:1.12,fontWeight:760,whiteSpace:"pre-line"}}>{title}</div>
    <div style={{fontSize:36,lineHeight:1.47,whiteSpace:"pre-line",marginTop:27,color:light?C.muted:"#e1d9ee"}}>{detail}</div>
  </div>;
}

function MediaPanel({name, video=false, start=0, label, x, y, width, height, color="#090811", fit="cover"}){
  const frame=useCurrentFrame(), travel=move(frame,[0,24],[32,0]);
  const media={height:"100%",width:"100%",objectFit:fit,display:"block"};
  return <div style={{
    position:"absolute",left:x,top:y,width,height,overflow:"hidden",borderRadius:26,
    background:color,boxShadow:"0 22px 72px rgba(16,8,36,0.35)",outline:"1px solid #ffffff22",
    transform:"translateY("+travel+"px)",opacity:move(frame,[0,11],[0,1]),
  }}>
    {video ? <OffthreadVideo src={file(name)} trimBefore={start} playbackRate={1} muted style={media}/> : <Img src={file(name)} style={media}/>}
    {label ? <div style={{
      position:"absolute",top:22,left:22,background:"#151123de",color:"#fff",
      padding:"9px 17px",borderRadius:13,fontSize:25,fontWeight:620,
    }}>{label}</div> : null}
  </div>;
}

function Backdrop({base=C.night, glow="#7653bc58", children}){
  return <AbsoluteFill style={{
    background:`radial-gradient(ellipse at 83% 48%, ${glow}, transparent 63%), ${base}`,
    overflow:"hidden",fontFamily:FONT,color:C.white,
  }}>{children}</AbsoluteFill>;
}

function FieldShot({start, kicker, title, detail, close=false}){
  return <Backdrop base={close?"#20172b":C.night} glow={close?"#945f5a58":"#8a6bff55"}>
    <MediaPanel name="field.mp4" video start={start} label="第三视角 · 现场实拍" x={1166} y={50} width={613} height={980}/>
    <Text kicker={kicker} title={title} detail={detail} width={1010} top={close?314:302}/>
    <div style={{position:"absolute",left:110,bottom:75,width:64,height:5,borderRadius:4,background:C.lilac}}/>
  </Backdrop>;
}

function Intent({name="Beni"}){
  return <Backdrop base={C.paper} glow="#d8cafe">
    <Text kicker="导航指令" title={`给 ${name}\n一个目标`} detail={"例如：找到茶水间，\n在门前停下。"} light/>
    <MediaPanel name="task.png" x={1140} y={105} width={536} height={870} color="#fff" fit="contain"/>
  </Backdrop>;
}

function Agent({model="LightNav"}){
  const frame=useCurrentFrame();
  return <Backdrop glow="#7654c768">
    <Text kicker="Agent" title={"先拆任务，\n再开始探索"} detail={"把总目标拆成带停止条件的\n局部导航指令。"} width={765}/>
    <div style={{
      position:"absolute",left:938,top:237,width:797,opacity:move(frame,[9,22],[0,1]),
      transform:"translateY("+move(frame,[9,30],[32,0])+"px)"
    }}>
      <div style={{fontSize:25,fontWeight:650,color:C.lilac,marginBottom:17}}>送给 {model} 的指令 · 实际记录</div>
      <div style={{borderLeft:"5px solid #beb1ff",paddingLeft:32,fontSize:38,lineHeight:1.4,color:"#faf6ff"}}>
        Explore the visible indoor space, using the forward camera to look for a pantry; when the pantry is visible,
        approach it and stop directly in front of it.
      </div>
    </div>
  </Backdrop>;
}

function Trajectory({model="LightNav"}){
  return <Backdrop base={C.paper} glow="#ddd0fd">
    <Text kicker={model} title={"看主摄，\n预测下一段"} detail={"把当前画面和局部指令\n转换成机器人坐标下的轨迹。"} light width={620} top={270}/>
    <MediaPanel name="round.png" x={736} y={208} width={1098} height={690} fit="contain" color="#fff"/>
  </Backdrop>;
}

function Loop(){
  return <Backdrop base={C.darkTeal} glow="#4d98624a">
    <Text kicker="逐轮更新" title={"执行一段，\n再看新画面"} detail={"每一轮重新取帧，\n让模型继续朝目标推进。"} width={730}/>
    <MediaPanel name="onboard.mp4" video start={1134} label="BENI 主摄 · 历史任务" x={842} y={171} width={950} height={736} fit="contain"/>
  </Backdrop>;
}

function Review(){
  return <Backdrop base={C.paper} glow="#d7c6fb">
    <Text kicker="任务历史" title={"每一轮，\n都能回看"} detail={"主摄输入、模型轨迹、\nSDK 执行回报。"} light width={585}/>
    <MediaPanel name="history.png" x={669} y={113} width={1180} height={900} fit="contain" color="#fff"/>
  </Backdrop>;
}

const views = {
  hook:()=> <FieldShot start={26} kicker="真机演示" title={"Beni\n自由探索导航"} detail="Agent × LightNav"/>,
  intent:Intent,
  agent:Agent,
  trajectory:Trajectory,
  execute:()=> <FieldShot start={611} kicker="BENI SDK" title={"把轨迹\n变成动作"} detail={"按点下发前进和转向，\n由 Beni 执行。"}/>,
  loop:Loop,
  review:Review,
  close:()=> <FieldShot start={1201} kicker="Beni 自由探索导航" title={"给它一个目标。"} detail="Agent × LightNav × BENI SDK" close/>,
};

const fullViews={
  ...views,
  hook:()=> <FieldShot start={26} kicker="真机演示" title={"Beni\n自由探索导航"} detail="Agent × LightNav"/>,
  intent:()=> <Intent name="Beni"/>,
  execute:()=> <FieldShot start={611} kicker="BENI SDK" title={"把轨迹\n变成动作"} detail={"逐点下发前进和转向，\n由 Beni 执行。"}/>,
  "full-replay":FullReplay,
  close:()=> <FieldShot start={1201} kicker="Beni · 自由探索导航" title="给它一个目标。" detail="Agent × LightNav × BENI SDK" close/>,
};

const separateViews={
  ...fullViews,
  "full-main":({graphicsOnly})=><FullReplay single graphicsOnly={graphicsOnly}/>,
  "full-field":FieldReplay,
};
const alignedViews={
  ...fullViews,
  "full-replay":({graphicsOnly})=><FullReplay aligned graphicsOnly={graphicsOnly}/>,
};

const guidedViews={
  ...alignedViews,
  hook:()=> <FieldShot start={26} kicker="Agent × LightNav-0.5" title="Smart Beni"
    detail={<span style={{fontSize:46,lineHeight:1.4}}>扔掉你的遥控器和人物跟随，<br/><strong>让 Beni 自主探索！</strong></span>}/>,
  agent:()=> <Agent model="LightNav-0.5"/>,
  trajectory:()=> <Trajectory model="LightNav-0.5"/>,
  "full-replay":({graphicsOnly})=><FullReplay aligned guided graphicsOnly={graphicsOnly}/>,
  close:()=> <FieldShot start={1201} kicker="Beni · 自由探索导航" title="给它一个目标。" detail="Agent × LightNav-0.5 × BENI SDK" close/>,
};

function Film({full=false,graphicsOnly=false,separate=false,aligned=false,guided=false}){
  const edit=aligned?alignedTimeline:separate?separateTimeline:full?fullTimeline:timeline;
  const shots=guided?guidedViews:aligned?alignedViews:separate?separateViews:full?fullViews:views;
  return <AbsoluteFill style={{background:C.night}}>
    {!graphicsOnly&&<Audio src={file(aligned?"soundtrack-v4.wav":separate?"soundtrack-v3.wav":full?"soundtrack-v2.wav":"soundtrack.wav")}/>}
    {edit.shots.map(({id,startFrame,endFrame})=>{
      const Shot=shots[id];
      return <Sequence key={id} name={id} from={startFrame} durationInFrames={endFrame-startFrame}>
        <Shot graphicsOnly={graphicsOnly}/>
      </Sequence>;
    })}
  </AbsoluteFill>;
}

registerRoot(()=> <>
  <Composition id="BeniExplorer" component={Film} width={1920} height={1080} fps={30} durationInFrames={900}/>
  <Composition id="BeniExplorerFull" component={Film} defaultProps={{full:true}} width={1920} height={1080}
    fps={fullTimeline.fps} durationInFrames={fullTimeline.shots.at(-1).endFrame}/>
  <Composition id="BeniExplorerFullLayers" component={Film} defaultProps={{full:true,graphicsOnly:true}}
    width={1920} height={1080} fps={fullTimeline.fps} durationInFrames={fullTimeline.shots.at(-1).endFrame}/>
  <Composition id="BeniExplorerSeparateLayers" component={Film} defaultProps={{full:true,graphicsOnly:true,separate:true}}
    width={1920} height={1080} fps={separateTimeline.fps} durationInFrames={separateTimeline.shots.at(-1).endFrame}/>
  <Composition id="BeniExplorerGuidedLayers" component={Film} defaultProps={{full:true,graphicsOnly:true,aligned:true,guided:true}}
    width={1920} height={1080} fps={alignedTimeline.fps} durationInFrames={alignedTimeline.shots.at(-1).endFrame}/>
  <Composition id="BeniExplorerAlignedLayers" component={Film} defaultProps={{full:true,graphicsOnly:true,aligned:true}}
    width={1920} height={1080} fps={alignedTimeline.fps} durationInFrames={alignedTimeline.shots.at(-1).endFrame}/>
</>);
