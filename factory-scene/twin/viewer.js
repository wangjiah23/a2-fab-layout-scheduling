import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js';
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js';
import { Line2 } from 'three/addons/lines/Line2.js';
import { LineGeometry } from 'three/addons/lines/LineGeometry.js';
import { LineMaterial } from 'three/addons/lines/LineMaterial.js';
import { installFactoryGeometry } from './factory_geometry.js';
import { createHandoff } from './handoff.js';
import { jointInspection } from './joint_view.js';
import { roomLighting } from './room_lights.js';
import { viewportZoom } from './viewport_zoom.js';
import { createReplay } from './replay.js';

const el = id => document.getElementById(id);
const point = coords => new THREE.Vector3(...coords);
const clock = value => {
  const seconds = Math.floor(value);
  return [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60]
    .map(n => String(n).padStart(2, '0')).join(':');
};
const roomModes = new Set(['aisle', 'service', 'handoff']);
const roomPresets = [
  ['A2:aisle', 'A2 · 刻蚀区'],
  ['A20:aisle', 'A20 · 热处理区'],
  ['B3:aisle', 'B3 · 光刻区'],
  ['B17:aisle', 'B17 · 湿法区'],
  ['B20:aisle', 'B20 · 离子注入区'],
  ['B18:service', 'B18 · 共享维护夹道'],
  ['B19:handoff', 'B19 · FOUP 交接'],
];
const palette = {
  body: new THREE.MeshStandardMaterial({ color: 0xe3eef5, metalness: .24, roughness: .28 }),
  dark: new THREE.MeshStandardMaterial({ color: 0x233645, metalness: .37, roughness: .31 }),
  pod: new THREE.MeshStandardMaterial({ color: 0xe1a650, metalness: .17, roughness: .34 }),
  signal: new THREE.MeshBasicMaterial({ color: 0x68e9ff, toneMapped: false }),
};
const unitBox = new THREE.BoxGeometry();
const rounded = new RoundedBoxGeometry(1, 1, 1, 2, .10);

async function expand(id) {
  const node = el(id);
  const encoded = node.textContent;
  const bytes = typeof Uint8Array.fromBase64 === 'function'
    ? Uint8Array.fromBase64(encoded)
    : Uint8Array.from(atob(encoded), char => char.charCodeAt(0));
  node.remove();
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

function moveCarrier(car, task, replay) {
  if (car.trip !== task.index || car.empty !== task.empty) {
    car.trip = task.index;
    car.empty = task.empty;
    const points = replay.points(task.move, task.empty);
    car.first = point(points[0]);
    const line = new THREE.CurvePath();
    for (let i = 1; i < points.length; i++) line.add(new THREE.LineCurve3(point(points[i - 1]), point(points[i])));
    car.line = line;
  }
  const path = car.line;
  const at = path.curves.length ? path.getPoint(task.progress) : car.first;
  if (path.curves.length) {
    const direction = path.getPoint(Math.min(1, task.progress + .001)).sub(path.getPoint(Math.max(0, task.progress - .001)));
    car.frame.rotation.y = -Math.atan2(direction.z, direction.x);
  }
  car.frame.position.copy(at);
  car.frame.position.y -= .29;
  car.cargo.visible = !task.empty;
  const depth = -.64 - 1.13 * task.lower;
  car.cargo.position.y = depth;
  for (const strap of car.straps) {
    strap.visible = !task.empty;
    strap.scale.y = -.21 - (depth + .23);
    strap.position.y = -.21 - strap.scale.y / 2;
  }
  return at;
}

function createView(gltf, data, replay, onZoomChange) {
  const model = gltf.scene;
  const sourceCameras = new Map();
  const assetsByDevice = new Map();
  model.traverse(node => {
    if (node.isPerspectiveCamera && node.userData.twin_camera) sourceCameras.set(node.userData.twin_camera, node);
    if (node.userData.equipment && node.userData.asset_id) assetsByDevice.set(node.userData.equipment, node.userData.asset_id);
  });
  const overviewIndex = data.overviewScene
    ? gltf.parser.json.scenes.findIndex(scene => scene.name === data.overviewScene) : -1;
  if (data.overviewScene && overviewIndex < 0) throw new Error('缺少全厂总览几何');
  const overview = gltf.scenes[overviewIndex];
  const updateDetail = installFactoryGeometry(model, overview);
  const handoffPlayer = createHandoff(model, gltf.animations, data);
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
  const ambient = new THREE.HemisphereLight(0xe1f5ff, 0x6b7f9f, 1.04);
  scene.add(model, ambient);
  const roomLights = roomLighting(scene, data.lights);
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
  const overheadCasters = new Set();
  for (const node of layers.get('roof') ?? []) {
    node.traverse(mesh => { if (mesh.isMesh && mesh.castShadow) overheadCasters.add(mesh); });
  }

  const camera = new THREE.OrthographicCamera(-1, 1, 1, -1, .1, 1500);
  const interior = new THREE.PerspectiveCamera();
  let activeCamera = camera;
  const orbit = new OrbitControls(camera, renderer.domElement);
  orbit.enableDamping = true;
  orbit.maxPolarAngle = Math.PI * .48;
  orbit.minZoom = .55;
  orbit.maxZoom = 40;
  const orthoZoom = {
    get value() { return camera.zoom; },
    min: orbit.minZoom, max: orbit.maxZoom,
    scaleBy(factor) {
      if (factor < 1) orbit.dollyOut(factor);
      else orbit.dollyIn(1 / factor);
    },
    reset() {
      clearOrbitMotion();
      orbit.reset();
    },
  };
  const roomZoom = viewportZoom(renderer.domElement, {
    max: 16,
    enabled: () => activeCamera === interior,
    apply(zoom, x, y, width, height) {
      interior.zoom = zoom;
      interior.setViewOffset(width, height, -x, -y, width, height);
      dirty = true;
      onZoomChange();
    },
  });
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
  const perimeter = new THREE.LineLoop(border, new THREE.LineBasicMaterial({ color: 0x509abf }));
  scene.add(perimeter);

  const colors = ['#70dff2', '#ffc174', '#a5edba', '#d4b2ff'];
  const vehicleColors = new Map(replay.vehicles.map((id, index) => [id, colors[index % colors.length]]));
  const cars = new Map(), availableCars = [];
  const parkedCars = data.vehicle_starts ? new THREE.InstancedMesh(rounded,
    new THREE.MeshStandardMaterial({ color: 0x657c90, roughness: .47 }), replay.vehicles.length) : null;
  const parkingTransform = new THREE.Object3D();
  parkingTransform.scale.set(.99, .3, .58);
  if (parkedCars) {
    parkedCars.frustumCulled = false;
    scene.add(parkedCars);
  }
  function showCarrier(vehicle) {
    if (cars.has(vehicle)) return cars.get(vehicle);
    const car = availableCars.pop() ?? createCarrier();
    if (car.button) {
      car.button.dataset.vehicle = vehicle;
      car.button.textContent = vehicle;
      car.button.style.setProperty('--vehicle-color', vehicleColors.get(vehicle));
    }
    cars.set(vehicle, car);
    return car;
  }

  function createCarrier() {
    const car = carrier(scene);
    if (data.fleet) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'model-label vehicle-label';
      button.hidden = true;
      el('vehicle-labels').append(button);
      car.button = button;
      car.position = new THREE.Vector3();
    }
    return car;
  }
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
  let dirty = true, routeIndex = -1, routeEmpty = false, routePoints = [], label = null, mode = 'plant', railsVisible = true;
  let fullFactoryDetail = false;
  const jointView = jointInspection(scene, overview, assetsByDevice, el('joint-controls'), () => {
    key.shadow.needsUpdate = true;
    dirty = true;
  });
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
  function resize() {
    const width = host.clientWidth, tall = host.clientHeight;
    if (!width || !tall) return;
    const aspect = width / tall;
    if (activeCamera === interior) roomZoom.resize();
    const height = Math.max(fit.x / aspect, fit.y);
    Object.assign(camera, { left: -height * aspect / 2, right: height * aspect / 2, top: height / 2, bottom: -height / 2 });
    camera.updateProjectionMatrix();
    renderer.setSize(width, tall, false);
    dirty = true;
  }
  resize();
  new ResizeObserver(resize).observe(host);
  orbit.addEventListener('change', () => {
    dirty = true;
    onZoomChange();
  });

  function clearOrbitMotion() {
    orbit.enableDamping = false;
    orbit.update();
    orbit.enableDamping = true;
  }

  function focusLight(center, radius = Math.max(fit.x, fit.y) * .7 + 5, offset = keyOffset) {
    key.target.position.copy(center);
    key.position.copy(center).add(offset);
    Object.assign(key.shadow.camera, {
      left: -radius, right: radius, top: radius, bottom: -radius,
      near: .5, far: offset.length() + radius + 5,
    });
    key.shadow.camera.updateProjectionMatrix();
    key.shadow.needsUpdate = true;
  }

  function aim(nextMode, station, equipment, carried) {
    mode = nextMode;
    const keyCamera = mode === 'handoff' ? 'B19:handoff' : `${station}:${mode}`;
    const room = sourceCameras.get(keyCamera);
    const joint = mode === 'joint';
    model.visible = !joint;
    perimeter.visible = !joint && !room;
    activeCamera = room ? interior : camera;
    orbit.enabled = !room;
    orbit.zoomToCursor = mode !== 'follow';
    grid.visible = !room && !joint;
    if (!joint) jointView.close();
    ambient.intensity = room ? 1.36 : 1.04;
    key.intensity = room ? 1.15 : 2.42;
    key.castShadow = !!room || !data.overviewScene || mode !== 'plant';
    for (const mesh of overheadCasters) mesh.castShadow = !room;
    scene.environmentIntensity = room ? .76 : .56;
    renderer.toneMappingExposure = room ? .93 : .87;
    renderer.domElement.classList.toggle('room-view', !!room);
    showRoute();
    if (!room) roomLights(null);
    if (room) {
      room.getWorldPosition(interior.position);
      room.getWorldQuaternion(interior.quaternion);
      interior.fov = room.fov;
      interior.near = room.near;
      interior.far = room.far;
      if (roomLights(interior)) {
        ambient.intensity = .99;
        key.intensity = .93;
      }
      // The fixtures are part of the room. Light the equipment from below the
      // roof layer, whose opaque panels would otherwise block the browser light.
      const direction = interior.getWorldDirection(new THREE.Vector3());
      const focus = interior.position.clone().addScaledVector(direction, mode === 'handoff' ? 6 : 13);
      focusLight(focus, mode === 'handoff' ? 10 : 23, new THREE.Vector3(3, 45, 4));
      roomZoom.reset();
      return;
    }
    const current = stationById.get(equipment);
    const box = joint ? jointView.open(equipment) : mode === 'bay' && bayBoxes.get(station) || bounds;
    const center = box.getCenter(new THREE.Vector3());
    const close = (mode === 'station' || mode === 'follow') && current;
    if (close) {
      center.copy(point(current.position));
      if (carried && mode === 'follow') center.copy(carried);
      else if (carried && center.distanceTo(carried) < 8) center.lerp(carried, .52);
      center.y = 1.6;
    }
    clearOrbitMotion();
    camera.position.copy(center).add(joint ? new THREE.Vector3(4, 3, 6) : close ? new THREE.Vector3(10, 12, 15) : new THREE.Vector3(151, 199, 113));
    camera.zoom = 1;
    orbit.target.copy(center);
    orbit.update();
    orbit.saveState();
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
    route.visible = mode !== 'joint' && railsVisible && routePoints.length > 1;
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

  function setFullFactoryDetail(visible) {
    fullFactoryDetail = visible;
    dirty = true;
  }

  function update(current, equipment, following, motion) {
    if (handoffPlayer) {
      handoffPlayer.setVisible(Boolean(current.handoff));
      if (current.handoff) {
        handoffPlayer.apply(current.time, motion);
        if (mode === 'handoff') key.shadow.needsUpdate = true;
      }
    }
    const active = mode !== 'joint' ? current.active ?? [] : [];
    if (parkedCars) {
      parkedCars.visible = Boolean(current.parked) && mode !== 'joint';
      if (parkedCars.visible) {
        parkedCars.count = current.parked.length;
        current.parked.forEach(({ position, heading }, i) => {
          parkingTransform.position.set(position[0], position[1] - .29, position[2]);
          parkingTransform.rotation.y = heading ?? 0;
          parkingTransform.updateMatrix();
          parkedCars.setMatrixAt(i, parkingTransform.matrix);
        });
        parkedCars.instanceMatrix.needsUpdate = true;
      }
    }
    const tracked = active.find(task => task.vehicle === following);
    const focus = tracked ?? current.task;
    const moveIndex = focus?.index ?? current.trip?.index ?? -1;
    const empty = Boolean(focus?.empty);
    if (routeIndex !== moveIndex || routeEmpty !== empty) {
      routeIndex = moveIndex;
      routeEmpty = empty;
      routePoints = routeIndex < 0 ? [] : replay.points(data.moves[routeIndex], empty);
      if (routePoints.length > 1) {
        // The source rail profile extends 0.113 m above its centreline.
        route.geometry.dispose();
        route.geometry = new LineGeometry().setPositions(routePoints.flatMap(([x, y, z]) => [x, y + .16, z]));
      }
      showRoute();
    }
    label = null;
    const visibleVehicles = new Set(active.map(task => task.vehicle));
    for (const [vehicle, car] of cars) {
      if (visibleVehicles.has(vehicle)) continue;
      car.frame.visible = false;
      if (car.button) car.button.hidden = true;
      availableCars.push(car);
      cars.delete(vehicle);
    }
    for (const task of active) {
      const { vehicle } = task;
      const car = showCarrier(vehicle);
      car.frame.visible = true;
      const at = moveCarrier(car, task, replay);
      if (vehicle === following) {
        const center = new THREE.Vector3(at.x, orbit.target.y, at.z);
        camera.position.add(center.clone().sub(orbit.target));
        orbit.target.copy(center);
        if (center.distanceToSquared(key.target.position) > 9) focusLight(center);
      }
      if (car.button) {
        car.position.copy(at).y += .65;
        car.button.title = `${task.move.lot} · ${task.phase} · 点击跟车`;
        car.button.setAttribute('aria-pressed', String(vehicle === following));
        car.button.dataset.driving = String(task.driving);
      } else {
        label = { name: 'OHT · LOT-01', position: at.clone().add(new THREE.Vector3(0, .65, 0)) };
      }
    }
    if (!label && !focus && !following) {
      const processing = current.phaseType === 'process' && stationById.get(current.op?.machine);
      label = processing && mode !== 'joint' && activeCamera === camera
        ? { name: `${current.lot.id} · ${processing.id}`, position: point(processing.position).add(new THREE.Vector3(0, 3.2, 0)) }
        : null;
    }
    const slot = stationById.get(equipment);
    marker.visible = mode !== 'joint' && Boolean(slot) && activeCamera === camera;
    if (slot) {
      marker.position.copy(point(slot.position));
      marker.position.y = .06;
    }
    dirty = true;
    return mode !== 'joint' && focus ? cars.get(focus.vehicle).frame.position.clone() : null;
  }

  function pin(node, position, xLimit = .89, yLimit = .84) {
    cameraProjection.copy(position).project(activeCamera);
    node.hidden = Math.abs(cameraProjection.x) > xLimit || Math.abs(cameraProjection.y) > yLimit || Math.abs(cameraProjection.z) > 1;
    if (!node.hidden) {
      node.style.left = `${50 + 50 * cameraProjection.x}%`;
      node.style.top = `${50 - 50 * cameraProjection.y}%`;
    }
  }

  function draw() {
    if (orbit.enabled) orbit.update();
    if (!dirty) return;
    if (model.visible && updateDetail(activeCamera, host.clientHeight, fullFactoryDetail && mode === 'plant')) {
      key.shadow.needsUpdate = true;
    }
    renderer.render(scene, activeCamera);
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
    for (const { button, frame, position } of cars.values()) {
      if (!button) continue;
      if (frame.visible) pin(button, position, .97, .92);
      else button.hidden = true;
    }
    dirty = false;
  }
  return { aim, update, draw, layersVisible, layers, sourceCameras, handoffPlayer, jointView, setFullFactoryDetail,
    get zoom() { return activeCamera === interior ? roomZoom : orthoZoom; } };
}

async function main() {
  const [bytes, metadata] = await Promise.all([expand('model'), expand('data')]);
  const data = JSON.parse(new TextDecoder().decode(metadata));
  const replay = createReplay(data);
  const gltf = await new GLTFLoader().parseAsync(bytes, '');
  const view = createView(gltf, data, replay, syncZoom);
  const equipment = new Map(data.machines.map(row => [row.id, row]));
  const orderedBays = [...data.bays].sort((a, b) => a.localeCompare(b, 'en', { numeric: true }));
  const bayMachines = new Map(orderedBays.map(bay => [bay, data.machines.filter(row => row.bay === bay)]));
  const native = data.transfer;
  const hasBatch = data.operations.length > 0;
  const hasFleet = Boolean(data.fleet);
  const fullBatch = data.recipe_source === 'A2 E1';
  const firstMove = data.moves[0];
  const batchTime = data.preview_time ?? (firstMove && !fullBatch ? firstMove.depart + .36 * (firstMove.arrive - firstMove.depart) : 0);
  const previewTasks = replay.vehiclesAt(batchTime);
  const previewTask = previewTasks.find(task => task.driving && !task.empty) ?? previewTasks[0];
  const previewLot = previewTask?.move.lot ?? replay.lots[0].id;
  const playback = {
    batch: { time: batchTime, end: data.end, speed: '4' },
    b19: native && { time: 0, end: (native.last - native.first) / native.fps, speed: '1' },
  };
  const initialRun = native && !hasBatch ? 'b19' : 'batch';
  const state = { time: playback[initialRun].time, run: initialRun, bay: orderedBays[0], lot: previewLot, vehicle: null,
    selected: previewTask?.move.source || data.operations[0]?.machine || (native && bayMachines.get('A2')?.[0]?.id) || data.machines[0].id,
    mode: 'plant', motion: 'place', playing: false, carrier: null, outsideRoof: false };
  const isHandoff = () => state.run === 'b19';
  const replayEnd = () => playback[state.run].end;
  const stage = el('canvas').parentElement;
  const renderedImage = el('reference-render');
  const referenceViewport = el('reference-viewport');
  const renderToggle = el('render-toggle');
  const zoomLevel = el('zoom-level');
  const zoomIn = el('zoom-in');
  const zoomOut = el('zoom-out');
  const imageZoom = viewportZoom(referenceViewport, {
    max: 8,
    enabled: () => !referenceViewport.hidden,
    fit(width, height) {
      const { naturalWidth, naturalHeight } = renderedImage;
      if (!naturalWidth || !naturalHeight) return [width, height];
      const scale = Math.min(width / naturalWidth, height / naturalHeight);
      return [naturalWidth * scale, naturalHeight * scale];
    },
    apply(zoom, x, y) {
      renderedImage.style.transform = `translate(${x}px, ${y}px) scale(${zoom})`;
      syncZoom();
    },
  });
  const activeZoom = () => referenceViewport.hidden ? view.zoom : imageZoom;
  renderedImage.addEventListener('load', imageZoom.resize);
  new ResizeObserver(imageZoom.resize).observe(referenceViewport);
  zoomIn.onclick = () => activeZoom().scaleBy(1.5);
  zoomOut.onclick = () => activeZoom().scaleBy(1 / 1.5);
  el('zoom-reset').onclick = () => {
    activeZoom().reset();
    if (state.mode === 'follow') render();
  };
  el('view-zoom').hidden = false;
  el('factory-detail-field').hidden = !data.overviewScene;
  el('factory-detail').onchange = event => view.setFullFactoryDetail(event.target.checked);
  let renderImage;
  const roof = document.querySelector('[data-layer="roof"]');
  const roomKey = (bay, mode) => mode === 'handoff' ? 'B19:handoff' : `${bay}:${mode}`;
  const sourceTime = view.handoffPlayer?.timeAt;
  const seek = el('seek');
  const runSelect = el('run');
  const batchSelect = el('batch');
  const speed = el('speed');
  const speeds = { batch: [...speed.options], b19: [new Option('0.5×', '.5'), new Option('1×', '1'), new Option('2×', '2')] };
  const operationsList = el('operations');
  const routesList = el('route-chart');
  const bands = el('timeline-bands');
  const skipProcessing = el('skip-processing');
  const followButton = document.querySelector('[data-view="follow"]');
  let opButtons = [];
  const routeButtons = new Map();
  let activeOpButton, activeRouteButton;
  const replayable = !!native || hasBatch;
  document.title = `A2 · ${data.title}数字孪生`;
  el('title').textContent = `${data.title}数字孪生`;
  el('factory-id').textContent = data.dispatch_policy === 'joint' ? `${data.factory} · 联合派工` : data.factory;
  el('machine-count').textContent = data.machines.length;
  el('bay-count').textContent = data.bays.length;
  el('rail-count').textContent = data.rails;
  el('port-count').textContent = data.ports;
  if (data.choices?.length > 1) {
    const selector = el('layout-select');
    for (const choice of data.choices) selector.add(new Option(choice.label, choice.filename));
    selector.value = data.currentPage;
    selector.onchange = () => window.location.assign(selector.value);
    el('layout-control').hidden = false;
  }
  el('source-note').textContent = data.starter_assets
    ? '厂区布局、围护、厂务及轨道来自 A2 组员的模块化 Blender 场景。机台外形使用该分支公开的示例模型。'
    : '厂区布局及设备来自输入的 Blender 场景。';
  for (const id of ['story', 'timeline']) el(id).hidden = !replayable;
  const placement = data.layout_choice;
  el('replay-mode').textContent = placement
    ? (placement.moved ? `${placement.moved.toLocaleString('zh-CN')} 台换位` : '原始机位')
    : native ? '原始布局' : replayable ? '离线仿真' : '三维查看';
  if (placement?.file) el('replay-mode').title = placement.file;
  if (native && hasBatch) {
    runSelect.append(new Option('全厂运行', 'batch'), new Option('B19 交接', 'b19'));
    el('run-field').hidden = false;
    runSelect.onchange = () => {
      selectRun(runSelect.value);
      inspect(isHandoff() ? native.tool : frame().op?.machine);
      lens(isHandoff() ? 'handoff' : 'plant');
      render();
    };
  }
  for (const lot of replay.lots) batchSelect.add(new Option(`${lot.id} · ${lot.recipe}`, lot.id));
  batchSelect.onchange = () => { selectLot(batchSelect.value); render(); };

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

  function revealRow(button, list) {
    const row = button.getBoundingClientRect();
    const bounds = list.getBoundingClientRect();
    if (row.top < bounds.top) list.scrollTop += row.top - bounds.top;
    else if (row.bottom > bounds.bottom) list.scrollTop += row.bottom - bounds.bottom;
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
    el('joint-open').hidden = !view.jointView.has(id);
    for (const button of document.querySelectorAll('.bay-row')) {
      const selected = button.dataset.bay === item.bay;
      button.setAttribute('aria-pressed', String(selected));
      if (selected) revealRow(button, el('bay-chart'));
    }
    for (const mode of ['aisle', 'service']) {
      document.querySelector(`[data-view="${mode}"]`).disabled = !view.sourceCameras.has(roomKey(item.bay, mode));
    }
    if (recenter) lens('station');
  }

  function selectBay(bay) {
    inspect(bayMachines.get(bay)[0].id);
    const mode = state.mode !== 'handoff' && view.sourceCameras.has(roomKey(bay, state.mode)) ? state.mode : 'bay';
    lens(mode);
    render();
  }

  function frame() {
    if (isHandoff()) {
      const number = Math.min(native.last, Math.floor(native.first + state.time * native.fps + 1e-6));
      const cues = view.handoffPlayer.cues(state.motion);
      const index = Math.max(0, cues.findLastIndex(cue => cue.frame <= number));
      const done = number === native.last;
      return { index, handoff: true, time: state.time, number, phase: done ? '交接完成' : cues[index].label,
        phaseType: done ? 'done' : 'handoff' };
    }
    return replay.frame(state.lot, state.time);
  }

  function syncZoom() {
    const { value, min, max } = activeZoom();
    const text = `${Number(value.toFixed(2))}×`;
    if (zoomLevel.textContent !== text) zoomLevel.textContent = text;
    zoomIn.disabled = value >= max;
    zoomOut.disabled = value <= min;
  }

  function liveView() {
    referenceViewport.hidden = true;
    stage.classList.remove('reference');
    renderToggle.textContent = 'Blender 渲染';
    renderToggle.setAttribute('aria-pressed', 'false');
    el('orbit-help').textContent = roomModes.has(state.mode) ? '滚轮缩放 · 放大后拖动' : '拖动旋转 · 右键平移 · 滚轮缩放';
    syncZoom();
  }

  renderToggle.onclick = () => {
    if (!referenceViewport.hidden) {
      liveView();
      return;
    }
    state.playing = false;
    renderedImage.src = renderImage;
    referenceViewport.hidden = false;
    imageZoom.reset();
    stage.classList.add('reference');
    renderToggle.textContent = '返回实时 3D';
    renderToggle.setAttribute('aria-pressed', 'true');
    el('orbit-help').textContent = '滚轮缩放 · 放大后拖动';
    render();
  };

  function lens(mode) {
    if (mode === 'handoff') selectRun('b19');
    const wasInside = roomModes.has(state.mode);
    const isInside = roomModes.has(mode);
    if (wasInside !== isInside) {
      if (isInside) state.outsideRoof = roof.checked;
      roof.checked = isInside || state.outsideRoof;
      view.layersVisible('roof', roof.checked);
    }
    state.mode = mode;
    view.aim(mode, state.bay, state.selected, state.carrier);
    liveView();
    for (const button of document.querySelectorAll('[data-view]')) {
      button.setAttribute('aria-pressed', String(button.dataset.view === mode));
    }
    el('bay-tag').hidden = mode === 'plant';
    el('bay-tag').textContent = mode === 'joint' ? state.selected : mode === 'follow' ? `${state.vehicle} 跟车` : `Bay ${state.bay}`;
    el('joint-open').setAttribute('aria-pressed', String(mode === 'joint'));
    const preset = el('preset');
    const key = roomKey(state.bay, mode);
    preset.value = [...preset.options].some(option => option.value === key) ? key : '';
    renderImage = data.renders?.[mode === 'plant' ? 'plant' : key];
    renderToggle.hidden = !renderImage;
  }

  function render() {
    const current = frame();
    const following = state.mode === 'follow' ? state.vehicle : null;
    state.carrier = view.update(current, state.selected, following, state.motion);
    seek.value = state.time;
    el('clock').textContent = isHandoff()
      ? `${current.number} / ${native.last} 帧 · ${state.time.toFixed(2)} s`
      : `${clock(state.time)} / ${clock(data.end)}`;
    el('play').textContent = state.playing ? 'Ⅱ 暂停' : '▶ 播放';
    el('phase').textContent = current.phase;
    el('current').dataset.phase = current.phaseType;
    const move = current.task?.move;
    el('movement').textContent = isHandoff() ? `${native.station_id} · ${native.source_rail}` : move
      ? `${current.task.vehicle} · ${move.source} (${equipment.get(move.source).bay}) → ${move.target} (${equipment.get(move.target).bay})`
      : (current.op?.machine ?? '—');
    if (hasFleet && !isHandoff()) {
      const driving = current.active.filter(task => task.driving).length;
      el('fleet-status').textContent = `行驶 ${driving} / ${replay.vehicles.length} 台`;
    }
    activeOpButton = highlightRow(opButtons[current.index], activeOpButton, operationsList, 'step');
    activeRouteButton = highlightRow(routeButtons.get(current.trip?.index), activeRouteButton, routesList, 'true');
  }

  function highlightRow(button, previous, list, value) {
    if (button === previous) return previous;
    previous?.removeAttribute('aria-current');
    if (button) {
      button.setAttribute('aria-current', value);
      revealRow(button, list);
    }
    return button;
  }

  function jump(time, machine, mode) {
    if (mode === 'handoff') selectRun('b19');
    state.time = time;
    state.playing = false;
    inspect(machine);
    lens(mode);
    render();
  }

  function handoff(kind) {
    if (isHandoff()) {
      const cue = kind === 'load' ? native.frames.aligned : view.handoffPlayer.transferFrame(state.motion);
      jump(sourceTime(cue), native.tool, 'handoff');
      return;
    }
    const selected = frame();
    const trips = replay.byLot.get(state.lot);
    const move = selected.trip?.move ?? trips.find(({ move }) => move.load >= state.time)?.move ?? trips.at(-1)?.move;
    if (!move) return;
    if (kind === 'load') jump((move.load + move.depart) / 2, move.source, 'station');
    else jump((move.arrive + move.finish) / 2, move.target, 'station');
  }

  function followVehicle(vehicle, task) {
    state.vehicle = vehicle;
    if (task?.move.lot) selectLot(task.move.lot);
    if (task) inspect(task.move.source);
    lens('follow');
    render();
  }

  el('bay-chart').classList.toggle('long', orderedBays.length > 12);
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
  el('vehicle-labels').onclick = event => {
    const button = event.target.closest('[data-vehicle]');
    if (!button) return;
    const task = replay.vehiclesAt(state.time).find(item => item.vehicle === button.dataset.vehicle);
    if (task) followVehicle(task.vehicle, task);
  };
  el('bay').onchange = event => selectBay(event.target.value);
  el('machine').onchange = event => { inspect(event.target.value, true); render(); };
  el('joint-open').onclick = () => {
    state.playing = false;
    lens(state.mode === 'joint' ? 'station' : 'joint');
    render();
  };
  const preset = el('preset');
  preset.add(new Option('选择近景', ''));
  for (const [key, label] of roomPresets) {
    if (view.sourceCameras.has(key) && (native || !key.endsWith(':handoff'))) preset.add(new Option(label, key));
  }
  el('preset-field').hidden = preset.options.length < 2;
  preset.onchange = () => {
    if (!preset.value) return;
    const [bay, mode] = preset.value.split(':');
    inspect(mode === 'handoff' ? native.tool : bayMachines.get(bay)[0].id);
    lens(mode);
    render();
  };
  for (const button of document.querySelectorAll('[data-view]')) {
    const mode = button.dataset.view;
    if (roomModes.has(mode)) button.hidden = !view.sourceCameras.size;
    if (mode === 'handoff') button.hidden = !native;
    button.onclick = () => {
      if (mode === 'follow') {
        const current = frame();
        const task = current.task ?? current.active[0];
        followVehicle(task?.vehicle ?? current.trip?.vehicle ?? replay.vehicles[0], task);
        return;
      }
      if (mode === 'handoff') inspect(native.tool);
      if (mode === 'plant' && hasBatch && isHandoff()) {
        selectRun('batch');
        inspect(frame().op?.machine);
      }
      lens(mode);
      render();
    };
  }
  for (const input of document.querySelectorAll('[data-layer]')) {
    input.disabled = !view.layers.has(input.dataset.layer);
    input.onchange = () => view.layersVisible(input.dataset.layer, input.checked);
  }
  for (const button of document.querySelectorAll('[data-handoff]')) button.onclick = () => handoff(button.dataset.handoff);
  el('seek-fleet').onclick = () => {
    selectLot(previewLot);
    jump(batchTime, previewTask?.move.source, 'plant');
  };
  function renderNativeCues() {
    operationsList.replaceChildren();
    bands.replaceChildren();
    opButtons = view.handoffPlayer.cues(state.motion).map(({ frame, label }, index) => {
      const li = element('li');
      const button = element('button');
      button.type = 'button';
      button.append(element('span', String(index + 1).padStart(2, '0')), element('b', label), element('time', `${frame} 帧`));
      button.onclick = () => jump(sourceTime(frame), native.tool, 'handoff');
      li.append(button);
      operationsList.append(li);
      const marker = element('span');
      marker.className = 'cue';
      marker.style.left = `${100 * sourceTime(frame) / replayEnd()}%`;
      bands.append(marker);
      return button;
    });
  }
  if (native) {
    el('motion').append(new Option('放盒 · 原动画', 'place'), new Option('取盒 · 关节演示', 'pick'));
    el('motion').onchange = event => {
      state.motion = event.target.value;
      el('seek-arrive').textContent = state.motion === 'pick' ? '抓取近景' : 'FOUP 落座';
      renderNativeCues();
      jump(0, native.tool, 'handoff');
    };
  }

  function renderHandoffMetrics() {
    const metrics = [
      ['沿轨对位', native.straight_alignment_m],
      ['横向送出', native.lateral_carrier_center_travel_m],
      ['垂直下放', native.total_hoist_drop_m],
    ];
    const max = Math.max(...metrics.map(([, metres]) => metres));
    for (const [label, metres] of metrics) {
      const row = element('div');
      row.className = 'route-row';
      const values = element('span');
      values.append(element('span', label), element('b', metres.toFixed(3)));
      row.append(values, bar(metres / max));
      routesList.append(row);
    }
  }

  function renderBatchRows() {
    const lot = replay.lotById.get(state.lot);
    const trips = replay.byLot.get(state.lot);
    operationsList.replaceChildren();
    routesList.replaceChildren();
    activeOpButton = activeRouteButton = undefined;
    routeButtons.clear();
    batchSelect.value = lot.id;
    el('lot-label').textContent = lot.id;
    el('recipe').textContent = !hasFleet && lot.recipe ? `${lot.part} / ${lot.recipe}` : '';
    operationsList.classList.toggle('long', lot.operations.length > 10);
    routesList.classList.toggle('long', trips.length > 10);
    const bayCount = new Set(lot.operations.map(op => equipment.get(op.machine).bay)).size;
    el('route-scope').textContent = fullBatch || hasFleet ? `${bayCount} Bay · ${trips.length} 段` : 'm';
    el('time-share').hidden = !trips.length;
    if (trips.length) {
      const travelTime = trips.reduce((sum, { move }) => sum + move.finish - (move.dispatch ?? move.load), 0);
      const processTime = lot.operations.reduce((sum, op) => sum + op.end - op.start, 0);
      const share = `${(100 * travelTime / (processTime + travelTime)).toFixed(1)}%`;
      el('time-donut').style.setProperty('--share', share);
      el('move-share').textContent = share;
      el('transport-time').textContent = clock(travelTime);
      el('process-time').textContent = clock(processTime);
    }
    opButtons = lot.operations.map(op => {
      const li = element('li');
      const button = element('button');
      button.type = 'button';
      button.title = `${op.group} · Bay ${equipment.get(op.machine).bay}`;
      button.append(element('span', String(op.number).padStart(2, '0')), element('b', op.machine), element('time', clock(op.start)));
      button.onclick = () => jump(op.start, op.machine, 'station');
      li.append(button);
      operationsList.append(li);
      return button;
    });
    const maxDistance = Math.max(1, ...trips.map(({ move }) => move.distance));
    for (const { move, index, vehicle } of trips) {
      const button = element('button');
      button.type = 'button';
      button.className = 'route-row';
      button.title = `跳到该路段并跟随 ${vehicle}`;
      const values = element('span');
      const distance = `${move.distance.toFixed(1)}${fullBatch || hasFleet ? ' m' : ''}`;
      values.append(element('span', `${move.source} → ${move.target}`), element('b', distance));
      button.append(values, bar(move.distance / maxDistance));
      button.onclick = () => {
        state.vehicle = vehicle;
        jump((move.depart + move.arrive) / 2, move.source, 'follow');
      };
      routesList.append(button);
      routeButtons.set(index, button);
    }
  }

  function selectLot(id) {
    if (state.lot === id) return;
    state.lot = id;
    renderBatchRows();
  }

  function configureReplay() {
    const b19 = isHandoff();
    const hasMoves = data.moves.length > 0;
    runSelect.value = state.run;
    seek.max = replayEnd();
    speed.replaceChildren(...speeds[state.run]);
    speed.value = playback[state.run].speed;
    el('story').classList.toggle('native', b19);
    el('story-title').textContent = b19 ? 'B19 交接流程' : fullBatch ? '全厂批次流程' : '批次流程';
    el('routes-panel').hidden = !b19 && !hasMoves;
    el('routes-title').textContent = b19 ? '交接行程' : 'OHT 搬运路段';
    el('time-share').hidden = b19 || !hasMoves;
    el('motion-field').hidden = !b19;
    el('batch-field').hidden = b19 || !hasFleet;
    el('fleet-status').hidden = b19 || !hasFleet;
    el('seek-fleet').hidden = b19 || !hasFleet || data.peak_driving < 2;
    el('skip-processing-field').hidden = b19 || (!fullBatch && !hasFleet) || !hasMoves;
    el('seek-load').hidden = el('seek-arrive').hidden = !b19 && !hasMoves;
    el('seek-load').textContent = b19 ? '对位近景' : '装载近景';
    el('seek-arrive').textContent = b19 ? (state.motion === 'pick' ? '抓取近景' : 'FOUP 落座') : '卸载近景';
    followButton.hidden = b19;
    followButton.disabled = !hasMoves;
    routesList.classList.toggle('metrics', b19);
    operationsList.replaceChildren();
    routesList.replaceChildren();
    bands.replaceChildren();
    activeOpButton = activeRouteButton = undefined;
    routeButtons.clear();
    if (b19) {
      operationsList.classList.remove('long');
      routesList.classList.remove('long');
      el('recipe').textContent = `${native.fps} fps`;
      el('lot-label').textContent = native.tool;
      el('route-scope').textContent = 'm';
      el('replay-note').textContent = `B19 放盒使用组员原工程的 ${native.last - native.first + 1} 帧动画。取盒按相同轨段和原关节轨迹重新编排，进站和离站均沿原轨向。`;
      renderNativeCues();
      renderHandoffMetrics();
      return;
    }
    const source = fullBatch ? 'A2 E1' : '北区工厂数据';
    const dispatch = data.dispatch_policy === 'joint'
      ? '联合派工用机台、车辆和共享轨段的预约时段比较候选组合，以预计开工最早为先。'
      : '顺序派工先选预计最早接盒的 OHT，再选择同工艺组中预计最早开工的机台。';
    const routeNote = hasFleet
      ? `${replay.lots.length} 个批次沿用${source}的工序和加工时间，车队共 ${replay.vehicles.length} 台。${dispatch}`
      : fullBatch ? '单批回放使用 A2 E1 的 part_1 / r_1。' : '回放取北区 part_1 的前四道工序。';
    el('replay-note').textContent = hasBatch
      ? `${routeNote} OHT 以 ${data.speed} m/s 匀速搬运，装卸各 ${data.handoff} s，吊具动作按示意建模。` : '';
    for (const { start, end } of replay.windows) {
      const band = element('span');
      band.className = 'transport';
      band.style.left = `${100 * start / data.end}%`;
      band.style.width = `${100 * (end - start) / data.end}%`;
      bands.append(band);
    }
    renderBatchRows();
  }

  function selectRun(run) {
    if (run === state.run) return;
    playback[state.run].time = state.time;
    playback[state.run].speed = speed.value;
    state.run = run;
    state.time = playback[run].time;
    state.playing = false;
    state.carrier = null;
    configureReplay();
  }
  seek.oninput = () => {
    const time = Number(seek.value);
    const end = replayEnd();
    state.time = end - time < 1e-6 ? end : time;
    state.playing = false;
    liveView();
    render();
  };
  el('play').onclick = () => {
    if (state.time >= replayEnd()) state.time = 0;
    state.playing = !state.playing;
    if (state.playing) liveView();
    if (isHandoff() && state.playing && state.mode !== 'handoff') {
      inspect(native.tool);
      lens('handoff');
    }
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
  configureReplay();
  lens('plant');
  render();
  view.draw();
  el('loading').hidden = true;
  document.documentElement.dataset.ready = 'true';
  let previous = performance.now();
  function tick(now) {
    if (state.playing) {
      const end = replayEnd();
      const advance = Math.min((now - previous) / 1000, .12) * Number(speed.value);
      if ((fullBatch || hasFleet) && !isHandoff() && skipProcessing.checked) {
        const next = replay.windows.find(window => window.end > state.time);
        state.time = next ? Math.min(next.end, Math.max(state.time, next.start) + advance) : end;
      } else {
        state.time = Math.min(end, state.time + advance);
      }
      if (state.time >= end) state.playing = false;
      render();
    }
    previous = now;
    view.draw();
    requestAnimationFrame(tick);
  }
  requestAnimationFrame(tick);
}

main().catch(error => { el('loading').textContent = `模型加载失败。${error.message}`; console.error(error); });
