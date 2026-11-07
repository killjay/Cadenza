import * as THREE from "three";
import type { EdgeCandidate } from "../lib/types";
import type { Viewport } from "./scene";

/** Screen-space tolerance is independent of zoom and device pixel ratio. */
export function closestSegment(x: number, y: number, a: THREE.Vector2, b: THREE.Vector2) {
  const dx = b.x-a.x, dy = b.y-a.y;
  const t = Math.max(0, Math.min(1, ((x-a.x)*dx+(y-a.y)*dy)/(dx*dx+dy*dy || 1)));
  return { t, distance: Math.hypot(x-a.x-t*dx, y-a.y-t*dy) };
}

export function edgeOverlay(vp: Viewport, candidates: EdgeCandidate[], selected: string | null,
  frame: THREE.Matrix4, choose: (id: string | null) => void) {
  const root = new THREE.Group();
  vp.overlayRoot.add(root);
  const lines = candidates.map(candidate => {
    const line = new THREE.Line(new THREE.BufferGeometry().setFromPoints(candidate.points.map(p => new THREE.Vector3(...p))),
      new THREE.LineBasicMaterial({ color: candidate.id === selected ? 0xffc857 : 0x60cde4, depthTest: true }));
    root.add(line); return line;
  });
  const canvas = vp.renderer.domElement;
  let down: { x: number; y: number } | null = null;
  const pick = (event: PointerEvent) => {
    const rect = canvas.getBoundingClientRect(), x = event.clientX-rect.left, y = event.clientY-rect.top;
    let best: { id: string; distance: number } | null = null;
    const screen = (p: THREE.Vector3) => { const v = p.clone().project(vp.camera); return new THREE.Vector2((v.x+1)*rect.width/2, (1-v.y)*rect.height/2); };
    for (const candidate of candidates) {
      const points = candidate.points.map(p => new THREE.Vector3(...p).applyMatrix4(frame));
      for (let i=1; i<points.length; i++) {
        const a = points[i-1], b = points[i], hit = closestSegment(x, y, screen(a), screen(b));
        if (hit.distance > 8 || best && hit.distance >= best.distance) continue;
        const point = a.clone().lerp(b, hit.t), projected = point.clone().project(vp.camera);
        if (projected.z < -1 || projected.z > 1) continue;
        vp.raycaster.setFromCamera(new THREE.Vector2(projected.x, projected.y), vp.camera);
        const surface = vp.raycaster.intersectObject(vp.modelRoot, true).find(h => (h.object as THREE.Mesh).isMesh);
        if (surface && surface.distance + 0.02 < point.distanceTo(vp.raycaster.ray.origin)) continue;
        best = { id: candidate.id, distance: hit.distance };
      }
    }
    return best?.id ?? null;
  };
  const move = (event: PointerEvent) => {
    const id = pick(event);
    lines.forEach((line, i) => line.material.color.setHex(candidates[i].id === selected ? 0xffc857 : candidates[i].id === id ? 0xffffff : 0x60cde4));
    canvas.style.cursor = id ? "pointer" : "";
    canvas.title = candidates.find(candidate => candidate.id === id)?.label ?? "";
  };
  const start = (event: PointerEvent) => { if (event.button === 0) down = { x: event.clientX, y: event.clientY }; };
  const end = (event: PointerEvent) => {
    if (event.button === 0 && down && Math.hypot(event.clientX-down.x, event.clientY-down.y) <= 4) choose(pick(event));
    down = null;
  };
  const escape = (event: KeyboardEvent) => { if (event.key === "Escape") choose(null); };
  canvas.addEventListener("pointermove", move); canvas.addEventListener("pointerdown", start); canvas.addEventListener("pointerup", end);
  window.addEventListener("keydown", escape);
  return () => {
    canvas.removeEventListener("pointermove", move); canvas.removeEventListener("pointerdown", start); canvas.removeEventListener("pointerup", end);
    window.removeEventListener("keydown", escape);
    canvas.style.cursor = ""; canvas.title = ""; root.removeFromParent(); lines.forEach(line => { line.geometry.dispose(); line.material.dispose(); });
  };
}
