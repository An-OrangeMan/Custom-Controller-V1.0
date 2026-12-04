import * as THREE from 'three';
import { OrbitControls } from './vendor/OrbitControls.js';

const $ = id => document.getElementById(id);
const colors = ['#d77a40', '#b79a4d', '#7e9856', '#4d977e', '#5f97a5', '#727fbd', '#a183b2', '#c45d35', '#a18235', '#63803e', '#307e6b', '#35788e', '#535da4', '#895e9c'];
const rads = d => d * Math.PI / 180;
const degrees = r => r * 180 / Math.PI;
let zeroBusy = false, zeroRevision = null, zeroDialogVersion = null;
let config, latest, receivedAt = -Infinity, session = '', manual = false;
let demoAngles = Array(14).fill(0);
let lastAngles = Array(14).fill(0), history = [], activeMode = '', drawChartAt = 0;
let renderer, scene, camera, controls, rigs = [], trailOn = true;
let pivots = [], labels = [], shells = [], axesHelpers = [], lastTrailAt = 0;
let frames = 0, fps = 0, fpsTime = performance.now(), selectedJoint = 0;
const stateText = (id, value) => { $(id).textContent = value; };

$('connect-help').addEventListener('click', () => $('help-dialog').showModal());
$('close-help').addEventListener('click', () => $('help-dialog').close());
$('help-dialog').addEventListener('click', e => { if (e.target === $('help-dialog')) $('help-dialog').close(); });

try {
  const res = await fetch('/api/config');
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  config = await res.json();
  if (![6,7,14].includes(config.joints?.length) || ![1,2].includes(config.arms?.length)) throw new Error('需要单臂六/七轴或双臂十四轴配置');
  const single = config.arms.length === 1, count = config.joints.length;
  const axisName = count === 6 ? '六' : '七';
  demoAngles = Array(count).fill(0); lastAngles = Array(count).fill(0);
  document.body.classList.toggle('single-arm', single);
  document.title = `AXIS / ${String(count).padStart(2,'0')} · 极客营姿态实验室`;
  document.querySelector('.wordmark > span').textContent = `/ ${String(count).padStart(2,'0')}`;
  document.querySelector('.rail-foot').firstChild.textContent = String(count).padStart(2,'0');
  document.querySelector('.scene-watermark span').textContent = String(count).padStart(2,'0');
  document.querySelector('.intro .eyebrow').textContent = single ? `${count===6?'SIX':'SEVEN'} AXES. ONE MOTION.` : 'TWO ARMS. FOURTEEN AXES.';
  document.querySelector('.intro p').textContent = `高擎 S2 ${single?`单臂${axisName}轴`:'双臂十四轴'}控制器 · RDK X5 角度采集 · 三维姿态观察`;
  document.querySelector('#online-count + i').textContent = `/ ${count}`;
  document.querySelector('.joint-panel h2').textContent = single?`${axisName}轴状态`:'双臂状态';
  document.querySelector('.joint-panel .mono').textContent = single?`J1–J${count}`:'L1–L7 / R1–R7';
  $('right-status').parentElement.hidden = single;
  $('tcp-right-x').closest('.coordinates').parentElement.hidden = single;
  $('tcp-left-x').closest('.coordinates').previousElementSibling.textContent = single?'末端 · 示意坐标':'左臂末端 · 示意坐标';
  $('viewport').setAttribute('aria-label',single?`可拖动旋转的${axisName}轴控制器三维视图`:'可拖动旋转的双臂控制器三维视图');
  $('chart').setAttribute('aria-label',`${count} 个关节的角度变化，单位度`);

  buildCards();
  try { buildScene(); } catch (e) {
    stateText('scene-loading', '无法启动 3D：请启用浏览器 WebGL / 硬件加速。角度数据仍可查看。');
    console.error(e);
  }
  connectStream();
  requestAnimationFrame(animate);
} catch (e) {
  $('banner').className = 'banner error';
  stateText('banner', `无法加载配置：${e.message}。请通过 server.py 提供的 HTTP 地址打开网页。`);
  stateText('scene-loading', '等待可用的采集服务');
}

function buildCards() {
  config.joints.forEach((joint, i) => {
    const row = document.createElement('div');
    row.className = 'joint-row offline'; row.id = `joint-${i}`;
    row.style.setProperty('--color', colors[i]); row.style.setProperty('--tint', colors[i]+'18');
    row.innerHTML = `<div class="joint-row-head"><span class="joint-chip">${joint.name}</span><span class="joint-name"></span><span class="joint-degree"><b>—</b><small>°</small></span></div><div class="joint-meta"><span class="status">等待反馈</span><span class="speed">— °/s</span></div><div class="joint-bar"><span></span></div>`;
    row.querySelector('.joint-name').textContent = joint.model.replace('HTDW-', '').replace('-DNE', '');
    row.querySelector('.joint-name').title = `${joint.model} · CAN ID ${joint.motor_id}`;
    const identity = document.createElement('div');
    identity.className = 'motor-identity';
    identity.textContent = `CAN ${joint.motor_id} · ${joint.name}`;
    row.append(identity);
    $(joint.arm === 'left' ? 'left-joints' : 'right-joints').append(row);
    const option = document.createElement('option'); option.value = i; option.textContent = joint.name;
    $('joint-selector').append(option);
    const legend = document.createElement('span');
    legend.innerHTML = `<i style="background:${colors[i]}"></i>${joint.name}`;
    $('chart-legend').append(legend);
  });
  stateText('model-tag', config.geometry_verified ? '已配置几何' : '示意模型');
  stateText('pose-caption', config.geometry_verified ? '配置运动学 · Y 轴向上' : '运动学示意 · 非实物 CAD');
  stateText('calibration-note', config.calibration_verified ? '配置已标定' : '零位 / 比例尚未标定');
  $('joint-slider').disabled = true;
}

function material(color, metalness = 0.25, roughness = 0.45) {
  return new THREE.MeshStandardMaterial({color, metalness, roughness});
}
function mesh(geometry, mat, parent, position = [0, 0, 0]) {
  const object = new THREE.Mesh(geometry, mat);
  object.position.set(...position); object.castShadow = object.receiveShadow = true;
  parent.add(object); return object;
}
function linkBetween(parent, start, end, radius, mat) {
  const delta = end.clone().sub(start), length = delta.length();
  if (length < 0.0001) return;
  const rod = mesh(new THREE.CylinderGeometry(radius, radius, length, 16), mat, parent);
  rod.position.copy(start).add(end).multiplyScalar(0.5);
  rod.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), delta.normalize());
  return rod;
}
function buildScene() {
  const viewport = $('viewport');
  scene = new THREE.Scene(); scene.background = new THREE.Color('#f1f3ed');
  scene.fog = new THREE.Fog('#f1f3ed', 3.5, 7);
  camera = new THREE.PerspectiveCamera(38, 1, 0.01, 15);
  renderer = new THREE.WebGLRenderer({antialias: true, alpha: false});
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  renderer.shadowMap.enabled = true; renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.ACESFilmicToneMapping; renderer.toneMappingExposure = 1.6;
  renderer.domElement.setAttribute('aria-label', `${config.joints.length} 轴控制器三维模型`);
  renderer.domElement.dataset.joints = String(config.joints.length);
  viewport.prepend(renderer.domElement);
  controls = new OrbitControls(camera, renderer.domElement);
  controls.enableDamping = true; controls.dampingFactor = 0.09;
  controls.minDistance = 0.5; controls.maxDistance = 12; controls.maxPolarAngle = Math.PI * 0.91;
  scene.add(new THREE.HemisphereLight('#f7fff1', '#869575', 2.5));
  const sun = new THREE.DirectionalLight('#fff7df', 3.5); sun.position.set(1.5, 3, 1.5);
  sun.castShadow = true; sun.shadow.mapSize.set(2048, 2048); sun.shadow.camera.left = -1.5;
  sun.shadow.camera.right = 1.5; sun.shadow.camera.top = 2; sun.shadow.camera.bottom = -1.5;
  sun.shadow.normalBias = 0.01; scene.add(sun);
  const fill = new THREE.DirectionalLight('#dce8ff', 1.5); fill.position.set(-2, 1, -1); scene.add(fill);
  const floor = mesh(new THREE.PlaneGeometry(20, 20), material('#f1f3ed', 0, 1), scene);
  floor.rotation.x = -Math.PI / 2; floor.position.y = -0.005; floor.castShadow = false;
  const grid = new THREE.GridHelper(3, 30, '#bbc5ad', '#dce2d2'); grid.position.y = 0.001;
  grid.material.transparent = true; grid.material.opacity = 0.7; scene.add(grid);
  const dark = material('#35443d', 0.55, 0.37), steel = material('#b9c3b4', 0.65, 0.3);
  const white = material('#e1e7da', 0.25, 0.6), orange = material('#e17838', 0.35, 0.4);
  config.arms.forEach(arm => {
  const baseGroup = new THREE.Group(); baseGroup.position.set(arm.base_m[0],0,arm.base_m[2]); scene.add(baseGroup);
  mesh(new THREE.CylinderGeometry(0.135, 0.145, 0.024, 64), dark, baseGroup, [0, 0.014, 0]);
  mesh(new THREE.CylinderGeometry(0.102, 0.113, 0.016, 64), white, baseGroup, [0, 0.034, 0]);
  const standHeight = Math.max(0.01, arm.base_m[1] - 0.045);
  mesh(new THREE.CylinderGeometry(0.038, 0.06, standHeight, 48), dark, baseGroup, [0, 0.044+standHeight/2, 0]);
  for (let n = 0; n < 6; n++) {
    mesh(new THREE.CylinderGeometry(0.005, 0.005, 0.003, 6), steel, baseGroup,
      [Math.cos(n*Math.PI/3)*0.12, 0.028, Math.sin(n*Math.PI/3)*0.12]);
  }
  let parent = new THREE.Group(); parent.position.y = arm.base_m[1]; baseGroup.add(parent);
  config.joints.map((spec,i)=>({spec,i})).filter(({spec})=>spec.arm===arm.id).forEach(({spec,i}) => {
    const origin = new THREE.Group(); origin.position.set(...spec.origin_m);
    // RPY means fixed-axis roll/pitch/yaw: Rz(yaw) Ry(pitch) Rx(roll).
    origin.rotation.set(...spec.origin_rpy_deg.map(rads), 'ZYX'); parent.add(origin);
    const pivot = new THREE.Group(); origin.add(pivot); pivots.push(pivot);
    const axis = new THREE.Vector3(...spec.axis);
    const housing = new THREE.Group(); pivot.add(housing);
    housing.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), axis);
    const radius = spec.radius_m, thick = radius * 0.85;
    const bodyMat = material('#35443d', 0.55, 0.4); shells.push(bodyMat);
    mesh(new THREE.CylinderGeometry(radius, radius, thick, 48), bodyMat, housing);
    mesh(new THREE.CylinderGeometry(radius*1.025, radius*1.025, thick*0.13, 48), orange, housing, [0, thick*0.28, 0]);
    mesh(new THREE.CylinderGeometry(radius*0.85, radius*0.85, thick*0.08, 48), steel, housing, [0, thick*0.53, 0]);
    mesh(new THREE.CylinderGeometry(radius*0.55, radius*0.55, thick*0.12, 32), dark, housing, [0, thick*0.6, 0]);
    for (let n = 0; n < 4; n++) {
      const angle = n*Math.PI/2;
      mesh(new THREE.CylinderGeometry(0.0025, 0.0025, 0.003, 6), dark, housing,
        [Math.cos(angle)*radius*0.69, thick*0.59, Math.sin(angle)*radius*0.69]);
    }
    const end = new THREE.Vector3(...spec.link_m);
    linkBetween(pivot, new THREE.Vector3(), end, Math.max(radius*0.4, 0.012), white);
    const braceOffset = new THREE.Vector3(0, 0, radius*0.43);
    linkBetween(pivot, braceOffset, end.clone().add(braceOffset), 0.005, steel);
    const marker = new THREE.ArrowHelper(axis, new THREE.Vector3(), radius*3, colors[i], 0.018, 0.01);
    marker.visible = false; pivot.add(marker); axesHelpers.push(marker);
    const label = document.createElement('span'); label.className = 'joint-label'; label.textContent = spec.name;
    $('labels').append(label); labels.push(label);
    const next = new THREE.Group(); next.position.copy(end); pivot.add(next); parent = next;
  });
  const tip = parent;
  const grip = mesh(new THREE.CapsuleGeometry(0.017, 0.072, 5, 16), dark, tip, [0, 0.025, 0]);
  grip.rotation.z = Math.PI/2;
  mesh(new THREE.SphereGeometry(0.008, 16, 12), orange, tip);
  const trailLine = new THREE.Line(new THREE.BufferGeometry(), new THREE.LineBasicMaterial({color:arm.id==='left'?'#d59058':'#467f9c', transparent:true, opacity:0.65}));
  scene.add(trailLine);
  rigs.push({id:arm.id, tip, trailLine, trailPoints:[]});
  });
  scene.add(new THREE.AxesHelper(0.18));
  new ResizeObserver(() => {
    const w = viewport.clientWidth, h = viewport.clientHeight;
    renderer.setSize(w, h); camera.aspect = w/h; camera.updateProjectionMatrix();
    setView(document.querySelector('[data-view].active')?.dataset.view || 'perspective');
  }).observe(viewport);
  setView('perspective');
  $('scene-loading').hidden = true;
  viewport.dataset.ready = 'true';
}

function setView(view) {
  if (!camera) return;
  const reach = Math.max(...config.arms.map(a => a.base_m[1] + config.joints.filter(j=>j.arm===a.id).reduce((sum,j)=>sum+Math.hypot(...j.link_m)+Math.hypot(...j.origin_m),0)));
  const center = new THREE.Vector3(0, reach*0.46, 0);
  controls.target.copy(center);
  camera.up.set(0, 1, 0);
  const halfWidth = reach + Math.max(...config.arms.map(a=>Math.abs(a.base_m[0])));
  const distance = Math.max(2.5, reach*2.4, halfWidth*1.1/(Math.tan(rads(camera.fov/2))*camera.aspect));
  if (view === 'front') camera.position.copy(center).add(new THREE.Vector3(0, 0.03, distance));
  else if (view === 'top') camera.position.copy(center).add(new THREE.Vector3(0, distance, 0.001));
  else camera.position.copy(center).add(new THREE.Vector3(distance*0.68, distance*0.3, distance*0.8));
  camera.lookAt(center); controls.update();
  document.querySelectorAll('[data-view]').forEach(b => b.classList.toggle('active', b.dataset.view === view));
}
document.querySelectorAll('[data-view]').forEach(button => button.addEventListener('click', () => setView(button.dataset.view)));
$('home-view').addEventListener('click', () => setView('perspective'));
$('toggle-trail').addEventListener('click', () => {
  trailOn = !trailOn; rigs.forEach(r=>r.trailLine.visible=trailOn);
  stateText('toggle-trail', `轨迹 ${trailOn ? '开' : '关'}`); $('toggle-trail').setAttribute('aria-pressed', String(trailOn));
});
$('toggle-axes').addEventListener('click', () => {
  const visible = $('toggle-axes').getAttribute('aria-pressed') !== 'true';
  axesHelpers.forEach(h => h.visible = visible); stateText('toggle-axes', `轴向 ${visible ? '开' : '关'}`);
  $('toggle-axes').setAttribute('aria-pressed', String(visible));
});

function clearTrail() {
  rigs.forEach(r => { r.trailPoints=[]; r.trailLine.geometry.dispose(); r.trailLine.geometry=new THREE.BufferGeometry(); });
}
function selectManual(value) {
  if (activeMode !== 'demo') return;
  if (value && !manual) demoAngles = [...lastAngles];
  manual = value; history = []; clearTrail();
  $('manual-mode').classList.toggle('active', manual); $('auto-mode').classList.toggle('active', !manual);
  $('joint-slider').disabled = !manual; updateSlider();
}
$('auto-mode').addEventListener('click', () => selectManual(false));
$('manual-mode').addEventListener('click', () => selectManual(true));
$('joint-selector').addEventListener('change', e => { selectedJoint = Number(e.target.value); updateSlider(); });
$('joint-slider').addEventListener('input', e => {
  if (manual && activeMode === 'demo') { demoAngles[selectedJoint] = rads(Number(e.target.value)); updateSlider(); }
});
$('zero-pose').addEventListener('click', () => {
  if (activeMode !== 'demo') return;
  selectManual(true); demoAngles.fill(0); clearTrail(); updateSlider();
});
function updateSlider() {
  const value = degrees((manual ? demoAngles : lastAngles)[selectedJoint]);
  $('joint-slider').value = value; stateText('slider-degree', value.toFixed(1));
}


$('set-zero').addEventListener('click', () => {
  if (!latest?.zero?.ready || zeroBusy || performance.now()-receivedAt >= 500) return;
  zeroDialogVersion = {session: latest.session, revision: latest.zero.revision};
  stateText('zero-error', '');
  stateText('zero-dialog-copy', `请确认已将 ${config.joints.length} 个关节摆成机械臂竖直向上的参考姿态，并保持静止。保存后，此姿态的所有关节显示为 0°，重启后仍保留。`);
  $('zero-dialog').showModal();
});
$('cancel-zero').addEventListener('click', () => { if (!zeroBusy) $('zero-dialog').close(); });
$('zero-dialog').addEventListener('cancel', e => { if (zeroBusy) e.preventDefault(); });
$('confirm-zero').addEventListener('click', async () => {
  if (zeroBusy || !zeroDialogVersion) return;
  zeroBusy = true; renderTelemetry(); $('cancel-zero').disabled = true;
  stateText('zero-error', '正在保存…');
  try {
    const response = await fetch('/api/zero', {
      method: 'POST', headers: {'Content-Type':'application/json', 'X-Calibration-Token': config.zero_token},
      body: JSON.stringify({...zeroDialogVersion, confirm_vertical: true}),
      signal: AbortSignal.timeout(5000)
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || `HTTP ${response.status}`);
    stateText('zero-message', `零位已保存（版本 ${result.revision}）。现在显示相对竖直参考姿态的角度。`);
    $('zero-dialog').close();
  } catch (error) {
    stateText('zero-error', error.name === 'TimeoutError' ? '请求超时：保存结果尚未确认，请检查零位版本后再操作。' : error.message);
  } finally {
    zeroBusy = false; $('cancel-zero').disabled = false; renderTelemetry();
  }
});

function connectStream() {
  const events = new EventSource('/api/events');
  events.onmessage = event => {
    try {
      const data = JSON.parse(event.data);
      if (data.schema !== 2 || !['demo', 'socketcan'].includes(data.mode) || data.joints?.length !== config.joints.length ||
          !data.joints.every((j,i) => j.name === config.joints[i].name && j.motor_id === config.joints[i].motor_id && j.arm === config.joints[i].arm && (j.q_rad === null || Number.isFinite(j.q_rad)) &&
          (j.dq_rad_s === null || Number.isFinite(j.dq_rad_s)))) throw new Error('无效数据结构');
      if (session !== data.session || zeroRevision !== data.zero?.revision) {
        history = []; clearTrail(); session = data.session; zeroRevision = data.zero?.revision;
      }
      latest = data; receivedAt = performance.now(); activeMode = data.mode;
      const q = manual && data.mode === 'demo' ? [...demoAngles] : data.joints.map(j => j.q_rad);
      for (const arm of config.arms) {
        const indices=config.joints.map((j,i)=>j.arm===arm.id?i:-1).filter(i=>i>=0);
        if (indices.every(i=>data.joints[i].valid && Number.isFinite(q[i]))) indices.forEach(i=>lastAngles[i]=q[i]);
      }
      history.push({t: receivedAt, wall: new Date().toISOString(), mode: manual && data.mode === 'demo' ? 'manual-demo' : data.mode,
        q: data.joints.map((j,i) => j.valid ? q[i] : null), age: data.joints.map(j => j.age_ms), valid: data.all_valid});
      while (history.length > 3600 || (history.length && receivedAt-history[0].t > 120000)) history.shift();
      renderTelemetry();
    } catch (error) {
      receivedAt = -Infinity;
      console.error('Rejected telemetry:', error);
    }
  };
  events.onerror = () => { receivedAt = -Infinity; renderTelemetry(); };
}

function renderTelemetry() {
  if (!config) return;
  const connected = performance.now()-receivedAt < 500;
  $('connection').classList.toggle('disconnected', !connected);
  $('connection').innerHTML = `<b></b>${connected ? '数据流已连接' : '连接中断 / 重连中'}`;
  if (!latest) return;
  const demo = activeMode === 'demo';
  const validPose = connected && latest.all_valid;
  stateText('source-label', demo ? (manual ? '手动演示' : '模拟数据') : 'RDK X5');
  stateText('source-detail', demo ? 'DEMO · 非实机数据' : `SocketCAN · ${latest.interface}`);
  stateText('online-title', demo ? '模拟关节' : '在线关节');
  const online = connected ? latest.joints.filter(j => j.online).length : 0;
  stateText('online-count', online);
  const errors = latest.joints.filter(j => j.error !== null && j.error !== 0).length;
  stateText('online-note', errors ? `${errors} 轴报告故障` : validPose ? (demo ? '演示数据正常' : '全部状态有效') : '部分或全部手臂等待有效反馈');
  stateText('sample-rate', connected && online === config.joints.length ? Math.min(...latest.joints.map(j => j.rx_hz)) : '—');
  const ages = latest.joints.map(j => j.age_ms);
  stateText('data-age', connected && ages.every(Number.isFinite) ? Math.max(...ages).toFixed(0) : '—');
  let banner = demo ? '演示模式 · 当前运动由程序生成，不代表真实电机。可在右下方切换为手动探索。' :
    `真实采集 · ${latest.interface} · ${latest.zero?.is_set ? '已应用竖直软件零位' : latest.calibrated ? '已应用标定' : '尚未设置竖直零位'} · ${config.geometry_verified ? '已配置几何' : '当前为未标定几何示意'}。`;
  if (!connected) banner = '数据流已中断 · 保留最后姿态；请检查 X5 采集服务和 SSH 隧道。';
  else if (!latest.all_valid) banner = '反馈缺失或电机故障 · 受影响的手臂已冻结，其余手臂独立更新。请查看各关节状态。';
  if (latest.last_error) banner += ` 采集诊断：${latest.last_error}`;
  if (!demo && !latest.calibrated) banner += ' 角度按 CAN ID 读取，关节映射及型号尚需实物核对。';
  if (!demo && config.commissioning_note) banner += ` ${config.commissioning_note}`;
  stateText('banner', banner);
  $('banner').className = 'banner'+(!validPose || latest.last_error ? ' error' : demo ? '' : ' live');
  for (let i = 0; i < config.joints.length; i++) {
    const joint = latest.joints[i], row = $(`joint-${i}`), onlineJoint = connected && joint.online;
    const q = manual && demo ? demoAngles[i] : joint.q_rad;
    row.classList.toggle('offline', !onlineJoint || !joint.valid);
    row.querySelector('.joint-degree b').textContent = Number.isFinite(q) ? degrees(q).toFixed(1) : '—';
    const blocked = !demo && (config.blocked_motor_ids || []).includes(joint.motor_id);
    const status = blocked ? 'ID 来源未确认' : !onlineJoint ? (joint.q_rad === null ? '未收到数据' : '已超时 · 旧值') : joint.error ? `故障 0x${joint.error.toString(16).padStart(2,'0')}` : demo ? '模拟' : '在线';
    row.querySelector('.status').textContent = status;
    row.querySelector('.speed').textContent = onlineJoint && joint.valid && Number.isFinite(joint.dq_rad_s) ?
      `${manual && demo ? '—' : degrees(joint.dq_rad_s).toFixed(1)} °/s` : '— °/s';
    row.querySelector('.joint-bar span').style.width = Number.isFinite(q) ? `${Math.min(100,Math.max(0,50+degrees(q)/3))}%` : '0%';
    if (labels[i]) labels[i].classList.toggle('offline', !onlineJoint || !joint.valid);
    if (shells[i]) shells[i].color.set(!onlineJoint || !joint.valid ? '#a89180' : '#35443d');
  }
  for (const arm of config.arms) {
    const members=latest.joints.filter(j=>j.arm===arm.id);
    const count=connected?members.filter(j=>j.online).length:0;
    stateText(`${arm.id}-status`, `${arm.name} ${count}/${members.length} · ${connected && members.every(j=>j.valid)?'姿态有效':'已冻结'}`);
  }
  for (const id of ['auto-mode','manual-mode','joint-selector','zero-pose']) $(id).disabled = !demo;
  $('joint-slider').disabled = !demo || !manual;
  stateText('lab-note', demo ? '未连接实物时，探索关节如何影响整体姿态。' : '真实采集模式：姿态由电机反馈驱动，演示操作已禁用。');
  stateText('calibration-note', demo ? '演示角度 · 不用于实物标定' : latest.zero?.is_set ? '竖直零位已保存 · 轴向 / 比例仍需核对' : latest.calibrated ? '已应用配置标定' : '原始换算值 · 请设置竖直零位');
  const canZero = connected && !demo && latest.zero?.ready && !zeroBusy;
  $('set-zero').disabled = !canZero;
  $('confirm-zero').disabled = !canZero;
  stateText('zero-status', latest.zero?.is_set ? `竖直零位已保存 · 版本 ${latest.zero.revision}` : '尚未设置竖直零位');
  stateText('zero-readiness', !connected ? '连接中断，暂时无法设置。' : latest.zero?.reason || '等待服务更新。');
  updateSlider();
}

function animate(now) {
  requestAnimationFrame(animate);
  const connected = now-receivedAt < 500;
  const validPose = connected && latest?.all_valid;
  if (renderer) {
    pivots.forEach((pivot,i) => pivot.quaternion.setFromAxisAngle(new THREE.Vector3(...config.joints[i].axis), lastAngles[i]));
    controls.update(); scene.updateMatrixWorld(true);
    for (const rig of rigs) {
      const armValid = connected && latest?.joints.filter(j=>j.arm===rig.id).every(j=>j.valid);
      const position=rig.tip.getWorldPosition(new THREE.Vector3());
      if (armValid && now-lastTrailAt>80) {
        rig.trailPoints.push(position.clone()); if (rig.trailPoints.length>240) rig.trailPoints.shift();
        rig.trailLine.geometry.dispose(); rig.trailLine.geometry=new THREE.BufferGeometry().setFromPoints(rig.trailPoints);
      }
      ['x','y','z'].forEach(axis=>stateText(`tcp-${rig.id}-${axis}`, armValid?(position[axis]*1000).toFixed(0):'—'));
    }
    if (now-lastTrailAt>80) lastTrailAt=now;
    const w = $('viewport').clientWidth, h = $('viewport').clientHeight;
    pivots.forEach((pivot,i) => {
      const p = pivot.getWorldPosition(new THREE.Vector3()).project(camera);
      labels[i].style.left = `${(p.x*0.5+0.5)*w}px`;
      labels[i].style.top = `${(-p.y*0.5+0.5)*h}px`;
      labels[i].style.display = p.z > 1 || p.z < -1 || Math.abs(p.x)>1 || Math.abs(p.y)>1 ? 'none' : 'block';
    });
    renderer.render(scene, camera);
    frames++;
    if (now-fpsTime > 1000) { fps = Math.round(frames*1000/(now-fpsTime)); frames=0; fpsTime=now; }
  }
  if (now-drawChartAt > 100) {
    drawChart(now); renderTelemetry(); drawChartAt = now;
    stateText('footer-status', latest ? `${activeMode === 'demo' ? 'DEMO' : 'CAN0'} · ${latest.received_frames.toLocaleString()} 帧 · ${fps} FPS` : '等待采集服务');
  }
}

function drawChart(now) {
  const canvas = $('chart'), rect = canvas.getBoundingClientRect(), dpr = Math.min(devicePixelRatio,2);
  if (rect.width < 1) return;
  const width = rect.width, height = rect.height;
  if (canvas.width !== Math.round(width*dpr) || canvas.height !== Math.round(height*dpr)) {
    canvas.width = Math.round(width*dpr); canvas.height = Math.round(height*dpr);
  }
  const ctx = canvas.getContext('2d'); ctx.setTransform(dpr,0,0,dpr,0,0); ctx.clearRect(0,0,width,height);
  const left=45, right=22, top=23, bottom=29, plotW=width-left-right, plotH=height-top-bottom;
  const recent = history.filter(p => now-p.t <= 12000);
  const values = recent.flatMap(p => p.q.filter(Number.isFinite).map(v => Math.abs(degrees(v))));
  let max = 60; for (const v of values) max=Math.max(max,v);
  max=Math.ceil(max/30)*30;
  const y = deg => top+plotH*(0.5-deg/(max*2));
  ctx.font='9px Consolas, monospace'; ctx.lineWidth=1;
  for (let n=-2;n<=2;n++) {
    const deg=n*max/2, py=y(deg); ctx.strokeStyle=n===0?'#d8e0ce':'#eef1e7';
    ctx.beginPath();ctx.moveTo(left,py);ctx.lineTo(width-right,py);ctx.stroke();
    ctx.fillStyle='#9ba58e';ctx.textAlign='right';ctx.fillText(`${deg}°`,left-9,py+3);
  }
  for (let n=0;n<=4;n++) {
    const px=left+plotW*n/4;ctx.textAlign='center';ctx.fillStyle='#9ba58e';
    ctx.fillText(n===4?'现在':`${-12+n*3}s`,px,height-10);
  }
  ctx.save();ctx.beginPath();ctx.rect(left,top,plotW,plotH);ctx.clip();
  for (let axis=0;axis<config.joints.length;axis++) {
    ctx.strokeStyle=colors[axis];ctx.lineWidth=1.7;ctx.setLineDash(axis>=7?[5,3]:[]);ctx.beginPath();let pen=false,prev=-Infinity;
    for (const p of recent) {
      if (!Number.isFinite(p.q[axis])) {pen=false;continue;}
      const x=left+plotW*(1-(now-p.t)/12000), py=y(degrees(p.q[axis]));
      if (!pen || p.t-prev>500) ctx.moveTo(x,py); else ctx.lineTo(x,py);
      pen=true;prev=p.t;
    }
    ctx.stroke();
  }
  ctx.restore();
}

$('export-csv').addEventListener('click', () => {
  if (!history.length) { stateText('export-csv','暂无数据'); setTimeout(() => stateText('export-csv','导出 CSV ↓'),1500); return; }
  const rows = [['browser_time_iso','source','all_valid',...config.joints.map(j=>`${j.name}_deg`),...config.joints.map(j=>`${j.name}_age_ms`)]];
  for (const point of history) rows.push([point.wall,point.mode,point.valid,...point.q.map(q=>Number.isFinite(q)?degrees(q).toFixed(5):''),...point.age.map(a=>a??'')]);
  const blob = new Blob(['\uFEFF'+rows.map(row=>row.join(',')).join('\r\n')],{type:'text/csv;charset=utf-8'});
  const url=URL.createObjectURL(blob),link=document.createElement('a');link.href=url;link.download=`axis${config.joints.length}-${activeMode}-${Date.now()}.csv`;link.click();
  setTimeout(()=>URL.revokeObjectURL(url),3000);
});
