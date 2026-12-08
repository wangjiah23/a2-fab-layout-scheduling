import { AnimationMixer, LoopOnce, Matrix4 } from 'three';

export function createHandoff(model, clips, data) {
  const source = data.transfer;
  if (!source) return null;
  const [clip] = clips;
  if (!clip || Math.abs(clip.duration - (source.last - source.first) / source.fps) > 1 / source.fps) {
    throw new Error('B19 动画与原工程帧数不一致');
  }

  const mixer = new AnimationMixer(model);
  const action = mixer.clipAction(clip).setLoop(LoopOnce, 0);
  action.clampWhenFinished = true;
  action.play();
  const timeAt = frame => (frame - source.first) / source.fps;
  const sample = frame => {
    action.paused = false;
    mixer.setTime(Math.max(0, Math.min(clip.duration, timeAt(frame))));
  };
  const find = name => model.getObjectByProperty('name', name)
    ?? findExportedObject(model, name);
  const carriage = find('251 | OHT rail carriage');
  const pod = find('FOUP | carried and docked');
  if (!carriage || !pod || carriage.parent !== pod.parent) {
    throw new Error('找不到 B19 原车体和 FOUP 的共同交接坐标');
  }

  const { aligned, seated, stowed, departed, lowering, hoist_clear: clear } = source.frames;
  const dockFrame = aligned + stowed - seated;
  sample(seated);
  pod.updateMatrix();
  const dockPose = pod.matrix.clone();

  sample(aligned);
  carriage.updateMatrix();
  pod.updateMatrix();
  const carried = carriage.matrix.clone().invert().multiply(pod.matrix);
  const pose = new Matrix4();

  const pick = [
    { frame: source.frames.approach, label: '空车进站' },
    { frame: source.frames.source_stop, label: '停在源站' },
    { frame: aligned, label: '展开取盒机构' },
    { frame: aligned + stowed - clear, label: '吊具靠近 FOUP' },
    { frame: dockFrame, label: '抓手夹紧' },
    { frame: dockFrame + seated - lowering, label: '提起 FOUP' },
    { frame: stowed, label: '载盒离站' },
  ];
  function apply(time, mode) {
    const frame = Math.min(departed, source.first + time * source.fps);
    if (mode !== 'pick') {
      sample(frame);
      return;
    }
    if (frame < aligned) {
      sample(frame);
      dockPose.decompose(pod.position, pod.quaternion, pod.scale);
    } else if (frame <= dockFrame) {
      // Open and close the original gripper with the FOUP seated on its pins.
      sample(stowed - (frame - aligned));
      dockPose.decompose(pod.position, pod.quaternion, pod.scale);
    } else if (frame < stowed) {
      sample(seated - (frame - dockFrame));
    } else {
      // Retain the original directed departure and carry the box at its stowed pose.
      sample(frame);
      carriage.updateMatrix();
      pose.multiplyMatrices(carriage.matrix, carried).decompose(pod.position, pod.quaternion, pod.scale);
    }
  }

  const setVisible = visible => { carriage.visible = pod.visible = visible; };
  return { apply, setVisible, timeAt, transferFrame: mode => mode === 'pick' ? dockFrame : seated,
    cues: mode => mode === 'pick' ? pick : source.cues };
}

function findExportedObject(model, name) {
  let found;
  model.traverse(node => {
    if (node.userData.name === name) found = node;
  });
  return found;
}
