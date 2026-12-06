import React from "react";
import cues from "../replay-guide.json";
import record from "../replay-record.json";

// Rectangles follow the aligned 1920 × 1080 edit. The two camera outlines
// sit outside their FFmpeg inserts so the border stays visible after export.
const regions={
  main:[43,163,768,627], field:[827,163,383,721], path:[1244,175,579,402],
  latency:[1247,622,306,38], action:[1242,577,583,150], receipt:[1245,732,578,98],
  timeline:[44,798,766,129],
};
const colors={main:"#c6b2ff",path:"#c6b2ff",latency:"#99ead9",field:"#c6b2ff",action:"#ffc58b",receipt:"#99ead9",timeline:"#c6b2ff"};

function ActionExample({cue,color}){
  const step=record.rounds[cue.round-1].segments[cue.point-1];
  return <>
    <svg width="66" height="52" viewBox="0 0 66 52" aria-label="向右前方行驶">
      <path d="M9 46 C9 23 25 13 52 10 M41 4 L55 10 L45 22" fill="none" stroke={color} strokeWidth="5" strokeLinecap="round" strokeLinejoin="round"/>
    </svg>
    <strong style={{fontSize:26}}>前进并右转</strong>
    <span>第 {cue.round} 轮 · 第 {cue.point} 点</span>
    <span style={{color:"#fff"}}>前后杆 {step.forward} · 转向杆 {step.turn} · 保持 {step.seconds.toFixed(2)} s</span>
  </>;
}

export function ReplayGuide({time}){
  const cue=cues.find(item=>time>=item.start&&time<item.end);
  if(!cue)return null;
  const opacity=Math.max(0,Math.min(1,(time-cue.start)/.18,(cue.end-time)/.22));
  const [left,top,width,height]=regions[cue.target];
  const color=colors[cue.target];
  return <div style={{position:"absolute",inset:0,opacity,pointerEvents:"none"}}>
    <div style={{position:"absolute",left,top,width,height,borderRadius:14,
      border:"3px solid "+color,boxSizing:"border-box",boxShadow:"0 0 14px "+color+"44"}}/>
    <div style={{position:"absolute",left:48,right:82,bottom:69,height:68,display:"flex",
      alignItems:"center",gap:24,padding:"0 24px",borderLeft:"5px solid "+color,borderRadius:9,
      background:"#292238",fontSize:25,color:"#eae6f4"}}>
      <strong style={{color,fontSize:26}}>{cue.label}</strong>
      <div style={{width:1,height:30,background:"#625670"}}/>
      {cue.target==="action"?<ActionExample cue={cue} color={color}/>:cue.detail}
    </div>
  </div>;
}
