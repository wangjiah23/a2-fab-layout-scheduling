import { RectAreaLight, Vector3 } from 'three';
import { RectAreaLightUniformsLib } from 'three/addons/lights/RectAreaLightUniformsLib.js';

export function roomLighting(scene, fixtures) {
  if (!fixtures?.length) return () => false;
  RectAreaLightUniformsLib.init();
  const lamps = Array.from({ length: 6 }, () => {
    const light = new RectAreaLight();
    light.visible = false;
    scene.add(light);
    return light;
  });
  const sources = fixtures.map(fixture => ({ ...fixture, position: new Vector3(...fixture.p) }));
  const forward = new Vector3(), delta = new Vector3();
  return camera => {
    const selected = [];
    if (camera) {
      camera.getWorldDirection(forward);
      forward.y = 0;
      forward.normalize();
      for (const source of sources) {
        delta.copy(source.position).sub(camera.position);
        if (delta.y < .5 || delta.y > 4.2) continue;
        delta.y = 0;
        const along = delta.dot(forward);
        const cross = delta.addScaledVector(forward, -along).length();
        if (cross < 4.8 && along > -5 && along < 26) {
          selected.push({ source, rank: Math.abs(along - 6) + cross * 3 });
        }
      }
      selected.sort((a, b) => a.rank - b.rank);
    }
    lamps.forEach((lamp, index) => {
      const fixture = selected[index]?.source;
      lamp.visible = Boolean(fixture);
      if (fixture) {
        lamp.position.copy(fixture.position);
        lamp.quaternion.fromArray(fixture.q);
        lamp.width = fixture.w;
        lamp.height = fixture.h;
        lamp.color.setRGB(...fixture.color);
        lamp.intensity = Math.min(12, .016 * fixture.energy / (fixture.w * fixture.h));
      }
    });
    return selected.length > 0;
  };
}
