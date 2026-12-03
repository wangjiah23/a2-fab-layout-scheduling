'use strict';
let liveJob=null, sending=false;
const finished=status=>['completed','failed'].includes(status);
const isJobId=id=>typeof id==='string'&&/^[0-9a-f]{40}$/.test(id);
function rememberJob(key,id){
  const url=new URL(location.href);
  if(id)url.searchParams.set(key,id);else url.searchParams.delete(key);
  history.replaceState(null,'',url);
}
function jobDownload(label,url){
  const a=el('a','toolbtn',label);a.href=url;a.download='';return a;
}
function jobDownloads(){
  const host=$('jobDownloads');host.replaceChildren();host.hidden=!result?.job;
  if(!host.hidden){
    const base='/api/jobs/'+result.job+'/';
    host.append(jobDownload('下载布局与回放 JSON',base+'result.json'),jobDownload('下载仿真输入 ZIP',base+'simulation-input.zip'));
  }
}
function onlineView(host){
  const s=chosen().scene, factory=chosenFactory(), card=el('div','solve-pane');
  const count=fmt(factory.plant.slots.length);
  card.append(el('h2','','起始布局'),el('p','muted',s.initial_layout?'已载入 '+count+' 台设备的起始机位。':'使用 '+factory.title+' 的 '+count+' 个原始机位，可导入该厂区的其他摆放方案。'));
  const input=el('input');input.type='file';input.accept='.csv,.json';input.hidden=true;
  const change=btn('导入起始布局',()=>input.click(),'outline');
  function setLayout(rows,label){
    const next={...s};if(rows)next.initial_layout=rows;else delete next.initial_layout;
    chooseCase(caseForScene(next,label),'rl');showTab('online');
  }
  input.onchange=async()=>{
    const f=input.files[0],seq=++importSerial;if(!f)return;
    try{const rows=await readInitial(f,factory);if(seq===importSerial)setLayout(rows,f.name);}
    catch(err){message('导入起始布局失败。'+err.message,true);}
  };
  const layoutTools=el('div','tools');layoutTools.append(change,input);
  layoutTools.append(btn('下载原厂布局 CSV',()=>download(factory.factory_id+'_layout.csv',asCsv(factory.plant.slots,['equipment_name','tool_group','bay','x','y','width','height']),'text/csv;charset=utf-8')));
  if(s.initial_layout)layoutTools.append(btn('恢复原厂布局',()=>setLayout(null,chosen().label)));
  card.append(layoutTools,el('h2','','生产场景'),el('p','',chosen().label+' · '+s.demands.length+' 种产品 · '+fmt(sceneFacts(s).lots,3)+' lot'));
  card.append(el('p','muted','服务按同一份订单评估输入布局和 PPO 候选，推荐运输成本较低的方案。完成后可回放选中候选的每一步放置。'));
  if(!factory.has_checkpoint)card.append(el('p','muted','当前厂区需要先训练模型。“在线训练”完成后可选择“用此权重推理”。'));
  const bar=el('div','tools');bar.id='jobActions';
  bar.append(btn('开始推理',()=>submitJob(),'primary'));
  if(trainingOptions)bar.append(btn('训练新模型',()=>showTab('trainonline'),'outline'));
  bar.append(el('div','tools'));card.append(bar);host.append(card);refreshRun();
}
function refreshRun(){
  const bar=$('jobActions');if(!bar)return;
  const start=bar.firstElementChild,dynamic=bar.lastElementChild;
  start.disabled=inferenceBusy()||!chosenFactory().has_checkpoint;
  start.textContent=sending?'正在提交…':'开始推理';
  dynamic.replaceChildren();
  if(liveJob){
    const labels={running:liveJob.phase||'正在准备模型',queued:liveJob.queue_position?'排队第 '+liveJob.queue_position+' 位':'已进入求解队列',completed:'求解已完成',failed:liveJob.detail||'求解失败'};
    const scope=liveJob.key===sceneKey(chosen().scene)?'当前场景':'上次提交的场景';
    const model=liveJob.trainingId?' · 使用本次训练权重':'';
    const status=el('span','run-status',scope+model+' · '+(liveJob.offline?'正在等待重新连接':labels[liveJob.status]));status.setAttribute('role','status');dynamic.append(status);
    if(liveJob.status==='completed')dynamic.append(btn('查看上次求解',()=>openJobResult(liveJob,false)));
    if(liveJob.offline)dynamic.append(btn('重新连接任务',()=>watchJob(liveJob)));
  }
}
async function apiJSON(response){
  if(!response.ok){
    let d;try{d=await response.json();}catch{}
    throw Error(typeof d?.detail==='string'?d.detail:'服务暂时不可用（HTTP '+response.status+'）。');
  }
  return response.json();
}
const inferenceBusy=()=>sending||!!(liveJob&&!finished(liveJob.status));
async function submitJob(trainingId=null){
  if(inferenceBusy()||(!trainingId&&!chosenFactory().has_checkpoint))return;
  const s=chosen().scene; sending=true;refreshRun();message();
  try{
    const body={schema:'fab-job-v1',method:'rl',scenario:s};
    if(trainingId)body.training_job_id=trainingId;
    const response=await fetch('/api/jobs',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify(body)});
    const item=await apiJSON(response);
    rememberJob('job',item.id);
    watchJob({id:item.id,key:sceneKey(s),status:'queued',trainingId});
  }catch(err){message(err.message,true);}finally{sending=false;refreshRun();}
}
async function openJobResult(job,auto){
  try{
    const response=await fetch('/api/jobs/'+job.id+'/result.json');
    if(!response.ok)throw Error('本次结果暂时无法读取。');
    const file=new File([await response.blob()],'PPO 求解结果.json',{type:'application/json'});
    if(auto&&(tab!=='online'||job.key&&job.key!==sceneKey(chosen().scene)))return;
    await importResult(file,auto,job.id);
  }catch(err){message(err.message,true);}
}
async function restoreJob(id){
  const seq=importSerial;
  try{
    const request=await apiJSON(await fetch('/api/jobs/'+id+'/request.json',{cache:'no-store'}));
    if(seq!==importSerial||liveJob)return;
    const scene=normalizeScene(request.scenario);
    chooseCase(caseForScene(scene,'已提交场景'),'rl');
    watchJob({id,key:sceneKey(scene),status:'queued',trainingId:request.training_job_id});
  }catch(err){message('恢复任务失败。'+err.message,true);}
}
async function watchJob(job){
  liveJob=job;job.offline=false;refreshRun();
  try{
    while(liveJob===job){
      const next=await apiJSON(await fetch('/api/jobs/'+job.id,{cache:'no-store'}));
      const changed=job.status!==next.status||job.phase!==next.phase||job.queue_position!==next.queue_position;
      if(liveJob!==job)return;
      Object.assign(job,next,{queue_position:next.queue_position,phase:next.phase});if(changed)refreshRun();
      if(job.status==='completed'){refreshTraining();await openJobResult(job,true);return;}
      if(job.status==='failed'){refreshTraining();message(job.detail,true);return;}
      await new Promise(resolve=>setTimeout(resolve,1800));
    }
  }catch(err){job.offline=true;job.detail=err.message;message('暂时无法读取任务。可重新连接或重新打开本页。'+err.message,true);refreshRun();}
}
