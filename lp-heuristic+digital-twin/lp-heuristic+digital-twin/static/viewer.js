// FabViewer：程序化生成厂房壳（地板/轨道/端口）并按槽位拼接设备 GLB，附 OHT 沿轨道搬运回放。
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js';

// 坐标：厂房 X/Y（米）→ three X/Z；three Y 向上。
// 设备朝向标定（若模型镜像或偏转，调整这两个常量即可全局修正）：
const YAW_SIGN = 1;         // 1 或 -1
const YAW_OFFSET_DEG = 0;   // 度

const RAIL_HEIGHT = 0.05;
const OHT_HEIGHT = 1.6;
const FOUP_HEIGHT = 0.85;
const PORT_SIZE = 0.4;

const GLTF = new GLTFLoader();

// 机台精模 LOD：远距离用「色块底座 + 程序化粗模」，镜头拉近后才对附近机台加载真实 GLB 精模。
const DETAIL_RADIUS = 26;    // 精模最大半径（米）—— 覆盖面积约为原 2 倍（半径 ×√2）
const DETAIL_BUDGET = 100;   // 精模数量上限 —— 随覆盖面积翻倍
const DETAIL_MAX_DIST = 110; // 镜头距离超过此值不显示精模（全览纯粗模）
const DETAIL_FACTOR = 0.5;   // 精模半径 = min(DETAIL_RADIUS, 镜头距离 * FACTOR)（原 0.35，×√2）
const BOX_HEIGHT = 1.5;      // 固定设施占位盒高度（米）
const EQUIP_BASE_HEIGHT = 0.5; // 生产设备「色块底座」高度（米）
const COARSE_HEIGHT = 2.2;   // 生产设备「粗模」高度（米）
const COARSE_COLOR = 0x9aa7b5; // 粗模配色（钢灰）
const FIXED_COLOR = new THREE.Color(0x5a6b80);

function degToRad(d) { return THREE.MathUtils.degToRad(YAW_SIGN * d + YAW_OFFSET_DEG); }
function fabToThree(x, y, z = 0) { return new THREE.Vector3(x, z, y); }

const _colorCache = new Map();
function colorForToolGroup(tg) {
  const key = tg || '?';
  if (_colorCache.has(key)) return _colorCache.get(key);
  let h = 0;
  for (let i = 0; i < key.length; i++) h = (h * 31 + key.charCodeAt(i)) % 360;
  const c = new THREE.Color().setHSL(h / 360, 0.55, 0.5);
  _colorCache.set(key, c);
  return c;
}

export class FabViewer {
  constructor() {
    this.scene = null;
    this.camera = null;
    this.renderer = null;
    this.controls = null;
    this.container = null;

    this.sceneData = null;
    this.placementsBySlot = new Map();   // slot_id -> placement
    this.placementsByEquipment = new Map(); // equipment_name -> placement (初始槽位)
    this.currentPlacement = new Map();   // equipment_name -> 当前(求解后) placement
    this.toolGroupToAsset = new Map();   // tool_group -> asset_id
    this.fixedEquipment = [];
    this.portsByName = new Map();        // port name -> {rail_id, xy_m}
    this.railsById = new Map();          // rail name -> rail
    this.nodeCoord = new Map();          // node name -> [x,y]
    this.adj = new Map();                // node name -> Set(neighbor)

    this.assetMap = {};                  // asset_id -> {glb, dim}
    this.assetTemplates = new Map();     // asset_id -> THREE.Group template
    this.equipmentGroup = null;          // 生产设备容器
    this.fixedGroup = null;              // 固定设施容器
    this.railLine = null;
    this.portPoints = null;

    // 机台渲染：实例化占位盒 + 镜头附近精模 LOD
    this.equipmentRecords = [];          // [{name, placement, toolGroup, assetId, pos, yaw}]
    this.fixedRecords = [];              // 固定设施记录（同样走占位盒 + LOD）
    this.boxMesh = null;                 // InstancedMesh 色块底座（生产设备）
    this.coarseMesh = null;              // InstancedMesh 粗模（生产设备）
    this.coarseIndexByName = new Map();  // name -> 粗模实例下标
    this.coarseBaseMat = new Map();      // name -> 粗模原始 Matrix4（精模替换后恢复用）
    this.fixedBoxMesh = null;            // InstancedMesh 占位盒（固定设施）
    this.detailGroup = null;             // 精模容器
    this.detailMap = new Map();          // name -> 精模 Object3D
    this.detailEnabled = true;
    this.localDetailOnly = true;         // 仅渲染局部精模（关闭则渲染全局精模）
    this.globalDetailGroup = null;       // 全局精模容器（实例化）
    this._detailGen = 0;                 // 精模构建代次（防竞态）
    this._lodTimer = 0;

    this.replay = {
      active: false,
      speed: 8,          // m/s
      moves: [],         // [{points: Vector3[], from, to}]
      ohts: [],          // [{group, foup, moveIndex, seg, t, dwell}]
      count: 4,
    };

    this._clock = new THREE.Clock();
    this._raf = 0;
    this._loading = 0;
  }

  // ------------------------------------------------------------------ 初始化
  init(container) {
    this.container = container;
    const w = container.clientWidth || 800;
    const h = container.clientHeight || 600;

    this.renderer = new THREE.WebGLRenderer({ antialias: true });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    this.renderer.setSize(w, h);
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    container.appendChild(this.renderer.domElement);

    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color(0x0d1520);
    this.scene.fog = new THREE.Fog(0x0d1520, 200, 700);

    this.camera = new THREE.PerspectiveCamera(50, w / h, 0.5, 5000);
    this.camera.position.set(130, 180, 230);

    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.controls.dampingFactor = 0.08;
    this.controls.maxPolarAngle = Math.PI * 0.49;
    this.controls.target.set(125, 0, 65);

    const hemi = new THREE.HemisphereLight(0xbfd8ff, 0x30343c, 1.1);
    this.scene.add(hemi);
    const dir = new THREE.DirectionalLight(0xffffff, 1.6);
    dir.position.set(150, 250, 150);
    this.scene.add(dir);
    const amb = new THREE.AmbientLight(0x223044, 0.6);
    this.scene.add(amb);

    this.equipmentGroup = new THREE.Group();
    this.equipmentGroup.name = 'equipment';
    this.scene.add(this.equipmentGroup);
    this.fixedGroup = new THREE.Group();
    this.fixedGroup.name = 'fixed';
    this.scene.add(this.fixedGroup);

    this._raf = requestAnimationFrame(() => this._animate());
    window.addEventListener('resize', () => this._resize());
  }

  _resize() {
    if (!this.renderer || !this.container) return;
    const w = this.container.clientWidth, h = this.container.clientHeight;
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(w, h);
  }

  // ------------------------------------------------------------------ 场景数据
  async loadSceneData(url) {
    const data = await fetch(url).then(r => r.json());
    this.sceneData = data;
    this._buildIndexes(data);
    this._buildShell(data);
    this.resetCamera();
    return data;
  }

  _buildIndexes(data) {
    this.placementsBySlot.clear();
    this.placementsByEquipment.clear();
    this.toolGroupToAsset.clear();
    this.fixedEquipment = data.fixed_equipment || [];
    this.fixedRecords = (data.fixed_equipment || []).map(f => ({
      name: f.equipment,
      placement: f,
      pos: f.origin_m,
      yaw: f.yaw_z_deg || 0,
      toolGroup: f.tool_group,
      assetId: f.asset_id || 'efem',
      ext: f.slot_extent_m,
      fixed: true,
    }));
    this.portsByName.clear();
    this.railsById.clear();
    this.nodeCoord.clear();
    this.adj.clear();

    for (const p of data.placements || []) {
      this.placementsBySlot.set(p.slot_id, p);
      this.placementsByEquipment.set(p.equipment, p);
      if (p.tool_group && p.asset_id && !this.toolGroupToAsset.has(p.tool_group)) {
        this.toolGroupToAsset.set(p.tool_group, p.asset_id);
      }
    }
    for (const port of data.ports || []) {
      this.portsByName.set(port.name, port);
    }
    for (const rail of data.rails || []) {
      this.railsById.set(rail.name, rail);
      if (!this.nodeCoord.has(rail.from_node)) this.nodeCoord.set(rail.from_node, rail.start_m);
      if (!this.nodeCoord.has(rail.to_node)) this.nodeCoord.set(rail.to_node, rail.end_m);
      if (!this.adj.has(rail.from_node)) this.adj.set(rail.from_node, new Set());
      if (!this.adj.has(rail.to_node)) this.adj.set(rail.to_node, new Set());
      this.adj.get(rail.from_node).add(rail.to_node);
      this.adj.get(rail.to_node).add(rail.from_node);
    }
  }

  _buildShell(data) {
    // 地板（按摆放包围盒）
    const xs = [], ys = [];
    for (const p of data.placements || []) {
      xs.push(p.origin_m[0]); ys.push(p.origin_m[1]);
    }
    for (const f of data.fixed_equipment || []) {
      xs.push(f.origin_m[0]); ys.push(f.origin_m[1]);
    }
    let minX = Math.min(...xs) - 5, maxX = Math.max(...xs) + 5;
    let minY = Math.min(...ys) - 5, maxY = Math.max(...ys) + 5;
    const cx = (minX + maxX) / 2, cy = (minY + maxY) / 2;
    const floor = new THREE.Mesh(
      new THREE.PlaneGeometry(maxX - minX, maxY - minY),
      new THREE.MeshStandardMaterial({ color: 0x111a26, roughness: 0.9, metalness: 0.1 })
    );
    floor.rotation.x = -Math.PI / 2;
    floor.position.set(cx, 0, cy);
    floor.name = 'floor';
    this.scene.add(floor);

    // 轨道（合并为单个 LineSegments）
    const railPositions = [];
    for (const rail of data.rails || []) {
      const a = fabToThree(rail.start_m[0], rail.start_m[1], RAIL_HEIGHT);
      const b = fabToThree(rail.end_m[0], rail.end_m[1], RAIL_HEIGHT);
      railPositions.push(a.x, a.y, a.z, b.x, b.y, b.z);
    }
    const geo = new THREE.BufferGeometry();
    geo.setAttribute('position', new THREE.Float32BufferAttribute(railPositions, 3));
    this.railLine = new THREE.LineSegments(
      geo,
      new THREE.LineBasicMaterial({ color: 0x4a6b8a, transparent: true, opacity: 0.45 })
    );
    this.railLine.name = 'rails';
    this.scene.add(this.railLine);

    // 端口（点云）
    const portPositions = [];
    for (const port of data.ports || []) {
      portPositions.push(port.xy_m[0], RAIL_HEIGHT + 0.02, port.xy_m[1]);
    }
    const pgeo = new THREE.BufferGeometry();
    pgeo.setAttribute('position', new THREE.Float32BufferAttribute(portPositions, 3));
    this.portPoints = new THREE.Points(
      pgeo,
      new THREE.PointsMaterial({ color: 0x77cc99, size: PORT_SIZE, sizeAttenuation: true })
    );
    this.portPoints.name = 'ports';
    this.scene.add(this.portPoints);
  }

  setAssetMap(map) { this.assetMap = map || {}; }

  async _loadAssetTemplate(assetId) {
    if (this.assetTemplates.has(assetId)) return this.assetTemplates.get(assetId);
    const info = this.assetMap[assetId] || {};
    const rel = info.glb || `process/${assetId}.glb`;
    const url = `./assets/${rel}`;
    this._loading++;
    try {
      const gltf = await GLTF.loadAsync(url);
      const template = gltf.scene;
      this._mergeTemplate(template);
      this.assetTemplates.set(assetId, template);
      return template;
    } finally {
      this._loading--;
    }
  }

  // 按材质合并 GLB 内部 mesh（如 dry_etch_icp 360 mesh → 25 材质 → 25 draw call），
  // 大幅降低克隆实例化后的 draw call 数。
  _mergeTemplate(root) {
    root.updateMatrixWorld(true);
    const meshes = [];
    root.traverse(o => { if (o.isMesh && o.geometry && o.material) meshes.push(o); });
    if (meshes.length <= 1) return;
    // 按「材质 + 属性签名」分组，保证同组几何属性一致，mergeGeometries 才可靠。
    const groups = new Map();
    for (const m of meshes) {
      const mat = Array.isArray(m.material) ? m.material[0] : m.material;
      if (!mat) continue;
      const g = m.geometry;
      const sig = Object.keys(g.attributes).sort().join(',') + '|' + (g.index ? 'i' : 'n');
      const key = mat.uuid + '|' + sig;
      if (!groups.has(key)) groups.set(key, { mat, list: [] });
      groups.get(key).list.push(m);
    }
    const merged = [];
    for (const { mat, list } of groups.values()) {
      const geoms = list.map(m => { const g = m.geometry.clone(); g.applyMatrix4(m.matrixWorld); return g; });
      try {
        const mg = mergeGeometries(geoms, false);
        merged.push(new THREE.Mesh(mg, mat));
      } catch {
        for (let i = 0; i < list.length; i++) merged.push(new THREE.Mesh(geoms[i], mat));
      }
    }
    if (merged.length) {
      root.clear();
      for (const mesh of merged) root.add(mesh);
    }
  }

  // ------------------------------------------------------------------ 布局
  async loadLayout(rows) {
    // rows: [{equipment_name, new_slot?, x?, y?, tool_group?, bay?}]
    this._clearGroup(this.equipmentGroup);
    this._clearDetail();
    this.currentPlacement.clear();

    const records = [];
    const seen = new Set();
    for (const row of rows) {
      const name = row.equipment_name || row.equipment;
      if (!name || seen.has(name)) continue;
      seen.add(name);

      let placement = null;
      let pos = null, yaw = 0;
      if (row.new_slot != null && row.new_slot !== '' && this.placementsBySlot.has(+row.new_slot)) {
        placement = this.placementsBySlot.get(+row.new_slot);
      } else if (name && this.placementsByEquipment.has(name)) {
        placement = this.placementsByEquipment.get(name);
      }
      if (placement) {
        pos = placement.origin_m;
        yaw = placement.yaw_z_deg || 0;
        this.currentPlacement.set(name, placement);
      } else if (row.x != null && row.y != null) {
        pos = [+row.x, +row.y, 0];
      } else {
        continue;
      }
      const toolGroup = row.tool_group || (placement && placement.tool_group);
      const assetId = (placement && placement.asset_id) || this.toolGroupToAsset.get(toolGroup) || 'dielectric_pecvd';
      records.push({ name, placement, toolGroup, assetId, pos, yaw });
    }

    this.equipmentRecords = records;
    this._buildBoxes(records);
    this._buildFixedBoxes();
    this._refreshDetail();
    return records.length;
  }

  // 通用：生成一个实例化占位盒 InstancedMesh
  _makeBoxMesh(records, colorFn, height = BOX_HEIGHT) {
    const count = records.length;
    if (!count) return null;
    const geo = new THREE.BoxGeometry(1, 1, 1);
    const mat = new THREE.MeshStandardMaterial({ roughness: 0.65, metalness: 0.25 });
    const mesh = new THREE.InstancedMesh(geo, mat, count);
    const m = new THREE.Matrix4();
    const q = new THREE.Quaternion();
    const e = new THREE.Euler();
    const s = new THREE.Vector3();
    for (let i = 0; i < count; i++) {
      const r = records[i];
      const p = fabToThree(r.pos[0], r.pos[1], 0);
      const ext = (r.placement && r.placement.slot_extent_m) || r.ext || [2.5, 2.5];
      e.set(0, degToRad(r.yaw), 0);
      q.setFromEuler(e);
      s.set(ext[0], height, ext[1]);
      m.compose(p, q, s);
      mesh.setMatrixAt(i, m);
      mesh.setColorAt(i, colorFn(r));
    }
    mesh.instanceMatrix.needsUpdate = true;
    if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true;
    return mesh;
  }

  _disposeBox(mesh) {
    if (mesh) { mesh.geometry.dispose(); mesh.material.dispose(); }
  }

  // 全量生产设备用实例化占位盒（色块底座 + 粗模）
  _buildBoxes(records) {
    if (this.boxMesh) { this.equipmentGroup.remove(this.boxMesh); this._disposeBox(this.boxMesh); this.boxMesh = null; }
    if (this.coarseMesh) { this.equipmentGroup.remove(this.coarseMesh); this._disposeBox(this.coarseMesh); this.coarseMesh = null; }
    this.boxMesh = this._makeBoxMesh(records, r => colorForToolGroup(r.toolGroup), EQUIP_BASE_HEIGHT);
    if (this.boxMesh) { this.boxMesh.name = 'equipment-boxes'; this.equipmentGroup.add(this.boxMesh); }
    this._buildCoarse(records);
  }

  // 生产设备粗模：色块底座上叠加程序化机身/腔体，全距离可见；精模加载时按实例隐藏
  _buildCoarse(records) {
    this.coarseIndexByName.clear();
    this.coarseBaseMat.clear();
    if (!records.length) return;
    const geo = this._buildCoarseGeometry();
    const mat = new THREE.MeshStandardMaterial({ color: COARSE_COLOR, roughness: 0.6, metalness: 0.4 });
    const mesh = new THREE.InstancedMesh(geo, mat, records.length);
    const m = new THREE.Matrix4();
    const q = new THREE.Quaternion();
    const e = new THREE.Euler();
    const s = new THREE.Vector3();
    for (let i = 0; i < records.length; i++) {
      const r = records[i];
      const p = fabToThree(r.pos[0], r.pos[1], EQUIP_BASE_HEIGHT);
      const ext = (r.placement && r.placement.slot_extent_m) || r.ext || [2.5, 2.5];
      e.set(0, degToRad(r.yaw), 0);
      q.setFromEuler(e);
      s.set(ext[0], COARSE_HEIGHT, ext[1]);
      m.compose(p, q, s);
      mesh.setMatrixAt(i, m);
      this.coarseIndexByName.set(r.name, i);
    }
    mesh.instanceMatrix.needsUpdate = true;
    mesh.name = 'equipment-coarse';
    this.equipmentGroup.add(mesh);
    this.coarseMesh = mesh;
  }

  // 程序化粗模几何（归一化 1×1 足迹、1 单位高）：机身 + 顶部腔体 + 顶盖 + 前端口
  _buildCoarseGeometry() {
    const parts = [];
    const push = (cx, cy, cz, sx, sy, sz) => {
      const g = new THREE.BoxGeometry(1, 1, 1);
      g.scale(sx, sy, sz);
      g.translate(cx, cy, cz);
      parts.push(g);
    };
    push(0, 0.30, 0, 0.62, 0.60, 0.62);       // 机身
    push(0, 0.72, 0, 0.40, 0.24, 0.40);       // 顶部腔体
    push(0, 0.90, 0, 0.24, 0.12, 0.24);       // 顶盖
    push(0, 0.26, -0.35, 0.16, 0.20, 0.10);   // 前端口
    return mergeGeometries(parts, false);
  }

  // 固定设施（EFEM/Stocker/装载口等）也用占位盒
  _buildFixedBoxes() {
    this._clearGroup(this.fixedGroup);
    if (this.fixedBoxMesh) { this._disposeBox(this.fixedBoxMesh); this.fixedBoxMesh = null; }
    this.fixedBoxMesh = this._makeBoxMesh(this.fixedRecords, () => FIXED_COLOR);
    if (this.fixedBoxMesh) { this.fixedBoxMesh.name = 'fixed-boxes'; this.fixedGroup.add(this.fixedBoxMesh); }
  }

  // 镜头附近设备的精模 LOD
  _clearDetail() {
    // 始终重建一个挂到 equipmentGroup 下的全新容器，避免重新加载布局后旧容器已脱离场景
    if (this.detailGroup && this.detailGroup.parent) this.detailGroup.parent.remove(this.detailGroup);
    this.detailGroup = new THREE.Group();
    this.detailGroup.name = 'equipment-detail';
    this.equipmentGroup.add(this.detailGroup);
    for (const name of this.detailMap.keys()) this._setCoarseVisible(name, true);
    this.detailMap = new Map();
  }

  // 切换某设备的粗模可见性（精模加载时隐藏粗模，卸载后恢复）
  _setCoarseVisible(name, visible) {
    const mesh = this.coarseMesh;
    const idx = this.coarseIndexByName.get(name);
    if (!mesh || idx == null) return;
    if (visible) {
      const m = this.coarseBaseMat.get(name);
      if (m) { mesh.setMatrixAt(idx, m); mesh.instanceMatrix.needsUpdate = true; }
    } else {
      const m = new THREE.Matrix4();
      mesh.getMatrixAt(idx, m);
      this.coarseBaseMat.set(name, m.clone());
      mesh.setMatrixAt(idx, new THREE.Matrix4().makeScale(0, 0, 0));
      mesh.instanceMatrix.needsUpdate = true;
    }
  }

  async _addDetail(rec) {
    if (this.detailMap.has(rec.name)) return;
    const template = await this._loadAssetTemplate(rec.assetId);
    if (!this.detailMap.has(rec.name)) {
      const inst = template.clone(true);
      const p = fabToThree(rec.pos[0], rec.pos[1], 0);
      inst.position.copy(p);
      inst.rotation.y = degToRad(rec.yaw);
      this.detailGroup.add(inst);
      this.detailMap.set(rec.name, inst);
      this._setCoarseVisible(rec.name, false);   // 精模替换粗模
    }
  }

  _removeDetail(name) {
    const inst = this.detailMap.get(name);
    if (!inst) return;
    this.detailGroup.remove(inst);
    this.detailMap.delete(name);
    this._setCoarseVisible(name, true);   // 恢复粗模
  }

  _updateDetail(force) {
    if (!this.detailEnabled) {
      if (force) this._clearDetail();
      return;
    }
    // 全局精模模式下由 _buildGlobalDetail 负责，不做局部 LOD
    if (!this.localDetailOnly) return;
    // 自适应半径：全览（镜头远）不加载精模，拉近后按距离显示附近精模
    const dist = this.controls ? this.controls.getDistance() : 200;
    let radius = 0;
    if (dist < DETAIL_MAX_DIST) radius = Math.min(DETAIL_RADIUS, dist * DETAIL_FACTOR);
    const target = this.controls ? this.controls.target : new THREE.Vector3();
    const all = this.equipmentRecords.concat(this.fixedRecords);
    for (const rec of all) {
      const d = Math.hypot(rec.pos[0] - target.x, rec.pos[1] - target.z);
      if (radius > 0 && d <= radius && !this.detailMap.has(rec.name) && this.detailMap.size < DETAIL_BUDGET) {
        this._addDetail(rec);
      } else if (d > radius * 1.6 && this.detailMap.has(rec.name)) {
        this._removeDetail(rec.name);
      }
    }
  }

  // 按当前「机台精模 / 仅局部精模」状态重算精模
  _refreshDetail() {
    if (!this.detailEnabled) {
      this._clearDetail();
      this._clearGlobalDetail();
      return;
    }
    if (this.localDetailOnly) {
      this._clearGlobalDetail();
      this._updateDetail(true);
    } else {
      this._clearDetail();
      this._buildGlobalDetail();
    }
  }

  setDetailEnabled(on) {
    this.detailEnabled = on;
    this._refreshDetail();
  }

  // 仅渲染局部精模：关闭时渲染全局精模（所有设备加载真实 GLB，按资产实例化）
  setLocalDetailOnly(on) {
    if (this.localDetailOnly === on) return;
    this.localDetailOnly = on;
    this._refreshDetail();
  }

  // 全局精模：按 assetId 分组，模板每个 mesh 建一个 InstancedMesh，批量摆放
  async _buildGlobalDetail() {
    this._clearGlobalDetail();
    const gen = this._detailGen;
    const group = new THREE.Group();
    group.name = 'equipment-detail-global';
    this.equipmentGroup.add(group);
    this.globalDetailGroup = group;
    if (this.coarseMesh) this.coarseMesh.visible = false;   // 全局精模替换粗模

    const byAsset = new Map();
    for (const r of this.equipmentRecords) {
      if (!byAsset.has(r.assetId)) byAsset.set(r.assetId, []);
      byAsset.get(r.assetId).push(r);
    }
    const assetIds = [...byAsset.keys()];
    // 并行预载所有模板（失败不阻断）
    await Promise.all(assetIds.map(id => this._loadAssetTemplate(id).catch(() => null)));
    if (gen !== this._detailGen || !this.globalDetailGroup) return;   // 已切换/清空

    const q = new THREE.Quaternion();
    const e = new THREE.Euler();
    const p = new THREE.Vector3();
    const s = new THREE.Vector3(1, 1, 1);
    const m = new THREE.Matrix4();
    for (const assetId of assetIds) {
      const template = this.assetTemplates.get(assetId);
      if (!template) continue;
      const recs = byAsset.get(assetId);
      template.traverse(o => {
        if (!o.isMesh || !o.geometry) return;
        const mat = Array.isArray(o.material) ? o.material[0] : o.material;
        const inst = new THREE.InstancedMesh(o.geometry, mat, recs.length);
        for (let i = 0; i < recs.length; i++) {
          const r = recs[i];
          p.set(r.pos[0], 0, r.pos[1]);            // fabToThree(x, y, 0)
          e.set(0, degToRad(r.yaw), 0);
          q.setFromEuler(e);
          m.compose(p, q, s);
          inst.setMatrixAt(i, m);
        }
        inst.instanceMatrix.needsUpdate = true;
        this.globalDetailGroup.add(inst);
      });
    }
  }

  _clearGlobalDetail() {
    this._detailGen++;                            // 使在途构建失效
    if (this.globalDetailGroup) {
      if (this.globalDetailGroup.parent) this.globalDetailGroup.parent.remove(this.globalDetailGroup);
      this.globalDetailGroup = null;              // 不 dispose：几何/材质与模板缓存共享
    }
    if (this.coarseMesh) this.coarseMesh.visible = true;   // 恢复粗模
  }

  _clearGroup(group) {
    // 只移除引用，不 dispose 几何体（模板缓存被多处克隆共享）
    while (group.children.length) group.children.pop();
  }

  // ------------------------------------------------------------------ 回放
  loadReplay(flows) {
    // flows: [{source_equipment, target_equipment, flow_lots}]
    this._clearReplay();
    const moves = [];
    for (const f of flows) {
      const src = this.currentPlacement.get(f.source_equipment) || this.placementsByEquipment.get(f.source_equipment);
      const dst = this.currentPlacement.get(f.target_equipment) || this.placementsByEquipment.get(f.target_equipment);
      if (!src || !dst) continue;
      const pts = this._movePath(src, dst);
      if (pts.length < 2) continue;
      moves.push({ points: pts, from: f.source_equipment, to: f.target_equipment, src, dst });
      if (moves.length >= 200) break;
    }
    this.replay.moves = moves;
    if (!moves.length) return 0;

    this._buildOhts();
    return moves.length;
  }

  _buildOhts() {
    this._clearReplay();
    const n = Math.min(this.replay.count, this.replay.moves.length);
    for (let i = 0; i < n; i++) {
      const oht = this._makeOht(i);
      this.replay.ohts.push(oht);
      this.scene.add(oht.group);
    }
  }

  _makeOht(index) {
    const group = new THREE.Group();
    // 简易车体 + FOUP 占位（尝试加载真实 GLB，失败则用盒子）
    const body = new THREE.Mesh(
      new THREE.BoxGeometry(0.8, 0.3, 0.5),
      new THREE.MeshStandardMaterial({ color: 0xffcc55, roughness: 0.4, metalness: 0.5 })
    );
    const foup = new THREE.Mesh(
      new THREE.BoxGeometry(0.4, 0.35, 0.3),
      new THREE.MeshStandardMaterial({ color: 0x77ccff, roughness: 0.3, metalness: 0.2 })
    );
    foup.position.y = -0.55;
    group.add(body, foup);
    group.visible = false;

    // 尝试用真实模型替换
    this._loadAssetTemplate('oht_vehicle').then(tpl => {
      const v = tpl.clone(true);
      v.traverse(o => { if (o.isMesh) o.material = o.material.clone(); });
      group.clear();
      group.add(v);
      const f = this.assetTemplates.get('foup_300');
      if (f) {
        const fc = f.clone(true);
        fc.position.y = -0.55;
        group.add(fc);
      } else {
        group.add(foup.clone());
      }
      this._styleOht(group);
    }).catch(() => {});

    return { group, moveIndex: index, seg: 0, t: 0, dwell: 0, active: false, points: null, at: null };
  }

  _styleOht(group) {
    group.traverse(o => {
      if (o.isMesh) {
        o.material = o.material.clone();
        o.material.color.set(0xffcc55);
        o.material.roughness = 0.4;
      }
    });
  }

  _clearReplay() {
    for (const o of this.replay.ohts) {
      this.scene.remove(o.group);
      // 不 dispose：OHT/FOUP 几何体与模板缓存共享
    }
    this.replay.ohts = [];
  }

  // 沿轨道图求源端口→目标端口路径
  _movePath(srcPlacement, dstPlacement) {
    const sp = this.portsByName.get(srcPlacement.port_id);
    const dp = this.portsByName.get(dstPlacement.port_id);
    if (!sp || !dp) {
      return [srcPlacement.origin_m, dstPlacement.origin_m].map(p => fabToThree(p[0], p[1], OHT_HEIGHT));
    }
    const sRail = this.railsById.get(sp.rail_id);
    const dRail = this.railsById.get(dp.rail_id);
    if (!sRail || !dRail) {
      return [sp.xy_m, dp.xy_m].map(p => fabToThree(p[0], p[1], OHT_HEIGHT));
    }
    const start = fabToThree(sp.xy_m[0], sp.xy_m[1], OHT_HEIGHT);
    const end = fabToThree(dp.xy_m[0], dp.xy_m[1], OHT_HEIGHT);
    const mid = this._bfsNodePath([sRail.from_node, sRail.to_node], [dRail.from_node, dRail.to_node]);
    const pts = [start];
    for (const nd of mid) {
      const c = this.nodeCoord.get(nd);
      if (c) pts.push(fabToThree(c[0], c[1], OHT_HEIGHT));
    }
    pts.push(end);
    return this._simplify(pts);
  }

  _bfsNodePath(starts, targets) {
    const targetSet = new Set(targets);
    const prev = new Map();
    const q = [];
    for (const s of starts) {
      if (this.nodeCoord.has(s) && !prev.has(s)) { prev.set(s, null); q.push(s); }
    }
    let found = null;
    const seen = new Set(starts.filter(s => this.nodeCoord.has(s)));
    while (q.length) {
      const cur = q.shift();
      if (targetSet.has(cur)) { found = cur; break; }
      for (const nb of this.adj.get(cur) || []) {
        if (!seen.has(nb)) { seen.add(nb); prev.set(nb, cur); q.push(nb); }
      }
    }
    if (!found) return [];
    const path = [];
    let c = found;
    while (c != null) { path.push(c); c = prev.get(c); }
    return path.reverse();
  }

  _simplify(pts) {
    const out = [pts[0]];
    for (let i = 1; i < pts.length - 1; i++) {
      const a = pts[i - 1], b = pts[i], c = pts[i + 1];
      const d1 = new THREE.Vector3().subVectors(b, a);
      const d2 = new THREE.Vector3().subVectors(c, b);
      if (d1.angleTo(d2) > 0.02) out.push(b);
    }
    out.push(pts[pts.length - 1]);
    return out;
  }

  // ------------------------------------------------------------------ 控制
  setReplayActive(on) {
    this.replay.active = on;
    for (const o of this.replay.ohts) o.group.visible = on;
  }
  setReplayVisible(on) { for (const o of this.replay.ohts) o.group.visible = on; }
  setSpeed(v) { this.replay.speed = v; }
  setOhtCount(n) {
    this.replay.count = n;
    if (this.replay.moves.length) this._buildOhts();
  }

  resetCamera() {
    const xs = [], ys = [];
    for (const p of this.placementsBySlot.values()) { xs.push(p.origin_m[0]); ys.push(p.origin_m[1]); }
    if (!xs.length) return;
    const cx = (Math.min(...xs) + Math.max(...xs)) / 2;
    const cy = (Math.min(...ys) + Math.max(...ys)) / 2;
    const span = Math.max(Math.max(...xs) - Math.min(...xs), Math.max(...ys) - Math.min(...ys));
    this.controls.target.set(cx, 0, cy);
    this.camera.position.set(cx, span * 0.85, cy + span * 0.6);
    this.controls.update();
  }

  // ------------------------------------------------------------------ 动画
  _animate() {
    this._raf = requestAnimationFrame(() => this._animate());
    const dt = Math.min(this._clock.getDelta(), 0.1);
    if (this.replay.active && this.replay.moves.length) this._stepReplay(dt);
    if (this.controls) this.controls.update();
    // 节流刷新精模 LOD（约每 0.3 秒一次）
    this._lodTimer += dt;
    if (this._lodTimer > 0.3) { this._lodTimer = 0; this._updateDetail(false); }
    if (this.renderer) this.renderer.render(this.scene, this.camera);
  }

  _stepReplay(dt) {
    for (const o of this.replay.ohts) {
      if (!o.active) {
        // 领取下一趟
        const next = this._nextMove(o);
        if (next) {
          // 空驶衔接：从当前位置（上一趟终点）沿轨道行驶到下一趟起点，避免瞬移
          let pts = next.points;
          if (o.at && o.at.port_id !== next.src.port_id) {
            const dead = this._movePath(o.at, next.src);
            if (dead.length >= 2) pts = dead.concat(next.points.slice(1));
          }
          o.points = pts;
          o.seg = 0; o.t = 0; o.dwell = 0; o.active = true;
          o.group.position.copy(o.points[0]);   // 立即落到路径起点，避免原点闪烁
          o.group.visible = true;
          o.at = next.dst;
        }
        continue;
      }
      if (o.dwell > 0) {
        o.dwell -= dt;
        continue;
      }
      if (!o.points || o.points.length < 2) { o.active = false; continue; }
      // 沿折线前进
      let remaining = this.replay.speed * dt;
      while (remaining > 0 && o.seg < o.points.length - 1) {
        const a = o.points[o.seg], b = o.points[o.seg + 1];
        const segLen = a.distanceTo(b);
        const traveled = o.t * segLen + remaining;
        if (traveled >= segLen) {
          remaining = traveled - segLen;
          o.seg++; o.t = 0;
        } else {
          o.t = traveled / segLen;
          remaining = 0;
        }
      }
      // 计算位置（到终点时精确落在目的点，避免停在倒数第二个节点上）
      let a, b;
      if (o.seg >= o.points.length - 1) {
        o.group.position.copy(o.points[o.points.length - 1]);
        a = o.points[o.points.length - 2];
        b = o.points[o.points.length - 1];
      } else {
        a = o.points[o.seg];
        b = o.points[o.seg + 1];
        o.group.position.lerpVectors(a, b, o.t);
      }
      // 朝向前进方向
      const dir = new THREE.Vector3().subVectors(b, a);
      if (dir.lengthSq() > 1e-6) {
        dir.y = 0;
        const look = new THREE.Matrix4().lookAt(new THREE.Vector3(), dir, new THREE.Vector3(0, 1, 0));
        const q = new THREE.Quaternion().setFromRotationMatrix(look);
        // 仅保留水平朝向
        const e = new THREE.Euler().setFromQuaternion(q, 'YXZ');
        o.group.rotation.set(0, e.y, 0);
      }
      if (o.seg >= o.points.length - 1) {
        // 到站：卸货停留后领取下一趟
        o.dwell = 1.0;
        o.active = false;
      }
    }
  }

  _nextMove(o) {
    const n = this.replay.moves.length;
    if (!n) return null;
    const idx = (o.moveIndex % n + n) % n;
    o.moveIndex = (o.moveIndex + this.replay.ohts.length) % n;
    return this.replay.moves[idx];
  }
}

export const viewer = new FabViewer();
