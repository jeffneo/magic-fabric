// Seam graph 3D: the canonical request, animated from recorded runs (runs.json).
// Three layers: home systems (top), the seam graph (middle), the runtime (bottom).
// Every glow is a crossing on a real plan's path; thickness is its certification
// status at the chosen moment.

import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { CSS2DRenderer, CSS2DObject } from 'three/addons/renderers/CSS2DRenderer.js';
import { EffectComposer } from 'three/addons/postprocessing/EffectComposer.js';
import { RenderPass } from 'three/addons/postprocessing/RenderPass.js';
import { UnrealBloomPass } from 'three/addons/postprocessing/UnrealBloomPass.js';
import { OutputPass } from 'three/addons/postprocessing/OutputPass.js';
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js';
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js';

// --- Palette and layout -----------------------------------------------------------
const COL = {
  idle: 0x2b6378, agent: 0xc990c0, user: 0x56c7e4, gold: 0xffdf81, bind: 0xffc354,
  alt: 0x8a7a50, cand: 0x9fb3bd, gov: 0xda7294, ok: 0x90cb62, bad: 0xf96746,
  plan: 0x8fe3e8, mirror: 0x30839d, data: 0x8fe3e8, home: 0x0a6190, runtime: 0x1f4b63,
};
const Y = { home: 85, graph: 0, runtime: -85 };
const KIND = {
  Agent: { x: -108, color: 0xc990c0, head: 'Principals' }, User: { x: -108, color: 0x56c7e4 },
  Process: { x: -84, color: 0xd8c7ae, head: 'Scopes' }, Scope: { x: -84, color: 0xffdf81 },
  Host: { x: -60, color: 0xa8acb2, head: 'Lines · domains' },
  BusinessLine: { x: -60, color: 0x8dcc93 }, Domain: { x: -60, color: 0x579380 },
  Mandate: { x: -36, color: 0xf79767, head: 'Mandates' },
  Concept: { x: -8, color: 0x4d8dda, head: 'Concepts' },
  Asset: { x: 22, color: 0xffc354, head: 'Assets' },
  Source: { x: 52, color: 0xd8c7ae, head: 'Sources' }, DataClass: { x: 52, color: 0xda7294 },
  Jurisdiction: { x: 80, color: 0x579380, head: 'Policies' }, PolicyRef: { x: 80, color: 0xc990c0 },
  ContextPlan: { x: 108, color: 0x8fe3e8, head: 'Plan' },
  KnowledgeItem: { x: 108, color: 0x90cb62 }, Episode: { x: 108, color: 0xecb4c9 },
};
const ORDER = Object.keys(KIND);
const LABELLED = new Set(['Agent', 'User', 'Mandate', 'Concept', 'Asset', 'Jurisdiction', 'ContextPlan', 'Episode', 'KnowledgeItem']);
const HOME = {
  a2a: { at: [-108, -26], title: 'A2A · MCP', sub: 'agents and tools' },
  openfga: { at: [-62, -26], title: 'OpenFGA', sub: 'relationships' },
  ossie: { at: [-8, -26], title: 'Apache Ossie', sub: 'business concepts' },
  datahub: { at: [30, -26], title: 'DataHub', sub: 'assets · lineage' },
  opa: { at: [80, -26], title: 'OPA', sub: 'data-class rules' },
  estate: { at: [52, 28], title: 'Postgres · Iceberg · Trino', sub: 'the data' },
  otel: { at: [108, 28], title: 'OpenTelemetry', sub: 'traces' },
};
const RUNTIME = {
  agent: { at: [-108, 0], title: 'Agent', sub: 'a_portfolio_analyst' },
  gateway: { at: [-74, 0], title: 'Gateway', sub: '' },
  planner: { at: [-36, 0], title: 'Planner', sub: 'scope → sources → plan' },
  authzen: { at: [2, 0], title: 'AuthZEN', sub: 'decision API' },
  tools: { at: [52, 0], title: 'Tools (MCP)', sub: 'run only the plan' },
};

// --- Data ---------------------------------------------------------------------------
const data = await (await fetch('runs.json', { cache: 'no-store' })).json();
document.getElementById('loading').remove();
const AGENT_UID = `openfga:agent:${data.agent}`;

// --- Scene --------------------------------------------------------------------------
const stage = document.getElementById('stage');
const renderer = new THREE.WebGLRenderer({ antialias: true });
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
renderer.setSize(Math.max(1, window.innerWidth), Math.max(1, window.innerHeight));
stage.appendChild(renderer.domElement);
const labelRenderer = new CSS2DRenderer({ element: document.getElementById('labels') });
labelRenderer.setSize(window.innerWidth, window.innerHeight);

const scene = new THREE.Scene();
scene.background = new THREE.Color(0x01121c);
scene.fog = new THREE.FogExp2(0x01121c, 0.0016);
const camera = new THREE.PerspectiveCamera(40, window.innerWidth / window.innerHeight, 1, 3000);
const VIEWS = {
  overview: { pos: new THREE.Vector3(0, 178, 372), target: new THREE.Vector3(0, 6, 0) },
  graph: { pos: new THREE.Vector3(14, 132, 212), target: new THREE.Vector3(14, -2, 6) },
};
const HOME_VIEW = VIEWS.overview.pos;
camera.position.copy(HOME_VIEW);
let tween = null;
function goView(name) {
  if (controls.autoRotate) return;
  const v = VIEWS[name];
  tween = { pos: v.pos.clone(), target: v.target.clone() };
  document.querySelectorAll('#views button').forEach(b => b.classList.toggle('on', b.dataset.v === name));
}
function offsetView() {
  const w = window.innerWidth, h = window.innerHeight;
  camera.setViewOffset(w, h, w > 1100 ? -w * 0.09 : 0, 0, w, h);
}
offsetView();
const controls = new OrbitControls(camera, renderer.domElement);
controls.enableDamping = true;
controls.addEventListener('start', () => { tween = null; });
controls.target.copy(VIEWS.overview.target);
controls.autoRotateSpeed = 0.6;
scene.add(new THREE.AmbientLight(0xffffff, 0.75));
const sun = new THREE.DirectionalLight(0xffffff, 0.9);
sun.position.set(80, 200, 120);
scene.add(sun);

const composer = new EffectComposer(renderer);
composer.addPass(new RenderPass(scene, camera));
const bloom = new UnrealBloomPass(new THREE.Vector2(window.innerWidth, window.innerHeight), 0.55, 0.45, 0.62);
composer.addPass(bloom);
composer.addPass(new OutputPass());

function label(html, cls, pos, parent = scene) {
  const el = document.createElement('div');
  el.className = cls;
  el.innerHTML = html;
  const obj = new CSS2DObject(el);
  // CSS2DRenderer owns the element's transform; offsets go through its anchor.
  if (cls.startsWith('note')) obj.center.set(0.5, -0.9);
  else if (cls.includes('sys')) obj.center.set(0.5, 1.5);
  else if (cls.startsWith('lbl')) obj.center.set(0.5, 1.7);
  else if (cls === 'layer') obj.center.set(0, 0.5);
  obj.position.copy(pos);
  parent.add(obj);
  return obj;
}

// Layers
for (const [name, y] of Object.entries(Y)) {
  const geo = new THREE.PlaneGeometry(256, 118);
  const plane = new THREE.Mesh(geo, new THREE.MeshBasicMaterial({
    color: 0x0a6190, transparent: true, opacity: name === 'graph' ? 0.09 : 0.06,
    side: THREE.DoubleSide, depthWrite: false }));
  plane.rotation.x = -Math.PI / 2;
  plane.position.y = y;
  scene.add(plane);
  const edge = new THREE.LineSegments(new THREE.EdgesGeometry(geo),
    new THREE.LineBasicMaterial({ color: 0x30839d, transparent: true, opacity: 0.55 }));
  edge.rotation.x = -Math.PI / 2;
  edge.position.y = y;
  scene.add(edge);
  const title = { home: 'Home systems · systems of record', graph: 'Seam graph · Neo4j', runtime: 'Runtime · one request' }[name];
  label(title, 'layer', new THREE.Vector3(-96, y + 1, -64));
}
for (const k of ORDER) if (KIND[k].head) label(KIND[k].head, 'layer', new THREE.Vector3(KIND[k].x, 0.5, 66));

// --- Elements with animated state ---------------------------------------------------
const lerp = (a, b, t) => a + (b - a) * t;
const nodes = new Map();   // uid -> node
const systems = new Map(); // key -> system box
const edges = new Map();   // id -> edge

function makeNode(n) {
  const kind = KIND[n.kind] ? n.kind : 'Asset';
  const base = new THREE.Color(KIND[kind].color);
  const mat = new THREE.MeshStandardMaterial({ color: base, emissive: base, emissiveIntensity: 0.1,
    roughness: 0.45, metalness: 0.1, transparent: true, opacity: 0.3 });
  const mesh = new THREE.Mesh(new THREE.SphereGeometry(2.4, 28, 18), mat);
  scene.add(mesh);
  const short = n.name.length > 30 ? n.name.slice(0, 29) + '…' : n.name;
  const lbl = label(short, 'lbl', new THREE.Vector3(), mesh);
  lbl.element.style.opacity = '0';
  const node = { ...n, kind, mesh, mat, lbl, base,
    cur: { o: 0.3, g: 0.1, s: 1, c: base.clone() }, tgt: { o: 0.3, g: 0.1, s: 1, c: base.clone() } };
  nodes.set(n.uid, node);
  return node;
}

function makeSystem(key, spec, layer) {
  const color = new THREE.Color(layer === 'home' ? COL.home : COL.runtime);
  const mat = new THREE.MeshStandardMaterial({ color, emissive: color, emissiveIntensity: 0.25,
    roughness: 0.5, transparent: true, opacity: 0.9 });
  const mesh = new THREE.Mesh(new RoundedBoxGeometry(24, 5, 11, 3, 1.2), mat);
  mesh.position.set(spec.at[0], Y[layer], spec.at[1]);
  scene.add(mesh);
  const lbl = label(`${spec.title}<small>${spec.sub}</small>`, 'lbl sys', new THREE.Vector3(), mesh);
  const sys = { key, layer, mesh, mat, lbl, base: color,
    cur: { o: 0.9, g: 0.25, c: color.clone() }, tgt: { o: 0.9, g: 0.25, c: color.clone() } };
  systems.set(key, sys);
  return sys;
}
for (const [k, s] of Object.entries(HOME)) makeSystem(k, s, 'home');
for (const [k, s] of Object.entries(RUNTIME)) makeSystem(k, s, 'runtime');

// Graph node positions: one column per kind group, spread in depth.
{
  const all = Object.values(data.nodes).map(makeNode);
  const cols = new Map();
  for (const n of all) {
    if (['ContextPlan', 'Episode', 'KnowledgeItem'].includes(n.kind)) continue;
    const x = KIND[n.kind].x;
    if (!cols.has(x)) cols.set(x, []);
    cols.get(x).push(n);
  }
  for (const [x, list] of cols) {
    list.sort((a, b) => ORDER.indexOf(a.kind) - ORDER.indexOf(b.kind) || a.name.localeCompare(b.name));
    const crowded = list.length > 8;
    const span = Math.min(crowded ? 106 : 96, (list.length - 1) * 22);
    list.forEach((n, i) => n.mesh.position.set(x + (crowded ? (i % 2 ? 6 : -6) : 0), Y.graph,
      list.length === 1 ? 0 : -span / 2 + (span * i) / (list.length - 1)));
  }
  for (const n of all) {
    if (n.kind === 'ContextPlan') n.mesh.position.set(108, Y.graph, -22);
    if (n.kind === 'KnowledgeItem') n.mesh.position.set(108, Y.graph, 0);
    if (n.kind === 'Episode') n.mesh.position.set(108, Y.graph, 22);
  }
}

function arc(a, b, lift = 0.08) {
  const m = a.clone().lerp(b, 0.5).add(new THREE.Vector3(0, 2 + a.distanceTo(b) * lift, 0));
  return new THREE.QuadraticBezierCurve3(a.clone(), m, b.clone());
}
class SubCurve extends THREE.Curve {
  constructor(curve, t0, t1) { super(); this.curve = curve; this.t0 = t0; this.t1 = t1; }
  getPoint(t, target = new THREE.Vector3()) { return this.curve.getPoint(this.t0 + (this.t1 - this.t0) * t, target); }
}
function dashedTube(curve, radius, dashes = 12) {
  const parts = [];
  for (let i = 0; i < dashes; i++) {
    parts.push(new THREE.TubeGeometry(new SubCurve(curve, i / dashes, (i + 0.55) / dashes), 3, radius, 5, false));
  }
  return mergeGeometries(parts);
}

for (const e of data.edges) {
  const a = nodes.get(e.from), b = nodes.get(e.to);
  if (!a || !b) continue;
  const curve = arc(a.mesh.position, b.mesh.position);
  const mk = geo => {
    const m = new THREE.Mesh(geo, new THREE.MeshBasicMaterial({ color: COL.idle, transparent: true, opacity: 0.2, depthWrite: false }));
    scene.add(m);
    return m;
  };
  const solid = mk(new THREE.TubeGeometry(curve, 24, 0.55, 6, false));
  const dashed = mk(dashedTube(curve, 0.22));
  edges.set(e.id, { ...e, curve, solid, dashed, status: null,
    cur: { o: 0.2, c: new THREE.Color(COL.idle) }, tgt: { o: 0.2, c: new THREE.Color(COL.idle) } });
}

// Mirror lines: each home system to the graph nodes it owns.
const mirrors = [];
function ownerOf(n) {
  if (['User', 'Process', 'Host', 'Scope', 'BusinessLine', 'Mandate', 'Agent'].includes(n.kind)) return 'openfga';
  if (['Domain', 'Concept'].includes(n.kind)) return 'ossie';
  if (['Asset', 'Source'].includes(n.kind)) return 'datahub';
  if (n.kind === 'DataClass') return 'opa';
  if (n.kind === 'PolicyRef') return n.uid.startsWith('opa:') ? 'opa' : 'openfga';
  if (n.kind === 'Episode') return 'otel';
  return null;
}
for (const n of nodes.values()) {
  const owners = [ownerOf(n), n.kind === 'Agent' ? 'a2a' : null].filter(Boolean);
  for (const o of owners) {
    const from = systems.get(o).mesh.position, to = n.mesh.position;
    const geo = new THREE.BufferGeometry().setFromPoints([from, to]);
    const line = new THREE.Line(geo, new THREE.LineBasicMaterial({ color: COL.mirror, transparent: true, opacity: 0.05 }));
    scene.add(line);
    mirrors.push({ line, node: n, from: from.clone(), to: to.clone(), cur: 0.05, tgt: 0.05 });
  }
}

// --- Transients: links, pulses and notes made by a step ------------------------------
let transients = [];
let pulses = [];
const clock = new THREE.Clock();
const now = () => clock.getElapsedTime() * 1000;

function link(curve, color, opacity = 0.7, radius = 0.35) {
  const mesh = new THREE.Mesh(new THREE.TubeGeometry(curve, 40, radius, 6, false),
    new THREE.MeshBasicMaterial({ color, transparent: true, opacity: 0, depthWrite: false }));
  scene.add(mesh);
  const t = { mesh, curve, cur: 0, tgt: opacity };
  transients.push(t);
  return t;
}
function note(uid, text, good = false, sys = false) {
  const host = sys ? systems.get(uid) : nodes.get(uid);
  if (!host) return;
  const obj = label(text, `note${good ? ' good' : ''}`, new THREE.Vector3(), host.mesh);
  transients.push({ obj });
}
function pulse(curve, color, delay = 0, dur = 650, loop = false, size = 1.15) {
  const mesh = new THREE.Mesh(new THREE.SphereGeometry(size, 12, 10), new THREE.MeshBasicMaterial({ color }));
  mesh.visible = false;
  scene.add(mesh);
  pulses.push({ mesh, curve, t0: now() + delay, dur, loop });
}
function pos(uid) { return nodes.get(uid)?.mesh.position; }
function sysPos(key) { return systems.get(key).mesh.position; }
function pulseWalk(walk, color, delay = 0, hop = 420) {
  for (let i = 0; i + 1 < walk.length; i++) {
    const a = pos(walk[i]), b = pos(walk[i + 1]);
    if (a && b) pulse(arc(a, b), color, delay + i * hop, hop);
  }
}
function clearTransients() {
  for (const t of transients) {
    if (t.mesh) { scene.remove(t.mesh); t.mesh.geometry.dispose(); t.mesh.material.dispose(); }
    if (t.obj) { t.obj.parent.remove(t.obj); t.obj.element.remove(); }
  }
  for (const p of pulses) { scene.remove(p.mesh); p.mesh.geometry.dispose(); p.mesh.material.dispose(); }
  transients = []; pulses = [];
}

// --- Controls state -----------------------------------------------------------------
const state = { principal: 'autonomous', route: 'mcp', gateway: 'none', engines: 'both', token: 'rfc8693', step: 0, t: null, playing: false };
// The slider steps through the moments crossings changed state (first assertion,
// certification, supersession), then "now".
const changes = [...new Set(data.edges.flatMap(e => e.versions.flatMap(v => [v.validFrom, v.validTo]))
  .filter(Boolean).map(Date.parse).filter(Number.isFinite))].sort((a, b) => a - b);
const tMax = Date.now();

function statusAt(e, t) {
  if (e.synthetic) return 'certified';
  const v = e.versions.find(v => Date.parse(v.validFrom) <= t && (!v.validTo || Date.parse(v.validTo) > t));
  return v ? v.status : null;
}

// --- Highlight helpers ---------------------------------------------------------------
function lightNode(uid, color = null, glow = 1, k = 1, labelIt = true) {
  const n = nodes.get(uid);
  if (!n) return;
  n.tgt.o = Math.max(n.tgt.o, lerp(0.3, 1, k));
  n.tgt.g = Math.max(n.tgt.g, glow * k);
  n.tgt.s = 1 + 0.25 * k;
  if (color !== null) n.tgt.c.set(color);
  if (!labelIt || k < 1 || !LABELLED.has(n.kind)) return;
  n.lbl.element.classList.add('on');
  n.lbl.element.style.opacity = '1';
}
function showNode(uid, k = 1) {
  const n = nodes.get(uid);
  if (!n) return;
  n.tgt.o = Math.max(n.tgt.o, 0.7 * k); n.tgt.s = 1;
}
function lightEdge(id, color, k = 1, opacity = 0.95) {
  const e = edges.get(id);
  if (!e || !e.status) return;
  e.tgt.o = Math.max(e.tgt.o, opacity * lerp(0.45, 1, k));
  e.tgt.c.set(color);
}
function lightWalk(w, color, k = 1, nodeColor = null, ends = true) {
  w.edges.forEach(id => lightEdge(id, color, k));
  w.nodes.forEach((uid, i) => lightNode(uid, nodeColor, 0.7, k, ends && (i === 0 || i === w.nodes.length - 1)));
}
function sysGlow(key, g = 1, color = null) {
  const s = systems.get(key);
  s.tgt.g = g; s.tgt.o = g > 0.15 ? 0.95 : 0.35;
  if (color !== null) s.tgt.c.set(color);
  s.lbl.element.classList.toggle('dim', g <= 0.15);
}

function baseline() {
  clearTransients();
  const t = state.t ?? tMax;
  for (const n of nodes.values()) {
    const hidden = n.kind === 'ContextPlan' || n.kind === 'Episode';
    n.tgt.o = hidden ? 0 : 0.3; n.tgt.g = 0.08; n.tgt.s = hidden ? 0.01 : 1; n.tgt.c.copy(n.base);
    n.lbl.element.classList.remove('on');
    n.lbl.element.style.opacity = '0';
  }
  for (const e of edges.values()) {
    e.status = statusAt(e, t);
    e.solid.visible = e.status === 'certified';
    e.dashed.visible = e.status !== null && e.status !== 'certified';
    e.tgt.o = e.synthetic ? 0 : e.status === 'certified' ? 0.22 : e.status ? 0.28 : 0;
    e.tgt.c.set(e.status && e.status !== 'certified' ? COL.cand : COL.idle);
  }
  for (const s of systems.values()) { s.tgt.g = 0.25; s.tgt.o = 0.9; s.tgt.c.copy(s.base); s.lbl.element.classList.remove('dim'); }
  for (const m of mirrors) m.tgt = 0.05;
}

// --- The run being shown ---------------------------------------------------------------
const run = () => data.runs[state.principal];
const auto = () => data.runs.autonomous;
const delegated = () => state.principal !== 'autonomous';
const userUid = () => (run().onBehalfOf ? `openfga:user:${run().onBehalfOf}` : null);
const viaGateway = () => state.route === 'mcp' && state.gateway !== 'none';
const hop = name => run().hops.find(h => h.hop === name);
const conceptName = uid => run().concepts.find(c => c.uid === uid)?.name ?? uid;
const chips = list => `<div class="facts">${list.map(x => `<span>${x}</span>`).join('')}</div>`;

// --- Steps -------------------------------------------------------------------------------
const STEPS = [
  {
    title: 'Every system keeps what it owns',
    view: 'overview',
    body: () => `<p>The home systems stay the systems of record. Connectors mirror only identities and versions into the graph, which holds the crossings between them.</p>${chips([`${Object.keys(data.nodes).length} mirrored identities on these plans`, `${data.edges.filter(e => !e.synthetic).length} governed crossings`, 'no rows, trades or documents'])}`,
    apply(live, k) {
      for (const key of Object.keys(HOME)) sysGlow(key, 0.6 * k + 0.25);
      for (const m of mirrors) m.tgt = live ? 0.35 : 0.08;
      for (const n of nodes.values()) if (n.kind !== 'ContextPlan' && n.kind !== 'Episode') n.tgt.o = Math.max(n.tgt.o, 0.5);
      if (live) mirrors.forEach((m, i) => pulse(new THREE.LineCurve3(m.from, m.to), COL.plan, (i % 20) * 90, 900, false, 0.8));
    },
  },
  {
    title: 'A principal and an intent arrive',
    view: 'overview',
    body: () => `<p><span class="mono">${data.agent}</span> asks: “${data.intent}”</p>${chips([
      delegated() ? `acting for ${run().onBehalfOf}` : 'acting alone, under its own ceiling',
      hop('Delegation token').standard.split(',')[0],
      state.route === 'mcp' ? 'MCP tools/call plan_context' : 'HTTP POST /plan',
      viaGateway() ? `through ${state.gateway}` : 'no gateway on the planning path'])}`,
    apply(live, k) {
      sysGlow('agent', k); sysGlow('planner', k);
      sysGlow('gateway', viaGateway() ? k : 0.08);
      const chain = viaGateway() ? ['agent', 'gateway', 'planner'] : ['agent', 'planner'];
      for (let i = 0; i + 1 < chain.length; i++) {
        const c = arc(sysPos(chain[i]), sysPos(chain[i + 1]), 0.05);
        link(c, COL.plan, 0.5 * k);
        if (live) pulse(c, COL.plan, i * 600, 600, false, 1.4);
      }
      lightNode(AGENT_UID, COL.agent, 1, k);
      if (delegated()) {
        lightNode(userUid(), COL.user, 1, k);
        if (live) note(userUid(), `${run().onBehalfOf}: the agent acts for this user`, true);
      }
    },
  },
  {
    title: 'Scope first: an intersection, before anything is fetched',
    view: 'graph',
    body: () => {
      const r = run();
      const removed = r.excluded.filter(x => x.term === 'mandate');
      return `<p>Host ∩ tenant ∩ process ∩ ${delegated() ? 'user ∩ ' : ''}domain, walked over certified, currently valid crossings. Every element in scope carries the path that justifies it.</p>${chips([
        `${r.mandates.length} mandate${r.mandates.length > 1 ? 's' : ''} in scope: ${r.mandates.join(', ')}`,
        `${r.tenants.length} tenant${r.tenants.length > 1 ? 's' : ''}`,
        removed.length ? `${removed.length} removed: held by the agent, missing for ${r.onBehalfOf}` : 'nothing removed'])}`;
    },
    apply(live, k) {
      const r = run(), inScope = new Set(r.mandates.map(m => `openfga:mandate:${m}`));
      for (const uid of [AGENT_UID, userUid()].filter(Boolean)) {
        const c = arc(sysPos('planner'), pos(uid), 0.02);
        link(c, COL.plan, 0.35 * k, 0.25);
        if (live) pulse(c, COL.plan, 0, 700);
      }
      const agentPaths = auto().paths.scope.filter(p => p.principal === AGENT_UID);
      const userPaths = delegated() ? r.paths.scope.filter(p => p.principal === userUid()) : [];
      agentPaths.forEach((p, i) => {
        const removed = p.term === 'mandate' && !inScope.has(p.nodes.at(-1));
        lightWalk(p, removed ? COL.bad : COL.agent, removed ? k * 0.55 : k);
        if (live) pulseWalk(p.nodes, removed ? COL.bad : COL.agent, 700 + i * 250);
      });
      userPaths.forEach((p, i) => {
        lightWalk(p, COL.user, k);
        if (live) pulseWalk(p.nodes, COL.user, 900 + i * 250);
      });
      for (const p of agentPaths.filter(p => p.term === 'mandate')) {
        const m = p.nodes.at(-1);
        if (inScope.has(m)) lightNode(m, COL.gold, 1.4, k);
        else {
          lightNode(m, COL.bad, 0.6, k);
          if (live) note(m, `removed: missing for ${r.onBehalfOf}`);
        }
      }
    },
  },
  {
    title: 'Concepts resolve to certified sources',
    view: 'graph',
    body: () => {
      const r = run();
      const picks = r.paths.bindings.filter(b => b.selected).map(b => `${conceptName(b.concept)} → ${data.nodes[b.asset]?.name ?? b.asset} (${b.route.replace('_', ' ')}, ${b.jurisdiction})`);
      const out = r.concepts.filter(c => c.status !== 'included').map(c => `${c.name}: ${c.reason}`);
      return `<p>The intent is matched to the semantic model. Only certified bindings count; they are ranked by authority, freshness, latency and custody, and residency comes from the source.</p>${chips([...picks.slice(0, 4), ...(picks.length > 4 ? [`+${picks.length - 4} more`] : []), ...out])}`;
    },
    apply(live, k) {
      const r = run();
      const included = new Set(r.concepts.filter(c => c.status === 'included').map(c => c.uid));
      for (const c of r.concepts) {
        const d = data.domains.find(x => x.concept === c.uid);
        if (included.has(c.uid)) {
          lightNode(c.uid, null, 0.9, k);
          if (d) lightEdge(d.edge, 0x579380, k, 0.7);
        } else {
          lightNode(c.uid, COL.bad, 0.5, k);
          if (d) { lightEdge(d.edge, COL.bad, k, 0.5); showNode(d.domain, k); }
          if (live) note(c.uid, `${c.name}: ${c.reason}`);
        }
      }
      let i = 0;
      for (const b of r.paths.bindings) {
        if (b.selected) {
          lightWalk(b, COL.bind, k, null, false);
          [b.concept, b.asset, b.nodes.at(-1)].forEach(uid => lightNode(uid, null, 0.7, k));
          if (live) pulseWalk(b.nodes, COL.bind, 300 + 200 * i++);
        } else {
          b.edges.forEach(id => lightEdge(id, COL.alt, k, 0.5));
          b.nodes.slice(1).forEach(uid => showNode(uid, k));
        }
      }
      for (const c of data.candidates.filter(c => included.has(c.concept))) {
        lightEdge(c.edge, COL.cand, k, 0.75);
        showNode(c.asset, k);
        if (live) note(c.asset, 'candidate binding: not used until certified');
      }
    },
  },
  {
    title: 'The engines decide; the graph supplies context',
    view: 'overview',
    body: () => {
      const r = run(), ds = Object.values(r.decisions);
      const allow = ds.reduce((s, d) => s + d.allow, 0), deny = ds.reduce((s, d) => s + d.deny, 0);
      const engines = state.engines === 'both' ? 'OpenFGA and OPA' : state.engines === 'openfga' ? 'OpenFGA' : 'OPA';
      return `<p>For each concept and each principal, the planner asks the AuthZEN endpoint. The graph supplies the subject’s and the resource’s attributes; ${engines} decide${state.engines === 'both' ? ', and both must permit' : 's'}.</p>${chips([
        `${allow} permit${allow === 1 ? '' : 's'}, ${deny} denial${deny === 1 ? '' : 's'} in the recorded run`,
        `${r.policies.length} policies applied`, 'data class → policy paths shown in pink'])}`;
    },
    apply(live, k) {
      const r = run();
      sysGlow('authzen', k);
      const engs = state.engines === 'both' ? ['openfga', 'opa'] : [state.engines];
      const c1 = arc(sysPos('planner'), sysPos('authzen'), 0.05);
      link(c1, COL.ok, 0.5 * k);
      if (live) pulse(c1, COL.ok, 0, 600, false, 1.3);
      engs.forEach((e, i) => {
        sysGlow(e, k, COL.ok);
        const c = new THREE.CatmullRomCurve3([sysPos('authzen'), sysPos('authzen').clone().add(new THREE.Vector3(i ? 40 : -20, 30, -40)), sysPos(e)]);
        link(c, COL.ok, 0.5 * k);
        if (live) pulse(c, COL.ok, 600, 900, false, 1.3);
      });
      const decided = Object.entries(r.decisions);
      for (const [uid, d] of decided) lightNode(uid, d.deny ? COL.bad : COL.ok, 1.2, k);
      if (live && decided.length) {
        const [uid, d] = decided[0];
        const per = r.onBehalfOf ? 'agent and user' : 'the agent';
        note(uid, `${d.allow} permits per concept: ${per} × ${d.engines.length === 2 ? 'two engines' : d.engines[0]}`, !d.deny);
      }
      const chosen = new Set(Object.keys(r.selectedAssets));
      for (const g of data.governance.filter(g => chosen.has(g.asset))) lightWalk(g, COL.gov, k * 0.85, null, false);
    },
  },
  {
    title: 'The plan is recorded',
    view: 'graph',
    body: () => {
      const r = run();
      return `<p>The plan is persisted with what it selected, the policies it applied and the knowledge it included, so “what could this agent see?” has an answer later.</p>${chips([
        `<span class="mono">${r.planId}</span>`, `${Object.keys(r.selectedAssets).length} sources selected`,
        `${r.policies.length} policies applied`, `${r.knowledge.length} knowledge item${r.knowledge.length === 1 ? '' : 's'} included`])}`;
    },
    apply(live, k) {
      const r = run(), plan = nodes.get(r.planId);
      if (plan) { plan.tgt.o = 1; plan.tgt.s = 1.5; plan.tgt.g = 1.4 * k; plan.tgt.c.set(COL.plan); plan.lbl.element.classList.add('on'); plan.lbl.element.style.opacity = '1'; }
      r.knowledge.forEach(uid => lightNode(uid, null, 0.9, k));
      r.planEdges.forEach((id, i) => {
        const e = edges.get(id);
        if (!e) return;
        e.tgt.o = 0.85 * lerp(0.45, 1, k); e.tgt.c.set(COL.plan);
        lightNode(e.to, null, 0.6, k);
        if (live) pulse(e.curve, COL.plan, 400 + i * 120, 700);
      });
    },
  },
  {
    title: 'Plan, don’t fetch: the sources enforce',
    view: 'overview',
    body: () => {
      const r = run(), rows = r.calls.filter(c => c.tool !== 'plan_context');
      return `<p>Tools run only what the plan names, under the caller’s identity. Postgres row-level security and Trino’s OPA plugin enforce at the source. No data passes through the graph.</p>${chips(rows.map(c => `${c.tool}: ${c.rows ?? c.status} rows`).concat(r.skill ? [`procedure from Agent Skill ${r.skill}`] : []))}`;
    },
    apply(live, k) {
      sysGlow('tools', k); sysGlow('estate', k, COL.data);
      const c0 = arc(sysPos('agent'), sysPos('tools'), 0.04);
      link(c0, COL.data, 0.4 * k);
      const t = sysPos('tools'), s = sysPos('estate');
      const around = new THREE.CatmullRomCurve3([t, new THREE.Vector3(t.x, -42, 70), new THREE.Vector3((t.x + s.x) / 2, 0, 80), new THREE.Vector3(s.x, 42, 70), s]);
      link(around, COL.data, 0.45 * k, 0.5);
      if (live) {
        pulse(c0, COL.data, 0, 900, false, 1.3);
        for (let i = 0; i < 6; i++) pulse(around, COL.data, 900 + i * 450, 2200, true, 1.2);
        note('estate', 'RLS · Trino OPA plugin enforce here', true, true);
      }
    },
  },
  {
    title: 'Evidence joins up',
    view: 'overview',
    body: () => {
      const r = run(), ep = r.episode || {};
      return `<p>The run’s trace becomes an Episode that followed this plan; each read becomes an OpenLineage run in DataHub carrying the plan id. Repeated, ratified procedures become Agent Skills.</p>${chips([
        `trace <span class="mono">${(r.traceId || '').slice(0, 16)}…</span>`, ep.episode ? 'episode linked to the plan' : 'episode pending',
        `${r.lineage.length} lineage run${r.lineage.length === 1 ? '' : 's'} in DataHub`])}`;
    },
    apply(live, k) {
      const r = run(), ep = r.episode || {};
      sysGlow('otel', k); sysGlow('datahub', k);
      const e = ep.episode && nodes.get(ep.episode);
      if (e) {
        e.tgt.o = 1; e.tgt.s = 1.4; e.tgt.g = 1.2 * k; e.lbl.element.classList.add('on'); e.lbl.element.style.opacity = '1';
        if (ep.edge) { const fe = edges.get(ep.edge); fe.tgt.o = 0.9; fe.tgt.c.set(0xecb4c9); }
        const c = new THREE.LineCurve3(sysPos('otel'), e.mesh.position);
        link(c, 0xecb4c9, 0.5 * k, 0.3);
        if (live) pulse(c, 0xecb4c9, 0, 900, false, 1.3);
      }
      if (r.lineage.length) {
        const c = arc(sysPos('estate'), sysPos('datahub'), 0.4);
        link(c, COL.gold, 0.5 * k, 0.35);
        if (live) r.lineage.forEach((_, i) => pulse(c, COL.gold, 300 + i * 300, 1100, false, 1.1));
      }
    },
  },
];

// --- Applying a step -----------------------------------------------------------------------
function applyStep(i, live = true) {
  state.step = i;
  baseline();
  for (let s = 0; s <= i; s++) STEPS[s].apply(live && s === i, s === i ? 1 : 0.5);
  document.getElementById('cap-step').textContent = `Step ${i + 1} of ${STEPS.length}`;
  document.getElementById('cap-title').textContent = STEPS[i].title;
  document.getElementById('cap-body').innerHTML = STEPS[i].body();
  [...document.querySelectorAll('#dots i')].forEach((d, j) => d.classList.toggle('on', j === i));
  if (live) goView(STEPS[i].view);
  updateFingerprint();
}

// --- UI --------------------------------------------------------------------------------
const dots = document.getElementById('dots');
STEPS.forEach((s, i) => {
  const d = document.createElement('i');
  d.title = s.title;
  d.onclick = () => { stopPlay(); applyStep(i); };
  dots.appendChild(d);
});
function seg(id, key) {
  const box = document.getElementById(id);
  box.querySelectorAll('button').forEach(b => b.onclick = () => {
    if (b.disabled) return;
    state[key] = b.dataset.v;
    box.querySelectorAll('button').forEach(x => x.classList.toggle('on', x === b));
    syncControls();
    applyStep(state.step);
  });
}
seg('principal', 'principal'); seg('route', 'route'); seg('engines', 'engines'); seg('token', 'token');
const gw = document.getElementById('gateway');
for (const g of data.modularity?.gateways ?? ['none']) gw.add(new Option(g, g));
gw.onchange = () => { state.gateway = gw.value; applyStep(state.step); };
function syncControls() {
  document.querySelectorAll('#token button').forEach(b => { b.disabled = !delegated(); });
  gw.disabled = state.route === 'http';
  if (state.route === 'http') { gw.value = 'none'; state.gateway = 'none'; }
}
function updateFingerprint() {
  const fp = document.getElementById('fp');
  const combos = data.modularity?.combinations?.[state.principal] ?? [];
  const token = delegated() ? state.token : 'rfc8693';
  const hit = combos.find(c => c.route === state.route && c.gateway === state.gateway && c.engines === state.engines && c.token === token);
  const distinct = new Set(combos.map(c => c.fingerprint));
  if (!hit) { fp.textContent = 'combination not recorded'; return; }
  fp.textContent = `plan ${hit.fingerprint} · ${distinct.size === 1 ? `identical in all ${combos.length} combinations` : `${distinct.size} distinct plans`}`;
}

const time = document.getElementById('time'), when = document.getElementById('when');
time.max = String(changes.length);
time.value = String(changes.length);
time.oninput = () => {
  const i = Number(time.value);
  state.t = i >= changes.length ? null : changes[i] + 1;
  when.textContent = state.t
    ? `${new Date(state.t).toISOString().replace('T', ' ').slice(0, 19)}Z · change ${i + 1} of ${changes.length}`
    : 'now';
  applyStep(state.step, false);
};

let timer = null;
function stopPlay() { clearInterval(timer); timer = null; document.getElementById('play').textContent = 'Play'; }
function play() {
  if (timer) return stopPlay();
  document.getElementById('play').textContent = 'Pause';
  if (state.step >= STEPS.length - 1) applyStep(0);
  timer = setInterval(() => (state.step < STEPS.length - 1 ? applyStep(state.step + 1) : stopPlay()), 7000);
}
document.getElementById('play').onclick = play;
document.querySelectorAll('#views button').forEach(b => b.onclick = () => { controls.autoRotate = false; goView(b.dataset.v); });
document.getElementById('legend-btn').onclick = e => {
  const l = document.getElementById('legend');
  l.hidden = !l.hidden;
  e.target.classList.toggle('ghost', l.hidden);
};
document.getElementById('next').onclick = () => { stopPlay(); applyStep(Math.min(STEPS.length - 1, state.step + 1)); };
document.getElementById('prev').onclick = () => { stopPlay(); applyStep(Math.max(0, state.step - 1)); };
document.getElementById('orbit').onclick = e => {
  controls.autoRotate = !controls.autoRotate;
  e.target.classList.toggle('ghost', !controls.autoRotate);
  if (!controls.autoRotate) goView(STEPS[state.step].view);
};
window.addEventListener('keydown', e => {
  if (e.key === 'ArrowRight') document.getElementById('next').click();
  if (e.key === 'ArrowLeft') document.getElementById('prev').click();
  if (e.key === ' ') { e.preventDefault(); play(); }
});
window.addEventListener('resize', () => {
  camera.aspect = window.innerWidth / window.innerHeight;
  camera.updateProjectionMatrix();
  renderer.setSize(window.innerWidth, window.innerHeight);
  labelRenderer.setSize(window.innerWidth, window.innerHeight);
  composer.setSize(window.innerWidth, window.innerHeight);
  offsetView();
});

// --- Frame loop ------------------------------------------------------------------------------
let frames = 0;
function frame() {
  frames++;
  const f = 0.09, tNow = now();
  for (const n of nodes.values()) {
    const c = n.cur, t = n.tgt;
    c.o = lerp(c.o, t.o, f); c.g = lerp(c.g, t.g, f); c.s = lerp(c.s, t.s, f); c.c.lerp(t.c, f);
    n.mat.opacity = c.o; n.mat.emissiveIntensity = 0.12 + c.g * 0.95; n.mat.color.copy(c.c); n.mat.emissive.copy(c.c);
    n.mesh.scale.setScalar(c.s); n.mesh.visible = c.o > 0.02;
  }
  for (const s of systems.values()) {
    s.cur.g = lerp(s.cur.g, s.tgt.g, f); s.cur.o = lerp(s.cur.o, s.tgt.o, f); s.cur.c.lerp(s.tgt.c, f);
    s.mat.emissiveIntensity = 0.1 + s.cur.g * 0.9; s.mat.opacity = s.cur.o; s.mat.emissive.copy(s.cur.c);
  }
  for (const e of edges.values()) {
    e.cur.o = lerp(e.cur.o, e.tgt.o, f); e.cur.c.lerp(e.tgt.c, f);
    for (const m of [e.solid, e.dashed]) { m.material.opacity = e.cur.o; m.material.color.copy(e.cur.c); }
  }
  for (const m of mirrors) { m.cur = lerp(m.cur, m.tgt, f); m.line.material.opacity = m.cur; }
  for (const t of transients) if (t.mesh) { t.cur = lerp(t.cur, t.tgt, f); t.mesh.material.opacity = t.cur; }
  pulses = pulses.filter(p => {
    let u = (tNow - p.t0) / p.dur;
    if (u < 0) { p.mesh.visible = false; return true; }
    if (u > 1) {
      if (!p.loop) { scene.remove(p.mesh); p.mesh.geometry.dispose(); p.mesh.material.dispose(); return false; }
      p.t0 += p.dur; u -= 1;
    }
    p.mesh.visible = true;
    p.curve.getPoint(u, p.mesh.position);
    return true;
  });
  if (tween) {
    camera.position.lerp(tween.pos, 0.06);
    controls.target.lerp(tween.target, 0.06);
    if (camera.position.distanceTo(tween.pos) < 0.5) tween = null;
  }
  controls.update();
  composer.render();
  labelRenderer.render(scene, camera);
  requestAnimationFrame(frame);
}

syncControls();
applyStep(0);
frame();
window.__seam = { state, applyStep, steps: STEPS.length, nodes: nodes.size, edges: edges.size,
  get frames() { return frames; }, get camera() { return camera.position.toArray().map(Math.round); } };
