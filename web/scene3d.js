import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';

const canvas = document.querySelector('#ground-renderer');
const host = document.querySelector('#ground-scene');
const mat = (color, roughness = .9, extra = {}) => new THREE.MeshStandardMaterial({ color, roughness, ...extra });
let renderer, scene, camera, controls, sun, haze, rain, rainMat, rafOn = false, resizeObserver;
const stadiumLights = [], cloudGroups = [];
let state = { weather: null, pm25: null, ground: null };

function mesh(geometry, material, parent = scene, position = [0, 0, 0]) {
  const m = new THREE.Mesh(geometry, material);
  m.position.set(...position); m.castShadow = true; m.receiveShadow = true; parent.add(m); return m;
}
function ring(inner, outer, height, material) {
  const g = new THREE.RingGeometry(inner, outer, 128, 1);
  g.rotateX(-Math.PI / 2);
  const m=mesh(g, material, scene, [0, height, 0]);m.scale.set(1.28,1,.86);return m;
}
function tree(x, z, scale = 1) {
  const group = new THREE.Group(); scene.add(group); group.position.set(x, 0, z); group.scale.setScalar(scale);
  mesh(new THREE.CylinderGeometry(.18, .28, 2.2, 5), mat('#65513d'), group, [0, 1.1, 0]);
  mesh(new THREE.IcosahedronGeometry(1.7, 1), mat('#47734d'), group, [0, 3.1, 0]);
  mesh(new THREE.IcosahedronGeometry(1.15, 1), mat('#648854'), group, [.75, 3.65, -.1]);
}
function grassMaterial(){
  const c=document.createElement('canvas');c.width=256;c.height=256;const x=c.getContext('2d');x.fillStyle='#397b45';x.fillRect(0,0,256,256);
  let seed=1937;const rand=()=>{seed=(seed*1664525+1013904223)>>>0;return seed/4294967296;};
  for(let i=0;i<1500;i++){const shade=rand()>.5?'rgba(132,169,94,.15)':'rgba(20,75,39,.13)';x.fillStyle=shade;x.fillRect(rand()*256,rand()*256,1+rand()*3,1+rand()*2);}
  const texture=new THREE.CanvasTexture(c);texture.colorSpace=THREE.SRGBColorSpace;texture.wrapS=texture.wrapT=THREE.RepeatWrapping;texture.repeat.set(2,2);
  return new THREE.MeshStandardMaterial({map:texture,color:'#ffffff',roughness:1});
}
function buildGround() {
  stadiumLights.length=0;cloudGroups.length=0;
  scene = new THREE.Scene(); scene.background = new THREE.Color('#9dbbd0');
  camera = new THREE.PerspectiveCamera(45, 1, .1, 500); camera.position.set(72, 39, 82);
  renderer = new THREE.WebGLRenderer({ canvas, antialias: true, powerPreference: 'low-power' });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
  renderer.shadowMap.enabled = true; renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  controls = new OrbitControls(camera, canvas); controls.target.set(0, 4, 0); controls.enableDamping = true;
  controls.minDistance = 54; controls.maxDistance = 145; controls.maxPolarAngle = Math.PI * .47; controls.update();

  scene.add(new THREE.HemisphereLight('#dcecff', '#475541', 2.1));
  sun = new THREE.DirectionalLight('#fff1d4', 3.1); sun.position.set(-45, 80, 30); sun.castShadow = true;
  sun.shadow.mapSize.set(1024, 1024); sun.shadow.camera.left = -80; sun.shadow.camera.right = 80;
  sun.shadow.camera.top = 80; sun.shadow.camera.bottom = -80; sun.shadow.bias = -.00025; scene.add(sun);

  // Ground plane and access paths around the venue.
  mesh(new THREE.PlaneGeometry(240, 180), mat('#66765a'), scene, [0, -.65, 0]).rotation.x = -Math.PI / 2;
  const path = mesh(new THREE.CylinderGeometry(80, 80, .24, 128), mat('#9b9077'), scene, [0, -.45, 0]); path.scale.z = .64;
  const outer = mesh(new THREE.CylinderGeometry(74, 74, .38, 128), mat('#4c5150'), scene, [0, -.2, 0]); outer.scale.z = .68;
  // Terraced oval stands. Each ring is real geometry with a stepped profile and seat bands.
  const standColors = ['#73746d', '#8a887e', '#666c68', '#999184'];
  for (let row = 0; row < 9; row++) {
    const inner = 37 + row * 2.2, outerR = inner + 2.25, y = row * .78;
    ring(inner, outerR, y, mat(standColors[row % standColors.length]));
    if (row % 2 === 0) ring(inner + .35, inner + .62, y + .035, mat('#a5a091'));
    const seatMaterial=mat(['#425d68','#766b5b','#536b62'][row%3],.72);
    const seats=new THREE.InstancedMesh(new THREE.BoxGeometry(.72,.3,.42),seatMaterial,96);
    const backs=new THREE.InstancedMesh(new THREE.BoxGeometry(.72,.48,.12),seatMaterial,96);
    const obj=new THREE.Object3D();let seatCount=0;
    for(let n=0;n<96;n++){if(n%14<2)continue;const a=n/96*Math.PI*2,r=inner+1.18;obj.position.set(Math.cos(a)*r*1.28,y+.3,Math.sin(a)*r*.86);obj.rotation.set(0,-a,0);obj.updateMatrix();seats.setMatrixAt(seatCount,obj.matrix);obj.position.y=y+.65;obj.position.z+=Math.sin(a)*.12;obj.updateMatrix();backs.setMatrixAt(seatCount,obj.matrix);seatCount++;}
    seats.count=backs.count=seatCount;seats.castShadow=backs.castShadow=true;seats.receiveShadow=backs.receiveShadow=true;scene.add(seats,backs);
  }
  // Turf oval, boundary rope, inner ring, and the cricket square.
  const turf = mesh(new THREE.CircleGeometry(1, 128), grassMaterial(), scene, [0, .08, 0]);
  turf.scale.set(37.5, 24, 1); turf.rotation.x = -Math.PI / 2;
  const ellipseLine=(rx,rz,y,radius,color)=>{const pts=[];for(let i=0;i<128;i++){const a=i/128*Math.PI*2;pts.push(new THREE.Vector3(Math.cos(a)*rx,y,Math.sin(a)*rz));}const path=new THREE.CatmullRomCurve3(pts,true,'centripetal');scene.add(new THREE.Mesh(new THREE.TubeGeometry(path,160,radius,6,true),mat(color)));};
  ellipseLine(34.7,21.6,.22,.12,'#eee9d6');ellipseLine(20,12.2,.23,.075,'#d9dfcf');
  const square = mesh(new THREE.BoxGeometry(15, .16, 7.6), mat('#826b4c'), scene, [0, .22, 0]);
  for (const z of [-2.55, 2.55]) mesh(new THREE.BoxGeometry(1.2, .035, .09), mat('#e7ddc7'), scene, [0, .32, z]);
  for (const z of [-3.15,3.15]) for (const x of [-.28, 0, .28]) mesh(new THREE.CylinderGeometry(.055, .055, 1.1, 8), mat('#eee6ce'), scene, [x, .88, z]);

  // Pavilion with shaded verandah, glazed bays, roof and entry steps.
  mesh(new THREE.BoxGeometry(24, 6, 7), mat('#c9c1a9'), scene, [0, 3.2, -55]);
  mesh(new THREE.BoxGeometry(26, .8, 9), mat('#524f49'), scene, [0, 6.6, -55]);
  for (let i = -4; i <= 4; i++) {
    mesh(new THREE.BoxGeometry(1.55, 3.2, .12), mat('#426276', .4, { metalness: .15 }), scene, [i * 2.55, 3.25, -51.42]);
    mesh(new THREE.BoxGeometry(.13, 3.7, .16), mat('#e0d6be'), scene, [i * 2.55 + 1.25, 3.2, -51.35]);
  }
  mesh(new THREE.BoxGeometry(15, .65, 2.3), mat('#d8cfb8'), scene, [0, .35, -50.3]);
  const boardCanvas=document.createElement('canvas');boardCanvas.width=512;boardCanvas.height=180;const boardCtx=boardCanvas.getContext('2d');
  boardCtx.fillStyle='#18333a';boardCtx.fillRect(0,0,512,180);boardCtx.fillStyle='#e7d39a';boardCtx.font='bold 42px Arial';boardCtx.fillText('CRICKET GROUND',26,62);boardCtx.fillStyle='#f3f1df';boardCtx.font='bold 50px Arial';boardCtx.fillText('PRACTICE AREA',26,136);
  const boardTexture=new THREE.CanvasTexture(boardCanvas);boardTexture.colorSpace=THREE.SRGBColorSpace;
  const board=mesh(new THREE.BoxGeometry(8.8,2.5,.22),mat('#18333a'),scene,[0,5.15,-51.1]);
  const boardFace=new THREE.Mesh(new THREE.PlaneGeometry(8.45,2.15),new THREE.MeshBasicMaterial({map:boardTexture}));boardFace.position.set(0,5.15,-50.96);scene.add(boardFace);
  // Light masts and compact luminaire banks.
  for (const [x, z] of [[-43,-28],[43,-28],[-43,28],[43,28]]) {
    mesh(new THREE.CylinderGeometry(.16, .25, 22, 6), mat('#6b7478', .5, { metalness: .5 }), scene, [x, 11, z]);
    mesh(new THREE.BoxGeometry(4.1, .65, .48), mat('#4e5a5e', .45, { metalness: .35 }), scene, [x, 22, z]);
    const lampMaterial=mat('#fff0c7', .3, { emissive: '#14120c', emissiveIntensity: .2 });
    for (let n = -1; n <= 1; n++) mesh(new THREE.BoxGeometry(.55, .42, .12), lampMaterial, scene, [x + n * 1.1, 22, z + .28]);
    const flood=new THREE.PointLight('#ffe5ad',0,76,1.6);flood.position.set(x,21,z);scene.add(flood);stadiumLights.push({flood,lampMaterial});
  }
  // Low-poly tree line, perimeter path and small utility blocks add scale and depth.
  for (let i = 0; i < 42; i++) {
    const a = i / 42 * Math.PI * 2, r = 88 + (i % 3) * 4;
    tree(Math.cos(a) * r, Math.sin(a) * r * .66, 1.05 + (i % 4) * .12);
  }
  for(const [x,z,s] of [[-90,-112,1.25],[0,-128,1.55],[92,-110,1.2]]){const hill=mesh(new THREE.IcosahedronGeometry(26,2),mat('#647b5c'),scene,[x,-5,z]);hill.scale.set(s,.42,.62);}
  for(let k=0;k<5;k++){const group=new THREE.Group();group.position.set(-58+k*29,50,(k%2?1:-1)*35);scene.add(group);for(let j=0;j<5;j++){const p=mesh(new THREE.IcosahedronGeometry(2.5+(j%3)*.45,1),mat('#b9c6cc'),group,[j*3.2-6.4,(j%2)*.6,(j%3)*.7]);p.scale.set(1.4,.55,.85);}cloudGroups.push(group);}
  haze = new THREE.Fog('#9dbbd0', 125, 260); scene.fog = haze;
  const drops = new Float32Array(240 * 3);
  for (let i=0;i<240;i++){drops[i*3]=(Math.random()-.5)*110; drops[i*3+1]=Math.random()*48; drops[i*3+2]=(Math.random()-.5)*75;}
  const rg = new THREE.BufferGeometry(); rg.setAttribute('position', new THREE.BufferAttribute(drops,3));
  rainMat = new THREE.PointsMaterial({ color: '#d8e8f2', size: .32, transparent: true, opacity: .7 });
  rain = new THREE.Points(rg, rainMat); rain.visible = false; scene.add(rain);
  resizeObserver = new ResizeObserver(resize); resizeObserver.observe(host); resize();
}
function resize(){ if(!renderer) return; const w=Math.max(1,host.clientWidth),h=Math.max(1,host.clientHeight); renderer.setSize(w,h,false);camera.aspect=w/h;camera.updateProjectionMatrix();renderer.render(scene,camera); }
function applyConditions(weather, pm25){
  state.weather=weather||{};state.pm25=pm25;
  if(!renderer)return;
  const w=state.weather, code=Number(w.code??0), cloud=Number(w.cloud??20), hour=w.time?Number(w.time.slice(11,13)):14;
  const night=hour<5||hour>=19, dawn=hour>=5&&hour<7, dusk=hour>=16&&hour<19;
  const skyHex=night?'#111b31':dawn?'#8e9aa5':dusk?'#ba8170':cloud>70?'#83929b':'#a9d0e4';
  scene.background.set(skyHex);haze.color.set(skyHex);
  const smog=pm25==null?0:Math.max(0,Math.min(.68,(Number(pm25)-45)/380));
  const foggy=code===45||code===48;scene.fog.near=(foggy||smog>.15)?18:105;scene.fog.far=(foggy?72:smog>.15?145:280);
  sun.color.set(night?'#8799bd':dusk?'#f2a477':'#fff0d4');sun.intensity=night?.18:dusk?1.35:cloud>70?1.5:3.1;sun.position.set(night?35:-45,night?65:80,30);
  stadiumLights.forEach(({flood,lampMaterial})=>{flood.intensity=night?420:0;lampMaterial.emissive.set(night?'#ffe6a6':'#14120c');lampMaterial.emissiveIntensity=night?3.2:.2;});
  cloudGroups.forEach(g=>g.visible=cloud>28);
  rain.visible=(code>=51&&code<=82)||code>=95;rainMat.opacity=code>=95?.85:.52;
  renderer.render(scene,camera);
}
function start(){if(!rafOn){rafOn=true;renderer.setAnimationLoop(()=>{controls.update();if(rain.visible){const p=rain.geometry.attributes.position;for(let i=0;i<p.count;i++){let y=p.getY(i)-.55;if(y<.4)y=42;p.setY(i,y);}p.needsUpdate=true;}renderer.render(scene,camera);});}}
function pause(){if(rafOn){renderer.setAnimationLoop(null);rafOn=false;}}
function open(ground,weather,pm25){try{if(!renderer)buildGround();state.ground=ground;applyConditions(weather,pm25);start();return true;}catch(error){console.error('3D ground renderer unavailable',error);host.dataset.webgl='unavailable';return false;}}
window.CAWScene3D={open,update:applyConditions,pause};
