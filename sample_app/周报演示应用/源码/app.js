'use strict';
let hosted=false;
const baseline=normalizeScene(DB.scene),changed=normalizeScene(DB.changed);
const baselineKey=sceneKey(baseline),externalRegistry=new Map();
const trainingCheckpoint='9c9e8b61db495f98ec0ab3e1f7746863591718ace88c0b5c74cfc4d994e4c432';
const cases=new Map([
  ['baseline',{label:'LVHM · 全厂基准',scene:baseline}],
  ['local',{label:'A2 / A3 · 局部验证',local:true,scene:baseline}],
  ['changed',{label:'LVHM · 产品配比变化',scene:changed}]
]);
const methodsFor=c=>c.standalone?[]:c.local?['milp']:c.scene.factory_id===defaultFactoryId?['heuristic_lp','rl']:['rl'];
const methodLabel=id=>Object.hasOwn(names,id)?names[id]:'外部求解结果';
const grade=n=>n===undefined?'—':Number(n).toFixed(2);
const initialResult={
  kind:'e3',title:'全厂设备布局',method:'heuristic_lp',source:'第七周 · E3 全厂启发式实验',
  plant:DB.plant,scene:baseline,before:DB.plant.slots,after:DB.e3.layout.map(r=>({...r,area:factoryFor().slotByName.get(r.equipment_name).area})),metrics:DB.e3.metrics
};
const rlResult={kind:'rl',title:'Double DQN 训练与布局回放',method:'rl',source:'期中汇报 · 原槽位 Double DQN',scene:baseline};
function localRow(s,original){
  const group=original?s.original_group:s.optimized_group;
  return {equipment_name:original?s.old_equipment:s.new_equipment,tool_group:group,area:familyArea(group),
    bay:s.bay,x:s.position_x,y:s.position_y,width:s.width,height:s.height,slot_name:s.slot_name};
}
const ls=DB.local.summary;
const localResult={kind:'local',title:'A2 / A3 区域布局',method:'milp',local:true,plant:DB.plant,scene:baseline,
  source:'第六周 · A2 / A3 区域 MILP',before:DB.local.slots.map(s=>localRow(s,true)),after:DB.local.slots.map(s=>localRow(s,false)),
  metrics:{reference_cost:ls.reference_affected_cost,optimized_cost:ls.objective,cost_reduction_pct:ls.improvement_local*100,elapsed_sec:ls.solver_seconds}};
let currentCase='baseline',method='heuristic_lp',result=initialResult,tab='map',cleanup=null,focused='',counter=0,importSerial=0;
const chosen=()=>cases.get(currentCase);
const chosenFactory=()=>factoryFor(chosen().scene?.factory_id);
function registryId(s,m){return m+'|'+sceneKey(s);}
function findResult(c,m){
  if(c.standalone)return c.result;
  if(c.local)return m==='milp'?localResult:null;
  const bound=externalRegistry.get(registryId(c.scene,m));if(bound)return bound;
  if(sceneKey(c.scene)===baselineKey)return m==='heuristic_lp'?initialResult:m==='rl'?rlResult:null;
  return null;
}
function message(text='',error=false){const box=$('message');box.textContent=text;box.classList.toggle('error',error);box.hidden=!text;}
function modal(title,content){
  $('dialogTitle').textContent=title;$('dialogBody').replaceChildren();
  if(typeof content==='function')content($('dialogBody'));else $('dialogBody').append(content);
  if(!$('dialog').open)$('dialog').showModal();
}
function section(body,title,text){body.append(el('h3','',title),el('p','',text));}
function fact(key,value){const row=el('div');row.append(el('span','',key),el('b','',value));return row;}
function firstTab(r){
  if(!r)return 'pending';
  if(r.selection==='initial')return 'map';
  return r.kind==='rl'||r.replay?'replay':'map';
}
function addCase(key,c){
  cases.set(key,c);$('cases').append(option(key,c.label));return key;
}
function caseForScene(s,label){
  const key=sceneKey(s);
  for(const [id,c] of cases)if(!c.local&&!c.standalone&&sceneKey(c.scene)===key)return id;
  return addCase('user'+(++counter),{label:'导入 · '+label,scene:s});
}
function chooseCase(id,requested=null){
  currentCase=id;$('cases').value=id;const c=chosen(),possible=methodsFor(c);
  method=possible.includes(requested)?requested:possible.includes(method)?method:possible[0]||null;
  result=c.standalone?c.result:null;tab=onlineAvailable()?'online':firstTab(result);focused='';message();render();
}
function showResult(){
  const r=findResult(chosen(),method);
  if(!r){message('此场景与方法尚无归档结果。可导出任务，在外部运行算法后导入结果包。');return;}
  result=r;focused='';tab=firstTab(r);message('已载入'+(r.kind==='external'?'外部导入':'项目归档')+'结果。');render();
}
function switches(){
  const c=chosen(),host=$('methods');host.replaceChildren();
  for(const m of methodsFor(c)){
    const available=!!findResult(c,m),row=el('label','method'+(method===m?' active':''));
    const radio=el('input');radio.type='radio';radio.name='method';radio.checked=method===m;radio.value=m;
    radio.onchange=()=>{method=m;result=null;tab=onlineAvailable()?'online':'pending';focused='';message();render();};
    row.append(radio,el('span','',methodLabel(m)),el('small','',hosted&&m==='rl'&&!c.local&&chosenFactory().online?'在线求解':available?'已归档':'待求解'));host.append(row);
  }
  if(c.standalone)host.append(el('p','muted','独立布局文件'));
  const saved=findResult(c,method);
  $('loadResult').disabled=!saved||!!c.standalone;
  $('loadResult').textContent=saved?.kind==='rl'?'查看历史 Double DQN':saved?.job?'查看本次结果':saved?'查看离线结果  →':'暂无离线结果';
  $('rlRemote').hidden=!onlineAvailable();
  $('exportJob').hidden=!!(c.standalone||c.local);$('showInputs').disabled=!!c.standalone;
  $('inputFacts').replaceChildren();
  if(c.standalone){$('inputFacts').append(fact('文件类型','独立布局'),fact('设备数',fmt(c.result.after.length)));return;}
  if(c.local){$('inputFacts').append(fact('研究区域','A2 / A3'),fact('局部设备位','48'),fact('区域加工工序','59'));return;}
  const f=sceneFacts(c.scene);$('inputFacts').append(fact('生产设备',fmt(chosenFactory().plant.slots.length)+' 台'),fact('计划周期',fmt(c.scene.horizon_min/1440,2)+' 天'),fact('产品 / 路线数',c.scene.demands.length+' / '+f.routes),fact('需求合计',fmt(f.lots,3)+' lot'));
}
function metric(label,value,unit='',featured=false){
  const m=el('div','metric'+(featured?' featured':'')),b=el('b','',value);
  if(unit)b.append(el('small','',unit));m.append(el('label','',label),b);return m;
}
function metrics(){
  const box=$('kpis'),c=chosen();box.replaceChildren();
  if(!result){
    const f=sceneFacts(c.scene);box.append(metric(c.local?'局部设备位':'生产设备',fmt(c.local?48:chosenFactory().plant.slots.length),'台',true),metric('产品需求',fmt(f.lots,3),'lot'),metric(c.local?'区域加工工序':'路线加工工序',fmt(c.local?59:f.steps),'道'),metric('有效产能系数',fmt(c.scene.effective_time_fraction*100,2),'%'));return;
  }
  const r=result,m=r.metrics||{};
  if(r.kind==='rl'){
    const get=e=>DB.rl.curve.find(p=>p[0]===e)[1].toFixed(2);
    box.append(metric('第 95 轮成本降幅',get(95),'%',true),metric('第 295 轮成本降幅',get(295),'%'),metric('评估记录',DB.rl.curve.length,'次'),metric('全厂设备','1,068','台'));return;
  }
  if(r.local){box.append(metric('区域相关成本降幅',m.cost_reduction_pct.toFixed(2),'%',true),metric('区域机位','48','个'),metric('设备组变化的机位','6','个'),metric('区域加工工序','59','道'));return;}
  if(m.optimized_cost!==undefined){
    const objective=m.cost_reduction_pct===undefined?metric('推荐运输成本',fmt(m.optimized_cost,2),'',true):metric(r.selection?'推荐方案成本降幅':'运输成本降幅',grade(m.cost_reduction_pct),'%',true);
    box.append(objective,metric('布局设备',fmt(r.after.length),'台'));
    if(m.moved!==undefined)box.append(metric(r.selection?'推荐搬迁设备':'调整机位的设备',fmt(m.moved),'台'));
    if(m.elapsed_sec!==undefined)box.append(metric(r.replay?'推理及 LP 耗时':'离线求解耗时',grade(m.elapsed_sec),'秒'));
  }else{
    box.append(metric('导入设备',fmt(r.after.length),'台',true),metric('文件中的 Bay',new Set(r.after.map(e=>e.bay).filter(Boolean)).size,'个'),
      metric('文件中的设备组',new Set(r.after.map(e=>e.tool_group).filter(Boolean)).size,'组'));
  }
}
function resultTabs(){
  const tabs=layoutTabs();
  if(onlineAvailable()){
    if(trainingOptions)tabs.unshift(['trainonline','在线训练']);
    tabs.unshift(['online','在线推理']);
  }
  return tabs;
}
function onlineAvailable(){return hosted&&method==='rl'&&!chosen().local&&!chosen().standalone&&chosenFactory().online;}
function layoutTabs(){
  const c=chosen(),r=result;if(!r)return [['pending','场景状态'],['inputs','输入数据']];
  if(r.kind==='rl')return [['replay','布局回放'],['chart','训练评估'],['inputs','输入数据']];
  const list=[['map',r.selection?'推荐布局':'布局视图'],['table','设备明细']];
  if(r.replay)list.push(['replay','PPO 候选回放']);
  if(r.candidates?.some(c=>c.checkpoint_sha256===trainingCheckpoint))list.push(['training','PPO 训练曲线']);
  if(r.local)list.push(['flow','加工与物流']);
  if(r.metrics?.reference_cost!==undefined||r.metrics?.optimized_cost!==undefined)list.push(['metrics','指标对照']);
  if(!c.standalone)list.push(['inputs','输入数据']);return list;
}
function showMetrics(host,r){
  const m=r.metrics,local=!!r.local,top=el('div','viewtop');
  top.append(el('b','toolbar-title',local?'区域相关运输成本':'全厂运输成本'),el('span','preset-tag',r.selection?'同一订单 · 成本越低越好':'模型目标值'));host.append(top);
  const bars=el('div','costbars');
  const showCandidate=r.selection&&m.policy_cost!==undefined;
  const multiple=r.candidates?.length>1;
  const policyLabel=multiple?'最佳 PPO 候选':'PPO 候选';
  const entries=showCandidate?[['输入布局','reference_cost'],[policyLabel,'policy_cost']]:[['参考布局','reference_cost'],['优化布局','optimized_cost']];
  const scale=Math.max(...entries.map(([,key])=>m[key]||0))||1;
  for(const [label,k] of entries){
    const row=el('div','barrow'),track=el('div','bartrack'),bar=el('i'),v=el('b','',m[k]===undefined?'未提供':fmt(m[k],2));
    bar.style.width=m[k]===undefined?'0':Math.max(0,m[k]/scale*100)+'%';
    const selected=showCandidate?k===(r.selection==='initial'?'reference_cost':'policy_cost'):k==='optimized_cost';
    if(selected)bar.className='opt';
    track.append(bar);row.append(el('span','',label+(showCandidate&&selected?'（推荐）':'')),track,v);bars.append(row);
  }host.append(bars);
  if(multiple){
    host.append(el('h3','table-title certificate-title','本次评估的 '+r.candidates.length+' 个 PPO 候选'));
    const choices=r.candidates.map(c=>{
      const relative=m.reference_cost>0?(100*(1-c.cost/m.reference_cost)).toFixed(2)+'%':'—';
      return [candidateName(c),fmt(c.cost,2),relative,c.selected_for_replay?'本次回放':'—'];
    });
    host.append(simpleTable(['策略与动作选择','运输 LP 成本','相对输入降幅','回放'],choices));
  }
  const rows=[];
  if(r.selection)rows.push(['推荐布局运输成本',fmt(m.optimized_cost,2),r.selection==='initial'?'保留输入布局':'采用 PPO 候选的设备组布局']);
  if(showCandidate&&m.reference_cost>0){
    const difference=100*(m.policy_cost/m.reference_cost-1);
    const change=difference>0?'增加 ':difference<0?'降低 ':'';
    rows.push([policyLabel+'相对输入',change+grade(Math.abs(difference))+'%',multiple?'按本场景 LP 成本选出的候选':'两份布局使用同一订单和运输 LP']);
  }
  if(m.reference_cost!==undefined&&m.optimized_cost!==undefined)rows.push(['运输成本减少量',fmt(m.reference_cost-m.optimized_cost,2),'使用实验记录中的原始目标单位']);
  if(m.cost_reduction_pct!==undefined)rows.push(['相对参考布局降幅',grade(m.cost_reduction_pct)+'%',local?'仅统计受区域决策影响的成本':'相对该次实验的参考布局']);
  if(r.selection&&m.changed_group_slots!==undefined)rows.push(['候选换组机位',fmt(m.changed_group_slots)+' 个','同一物理机位上的设备组相对输入发生变化']);
  if(r.selection&&m.policy_moved!==undefined)rows.push(['候选移动设备',fmt(m.policy_moved)+' 台','PPO 回放中设备编号相对输入更换机位']);
  if(r.selection&&m.moved!==undefined)rows.push(['推荐搬迁设备',fmt(m.moved)+' 台','实施推荐布局时需更换机位的设备编号数']);
  if(r.replay)rows.push(['实际放置',fmt(r.replay.rows.length)+' 步',fmt(r.replay.rows.length-r.replay.automatic.size)+' 步策略决策，'+fmt(r.replay.automatic.size)+' 步自动放置']);
  if(r.device)rows.push(['策略推理设备',r.device,'运行策略网络时使用的计算设备']);
  if(r.trainingJobId)rows.push(['策略权重来源','工作台训练 · '+r.trainingJobId.slice(0,6),'由本次选中的训练任务生成']);
  if(m.lp_count!==undefined)rows.push([r.replay?'终局 LP 评估':'LP 调用次数',fmt(m.lp_count)+' 次','本次求解记录']);
  if(m.elapsed_sec!==undefined)rows.push([r.replay?'推理及 LP 耗时':'离线求解耗时',grade(m.elapsed_sec)+' 秒',local?'MILP 主求解阶段':'来自本次运行记录']);
  if(r.replay&&!r.certificates&&m.global_relative_gap_bound!==undefined)rows.push(['终局 LP 相对间隙上界',(m.global_relative_gap_bound*100).toExponential(2)+' %','固定布局下运输分配成本的最优性证书']);
  if(r.replay&&!r.certificates&&m.primal_infeasibility!==undefined)rows.push(['终局 LP 可行性残差',String(m.primal_infeasibility),'求解器报告的最大原始不可行量']);
  host.append(simpleTable(['指标','数值','口径'],rows));
  if(r.trainingJobId&&trainingOptions&&onlineAvailable()){
    host.append(btn('查看该权重的训练记录',()=>{
      showTab('trainonline');openTraining(r.trainingJobId);
    }));
  }
  if(r.certificates){
    host.append(el('h3','table-title certificate-title','固定布局的运输 LP 证书'));
    const values=[['输入布局',r.certificates.input],['PPO 候选',r.certificates.policy]];
    host.append(simpleTable(['布局','成本下界','成本上界','相对间隙上界','可行性残差'],values.map(([label,q])=>[label,fmt(q.lower_bound,4),fmt(q.upper_bound,4),(q.relative_gap_bound*100).toExponential(2)+' %',String(q.primal_infeasibility)])));
  }
  if(r.kind==='e3')host.append(el('p','details-caption','工厂轨道显示可用运输网络。本次 E3 归档含最终布局和汇总指标；逐工序加工与运输分配可在 A2 / A3 局部案例查看。'));
}
function showTab(id,focus=''){
  if(cleanup){cleanup();cleanup=null;}
  tab=id;focused=focus;
  if(trainingOptions){
    const params=new URLSearchParams(location.search);
    if(id==='trainonline'){
      rememberJob('view','training');
      if(trainingSelection)rememberJob('training',trainingSelection);
    }else if(params.get('view')==='training')rememberJob('view',null);
  }
  const c=chosen(),r=result,tabHost=$('tabs'),host=$('view');tabHost.replaceChildren();host.replaceChildren();
  for(const [k,label] of resultTabs()){
    const item=btn(label,()=>showTab(k),k===id?'on':'');item.setAttribute('aria-current',k===id?'page':'false');tabHost.append(item);
  }
  const expand=btn('放大视图',toggleExpanded,'expand-view');expand.id='expandView';expand.title='展开以便投影，按 Esc 返回';tabHost.append(expand);syncExpanded();
  const online=id==='online'||id==='trainonline';
  $('rlRemote').hidden=online||!onlineAvailable();
  $('loadResult').className=onlineAvailable()?'outline wide':'primary wide';
  $('title').textContent=id==='trainonline'?'全厂 PPO 训练':id==='online'?'全厂布局推理':r?r.title:c.local?'A2 / A3 区域场景':c.label.replace(/^LVHM · /,'').replace(/^导入 · /,'')+' · 场景输入';
  $('footerContext').textContent=r&&!online?'来源 · '+r.source:'当前场景 · '+c.label+'  /  '+methodLabel(method);
  $('source').hidden=!r||online;$('kpis').hidden=online;
  if(id==='online')onlineView(host);
  else if(id==='trainonline')cleanup=trainingView(host);
  else if(id==='map')cleanup=makeMap(host,r,focus);
  else if(id==='table')layoutTable(host,r,n=>showTab('map',n));
  else if(id==='replay'){
    if(r.candidates?.length>1)host.append(el('p','placement-action','本次回放为 '+candidateName(r.candidates.find(c=>c.selected_for_replay))+'。服务按运输 LP 成本从 '+r.candidates.length+' 个 PPO 候选中选出该布局。'));
    if(r.selection==='initial')host.append(el('p','placement-action','本次推荐保留输入布局。下图回放 PPO 实际生成的候选，可在“指标对照”比较两者成本。'));
    if(r.selection==='policy'&&r.policy)host.append(el('p','placement-action','回放按 PPO 实际选出的设备编号执行。推荐布局保留同组同尺寸设备的可用原机位，以减少实施搬迁。'));
    cleanup=r.replay?makeMap(host,r,'',r.replay):replayView(host);
  }
  else if(id==='chart')cleanup=chartView(host);
  else if(id==='training')cleanup=archivedTrainingChart(host);
  else if(id==='flow')localFlow(host);
  else if(id==='metrics')showMetrics(host,r);
  else if(id==='inputs')inputView(host,c.scene,!!c.local);
  else{
    const ready=!!findResult(c,method);
    const box=callout(host,ready?'这组输入已有离线结果':'这组输入尚无求解记录',
      ready?'已匹配当前工厂、产品需求与工艺路线。载入后可查看此次实验的方案。':(onlineAvailable()?'点击在线求解，即可按本次输入计算。':'可将该场景导出给线下求解程序，获得结果后通过“导入布局结果”查看。'));
    box.append(btn(onlineAvailable()?'在线求解':ready?'载入并展示结果':'导出本场景任务',onlineAvailable()?()=>showTab('online'):ready?showResult:exportJob));
    inputView(host,c.scene,!!c.local);
  }
}
function syncExpanded(){
  const b=$('expandView');if(!b)return;
  const enlarged=document.body.classList.contains('enlarged');
  b.textContent=enlarged?'退出放大  ×':'放大视图  ⤢';b.setAttribute('aria-pressed',String(enlarged));
}
function toggleExpanded(){document.body.classList.toggle('enlarged');syncExpanded();}
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&document.body.classList.contains('enlarged')&&!$('dialog').open)toggleExpanded();});
function render(){
  const c=chosen(),r=result;switches();metrics();
  $('context').textContent=c.standalone?'外部文件  /  布局查看':(chosenFactory().title+'  /  '+(c.local?'区域验证':'全厂规划'));
  showTab(tab,focused);jobDownloads();
}
function exportJob(){
  const c=chosen();if(!c.scene||c.local)return;
  const body={schema:'fab-job-v1',method,scenario:c.scene};
  download('离线任务_'+method+'.json',JSON.stringify(body,null,2),'application/json');
  message('已导出当前场景与方法。离线任务采用固定工厂的既有路线编号，新增路线随任务提供。');
}
function guide(){
  modal('使用指南',body=>{
    section(body,'查看归档','选择求解方法后点“查看离线结果”，可查看已有启发式实验或第 95 轮设备放置回放。');
    section(body,'运行全厂 PPO','导入生产场景，按需更换起始布局，点击“开始推理”。服务按本次订单评估输入布局和 PPO 候选的运输成本。打开“指标对照”可查看每个候选的成绩，再回放选中候选的真实动作。');
    if(trainingOptions)section(body,'训练和使用新模型','打开“在线训练”，选择轮数后点击“开始训练”。训练完成后，点击“用此权重推理”即可在当前场景生成布局，也可以从训练记录恢复原训练场景。');
    section(body,'切换厂区和生产输入','通过“生产场景”选择厂区。每个厂区有自己的设备清单、机位与有向轨道。可导入场景 XLSX、CSV、JSON 或 SMT2020 order.txt。带厂区编号的 JSON 可直接选择已经安装的厂区。');
    body.append(btn('下载基准场景 XLSX',()=>downloadTemplate('baseline')),btn('下载配比变化 XLSX',()=>downloadTemplate('changed')));
    if(hosted)body.append(jobDownload('下载 SMT2020 订单 TXT','/api/templates/order.txt'));
    section(body,'查看外部布局','CSV 至少提供 equipment_name、x、y 三列。可补充 tool_group、bay、width、height。含 layout.csv 和同目录 summary.json 或 e3_summary.json 的 ZIP 也可导入。');
    section(body,'关联新的离线计算','JSON 结果包用 schema=fab-result-v1，附导出任务中的 scenario、method，以及本厂完整的 layout 和可选 metrics。导入后，本次打开应用期间可以通过同一场景与方法重新载入。');
    body.append(btn('下载示例布局 CSV',()=>download('03_启发式全厂布局.csv',b64Bytes(DB.rawCsv),'text/csv')),btn('下载示例结果包 JSON',()=>download('04_启发式离线结果包.json',JSON.stringify({schema:'fab-result-v1',scenario:baseline,method:'heuristic_lp',metrics:DB.e3.metrics,layout:DB.e3.layout}),'application/json')));
  });
}
function sourceInfo(){
  const r=result;if(!r)return;
  modal('结果来源',body=>{
    section(body,r.source,r.kind==='e3'?'week7_heuristic.zip 内的 e3_global/layout.csv 与 e3_summary.json。参考设备位及轨道来自 SMAT2022 LVHM_E。':
      r.kind==='rl'?'A2_期中汇报.pptx 第 19 页原始图表数据与第 20 页第 95 轮布局动画。记录按原顺序抽帧，支持逐段播放。':
      r.local?'week6/MILP交互展示.html 内嵌的机位、加工分配、边界物流及求解汇总。':(r.scene?'文件包含场景、求解方法与完整设备布局，已在本次会话中关联。':'按文件内的设备坐标独立绘制。'));
    if(r.replay)section(body,'推理记录',(r.replay.checkpoint||'PPO 检查点')+' · 第 '+(r.replay.cycle??'—')+' 轮，含 '+r.replay.rows.length+' 次实际放置。指标对照列出输入布局和 PPO 候选各自的运输 LP 成本。');
    else section(body,'求解方式','归档案例在软件外计算。工作台核对输入并展示已有结果。');
    if(r.kind==='e3')section(body,'指标口径','运输成本按原实验的 LP 目标计量，耗时为该次离线求解记录。布局与固定轨道可逐 Bay 查看。');
    if(r.kind==='rl')section(body,'记录范围','评估曲线覆盖第 0 至 295 轮，回放取自第 95 轮。此次归档提供过程图像与评估数据。');
    if(r.local)section(body,'区域边界','以 E1 全厂参考解固定区外边界流量。降幅以受区域调整影响的运输成本为分母。');
  });
}
function downloadTemplate(k){download(k==='changed'?'02_产品配比变化.xlsx':'01_基准生产场景.xlsx',b64Bytes(DB.templates[k]),'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet');}
function downloadCurrentTemplate(){
  const factory=chosenFactory();
  if(factory.factory_id===defaultFactoryId){downloadTemplate('baseline');return;}
  download('生产场景_'+factory.factory_id+'.json',JSON.stringify({schema:'fab-job-v1',method:'rl',scenario:factory.scene},null,2),'application/json');
}
async function importScene(file){
  if(!file)return;const seq=++importSerial;
  try{
    const s=await readSceneFile(file,chosenFactory());if(seq!==importSerial)return;
    const wasTraining=tab==='trainonline';
    const id=caseForScene(s,file.name);chooseCase(id,hosted?'rl':method);
    if(wasTraining&&onlineAvailable())showTab('trainonline');message('已导入 '+file.name+'。');
  }catch(e){if(seq===importSerial)message('导入场景失败。'+e.message,true);}
}
async function importResult(file,autoplay=false,job=null){
  if(!file)return;const seq=++importSerial;
  try{
    const r=await readResultFile(file);if(seq!==importSerial)return;
    if(autoplay&&(tab!=='online'||!onlineAvailable()))return;
    if(job)r.job=job;
    if(r.scene){
      const id=caseForScene(r.scene,file.name);externalRegistry.set(registryId(r.scene,r.method),r);
      chooseCase(id,r.method);result=r;if(r.replay)r.replay.autoplay=autoplay;tab=firstTab(r);render();message(r.replay?'已载入 '+r.replay.rows.length+' 步推理记录。':'已导入 '+file.name+'，完整布局已与该场景和方法关联。');
    }else{
      const id=addCase('file'+(++counter),{standalone:true,label:'布局 · '+file.name,result:r});
      chooseCase(id);message('已导入 '+file.name+'，展示文件内 '+fmt(r.after.length)+' 台设备的坐标。');
    }
    return r;
  }catch(e){if(seq===importSerial)message('导入结果失败。'+e.message,true);}
}
$('cases').onchange=()=>{
  importSerial++;
  const wasTraining=tab==='trainonline';
  chooseCase($('cases').value);
  if(wasTraining&&onlineAvailable())showTab('trainonline');
};
$('rlRemote').onclick=()=>showTab('online');
$('loadResult').onclick=showResult;$('exportJob').onclick=exportJob;$('template').onclick=downloadCurrentTemplate;
$('guide').onclick=guide;$('source').onclick=sourceInfo;$('closeDialog').onclick=()=>$('dialog').close();
$('dialog').onclick=e=>{if(e.target===$('dialog')){const b=$('dialog').getBoundingClientRect();if(e.clientX<b.left||e.clientX>b.right||e.clientY<b.top||e.clientY>b.bottom)$('dialog').close();}};
$('showInputs').onclick=()=>showTab('inputs');
$('uploadScene').onclick=()=>$('sceneFile').click();$('uploadResult').onclick=()=>$('resultFile').click();
$('sceneFile').onchange=e=>{const f=e.target.files[0];e.target.value='';importScene(f);};
$('resultFile').onchange=e=>{const f=e.target.files[0];e.target.value='';importResult(f);};
const drop=$('uploadResult');drop.ondragover=e=>{e.preventDefault();drop.classList.add('drag');};drop.ondragleave=()=>drop.classList.remove('drag');
drop.ondrop=e=>{e.preventDefault();drop.classList.remove('drag');importResult(e.dataTransfer.files[0]);};
async function startWorkbench(){
  if(!['http:','https:'].includes(location.protocol)){render();return;}
  const seq=importSerial,params=new URLSearchParams(location.search),key=params.get('job'),training=params.get('training');
  const showTrainingFirst=params.get('view')==='training'||isJobId(training)&&!isJobId(key);
  message('正在连接求解服务…');
  try{
    const response=await fetch('/api/input-schema',{cache:'no-store',signal:AbortSignal.timeout(6000)});
    const schema=response.ok?await response.json():null;
    hosted=schema?.properties?.schema?.const==='fab-job-v1';
    if(hosted)configureTraining(schema);
  }catch{hosted=false;}
  if(hosted){
    try{
      const response=await fetch('/api/factories',{cache:'no-store',signal:AbortSignal.timeout(6000)});
      const catalog=response.ok?(await response.json()).factories:[];
      for(const raw of catalog??[]){
        try{
          const factory=prepareFactory(raw,true),id=factory.factory_id;
          if(id!==defaultFactoryId&&!factories.has(id)){
            factories.set(id,factory);
            addCase('factory:'+id,{label:factory.title+' · '+fmt(factory.plant.slots.length)+' 台设备',scene:factory.scene});
          }
        }catch(err){console.warn('厂区资料无法载入',err);}
      }
    }catch{}
  }
  if(seq!==importSerial){render();return;}
  message();
  if(hosted){
    document.querySelector('.online').textContent='●  在线工作台';
    chooseCase('baseline','rl');
    if(showTrainingFirst&&trainingOptions)showTab('trainonline');
    if(isJobId(training))openTraining(training,{restoreScene:showTrainingFirst});
    else if(trainingRuns.size)openTraining(trainingRuns.keys().next().value,{remember:showTrainingFirst});
    if(isJobId(key)&&(!showTrainingFirst||!trainingOptions))restoreJob(key);
  }else{
    render();
    if(key||training)message('当前网址无法连接求解服务。可以刷新重试，或导入已下载的结果包查看回放。',true);
  }
}
startWorkbench();
