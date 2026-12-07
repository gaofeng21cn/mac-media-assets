// All browser entry points apply the same exact-version withdrawal register.
export const STYLE_OPTIONS = [
  { value: 'all', label: '全部风格' },
  { value: 'papercut_theatre', label: '立体剪纸剧场 (papercut_theatre)' },
  { value: 'paper_collage', label: '手绘水彩拼贴 (paper_collage)' },
];

export const PACK_OPTIONS = [
  { value: 'all', label: '全部分包' },
  { value: 'papercut-core', label: '剪纸核心包' },
  { value: 'papercut', label: '剪纸百科包' },
  { value: 'legacy-collage', label: '老版拼贴归档' },
];

export function matchesPack(row, pack, discoveryAssets = {}) {
  if (!pack || pack === 'all') return true;
  const fields = discoveryAssets?.[row.source_id] ?? row.discovery ?? {};
  const styles = assetStyles(row, discoveryAssets);
  if (pack === 'papercut') return styles.includes('papercut_theatre');
  return fields.pack_tier === pack;
}

export function matchesSystem(row, system, discoveryAssets = {}) {
  if (!system || system === 'all') return true;
  const fields = discoveryAssets?.[row.source_id] ?? row.discovery ?? {};
  return (fields.medical_systems ?? []).includes(system);
}

export function assetStyles(row, discoveryAssets = {}) {
  const curated = discoveryAssets?.[row.source_id]?.style ?? row.discovery?.style;
  const list = Array.isArray(curated) ? curated : curated ? [curated] : [];
  if (list.length) return list;
  return ['audio', 'music_score'].includes(row.kind) ? ['shared_audio'] : ['paper_collage'];
}

export function matchesStyle(row, style, discoveryAssets = {}) {
  if (!style || style === 'all') return true;
  return assetStyles(row, discoveryAssets).includes(style);
}

export function filterRowsByStyle(rows, style, discoveryAssets = {}) {
  return rows.filter(row => matchesStyle(row, style, discoveryAssets));
}

export function effectiveRows(rows, curation) {
  return rows.map(row => {
    const decision = curation.assets[row.id] || row.curation;
    const boundary = { ...row.review_boundary, ...decision?.review_boundary };
    if (row.delivery?.encoding_review === 'pending') {
      boundary.encoding = 'pending';
      for (const field of ['static', 'motion', 'listening']) {
        if (boundary[field] && boundary[field] !== 'not_applicable') boundary[field] = 'pending';
      }
    }
    return { ...row, curation: decision, review_boundary: boundary };
  });
}

export function available(row) {
  return !['superseded', 'needs_rebuild'].includes(row.curation?.status)
    && row.review_boundary?.admission !== 'reference_only';
}

export async function loadCatalog(root) {
  const [catalog, curation] = await Promise.all([
    fetch(new URL('catalog/assets.jsonl', root)),
    fetch(new URL('collections/curation.json', root)),
  ]);
  if (!catalog.ok || !curation.ok) throw new Error('素材登记不可读取');
  const decisions = await curation.json();
  if (
    !decisions
    || typeof decisions.assets !== 'object'
    || !decisions.assets
    || Array.isArray(decisions.assets)
    || Object.values(decisions.assets).some(
      d => !d || typeof d !== 'object' || Array.isArray(d)
        || (d.review_boundary && (typeof d.review_boundary !== 'object' || Array.isArray(d.review_boundary))),
    )
  ) {
    throw new Error('策展登记无效');
  }
  return effectiveRows((await catalog.text()).trim().split('\n').filter(Boolean).map(JSON.parse), decisions);
}
