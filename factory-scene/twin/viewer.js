import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js';
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js';
import { Line2 } from 'three/addons/lines/Line2.js';
import { LineGeometry } from 'three/addons/lines/LineGeometry.js';
import { LineMaterial } from 'three/addons/lines/LineMaterial.js';

const el = id => document.getElementById(id);
const point = coords => new THREE.Vector3(...coords);
const duration = (now, start, end) => end > start ? THREE.MathUtils.clamp((now - start) / (end - start), 0, 1) : 1;
const clock = value => {
  const seconds = Math.floor(value);
  return [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60]
    .map(n => String(n).padStart(2, '0')).join(':');
};
const palette = {
  body: new THREE.MeshStandardMaterial({ color: 0xe3eef5, metalness: .24, roughness: .28 }),
  dark: new THREE.MeshStandardMaterial({ color: 0x233645, metalness: .37, roughness: .31 }),
  pod: new THREE.MeshStandardMaterial({ color: 0xe1a650, metalness: .17, roughness: .34 }),
  signal: new THREE.MeshBasicMaterial({ color: 0x68e9ff, toneMapped: false }),
};
const unitBox = new THREE.BoxGeometry();
const rounded = new RoundedBoxGeometry(1, 1, 1, 2, .10);

async function expand(id) {
  const bytes = Uint8Array.from(atob(el(id).textContent), char => char.charCodeAt(0));
  return new Response(new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'))).arrayBuffer();
}

function block(parent, material, xyz, size, geometry = unitBox) {
  const mesh = new THREE.Mesh(geometry, material);
  mesh.position.set(...xyz);
  mesh.scale.set(...size);
  parent.add(mesh);
  return mesh;
}

function carrier(scene) {
  const frame = new THREE.Group();
  const cargo = new THREE.Group();
  block(frame, palette.body, [0, 0, 0], [.99, .30, .58], rounded);
  block(frame, palette.dark, [0, -.17, 0], [0.95, .085, .55]);
  for (const x of [-.28, .28]) block(frame, palette.dark, [x, .21, 0], [.24, .15, .25], rounded);
  for (const z of [-.286, .286]) block(frame, palette.signal, [.19, .01, z], [.25, .045, .023]);
  block(cargo, palette.body, [0, 0, 0], [.60, .45, .56], rounded);
  block(cargo, palette.pod, [0, -.027, .272], [.53, .32, .069], rounded);
  for (const y of [-.137, -.102, -.067]) block(cargo, palette.dark, [0, y, .307], [.38, .008, .01]);
  block(cargo, palette.dark, [0, .231, 0], [.37, .055, .25], rounded);
  const straps = [-.17, .17].map(x => block(frame, palette.dark, [x, -.32, 0], [.016, 1, .016]));
  frame.add(cargo);
  scene.add(frame);
  return { frame, cargo, straps };
}

function createView(model, data) {
  const renderer = new THREE.WebGLRenderer({ antialias: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.65));
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = .87;
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFShadowMap;
  const host = el('canvas');
  host.append(renderer.domElement);
  const scene = new THREE.Scene();
  scene.background = new THREE.Color(0x0e1e32);
  const environment = new RoomEnvironment();
  const sampler = new THREE.PMREMGenerator(renderer);
  scene.environment = sampler.fromScene(environment, .055).texture;
  scene.environmentIntensity = .56;
  environment.dispose();
  sampler.dispose();
  scene.add(model, new THREE.HemisphereLight(0xe1f5ff, 0x6b7f9f, 1.04));
  const key = new THREE.DirectionalLight(0xfff5e8, 2.42);
  const keyOffset = new THREE.Vector3(41, 116, 55);
  key.castShadow = true;
  key.shadow.mapSize.set(2048, 2048);
  key.shadow.normalBias = .018;
  key.shadow.bias = -.00014;
  key.shadow.autoUpdate = false;
  scene.add(key, key.target);

  const layers = new Map();
  model.traverse(node => {
    const role = node.userData.twin_layer;
    if (node.isMesh) {
      node.castShadow = !node.material.transmission && !node.material.transparent;
      node.receiveShadow = true;
    }
    if (!role) return;
    if (!layers.has(role)) layers.set(role, []);
    layers.get(role).push(node);
    if (role === 'roof' || role === 'ports') node.visible = false;
  });

  const camera = new THREE.OrthographicCamera(-1, 1, 1, -1, .1, 1500);
  const orbit = new OrbitControls(camera, renderer.domElement);
  orbit.enableDamping = true;
  orbit.maxPolarAngle = Math.PI * .48;
  orbit.minZoom = .55;
  orbit.maxZoom = 10;
  const bounds = new THREE.Box3().setFromObject(model);
  if (bounds.isEmpty()) throw new Error('GLB does not contain factory geometry');
  const siteCenter = bounds.getCenter(new THREE.Vector3());
  const siteSize = bounds.getSize(new THREE.Vector3());
  const gridSize = Math.ceil(Math.max(siteSize.x, siteSize.z) / 50) * 50 + 300;
  const grid = new THREE.GridHelper(gridSize, gridSize / 5, 0x375c7b, 0x284963);
  grid.position.set(siteCenter.x, bounds.min.y - .09, siteCenter.z);
  grid.material.transparent = true;
  grid.material.opacity = .45;
  scene.add(grid);
  const border = new THREE.BufferGeometry().setFromPoints([
    [bounds.min.x - .45, grid.position.y + .03, bounds.min.z - .45],
    [bounds.min.x - .45, grid.position.y + .03, bounds.max.z + .45],
    [bounds.max.x + .45, grid.position.y + .03, bounds.max.z + .45],
    [bounds.max.x + .45, grid.position.y + .03, bounds.min.z - .45],
  ].map(point));
  scene.add(new THREE.LineLoop(border, new THREE.LineBasicMaterial({ color: 0x509abf })));

  const car = carrier(scene);
  const route = new Line2(new LineGeometry(), new LineMaterial({
    color: 0x64e6ff, linewidth: 2.5, toneMapped: false, depthWrite: false,
  }));
  route.visible = false;
  scene.add(route);
  const marker = new THREE.Mesh(new THREE.RingGeometry(.98, 1.08, 48), palette.signal);
  marker.rotation.x = -Math.PI / 2;
  scene.add(marker);

  const cameraProjection = new THREE.Vector3();
  const fit = new THREE.Vector3(12, 12);
  let dirty = true, routeIndex = -1, label = null, mode = 'plant', railsVisible = true;
  const stationById = new Map(data.machines.map(item => [item.id, item]));
  const bayBoxes = new Map(data.bays.map(bay => {
    const box = new THREE.Box3().setFromPoints(data.machines.filter(row => row.bay === bay).map(row => point(row.position)));
    return [bay, box.expandByScalar(2)];
  }));
  const mapLabels = data.bays.map(bay => {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'map-label';
    button.dataset.mapBay = bay;
    button.textContent = bay;
    button.title = `定位 Bay ${bay}`;
    el('map-labels').append(button);
    const position = bayBoxes.get(bay).getCenter(new THREE.Vector3());
    position.y = 5.9;
    return { button, position };
  });
  const moveLines = data.moves.map(move => {
    const coords = move.path.map(point);
    const line = new THREE.CurvePath();
    for (let i = 1; i < coords.length; i++) line.add(new THREE.LineCurve3(coords[i - 1], coords[i]));
    return line;
  });
  function resize() {
    const width = host.clientWidth, tall = host.clientHeight;
    if (!width || !tall) return;
    const aspect = width / tall;
    const height = Math.max(fit.x / aspect, fit.y);
    Object.assign(camera, { left: -height * aspect / 2, right: height * aspect / 2, top: height / 2, bottom: -height / 2 });
    camera.updateProjectionMatrix();
    renderer.setSize(width, tall, false);
    dirty = true;
  }
  resize();
  new ResizeObserver(resize).observe(host);
  orbit.addEventListener('change', () => { dirty = true; });

  function focusLight(center) {
    const radius = Math.max(fit.x, fit.y) * .7 + 5;
    key.target.position.copy(center);
    key.position.copy(center).add(keyOffset);
    Object.assign(key.shadow.camera, {
      left: -radius, right: radius, top: radius, bottom: -radius,
      near: .5, far: keyOffset.length() + radius + 5,
    });
    key.shadow.camera.updateProjectionMatrix();
    key.shadow.needsUpdate = true;
  }

  function aim(nextMode, station, equipment, carried) {
    mode = nextMode;
    const current = stationById.get(equipment);
    const box = mode === 'bay' && bayBoxes.get(station) || bounds;
    const center = box.getCenter(new THREE.Vector3());
    const close = (mode === 'station' || mode === 'follow') && current;
    if (close) {
      center.copy(point(current.position));
      if (carried && mode === 'follow') center.copy(carried);
      else if (carried && center.distanceTo(carried) < 8) center.lerp(carried, .52);
      center.y = 1.6;
    }
    camera.position.copy(center).add(close ? new THREE.Vector3(10, 12, 15) : new THREE.Vector3(151, 199, 113));
    camera.zoom = 1;
    orbit.target.copy(center);
    orbit.update();
    camera.updateMatrixWorld();
    if (close) {
      fit.set(10.5, 10.5, 0);
    } else {
      const projected = new THREE.Box3();
      for (const x of [box.min.x, box.max.x]) {
        for (const y of [box.min.y, box.max.y]) {
          for (const z of [box.min.z, box.max.z]) {
            projected.expandByPoint(new THREE.Vector3(x, y, z).applyMatrix4(camera.matrixWorldInverse));
          }
        }
      }
      projected.getSize(fit).multiplyScalar(mode === 'plant' ? 1.11 : 1.18);
    }
    focusLight(center);
    resize();
  }

  function showRoute() {
    route.visible = railsVisible && (data.moves[routeIndex]?.path.length ?? 0) > 1;
    el('legend').hidden = !route.visible;
  }

  function layersVisible(role, visible) {
    for (const node of layers.get(role) ?? []) node.visible = visible;
    if (role === 'rails') {
      railsVisible = visible;
      showRoute();
    }
    key.shadow.needsUpdate = true;
    dirty = true;
  }

  function update(current, equipment, follow) {
    if (routeIndex !== current.index) {
      routeIndex = current.index;
      const points = data.moves[routeIndex]?.path;
      if (points?.length > 1) {
        // The source rail profile extends 0.113 m above its centreline.
        route.geometry.dispose();
        route.geometry = new LineGeometry().setPositions(points.flatMap(([x, y, z]) => [x, y + .16, z]));
      }
      showRoute();
    }
    const path = moveLines[routeIndex];
    const active = current.moving && path;
    car.frame.visible = Boolean(active);
    if (active) {
      // CurvePath retains the source sampled segments. The browser follows their arclength.
      const at = path.curves.length ? path.getPoint(current.progress) : point(current.move.path[0]);
      if (path.curves.length) {
        const direction = path.getPoint(Math.min(1, current.progress + .001)).sub(path.getPoint(Math.max(0, current.progress - .001)));
        car.frame.rotation.y = -Math.atan2(direction.z, direction.x);
      }
      car.frame.position.copy(at);
      car.frame.position.y -= .29;
      const depth = -.64 - 1.13 * current.lower;
      car.cargo.position.y = depth;
      for (const strap of car.straps) {
        strap.scale.y = -.21 - (depth + .23);
        strap.position.y = -.21 - strap.scale.y / 2;
      }
      if (follow) {
        const center = new THREE.Vector3(at.x, orbit.target.y, at.z);
        camera.position.add(center.clone().sub(orbit.target));
        orbit.target.copy(center);
        if (center.distanceToSquared(key.target.position) > 9) focusLight(center);
      }
      label = { name: 'OHT · LOT-01', position: at.clone().add(new THREE.Vector3(0, .65, 0)) };
    } else label = null;
    const slot = stationById.get(equipment);
    marker.visible = Boolean(slot);
    if (slot) {
      marker.position.copy(point(slot.position));
      marker.position.y = .06;
    }
    dirty = true;
    return active ? car.frame.position.clone() : null;
  }

  function pin(node, position) {
    cameraProjection.copy(position).project(camera);
    node.hidden = Math.abs(cameraProjection.x) > .89 || Math.abs(cameraProjection.y) > .84;
    if (!node.hidden) {
      node.style.left = `${50 + 50 * cameraProjection.x}%`;
      node.style.top = `${50 - 50 * cameraProjection.y}%`;
    }
  }

  function draw() {
    orbit.update();
    if (!dirty) return;
    renderer.render(scene, camera);
    const node = el('stage-label');
    node.hidden = !label;
    if (label) {
      pin(node, label.position);
      node.textContent = label.name;
    }
    for (const { button, position } of mapLabels) {
      if (mode === 'plant' && host.clientWidth > 510) pin(button, position);
      else button.hidden = true;
    }
    dirty = false;
  }
  return { aim, update, draw, layersVisible, layers };
}

async function main() {
  const [bytes, metadata] = await Promise.all([expand('model'), expand('data')]);
  const data = JSON.parse(new TextDecoder().decode(metadata));
  const { scene: base } = await new GLTFLoader().parseAsync(bytes, '');
  const view = createView(base, data);
  const equipment = new Map(data.machines.map(row => [row.id, row]));
  const bayMachines = new Map(data.bays.map(bay => [bay, data.machines.filter(row => row.bay === bay)]));
  const state = { time: 0, bay: data.bays[0], selected: data.operations[0]?.machine ?? data.machines[0].id,
    mode: 'plant', playing: false, carrier: null };
  const seek = el('seek');
  seek.max = data.end;
  const replayable = data.moves.length > 0;
  document.title = `A2 · ${data.title}数字孪生`;
  el('title').textContent = `${data.title}数字孪生`;
  el('factory-id').textContent = data.factory;
  el('machine-count').textContent = data.machines.length;
  el('bay-count').textContent = data.bays.length;
  el('rail-count').textContent = data.rails;
  el('port-count').textContent = data.ports;
  el('recipe').textContent = data.recipe ? `part_1 / ${data.recipe}` : '';
  el('source-note').textContent = data.starter_assets
    ? '厂区布局、围护、厂务及轨道来自 A2 组员的模块化 Blender 场景。机台外形使用该分支公开的示例模型。'
    : '厂区布局及设备来自输入的 Blender 场景。';
  el('replay-note').textContent = replayable ? `回放取北区 part_1 的前四道工序。OHT 沿有向轨道以 ${data.speed} m/s 匀速搬运，装卸各 ${data.handoff} s，吊具动作按示意建模。` : '';
  for (const id of ['story', 'routes-panel', 'timeline']) el(id).hidden = !replayable;
  el('replay-mode').textContent = replayable ? '离线仿真' : '三维查看';
  if (replayable) {
    const travelTime = data.moves.reduce((sum, move) => sum + move.finish - move.load, 0);
    const share = (100 * travelTime / data.end).toFixed(1) + '%';
    el('time-donut').style.setProperty('--share', share);
    el('move-share').textContent = share;
    el('transport-time').textContent = clock(travelTime);
    el('process-time').textContent = clock(data.end - travelTime);
  }

  function element(tag, value) {
    const node = document.createElement(tag);
    if (value !== undefined) node.textContent = value;
    return node;
  }

  function bar(fraction) {
    const track = element('span');
    track.className = 'bar-track';
    track.style.setProperty('--fill', `${100 * fraction}%`);
    track.setAttribute('aria-hidden', 'true');
    track.append(element('i'));
    return track;
  }

  function inspect(id, recenter = false) {
    const item = equipment.get(id);
    if (!item) return;
    state.selected = id;
    state.bay = item.bay;
    el('bay').value = item.bay;
    el('machine').replaceChildren(...bayMachines.get(item.bay).map(row => new Option(row.id, row.id)));
    el('machine').value = id;
    el('name').textContent = item.id;
    el('slot').textContent = `槽位 ${item.slot}`;
    el('group').textContent = item.group;
    el('port').textContent = item.port ?? '—';
    for (const button of document.querySelectorAll('.bay-row')) {
      button.setAttribute('aria-pressed', String(button.dataset.bay === item.bay));
    }
    if (recenter) lens('station');
  }

  function selectBay(bay) {
    inspect(bayMachines.get(bay)[0].id);
    lens('bay');
    render();
  }

  function frame() {
    const index = Math.max(0, data.operations.findLastIndex(row => row.start <= state.time));
    const move = data.moves[index];
    const op = data.operations[index];
    const moving = move && state.time >= move.load && state.time < move.finish;
    let phase = state.time >= data.end ? '批次完成' : '机台加工';
    let phaseType = state.time >= data.end ? 'done' : 'process';
    let progress = 0;
    let lower = 0;
    if (moving) {
      if (state.time < move.depart) {
        phase = '装载 FOUP'; phaseType = 'handoff'; lower = 1 - duration(state.time, move.load, move.depart);
      } else if (state.time < move.arrive) {
        phase = '载货运输'; phaseType = 'move'; progress = duration(state.time, move.depart, move.arrive);
      } else {
        phase = '卸载 FOUP'; phaseType = 'handoff'; progress = 1; lower = duration(state.time, move.arrive, move.finish);
      }
    }
    return { index, move, op, moving, phase, phaseType, progress, lower };
  }

  function lens(mode) {
    state.mode = mode;
    view.aim(mode, state.bay, state.selected, state.carrier);
    for (const button of document.querySelectorAll('[data-view]')) {
      button.setAttribute('aria-pressed', String(button.dataset.view === mode));
    }
    el('bay-tag').hidden = mode === 'plant';
    el('bay-tag').textContent = mode === 'follow' ? 'OHT 跟车' : `Bay ${state.bay}`;
  }

  function render() {
    const current = frame();
    state.carrier = view.update(current, state.selected, state.mode === 'follow');
    seek.value = state.time;
    el('clock').textContent = `${clock(state.time)} / ${clock(data.end)}`;
    el('play').textContent = state.playing ? 'Ⅱ 暂停' : '▶ 播放';
    el('phase').textContent = current.phase;
    el('current').dataset.phase = current.phaseType;
    el('movement').textContent = current.moving
      ? `${current.move.source} → ${current.move.target} · ${current.move.distance.toFixed(1)} m`
      : (current.op?.machine ?? '—');
    document.querySelectorAll('#operations button').forEach((button, i) => {
      if (i === current.index) button.setAttribute('aria-current', 'step');
      else button.removeAttribute('aria-current');
    });
    document.querySelectorAll('.route-row').forEach((button, i) => {
      button.setAttribute('aria-current', String(i === current.index));
    });
  }

  function jump(time, machine, mode) {
    state.time = time;
    state.playing = false;
    inspect(machine);
    render();
    lens(mode);
  }

  function handoff(kind) {
    const selected = frame();
    const move = selected.move ?? data.moves.at(-1);
    if (!move) return;
    if (kind === 'load') jump((move.load + move.depart) / 2, move.source, 'station');
    else jump((move.arrive + move.finish) / 2, move.target, 'station');
  }

  const maxMachines = Math.max(...Array.from(bayMachines.values(), rows => rows.length));
  for (const [bay, machines] of bayMachines) {
    el('bay').add(new Option(bay, bay));
    const button = element('button');
    button.type = 'button';
    button.className = 'bay-row';
    button.dataset.bay = bay;
    button.title = `定位 Bay ${bay}`;
    button.append(element('span', bay), bar(machines.length / maxMachines), element('span', machines.length));
    button.onclick = () => selectBay(bay);
    el('bay-chart').append(button);
  }
  el('map-labels').onclick = event => {
    const label = event.target.closest('[data-map-bay]');
    if (label) selectBay(label.dataset.mapBay);
  };
  el('bay').onchange = event => selectBay(event.target.value);
  el('machine').onchange = event => { inspect(event.target.value, true); render(); };
  for (const button of document.querySelectorAll('[data-view]')) {
    if (button.dataset.view === 'follow') button.disabled = !replayable;
    button.onclick = () => { lens(button.dataset.view); render(); };
  }
  for (const input of document.querySelectorAll('[data-layer]')) {
    input.disabled = !view.layers.has(input.dataset.layer);
    input.onchange = () => view.layersVisible(input.dataset.layer, input.checked);
  }
  for (const button of document.querySelectorAll('[data-handoff]')) button.onclick = () => handoff(button.dataset.handoff);
  for (const op of data.operations) {
    const li = element('li');
    const button = element('button');
    button.type = 'button';
    button.title = op.group;
    button.append(element('span', String(op.number).padStart(2, '0')), element('b', op.machine), element('time', clock(op.start)));
    button.onclick = () => jump(op.start, op.machine, 'station');
    li.append(button);
    el('operations').append(li);
  }
  const maxDistance = Math.max(1, ...data.moves.map(move => move.distance));
  for (const move of data.moves) {
    const button = element('button');
    button.type = 'button';
    button.className = 'route-row';
    button.title = '跳到该路段并跟车';
    const values = element('span');
    values.append(element('span', `${move.source} → ${move.target}`), element('b', move.distance.toFixed(1)));
    button.append(values, bar(move.distance / maxDistance));
    button.onclick = () => jump((move.depart + move.arrive) / 2, move.source, 'follow');
    el('route-chart').append(button);
    const band = element('span');
    band.style.left = `${100 * move.load / data.end}%`;
    band.style.width = `${100 * (move.finish - move.load) / data.end}%`;
    el('timeline-bands').append(band);
  }
  seek.oninput = () => {
    const time = Number(seek.value);
    state.time = data.end - time < 1e-6 ? data.end : time;
    state.playing = false;
    render();
  };
  el('play').onclick = () => {
    if (state.time >= data.end) state.time = 0;
    state.playing = !state.playing;
    render();
  };
  el('fullscreen').hidden = !document.fullscreenEnabled;
  el('fullscreen').onclick = async () => {
    if (document.fullscreenElement) await document.exitFullscreen();
    else await document.documentElement.requestFullscreen();
  };
  document.addEventListener('fullscreenchange', () => {
    el('fullscreen').textContent = document.fullscreenElement ? '退出全屏' : '全屏';
  });

  inspect(state.selected);
  if (replayable) {
    const first = data.moves[0];
    state.time = first.depart + .36 * (first.arrive - first.depart);
  }
  lens('plant');
  render();
  view.draw();
  el('loading').hidden = true;
  document.documentElement.dataset.ready = 'true';
  let previous = performance.now();
  function tick(now) {
    if (state.playing) {
      state.time = Math.min(data.end, state.time + Math.min((now - previous) / 1000, .12) * Number(el('speed').value));
      if (state.time >= data.end) state.playing = false;
      render();
    }
    previous = now;
    view.draw();
    requestAnimationFrame(tick);
  }
  requestAnimationFrame(tick);
}

main().catch(error => { el('loading').textContent = `模型加载失败。${error.message}`; console.error(error); });
