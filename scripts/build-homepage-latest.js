#!/usr/bin/env node

const fs = require('fs');
const path = require('path');
const { createHash } = require('node:crypto');

const ROOT = path.join(__dirname, '..');
const SLIDES_DIR = path.join(ROOT, 'presentations', 'day_slides');
const NEWS_DIR = path.join(ROOT, 'news');
const LATEST_JSON = path.join(NEWS_DIR, 'latest.json');
const INDEX_HTML = path.join(ROOT, 'index.html');
const ARCHIVE_INDEX_JSON = path.join(ROOT, 'public-pages', 'news', 'archive_index.json');
const DAY_SLIDES_LIST_JSON = path.join(ROOT, 'presentations', 'day_slides', 'list.json');
const DAY_SLIDES_META_JSON = path.join(ROOT, 'presentations', 'day_slides', 'meta_index.json');
const AUTO_DAILY_JSON = path.join(ROOT, 'public-pages', 'api', 'auto_daily_report', 'latest.json');
const DAILY_LATEST_JSON = path.join(ROOT, 'public-pages', 'news', 'daily_latest.json'); // legacy fallback only

const WEEKDAY_JP = ['日', '月', '火', '水', '木', '金', '土'];
const EDITION_LABELS = new Map([['basic', '基本版'], ['extended', '拡張版']]);

// Source reviewed on 2026-10-18: this article covers an outdoor event, not AI.
// Exclude only this URL from homepage promotion; retain the source archives.
const HOMEPAGE_NEWS_EXCLUSIONS = new Set([
  'https://gigazine.net/news/20261017-sauna-camp-machiasobi31',
]);

function isHomepageNews(item) {
  try {
    const url = new URL(item && (item.url || sourceUrl(item)));
    return !HOMEPAGE_NEWS_EXCLUSIONS.has(url.origin + url.pathname.replace(/\/+$/, ''));
  } catch (_) {
    return true;
  }
}

// Apply the same identity, source and eligibility checks to the featured
// stories in the HTML and the reviewed sections in the news feed.
const INDIRECT_REVIEWS = new Set(['ai_index_excerpt_review', 'ai_related_coverage_review']);
function storyKeys(item) {
  if (!item || typeof item.title !== 'string' || !item.title.trim()) return [];
  const editorial = item.editorial;
  if (editorial != null && (editorial.eligible !== true || !['new', 'followup', 'unknown'].includes(editorial.status) ||
      (editorial.status === 'followup' && !editorial.delta) || editorial.issues?.length)) return [];
  const source = item.source || (item.sources && item.sources[0]) || {};
  if (item.feed_kind === 'trend' || /^(github|hugging\s*face)\s+trending$/i.test(source.name || source) ||
      ['fallback', 'unverified'].includes(item.processing_status) || item.integrity_status === 'pending_fact_check' ||
      item.copy_check?.issues?.length || item.copy_check?.sponsored || item.reviewed_summary?.promotion_hold ||
      INDIRECT_REVIEWS.has(item.copy_check?.scope) ||
      INDIRECT_REVIEWS.has(item.reviewed_summary?.review_method) || (!editorial && item.integrity_warning)) return [];
  function sourceKey(value) {
    if (typeof value !== 'string' || !/^https?:\/\//i.test(value) || /[\x00-\x20\x7f\\<>"`]/.test(value)) return '';
    try {
      const url = new URL(value);
      if (url.username || url.password) return '';
      url.hash = '';
      url.hostname = url.hostname.replace(/^www\./, '');
      url.pathname = url.pathname.replace(/\/+$/, '');
      for (const key of [...url.searchParams.keys()]) {
        if (/^(utm_.+|fbclid|gclid|mc_cid|mc_eid|ref|referrer|ref_src|igshid|spm|from|_hsenc|_hsmi)$/i.test(key)) url.searchParams.delete(key);
      }
      url.searchParams.sort();
      return url.href;
    } catch (_) { return ''; }
  }
  const main = sourceKey(item.url || source.url);
  if (!main) return [];
  const title = item.title.normalize('NFKC').toLowerCase().replace(/[\s、。「」『』“”"'，,]+/g, '');
  const keys = [main, 'title:' + title];
  if (editorial && editorial.story_id) keys.push('story:' + editorial.story_id);
  if (editorial && Array.isArray(editorial.related_sources)) {
    for (const row of editorial.related_sources) {
      const key = sourceKey(row && row.url);
      if (key) keys.push(key);
    }
  }
  return keys;
}

function reserveStory(item, used) {
  if (!isHomepageNews(item)) return false;
  const keys = storyKeys(item);
  if (!keys.length || keys.some(key => used.has(key))) return false;
  keys.forEach(key => used.add(key));
  return true;
}

const NAMED_ENTITIES = {
  amp: '&', lt: '<', gt: '>', quot: '"', apos: "'",
  nbsp: ' ', mdash: '—', ndash: '–',
  hellip: '…', lsquo: '‘', rsquo: '’',
  ldquo: '“', rdquo: '”', middot: '·',
  copy: '©', reg: '®', trade: '™',
};

function decodeEntities(value) {
  return String(value || '')
    .replace(/&#x([0-9a-fA-F]+);/g, (_, hex) => String.fromCodePoint(parseInt(hex, 16)))
    .replace(/&#(\d+);/g, (_, dec) => String.fromCodePoint(parseInt(dec, 10)))
    .replace(/&([a-zA-Z]+);/g, (m, name) => NAMED_ENTITIES[name] !== undefined ? NAMED_ENTITIES[name] : m);
}

function newestSlide() {
  if (!fs.existsSync(SLIDES_DIR)) return null;
  const slides = fs.readdirSync(SLIDES_DIR)
    .map((name) => {
      const match = name.match(/^day_slide_(\d{4})_(\d{2})_(\d{2})\.html$/);
      if (!match) return null;
      return {
        name,
        date: `${match[1]}-${match[2]}-${match[3]}`,
        filePath: path.join(SLIDES_DIR, name),
      };
    })
    .filter(Boolean)
    .sort((a, b) => b.date.localeCompare(a.date));

  return slides[0] || null;
}

function extractTitle(html, date) {
  const titleMatch = html.match(/<title>([\s\S]*?)<\/title>/i);
  const raw = titleMatch ? titleMatch[1].trim() : `AI Daily Briefing ${date}`;
  return decodeEntities(raw)
    .replace(/(?:\s*(?:[|｜]\s*)?\d{4}[-.]\d{2}[-.]\d{2})?\s*[｜|·]\s*(?:VisionHub|AI Intelligence Hub)(?:\s*(?:[|｜]\s*)?\d{4}[-.]\d{2}[-.]\d{2})?\s*$/i, '')
    .replace(/\s*\|\s*\d{4}-\d{2}-\d{2}\s*·\s*AI Daily Briefing\s*$/i, '')
    .replace(/\s*[-|]\s*AI Daily Briefing\s*$/i, '')
    .replace(/\s*\|\s*Day Slide\s*\d{4}-\d{2}-\d{2}\s*$/i, '')
    .replace(/\s*\|\s*\d{4}-\d{2}-\d{2}\s*$/i, '')
    .trim() || `AI Daily Briefing ${date}`;
}

function extractHeroTwist(html, fallbackTitle) {
  const h1Match = html.match(/<h1[^>]*>([\s\S]*?)<\/h1>/i);
  if (!h1Match) return fallbackTitle;
  const heading = h1Match[1].replace(/<span\b[^>]*class=["'][^"']*hero-subtitle[^"']*["'][^>]*>[\s\S]*?<\/span>/gi, '');
  const text = decodeEntities(heading.replace(/<br\s*\/?>/gi, ' ').replace(/<[^>]+>/g, ''))
    .replace(/\s*[｜|]\s*(?:VisionHub|AI Intelligence Hub)\s*$/i, '')
    .replace(/\s*(?:[｜|]\s*)?\d{4}-\d{2}-\d{2}\s*$/, '')
    .replace(/\s+/g, ' ')
    .trim();
  return text || fallbackTitle;
}

function extractHeroWhy(html, title) {
  const metaMatch = html.match(/<meta\s+name=["']description["']\s+content=["']([^"']+)["']/i);
  if (metaMatch) return decodeEntities(metaMatch[1]).replace(/\s+/g, ' ').trim();
  return extractSummary(html, title);
}

function extractSummary(html, title) {
  const classMatch = html.match(/<p[^>]*class=["'][^"']*(?:hero-sub|hero-kicker|sec-lede)[^"']*["'][^>]*>([\s\S]*?)<\/p>/i);
  if (classMatch) {
    return decodeEntities(classMatch[1].replace(/<[^>]+>/g, ' '))
      .replace(/\s+/g, ' ')
      .trim();
  }

  const metaMatch = html.match(/<meta\s+name=["']description["']\s+content=["']([^"']+)["']/i);
  if (metaMatch) return decodeEntities(metaMatch[1]).trim();

  const paragraphMatch = html.match(/<p[^>]*>([\s\S]*?)<\/p>/i);
  if (paragraphMatch) {
    return decodeEntities(paragraphMatch[1].replace(/<[^>]+>/g, ' '))
      .replace(/\s+/g, ' ')
      .trim();
  }

  return `${title} の要点を1枚のスライドで整理しました。`;
}

function todayJstIso(now = Date.now()) {
  // Calendar date in Asia/Tokyo: shift the instant by +9h and read the UTC date.
  return new Date(now + 9 * 60 * 60 * 1000).toISOString().slice(0, 10);
}

function heroTodayLabel(slideDate) {
  // "今日の" only when the newest slide is dated today (JST); a delayed daily
  // publication must not advertise yesterday's slide as today's.
  return slideDate === todayJstIso() ? '今日のスライドを読む' : '最新のスライドを読む';
}

// Use the actual news generation instant; a slide calendar date is not a clock.
function dailyGenerationTime(editionDate, slideDate) {
  const daily = readJson(path.join(ROOT, 'daily-news', 'data.json'), {});
  const stamp = daily && daily.generated_iso;
  const instant = typeof stamp === 'string' ? Date.parse(stamp) : NaN;
  if (daily.date === editionDate && typeof stamp === 'string' &&
      /^\d{4}-\d{2}-\d{2}T.*(?:Z|[+-]\d{2}:\d{2})$/.test(stamp) &&
      Number.isFinite(instant) &&
      new Date(instant + 9 * 3600000).toISOString().slice(0, 10) === editionDate) {
    return stamp;
  }
  // A calendar date is known; an unqualified clock is not an instant.
  return editionDate || slideDate;
}

function readJson(filePath, fallback = null) {
  if (!fs.existsSync(filePath)) return fallback;
  try {
    return JSON.parse(fs.readFileSync(filePath, 'utf8'));
  } catch (err) {
    throw new Error(`Invalid JSON in ${path.relative(ROOT, filePath)}: ${err.message}`);
  }
}

// Notes, digests and deadlines are supplementary. A broken file must not stop
// the day's headlines, so its own link falls back instead.
function supplementary(render, fallback = '') {
  try {
    return render();
  } catch (error) {
    console.warn('[build-homepage-latest] skipped: ' + error.message);
    return fallback;
  }
}
const publicJson = (...segments) => readJson(path.join(ROOT, ...segments), {});

// Explicit editorial copy is reusable by report and homepage regeneration.
// Unknown URLs remain untouched; this is not an automatic translation service.
function normalizedArticleUrl(value) {
  if (typeof value !== 'string') return null;
  value = value.trim();
  if (!value || /[\x00-\x20\x7f\\]/.test(value)) return null;
  const parts = /^(https?):\/\/([^/?#]+)([^?#]*)(?:\?([^#]*))?(?:#(.*))?$/i.exec(value);
  if (!parts || parts[2].includes('@')) return null;
  try { new URL(value); } catch (_) { return null; } // Validate hostname/port only.
  // Keep explicit ports and dot segments distinct, as Python urlsplit does.
  return parts[1].toLowerCase() + '://' + parts[2].toLowerCase() + parts[3].replace(/\/$/, '') +
    (parts[4] ? '?' + parts[4] : '') + (parts[5] ? '#' + parts[5] : '');
}
let reviewedSummaries;
function loadReviewedSummaries() {
  if (reviewedSummaries) return reviewedSummaries;
  const file = path.join(ROOT, 'config', 'reviewed_news_summaries.json');
  if (!fs.existsSync(file)) return (reviewedSummaries = new Map());
  const fail = message => { throw new Error('reviewed summaries: ' + message); };
  let registry;
  try { registry = JSON.parse(fs.readFileSync(file, 'utf8')); }
  catch (_) { fail('invalid JSON registry'); }
  if (!registry || registry.version !== 1 || !registry.articles || Array.isArray(registry.articles) || typeof registry.articles !== 'object') fail('unsupported registry schema');
  const records = new Map();
  const validDate = value => typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value) &&
    Number.isFinite(Date.parse(value)) && new Date(value).toISOString().slice(0, 10) === value;
  for (const [key, copy] of Object.entries(registry.articles)) {
    const url = normalizedArticleUrl(key);
    if (!url || records.has(url)) fail('unsafe or duplicate source URL');
    if (!copy || !['title', 'tldr', 'summary', 'impact', 'source_url', 'source_date', 'reviewed_at', 'review_method', 'publisher']
      .every(field => typeof copy[field] === 'string' && copy[field].trim())) fail('nonempty copy and source metadata required');
    if (normalizedArticleUrl(copy.source_url) !== url) fail('source URL must match its registry key');
    if (!validDate(copy.source_date) || !validDate(copy.reviewed_at) || copy.reviewed_at < copy.source_date) fail('valid source/review dates required');
    records.set(url, copy);
  }
  return (reviewedSummaries = records);
}
function reviewedSummary(item) {
  const registry = loadReviewedSummaries();
  // The producer already checked and selected editorial copy as one unit.
  if (!item || item.claim_evidence != null || item.editorial != null || item.integrity_status === 'pending_fact_check') return item;
  const copy = registry.get(normalizedArticleUrl(item.url || (item.source && item.source.url)));
  if (!copy) return item;
  const digest = item.copy_check?.source_hash;
  if (digest && ![copy.source_hash, ...(Array.isArray(copy.source_hashes) ? copy.source_hashes : [])].includes(digest)) return item;
  return { ...item, title: copy.title, tldr: copy.tldr, summary: copy.summary, impact: copy.impact,
    reviewed_summary: { source_url: copy.source_url, source_date: copy.source_date,
      reviewed_at: copy.reviewed_at, review_method: copy.review_method,
      ...(copy.promotion_hold ? { promotion_hold: copy.promotion_hold } : {}) } };
}

function escapeHtml(value) {
  return String(value == null ? '' : value).replace(/[&<>"']/g, (c) => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  }[c]));
}

function dateLabel(date) {
  // Use UTC noon for the calendar date so weekday is stable on UTC CI runners.
  // (JST midnight is still the previous UTC day, so getDay() on a UTC host was off-by-one.)
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(date || '');
  if (!m) return `${date} · -`;
  const d = new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]), 12, 0, 0));
  const dow = WEEKDAY_JP[d.getUTCDay()] || '-';
  return `${date} · ${dow}`;
}

function jstTimeFromIso(iso) {
  if (typeof iso === 'string' && /(?:Z|[+-]\d{2}:\d{2})$/.test(iso)) {
    const instant = Date.parse(iso);
    if (!Number.isFinite(instant)) return '';
    return new Date(instant + 9 * 3600000).toISOString().slice(0, 16).replace('T', ' ') + ' JST';
  }
  const m = /^(\d{4}-\d{2}-\d{2})T(\d{2}):(\d{2})/.exec(iso || '');
  if (!m) return '';
  return `${m[1]} ${m[2]}:${m[3]} JST`;
}

function statCount(n) {
  if (!Number.isFinite(n)) return '0+';
  if (n >= 1000) {
    const v = n / 1000;
    return `${v >= 10 ? Math.floor(v) : v.toFixed(1).replace(/\.0$/, '')}k+`;
  }
  return `${n}+`;
}

function sourceFromItem(item) {
  if (item && item.source) return item.source;
  if (item && Array.isArray(item.sources) && item.sources[0]) return item.sources[0];
  return {};
}

function sourceUrl(item, fallback = '#') {
  const src = sourceFromItem(item);
  return item.url || src.url || fallback;
}

function replaceFirst(html, pattern, replacement, label) {
  if (!pattern.test(html)) {
    throw new Error(`Failed to update ${label} in index.html`);
  }
  return html.replace(pattern, replacement);
}

function replaceHrefById(html, id, href, label, required = true) {
  const idPattern = id.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const openingTag = new RegExp(`<a\\b(?=[^>]*\\bid=["']${idPattern}["'])[^>]*>`, 'i');
  const match = html.match(openingTag);
  if (!match) {
    if (required) throw new Error(`Failed to update ${label} in index.html`);
    return html;
  }
  const hrefPattern = /\bhref=(['"])[^'"]*\1/i;
  if (!hrefPattern.test(match[0])) {
    if (required) throw new Error(`Missing href for ${label} in index.html`);
    return html;
  }
  const updated = match[0].replace(hrefPattern, `href="${escapeHtml(href)}"`);
  return html.replace(match[0], updated);
}

function replaceElementText(html, id, text, label, required = false) {
  const idPattern = id.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const elementPattern = new RegExp(
    `(<([a-z][a-z0-9]*)\\b[^>]*\\bid=["']${idPattern}["'][^>]*>)[\\s\\S]*?(</\\2>)`,
    'i'
  );
  if (!elementPattern.test(html)) {
    if (required) throw new Error(`Failed to update ${label} in index.html`);
    return html;
  }
  return html.replace(elementPattern, (_, opening, _tag, closing) => (
    `${opening}${escapeHtml(text)}${closing}`
  ));
}

function replaceAnchorLabel(html, id, label) {
  const anchorPattern = new RegExp(
    `(<a\\b(?=[^>]*\\bid=["']${id}["'])[^>]*>)([\\s\\S]*?)(</a>)`, 'i'
  );
  return html.replace(anchorPattern, (_, opening, body, closing) => {
    const markers = (body.match(/<!--[\s\S]*?-->/g) || []).join('');
    return `${opening}${markers}${escapeHtml(label)}${closing}`;
  });
}

function replaceWeekGridWithEmptyState(html) {
  const marker = /(<!-- fallback:this-week -->)[\s\S]*?(<!-- fallback:end -->)/i;
  if (!marker.test(html)) return html;
  return html.replace(
    marker,
    '$1<div id="weekGrid" class="week-grid"><div class="week-card is-empty">' +
      '<span class="week-day">公開スライドなし</span>' +
      '<div class="week-title">公開スライドはまだありません</div>' +
      '<span class="week-go">スライド一覧で確認</span></div></div>$2'
  );
}

function preserveHomepageWithoutSlides() {
  if (!fs.existsSync(INDEX_HTML)) return;
  let html = fs.readFileSync(INDEX_HTML, 'utf8');
  const listUrl = 'presentations/day_slides_index.html';
  html = replaceHrefById(html, 'latestSlideHeroBtn', listUrl, 'header slide index', false);
  html = replaceHrefById(html, 'heroSlideBtn', listUrl, 'slide index CTA', false);
  html = replaceHrefById(html, 'todaySlideCard', listUrl, 'legacy slide card', false);
  html = replaceHrefById(html, 'sitrepLink', listUrl, 'sitrep slide index', false);
  html = replaceHrefById(html, 'heroTodayBtn', listUrl, 'hero today CTA', false);
  html = html.replace(
    /(\bhref=["'])presentations\/day_slides\/day_slide_\d{4}_\d{2}_\d{2}\.html(["'])/gi,
    `$1${listUrl}$2`
  );
  if (!html.includes('data-slides-unavailable="true"')) {
    html = html.replace('<html ', '<html data-slides-unavailable="true" ');
  }
  html = replaceAnchorLabel(html, 'latestSlideHeroBtn', 'スライド一覧');
  html = replaceAnchorLabel(html, 'heroSlideBtn', 'スライド一覧');
  html = replaceElementText(html, 'heroTodayLabel', '今日のスライドはありません', 'hero today label', false);
  html = replaceWeekGridWithEmptyState(html);
  html = replaceElementText(html, 'heroDate', '公開スライドなし');
  html = replaceElementText(html, 'todaySlideDate', '公開スライドなし');
  html = replaceElementText(html, 'heroTwist', '公開スライドはまだありません');
  html = replaceElementText(
    html,
    'heroWhy',
    '日次スライドが公開されると、ここに見出しと要点を表示します。'
  );
  fs.writeFileSync(INDEX_HTML, html, 'utf8');
  console.warn('[build-homepage-latest] no slide fallback written to index.html');
}

function weekFallback(slide, metadata) {
  const anchor = Date.parse(`${slide.date}T12:00:00Z`);
  const months = ['JAN', 'FEB', 'MAR', 'APR', 'MAY', 'JUN', 'JUL', 'AUG', 'SEP', 'OCT', 'NOV', 'DEC'];
  const titles = new Map((Array.isArray(metadata && metadata.issues) ? metadata.issues : [])
    .filter(issue => issue && typeof issue.title === 'string').map(issue => [issue.date, issue.title]));
  const cards = [];
  for (let offset = 0; offset < 7; offset++) {
    const day = new Date(anchor - offset * 86400000);
    const stamp = day.toISOString().slice(0, 10);
    const filename = `day_slide_${stamp.replace(/-/g, '_')}.html`;
    const file = path.join(SLIDES_DIR, filename);
    const exists = fs.existsSync(file) && fs.statSync(file).isFile();
    const title = exists ? (offset > 0 && titles.get(stamp)) || extractTitle(fs.readFileSync(file, 'utf8'), stamp) : '';
    const latest = offset === 0 && exists;
    const tag = exists ? 'a' : 'div';
    const href = exists ? ` href="presentations/day_slides/${filename}"` : '';
    const classes = 'week-card' + (latest ? ' is-today' : '') + (exists ? '' : ' is-empty');
    cards.push(`          <${tag} class="${classes}"${href}>` +
      (latest ? '<span class="today-flag">LATEST</span>' : '') +
      `<span class="week-day">${months[day.getUTCMonth()]} · ${WEEKDAY_JP[day.getUTCDay()]}曜</span>` +
      `<div class="week-date">${String(day.getUTCDate()).padStart(2, '0')}</div>` +
      `<div class="week-title">${escapeHtml(title)}</div>` +
      `<span class="week-go">${exists ? 'スライドを読む →' : '更新なし'}</span></${tag}>`);
  }
  return `\n        <div id="weekGrid" class="week-grid">\n${cards.join('\n')}\n        </div>\n        `;
}

function updateHomepage(data, slide, slideUrl) {
  if (!fs.existsSync(INDEX_HTML)) {
    console.warn(`[build-homepage-latest] index.html not found at ${INDEX_HTML}`);
    return;
  }

  const archiveEntries = readJson(ARCHIVE_INDEX_JSON, []);
  // Slide count must come from day_slides list/meta — archive_index length is news-days.
  const slideList = readJson(DAY_SLIDES_LIST_JSON, []);
  const slideMeta = readJson(DAY_SLIDES_META_JSON, {});
  const totalSlides = Array.isArray(slideList) && slideList.length
    ? slideList.length
    : (Number.isFinite(Number(slideMeta && slideMeta.generated_from))
        ? Number(slideMeta.generated_from)
        : 0);
  // archiveEntries.length is news-days (not slides); used only for item totals below.
  const totalItems = Array.isArray(archiveEntries)
    ? archiveEntries.reduce((sum, entry) => sum + (Number(entry.count) || 0), 0)
    : 0;
  const generatedAt = jstTimeFromIso(data.generated_at);
  const slideDate = slide.date;
  const fallbackDate = data.news_date || slideDate;
  const updateTime = generatedAt ? generatedAt.replace(/^\d{4}-\d{2}-\d{2}\s+/, '').replace(' JST', '') : '未記録';
  const slideHtml = fs.readFileSync(slide.filePath, 'utf8');
  const heroTitle = extractTitle(slideHtml, slideDate);
  const heroTwist = extractHeroTwist(slideHtml, heroTitle);
  const heroWhy = extractHeroWhy(slideHtml, heroTitle);
  let html = fs.readFileSync(INDEX_HTML, 'utf8');

  html = html.replace(/<meta http-equiv="Content-Security-Policy"[\s\S]*?\/>\n\s*/i, '');
  html = replaceFirst(
    html,
    /(<meta name="referrer" content="strict-origin-when-cross-origin" \/>\n)/,
    `$1  <meta http-equiv="Content-Security-Policy" content="default-src 'self'; base-uri 'self'; object-src 'none'; img-src 'self' data: https:; font-src https://fonts.gstatic.com; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; script-src 'self' 'unsafe-inline' https://www.googletagmanager.com; connect-src 'self' https://www.google-analytics.com https://*.google-analytics.com; form-action 'self'; upgrade-insecure-requests" />\n`,
    'CSP meta'
  );

  html = replaceHrefById(html, 'latestSlideHeroBtn', slideUrl, 'header latest slide CTA', false);
  html = replaceFirst(
    html,
    /<span id="heroDate"[^>]*>[\s\S]*?<\/span>/,
    `<span id="heroDate">${escapeHtml(dateLabel(slideDate))}</span>`,
    'hero date'
  );
  html = html.replace(
    /if \(el\) el\.textContent = y \+ '-' \+ m \+ '-' \+ d \+ ' .*? \+ w;/,
    "if (el && !el.textContent.trim()) el.textContent = y + '-' + m + '-' + d + ' · ' + w;"
  );
  const wasEmpty = html.includes('data-slides-unavailable="true"');
  html = html.replace(/ data-slides-unavailable="true"/g, '');
  if (wasEmpty) {
    html = replaceAnchorLabel(html, 'latestSlideHeroBtn', '最新スライド →');
    html = replaceAnchorLabel(html, 'heroSlideBtn', '最新スライドを読む →');
  }
  html = replaceFirst(html, /(<!-- fallback:this-week -->)[\s\S]*?(<!-- fallback:end -->)/i,
    (_match, start, end) => start + weekFallback(slide, slideMeta) + end, 'weekly slide fallback');
  html = replaceHrefById(html, 'heroSlideBtn', slideUrl, 'hero slide button');
  // todaySlideCard was the old wrapper ID. Keep compatibility while allowing
  // the new trends card to own the slide link directly.
  html = replaceHrefById(html, 'todaySlideCard', slideUrl, 'today slide card', false);
  html = replaceElementText(html, 'todaySlideDate', slideDate, 'today slide date', false);
  html = replaceHrefById(html, 'sitrepLink', slideUrl, 'sitrep link', false);
  html = replaceElementText(html, 'sitrepUpdate', heroTwist, 'slide topic', false);
  html = replaceElementText(html, 'sitrepDesk', heroWhy, 'slide summary', false);
  html = replaceElementText(html, 'sitrepAction', '出典と確認条件をスライドで確認。', 'slide reading guide', false);
  html = replaceHrefById(html, 'heroTodayBtn', slideUrl, 'hero today CTA', false);
  html = replaceElementText(html, 'heroTodayLabel', heroTodayLabel(slideDate), 'hero today label', false);
  html = replaceElementText(html, 'heroTwist', heroTwist, 'hero twist', false);
  html = replaceElementText(html, 'heroWhy', heroWhy, 'hero explanation', false);

  // The runtime only replaces this clock with news/latest.json from the same
  // or a newer edition, so the built edition travels with the clock.
  const editionAttr = EDITION_LABELS.has(data.dailyReportEdition) ? ` data-news-edition="${data.dailyReportEdition}"` : '';
  html = replaceFirst(
    html,
    /<span\b[^>]*\bid="heroUpdatedAt"[^>]*>/,
    `<span data-news-date="${escapeHtml(data.news_date || '')}"${editionAttr} id="heroUpdatedAt">`,
    'news clock edition'
  );

  html = replaceFirst(
    html,
    /<em id="statSlides">[\s\S]*?<\/em>/,
    `<em id="statSlides">${escapeHtml(statCount(totalSlides))}</em>`,
    'slide stats'
  );
  html = replaceFirst(
    html,
    /<em id="statItems">[\s\S]*?<\/em>/,
    `<em id="statItems">${escapeHtml(statCount(totalItems))}</em>`,
    'item stats'
  );
  html = replaceFirst(
    html,
    /<div class="archive-stat"><span class="archive-stat-num"><em(?: id="statUpdated")?>[\s\S]*?<\/em><\/span><span class="archive-stat-label">(?:Daily Update|Latest Update|最終更新|ニュース生成時刻) \(JST\)<\/span><\/div>/,
    `<div class="archive-stat"><span class="archive-stat-num"><em id="statUpdated">${escapeHtml(updateTime)}</em></span><span class="archive-stat-label">ニュース生成時刻 (JST)</span></div>`,
    'update time stats'
  );
  html = replaceFirst(
    html,
    /<span id="footerUpdated">[\s\S]*?<\/span>/,
    `<span id="footerUpdated">UPDATED ${escapeHtml(fallbackDate)}</span>`,
    'footer updated date'
  );

  fs.writeFileSync(INDEX_HTML, html, 'utf8');
  console.log(`Updated ${path.relative(ROOT, INDEX_HTML)} static fallbacks for ${slide.name}`);
}

// Map auto_daily_report categories (and synthetic ones for funding/github/models)
// to the 7 buckets the homepage HTML knows how to render.
const CATEGORY_MAP = {
  'AI Technology': 'tech',
  'AI Model':      'tech',
  'Research':      'research',
  'Product':       'tools',
  'Hardware':      'tech',
  'Business':      'business',
  'Company':       'company',
  'Policy':        'company',
  'Industry':      'business',
  'Security':      'tech',
  'Analysis':      'posts',
};

const SOURCE_NAME_MAP = {
  hn: 'Hacker News',
  arxiv: 'arXiv',
  github: 'GitHub',
  rss: 'RSS',
  jp: '国内ニュース',
};

function prettySource(raw) {
  if (!raw) return 'source';
  const key = String(raw).toLowerCase();
  return SOURCE_NAME_MAP[key] || raw;
}

function inferSourceFromUrl(url) {
  if (!url) return null;
  if (url.includes('huggingface.co')) return 'Hugging Face';
  if (url.includes('github.com')) return 'GitHub';
  if (url.includes('arxiv.org')) return 'arXiv';
  if (url.includes('news.ycombinator.com')) return 'Hacker News';
  return null;
}

function normalizeSource(item, fallbackName) {
  const url = item.url || '';
  const inferred = inferSourceFromUrl(url);
  const name = item.source || inferred || fallbackName || (normalizedArticleUrl(url) && new URL(url).hostname);
  return {
    name: prettySource(name),
    url: url || '#',
  };
}

function starsForScore(score, importance) {
  // Numeric score from auto_daily_report (0-100). Falls back to importance string.
  if (typeof score === 'number' && Number.isFinite(score)) {
    if (score >= 80) return 5;
    if (score >= 65) return 4;
    if (score >= 45) return 3;
    return 2;
  }
  if (importance === 'high') return 4;
  if (importance === 'medium') return 3;
  return 2;
}

function blurbFor(item) {
  const raw = item.editorial ? (item.summary || item.tldr) : (item.tldr || item.summary);
  return String(raw || '').replace(/\s+/g, ' ').trim();
}

// Preserve optional, reviewed records from the existing report. This consumer
// neither assigns a verification state nor updates its dates or fingerprints.
function claimEvidenceFor(item, reportDate) {
  const bundle = item.claim_evidence;
  if (!bundle || !Array.isArray(bundle.claims) || !bundle.claims.length) return {};
  const firstId = bundle.claims[0].id;
  const evidenceUrl = /^\d{4}-\d{2}-\d{2}$/.test(reportDate || '') && /^[A-Za-z][A-Za-z0-9_-]{0,99}$/.test(firstId || '')
    ? `presentations/daily_reports/auto_daily_report_${reportDate.replace(/-/g, '_')}.html#evidence-${firstId}`
    : null;
  return { claim_evidence: bundle, ...(evidenceUrl ? { evidence_url: evidenceUrl } : {}) };
}

function pushItem(sections, bucket, record, perBucketLimit = 6) {
  if (!sections[bucket]) sections[bucket] = [];
  if (sections[bucket].length >= perBucketLimit) return;
  sections[bucket].push(record);
}

// data.date is "today's report date" — far more reliable than per-article timestamps.
// soft warn at 3 days, fail-close at 14 days to avoid showing visibly stale homepage.
const MAX_DATA_AGE_DAYS_SOFT = 3;
const MAX_DATA_AGE_DAYS_HARD = 14;

function dataAgeDays(dateStr) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(dateStr || '')) return Infinity;
  const t = Date.parse(`${dateStr}T00:00:00Z`);
  if (!Number.isFinite(t) || new Date(t).toISOString().slice(0, 10) !== dateStr) return Infinity;
  const days = (Date.parse(todayJstIso()) - t) / 86400000;
  return days < 0 ? Infinity : days;
}

function buildSectionsFromAutoDaily() {
  if (!fs.existsSync(AUTO_DAILY_JSON)) {
    console.warn(`[build-homepage-latest] auto_daily_report/latest.json not found at ${AUTO_DAILY_JSON}`);
    return { sections: {}, dailyDate: null };
  }

  let data;
  try {
    data = JSON.parse(fs.readFileSync(AUTO_DAILY_JSON, 'utf8'));
  } catch (err) {
    console.error(`[build-homepage-latest] failed to parse auto_daily_report/latest.json: ${err.message}`);
    return { sections: {}, dailyDate: null };
  }

  const reportDate = typeof data.date === 'string' ? data.date.slice(0, 10) : null;
  const ageDays = dataAgeDays(reportDate);
  if (ageDays > MAX_DATA_AGE_DAYS_HARD) {
    console.error(`[build-homepage-latest] auto_daily_report is ${ageDays} days old (>${MAX_DATA_AGE_DAYS_HARD}). Failing closed with empty sections.`);
    return { sections: {}, dailyDate: reportDate };
  }
  if (ageDays > MAX_DATA_AGE_DAYS_SOFT) {
    console.warn(`[build-homepage-latest] auto_daily_report is ${ageDays} days old (>${MAX_DATA_AGE_DAYS_SOFT}). Using anyway, but upstream pipeline may be stalled.`);
  }

  const sections = {};

  const { headlines, curated } = orderedHeadlines(data);
  const used = new Set();
  for (const [order, h] of headlines.entries()) {
    if (curated && (!h.editorial || !reserveStory(h, used))) continue;
    const bucket = CATEGORY_MAP[h.category] || 'tech';
    pushItem(sections, bucket, {
      title: h.title || 'Untitled',
      blurb: blurbFor(h),
      category: bucket,
      date: reportDate || '',
      stars: h.score_status === 'unscored' ? null : starsForScore(h.score, h.importance),
      ...(curated ? { editorial: h.editorial, report_order: order } : {}),
      ...(h.processing_status ? { processing_status: h.processing_status } : {}),
      ...(h.integrity_warning ? { integrity_warning: h.integrity_warning } : {}),
      ...(h.integrity_status ? { integrity_status: h.integrity_status } : {}),
      ...(h.copy_check?.issues?.length ? { copy_check: { issues: h.copy_check.issues } } : {}),
      ...(h.published_at ? { published_at: h.published_at } : {}),
      ...(h.score_status ? { score_status: h.score_status } : {}),
      source: normalizeSource(h, h.source),
      ...claimEvidenceFor(h, reportDate),
    });
  }

  const funding = Array.isArray(data.funding) ? data.funding : [];
  for (const f of funding) {
    if (f.editorial && !matchesReviewedText(f)) continue;
    if (curated && (!f.editorial || !reserveStory(f, used))) continue;
    pushItem(sections, 'business', {
      title: f.title || 'Untitled',
      blurb: blurbFor(f),
      category: 'business',
      date: reportDate || '',
      stars: starsForScore(f.score, f.importance),
      ...(f.editorial ? { editorial: f.editorial, report_order: headlines.length } : {}),
      source: normalizeSource(f, 'funding'),
      ...claimEvidenceFor(f, reportDate),
    });
  }

  const github = Array.isArray(data.github) ? data.github : [];
  for (const g of github) {
    pushItem(sections, 'tools', {
      title: g.title || 'Untitled',
      blurb: blurbFor(g) || (g.metrics && g.metrics[0]) || '',
      category: 'tools',
      feed_kind: 'trend',
      date: reportDate || '',
      stars: starsForScore(g.score, g.importance),
      source: normalizeSource(g, 'GitHub'),
    });
  }

  const models = Array.isArray(data.models) ? data.models : [];
  for (const m of models) {
    pushItem(sections, 'research', {
      title: m.title || 'Untitled',
      blurb: blurbFor(m) || (m.metrics && m.metrics[0]) || '',
      category: 'research',
      feed_kind: 'trend',
      date: reportDate || '',
      stars: starsForScore(m.score, m.importance),
      source: normalizeSource(m, 'models'),
    });
  }

  // Drop empty buckets to keep the JSON tidy and avoid confusing the renderer.
  for (const k of Object.keys(sections)) {
    if (!sections[k] || sections[k].length === 0) delete sections[k];
  }

  const edition = EDITION_LABELS.has(data.edition) ? data.edition : null;
  return { sections, dailyDate: reportDate, edition, curated };
}

function buildSections() {
  return buildSectionsFromAutoDaily();
}

// Show what date search actually covers; do not imply the index is current.
function updateSearchCoverage() {
  const records = readJson(path.join(ROOT, 'public-pages', 'news', 'search_index.json'));
  function range(slides) {
    if (!Array.isArray(records)) return '未確認';
    const dates = records.filter(x => x && (x.type === 'slide') === slides).map(x => x.date)
      .filter(d => /^\d{4}-\d{2}-\d{2}$/.test(d || '') && Number.isFinite(Date.parse(d + 'T00:00:00Z')) &&
        new Date(d + 'T00:00:00Z').toISOString().slice(0, 10) === d).sort();
    return dates.length ? dates[0] + '〜' + dates[dates.length - 1] : '未収録';
  }
  const label = 'ニュース収録: ' + range(false) + ' / スライド収録: ' + range(true);
  for (const [relative, id] of [['index.html', 'searchArchiveRange'], ['presentations/news_archive.html', 'archiveCoverage']]) {
    const file = path.join(ROOT, relative);
    if (!fs.existsSync(file)) continue;
    const html = fs.readFileSync(file, 'utf8');
    const updated = replaceElementText(html, id, label);
    if (updated !== html) fs.writeFileSync(file, updated, 'utf8');
  }
}

// Same canonical field order and whitespace rules as claim_evidence.article_fingerprint.
// An eligibility flag cannot be reused after changing the approved wording.
function matchesReviewedText(item) {
  const copy = {};
  for (const field of ['summary', 'title', 'tldr']) {
    copy[field] = String(item[field] || '').replace(/\s+/g, ' ').trim();
  }
  return item.editorial?.copy_hash === createHash('sha256').update(JSON.stringify(copy)).digest('hex');
}

function orderedHeadlines(report) {
  const headlines = Array.isArray(report.headlines) ? report.headlines.filter(Boolean).map(reviewedSummary) : [];
  const curated = headlines.some(item => item.editorial != null);
  if (curated) return { headlines: headlines.filter(matchesReviewedText), curated };
  return { headlines: headlines.sort((a, b) => (Number(b.score) || 0) - (Number(a.score) || 0)), curated };
}

// Link existing guides by topic. A link describes the destination, not a
// recommendation or a claim that the product was tested by the editors.
const GUIDE_TOPICS = [
  [/担当者の判断|人(?:と|間の)判断|判断.{0,8}食い違|意思決定の記録/, 'my_tools.html#kimeru', '判断の前提を残す方法'],
  [/作業(?:の)?中断|作業(?:の)?再開|作業記録|日報作成/, 'my_tools.html#kaizenlog', '作業の記録と再開'],
  [/引き継ぎ|相手待ち|返事待ち|残件管理/, 'my_tools.html#dayloop', '次に確認する日を決める'],
  [/個人情報|プライバシー|情報漏[え洩]|機密|会話.{0,16}広告|データ.{0,12}(?:共有|利用|保護|管理|活用)/, 'ai_governance_guide.html#data', '入力するデータの線引き'],
  [/非商用|商用利用|ライセンス|著作権|音楽生成|動画制作/, 'ai_governance_guide.html#copyright', '生成物と利用規約の確認'],
  [/脆弱性|不正アクセス|セキュリティ|権限管理/, 'ai_governance_guide.html#security', 'セキュリティ点検項目'],
  [/デザイン案|画面の(?:試作|デザイン|修正|変更)|UIの(?:試作|デザイン|修正|変更)/, 'ai-coding-workflow-guide.html#screen-review', '画面の修正前後を比べる'],
  [/PC(?:の|上の)?操作|画面(?:上)?を操作|computer use|デスクトップ操作|エージェントの制御/i, 'hubs/ai-model-comparison-2026.html#agent', '自動操作を止める条件'],
  [/コーディング|プルリクエスト|コード(?:の)?(?:自動)?(?:生成|修正|レビュー|変更)|ソフトウェア開発|git worktree/i, 'ai-coding-workflow-guide.html#review', 'コード変更のレビュー手順'],
  [/会議メモ|議事録/, 'ai-meeting-notes-guide.html#template', '議事録のテンプレート'],
  [/API.{0,10}(?:料金|利用料|コスト)|トークン(?:単価|当たり|あたり)|従量課金/i, 'hubs/ai-model-comparison-2026.html#calculator', '自分の利用量での料金計算'],
  [/Google Workspace|Microsoft 365 Copilot|法人(?:プラン|契約)|組織アカウント/i, 'ai_governance_guide.html#policy', '個人向けと法人向けの違い'],
  [/モデルの使い分け|モデル選定|評価指標|モデル.{0,10}重み|重みを.{0,14}公開|問い合わせの振り分け/, 'hubs/ai-model-comparison-2026.html#summary', 'モデル選定での完了条件'],
  [/エージェント.{0,8}(?:設計|構築|運用|評価)|ツール呼び出し|Open Knowledge Format|参照する知識/i, 'ai-agent-context-engineering-guide.html', 'エージェントの設計と評価'],
  [/社内|情シス|業務導入|組織.{0,8}(?:導入|利用)/, 'ai_governance_guide.html#template', '社内ルールのひな形'],
];

function relatedReading(item, issues, reportDate) {
  const links = [];
  const text = [item.title, item.summary, item.tldr].filter(Boolean).join(' ');
  const topic = GUIDE_TOPICS.find(([pattern]) => pattern.test(text));
  if (/参考文献|架空の出典|根拠の管理|引用元の確認/.test(text) &&
      fs.existsSync(path.join(ROOT, 'articles', 'claim-evidence-design.html'))) {
    links.push('<a href="articles/claim-evidence-design.html#reproduce">実践 · 記事と根拠を照合する手順 →</a>');
  } else if (topic && fs.existsSync(path.join(ROOT, 'presentations', topic[1].split('#')[0]))) {
    links.push(`<a href="presentations/${topic[1]}">実践 · ${topic[2]} →</a>`);
  }
  // Match a named product or a specific model version, not a company alone.
  // Only the filename derived from a date is trusted as a local destination.
  const subjects = [item.title, ...(String(item.summary || '').match(/「[^」]+」/g) || [])].join(' ');
  const products = subjects.match(/\b(?:GPT-(?:Live-)?\d+(?:\.\d+)+|(?:Claude\s+(?:Opus|Sonnet|Haiku)|Gemini)\s+\d+(?:\.\d+)+|V\d+\.\d+-[A-Za-z]+(?:-\d+)?|Jev|Onlook|Rattle|EmbeddingGemma|Skydive)\b/gi);
  // A product family name alone produces unrelated suggestions (e.g. a code
  // model under the same brand as a voice assistant). Require a common task.
  const family = subjects.match(/\b(?:Muse|Claude Code|GitHub Copilot|Google Workspace|Microsoft 365 Copilot)\b/gi);
  const tasks = item.title.match(/会話|広告|音声|スマートグラス|コード修正|コーディング|権限|セキュリティ|料金|議事録|画像生成|自動操作/g);
  const names = products || (tasks && family);
  if (names) {
    const pattern = new RegExp('\\b(?:' + names.map(name => name.replace(/\./g, '\\.')).join('|') + ')\\b(?!\\.\\d)', 'i');
    // A slide dedicated to the named product is more useful than a passing
    // mention in the subtitle of a comparison. Within each group use recency.
    const matches = issues.filter(slide => slide.date <= reportDate && /^\d{4}-\d{2}-\d{2}$/.test(slide.date) &&
      typeof slide.title === 'string' && pattern.test(slide.title) && (products || tasks.some(task => slide.title.includes(task))));
    const subject = slide => pattern.test(slide.title.split(/[、。｜：]/)[0]);
    matches.sort((a, b) => Number(subject(b)) - Number(subject(a)));
    for (const slide of matches) {
      const file = `day_slide_${slide.date.replace(/-/g, '_')}.html`;
      if (!fs.existsSync(path.join(SLIDES_DIR, file))) continue;
      links.push(`<a href="presentations/day_slides/${file}">関連図解 · ${escapeHtml(slide.title)} →</a>`);
      break;
    }
  }
  return links.join('');
}

function usefulCopy(value) {
  if (typeof value !== 'string') return '';
  return value.replace(/\s+/g, ' ').trim().replace(/(^|[。！？])\s*(?:影響対象は未確認です|今後の動向に注目が必要です|今後の動向に注目しましょう|日本語要約は未作成です)(?:[。！]|$)/g, '$1').trim();
}

// A short reading of the figure. The archived edition holds the full record.
function numberReading(item, date) {
  const { readings = [] } = publicJson('public-pages', 'news', 'story_threads.json');
  const key = normalizedArticleUrl(item.url);
  const record = key && readings.find(row => row.date === date && normalizedArticleUrl(row.url) === key);
  const href = record && localHref(record.href);
  if (!href) return '';
  const rows = [['発表者', record.publisher], ['分かったこと', record.shows], ['この数字では判断できないこと', record.limits]]
    .map(([label, value]) => `<div><dt>${label}</dt><dd>${escapeHtml(value)}</dd></div>`).join('');
  return `<details class="number-reading"><summary>数字の読み方　${escapeHtml(record.question)}</summary><dl>${rows}</dl>` +
    `<a href="${href}">測定条件と、どの資料で確かめたかを見る →</a></details>`;
}

function previousStory(item, date) {
  const { threads = [] } = publicJson('public-pages', 'news', 'story_threads.json');
  const key = normalizedArticleUrl(item.url);
  for (const thread of threads) {
    const at = thread.entries.findIndex(entry => entry.date === date && normalizedArticleUrl(entry.url) === key);
    if (at < 1) continue;
    const previous = thread.entries[at - 1];
    return `<a href="${escapeHtml(previous.href.replace(/^\//, ''))}">前回の記事 · ${escapeHtml(previous.title)} →</a>`;
  }
  return '';
}

function headlineCard(item, change, issues, date) {
  const e = item.editorial || {};
  const fields = [
    ['何が変わったか', change],
    ['前回からの変更', e.status === 'followup' ? e.delta : ''],
    ['誰に関係するか', item.editorial ? e.audience : item.impact],
    ['利用条件・注意点', e.conditions],
    ['編集部の確認ポイント', e.check],
  ];
  const shown = new Set();
  const body = fields.map(([label, value]) => {
    const copy = usefulCopy(value);
    if (!copy || shown.has(copy)) return '';
    shown.add(copy);
    return `<p><strong>${label}</strong>${escapeHtml(copy)}</p>`;
  }).join('');
  const status = e.status === 'followup' ? '続報' : e.status === 'new' ? '新規掲載' : '';
  const badge = [status, usefulCopy(e.kind)].filter(Boolean).join(' · ');
  const sources = [item, ...(Array.isArray(e.related_sources) ? e.related_sources : [])];
  // Preserve the primary evidence behind a correction on legacy reports.
  // Reviewed editions supply their checked links through related_sources.
  if (!item.editorial && item.correction_note && item.claim_evidence) {
    const evidence = item.claim_evidence;
    const matched = evidence.claims?.find(claim => claim.status === 'matched');
    const id = matched?.source_refs?.[0]?.source_id;
    const primary = id && evidence.sources?.find(source => source.id === id)?.url;
    if (normalizedArticleUrl(primary)) sources.push({ url: primary, source: '一次資料' });
  }
  const linked = new Set();
  const sourceLinks = sources.map((row, i) => {
    const url = row && row.url;
    const key = storyKeys({ title: item.title, url })[0];
    if (!key || linked.has(key)) return '';
    linked.add(key);
    const publisher = usefulCopy(row.source) || new URL(url).hostname;
    return `<a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">${i ? '関連出典' : '出典'} · ${escapeHtml(publisher)} ↗</a>`;
  }).join('');
  return `<li>${badge ? '<span class="story-kind">' + escapeHtml(badge) + '</span>' : ''}<h3>${escapeHtml(item.title)}</h3>${body}${supplementary(() => numberReading(item, date))}<div class="story-links">${sourceLinks}${supplementary(() => previousStory(item, date))}${relatedReading(item, issues, date)}</div></li>`;
}

const isDate = value => /^\d{4}-\d{2}-\d{2}$/.test(value || '');
const daysBetween = (from, to) => Math.round((Date.parse(to) - Date.parse(from)) / 86400000);
const shortDate = value => `${Number(value.slice(5, 7))}月${Number(value.slice(8, 10))}日`;

// Return a site-relative link only when the page, and its anchor, exist.
function localHref(href) {
  const [file, anchor] = String(href || '').replace(/^\//, '').split('#');
  const target = path.join(ROOT, file);
  if (!file || /^[a-z]+:/i.test(file) || !target.startsWith(ROOT + path.sep) || !fs.existsSync(target)) return '';
  if (anchor && !fs.readFileSync(target, 'utf8').includes(`id="${anchor}"`)) return '';
  return file + (anchor ? '#' + anchor : '');
}

// The newest period that has ended. An unfinished period is never offered.
function latestDigest(kind) {
  const { digests = [] } = publicJson('presentations', 'digests', 'index.json');
  return digests
    .filter(row => row.kind === kind && row.status === 'final' && isDate(row.period_end) &&
      row.period_end < todayJstIso() && localHref(row.url))
    .sort((a, b) => b.period_end.localeCompare(a.period_end))[0];
}

// At most three links to what changed since the headlines: a later update, a
// finished digest and the nearest confirmed deadline. No filler when empty.
function updateFollowUps(html, date) {
  const today = todayJstIso();
  const marked = /<!-- homepage:follow-ups -->[\s\S]*?<!-- homepage:follow-ups:end -->/;
  const previous = (marked.exec(html) || [''])[0];
  const row = (kind, label, href, text) =>
    `<div data-kind="${kind}"><dt>${label}</dt><dd><a href="${escapeHtml(href)}">${escapeHtml(text)} →</a></dd></div>`;
  // Yesterday's update or digest is still true when its data cannot be read.
  const kept = kind => (new RegExp(`<div data-kind="${kind}">.*?</div>`).exec(previous) || [''])[0];
  const update = () => {
    const { threads = [] } = publicJson('public-pages', 'news', 'story_threads.json');
    const thread = threads
      .filter(item => isDate(item.updated) && date && item.updated <= date && daysBetween(item.updated, date) <= 7)
      .sort((a, b) => b.updated.localeCompare(a.updated))[0];
    const first = thread && localHref(thread.entries[0].href);
    return first ? row('update', 'その後どうなった？', first,
      `${thread.label}　${shortDate(thread.entries[0].date)}の記事から続報を読む`) : '';
  };
  const digest = () => {
    const weekly = latestDigest('weekly');
    const latest = weekly && daysBetween(weekly.period_end, today) <= 14 ? weekly : latestDigest('monthly');
    return latest ? row('digest', latest.kind === 'weekly' ? '週のまとめ' : '月のまとめ', localHref(latest.url),
      latest.headline || latest.title) : '';
  };
  // An official date without a time can end on the next day in Japan, so the
  // calendar records the first and last day it may mean.
  const deadline = () => {
    const { items = [] } = publicJson('public-pages', 'service_changes.json');
    const next = items
      .filter(item => ['confirmed', 'planned'].includes(item.status) && isDate(item.first_day_jst) && isDate(item.last_day_jst) &&
        isDate(item.effective_on) && item.last_day_jst >= today && daysBetween(today, item.first_day_jst) <= 30 && localHref(item.url))
      .sort((a, b) => a.first_day_jst.localeCompare(b.first_day_jst))[0];
    return next ? row('deadline', '近い期限', localHref(next.url),
      `${shortDate(next.effective_on)}${next.status === 'planned' ? '（予定）' : ''}　${next.product}　${next.title}`) : '';
  };
  const rows = supplementary(update, kept('update')) + supplementary(digest, kept('digest')) + supplementary(deadline);
  const block = rows && `<nav id="homeFollowUps" class="home-follow-ups" aria-label="ニュースの続き"><dl>${rows}</dl></nav>`;
  return html.replace(marked, () => `<!-- homepage:follow-ups -->${block}<!-- homepage:follow-ups:end -->`);
}

// Independent dates: report content must not inherit the slide's calendar date.
function updateDailyBriefing() {
  const used = new Set();
  if (!fs.existsSync(INDEX_HTML)) return;
  let html = fs.readFileSync(INDEX_HTML, 'utf8');
  const report = readJson(AUTO_DAILY_JSON, {});
  const date = /^\d{4}-\d{2}-\d{2}$/.test(report.date || '') ? report.date : null;
  const { headlines, curated } = orderedHeadlines(report);
  const metadata = readJson(DAY_SLIDES_META_JSON, {});
  const issues = Array.isArray(metadata.issues) ? metadata.issues.filter(Boolean).sort((a, b) => String(b.date).localeCompare(a.date)) : [];
  const cards = [];
  if (dataAgeDays(date) <= MAX_DATA_AGE_DAYS_HARD) {
    for (const item of headlines) {
      // The second sentence often contains the effective date, test
      // conditions or a qualification that the listing teaser leaves out.
      const fields = item.reviewed_summary && !item.editorial ? [item.tldr, item.summary] : [item.summary, item.tldr];
      const change = fields.map(usefulCopy).find(value => /[ぁ-んァ-ヶ一-龯]/.test(value));
      if (!item.url || (curated && !item.editorial) || !change ||
          !/[ぁ-んァ-ヶ一-龯]/.test(item.title) || !reserveStory(item, used)) continue;
      cards.push(headlineCard(item, change, issues, date));
      if (cards.length === 3) break;
    }
  }
  const reportUrl = date && fs.existsSync(path.join(ROOT, 'presentations', 'daily_reports', `auto_daily_report_${date.replace(/-/g, '_')}.html`))
    ? `presentations/daily_reports/auto_daily_report_${date.replace(/-/g, '_')}.html` : 'presentations/auto_daily_report.html';
  const empty = cards.length ? '' : '<p>主要ニュースは更新待ちです。日次レポートで掲載記事を読めます。</p>';
  html = html.replace(/<!-- homepage:headlines -->[\s\S]*?<!-- homepage:headlines:end -->/,
    () => `<!-- homepage:headlines --><ol id="dailyHeadlines">${cards.join('\n')}</ol>${empty}<!-- homepage:headlines:end -->`);
  html = updateFollowUps(html, date);
  const heading = date ? date.slice(5).replace('-', '/') + 'の主要ニュース' : '主要ニュース';
  html = replaceElementText(html, 'briefingLink', heading + ' ↓');
  html = replaceElementText(html, 'briefingHeading', heading);
  html = replaceElementText(html, 'dailyReportDate', date || '未確認');
  html = replaceElementText(html, 'dailyReportStatus', date && date !== new Date(Date.now() + 9 * 3600000).toISOString().slice(0, 10) ? '（最新掲載分・本日分ではありません）' : '');
  html = replaceHrefById(html, 'dailyReportLink', reportUrl, 'daily report', false);
  // The page clock replaces dailyReportStatus at runtime. Keep the edition
  // with the report link and remove any previous label on a legacy edition.
  const label = EDITION_LABELS.get(report.edition);
  const badge = label ? `<span id="dailyReportEdition" style="white-space:nowrap;font-size:.85em;border-right:1px solid currentColor;padding-right:.75em">${label}</span>` : '';
  html = html.replace(/(<a\b(?=[^>]*\bid=["']dailyReportLink["'])[^>]*>)(?:<span id="dailyReportEdition"[^>]*>[^<]*<\/span>)?/i,
    (_, link) => link + badge);
  const archive = readJson(ARCHIVE_INDEX_JSON, []);
  const legacyDate = Array.isArray(archive) ? archive.map(x => x.date).filter(x => /^\d{4}-\d{2}-\d{2}$/.test(x || '')).sort().pop() : null;
  const dailyPath = path.join(ROOT, 'daily-news', 'data.json');
  const daily = readJson(dailyPath, {});
  const dailyStamp = Date.parse((daily.date || '') + 'T00:00:00Z');
  const validDaily = /^\d{4}-\d{2}-\d{2}$/.test(daily.date || '') && Number.isFinite(dailyStamp) &&
    new Date(dailyStamp).toISOString().slice(0, 10) === daily.date &&
    Array.isArray(daily.items) && daily.items.length > 0 && daily.total === daily.items.length;
  // The per-day legacy aggregate index is no longer the daily timeline clock.
  // If a current payload exists but is invalid, show unknown rather than lie.
  const newsDate = fs.existsSync(dailyPath) ? (validDaily ? daily.date : null) : legacyDate;
  html = replaceElementText(html, 'dailyNewsDate', newsDate || '未確認');
  // The edition owns this notice. Remove it as soon as automatic news returns.
  html = html.replace(/<aside\b[^>]*\bid=["']editorial-publication-notice["'][^>]*>[\s\S]*?<\/aside>/g, '');
  if (report.quality && report.quality.mode === 'editorial_review') {
    const sourceDates = (report.headlines || []).filter(item => normalizedArticleUrl(item.url)).map(item =>
      `<li><a href="${escapeHtml(item.url || '')}" target="_blank" rel="noopener">${escapeHtml(item.title || '')}</a> — 原文掲載日: ${escapeHtml(item.published_at || '未確認')}</li>`).join('');
    const notice = `<aside id="editorial-publication-notice" style="margin:1rem auto;padding:1rem;max-width:1200px;border:1px solid #e5ad54;background:#18212e;color:#f4e5c6;line-height:1.8"><strong>編集確認済み・3件の暫定版</strong><br>アシスタントが原文を読み、出典と掲載日を確認した暫定版です。発表元の主張を独立検証したものではありません。自動収集は未復旧です。重要度スコアは未評価です。<br>版の日付: ${escapeHtml(date || '')}<ul>${sourceDates}</ul></aside>`;
    html = html.replace(/(<body\b[^>]*>)/i, body => body + notice);
  }
  fs.writeFileSync(INDEX_HTML, html, 'utf8');
}

function main() {
  if (process.argv.includes('--strict')) {
    const validDate = date => typeof date === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(date) &&
      Number.isFinite(Date.parse(date)) && new Date(date).toISOString().slice(0, 10) === date;
    const report = readJson(AUTO_DAILY_JSON, null);
    const daily = readJson(path.join(ROOT, 'daily-news/data.json'), null);
    if (!report || !validDate(report.date) || !Array.isArray(report.headlines)) throw new Error('Published report metadata is missing or invalid');
    if (dataAgeDays(report.date) > MAX_DATA_AGE_DAYS_HARD) throw new Error('Published report metadata is too old; previous TOP is preserved');
    if (!daily || !validDate(daily.date) || !Array.isArray(daily.items) || !daily.items.length || daily.total !== daily.items.length) throw new Error('Published daily news metadata is missing or invalid');
    const slide = newestSlide();
    if (!slide || !validDate(slide.date)) throw new Error('Published slide metadata is missing or invalid');
  }
  updateSearchCoverage();
  updateDailyBriefing();
  const slide = newestSlide();
  if (!slide) {
    console.warn(`[build-homepage-latest] no day slides found in ${SLIDES_DIR}; preserving news JSON and writing honest homepage empty state`);
    preserveHomepageWithoutSlides();
    return;
  }

  const html = fs.readFileSync(slide.filePath, 'utf8');
  const title = extractTitle(html, slide.date);
  const summary = extractSummary(html, title);
  const slideUrl = `presentations/day_slides/${slide.name}`;
  const latestNews = buildSections();
  // A slide refresh must not replace a complete same-day news publication with
  // the smaller report preview. The news pipeline owns these sections.
  const publishedNews = readJson(LATEST_JSON);
  // build_news.py emits generated_at without news_date. Keep its calendar date
  // in the producer's timezone; an explicit news_date always takes precedence.
  const generatedAt = publishedNews && publishedNews.generated_at;
  const publishedDate = publishedNews && (publishedNews.news_date ??
    (typeof generatedAt === 'string' && Number.isFinite(Date.parse(generatedAt))
      ? generatedAt.slice(0, 10) : null));
  const daily = readJson(path.join(ROOT, 'daily-news/data.json'), {});
  if (daily.date && (!latestNews.dailyDate || daily.date > latestNews.dailyDate) &&
      Array.isArray(daily.items) && daily.items.length && daily.total === daily.items.length &&
      publishedDate === daily.date) {
    latestNews.dailyDate = daily.date;
    latestNews.edition = publishedNews.dailyReportEdition;
    latestNews.curated = false;
  }
  // A legacy preview may be shorter than the published same-day feed. An
  // editorial recheck must take precedence over any cached decisions or copy.
  if (!latestNews.curated && publishedNews && latestNews.dailyDate &&
      publishedDate === latestNews.dailyDate &&
      (publishedNews.dailyReportEdition ?? null) === (latestNews.edition ?? null) &&
      dataAgeDays(latestNews.dailyDate) <= MAX_DATA_AGE_DAYS_HARD &&
      publishedNews.sections && !Array.isArray(publishedNews.sections) &&
      Object.values(publishedNews.sections).every(Array.isArray) &&
      Object.values(publishedNews.sections).some((items) => items.length > 0)) {
    latestNews.sections = publishedNews.sections;
  }

  // Keep a complete same-day section list, but refresh any corrected records
  // from the reviewed report so a regeneration cannot revive the old copy.
  const report = readJson(AUTO_DAILY_JSON, {});
  const correctedArticles = new Map(
    (report.date === latestNews.dailyDate && Array.isArray(report.headlines) ? report.headlines : [])
      .filter(item => normalizedArticleUrl(item?.url) && item.correction_note && item.claim_evidence?.claims?.length)
      .map(item => [normalizedArticleUrl(item.url), item])
  );
  const data = {
    generated_at: dailyGenerationTime(latestNews.dailyDate, slide.date),
    news_date: latestNews.dailyDate,
    ...(latestNews.edition ? { dailyReportEdition: latestNews.edition } : {}),
    slide_date: slide.date,
    highlight: {
      category: '最新のスライド',
      title,
      summary,
      sources: [
        {
          name: 'VisionHub',
          url: slideUrl,
        },
      ],
    },
    // Include editorial provenance on the first build of a new edition too.
    // A repeat run with the same inputs must produce byte-identical sections.
    sections: Object.fromEntries(Object.entries(latestNews.sections).map(([key, items]) =>
      [key, items.map(item => {
        const reviewed = reviewedSummary(item);
        const corrected = correctedArticles.get(normalizedArticleUrl(reviewed?.url || reviewed?.source?.url));
        if (corrected) return {
          ...reviewed,
          title: corrected.title,
          blurb: blurbFor(corrected),
          ...('tldr' in reviewed ? { tldr: corrected.tldr } : {}),
          ...('summary' in reviewed ? { summary: corrected.summary } : {}),
          evidence_label: corrected.evidence_label,
          ...claimEvidenceFor(corrected, latestNews.dailyDate),
        };
        return reviewed === item ? item : { ...reviewed, blurb: reviewed.tldr };
      }).filter(isHomepageNews)])),
  };

  fs.mkdirSync(NEWS_DIR, { recursive: true });
  fs.writeFileSync(LATEST_JSON, JSON.stringify(data, null, 2), 'utf8');
  console.log(`Updated ${path.relative(ROOT, LATEST_JSON)} from ${slide.name}`);
  updateHomepage(data, slide, slideUrl);
}

function syncResourcesAndClock() {
  let html = fs.readFileSync(INDEX_HTML, 'utf8');
  function resource(relative, description, alt) {
    const pattern = new RegExp('(<a\\b(?=[^>]*\\bres-card\\b)[^>]*href=["\\\']/?' + relative.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '["\\\'][^>]*>[\\s\\S]*?</a>)');
    html = html.replace(pattern, block => {
      block = block.replace(/(<div class="res-desc">)[\s\S]*?(<\/div>)/, '$1' + escapeHtml(description) + '$2');
      return alt ? block.replace(/(<img\b[^>]*\balt=)["'][^"']*["']/, '$1"' + escapeHtml(alt) + '"') : block;
    });
  }
  const toolsPath = path.join(ROOT, 'presentations/recommended_tools/index.html');
  if (fs.existsSync(toolsPath)) {
    const tools = fs.readFileSync(toolsPath, 'utf8');
    const candidates = (tools.match(/data-evidence="official-info"/g) || []).length;
    const recorded = (tools.match(/data-evidence="(?:usage-log|notes)"/g) || []).length;
    resource('presentations/recommended_tools/', `公式情報からの注目候補${candidates}件と利用記録${recorded}件を上部に紹介。以前の掲載分も一覧・検索で探せます。掲載時点と最新情報の確認状況を表示。`);
  }
  const guidePath = path.join(ROOT, 'presentations/ai_tool_optimization_2026_04.html');
  if (fs.existsSync(guidePath)) {
    const edition = /<title>[^<]*?(20\d{2}年\d{1,2}月版)/.exec(fs.readFileSync(guidePath, 'utf8'));
    if (!edition) throw new Error('Optimization guide edition is missing');
    resource('presentations/ai_tool_optimization_2026_04.html', `AIツールの役割分担とコスト構成を整理した${edition[1]}の保存ガイド。現在の料金・条件は公式情報を確認。`, `AIツール選択最適化ガイド${edition[1]}のカバー画像`);
  }
  const monthly = supplementary(() => latestDigest('monthly'));
  if (monthly) {
    html = html.replace(/(<a\b[^>]*\bid="monthlyDigestCard"[^>]*\bhref=")[^"]*("[^>]*>[\s\S]*?<div class="res-title">)[\s\S]*?(<\/div>)/,
      (_, link, title, end) => link + localHref(monthly.url) + title + escapeHtml(`月次まとめ ${Number(monthly.period_end.slice(0, 4))}年${Number(monthly.period_end.slice(5, 7))}月`) + end);
  }
  html = html.replace(/var foot = document\.getElementById\('footerUpdated'\);\s*if \(foot && entries\[0\]\) foot\.textContent = 'UPDATED ' \+ entries\[0\]\.date;/,
    '// The archive edition is not the homepage update date.');
  html = html.replace(/<span class="archive-stat-label">最終更新 \(JST\)<\/span>/, '<span class="archive-stat-label">ニュース生成時刻 (JST)</span>');
  html = html.replace(/(<span class="sitrep-key">)更新は(<\/span>)/, '$1テーマ$2')
    .replace(/(<span class="sitrep-key">)判断は(<\/span>)/, '$1概要$2')
    .replace(/(<span class="sitrep-key">)動きは(<\/span>)/, '$1読むときは$2');
  html = html.replace(/(<aside\b[^>]*class="sitrep"[^>]*aria-label=)["'][^"']*["']/, '$1"最新スライドの要点"');
  fs.writeFileSync(INDEX_HTML, html, 'utf8');
  const data = readJson(LATEST_JSON, {});
  const date = [data.slide_date, data.news_date].filter(v => /^\d{4}-\d{2}-\d{2}$/.test(v || '')).sort().pop();
  if (date) {
    html = replaceElementText(html, 'footerUpdated', 'UPDATED ' + date);
    const knownClock = /(?:Z|[+-]\d{2}:\d{2})$/.test(data.generated_at || '');
    html = replaceElementText(html, 'heroUpdatedAt', knownClock && data.news_date ? jstTimeFromIso(data.generated_at) : data.news_date || '未確認');
    fs.writeFileSync(INDEX_HTML, html, 'utf8');
  }
}

// Roll back all generated outputs if any input or required template fails.
// A failed build must not commit/publish a partly updated homepage.
const outputPaths = [INDEX_HTML, LATEST_JSON, path.join(ROOT, 'presentations/news_archive.html')];
const saved = new Map(outputPaths.map(file => [file, fs.existsSync(file) ? fs.readFileSync(file) : null]));
try {
  main();
  syncResourcesAndClock();
  if (process.argv.includes('--check')) {
    const changed = outputPaths.filter(file => {
      const before = saved.get(file);
      return before ? !before.equals(fs.readFileSync(file)) : fs.existsSync(file);
    });
    if (changed.length) throw new Error('Homepage is out of sync: ' + changed.map(file => path.relative(ROOT, file)).join(', '));
  }
} catch (error) {
  for (const [file, content] of saved) {
    if (content === null) { if (fs.existsSync(file)) fs.unlinkSync(file); }
    else if (!fs.existsSync(file) || !content.equals(fs.readFileSync(file))) fs.writeFileSync(file, content);
  }
  console.error('[build-homepage-latest] failed; previous generated data preserved: ' + error.message);
  process.exitCode = 1;
}

