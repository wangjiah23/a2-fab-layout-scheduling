// 一站式晶圆厂布局求解 + 3D 数字孪生平台 · 前端逻辑
import { viewer } from './viewer.js?v=20261211f';

const $ = (id) => document.getElementById(id);
const els = {
  canvas: $('canvas'),
  status: $('status'),
  kpis: $('kpis'),
  // 求解
  orderFile: $('orderFile'), orderName: $('orderName'), pickOrder: $('pickOrder'),
  maxEpochs: $('maxEpochs'), iterPerEpoch: $('iterPerEpoch'), lpEvery: $('lpEvery'),
  warmStart: $('warmStart'), solveBtn: $('solveBtn'),
  progressWrap: $('progressWrap'), progressBar: $('progressBar'), progressStage: $('progressStage'),
  log: $('log'),
  // 导入布局
  layoutFile: $('layoutFile'), importLayoutBtn: $('importLayoutBtn'),
  sampleBtn: $('sampleBtn'),
  // 回放
  playBtn: $('playBtn'), speedSel: $('speedSel'), ohtCount: $('ohtCount'),
  resetCam: $('resetCam'), detailToggle: $('detailToggle'), localDetailToggle: $('localDetailToggle'),
  layoutInfo: $('layoutInfo'),
};

let activeSse = null;

function log(line) {
  els.log.textContent += line + '\n';
  els.log.scrollTop = els.log.scrollHeight;
}
function setProgress(pct, stage) {
  els.progressBar.style.width = Math.max(0, Math.min(100, pct)) + '%';
  els.progressStage.textContent = stage || '';
}
function setStatus(text, ok = true) {
  els.status.textContent = text;
  els.status.className = ok ? 'ok' : 'bad';
}

function parseCSV(text) {
  text = text.replace(/^\uFEFF/, '');
  const lines = text.split(/\r?\n/).filter(l => l.trim().length);
  if (!lines.length) return [];
  const headers = lines[0].split(',').map(h => h.trim());
  const rows = [];
  for (let i = 1; i < lines.length; i++) {
    const vals = lines[i].split(',');
    const o = {};
    headers.forEach((h, j) => { o[h] = (vals[j] || '').trim(); });
    rows.push(o);
  }
  return rows;
}

// 布局行 → 统一格式；x/y 若为毫米则换算为米
function normalizeLayout(rows) {
  return rows.map(r => {
    const name = r.equipment_name || r.equipment;
    let slot = (r.new_slot !== undefined && r.new_slot !== '') ? +r.new_slot
      : ((r.slot_id !== undefined && r.slot_id !== '') ? +r.slot_id : null);
    let x = (r.x !== undefined && r.x !== '') ? +r.x : null;
    let y = (r.y !== undefined && r.y !== '') ? +r.y : null;
    if (x != null && Math.abs(x) > 200) x /= 1000;
    if (y != null && Math.abs(y) > 200) y /= 1000;
    return { equipment_name: name, new_slot: slot, x, y, tool_group: r.tool_group, bay: r.bay };
  }).filter(r => r.equipment_name);
}

function parseLayoutContent(text, isJson) {
  if (isJson) {
    const d = JSON.parse(text);
    const arr = Array.isArray(d) ? d : (d.layout || d.placements || d.equipment || []);
    return normalizeLayout(arr);
  }
  return normalizeLayout(parseCSV(text));
}

async function applyLayout(rows) {
  if (!rows || !rows.length) { setStatus('布局为空或解析失败', false); return; }
  const n = await viewer.loadLayout(rows);
  els.layoutInfo.textContent = `已放置 ${n} 台设备`;
  setStatus(`布局加载完成：${n} 台设备`, true);
  renderKpis(null);
}

function renderKpis(summary) {
  const k = [];
  if (summary) {
    if (summary.reference_cost != null) k.push(['参考成本', Number(summary.reference_cost).toExponential(2)]);
    if (summary.optimized_cost != null) k.push(['优化成本', Number(summary.optimized_cost).toExponential(2)]);
    if (summary.cost_reduction_pct != null) k.push(['成本降幅', summary.cost_reduction_pct + '%']);
    if (summary.moved != null) k.push(['移动设备', summary.moved]);
    if (summary.equipment_count != null) k.push(['设备总数', summary.equipment_count]);
  }
  els.kpis.innerHTML = k.map(([a, b]) => `<div class="kpi"><span>${a}</span><b>${b}</b></div>`).join('');
}

// ------------------------------------------------------------------ 求解
async function startSolve() {
  const file = els.orderFile.files[0];
  if (!file) { setStatus('请先选择订单文件', false); return; }
  setProgress(0, '提交任务');
  els.log.textContent = '';
  log('提交订单：' + file.name);

  const fd = new FormData();
  fd.append('order', file);
  fd.append('max_epochs', els.maxEpochs.value || '20');
  fd.append('iter_per_epoch', els.iterPerEpoch.value || '100');
  fd.append('lp_every', els.lpEvery.value || '20');
  fd.append('warm_start', els.warmStart.checked ? 'true' : 'false');

  els.solveBtn.disabled = true;
  setStatus('求解中…');
  try {
    const res = await fetch('/api/solve', { method: 'POST', body: fd });
    const { run_id } = await res.json();
    listenSolve(run_id);
  } catch (e) {
    setStatus('提交失败：' + e.message, false);
    els.solveBtn.disabled = false;
  }
}

function listenSolve(runId) {
  if (activeSse) activeSse.close();
  const es = new EventSource(`/api/solve/${runId}/events`);
  activeSse = es;
  es.onmessage = async (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.type === 'log') log(msg.line);
    else if (msg.type === 'progress') { if (msg.pct != null) setProgress(msg.pct, msg.stage); if (msg.line) log(msg.line); }
    else if (msg.type === 'error') {
      setStatus('求解失败：' + msg.message, false); els.solveBtn.disabled = false; es.close();
    } else if (msg.type === 'done') {
      setProgress(100, '完成'); log('求解完成。');
      es.close();
      els.solveBtn.disabled = false;
      setStatus('求解完成，加载 3D 布局…');
      await loadSolveResult(runId);
      renderKpis(msg.summary || {});
    }
  };
  es.onerror = () => { /* 忽略断线重连，done/error 已显式关闭 */ };
}

async function loadSolveResult(runId) {
  const [layoutRes, flowsRes] = await Promise.all([
    fetch(`/api/result/${runId}/layout`), fetch(`/api/result/${runId}/flows`)]);
  const layoutJson = await layoutRes.json();
  const flowsJson = await flowsRes.json();
  const rows = normalizeLayout(layoutJson.rows || []);
  await applyLayout(rows);
  const moves = viewer.loadReplay(flowsJson.rows || []);
  if (moves) { setStatus(`求解完成：${rows.length} 台设备，${moves} 条搬运任务`, true); }
}

// ------------------------------------------------------------------ 导入布局
async function importLayout() {
  const file = els.layoutFile.files[0];
  if (!file) { setStatus('请先选择布局文件', false); return; }
  const text = await file.text();
  const isJson = /\.json$/i.test(file.name);
  const rows = parseLayoutContent(text, isJson);
  await applyLayout(rows);
}

// ------------------------------------------------------------------ 示例
async function loadSample() {
  setStatus('加载示例布局…');
  const layoutRows = parseCSV(await fetch('./sample/layout.csv').then(r => r.text()));
  await applyLayout(layoutRows);
  const flows = parseCSV(await fetch('./sample/transport_flow.csv').then(r => r.text()));
  const moves = viewer.loadReplay(flows);
  if (moves) setStatus(`示例加载完成：${moves} 条搬运任务`, true);
}

// ------------------------------------------------------------------ 回放控制
function togglePlay() {
  const active = !viewer.replay.active;
  viewer.setReplayActive(active);
  els.playBtn.textContent = active ? '⏸ 暂停' : '▶ 播放';
}

// ------------------------------------------------------------------ 事件绑定
function bind() {
  els.pickOrder.addEventListener('click', () => els.orderFile.click());
  els.orderFile.addEventListener('change', () => { els.orderName.textContent = els.orderFile.files[0]?.name || '未选择文件'; });
  els.solveBtn.addEventListener('click', startSolve);
  els.importLayoutBtn.addEventListener('click', () => els.layoutFile.click());
  els.layoutFile.addEventListener('change', importLayout);
  els.sampleBtn.addEventListener('click', loadSample);
  els.playBtn.addEventListener('click', togglePlay);
  els.speedSel.addEventListener('change', () => viewer.setSpeed(+els.speedSel.value));
  els.ohtCount.addEventListener('change', () => viewer.setOhtCount(+els.ohtCount.value));
  els.resetCam.addEventListener('click', () => viewer.resetCamera());
  els.detailToggle.addEventListener('change', () => viewer.setDetailEnabled(els.detailToggle.checked));
  els.localDetailToggle.addEventListener('change', () => viewer.setLocalDetailOnly(els.localDetailToggle.checked));
}

// ------------------------------------------------------------------ 启动
async function main() {
  window.__viewer = viewer; // 便于调试/测量
  bind();
  viewer.init(els.canvas);
  try {
    const [scene, assetMap] = await Promise.all([
      viewer.loadSceneData('./scene.json'),
      fetch('./assets/asset_map.json').then(r => r.json()),
    ]);
    viewer.setAssetMap(assetMap);
    setStatus('厂房场景已就绪，可导入布局或订单');
    // 默认加载示例布局便于首屏演示
    await loadSample();
  } catch (e) {
    setStatus('初始化失败：' + e.message, false);
    log('初始化失败：' + e.stack);
  }
}

main();
