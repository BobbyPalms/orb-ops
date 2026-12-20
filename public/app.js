// ORB Ops front end: walkable 3D agent office + trading HUD.
// Data source, first that answers: local server (SSE) -> GitHub bot-data branch (Pages) -> in-browser SIM.
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { CSS2DRenderer, CSS2DObject } from 'three/addons/renderers/CSS2DRenderer.js';
import { EffectComposer } from 'three/addons/postprocessing/EffectComposer.js';
import { RenderPass } from 'three/addons/postprocessing/RenderPass.js';
import { UnrealBloomPass } from 'three/addons/postprocessing/UnrealBloomPass.js';
import { OutputPass } from 'three/addons/postprocessing/OutputPass.js';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { MeshoptDecoder } from 'three/addons/libs/meshopt_decoder.module.js';
import { createDay, etHHMM, RULES } from './src/strategy.js';
import { simDay } from './src/sim.js';
import { stepBar } from './src/pipeline.js';

const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches;
const $ = (id) => document.getElementById(id);
const fmt = (n) => Number(n).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const SODIUM = 0xff9a3c, PHOSPHOR = '#9dff7a', AMBER = '#ffb347', RED = '#ff4a3d';

// ---------- renderer / camera ----------
const host = $('scene');
const renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: 'high-performance' }); // ask for the discrete GPU on dual-GPU PCs
// 4K: render at least a 3840x2160 buffer (supersampled on smaller screens); the 60 fps scaler below steps down only when needed
const maxPR = () => Math.min(3, Math.max(devicePixelRatio, 3840 / innerWidth, 2160 / innerHeight));
let MAX_PR = maxPR();
let pixelRatio = MAX_PR;
renderer.setPixelRatio(pixelRatio);
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.toneMappingExposure = 1.15;
host.appendChild(renderer.domElement);
const labels = new CSS2DRenderer();
labels.domElement.style.cssText = 'position:absolute;inset:0;pointer-events:none';
host.appendChild(labels.domElement);
const scene = new THREE.Scene();
scene.background = new THREE.Color(0x0a0c0a);
scene.fog = new THREE.Fog(0x0a0c0a, 14, 34);
const camera = new THREE.PerspectiveCamera(55, 1, 0.05, 80);
const OVERVIEW = { pos: new THREE.Vector3(-2.4, 4.9, 12.6), target: new THREE.Vector3(1.9, 2.4, -3.6) }; // under the girders so the range wall reads
camera.position.copy(OVERVIEW.pos);
const controls = new OrbitControls(camera, renderer.domElement);
controls.target.copy(OVERVIEW.target);
Object.assign(controls, { enableDamping: true, maxPolarAngle: 1.4, minDistance: 5, maxDistance: 22 });
const composer = new EffectComposer(renderer);
composer.addPass(new RenderPass(scene, camera));
const bloom = new UnrealBloomPass(new THREE.Vector2(innerWidth / 2, innerHeight / 2), 0.6, 0.45, 0.8); // only lamps, LEDs and screens clear the threshold
composer.addPass(bloom);
composer.addPass(new OutputPass());
function resize() {
  MAX_PR = maxPR();
  pixelRatio = Math.min(pixelRatio, MAX_PR);
  renderer.setPixelRatio(pixelRatio);
  renderer.setSize(innerWidth, innerHeight);
  composer.setPixelRatio(pixelRatio);
  composer.setSize(innerWidth, innerHeight);
  labels.setSize(innerWidth, innerHeight);
  camera.aspect = innerWidth / innerHeight;
  camera.updateProjectionMatrix();
}
addEventListener('resize', resize);
resize();
scene.add(new THREE.HemisphereLight(0xa8a290, 0x1c2018, 1.1));

// ---------- surfaces from the place: poured concrete, welded plate, worn hazard paint ----------
function tex(w, h, draw, repeat) {
  const c = document.createElement('canvas');
  c.width = w; c.height = h;
  draw(c.getContext('2d'), w, h);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  if (repeat) { t.wrapS = t.wrapT = THREE.RepeatWrapping; t.repeat.set(...repeat); }
  return t;
}
const speckle = (g, w, h, n, a) => {
  for (let i = 0; i < n; i++) { g.fillStyle = `rgba(0,0,0,${Math.random() * a})`; g.fillRect(Math.random() * w, Math.random() * h, 1 + Math.random() * 3, 1 + Math.random() * 3); }
};
const concrete = tex(512, 512, (g, w, h) => {
  g.fillStyle = '#4a4f48'; g.fillRect(0, 0, w, h);
  speckle(g, w, h, 5000, 0.16);
  g.strokeStyle = '#2e322d'; g.lineWidth = 3;
  g.beginPath(); g.moveTo(0, 2 + Math.random() * 3); g.lineTo(w, 1 + Math.random() * 3); g.moveTo(2, 0); g.lineTo(1, h); g.stroke(); // saw-cut joints
  g.fillStyle = 'rgba(20,18,14,.18)';
  for (let i = 0; i < 6; i++) { g.beginPath(); g.ellipse(Math.random() * w, Math.random() * h, 30 + Math.random() * 70, 15 + Math.random() * 40, Math.random() * 3, 0, 7); g.fill(); } // oil stains
}, [6, 4]);
const plate = tex(512, 512, (g, w, h) => {
  g.fillStyle = '#3b3f3c'; g.fillRect(0, 0, w, h);
  speckle(g, w, h, 2500, 0.14);
  for (const y of [0, 256]) {
    g.fillStyle = '#25282a'; g.fillRect(0, y, w, 5);                                       // plate seam
    g.fillStyle = '#585c58';
    for (let x = 4; x < w; x += 7 + Math.random() * 3) g.fillRect(x, y + 5, 4, 3);         // weld bead, uneven
    for (let x = 20; x < w; x += 64) {
      g.fillStyle = '#585c58';
      g.beginPath(); g.arc(x + Math.random() * 3, y + 22, 5, 0, 7); g.fill();               // bolt
      const grd = g.createLinearGradient(0, y + 26, 0, y + 116 + Math.random() * 80);
      grd.addColorStop(0, 'rgba(120,58,22,.55)'); grd.addColorStop(1, 'rgba(120,58,22,0)');
      g.fillStyle = grd; g.fillRect(x - 2, y + 26, 4 + Math.random() * 3, 170);               // rust run from the bolt
    }
  }
}, [4, 1]);
const hazard = tex(256, 32, (g, w, h) => {
  g.fillStyle = '#1a1a17'; g.fillRect(0, 0, w, h);
  for (let x = -32; x < w + 32; x += 32) {
    g.fillStyle = `hsl(42 ${85 + Math.random() * 10}% ${48 + Math.random() * 6}%)`;
    g.beginPath(); g.moveTo(x, h); g.lineTo(x + 16, h); g.lineTo(x + 32, 0); g.lineTo(x + 16, 0); g.fill();
  }
  speckle(g, w, h, 500, 0.5); // worn paint
}, [8, 1]);
const M = {
  floor: new THREE.MeshStandardMaterial({ map: concrete, roughness: 0.92, metalness: 0.05 }),
  wall: new THREE.MeshStandardMaterial({ map: plate, roughness: 0.7, metalness: 0.55 }),
  steel: new THREE.MeshStandardMaterial({ color: 0x4a4e4f, roughness: 0.55, metalness: 0.8 }),
  dark: new THREE.MeshStandardMaterial({ color: 0x1b1e1c, roughness: 0.8, metalness: 0.4 }),
  red: new THREE.MeshStandardMaterial({ color: 0x8e1d17, roughness: 0.6, metalness: 0.35 }),
  hazard: new THREE.MeshStandardMaterial({ map: hazard, roughness: 0.85 }),
  paint: new THREE.MeshBasicMaterial({ color: 0xc79a2a, transparent: true, opacity: 0.55 }),
  bulb: new THREE.MeshStandardMaterial({ color: 0, emissive: SODIUM, emissiveIntensity: 3 }),
};
const DYN = new Set(); // live parts drawn by code; everything else is replaced by the baked Blender depot
const box = (w, h, d, m, x, y, z, parent = scene) => {
  const o = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), m);
  o.position.set(x, y, z);
  parent.add(o);
  return o;
};

// ---------- the room: a converted depot, 24 x 16 m ----------
const floor = new THREE.Mesh(new THREE.PlaneGeometry(24, 16), M.floor);
floor.rotation.x = -Math.PI / 2;
scene.add(floor);
for (const [x, z, w, d] of [[0, 4.5, 0.12, 7], [0, 0.9, 9, 0.12]]) { // painted walkway lines, door to the table
  const p = new THREE.Mesh(new THREE.PlaneGeometry(w, d), M.paint);
  p.rotation.x = -Math.PI / 2; p.position.set(x, 0.005, z); scene.add(p);
}
box(24, 6.4, 0.5, M.wall, 0, 3.2, -8.25);
box(0.5, 6.4, 16, M.wall, -12.25, 3.2, 0);
box(0.5, 6.4, 16, M.wall, 12.25, 3.2, 0);
box(9.6, 1.3, 0.5, M.wall, -7.2, 0.65, 8.25);   // front parapet, door gap in the middle
box(9.6, 1.3, 0.5, M.wall, 7.2, 0.65, 8.25);
box(2.6, 0.2, 0.6, M.hazard, 0, 3.4, 8.25);     // door header
for (const x of [-1.3, 1.3]) box(0.35, 3.4, 0.6, M.steel, x, 1.7, 8.25);
for (let z = -6; z <= 6; z += 4) { box(0.9, 6.4, 1.0, M.steel, -11.75, 3.2, z); box(0.9, 6.4, 1.0, M.steel, 11.75, 3.2, z); }
for (let x = -9, i = 0; x <= 9; x += 4.5, i++) box(0.45, 0.75, 16, M.dark, x + (i % 2) * 0.15, 6.1, 0); // girders, placed by eye
for (const [y, m, r] of [[5.4, M.red, 0.2], [5.0, M.steel, 0.12]]) {
  const p = new THREE.Mesh(new THREE.CylinderGeometry(r, r, 16, 10), m);
  p.rotation.x = Math.PI / 2; p.position.set(-11.2, y, 0); scene.add(p);
}
// sodium cage lamps hung off the girders: pools of light, dark corners
for (const [x, z] of [[-6.5, 3], [6.5, 3], [-5, -4.5], [5.5, -4.5], [0, 1.5]]) {
  box(0.04, 1.4, 0.04, M.dark, x, 5.0, z);
  const shade = new THREE.Mesh(new THREE.ConeGeometry(0.42, 0.35, 10, 1, true), M.steel);
  shade.position.set(x, 4.2, z); scene.add(shade);
  const bulb = new THREE.Mesh(new THREE.SphereGeometry(0.11, 10, 8), M.bulb);
  bulb.position.set(x, 4.05, z); scene.add(bulb);
  const l = new THREE.PointLight(SODIUM, 26, 15, 1.5);
  l.position.set(x, 3.95, z); scene.add(l);
}

// ---------- trading state (declared before anything draws from it) ----------
const S = {
  bars: [], rng: { hi: NaN, lo: NaN, locked: false }, plan: null, pos: null, pnl: 0, done: false, killed: false,
  clock: '--:--', equity: 0, symbol: '', events: 0, wallDirty: true, quiet: false,
};

// ---------- the range wall: the session across the back wall as an LED board ----------
// x = minutes 09:30-16:00, y = price. Two steel shutters lock onto the opening range high and low.
const WALL = { w: 19, h: 4.4, y: 3.15, z: -7.95 };
// The LED grid is a shader over a 190x44 colour texture: sharp at any resolution, ~33 KB per update instead of a 4K canvas.
const COLS = 190, ROWS = 44;
const cellData = new Uint8Array(COLS * ROWS * 4);
const cellTex = new THREE.DataTexture(cellData, COLS, ROWS);
cellTex.magFilter = cellTex.minFilter = THREE.NearestFilter;
cellTex.colorSpace = THREE.SRGBColorSpace;
cellTex.needsUpdate = true;
const ANISO = renderer.capabilities.getMaxAnisotropy();
const wallMat = new THREE.ShaderMaterial({
  uniforms: { cells: { value: cellTex }, grid: { value: new THREE.Vector2(COLS, ROWS) }, off: { value: new THREE.Color(0x1d1710) }, back: { value: new THREE.Color(0x0d0b08) } },
  vertexShader: 'varying vec2 vUv; void main() { vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }',
  fragmentShader: `uniform sampler2D cells; uniform vec2 grid; uniform vec3 off; uniform vec3 back; varying vec2 vUv;
    void main() {
      vec2 g = vec2(vUv.x, 1.0 - vUv.y) * grid;
      vec2 cell = floor(g);
      vec2 f = fract(g) - 0.5;
      vec4 c = texture2D(cells, (cell + 0.5) / grid);
      float d = max(abs(f.x), abs(f.y));                       // square LED with a soft edge
      float aa = fwidth(d) + 1e-4;
      float lit = 1.0 - smoothstep(0.38 - aa, 0.38 + aa, d);
      vec3 led = mix(off, c.rgb * 2.2, c.a);                   // lit cells push past the bloom threshold
      float scan = 0.85 + 0.15 * step(0.5, fract(g.y * 2.0));  // scan rows
      gl_FragColor = vec4(mix(back, led, lit) * scan, 1.0);
    }`,
});
const wallMesh = new THREE.Mesh(new THREE.PlaneGeometry(WALL.w, WALL.h), wallMat);
wallMesh.position.set(0, WALL.y, WALL.z);
scene.add(wallMesh);
DYN.add(wallMesh);
// title strip: small canvas, redrawn only when its text changes
const titleCv = document.createElement('canvas');
titleCv.width = 2048; titleCv.height = 128;
const titleTex = new THREE.CanvasTexture(titleCv);
titleTex.colorSpace = THREE.SRGBColorSpace;
titleTex.generateMipmaps = false; titleTex.minFilter = THREE.LinearFilter;
const titleMesh = new THREE.Mesh(new THREE.PlaneGeometry(8, 0.5), new THREE.MeshBasicMaterial({ map: titleTex, transparent: true, toneMapped: false }));
titleMesh.position.set(-WALL.w / 2 + 4.2, WALL.y + WALL.h / 2 - 0.3, WALL.z + 0.02);
scene.add(titleMesh);
DYN.add(titleMesh);
box(WALL.w + 0.5, 0.3, 0.3, M.steel, 0, WALL.y + WALL.h / 2 + 0.15, WALL.z + 0.1);
box(WALL.w + 0.5, 0.3, 0.3, M.steel, 0, WALL.y - WALL.h / 2 - 0.15, WALL.z + 0.1);
const shutters = [0, 1].map(() => {
  const g = new THREE.Group();
  box(WALL.w + 0.6, 0.16, 0.45, M.steel, 0, 0, 0, g);
  box(WALL.w + 0.6, 0.06, 0.46, M.hazard, 0, 0.11, 0, g);
  for (const x of [-WALL.w / 2 - 0.35, WALL.w / 2 + 0.35]) box(0.3, 0.5, 0.5, M.red, x, 0, 0, g); // guide blocks
  g.position.set(0, WALL.y, WALL.z + 0.3);
  scene.add(g);
  DYN.add(g);
  return { g, y: WALL.y };
});
shutters[0].y = WALL.y + WALL.h / 2 - 0.2; // parked open until the range locks
shutters[1].y = WALL.y - WALL.h / 2 + 0.2;
const rgb = (hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
const LED_COL = { up: rgb(AMBER), down: rgb('#d9731f'), stop: rgb(RED), target: rgb('#f4f1e8') };
let titleShown = '';
function drawWall() {
  const cols = COLS, rows = ROWS;
  cellData.fill(0);
  const bars = S.bars;
  const stop = S.plan?.stop ?? S.pos?.stop, target = S.plan?.target ?? S.pos?.target;
  const lines = [S.rng.hi, S.rng.lo, stop, target].filter(Number.isFinite);
  const lo = Math.min(...bars.map((b) => b.l), ...lines), hi = Math.max(...bars.map((b) => b.h), ...lines);
  const row = (p) => Math.round((rows - 4) - ((p - lo) / (hi - lo || 1)) * (rows - 10));
  const put = (c, r, col) => {
    if (r < 0 || r >= rows || c < 0 || c >= cols) return;
    const i = (r * cols + c) * 4;
    cellData[i] = col[0]; cellData[i + 1] = col[1]; cellData[i + 2] = col[2]; cellData[i + 3] = 255;
  };
  if (bars.length) {
    for (const [p, col] of [[stop, LED_COL.stop], [target, LED_COL.target]]) if (Number.isFinite(p)) for (let c = 0; c < cols; c += 2) put(c, row(p), col);
    bars.forEach((b, i) => {
      const c = Math.round((i / 389) * (cols - 1));
      for (let r = row(b.h); r <= row(b.l); r++) put(c, r, b.c >= b.o ? LED_COL.up : LED_COL.down);
    });
  }
  cellTex.needsUpdate = true;
  const title = `${S.symbol || 'SIM'}   ${S.rng.locked ? `RANGE ${fmt(S.rng.lo)} – ${fmt(S.rng.hi)}` : 'RANGE BUILDING'}   ${S.clock} ET`;
  if (title !== titleShown) {
    titleShown = title;
    const g = titleCv.getContext('2d', { willReadFrequently: true }); // CPU canvas: uploads without a GPU readback stall
    g.clearRect(0, 0, titleCv.width, titleCv.height);
    g.font = 'bold 72px "Cascadia Mono", Consolas, monospace';
    g.fillStyle = AMBER;
    g.fillText(title, 16, 92);
    titleTex.needsUpdate = true;
  }
  const toY = (p) => WALL.y + WALL.h / 2 - ((row(p) + 0.5) / rows) * WALL.h;
  if (bars.length && Number.isFinite(S.rng.hi)) { shutters[0].y = toY(S.rng.hi) + 0.12; shutters[1].y = toY(S.rng.lo) - 0.12; }
}

// ---------- stations: COMMAND table + six sub-agents, each with a readable job board ----------
const IDS = ['FEED', 'RANGE', 'TRIGGER', 'RISK', 'EXEC', 'LEDGER'];
const JOBS = { COMMAND: 'orchestrator', FEED: 'market data', RANGE: 'opening range', TRIGGER: 'breakout signal', RISK: 'sizing + limits', EXEC: 'orders', LEDGER: 'journal' };
const stations = {};
function jobBoard(parent, w, h, x, y, z) {
  const cv = document.createElement('canvas');
  cv.width = 2048; cv.height = Math.round((2048 * h) / w); // drawn in 512-wide layout space, 4x scale
  const t = new THREE.CanvasTexture(cv);
  t.colorSpace = THREE.SRGBColorSpace;
  t.generateMipmaps = false; t.minFilter = THREE.LinearFilter; // rebuilding mips on every update is what stalled frames
  DYN.add(box(w + 0.08, h + 0.08, 0.06, M.dark, x, y, z, parent));
  const mat = new THREE.MeshBasicMaterial({ map: t, toneMapped: false });
  for (const side of [1, -1]) { // readable from the walkway and from the table
    const s = new THREE.Mesh(new THREE.PlaneGeometry(w, h), mat);
    s.position.set(x, y, z + 0.035 * side);
    if (side < 0) s.rotation.y = Math.PI;
    parent.add(s);
    DYN.add(s);
  }
  return { cv, t };
}
function beacon(parent, x, y, z) {
  DYN.add(box(0.06, 0.5, 0.06, M.dark, x, y - 0.3, z, parent));
  const lamp = new THREE.Mesh(new THREE.CylinderGeometry(0.11, 0.11, 0.22, 10), new THREE.MeshStandardMaterial({ color: 0x221a12, emissive: 0 }));
  lamp.position.set(x, y, z);
  lamp.add(new THREE.Mesh(new THREE.CylinderGeometry(0.13, 0.13, 0.24, 6, 1, true), new THREE.MeshBasicMaterial({ color: 0x111111, wireframe: true })));
  parent.add(lamp);
  DYN.add(lamp);
  return lamp;
}
function addStation(id, group, lamp, light, board, tagY) {
  const el = document.createElement('div');
  el.className = 'tag';
  const obj = new CSS2DObject(el);
  obj.position.y = tagY;
  group.add(obj);
  stations[id] = { id, group, lamp, light, board, el, state: 'idle', until: 0, shown: '', task: 'standing by', log: [], dirty: true };
}

const dais = new THREE.Group();
dais.position.set(0, 0, -1.5);
scene.add(dais);
const table = new THREE.Mesh(new THREE.CylinderGeometry(1.5, 1.7, 0.95, 8), M.steel);
table.position.y = 0.48; dais.add(table);
const tableTop = new THREE.Mesh(new THREE.CylinderGeometry(1.55, 1.55, 0.08, 8), M.red);
tableTop.position.y = 0.99; dais.add(tableTop);
const daisLight = new THREE.PointLight(0xfff1d8, 0, 5);
daisLight.position.set(0, 2.4, 0.6); dais.add(daisLight);
addStation('COMMAND', dais, beacon(dais, 1.25, 1.45, 0.4), daisLight, jobBoard(dais, 1.9, 1.0, 0, 1.75, 0.2), 2.75);

IDS.forEach((id, i) => {
  const th = THREE.MathUtils.degToRad(-72 + i * 28.8);
  const g = new THREE.Group();
  g.position.set(7.4 * Math.sin(th), 0, -1.6 - 4.9 * Math.cos(th));
  scene.add(g);
  g.lookAt(0, 0, -1.5); // local +z faces the command table
  box(2.4, 0.85, 1.0, M.steel, 0, 0.425, 0, g);
  box(2.5, 0.1, 0.1, M.hazard, 0, 0.05, 0.52, g);
  box(2.4, 0.06, 1.04, M.dark, 0, 0.88, 0, g);
  const board = jobBoard(g, 1.9, 1.15, 0, 2.7, -0.35); // above the operators' heads, readable from both sides
  box(0.08, 1.5, 0.08, M.dark, -0.9, 1.4, -0.35, g); box(0.08, 1.5, 0.08, M.dark, 0.9, 1.4, -0.35, g);
  for (const [x, ry] of [[-1.05, 0.5], [1.05, -0.5]]) box(0.55, 0.42, 0.05, M.dark, x, 1.3, -0.25, g).rotation.y = ry;
  // armored operator in the chair, back to the table
  box(0.62, 0.42, 0.55, M.dark, 0, 0.5, 0.95, g);
  box(0.72, 0.78, 0.46, M.steel, 0, 1.15, 0.85, g);
  box(0.38, 0.26, 0.54, M.red, -0.49, 1.48, 0.85, g);
  box(0.38, 0.26, 0.54, M.red, 0.49, 1.48, 0.85, g);
  box(0.36, 0.34, 0.4, M.steel, 0, 1.82, 0.85, g);
  const light = new THREE.PointLight(0xfff1d8, 0, 4);
  light.position.set(0, 2.2, 0.2); g.add(light);
  addStation(id, g, beacon(g, 1.05, 1.5, 0.35), light, board, 3.55);
});

// ---------- station state + job boards ----------
const STATE_HEX = { idle: 0x000000, working: 0xd8ffd0, alert: 0xffa020, error: 0xff2a1a };
const AGENT_HEX = { COMMAND: 0xfff1d8, FEED: 0x2f6db5, RANGE: 0xc9a227, TRIGGER: 0xb8322a, RISK: 0x2e8b6a, EXEC: 0xdcdcd6, LEDGER: 0x7a4fa0 }; // warden paint
function setState(id, state, ms) {
  const st = stations[id];
  if (!st || st.state === 'error') return;
  st.state = state;
  st.until = state === 'error' ? Infinity : performance.now() + (ms ?? (state === 'alert' ? 3000 : 700));
}
function task(id, text, logIt = true) {
  const st = stations[id];
  st.task = text;
  if (logIt) { st.log.unshift(`${S.clock} ${text.split('\n')[0]}`); st.log.length = Math.min(st.log.length, 8); }
  st.dirty = true;
}
function wrap(g, text, maxW) {
  const out = [];
  for (const para of String(text).split('\n')) {
    let line = '';
    for (const w of para.split(' ')) {
      const t = line ? `${line} ${w}` : w;
      if (g.measureText(t).width > maxW && line) { out.push(line); line = w; } else line = t;
    }
    out.push(line);
  }
  return out;
}
function drawBoard(st) {
  const key = `${st.state}|${st.task}|${st.log.slice(1, 4).join('|')}`;
  st.dirty = false;
  if (key === st.drawn) return false; // same text: skip the 2048 px redraw and upload
  st.drawn = key;
  const { cv, t } = st.board, g = cv.getContext('2d', { willReadFrequently: true }), k = cv.width / 512, W = 512, H = cv.height / k;
  g.setTransform(k, 0, 0, k, 0, 0);
  const ink = st.state === 'error' ? RED : st.state === 'alert' ? AMBER : PHOSPHOR;
  g.fillStyle = '#070b06'; g.fillRect(0, 0, W, H);
  g.fillStyle = `#${AGENT_HEX[st.id].toString(16).padStart(6, '0')}`;
  g.fillRect(0, 0, W, 8); // agent color bar, same paint as the warden
  g.fillStyle = ink;
  g.font = 'bold 34px "Cascadia Mono", Consolas, monospace';
  g.fillText(st.id, 18, 44);
  g.font = '20px "Cascadia Mono", Consolas, monospace';
  g.globalAlpha = 0.7;
  g.fillText(`${JOBS[st.id]} · ${st.state === 'idle' ? 'idle' : st.state.toUpperCase()}`, 18, 72);
  g.globalAlpha = 1;
  g.font = '24px "Cascadia Mono", Consolas, monospace';
  let y = 112;
  for (const l of wrap(g, st.task, W - 36).slice(0, 4)) { g.fillText(l, 18, y); y += 30; }
  g.font = '17px "Cascadia Mono", Consolas, monospace';
  g.globalAlpha = 0.55;
  for (const l of st.log.slice(1, 4)) { if (y > H - 12) break; g.fillText(l.slice(0, 44), 18, y + 6); y += 22; }
  g.globalAlpha = 1;
  for (let r = 0; r < H; r += 3) { g.fillStyle = 'rgba(0,0,0,.22)'; g.fillRect(0, r, W, 1); } // CRT rows
  t.needsUpdate = true;
  return true;
}

// ---------- boss walk mode ----------
const walk = { on: false, yaw: 0, pitch: 0, keys: {}, drag: false, touchFwd: 0 };
const EYE = 1.72;
const _wp = new THREE.Vector3();
function colliders() {
  return [{ x: 0, z: -1.5, r: 2.05 }, ...IDS.map((id) => { stations[id].group.getWorldPosition(_wp); return { x: _wp.x, z: _wp.z, r: 1.45 }; })];
}
const COLLIDE = colliders();
function lockPointer() {
  try { const p = renderer.domElement.requestPointerLock?.(); p?.catch?.(() => {}); } catch { /* refused inside some frames: drag to look */ }
}
function enterWalk() {
  walk.on = true;
  document.body.classList.add('walking');
  controls.enabled = false;
  camera.position.set(0, EYE, 7.4);
  walk.yaw = 0; walk.pitch = -0.04;
  camera.rotation.set(walk.pitch, walk.yaw, 0, 'YXZ');
  $('walk').textContent = 'Back to overview';
  lockPointer();
}
function exitWalk() {
  walk.on = false;
  document.body.classList.remove('walking');
  if (document.pointerLockElement) document.exitPointerLock();
  camera.position.copy(OVERVIEW.pos);
  controls.target.copy(OVERVIEW.target);
  controls.enabled = true;
  $('walk').textContent = 'Walk the floor';
  $('inspect').hidden = true;
  inspectShown = '';
}
$('walk').onclick = () => (walk.on ? exitWalk() : enterWalk());
addEventListener('keydown', (e) => {
  if (e.code === 'Escape' && walk.on) exitWalk();
  if (e.code === 'KeyF' && !e.repeat) (walk.on ? exitWalk() : enterWalk());
  if (walk.on && e.code.startsWith('Arrow')) e.preventDefault();
  walk.keys[e.code] = true;
});
addEventListener('keyup', (e) => { walk.keys[e.code] = false; });
addEventListener('blur', () => { walk.keys = {}; });
const look = (dx, dy, k) => {
  walk.yaw -= dx * k;
  walk.pitch = THREE.MathUtils.clamp(walk.pitch - dy * k, -1.2, 1.2);
};
renderer.domElement.addEventListener('pointerdown', (e) => {
  if (!walk.on) return;
  walk.drag = true;
  if (e.pointerType === 'mouse' && !document.pointerLockElement) lockPointer();
});
addEventListener('pointerup', () => { walk.drag = false; });
addEventListener('pointermove', (e) => {
  if (!walk.on) return;
  if (document.pointerLockElement === renderer.domElement) look(e.movementX, e.movementY, 0.0022);
  else if (walk.drag) look(e.movementX, e.movementY, 0.005);
});
for (const [id, dir] of [['fwd', 1], ['back', -1]]) {
  const b = $(id);
  b.addEventListener('pointerdown', (e) => { e.stopPropagation(); walk.touchFwd = dir; });
  for (const ev of ['pointerup', 'pointerleave', 'pointercancel']) b.addEventListener(ev, () => { walk.touchFwd = 0; });
}
function stepWalk(dt) {
  const k = walk.keys, f = (k.KeyW || k.ArrowUp ? 1 : 0) - (k.KeyS || k.ArrowDown ? 1 : 0) + walk.touchFwd;
  const s = (k.KeyD ? 1 : 0) - (k.KeyA ? 1 : 0);
  if (k.ArrowLeft) walk.yaw += dt * 1.8;
  if (k.ArrowRight) walk.yaw -= dt * 1.8;
  const speed = (k.ShiftLeft || k.ShiftRight ? 5.5 : 2.8) * dt;
  const fx = -Math.sin(walk.yaw), fz = -Math.cos(walk.yaw);
  const p = camera.position;
  const nx = p.x + (fx * f - fz * s) * speed, nz = p.z + (fz * f + fx * s) * speed;
  if (walkGrid) { // slide along whatever the baked depot puts in the way
    if (free(nx, nz)) { p.x = nx; p.z = nz; } else if (free(nx, p.z)) p.x = nx; else if (free(p.x, nz)) p.z = nz;
  } else {
    p.x = nx; p.z = nz;
    for (const c of COLLIDE) {
      const dx = p.x - c.x, dz = p.z - c.z, d = Math.hypot(dx, dz);
      if (d < c.r) { p.x = c.x + (dx / (d || 1)) * c.r; p.z = c.z + (dz / (d || 1)) * c.r; }
    }
  }
  p.x = THREE.MathUtils.clamp(p.x, -11.3, 11.3);
  p.z = THREE.MathUtils.clamp(p.z, -7.4, p.x > -1.1 && p.x < 1.1 ? 9.5 : 7.7); // the door gap lets you step out
  p.y = EYE + ((f || s) && !reduced ? Math.sin(performance.now() / 160) * 0.025 : 0);
  camera.rotation.set(walk.pitch, walk.yaw, 0, 'YXZ');
  let best = null, bestD = 5.5; // the agent you are looking at, within reach
  for (const st of Object.values(stations)) {
    st.group.getWorldPosition(_wp);
    const dx = _wp.x - p.x, dz = _wp.z - p.z, d = Math.hypot(dx, dz);
    if (d < bestD && (dx * fx + dz * fz) / (d || 1) > 0.3) { best = st; bestD = d; }
  }
  showInspect(best);
}
// Walk collision from the depot's own triangles: any geometry between shin and head height blocks a 20 cm cell.
const GRID = { cell: 0.2, x0: -13, z0: -9, w: 130, h: 100 };
let walkGrid = null;
function buildWalkGrid(root) {
  const g = new Uint8Array(GRID.w * GRID.h), a = new THREE.Vector3(), b = new THREE.Vector3(), c = new THREE.Vector3();
  const cx = (x) => Math.floor((x - GRID.x0) / GRID.cell), cz = (z) => Math.floor((z - GRID.z0) / GRID.cell);
  root.updateMatrixWorld(true);
  root.traverse((o) => {
    if (!o.isMesh) return;
    const pos = o.geometry.attributes.position, idx = o.geometry.index, n = idx ? idx.count : pos.count;
    for (let i = 0; i < n; i += 3) {
      const [i0, i1, i2] = idx ? [idx.getX(i), idx.getX(i + 1), idx.getX(i + 2)] : [i, i + 1, i + 2];
      a.fromBufferAttribute(pos, i0).applyMatrix4(o.matrixWorld);
      b.fromBufferAttribute(pos, i1).applyMatrix4(o.matrixWorld);
      c.fromBufferAttribute(pos, i2).applyMatrix4(o.matrixWorld);
      if (Math.max(a.y, b.y, c.y) < 0.3 || Math.min(a.y, b.y, c.y) > 1.85) continue; // floor decals and overhead structure
      for (let x = Math.max(0, cx(Math.min(a.x, b.x, c.x))); x <= Math.min(GRID.w - 1, cx(Math.max(a.x, b.x, c.x))); x++)
        for (let z = Math.max(0, cz(Math.min(a.z, b.z, c.z))); z <= Math.min(GRID.h - 1, cz(Math.max(a.z, b.z, c.z))); z++) g[z * GRID.w + x] = 1;
    }
  });
  return g;
}
const blocked = (x, z) => {
  const ix = Math.floor((x - GRID.x0) / GRID.cell), iz = Math.floor((z - GRID.z0) / GRID.cell);
  return ix < 0 || iz < 0 || ix >= GRID.w || iz >= GRID.h || walkGrid[iz * GRID.w + ix] === 1;
};
const R = 0.28; // body radius
const free = (x, z) => !blocked(x - R, z - R) && !blocked(x + R, z - R) && !blocked(x - R, z + R) && !blocked(x + R, z + R) && !blocked(x, z);

let inspectShown = '';
function showInspect(st) {
  const key = st ? `${st.id}|${st.state}|${st.task}|${st.log[0] ?? ''}` : '';
  if (key === inspectShown) return;
  inspectShown = key;
  $('inspect').hidden = !st;
  if (!st) return;
  $('i-name').textContent = st.id;
  $('i-job').textContent = `${JOBS[st.id]} · ${st.state === 'idle' ? 'idle' : st.state}`;
  $('i-task').textContent = st.task;
  $('i-log').replaceChildren(...st.log.map((l) => Object.assign(document.createElement('li'), { textContent: l })));
}

// ---------- render loop ----------
const clock = new THREE.Clock();
let frames = 0, fpsT = 0;
const frameDts = [];
renderer.setAnimationLoop(() => {
  const dt = Math.min(clock.getDelta(), 0.1), t = clock.elapsedTime, now = performance.now();
  if (walk.on) stepWalk(dt); else controls.update();
  for (const s of shutters) s.g.position.y += (s.y - s.g.position.y) * Math.min(1, dt * (reduced ? 30 : 2.5));
  let boards = 0;
  for (const st of Object.values(stations)) {
    if (st.state !== 'idle' && st.state !== 'error' && now > st.until) st.state = 'idle';
    const k = st.state === 'idle' ? 0 : st.state === 'error' && !reduced ? (Math.floor(t * 4) % 2 ? 1 : 0.2) : 1; // 2 Hz strobe on error
    const hex = st.state === 'working' ? AGENT_HEX[st.id] : STATE_HEX[st.state];
    st.lamp.material.emissive.setHex(hex);
    st.lamp.material.emissiveIntensity = 3 * k;
    if (st.state === 'working' && !reduced) st.lamp.rotation.y += dt * 9; // beacon turns while the agent works
    st.light.color.setHex(st.state === 'idle' ? 0xfff1d8 : hex);
    st.light.intensity = 5 * k;
    const label = `${st.id}|${st.state}`;
    if (st.shown !== label) { // text too: color is never the only signal
      st.shown = label;
      st.el.dataset.state = st.state;
      st.el.textContent = st.state === 'idle' ? st.id : `${st.id} · ${st.state.toUpperCase()}`;
      st.dirty = true;
    }
    if (st.dirty && boards < 1 && drawBoard(st)) boards++; // at most one 2048 px board upload per frame
  }
  if (S.wallDirty) { S.wallDirty = false; drawWall(); }
  composer.render();
  labels.render(scene, camera);
  frames++; fpsT += dt; frameDts.push(dt);
  if (fpsT >= 1.5) {
    frameDts.sort((a, b) => a - b);
    const fps = 1 / frameDts[frameDts.length >> 1]; // median frame, not the average
    frameDts.length = 0;
    // hold 60: trade resolution for frame rate, then win it back when there is headroom
    const next = fps < 55 ? Math.max(0.6, pixelRatio - 0.15) : fps > 59 ? Math.min(MAX_PR, pixelRatio + 0.05) : pixelRatio;
    if (next !== pixelRatio) { pixelRatio = next; renderer.setPixelRatio(pixelRatio); composer.setPixelRatio(pixelRatio); }
    $('fps').textContent = `${Math.round(fps)} fps · ${Math.round(pixelRatio * 100)}% res`;
    frames = 0; fpsT = 0;
  }
});

// ---------- sound: synthesized, off until the user turns it on ----------
let ac = null;
function tone(f1, f2, dur, type = 'sine', vol = 0.12, delay = 0) {
  if (!ac || ac.state !== 'running') return;
  const t0 = ac.currentTime + delay, o = ac.createOscillator(), g = ac.createGain();
  o.type = type;
  o.frequency.setValueAtTime(f1, t0);
  o.frequency.exponentialRampToValueAtTime(f2, t0 + dur);
  g.gain.setValueAtTime(vol, t0);
  g.gain.exponentialRampToValueAtTime(0.0001, t0 + dur);
  o.connect(g).connect(ac.destination);
  o.start(t0); o.stop(t0 + dur);
}
const SFX = {
  shutter: () => { tone(90, 40, 0.6, 'sawtooth', 0.09); tone(1800, 1200, 0.05, 'square', 0.03, 0.55); },
  signal: () => { tone(880, 880, 0.08, 'square', 0.05); tone(1320, 1320, 0.1, 'square', 0.05, 0.09); },
  fill: () => tone(440, 880, 0.25, 'triangle', 0.12),
  target: () => { tone(660, 990, 0.18, 'sine', 0.12); tone(990, 1320, 0.3, 'sine', 0.1, 0.12); },
  stop: () => tone(170, 55, 0.45, 'sawtooth', 0.1),
  kill: () => { for (let i = 0; i < 4; i++) tone(560, 380, 0.22, 'sawtooth', 0.08, i * 0.26); },
};
$('sound').onclick = async () => {
  if (!ac) {
    ac = new AudioContext();
    const hum = ac.createOscillator(), g = ac.createGain(), lp = ac.createBiquadFilter(); // ballast hum of the sodium lamps
    hum.type = 'sawtooth'; hum.frequency.value = 120; g.gain.value = 0.006; lp.frequency.value = 260;
    hum.connect(lp).connect(g).connect(ac.destination);
    hum.start();
  } else if (ac.state === 'running') await ac.suspend();
  else await ac.resume();
  const live = ac.state === 'running';
  $('sound').textContent = `Sound: ${live ? 'on' : 'off'}`;
  $('sound').setAttribute('aria-pressed', String(live));
};

// ---------- events -> HUD, wall and agent tasks ----------
function log(text, cls = '') {
  const d = document.createElement('div');
  d.className = cls; d.textContent = text;
  $('log').prepend(d);
  while ($('log').children.length > 60) $('log').lastChild.remove();
}
const phase = () => S.killed ? 'KILLED: trading halted' : S.done ? 'done for the day' : S.pos ? 'in position'
  : S.plan ? 'entry at next bar open' : S.rng.locked ? 'watching for breakout' : 'building opening range';
const play = (fx) => { if (!S.quiet) fx(); };

function on(ev) {
  if (ev.type === 'job') { if (!S.quiet) setState(ev.station, ev.alert ? 'alert' : 'working'); return; }
  if (ev.type !== 'bar') {
    S.events++;
    task('LEDGER', `${S.events} entries today\nlast: ${ev.type}`, false);
    const L = stations.LEDGER.log; L.unshift(`${S.clock} wrote ${ev.type}`); L.length = Math.min(L.length, 8);
  }
  switch (ev.type) {
    case 'day':
      Object.assign(S, { bars: [], rng: { hi: NaN, lo: NaN, locked: false }, plan: null, pos: null, done: false, events: 0, symbol: ev.symbol, equity: ev.equity, clock: '--:--', wallDirty: true });
      shutters[0].y = WALL.y + WALL.h / 2 - 0.2; shutters[1].y = WALL.y - WALL.h / 2 + 0.2;
      for (const st of Object.values(stations)) { st.log = []; st.task = 'standing by'; st.dirty = true; }
      $('sym').textContent = `${ev.symbol} · ${ev.date}`;
      $('eq').textContent = fmt(ev.equity);
      $('range').textContent = 'building…'; $('posn').textContent = 'flat';
      task('COMMAND', `new session ${ev.date}\nequity ${fmt(ev.equity)}`);
      break;
    case 'bar': {
      const b = ev.bar; S.bars.push(b); S.clock = etHHMM(b.t); S.wallDirty = true;
      task('FEED', `bar ${S.clock} ET\nO ${fmt(b.o)}  H ${fmt(b.h)}\nL ${fmt(b.l)}  C ${fmt(b.c)}`, S.bars.length % 30 === 1);
      if (!S.rng.locked && S.clock < RULES.rangeEnd) {
        S.rng.hi = Math.max(Number.isFinite(S.rng.hi) ? S.rng.hi : -Infinity, b.h);
        S.rng.lo = Math.min(Number.isFinite(S.rng.lo) ? S.rng.lo : Infinity, b.l);
        task('RANGE', `building ${RULES.rangeStart}–09:44 · bar ${S.bars.length} of 15\nhigh ${fmt(S.rng.hi)}  low ${fmt(S.rng.lo)}`, false);
      } else if (S.rng.locked && !S.plan && !S.pos && !S.done) {
        task('TRIGGER', `watching: needs a close above ${fmt(S.rng.hi)} or below ${fmt(S.rng.lo)}\nlast close ${fmt(b.c)} · stops looking at ${RULES.entryCutoff}`, false);
      } else if (S.pos) {
        const open = (S.pos.side === 'long' ? b.c - S.pos.entry : S.pos.entry - b.c) * S.pos.qty;
        task('EXEC', `holding ${S.pos.side} ${S.pos.qty} @ ${fmt(S.pos.entry)}\nnow ${fmt(b.c)} · open P&L ${fmt(open)}\nstop ${fmt(S.pos.stop)} · target ${fmt(S.pos.target)}`, false);
      }
      task('COMMAND', `${phase()}\n${S.clock} ET · ${S.symbol}`, false);
      if (!S.quiet) $('phase').textContent = phase();
      return;
    }
    case 'range':
      Object.assign(S.rng, { hi: ev.hi, lo: ev.lo, locked: true }); S.wallDirty = true; play(SFX.shutter);
      $('range').textContent = `${fmt(ev.lo)} – ${fmt(ev.hi)}`;
      task('RANGE', `locked at ${RULES.rangeEnd}\nhigh ${fmt(ev.hi)}  low ${fmt(ev.lo)}\nwidth ${fmt(ev.hi - ev.lo)}`);
      task('TRIGGER', `armed: needs a close above ${fmt(ev.hi)} or below ${fmt(ev.lo)}`);
      log(`RANGE ${fmt(ev.lo)}–${fmt(ev.hi)}`);
      break;
    case 'signal':
      S.plan = ev; S.wallDirty = true; play(SFX.signal);
      task('TRIGGER', `fired ${ev.side.toUpperCase()} on the ${etHHMM(ev.signalT)} close ${fmt(ev.signal)}`);
      task('RISK', `risk/share ${fmt(ev.risk)} · budget ${fmt(S.equity * RULES.riskPerTrade)}\nsize ${ev.qty} shares · cap ${fmt(S.equity * RULES.maxPositionPct)}\nstop ${fmt(ev.stop)} · target ${fmt(ev.target)}`);
      task('EXEC', `queued market ${ev.side === 'long' ? 'buy' : 'sell'} ${ev.qty} for the next open`);
      log(`SIGNAL ${ev.side.toUpperCase()} ${ev.qty} · stop ${fmt(ev.stop)} · target ${fmt(ev.target)} (${etHHMM(ev.signalT)} ET)`);
      break;
    case 'fill':
      S.pos = ev; S.plan = null; play(SFX.fill);
      $('posn').textContent = `${ev.side} ${ev.qty} @ ${fmt(ev.entry)}`;
      task('EXEC', `filled ${ev.side} ${ev.qty} @ ${fmt(ev.entry)}\nstop ${fmt(ev.stop)} · target ${fmt(ev.target)}`);
      log(`FILL ${ev.side} ${ev.qty} @ ${fmt(ev.entry)}`);
      break;
    case 'exit':
      S.pos = null; S.done = true; S.pnl += ev.pnl; S.wallDirty = true;
      play(ev.reason === 'target' ? SFX.target : SFX.stop);
      $('posn').textContent = 'flat';
      $('pnl').textContent = fmt(S.pnl); $('pnl').className = S.pnl >= 0 ? 'pos' : 'neg';
      task('EXEC', `closed at ${ev.reason} @ ${fmt(ev.exit)}\nP&L ${fmt(ev.pnl)} · done for the day`);
      if (ev.reason !== 'target') task('RISK', `${ev.reason} exit took ${fmt(-ev.pnl)}\nplanned limit was ${fmt(ev.risk * ev.qty)}`);
      log(`EXIT ${ev.reason.toUpperCase()} @ ${fmt(ev.exit)} · P&L ${fmt(ev.pnl)}`, ev.pnl >= 0 ? 'pos' : 'neg');
      break;
    case 'skip':
      S.done = true; S.plan = null;
      task(ev.reason.includes('breakout') ? 'TRIGGER' : 'RISK', `no trade today: ${ev.reason}`);
      log(`NO TRADE: ${ev.reason}`);
      break;
    case 'order':
      task('EXEC', `broker order ${ev.status}${ev.existing ? ' (already placed)' : ''}\n${ev.side} ${ev.qty} · id ${String(ev.id).slice(0, 8)}`);
      log(`BROKER ORDER ${ev.status} · ${ev.side} ${ev.qty}`);
      break;
    case 'error':
      if (!S.quiet) setState('COMMAND', 'alert');
      task('COMMAND', `problem: ${ev.message}`);
      log(`ERROR ${ev.message}`, 'neg');
      break;
    case 'kill':
      S.killed = true; play(SFX.kill);
      for (const id in stations) { setState(id, 'error'); task(id, `halted: ${ev.reason}`); }
      $('kill').disabled = true; $('kill').textContent = 'KILLED';
      log(`KILL SWITCH: ${ev.reason}`, 'neg');
      break;
    default: return;
  }
  if (!S.quiet) $('phase').textContent = phase();
}

// ---------- baked Blender depot (blender/depot.py) ----------
// Lighting is baked in Cycles, so the room renders unlit: cheap enough for 60 fps, and it keeps the bounce light and AO.
function loadDepot() {
  const loader = new GLTFLoader().setMeshoptDecoder(MeshoptDecoder);
  const urls = ['./depot.glb', './depot.json']; // .json = same scene embedded, for hosts that cannot serve .glb
  const tryLoad = () => loader.load(urls.shift(), (gltf) => {
    const keep = (o) => { for (let p = o; p; p = p.parent) if (DYN.has(p)) return true; return false; };
    scene.traverse((o) => { if ((o.isMesh && !keep(o)) || o.isPointLight) o.visible = false; });
    gltf.scene.traverse((o) => {
      if (!o.isMesh) return;
      const m = o.material;
      if (m.map) m.map.anisotropy = ANISO; // keeps the 4K bakes sharp on the floor at a low angle
      o.material = new THREE.MeshBasicMaterial({ map: m.map ?? null, color: m.map ? 0xffffff : m.color, side: m.side });
      o.matrixAutoUpdate = false; o.updateMatrix();
    });
    scene.add(gltf.scene);
    walkGrid = buildWalkGrid(gltf.scene);
    scene.fog.near = 22; scene.fog.far = 60;
    $('fps').dataset.depot = 'baked';
  }, (e) => { if (e.total) $('fps').textContent = `loading depot ${(e.loaded / 1e6).toFixed(1)} / ${(e.total / 1e6).toFixed(1)} MB`; },
  () => { if (urls.length) tryLoad(); /* else the procedural office stays */ });
  tryLoad();
  new THREE.TextureLoader().load('./env.jpg', (t) => {
    t.mapping = THREE.EquirectangularReflectionMapping;
    t.colorSpace = THREE.SRGBColorSpace;
    scene.environment = t; // reflections on the live steel parts (shutters, beacons)
  }, undefined, () => {});
}
loadDepot();

// ---------- data sources ----------
async function connectServer() {
  const s = await (await fetch('./api/status')).json(); // throws on a static host
  $('mode').textContent = s.mode;
  $('note').textContent = s.mode === 'SIM' ? 'Synthetic prices, not market data.' : 'Alpaca paper account. No real money.';
  const es = new EventSource('./events');
  es.onmessage = (m) => on(JSON.parse(m.data));
  if (s.killed) on({ type: 'kill', reason: 'data/KILL present (delete it and restart to re-arm)' });
  $('kill').onclick = () => fetch('./api/kill', { method: 'POST' });
}
// GitHub Pages (owner.github.io/repo): read the bot's journal from the repo's bot-data branch.
async function connectGitHub() {
  if (!location.hostname.endsWith('.github.io')) throw new Error('not on GitHub Pages');
  const owner = location.hostname.split('.')[0];
  const repo = location.pathname.split('/').filter(Boolean)[0] || `${owner}.github.io`;
  const url = `https://api.github.com/repos/${owner}/${repo}/contents/live/today.json?ref=bot-data`;
  let seen = 0, date = null;
  const queue = [];
  const pull = async (first) => {
    const r = await fetch(url, { headers: { Accept: 'application/vnd.github.raw+json' }, cache: 'no-store' });
    if (!r.ok) throw new Error(`bot data ${r.status}`);
    const d = await r.json();
    if (d.date !== date) { date = d.date; seen = 0; }
    const fresh = d.events.slice(seen);
    seen = d.events.length;
    $('note').textContent = `Bot runs on GitHub Actions against an Alpaca paper account. Last update ${new Date(d.updated).toLocaleTimeString()}.`;
    if (first) { S.quiet = true; for (const e of fresh) on(e); S.quiet = false; $('phase').textContent = phase(); }
    else queue.push(...fresh);
  };
  await pull(true);
  $('mode').textContent = 'LIVE · PAPER';
  setInterval(() => pull(false).catch((e) => log(`update failed: ${e.message}`, 'neg')), 90e3); // 40 calls/h, under GitHub's 60/h
  setInterval(() => { if (queue.length) on(queue.shift()); }, 120); // replay new events at a readable pace
  $('kill').textContent = 'Kill switch (GitHub)';
  $('kill').onclick = () => window.open(`https://github.com/${owner}/${repo}/actions/workflows/kill.yml`, '_blank', 'noopener');
}
function localSim(why) {
  $('mode').textContent = 'SIM';
  $('note').textContent = `${why} Synthetic prices made in your browser, not market data. No orders are sent.`;
  let equity = 100000, seed = 1, bars = [], i = 0, day = null;
  const timer = setInterval(() => {
    if (i >= bars.length) {
      if (day?.state.trade) equity += day.state.trade.pnl;
      bars = simDay(seed++); i = 0;
      day = createDay({ equity });
      on({ type: 'day', date: `sim-${seed - 1}`, equity: Math.round(equity * 100) / 100, symbol: 'SIM' });
    }
    stepBar(day, bars[i++], on);
  }, 250);
  $('kill').onclick = () => {
    clearInterval(timer);
    for (const e of day?.kill() ?? []) on(e);
    on({ type: 'kill', reason: 'manual kill switch' });
  };
}
connectServer()
  .catch(() => connectGitHub())
  .catch(() => localSim(location.hostname.endsWith('.github.io') ? 'No bot data yet, so this is a simulation.' : 'Demo.'));
