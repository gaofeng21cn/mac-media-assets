import {PaperStage, phase, arc, lerp} from './paper-runtime.mjs';
import {loadCatalog, available, assetStyles, filterRowsByStyle, PACK_OPTIONS, matchesPack, matchesSystem} from './catalog.mjs';

const root = new URL('../../', location.href);
const [allRows, assemblies, kits, discovery, coverage, taxonomy] = await Promise.all([
  loadCatalog(root),
  ...['collections/assemblies.json', 'collections/event-kits.json', 'collections/discovery.json', 'collections/character-coverage.json', 'collections/taxonomy.json'].map(
    async p => {
      const response = await fetch(new URL(p, root));
      if (!response.ok) throw Error(p);
      return response.json();
    },
  ),
]);

const discoveryAssets = discovery.assets || {};
const categoryLabels = Object.fromEntries((taxonomy.categories || []).map(c => [c.id, c.label]));
const rows = allRows.filter(available);
const byId = new Map(rows.map(row => [row.id, row]));
const preferred = new Set(Object.values(coverage.roles || {}).flatMap(role => Object.values(role.current_assets || {})));
const catalog = {};
for (const row of rows) {
  if (!preferred.has(catalog[row.source_id]?.id) || preferred.has(row.id)) catalog[row.source_id] = row;
}
const currentVisualRows = Object.values(catalog).filter(
  row => !['audio', 'music_score', 'code_component', 'component', 'motion_recipe'].includes(row.kind),
);

const assemblyConfig = [...assemblies.assemblies, ...kits.kits]
  .filter(
    item =>
      item.sample?.startsWith('tools/preview-engine/index.html#')
      && item.parts.every(part => byId.has(part.asset_id))
      && (!item.preview_asset_id || byId.has(item.preview_asset_id)),
  )
  .map(item => {
    const memberStyles = new Set(
      item.parts
        .map(p => byId.get(p.asset_id))
        .filter(Boolean)
        .filter(r => !['audio', 'music_score'].includes(r.kind))
        .flatMap(r => assetStyles(r, discoveryAssets)),
    );
    return { ...item, itemKind: 'assembly', styles: memberStyles.size ? [...memberStyles] : ['paper_collage'] };
  });

const papercutShowcases = currentVisualRows
  .filter(row => assetStyles(row, discoveryAssets).includes('papercut_theatre'))
  .sort((a, b) => (discoveryAssets[a.source_id]?.display_title || a.title).localeCompare(discoveryAssets[b.source_id]?.display_title || b.title, 'zh-CN'))
  .map(row => ({
    id: `papercut:${row.source_id}`,
    title: `[立体剪纸] ${discoveryAssets[row.source_id]?.display_title || row.title}`,
    relationship: discoveryAssets[row.source_id]?.usage_notes || row.title,
    parts: [{ asset_id: row.id, source_id: row.source_id, revision: row.revision }],
    itemKind: 'papercut_asset',
    styles: ['papercut_theatre'],
    row,
  }));

const allItems = [...assemblyConfig, ...papercutShowcases];
const styleSelect = document.querySelector('#style');
const select = document.querySelector('#shot');
const searchFilter = document.querySelector('#search-filter');
const categoryFilter = document.querySelector('#category-filter');
const styleSummary = document.querySelector('#style-summary');
const galleryGrid = document.querySelector('#gallery-grid');
const systemFilter = document.querySelector('#system-filter');
const packFilter = document.querySelector('#pack-filter');

for (const cat of taxonomy.categories || []) {
  if (['bgm', 'sfx'].includes(cat.id)) continue;
  const opt = document.createElement('option');
  opt.value = cat.id;
  opt.textContent = `${cat.label} (${cat.id})`;
  categoryFilter.append(opt);
}
for (const system of taxonomy.medical_systems || []) {
  const opt = document.createElement('option'); opt.value = system.id; opt.textContent = system.label; systemFilter.append(opt);
}
for (const pack of PACK_OPTIONS) {
  const opt = document.createElement('option'); opt.value = pack.value; opt.textContent = pack.label; packFilter.append(opt);
}

const recipes = {};
for (const item of assemblyConfig.filter(c => c.preview_asset_id)) {
  const row = byId.get(item.preview_asset_id);
  const file = row.payload.find(p => p.path.endsWith('/sequence.json'));
  const base = new URL(file.path.replace(/sequence\.json$/, ''), root);
  const recipe = await (await fetch(new URL('sequence.json', base))).json();
  const {renderStudy} = await import(new URL('runtime.mjs', base));
  const images = {};
  for (const [id, info] of Object.entries(recipe.images)) {
    const image = new Image();
    image.src = new URL(info.path, base);
    await image.decode();
    images[id] = image;
  }
  recipes[item.id] = {recipe, renderStudy, images};
}

const assets = {};
const previewCanvas = document.querySelector('#stage');
let previewVisible = false;
const viewportObserver = new IntersectionObserver(entries => {
  const inView = entries[0].isIntersecting;
  if (inView && !previewVisible) requestAnimationFrame(loop);
  previewVisible = inView;
});
const assetVersions = {};
const recordCache = new Map();

async function ensureVersionLoaded(row) {
  if (assetVersions[row.id]) return assetVersions[row.id];
  if (!row.payload.some(p => /\.(png|webp|jpe?g)$/i.test(p.path))) {
    assetVersions[row.id] = {};
    return {};
  }
  const rec = await (await fetch(new URL(row.portable_record, root))).json();
  recordCache.set(row.id, rec);
  const versionAssets = {};
  const parts = rec.asset_bundle?.length
    ? rec.asset_bundle
    : [{asset_id: 'whole', path: rec.entry, content_bounds: rec.content_bounds}];
  for (const p of parts) {
    if (!p.path || !/\.(png|webp|jpe?g)$/i.test(p.path)) continue;
    const file = row.payload.find(f => f.path.endsWith('/' + p.path));
    if (!file) continue;
    const image = new Image();
    image.src = new URL(file.path, root);
    await image.decode();
    const id = p.asset_id === 'whole' ? row.source_id : row.source_id + ':' + p.asset_id;
    versionAssets[id] = {
      image,
      bounds:
        (p.asset_id === 'whole'
          ? discoveryAssets[row.source_id]?.geometry_revision === row.revision
            ? discoveryAssets[row.source_id]?.visible_bounds
            : null
          : null) || p.content_bounds,
    };
  }
  const rigPart = rec.asset_bundle?.find(p => p.role === 'rig' || p.path?.endsWith('/rig.json'));
  if (rigPart) {
    const file = row.payload.find(f => f.path.endsWith('/' + rigPart.path));
    if (file) versionAssets.__rig = await (await fetch(new URL(file.path, root))).json();
  }
  assetVersions[row.id] = versionAssets;
  return versionAssets;
}

// Preload assembly assets immediately for instant scrubbing
for (const item of assemblyConfig) {
  for (const part of item.parts) {
    const row = byId.get(part.asset_id);
    if (row) await ensureVersionLoaded(row);
  }
}

const stage = new PaperStage(document.querySelector('#stage'), assets);
const r = n => 'reserve_' + n + '_v1';
const draw = (id, x, y, w, o = {}) => stage.piece(id, {x, y, w, ...o});
const move = (id, a, b, w, t, start = 0, end = 2, options = {}) => {
  const p = arc(a, b, phase(t, start, end), options.lift || 35);
  draw(id, p.x, p.y, w, options);
};

function drawPapercutPreviewBackdrop(ctx, labelText) {
  ctx.save();
  const bgGrad = ctx.createLinearGradient(0, 0, 1280, 560);
  bgGrad.addColorStop(0, '#f6efe0');
  bgGrad.addColorStop(1, '#e4d6bc');
  ctx.fillStyle = bgGrad;
  ctx.fillRect(0, 0, 1280, 562);

  // Cutting mat card
  ctx.fillStyle = '#d3dfd4';
  ctx.beginPath();
  ctx.roundRect(64, 84, 1152, 452, 20);
  ctx.fill();
  ctx.strokeStyle = '#fcf7ea';
  ctx.lineWidth = 3;
  ctx.stroke();

  // Top pine-teal heading pill
  ctx.fillStyle = '#d8b87a';
  ctx.beginPath();
  ctx.roundRect(86, 28, 540, 44, 12);
  ctx.fill();
  ctx.fillStyle = '#185549';
  ctx.beginPath();
  ctx.roundRect(80, 23, 540, 44, 12);
  ctx.fill();
  ctx.fillStyle = '#fcf7ea';
  ctx.font = '700 21px "PingFang SC", system-ui, sans-serif';
  ctx.fillText(labelText, 102, 52);

  // Dark walnut caption apron
  ctx.fillStyle = '#b48659';
  ctx.fillRect(0, 558, 1280, 12);
  const apron = ctx.createLinearGradient(0, 570, 0, 720);
  apron.addColorStop(0, '#63432b');
  apron.addColorStop(1, '#4c321e');
  ctx.fillStyle = apron;
  ctx.fillRect(0, 570, 1280, 150);
  ctx.restore();
}

function renderDynamicVisualRow(row, t) {
  const ctx = stage.ctx;
  const styles = assetStyles(row, discoveryAssets);
  const title = discoveryAssets[row.source_id]?.display_title || row.title;
  if (styles.includes('papercut_theatre')) {
    drawPapercutPreviewBackdrop(ctx, `papercut_theatre · ${title}`);
  }
  const keys = Object.keys(assets);
  if (!keys.length) return;
  const u = phase(t, 0, 1.4);
  const floatY = Math.sin(t * 1.8) * 4;
  if (keys.length === 1) {
    const entry = assets[keys[0]];
    const iw = entry.image.width || 400;
    const ih = entry.image.height || 400;
    const targetW = Math.min(460, Math.max(220, Math.round(370 * (iw / Math.max(1, ih)))));
    ctx.save();
    ctx.fillStyle = 'rgba(34,22,12,0.24)';
    ctx.beginPath();
    ctx.ellipse(640, 512, targetW * 0.34, 14, 0, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
    draw(keys[0], 640, lerp(340, 315, u) + floatY, targetW);
  } else {
    const span = Math.min(760, keys.length * 300);
    keys.forEach((k, idx) => {
      const cx = 640 - span / 2 + (span / Math.max(1, keys.length - 1)) * idx;
      draw(k, cx, 320 + (idx % 2 === 0 ? floatY : -floatY), 260, {angle: (idx - 0.5) * 0.04 * u});
    });
  }
}

let customRowPreview = null;

function scene(id, t) {
  stage.begin(t);
  if (customRowPreview && id === `asset:${customRowPreview.source_id}`) {
    renderDynamicVisualRow(customRowPreview, t);
    return;
  }
  const showcase = papercutShowcases.find(s => s.id === id);
  if (showcase) {
    renderDynamicVisualRow(showcase.row, t);
    return;
  }
  if (recipes[id]) {
    const {recipe, renderStudy, images} = recipes[id];
    window.__state = renderStudy(stage.ctx, images, recipe, t);
    return;
  }
  const u = phase(t, .5, 2), v = phase(t, 3, 4.5), p = phase(t, 1, 3);
  const base = (name, x, y, w) => draw(r(name), x, y, w);
  if (['door'].includes(id)) {
    const hinge = Math.max(.05, 1 - p * .95);
    draw(r('door_leaf'), 514 + 126 * hinge, 360, 252, {h: 555, hinge, shadow: 0});
    base('door_frame', 640, 360, 380);
  } else if (['calendar', 'followup'].includes(id)) {
    const cx = id === 'calendar' ? 640 : 390;
    base('calendar_base', cx, 415, 340);
    const top = 270, h = 290, turn = Math.cos(Math.PI * u);
    draw(r('calendar_leaf'), cx + 25, top + h / 2, 230, {h, shadow: 2});
    if (u < .98) draw(r('calendar_leaf'), cx + 25, top + h / 2 * turn, 230, {h, hingeY: turn, shadow: 2});
    if (id === 'followup') {
      base('notebook_cover', 930, 410, 420);
      draw(r('notebook_page'), 1040, lerp(-180, 410, phase(t, 2.7, 4.5)), 170, {h: 240});
    }
  } else if (id === 'notebook') {
    const turn = Math.cos(Math.PI * u);
    base('notebook_cover', 640, 380, 680);
    draw(r('notebook_page'), 495, 380, 260, {h: 360});
    draw(r('notebook_page'), 785, 380, 260, {h: 360});
    draw(r('notebook_page'), 640 + 130 * turn, 380, 260, {h: 360, hinge: turn});
  } else if (id === 'specimen') {
    base('tube', 560, 400, 85);
    move(r('tube_cap'), {x: 800, y: 130}, {x: 560, y: 175}, 94, t, .4, 2, {angle: 0, lift: 35});
    base('tube_rack', 930, 480, 300);
    stage.contact('cap_contact', 2, {x: 560, y: 214});
  } else if (id === 'room') {
    base('wall', 640, 300, 1160);
    draw(r('floor'), 640, 590, 1160, {h: 220, shadow: 0});
    base('shelf', 970, 365, 240);
    base('chair', 390, 420, 175);
    base('table', 615, 478, 600);
  } else if (id === 'evidence_compare') {
    base('mri', 290, 380, 300);
    base('tube', 760, 370, 55);
    base('folder', 1060, 440, 245);
    move('paper_blank_report', {x: 620, y: 230}, {x: 590, y: 380}, 180, t, 1, 3, {lift: 15});
  } else if (id === 'meal' || id === 'meal_action') {
    base('plate', 600, 360, 560);
    move(r('rice'), {x: 235, y: -150}, {x: 500, y: 365}, 170, t, .2, 1.6);
    move(r('broccoli'), {x: 630, y: -180}, {x: 615, y: 270}, 105, t, 1.8, 3);
    const served = arc({x: 980, y: -150}, {x: 695, y: 410}, phase(t, 1, 2.4), 35), take = id === 'meal_action' ? phase(t, 3, 4.5) : 0;
    const fish = {x: lerp(served.x, 900, take), y: lerp(served.y, 240, take)};
    draw(r('fish'), fish.x, fish.y, 180);
    if (id === 'meal_action' && t >= 2.8) draw(r('hand_pinch'), fish.x + 135, fish.y - 15, 280, {opacity: phase(t, 2.8, 3)});
  } else if (id === 'anatomy_focus' || id === 'structure_focus') {
    const source = t < 3 ? r('heart') : r('heart_cut');
    draw(source, lerp(430, 580, p), 360, lerp(300, 560, p));
    if (t >= 3) {
      const a = assets[r('heart_cut')];
      const b = a.bounds || [0, 0, a.image.width, a.image.height];
      const bw = b[2] - b[0], bh = b[3] - b[1];
      draw(r('heart_cut'), 1040, 355, 330, {crop: [b[0] + bw * .25, b[1] + bh * .35, b[0] + bw * .65, b[1] + bh * .75]});
    }
  } else if (id === 'glucose' || id === 'glucose_action') {
    draw('paper_glucose_meter_parts_v1:body', 640, 270, 310);
    move('paper_glucose_meter_parts_v1:strip', {x: 640, y: 760}, {x: 640, y: 505}, 17, t, 1, 3, {angle: Math.PI, lift: 0});
    draw('paper_glucose_meter_parts_v1:body', 640, 270, 310);
    if (id === 'glucose_action') move(r('notebook_page'), {x: 1060, y: 800}, {x: 1040, y: 365}, 280, t, 3, 4.5);
    stage.contact('strip_contact', 3, {x: 650, y: 480});
  } else if (id === 'pressure') {
    draw('paper_upper_arm_monitor_parts_v1:body', 460, 370, 390);
    draw('paper_upper_arm_monitor_parts_v1:cuff', 850, 380, 350, {angle: -.08 * u});
  } else if (id === 'medicine' || id === 'medicine_action') {
    draw('paper_medicine_bottle_parts_v1:body', 640, 420, 240);
    move('paper_medicine_bottle_parts_v1:cap', {x: 640, y: 180}, {x: 820, y: 150}, 158, t, .6, 2.4, {angle: u * .6});
    if (id === 'medicine_action') {
      move(r('pillbox'), {x: 1000, y: 800}, {x: 1010, y: 450}, 240, t, 2, 3.3);
      move(r('notebook_page'), {x: 300, y: 800}, {x: 300, y: 400}, 300, t, 3.2, 4.5);
    }
  } else if (id === 'report_handoff') {
    const handoff = phase(t, .4, 2.5), archive = phase(t, 3, 4.5), release = phase(t, 4.5, 5.5);
    const paper = {x: lerp(730, 600, handoff) + 440 * archive, y: lerp(355, 390, handoff) + 65 * archive - Math.sin(Math.PI * archive) * 90};
    draw('paper_open_envelope', 1040, 490, 300);
    draw('mac_left_receive_v1', 420 + 440 * archive - 180 * release, 440 + (paper.y - 390) * archive + 180 * release, 390, {opacity: 1 - release});
    draw('paper_blank_report', paper.x, paper.y, 190);
    const away = phase(t, 2.5, 3.1);
    draw('mac_right_pinch_v1', 940 - 130 * handoff + 190 * away, 300 + 35 * handoff - 130 * away, 370, {opacity: 1 - away});
    const c = stage.ctx;
    c.save();
    c.beginPath();
    c.moveTo(891, 450);
    c.lineTo(1034, 509);
    c.lineTo(1174, 432);
    c.lineTo(1190, 620);
    c.lineTo(890, 620);
    c.closePath();
    c.clip();
    draw('paper_open_envelope', 1040, 490, 300);
    c.restore();
    stage.contact('paper_transfer', 2.5, {x: 600, y: 470});
  }
}

let activeStyle = new URLSearchParams(location.search).get('style') || 'all';
if (!['all', 'papercut_theatre', 'paper_collage'].includes(activeStyle)) activeStyle = 'all';
styleSelect.value = activeStyle;

let selected = location.hash.slice(1) || 'report_handoff';
const slider = document.querySelector('#time');
const clock = document.querySelector('#clock');
const notes = document.querySelector('#notes');
let start = 0, animationEpoch = performance.now(), playing = false, enableSound = false, audio = null;

function visibleItems() {
  if (activeStyle === 'all') return allItems;
  return allItems.filter(it => it.styles.includes(activeStyle));
}

function populateShotOptions() {
  const list = visibleItems();
  select.innerHTML = '';
  for (const item of list) {
    const o = document.createElement('option');
    o.value = item.id;
    o.textContent = item.title;
    select.append(o);
  }
  if (!list.some(c => c.id === selected)) {
    selected = list[0]?.id || '';
  }
  select.value = selected;
}

function matchesKeyword(row, rawQuery) {
  const terms = String(rawQuery || '').trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (!terms.length) return true;
  const meta = discoveryAssets[row.source_id] || row.discovery || {};
  const haystack = [
    row.source_id,
    row.title,
    meta.display_title,
    meta.pair_group_id,
    ...(meta.aliases || []),
    ...(row.tags || []),
    ...(meta.medical_systems || []),
  ].filter(Boolean).join('\n').toLowerCase();
  return terms.every(term => haystack.includes(term));
}

function renderGallery() {
  const filteredByStyle = filterRowsByStyle(currentVisualRows, activeStyle, discoveryAssets);
  const wantedCat = categoryFilter.value;
  const keyword = searchFilter?.value || '';
  const shown = filteredByStyle
    .filter(r => !wantedCat || (discoveryAssets[r.source_id]?.category || r.discovery?.category) === wantedCat)
    .filter(r => matchesSystem(r, systemFilter.value, discoveryAssets))
    .filter(r => matchesPack(r, packFilter.value, discoveryAssets))
    .filter(r => matchesKeyword(r, keyword))
    .sort((a, b) => (discoveryAssets[a.source_id]?.display_title || a.title).localeCompare(discoveryAssets[b.source_id]?.display_title || b.title, 'zh-CN'));

  const ptCount = filterRowsByStyle(currentVisualRows, 'papercut_theatre', discoveryAssets).length;
  const pcCount = filterRowsByStyle(currentVisualRows, 'paper_collage', discoveryAssets).length;
  styleSummary.textContent = `当前显示 ${shown.length} 件（剪纸剧场 ${ptCount} · 水彩拼贴 ${pcCount}）`;

  galleryGrid.innerHTML = '';
  for (const row of shown) {
    const card = document.createElement('div');
    card.className = 'asset-card';
    const styles = assetStyles(row, discoveryAssets);
    const isPapercut = styles.includes('papercut_theatre');
    const sampleFile =
      row.payload.find(p => p.path.endsWith('/samples/assembly-check.jpg'))
      || row.payload.find(p => p.path.endsWith('/samples/three-backgrounds.jpg'))
      || row.payload.find(p => /\.(webp|png|jpe?g)$/i.test(p.path));
    if (sampleFile) {
      const img = document.createElement('img');
      img.loading = 'lazy';
      img.src = new URL(sampleFile.path, root);
      img.alt = row.title;
      card.append(img);
    }
    const meta = document.createElement('div');
    meta.className = 'asset-meta';
    const styleBadge = document.createElement('span');
    styleBadge.className = 'badge ' + (isPapercut ? 'badge-papercut' : 'badge-collage');
    styleBadge.textContent = isPapercut ? 'papercut_theatre' : 'paper_collage';
    const catId = discoveryAssets[row.source_id]?.category || row.discovery?.category || '';
    const catBadge = document.createElement('span');
    catBadge.className = 'badge';
    catBadge.textContent = categoryLabels[catId] || catId;
    meta.append(styleBadge, catBadge);

    const titleEl = document.createElement('div');
    titleEl.className = 'asset-title';
    titleEl.textContent = discoveryAssets[row.source_id]?.display_title || row.title;

    const idEl = document.createElement('div');
    idEl.className = 'asset-id';
    idEl.textContent = row.source_id;

    card.append(meta, titleEl, idEl);
    card.onclick = async () => {
      await ensureVersionLoaded(row);
      if (row.discovery?.pair_group_id) {
        for (const peer of currentVisualRows.filter(r => r.discovery?.pair_group_id === row.discovery.pair_group_id)) {
          await ensureVersionLoaded(peer);
        }
      }
      const showcaseId = `papercut:${row.source_id}`;
      if (row.discovery?.pair_group_id) {
        customRowPreview = row;
        animationEpoch = performance.now();
        for (const key of Object.keys(assets)) delete assets[key];
        Object.assign(assets, assetVersions[row.id] || {});
        selected = `asset:${row.source_id}`;
        notes.textContent = `${titleEl.textContent} · ${row.discovery.pair_group_id} · 1:1 对照与叠影比较。`;
        render(0);
      } else if (papercutShowcases.some(s => s.id === showcaseId) && visibleItems().some(s => s.id === showcaseId)) {
        customRowPreview = null;
        select.value = showcaseId;
        await choose();
      } else {
        customRowPreview = row;
        animationEpoch = performance.now();
        for (const key of Object.keys(assets)) delete assets[key];
        Object.assign(assets, assetVersions[row.id] || {});
        selected = `asset:${row.source_id}`;
        notes.textContent = `${titleEl.textContent}（${row.source_id}）· 风格：${styles.join(', ')} · 当前镜头需独立复核。`;
        render(0.8);
      }
      window.scrollTo({top: 0, behavior: 'smooth'});
    };
    galleryGrid.append(card);
  }
}

let pairOverlay = false;

function drawPairComparison(row, t) {
  const members = currentVisualRows.filter(r => r.discovery?.pair_group_id === row.discovery.pair_group_id)
    .sort((a, b) => ({normal: 0, relieved: 1, pathology: 2}[a.discovery?.state_role] ?? 9)
      - ({normal: 0, relieved: 1, pathology: 2}[b.discovery?.state_role] ?? 9));
  const ctx = previewCanvas.getContext('2d');
  ctx.fillStyle = '#fcf7ea'; ctx.fillRect(0, 0, previewCanvas.width, previewCanvas.height);
  ctx.fillStyle = '#183b32'; ctx.font = '24px system-ui'; ctx.textAlign = 'center';
  const draw = (member, x, alpha = 1) => {
    const item = assetVersions[member.id]?.[member.source_id];
    if (!item?.image) return;
    const bounds = item.bounds || [0, 0, item.image.width, item.image.height];
    const [sx, sy, ex, ey] = bounds, sw = ex - sx, sh = ey - sy;
    const scale = Math.min(500 / sw, 550 / sh);
    ctx.globalAlpha = alpha;
    ctx.drawImage(item.image, sx, sy, sw, sh, x - sw * scale / 2, 380 - sh * scale / 2, sw * scale, sh * scale);
    ctx.globalAlpha = 1;
  };
  if (pairOverlay) {
    draw(members[0], 640); draw(members.at(-1), 640, .5 + .25 * Math.sin(t * Math.PI * 2));
    ctx.fillText('叠影对比 · 正常 / 病理', 640, 52);
  } else {
    draw(members[0], 330); draw(members.at(-1), 950);
    ctx.fillText(members[0]?.discovery?.state_role || '对照', 330, 52);
    ctx.fillText(members.at(-1)?.discovery?.state_role || '对照', 950, 52);
  }
}

function drawPuppetRig(row, t) {
  const version = assetVersions[row.id] || {}, rig = version.__rig;
  const atlas = version[row.source_id + ':' + row.source_id + '_atlas'];
  if (!rig || !atlas?.image) return false;
  const ctx = previewCanvas.getContext('2d');
  ctx.fillStyle = '#fcf7ea'; ctx.fillRect(0, 0, previewCanvas.width, previewCanvas.height);
  const scale = Math.min(previewCanvas.width * .42 / rig.logicalWidth, previewCanvas.height * .70 / rig.logicalHeight);
  const [ox, oy] = rig.origin, joints = rig.joints, cx = previewCanvas.width / 2, cy = previewCanvas.height * .86;
  const mouth = Math.sin(t * Math.PI * 2) > .25 ? rig.mouthVisemes.midOpen :
    Math.sin(t * Math.PI * 2) > -.2 ? rig.mouthVisemes.softOpen : rig.mouthVisemes.closed;
  const blink = t % 3.7 < .14;
  const drawPart = (name, wx, wy, rotation = 0, factor = 1) => {
    const part = rig.parts[name]; if (!part) return;
    const w = part.w * scale * factor, h = part.h * scale * factor;
    ctx.save(); ctx.translate(wx, wy); ctx.rotate(-rotation - (part.baseRot || 0));
    ctx.drawImage(atlas.image, part.x, part.y, part.w, part.h, -part.pivotX * w, -part.pivotY * h, w, h); ctx.restore();
  };
  const at = (joint, parent, base, parentRotation = 0) => {
    const dx = (joint.x - parent.x) * scale;
    const dy = (joint.y - parent.y) * scale;
    const cosine = Math.cos(parentRotation);
    const sine = Math.sin(parentRotation);
    return [base[0] + dx * cosine - dy * sine, base[1] + dx * sine + dy * cosine];
  };
  const origin = {x: ox, y: oy};
  const lower = at(joints.lowerBody, origin, [cx, cy]);
  drawPart('lower_body', ...lower, joints.lowerBody.restRot || 0, joints.lowerBody.scale || 1);
  const torsoBase = [cx, cy - Math.sin(t * Math.PI * 2) * 3];
  const torso = at(joints.torso, origin, torsoBase);
  const torsoRotation = joints.torso.restRot || 0;
  const far = at(joints.armFarUpper, joints.torso, torso, torsoRotation);
  drawPart(rig.forearmFarVariants?.rest || 'arm_far_arm', ...far, torsoRotation + (joints.armFarUpper.restRot || 0), joints.armFarUpper.scale || 1);
  drawPart('torso', ...torso, torsoRotation, joints.torso.scale || 1);
  const head = at(joints.head, joints.torso, torso, torsoRotation);
  drawPart(blink ? rig.expressions.blink : mouth || rig.expressions.neutral, ...head, joints.head.restRot || 0, joints.head.scale || 1);
  const wave = -.38 * Math.max(0, Math.sin(t * Math.PI * 2));
  const upper = at(joints.armNearUpper, joints.torso, torso, torsoRotation);
  const upperRotation = torsoRotation + (joints.armNearUpper.restRot || 0) + wave;
  drawPart('arm_near_upper', ...upper, upperRotation, joints.armNearUpper.scale || 1);
  const forearm = at(joints.armNearForearm, joints.armNearUpper, upper, upperRotation);
  const forearmRotation = upperRotation + (joints.armNearForearm.restRot || 0) + wave * .45;
  drawPart(rig.forearmNearVariants.rest, ...forearm, forearmRotation, joints.armNearForearm.scale || 1);
  return true;
}

function duration() {
  return recipes[selected]?.recipe.duration || 6;
}

function render(t) {
  if (customRowPreview?.discovery?.pair_group_id) {
    drawPairComparison(customRowPreview, t); slider.value = t; clock.value = t.toFixed(2); return;
  }
  if (customRowPreview && drawPuppetRig(customRowPreview, t)) {
    slider.value = t; clock.value = t.toFixed(2); return;
  }
  scene(selected, t);
  slider.value = t;
  clock.value = t.toFixed(2);
  window.__layout = stage.layout;
  window.__events = stage.events;
}

async function sound() {
  audio?.pause();
  if (!enableSound) return;
  const kit = allItems.find(c => c.id === selected);
  if (!kit) return;
  const soundPart = kit.parts.find(p => ['audio', 'music_score'].includes(byId.get(p.asset_id)?.kind));
  if (!soundPart) return;
  const row = byId.get(soundPart.asset_id);
  const file = row.payload.find(p => /audition\.(wav|flac|m4a|mp3)$/i.test(p.path)) || row.payload.find(p => /\.(wav|flac|m4a|mp3)$/i.test(p.path));
  if (!file) return;
  audio = new Audio(new URL(file.path, root));
  audio.volume = .18;
  await audio.play();
}

async function choose() {
  customRowPreview = null;
  selected = select.value;
  const found = allItems.find(c => c.id === selected);
  if (!found) throw Error('未知或已撤回的预览');
  location.hash = selected;
  for (const key of Object.keys(assets)) delete assets[key];
  for (const part of found.parts) {
    const row = byId.get(part.asset_id);
    if (row) await ensureVersionLoaded(row);
    Object.assign(assets, assetVersions[part.asset_id] || {});
    if (row && assetVersions[row.id]?.__rig) customRowPreview = row;
  }
  animationEpoch = performance.now();
  slider.max = duration();
  playing = false;
  audio?.pause();
  notes.textContent = (found.relationship || found.event_chain || '') + '；样例边界见组合与记录登记。';
  render(0);
}

populateShotOptions();
renderGallery();

styleSelect.onchange = async () => {
  activeStyle = styleSelect.value;
  populateShotOptions();
  renderGallery();
  if (select.value) await choose();
};
categoryFilter.onchange = renderGallery;
systemFilter.onchange = renderGallery;
packFilter.onchange = renderGallery;
if (searchFilter) searchFilter.oninput = renderGallery;
document.querySelector('#pair-mode').onclick = () => {
  pairOverlay = !pairOverlay;
  const button = document.querySelector('#pair-mode');
  button.textContent = pairOverlay ? '左右并排对照' : '叠影闪烁对比';
  button.setAttribute('aria-pressed', String(pairOverlay));
  if (customRowPreview?.discovery?.pair_group_id) render(+slider.value);
};
select.onchange = () => { choose(); };
slider.oninput = () => {
  playing = false; audio?.pause();
  animationEpoch = performance.now() - Number(slider.value) * 1000;
  render(+slider.value);
};
document.querySelector('#play').onclick = () => {
  playing = !playing;
  start = performance.now() - Number(slider.value) * 1000;
  if (playing) sound(); else audio?.pause();
};
document.querySelector('#sound').onclick = () => {
  enableSound = !enableSound;
  document.querySelector('#sound').textContent = '试听声音：' + (enableSound ? '开' : '关');
  if (playing) sound(); else audio?.pause();
};

function loop(now) {
  if (playing) {
    let t = (now - start) / 1000;
    if (t >= duration()) {
      t = duration();
      playing = false;
      audio?.pause();
    }
    render(t);
  } else if (customRowPreview) {
    render((now - animationEpoch) / 1000);
  }
  if (previewVisible && (playing || customRowPreview)) {
    requestAnimationFrame(loop);
  }
}

await choose();
viewportObserver.observe(previewCanvas);

window.__seek = t => { playing = false; audio?.pause(); render(Math.max(0, Math.min(duration(), t))); };
window.__select = async id => {
  const item = allItems.find(c => c.id === id);
  if (item && !visibleItems().some(c => c.id === id)) {
    activeStyle = 'all';
    styleSelect.value = 'all';
    populateShotOptions();
  }
  select.value = id;
  await choose();
};
window.__setStyle = async style => {
  styleSelect.value = style;
  await styleSelect.onchange();
};
window.__ready = true;
window.__samples = assemblyConfig.map(c => c.id);
window.__papercutSamples = papercutShowcases.map(c => c.id);
window.__duration = duration;
