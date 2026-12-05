import * as THREE from "three";
import { IdentityStage } from "../src/components/identity/scene/IdentityStage";
const canvas = document.querySelector("canvas")!;
canvas.style.cssText = "position:fixed;inset:0;width:100vw;height:100vh;display:block";
const w = window as unknown as Record<string, unknown>;
const stage = new IdentityStage(canvas, "high", "/identity/", () => (w.__fatal = true));
w.__stage = stage;
w.__setCount = (n: number) => {
  const s = stage as unknown as { sculpture: THREE.Group; finU: { uCount: { value: number } } };
  const g = (s.sculpture.children[0] as THREE.Mesh).geometry as THREE.InstancedBufferGeometry;
  const idx = new Float32Array(n);
  for (let i = 0; i < n; i++) idx[i] = i;
  g.setAttribute("aIndex", new THREE.InstancedBufferAttribute(idx, 1));
  g.instanceCount = n;
  (g as unknown as { _maxInstanceCount?: number })._maxInstanceCount = undefined;
  s.finU.uCount.value = n;
};
