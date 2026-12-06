function createReplay(el, refreshRuns){
  const main=el('replay-main');
  const third=el('replay-third');
  const offset=el('third-offset');
  const linked=el('sync-videos');
  const feedback=el('third-feedback');
  const fileInput=el('third-file');
  const add=el('third-add');
  let selected=null, pendingSeek=null;
  const uploading=new Set();

  function report(message='', error=false){
    feedback.hidden=!message;
    feedback.textContent=message;
    feedback.classList.toggle('error',error);
  }

  function source(video, url){
    if(url===(video.getAttribute('src')??''))return;
    video.pause();
    if(url)video.src=url;
    else video.removeAttribute('src');
    video.load();
  }

  function select(run){
    const changed=run?.id!==selected?.id;
    if(changed){
      pendingSeek=null;
      report();
      try{offset.value=localStorage.getItem('beni-video-offset:'+run?.id)??'0'}
      catch{offset.value='0'}
    }
    selected=run;
    el('replay').hidden=!run;
    const mainUrl=run?.recording?.url??'', thirdUrl=run?.thirdView??'';
    source(main,mainUrl);
    source(third,thirdUrl);
    main.hidden=!mainUrl;
    third.hidden=!thirdUrl;
    el('replay-main-empty').hidden=Boolean(mainUrl);
    el('replay-third-empty').hidden=Boolean(thirdUrl);
    el('history-video').hidden=!mainUrl;
    if(mainUrl)el('history-video').href=mainUrl;
    el('replay-sync').hidden=!(mainUrl&&thirdUrl);
    add.hidden=Boolean(thirdUrl);
    add.disabled=Boolean(run&&uploading.has(run.id));
    add.textContent=add.disabled?'正在添加…':'添加第三视角';
    el('replay-note').textContent=mainUrl
      ? run.recording.startedAt?'选择轮次可跳到主摄录像的对应时间。':'选择轮次可跳到主摄录像的估算时间。'
      : '添加现场视频后，可以与上方的逐轮记录对照。';
  }

  function align(force=false){
    if(!linked.checked||main.hidden||third.hidden||!Number.isFinite(third.duration))return;
    const time=main.currentTime+(Number(offset.value)||0);
    const bounded=Math.min(third.duration,Math.max(0,time));
    if(force||Math.abs(third.currentTime-bounded)>.2)third.currentTime=bounded;
    if(main.paused||time<0||time>=third.duration)third.pause();
    else if(third.paused){
      third.muted=true;
      third.play().catch(()=>{});
    }
  }
  function seek(time){
    if(main.hidden)return;
    if(!Number.isFinite(main.duration)){
      pendingSeek=time;
      return;
    }
    pendingSeek=null;
    main.currentTime=Math.min(time,main.duration);
    align(true);
  }
  main.onloadedmetadata=()=>{
    if(pendingSeek!==null)seek(pendingSeek);
  };
  main.onseeking=()=>align(true);
  main.ontimeupdate=()=>align();
  main.onplay=()=>align(true);
  main.onpause=()=>align();
  third.onloadedmetadata=()=>align(true);
  for(const [video,label] of [[main,'主摄录像'],[third,'第三视角']]){
    video.onerror=()=>{
      if(!video.hidden)report(label+'无法在当前浏览器播放。',true);
    };
  }
  linked.onchange=()=>align(true);
  offset.onchange=()=>{
    try{if(selected)localStorage.setItem('beni-video-offset:'+selected.id,offset.value)}catch{}
    align(true);
  };
  add.onclick=()=>fileInput.click();
  fileInput.onchange=async()=>{
    const file=fileInput.files[0], run=selected;
    fileInput.value='';
    if(!file||!run||uploading.has(run.id))return;
    const extension=(file.name.match(/\.[^.]+$/)?.[0]??'').toLowerCase();
    uploading.add(run.id);
    select(run);
    report('正在把 '+file.name+' 保存到本机…');
    try{
      const reply=await fetch('/api/history/'+run.id+'/third-view?format='+encodeURIComponent(extension),{
        method:'PUT',body:file,
      });
      const result=await reply.json();
      if(!reply.ok)throw Error(result.error||'视频未能添加');
      if(selected?.id===run.id){
        select({...selected,thirdView:result.url});
        report('第三视角已添加');
      }
      refreshRuns();
    }catch(error){
      if(selected?.id===run.id)report(error.message,true);
    }finally{
      uploading.delete(run.id);
      if(selected?.id===run.id)select(selected);
    }
  };
  return {select,seek};
}
