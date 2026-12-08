import { MathUtils } from 'three';

export function viewportZoom(surface, { max, apply, enabled = () => true, fit = (width, height) => [width, height] }) {
  const min = 1;
  let zoom = min, x = 0, y = 0, drag;

  function resize() {
    const width = surface.clientWidth, height = surface.clientHeight;
    if (!width || !height) return;
    const [contentWidth, contentHeight] = fit(width, height);
    const limitX = Math.max(0, (contentWidth * zoom / width - 1) / 2);
    const limitY = Math.max(0, (contentHeight * zoom / height - 1) / 2);
    x = MathUtils.clamp(x, -limitX, limitX);
    y = MathUtils.clamp(y, -limitY, limitY);
    surface.classList.toggle('can-pan', zoom > min);
    apply(zoom, x * width, y * height, width, height);
  }

  function scaleBy(factor, anchorX = 0, anchorY = 0) {
    const next = MathUtils.clamp(zoom * factor, min, max);
    if (next === zoom) return;
    const ratio = next / zoom;
    x = anchorX + (x - anchorX) * ratio;
    y = anchorY + (y - anchorY) * ratio;
    zoom = next;
    resize();
  }

  function reset() {
    if (drag && surface.hasPointerCapture(drag.id)) surface.releasePointerCapture(drag.id);
    drag = null;
    x = y = 0;
    zoom = min;
    resize();
  }

  surface.addEventListener('wheel', event => {
    if (!enabled()) return;
    const { left, top, width, height } = surface.getBoundingClientRect();
    if (!width || !height) return;
    event.preventDefault();
    const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? height : 1;
    const delta = MathUtils.clamp(event.deltaY * unit, -350, 350);
    scaleBy(Math.exp(-delta / 400), (event.clientX - left) / width - .5, (event.clientY - top) / height - .5);
  }, { passive: false });

  surface.addEventListener('pointerdown', event => {
    if (!enabled() || drag || zoom === min || event.button !== 0) return;
    drag = { id: event.pointerId, x: event.clientX, y: event.clientY };
    surface.setPointerCapture(drag.id);
  });
  surface.addEventListener('pointermove', event => {
    if (!enabled() || drag?.id !== event.pointerId) return;
    x += (event.clientX - drag.x) / surface.clientWidth;
    y += (event.clientY - drag.y) / surface.clientHeight;
    drag.x = event.clientX;
    drag.y = event.clientY;
    resize();
  });
  for (const type of ['pointerup', 'pointercancel', 'lostpointercapture']) {
    surface.addEventListener(type, event => { if (drag?.id === event.pointerId) drag = null; });
  }

  return { get value() { return zoom; }, min, max, scaleBy, reset, resize };
}
