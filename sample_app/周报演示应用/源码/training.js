'use strict';

let trainingOptions=null, trainingSelection=null, trainingSending=false, trainingWatch=0;
let trainingChart=null, shownTrainingRows=null;
const trainingRuns=new Map();
const trainingHistoryKey='smat-workbench-training-v1';
const trainingFinished=status=>['completed','failed','cancelled'].includes(status);
const trainingURL=id=>'/api/training/'+id;

function configureTraining(schema){
  const options=schema?.['x-workbench-training'];
  if(!options)return;
  const {min_cycles:min,max_cycles:max,default_cycles:initial}=options;
  if(![min,max,initial].every(Number.isInteger)||min<1||initial<min||initial>max)return;
  trainingOptions={min,max,initial};
  try{
    const saved=JSON.parse(localStorage.getItem(trainingHistoryKey)||'[]');
    for(const record of saved.slice(0,12)){
      if(isJobId(record.id)&&typeof record.label==='string'){
        trainingRuns.set(record.id,{id:record.id,label:record.label});
      }
    }
  }catch{}
}

function saveTrainingHistory(){
  const records=[...trainingRuns.values()].slice(0,12).map(({id,label})=>({id,label}));
  try{localStorage.setItem(trainingHistoryKey,JSON.stringify(records));}catch{}
}

function storeTraining(record){
  const previous=[...trainingRuns.values()].filter(item=>item.id!==record.id);
  trainingRuns.clear();
  for(const item of [record,...previous].slice(0,12))trainingRuns.set(item.id,item);
  saveTrainingHistory();
}

function trainingView(host){
  const pane=el('div','solve-pane'),form=el('form','tools training-form');
  const label=el('label','','训练轮数'),cycles=el('input'),start=el('button','primary','开始训练');
  cycles.id='trainingCycles';cycles.name='cycles';cycles.type='number';cycles.required=true;
  Object.assign(cycles,{min:String(trainingOptions.min),max:String(trainingOptions.max),value:String(trainingOptions.initial)});
  label.htmlFor=cycles.id;start.type='submit';start.id='trainingStart';
  form.append(label,cycles,start);
  form.onsubmit=event=>{
    event.preventDefault();
    if(form.reportValidity())submitTraining(Number(cycles.value));
  };
  const {scene,label:sceneLabel}=chosen();
  pane.append(el('h2','','当前训练输入'),el('p','',sceneLabel+' · '+scene.demands.length+' 种产品 · '+fmt(sceneFacts(scene).lots,3)+' lot'),
    el('p','muted',scene.initial_layout?'以导入布局的运输成本为奖励基准。':'以原厂布局的运输成本为奖励基准。'),form);
  const detail=el('div','training-detail'),history=el('div','tools'),overview=el('div'),chart=el('div');
  history.id='trainingHistory';overview.id='trainingOverview';chart.id='trainingChart';
  detail.append(history,overview);
  pane.append(detail);host.append(pane,chart);refreshTraining();
  return ()=>{
    if(trainingChart)trainingChart();
    trainingChart=null;shownTrainingRows=null;
  };
}

function refreshTraining(){
  const overview=$('trainingOverview');
  if(!overview)return;
  const record=trainingRuns.get(trainingSelection),start=$('trainingStart');
  start.disabled=trainingSending;start.textContent=trainingSending?'正在提交…':'开始训练';
  const history=$('trainingHistory');
  let select=$('trainingRunSelect');
  if(trainingRuns.size&&(!select||select.options.length!==trainingRuns.size)){
    const label=el('label','','训练任务');
    select=el('select');select.id='trainingRunSelect';label.htmlFor=select.id;
    select.onchange=()=>openTraining(select.value);
    history.replaceChildren(label,select);
  }
  if(select){
    const options=[...trainingRuns.values()];
    if(options.some((item,i)=>select.options[i]?.value!==item.id||select.options[i]?.textContent!==item.label)){
      select.replaceChildren(...options.map(item=>option(item.id,item.label)));
    }
    if(record)select.value=record.id;
  }
  overview.replaceChildren();
  if(record)trainingStatusView(overview,record);
  const rows=record?.rows;
  if(shownTrainingRows!==rows){
    const chart=$('trainingChart');
    if(trainingChart)trainingChart();
    chart.replaceChildren();
    shownTrainingRows=rows;
    trainingChart=rows?.length?chartView(chart,{rows,filename:'PPO_本次训练采样.csv',caption:'每个点是该轮采样布局相对本次训练输入布局的平均运输成本降幅。'}):null;
  }
}

function trainingStatusView(host,record){
  const labels={
    queued:record.queue_position?'排队第 '+record.queue_position+' 位':'等待训练',
    running:record.phase||'训练中',
    stopping:'正在停止训练…',
    completed:'训练已完成',
    failed:'训练失败',
    cancelled:'训练已停止'
  };
  const status=el('p','training-status',record.connectionError?'暂时无法读取训练状态':labels[record.status]||'正在读取训练任务…');
  status.setAttribute('role','status');
  if(record.cycles)status.append(document.createTextNode(' · '+fmt(record.cycle||0)+' / '+fmt(record.cycles)+' 轮'));
  if(record.episodes)status.append(document.createTextNode(' · '+fmt(record.episodes)+' 份布局'));
  if(record.device)status.append(document.createTextNode(' · '+(record.device==='cuda'?'GPU':'CPU')));
  host.append(status);
  if(record.cycles){
    const progress=el('progress');progress.max=record.cycles;progress.value=record.cycle||0;
    progress.setAttribute('aria-label','训练进度');host.append(progress);
  }
  if(Number.isFinite(record.reference_cost)){
    host.append(el('p','muted','本次训练的输入布局运输成本 '+fmt(record.reference_cost,2)));
  }
  if(record.detail&&record.status==='failed')host.append(el('p','training-error',record.detail));
  if(record.connectionError)host.append(el('p','training-error',record.connectionError));
  if(record.metricsError)host.append(el('p','muted','暂时无法读取训练曲线。可重新连接任务。'));
  const actions=el('div','tools');
  if(record.connectionError||record.metricsError)actions.append(btn('重新连接训练',()=>openTraining(record.id)));
  if(record.status&&!trainingFinished(record.status)&&!record.connectionError){
    const stopping=record.stopping||record.status==='stopping';
    const stop=btn(stopping?'正在停止…':'停止训练',()=>stopTraining(record),'outline');
    stop.disabled=!!stopping;actions.append(stop);
  }
  if(record.scene&&sceneKey(record.scene)!==sceneKey(chosen().scene)){
    actions.append(btn('恢复训练时的场景',()=>{
      chooseCase(caseForScene(record.scene,record.label),'rl');showTab('trainonline');
    }));
  }
  if(record.status==='completed'&&record.checkpoint_ready){
    const infer=btn('用此权重推理',()=>{
      showTab('online');submitJob(record.id);
    },'primary');
    const applies=record.scene?.factory_id===chosen().scene.factory_id;
    infer.disabled=inferenceBusy()||!applies;actions.append(infer);
    host.append(el('p','muted',applies?'推理使用当前选中的生产场景和这次训练生成的权重。':'请恢复训练时的厂区，再使用这份权重。'));
  }
  host.append(actions);
}

async function submitTraining(cycles){
  if(trainingSending)return;
  const {scene,label}=chosen();
  trainingSending=true;refreshTraining();message();
  try{
    const body={schema:'fab-job-v1',method:'rl',scenario:scene,cycles};
    const {id}=await apiJSON(await fetch('/api/training',{
      method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)
    }));
    if(!isJobId(id))throw Error('服务未返回有效任务编号。');
    storeTraining({id,scene,cycles,cycle:0,status:'queued',label:label+' · '+cycles+' 轮 · '+id.slice(0,6)});
    openTraining(id);
  }catch(err){message('提交训练失败。'+err.message,true);}finally{trainingSending=false;refreshTraining();}
}

function trainingMetrics(items){
  if(!Array.isArray(items))throw Error('训练曲线格式无效。');
  const rows=new Map();
  for(const {cycle,episodes,mean_return,mean_cost} of items){
    if(Number.isInteger(cycle)&&cycle>0&&Number.isFinite(mean_return)){
      rows.set(cycle,[cycle,Number.isFinite(episodes)?episodes:null,mean_return,Number.isFinite(mean_cost)?mean_cost:null]);
    }
  }
  return [...rows.values()].sort((a,b)=>a[0]-b[0]);
}

async function openTraining(id,{restoreScene=false,remember=true}={}){
  if(!trainingOptions||!isJobId(id))return;
  let record=trainingRuns.get(id);
  if(!record){
    record={id,label:'训练 '+id.slice(0,6)};
    storeTraining(record);
  }
  const token=++trainingWatch,seq=importSerial;
  trainingSelection=id;if(remember)rememberJob('training',id);
  record.connectionError=null;record.metricsError=false;refreshTraining();
  const current=()=>token===trainingWatch;
  const load=path=>fetch(trainingURL(id)+path,{cache:'no-store',signal:AbortSignal.timeout(12000)}).then(apiJSON);
  try{
    if(!record.scene){
      const request=await load('/request.json');
      if(!current())return;
      record.scene=normalizeScene(request.scenario);record.cycles=request.cycles;
    }
    if(restoreScene&&seq===importSerial&&onlineAvailable()){
      chooseCase(caseForScene(record.scene,'训练场景 '+id.slice(0,6)),'rl');showTab('trainonline');
    }
    while(current()){
      const next=await load('');
      if(!current())return;
      if(record.cycle!==next.cycle||record.status!==next.status||!record.rows||record.metricsError){
        try{
          const rows=trainingMetrics(await load('/metrics.json'));
          if(!current())return;
          record.rows=rows;record.metricsError=false;
        }catch{
          if(!current())return;
          record.metricsError=true;
        }
      }
      Object.assign(record,next,{queue_position:next.queue_position,phase:next.phase,detail:next.detail});
      if(trainingFinished(record.status))record.stopping=false;
      refreshTraining();
      if(trainingFinished(record.status))return;
      await new Promise(resolve=>setTimeout(resolve,2500));
    }
  }catch(err){
    if(!current())return;
    record.connectionError=err.message;refreshTraining();
    if(restoreScene&&tab!=='trainonline')message('恢复训练任务失败。'+err.message,true);
  }
}

async function stopTraining(record){
  if(record.stopping)return;
  record.stopping=true;refreshTraining();
  try{
    await apiJSON(await fetch(trainingURL(record.id)+'/stop',{method:'POST'}));
  }catch(err){record.stopping=false;refreshTraining();message('停止训练失败。'+err.message,true);}
}
