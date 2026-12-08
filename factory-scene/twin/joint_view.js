import { Box3, GridHelper, Group, MathUtils, Vector3 } from 'three';

export function jointInspection(scene, overview, assetsByDevice, controls, onChange) {
  const templates = new Map();
  overview?.traverse(node => {
    if (node.userData.twin_articulated_asset) templates.set(node.userData.twin_articulated_asset, node);
  });
  const display = new Group();
  display.visible = false;
  const grid = new GridHelper(12, 24, 0x375c7b, 0x284963);
  grid.position.y = -.02;
  scene.add(display);
  const templateFor = device => templates.get(assetsByDevice.get(device));

  function open(device) {
    const inspection = templateFor(device)?.clone(true);
    if (!inspection) throw new Error('这个机台没有独立的关节视图');
    controls.replaceChildren();
    display.clear().add(grid, inspection);
    display.visible = true;
    for (const item of collectJoints(inspection)) {
      const label = document.createElement('label');
      const value = document.createElement('output');
      const angle = document.createElement('input');
      const rotation = item.quaternion.clone();
      const { twin_joint: name, twin_axis: axis, twin_angle: max } = item.userData;
      const direction = new Vector3(...axis);
      angle.type = 'range';
      angle.min = '0';
      angle.max = String(max);
      angle.value = '0';
      angle.setAttribute('aria-label', name);
      value.textContent = '0°';
      label.append(name, value, angle);
      controls.append(label);
      angle.oninput = () => {
        value.textContent = `${angle.value}°`;
        item.quaternion.copy(rotation);
        item.rotateOnAxis(direction, MathUtils.degToRad(Number(angle.value)));
        onChange();
      };
    }
    controls.hidden = false;
    return new Box3().setFromObject(inspection);
  }

  function close() {
    controls.hidden = true;
    controls.replaceChildren();
    display.clear();
    display.visible = false;
  }

  return { open, close, has: device => templates.has(assetsByDevice.get(device)) };
}

function collectJoints(root) {
  const joints = [];
  root.traverse(node => {
    if (node.isMesh) {
      node.castShadow = !node.material.transparent && !node.material.transmission;
      node.receiveShadow = true;
    }
    if (node.userData.twin_joint) joints.push(node);
  });
  return joints;
}
