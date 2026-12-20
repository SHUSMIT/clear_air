(() => {
"use strict";
const BASE = (window.CAW_API_BASE || "").replace(/\/$/, "");
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const state = { meta: null, hide: new Set(), map: null, layers: null, data: null, btLoaded: false, facilities: [], facilityMarkers: [], shortlist: [], scene: { yaw: -.55, zoom: 1, weather: null } };
const BANDS = [[30,"#00a651"],[60,"#8cc63f"],[90,"#f2c200"],[120,"#f08a00"],[250,"#d7261e"],[300,"#7e0023"]];
const DEC_CLASS = { "GO": "GO", "CAUTION": "CAUTION", "NO-GO": "NOGO" };

async function api(path, params) {
  const q = new URLSearchParams(Object.entries(params || {}).filter(([, v]) => v !== "" && v != null));
  const r = await fetch(`${BASE}${path}${q.toString() ? "?" + q : ""}`);
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(body.error || body.detail || `request failed (${r.status})`);
  return body;
}

function rangeBar(p) {
  const W = 300, sx = (v) => Math.min(v, 300) / 300 * W;
  let x0 = 0, s = `<svg class="bar" viewBox="0 0 ${W} 26" role="img" aria-label="PM2.5 ${p.p10} to ${p.p90}, median ${p.median}">`;
  for (const [hi, c] of BANDS) { s += `<rect x="${sx(x0)}" y="9" width="${sx(hi) - sx(x0)}" height="8" fill="${c}" opacity=".38"/>`; x0 = hi; }
  s += `<rect x="${sx(p.p10)}" y="5" width="${Math.max(2, sx(p.p90) - sx(p.p10))}" height="16" fill="none" stroke="#16201a" stroke-width="2"/>`;
  s += `<rect x="${sx(p.median) - 1.5}" y="2" width="3" height="22" fill="#16201a"/>`;
  return s + "</svg>";
}
const fmtSlot = (s) => { const a = new Date(s.start), b = new Date(s.end); const t = (d) => d.toTimeString().slice(0, 5);
  return `${s.name} ${s.date.slice(5)}  ${t(a)}-${t(b)}`; };

function latestGroundRows(rows) {
  const grouped = new Map();
  for (const row of rows) {
    const group = grouped.get(row.ground_id) || [];
    group.push(row);
    grouped.set(row.ground_id, group);
  }
  const severity = { GO: 0, CAUTION: 1, "NO-GO": 2 };
  return [...grouped.values()].map((group) => {
    const latest = [...group].sort((a,b) => String(b.slot.start).localeCompare(String(a.slot.start)))[0];
    const worst = [...group].sort((a,b) => (severity[b.decision]-severity[a.decision]) || (b.pm25.median-a.pm25.median) || String(b.slot.start).localeCompare(String(a.slot.start)))[0];
    return { ...latest, worst_slot: worst === latest ? null : worst };
  }).sort((a,b) => (severity[a.decision]-severity[b.decision]) || (a.pm25.median-b.pm25.median) || a.ground_name.localeCompare(b.ground_name))
    .map((row,index) => ({...row,rank:index+1}));
}

function render(data) {
  const rows = latestGroundRows(data.rows || []);
  state.data = { ...data, rows };
  state.shortlist = data.grounds || [];
  const m = data.mode || {};
  const badge = $("#mode");
  const feedAge = String(m.label || "").match(/^LIVE \(updated (.*)\)$/)?.[1];
  badge.textContent = m.kind === "LIVE" ? `LIVE · feed checked ${feedAge || "time unknown"}` : (m.label || "");
  badge.className = "badge mode" + (m.kind === "LIVE" ? " live" : "");
  $("#synthetic").hidden = !m.synthetic;
  const lead = rows[0];
  $("#advice").textContent = lead
    ? `Latest available window: ${lead.ground_name}, ${lead.slot.name} on ${lead.slot.date} · median ${lead.pm25.median.toFixed(0)} µg/m³ · ${lead.category} · ${lead.decision}.`
    : (data.advice || "");
  const ol = $("#rows"); ol.innerHTML = "";
  for (const r of rows) {
    const cls = DEC_CLASS[r.decision];
    const hid = state.hide.has(r.ground_id);
    const li = document.createElement("li");
    li.className = `row ${cls}`; li.dataset.ground = r.ground_id;
    const wh = r.without_hide;
    const delta = wh ? `<p class="delta">Without hiding: ${wh.median.toFixed(0)} (${wh.p10.toFixed(0)}–${wh.p90.toFixed(0)}), ${esc(wh.decision)}. Hiding moved the median by ${(r.pm25.median - wh.median >= 0 ? "+" : "") + (r.pm25.median - wh.median).toFixed(0)} and the interval width by ${((r.pm25.p90 - r.pm25.p10) - (wh.p90 - wh.p10) >= 0 ? "+" : "") + ((r.pm25.p90 - r.pm25.p10) - (wh.p90 - wh.p10)).toFixed(0)}.</p>` : "";
    const worst = r.worst_slot ? `<p class="delta"><b>Worst slot:</b> ${esc(fmtSlot(r.worst_slot.slot))} · <b>${esc(r.worst_slot.decision)}</b> · median ${r.worst_slot.pm25.median.toFixed(0)} µg/m³</p>` : "";
    li.innerHTML = `<div class="r1"><span class="rank">${r.rank}</span><span><span class="gname">${esc(r.ground_name)}</span><br><span class="slot">Latest: ${esc(fmtSlot(r.slot))} &middot; ${esc(r.category)}</span></span>
      <span class="chips"><span class="chip ${cls}">${esc(r.decision)}</span></span></div>
      <div class="num">${r.pm25.median.toFixed(0)} <small>ug/m3, 80% range ${r.pm25.p10.toFixed(0)} to ${r.pm25.p90.toFixed(0)}</small></div>
      ${rangeBar(r.pm25)}<p class="sent">${esc(r.sentence)}</p>${worst}${delta}
      <button class="hide" aria-pressed="${hid}" data-g="${esc(r.ground_id)}">${hid ? "Showing without the nearest station" : "Hide the nearest station"}</button>`;
    li.addEventListener("mouseenter", () => focusGround(r.ground_id, true));
    li.addEventListener("mouseleave", () => focusGround(r.ground_id, false));
    ol.appendChild(li);
  }
  if (!rows.length) ol.innerHTML = "<li class='row'>No slot falls inside the forecast window for this time.</li>";
  ol.querySelectorAll("button.hide").forEach((b) => b.addEventListener("click", () => {
    const g = b.dataset.g; state.hide.has(g) ? state.hide.delete(g) : state.hide.add(g); load();
  }));
  drawMap(state.data);
  filterFacilities();
}

function drawMap(data) {
  if (!state.map) {
    state.map = L.map("map", { scrollWheelZoom: true }).setView([28.6, 77.2], 9);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 18, attribution: "&copy; OpenStreetMap contributors" }).addTo(state.map);
    const full=L.control({position:"topright"}); full.onAdd=()=>{const b=L.DomUtil.create("button","map-fullscreen-control");b.type="button";b.title="Toggle full-screen map";b.setAttribute("aria-label",b.title);b.textContent="⛶";L.DomEvent.disableClickPropagation(b);L.DomEvent.on(b,"click",()=>{const active=document.getElementById("map").classList.toggle("map-fullscreen");b.textContent=active?"×":"⛶";b.title=active?"Exit full-screen map":"Toggle full-screen map";setTimeout(()=>state.map.invalidateSize(),80);});return b;}; full.addTo(state.map);
    document.addEventListener("keydown",e=>{if(e.key==="Escape"&&document.getElementById("map").classList.contains("map-fullscreen")){document.getElementById("map").classList.remove("map-fullscreen");setTimeout(()=>state.map.invalidateSize(),80);}});
  }
  if (state.layers) state.layers.remove();
  state.layers = L.layerGroup().addTo(state.map);
  const best = {};
  for (const r of data.rows) if (!best[r.ground_id]) best[r.ground_id] = r;
  const pts = [];
  for (const s of data.stations) {
    const c = L.circleMarker([s.lat, s.lon], { radius: 8, color: s.hidden ? "#16201a" : "#ffffff", weight: s.hidden ? 2 : 1.5, dashArray: s.hidden ? "3 3" : null,
      fillColor: s.colour, fillOpacity: s.hidden ? 0.05 : s.freshness });
    c.bindPopup(`<b>${esc(s.name)}</b><br>${s.value == null ? "no recent reading" : `${s.value} ug/m3 (${esc(s.category)})<br>reported ${esc(s.reported)}`}${s.hidden ? "<br>hidden from the estimate" : ""}`);
    c.addTo(state.layers); pts.push([s.lat, s.lon]);
  }
  for (const g of data.grounds) {
    const b = best[g.ground_id];
    const col = !b ? "#5b675f" : b.decision === "GO" ? "#2e5a3a" : b.decision === "CAUTION" ? "#a86a00" : "#a3241b";
    const icon = L.divIcon({ className: "", html: `<div class="sq" style="background:${col}">${esc(b ? b.rank : "-")}</div>`, iconSize: [22, 22] });
    const mk = L.marker([g.lat, g.lon], { icon, title: g.name }).addTo(state.layers);
    const route=`https://www.google.com/maps/dir/?api=1&destination=${g.lat},${g.lon}`;
    mk.bindPopup(`<b>${esc(g.name)}</b>${b ? `<br>Latest slot: ${esc(b.slot.name)} ${esc(b.slot.date)}<br><strong>${esc(b.decision)} · ${b.pm25.median.toFixed(0)} µg/m³</strong>` : ""}<br><a href="${route}" target="_blank" rel="noopener">Directions</a>`);
    mk.on("click", () => openGround(g, b));
    pts.push([g.lat, g.lon]);
  }
  for (const f of state.facilities) {
    const curated = state.shortlist.some((g) => distanceKm(g.lat, g.lon, f.lat, f.lon) < .16);
    if (curated) continue;
    const color = f.kind === "cricket" ? "#176b87" : "#7651a6";
    const mk = L.circleMarker([f.lat, f.lon], { radius: 5, color: "#fff", weight: 1, fillColor: color, fillOpacity: .8 });
    const fname=f.display_name||f.name, route=`https://www.google.com/maps/dir/?api=1&destination=${f.lat},${f.lon}`;
    mk.bindPopup(`<b>${esc(fname)}</b><br>${f.kind === "cricket" ? "Cricket ground" : "Park or playground"}<br><a href="${route}" target="_blank" rel="noopener">Directions</a><br><button type="button" class="popup-scene" data-fid="${esc(f.id)}">Open ground view</button>`);
    mk.addTo(state.layers); mk.on("click", () => { setTimeout(() => document.querySelectorAll(".popup-scene").forEach((b) => b.onclick = () => openGround(f, null)), 0); });
    f._marker = mk;
  }
  if (pts.length && !state.fitted) { state.map.fitBounds(pts, { padding: [24, 24] }); state.fitted = true; }
}
function distanceKm(a,b,c,d) { const x=(a-c)*111, y=(b-d)*98; return Math.hypot(x,y); }
function facilityVisible(f) { const q=$("#facility-search").value.trim().toLowerCase(), kind=$("#facility-kind").value;
  if (kind === "verified") return false;
  if (kind !== "all" && f.kind !== kind) return false;
  if (/shop|store|retail|tent house/i.test(f.name)) return false;
  return !q || `${f.display_name||f.name} ${f.name} ${f.kind}`.toLowerCase().includes(q);
}
function filterFacilities() {
  const q=$("#facility-search").value.trim().toLowerCase(), kind=$("#facility-kind").value;
  const verified=state.shortlist.filter(g=>!q||`${g.name} ${g.campus||""} ${g.city||""}`.toLowerCase().includes(q));
  const visible=kind==="verified"?[]:state.facilities.filter(facilityVisible);
  $("#facility-count").textContent=`${kind==="verified"?verified.length:visible.length+state.shortlist.length} locations`;
  for (const f of state.facilities) if (f._marker) { if (visible.includes(f)) f._marker.addTo(state.layers); else state.layers.removeLayer(f._marker); }
  const list=$("#facility-list"), curated=kind==="verified"?verified:state.shortlist.filter(g=>!q||`${g.name} ${g.campus||""} ${g.city||""}`.toLowerCase().includes(q));
  const rows=[...curated.map(g=>`<li><button type="button" data-ground="${esc(g.ground_id)}"><b>${esc(g.name)}</b><span>${esc(g.city||"")}</span></button></li>`),...visible.slice(0,80).map(f=>`<li><button type="button" data-fid="${esc(f.id)}"><b>${esc(f.display_name||f.name)}</b><span>${f.kind==="cricket"?"Cricket ground":"Park or playground"} · <a href="${esc(f.source)}" target="_blank" rel="noopener">Map source</a></span></button></li>`)].sort((a,b)=>a.localeCompare(b));
  if(list) list.innerHTML=rows.join("")+(visible.length>80?`<li class="list-note">Showing first 80 mapped listings; narrow your search to see more.</li>`:"");
  list?.querySelectorAll("button[data-ground]").forEach(b=>b.addEventListener("click",()=>{const g=state.shortlist.find(x=>x.ground_id===b.dataset.ground);if(g){state.map.setView([g.lat,g.lon],15);openGround(g,state.data?.rows?.find(x=>x.ground_id===g.ground_id));}}));
  list?.querySelectorAll("button[data-fid]").forEach(b=>b.addEventListener("click",()=>{const f=state.facilities.find(x=>x.id===b.dataset.fid);if(f){state.map.setView([f.lat,f.lon],15);openGround(f,null);}}));
}
function openGround(g, best) {
  const dlg=$("#ground-view"); if (!dlg.open) dlg.showModal();
  $("#ground-title").textContent=g.display_name||g.name;
  $("#ground-weather").textContent="Loading local weather and light…";
  const verdict=$("#ground-verdict");
  if(best){verdict.className=`ground-verdict ${DEC_CLASS[best.decision]||""}`;verdict.textContent=`${best.decision} · estimated PM2.5 median ${best.pm25.median.toFixed(0)} µg/m³ · 80% range ${best.pm25.p10.toFixed(0)}–${best.pm25.p90.toFixed(0)} µg/m³ · ${best.slot.name}, ${best.slot.date}`;}
  else{verdict.className="ground-verdict";verdict.textContent="Air verdict: unavailable for this mapped location.";}
  state.scene.weather=null; state.scene.ground=g; state.scene.pm=best?.pm25?.median ?? null;
  launch3D(g,null,state.scene.pm,0);
  const url=`https://api.open-meteo.com/v1/forecast?latitude=${g.lat}&longitude=${g.lon}&hourly=temperature_2m,relative_humidity_2m,precipitation,weather_code,cloud_cover,visibility,wind_speed_10m&daily=sunrise,sunset&timezone=Asia%2FKolkata&forecast_days=2`;
  fetch(url).then(r=>{if(!r.ok) throw new Error(`weather request ${r.status}`); return r.json();}).then(w=>{
    const times=w.hourly.time, toLocal=(d)=>new Intl.DateTimeFormat("sv-SE",{timeZone:"Asia/Kolkata",year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",hourCycle:"h23"}).format(d).replace(" ","T");
    const nowKey=toLocal(new Date()),slotKey=best?.slot?.start?String(best.slot.start).replace(" ","T").slice(0,16):nowKey;
    const selectedIsForecast=slotKey>=times[0]&&slotKey<=times[times.length-1],targetKey=selectedIsForecast?slotKey:nowKey;
    let i=0,delta=Infinity;times.forEach((t,j)=>{const d=Math.abs(new Date(`${t}:00+05:30`).getTime()-new Date(`${targetKey}:00+05:30`).getTime());if(d<delta){i=j;delta=d;}});
    const date=String(w.hourly.time[i]).slice(0,10),di=w.daily.time.indexOf(date),weather={time:w.hourly.time[i],temp:w.hourly.temperature_2m[i],humidity:w.hourly.relative_humidity_2m[i],rain:w.hourly.precipitation[i],code:w.hourly.weather_code[i],cloud:w.hourly.cloud_cover[i],visibility:w.hourly.visibility[i],wind:w.hourly.wind_speed_10m[i],sunrise:w.daily.sunrise[di],sunset:w.daily.sunset[di]};
    if(!selectedIsForecast)state.scene.pm=null;
    state.scene.weather=weather;$("#ground-weather").textContent=`${selectedIsForecast?"Selected-slot":"Current"} forecast ${weather.time.replace("T"," ")} · ${weatherText(weather.code)} · ${weather.temp}°C · visibility ${(weather.visibility/1000).toFixed(1)} km${state.scene.pm==null?"":` · estimated PM2.5 ${state.scene.pm.toFixed(0)} µg/m³`}`;launch3D(g,weather,state.scene.pm,0);
  }).catch(e=>{ $("#ground-weather").textContent=`Forecast unavailable (${e.message}); showing a neutral scene.`; launch3D(g,null,state.scene.pm,0); });
}
function launch3D(g,w,pm,attempt){
  const fallback=$("#ground-fallback"),host=$("#ground-scene");
  if(window.CAWScene3D){const ok=window.CAWScene3D.open(g,w,pm);if(ok){fallback.hidden=true;host.dataset.webgl="ready";return;} host.dataset.webgl="unavailable";fallback.hidden=false;drawScene();return;}
  if(attempt<30){setTimeout(()=>launch3D(g,w,pm,attempt+1),100);return;}
  host.dataset.webgl="unavailable";fallback.hidden=false;drawScene();
}
function weatherText(c){if(c===45||c===48)return "fog";if(c>=95)return "thunderstorm";if(c>=80)return "showers";if(c>=71)return "snow";if(c>=61)return "rain";if(c>=51)return "drizzle";if(c>=3)return "cloudy";if(c===2)return "partly cloudy";return "clear";}
function drawScene(){const c=$("#ground-fallback"),box=c.getBoundingClientRect(),dpr=window.devicePixelRatio||1;if(!box.width)return;c.width=box.width*dpr;c.height=box.height*dpr;const x=c.getContext("2d");x.scale(dpr,dpr);const W=box.width,H=box.height,w=state.scene.weather||{}, code=w.code??0, fog=code===45||code===48, rain=(code>=51&&code<=82)||code>=95, cloud=w.cloud??25, pm=state.scene.pm??0;
  const hour=w.time?Number(w.time.slice(11,13)):new Date().getHours(), dawn=hour>=5&&hour<7, dusk=hour>=16&&hour<19, night=hour<5||hour>=19;let sky=night?"#101c30":dawn?"#536779":dusk?"#a66c69":"#83b6d0";x.fillStyle=sky;x.fillRect(0,0,W,H);const sunX=W*(.2+((hour%12)/12)*.6),sunY=dawn||dusk?H*.28:H*.19;x.beginPath();x.arc(night?W*.79:sunX,night?H*.16:sunY,night?12:22,0,Math.PI*2);x.fillStyle=night?"#e8edf2":dusk?"#ed9665":"#ffe7a6";x.fill();
  for(let j=0;j<Math.ceil(cloud/25);j++){const cx=(W*(.12+j*.25)+(state.scene.yaw*24))%W;x.fillStyle="rgba(238,244,246,.58)";x.beginPath();x.ellipse(cx,H*(.16+(j%2)*.08),44,12,0,0,7);x.fill();}
  const cx=W*.5,cy=H*.54,scale=Math.min(W/640,H/400)*state.scene.zoom,angle=state.scene.yaw;
  function proj(a,b,z=0){const xx=a*Math.cos(angle)-b*Math.sin(angle);const yy=a*Math.sin(angle)+b*Math.cos(angle);return [cx+xx*scale,cy+yy*scale*.48-z*scale];}
  function poly(points,fill,stroke){x.beginPath();points.forEach((p,i)=>{const [px,py]=proj(...p);i?x.lineTo(px,py):x.moveTo(px,py);});x.closePath();x.fillStyle=fill;x.fill();if(stroke){x.strokeStyle=stroke;x.lineWidth=2;x.stroke();}}
  // stylised oval stands + grass, composed in an orbitable pseudo-3D projection
  poly([[-230,-128,0],[230,-128,0],[230,128,0],[-230,128,0]],"#454e50");poly([[-205,-105,1],[205,-105,1],[205,105,1],[-205,105,1]],"#47835b");poly([[-55,-13,3],[55,-13,3],[55,13,3],[-55,13,3]],"#c8ad76");poly([[-3,-13,4],[3,-13,4],[3,13,4],[-3,13,4]],"#eee4cc");
  for(let n=0;n<5;n++){const a=n*Math.PI*2/5,px=Math.cos(a)*195,py=Math.sin(a)*96;const [u,v]=proj(px,py,0);x.fillStyle=n%2?"#687276":"#7d898b";x.fillRect(u-35*scale,v-9*scale,70*scale,18*scale);}
  x.strokeStyle="#e9efdf";x.lineWidth=2;x.beginPath();for(let n=0;n<=80;n++){const a=n*Math.PI*2/80,p=proj(Math.cos(a)*170,Math.sin(a)*82,2);n?x.lineTo(...p):x.moveTo(...p);}x.closePath();x.stroke();
  if(rain){x.strokeStyle="rgba(205,225,255,.7)";for(let k=0;k<36;k++){const rx=(k*67+Date.now()/12)%W,ry=(k*43+Date.now()/8)%H;x.beginPath();x.moveTo(rx,ry);x.lineTo(rx-4,ry+13);x.stroke();}}
  if(fog||pm>90){const alpha=fog?.38:Math.min(.5,pm/600);const grad=x.createLinearGradient(0,H*.35,0,H);grad.addColorStop(0,`rgba(210,216,218,${alpha*.45})`);grad.addColorStop(1,`rgba(210,216,218,${alpha})`);x.fillStyle=grad;x.fillRect(0,H*.3,W,H*.7);}
  x.fillStyle="rgba(255,255,255,.85)";x.font="600 13px Archivo, sans-serif";x.fillText(`${weatherText(code).toUpperCase()} · ${night?"NIGHT":dawn?"DAWN":dusk?"DUSK":"DAYLIGHT"}`,18,H-20);
}
function bindSceneControls(){$("#scene-close").onclick=()=>$("#ground-view").close();$("#ground-view").addEventListener("close",()=>window.CAWScene3D?.pause());window.addEventListener("resize",drawScene);}
function focusGround(id, on) {
  document.querySelectorAll(`.row[data-ground="${id}"]`).forEach((e) => e.classList.toggle("focus", on));
}

async function load() {
  const asof = $("#asof").value, moment = $("#moment").value;
  if (moment === "__live" && !asof) return liveMode();
  const params = { minutes: $("#minutes").value, hide_nearest: [...state.hide].join(",") };
  if (asof) params.asof = asof; else if (moment) params.moment = moment;
  $("#go").disabled = true;
  try { render(await api("/api/recommend", params)); }
  catch (e) { $("#advice").textContent = `Could not load: ${e.message}`; }
  finally { $("#go").disabled = false; }
}

// ---------- backtest charts (plain SVG)
function groupedBars(title, rows, series, unit, note) {
  const W = 360, H = 200, pad = { l: 38, r: 8, t: 10, b: 38 };
  const vals = rows.flatMap((r) => series.map((s) => r[s.key]).filter((v) => v != null));
  const max = Math.max(1, ...vals) * 1.1;
  const gw = (W - pad.l - pad.r) / rows.length, bw = Math.min(16, (gw - 8) / series.length);
  let s = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(title)}">`;
  for (let i = 0; i <= 4; i++) { const y = pad.t + (H - pad.t - pad.b) * (1 - i / 4);
    s += `<line x1="${pad.l}" x2="${W - pad.r}" y1="${y}" y2="${y}" stroke="#bcc3b9"/><text x="${pad.l - 4}" y="${y + 3}" font-size="9" text-anchor="end" fill="#5b675f">${(max * i / 4).toFixed(unit === "%" ? 2 : 0)}</text>`; }
  rows.forEach((r, i) => {
    const x0 = pad.l + i * gw + (gw - bw * series.length) / 2;
    series.forEach((se, j) => { const v = r[se.key]; if (v == null) return; const h = (H - pad.t - pad.b) * v / max;
      s += `<rect x="${x0 + j * bw}" y="${H - pad.b - h}" width="${bw - 1}" height="${h}" fill="${se.colour}"><title>${esc(se.label)}: ${v.toFixed(unit === "%" ? 2 : 1)} (n=${r.n})</title></rect>`; });
    s += `<text x="${pad.l + i * gw + gw / 2}" y="${H - pad.b + 13}" font-size="10" text-anchor="middle">${esc(r.label)}</text><text x="${pad.l + i * gw + gw / 2}" y="${H - pad.b + 25}" font-size="8.5" text-anchor="middle" fill="#5b675f">n=${r.n}</text>`;
  });
  s += "</svg><div class='key'>" + series.map((se) => `<span><i style="background:${se.colour}"></i>${esc(se.label)}</span>`).join("") + "</div>";
  return `<div class="chart"><h3>${esc(title)}</h3>${s}${note ? `<p class="slot">${esc(note)}</p>` : ""}</div>`;
}

async function loadBacktest() {
  if (state.btLoaded) return;
  let bt;
  try { bt = await api("/api/backtest"); } catch (e) { $("#bt-intro").textContent = `No backtest in this snapshot: ${e.message}`; return; }
  state.btLoaded = true;
  const g = bt.gate, o = bt.overall, n = bt.notes;
  const cov = (o.coverage * 100).toFixed(0);
  $("#bt-intro").innerHTML = `${bt.synthetic ? "<p><b>These numbers come from SYNTHETIC test data.</b></p>" : ""}
    <p>Past station readings were used to check how close the estimates came on other stations and later dates (${esc(n.test_from)} onward; ${n.n_rows} readings across ${n.n_heldout_stations} stations).
    Average error was <b>${o.model.toFixed(1)} ug/m3</b> for this estimate, <b>${o.nearest.toFixed(1)} ug/m3</b> for the nearest monitor, and <b>${o.idw.toFixed(1)} ug/m3</b> for a distance-based estimate.</p>
    <p>When the nearest reading was more than ${g.distance_km} km away, average error was ${g.model_mae.toFixed(1)} ug/m3 for this estimate and ${g.nearest_mae.toFixed(1)} ug/m3 for the nearest monitor. The estimate ${g.passed ? "was more accurate in this test" : "was not more accurate in this test"}. Its 80% range covered the recorded reading in ${cov}% of cases.</p>
    <p>These checks compare monitor readings; there are no reference sensors at the practice grounds.</p>`;
  const ser = [{ key: "model", label: "This estimate", colour: "#2e5a3a" }, { key: "nearest", label: "Nearest monitor", colour: "#a3241b" },
    { key: "idw", label: "Distance-based estimate", colour: "#a86a00" }, { key: "persist_hod", label: "Typical time-of-day pattern", colour: "#7d8a82" }];
  $("#charts").innerHTML = groupedBars("Error by distance to the nearest reading (MAE, ug/m3)", bt.by_distance, ser, "")
    + groupedBars("Error by age of the nearest reading (MAE, ug/m3)", bt.by_age, ser, "")
    + groupedBars("Error by forecast horizon (MAE, ug/m3)", bt.by_horizon, ser, "")
    + groupedBars("Interval width by distance (ug/m3, mean P10 to P90)", bt.by_distance, [{ key: "width", label: "Width", colour: "#16201a" }], "")
    + groupedBars("Interval coverage by distance (target 0.80)", bt.by_distance, [{ key: "coverage", label: "Coverage", colour: "#2e5a3a" }], "%");
  $("#bt-notes").innerHTML = `<h3>What this check covers</h3><ul>
    <li>It tests how estimates change when nearby readings are older, farther away, or unavailable.</li>
    <li>The comparison uses the readings available at each test time.</li>
    <li>Range coverage is shown separately because a close average can still come with uncertainty.</li></ul>`;
}

// ---------- boot
async function boot() {
  bindSceneControls();
  try { const r=await fetch("facilities.json"); if(!r.ok)throw new Error(String(r.status)); state.facilities=(await r.json()).facilities||[]; } catch(e) { $("#facility-count").textContent=`Facility map data unavailable (${e.message})`; }
  $("#facility-search").addEventListener("input",filterFacilities); $("#facility-kind").addEventListener("change",filterFacilities);
  try { state.meta = await api("/api/meta"); } catch (e) { $("#mode").textContent = "API unreachable"; $("#advice").textContent = e.message; return; }
  const m = state.meta;
  $("#synthetic").hidden = !m.synthetic;
  $("#moment").innerHTML = m.moments.map((x) => `<option value="${esc(x.id)}" title="${esc(x.why)}">${esc(x.label)} (${esc(x.asof.slice(0, 16).replace("T", " "))})</option>`).join("")
    + (m.live_available ? '<option value="__live">LIVE now</option>' : "");
  if (m.live_available) $("#moment").value = "__live";
  $("#minutes").innerHTML = m.minutes_options.map((x) => `<option value="${x}" ${x === 120 ? "selected" : ""}>${x} minutes</option>`).join("");
  const w = m.snapshot_window; $("#asof").min = w[0].slice(0, 16); $("#asof").max = w[1].slice(0, 16);
  $("#moment").addEventListener("change", () => { $("#asof").value = ""; if ($("#moment").value === "__live") liveMode(); else load(); });
  $("#asof").addEventListener("change", load);
  $("#minutes").addEventListener("change", load);
  $("#go").addEventListener("click", load);
  document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => {
    document.querySelectorAll(".tabs button").forEach((x) => x.setAttribute("aria-selected", x === b));
    document.querySelectorAll(".tabpane").forEach((p) => (p.hidden = p.id !== b.dataset.tab));
    if (b.dataset.tab === "honest") loadBacktest(); else if (state.map) setTimeout(() => state.map.invalidateSize(), 50);
  }));
  // The server ingests OpenAQ every five minutes. Refresh the live view on that cadence too.
  window.setInterval(() => {
    if ($("#moment").value === "__live" && !$("#go").disabled) liveMode();
  }, 5 * 60 * 1000);
  load();
}
async function liveMode() {
  $("#go").disabled = true;
  try { render(await api("/api/recommend", { mode: "live", minutes: $("#minutes").value, hide_nearest: [...state.hide].join(",") })); }
  catch (e) { $("#advice").textContent = `Live mode failed: ${e.message}`; }
  finally { $("#go").disabled = false; }
}
boot();
})();
