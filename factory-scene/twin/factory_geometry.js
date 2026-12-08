import { Box2, Group, InstancedMesh, Matrix4, Vector2, Vector3 } from 'three';

const cellSize = 24;
const detailedRange = 24;
const detailPixelsPerMetre = 10;

function appendBatch(batches, mesh, matrix) {
  const key = `${mesh.geometry.uuid}/${mesh.material.uuid}`;
  if (!batches.has(key)) batches.set(key, { mesh, matrices: [] });
  batches.get(key).matrices.push(matrix);
}

function installBatches(parent, batches) {
  for (const { mesh, matrices } of batches.values()) {
    const batch = new InstancedMesh(mesh.geometry, mesh.material, matrices.length);
    matrices.forEach((matrix, index) => batch.setMatrixAt(index, matrix));
    batch.computeBoundingSphere();
    parent.add(batch);
  }
}

// This keeps transforms from the source Blender scene. Only the distant view uses the
// separately exported meshes. One instanced draw per geometry and material limits CPU work.
export function installFactoryGeometry(model, overview) {
  if (!overview) return () => {};
  model.updateMatrixWorld(true);
  overview.updateMatrixWorld(true);
  const prototypes = new Map();
  overview.traverse(node => {
    if (!node.userData.twin_overview_asset) return;
    const parts = [];
    node.traverse(mesh => {
      if (mesh.isMesh) parts.push(mesh);
    });
    prototypes.set(node.userData.twin_overview_asset, parts);
  });

  const clusters = new Map();
  const source = [];
  const pieces = [];
  const position = new Vector3();
  model.traverse(node => {
    if (node.userData.twin_asset || node.userData.twin_fixture) source.push(node);
  });
  const inverse = model.matrixWorld.clone().invert();
  for (const node of source) {
    const asset = node.userData.twin_asset;
    const prototype = prototypes.get(asset);
    if (asset && !prototype?.length) throw new Error(`缺少机台 ${asset} 的总览几何`);
    position.setFromMatrixPosition(node.matrixWorld);
    const x = Math.floor(position.x / cellSize);
    const z = Math.floor(position.z / cellSize);
    const role = asset ? 'equipment' : node.userData.twin_layer;
    const key = `${role}/${x}/${z}`;
    if (!clusters.has(key)) {
      const area = new Box2(new Vector2(x * cellSize, z * cellSize), new Vector2((x + 1) * cellSize, (z + 1) * cellSize));
      clusters.set(key, { area, role, exact: new Map(), distant: new Map() });
    }
    const cluster = clusters.get(key);
    node.traverse(mesh => {
      if (mesh.isMesh) appendBatch(cluster.exact, mesh, new Matrix4().multiplyMatrices(inverse, mesh.matrixWorld));
    });
    if (prototype) {
      const transform = new Matrix4().multiplyMatrices(inverse, node.matrixWorld);
      for (const mesh of prototype) {
        appendBatch(cluster.distant, mesh, new Matrix4().multiplyMatrices(transform, mesh.matrixWorld));
      }
    }
  }

  const regions = [];
  for (const { area, role, exact, distant } of clusters.values()) {
    const group = new Group();
    group.userData.twin_layer = role;
    model.add(group);
    if (!distant.size) {
      installBatches(group, exact);
      continue;
    }
    const near = new Group();
    const far = new Group();
    installBatches(near, exact);
    installBatches(far, distant);
    group.add(near, far);
    near.visible = false;
    regions.push({ area, near, far });
  }
  // Remove the meshes from the render graph after the batches are installed. The anchor
  // objects keep their device metadata, and animated nodes are outside these batches.
  for (const node of source) {
    node.traverse(mesh => { if (mesh.isMesh) pieces.push(mesh); });
  }
  for (const mesh of pieces) mesh.removeFromParent();

  const focus = new Vector2();
  return (camera, viewportHeight, fullDetail) => {
    const room = camera.isPerspectiveCamera;
    // The orthographic viewport has the same scale across the factory. Three.js
    // culls the offscreen batches, including those outside the orbit target's Bay.
    const detailedView = !room && (fullDetail || viewportHeight * camera.zoom >= detailPixelsPerMetre * (camera.top - camera.bottom));
    focus.set(camera.position.x, camera.position.z);
    let changed = false;
    for (const { area, near, far } of regions) {
      const detailed = room ? area.distanceToPoint(focus) < detailedRange * camera.zoom : detailedView;
      if (near.visible === detailed) continue;
      near.visible = detailed;
      far.visible = !detailed;
      changed = true;
    }
    return changed;
  };
}
