// AET class lectures — spoken lessons (slides + narration + quick questions) behind the class password.
// Everything is AES-256-GCM encrypted: the lesson text in data/aet-class/vault.json and each narration
// clip as audio/*.bin (12-byte IV + ciphertext) in the aet-audio repos; the vaults and slide images in aet-class-data. The browser derives the key from the password
// (PBKDF2-SHA256) and decrypts in memory only; nothing readable is served. Built by D:\Claude\aet-class\tools\build_vault.py.
import { S, save, t, esc, ico } from './app.js?v=99';
import { news2Drill } from './news2drill.js?v=99';
import { makeStrip, stripSVG, overlaysSVG, make12, LAYOUT, heartSVG, torsoSVG, WALLS, wallOf, customStrip, beat } from './ecgstrip.js?v=99';
import { GUESS, skFigure, wireSk, askBlock, askDone } from './skilldia.js?v=99';

const BASE = './data/aet-class/';
// The vaults and slide images live in their own Pages repo (aet-class-data, same github.io origin, also passed
// through by the bcmedicprep.com worker) so the main site stays small enough to deploy; the old folder is a fallback.
const DATA_BASES = ['../aet-class-data/', BASE];
let dataBase = DATA_BASES[0];      // the base the vault head was found at; weekend parts and images follow it
async function fetchData(name) {
  let r = null;
  for (const b of DATA_BASES) {
    r = await fetch(b + name, { cache: 'no-cache' }).catch(() => null);
    if (r && r.ok) { dataBase = b; return r; }
  }
  return r || { ok: false, status: 'network' };
}
const KEY_LS = 'aetclassKey';
const API = (location.hostname === 'localhost' || location.hostname === '127.0.0.1') ? 'http://localhost:8787' : 'https://bcprep-examiner.onrender.com';
const SPEEDS = [1.0, 1.15, 1.3, 0.9, 0.8];
const store = {
  get(k, d) { try { const v = localStorage.getItem('aetclass:' + k); return v == null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem('aetclass:' + k, JSON.stringify(v)); } catch {} },
};
function deviceId() {
  if (!S.deviceId) { S.deviceId = Math.random().toString(36).slice(2) + Date.now().toString(36); save(); }
  return S.deviceId;
}

let DOC = null, KEY = null, vaultMeta = null, live = null;
const urls = new Map();   // decrypted narration, as object URLs, for this visit
const b64d = s => Uint8Array.from(atob(s), c => c.charCodeAt(0));
const b64e = buf => btoa(String.fromCharCode(...new Uint8Array(buf)));
window.addEventListener('hashchange', () => { if (live) { live.stop(); live = null; } });

/* ---------------- crypto ---------------- */
async function fetchVault() {
  if (vaultMeta) return vaultMeta;
  const r = await fetchData('vault.json');
  if (!r.ok) throw new Error('vault ' + r.status);
  return (vaultMeta = await r.json());
}
async function deriveKey(pw, v) {
  const base = await crypto.subtle.importKey('raw', new TextEncoder().encode(pw), 'PBKDF2', false, ['deriveKey']);
  return crypto.subtle.deriveKey({ name: 'PBKDF2', hash: 'SHA-256', salt: b64d(v.salt), iterations: v.iter },
    base, { name: 'AES-GCM', length: 256 }, true, ['decrypt']);
}
async function decryptJSON(blob, key) {
  const plain = await crypto.subtle.decrypt({ name: 'AES-GCM', iv: b64d(blob.iv) }, key, b64d(blob.ct));
  const text = await new Response(new Blob([plain]).stream().pipeThrough(new DecompressionStream('gzip'))).text();
  return JSON.parse(text);
}
// v1 vaults hold the whole course; v2 vaults hold the head (course, index, cards) and the lesson text comes
// per weekend from vault-wNN.json, fetched on first use — so unlocking costs a few hundred KB, not the whole course.
async function openVault(v, key) {
  const doc = await decryptJSON(v, key);
  doc.lessons = doc.lessons || {};
  return doc;
}
const weeksLoaded = new Set();
const wkOfId = id => +((id.match(/^w(\d+)/) || [])[1] || 0);
async function loadWeek(wk) {
  if (!vaultMeta || vaultMeta.v < 2 || !wk || weeksLoaded.has(wk) || !KEY) return;
  const r = await fetchData('vault-w' + String(wk).padStart(2, '0') + '.json');
  if (!r.ok) throw new Error('week ' + r.status);
  const part = await decryptJSON(await r.json(), KEY);
  Object.assign(DOC.lessons, part.lessons);
  if (part.brief) (DOC.briefs = DOC.briefs || {})[wk] = part.brief;
  if (part.quiz) (DOC.quizzes = DOC.quizzes || {})[wk] = part.quiz;
  if (part.cases) (DOC.cases = DOC.cases || {})[wk] = part.cases;       // the weekend's full scenarios (caselevel.js)       // the weekend's detailed quiz (src/weekquiz.js)   // the weekend's 精讲: pass card, chapters, school quiz
  if (part.drill) (DOC.drills = DOC.drills || {})[wk] = part.drill;      // the weekend's Play & learn sticker drill (src/drill.js)
  weeksLoaded.add(wk);
}
function storedKey() { try { return JSON.parse(localStorage.getItem(KEY_LS) || 'null'); } catch { return null; } }
function forgetKey() { try { localStorage.removeItem(KEY_LS); } catch {} }
async function tryRemembered(v) {
  const s = storedKey();
  if (!s || s.salt !== v.salt) { if (s) forgetKey(); return false; }
  try {
    const key = await crypto.subtle.importKey('raw', b64d(s.key), 'AES-GCM', false, ['decrypt']);
    DOC = await openVault(v, key); KEY = key;
    return true;
  } catch { forgetKey(); return false; }
}
// Narration lives in separate Pages repos (same github.io origin; one Pages site is capped at 1 GB): Weekends 1–2 in
// aet-audio, 3–5 in aet-audio3, 6–8 in aet-audio4, 9 onward in aet-audio2 (tools/build_vault.py splits them the same way).
// '../aet-audio/' resolves to /aet-audio/ on github.io and to a sibling folder on a local server rooted above the repos.
function audioBases(name) {
  const wk = +((name.match(/^w(\d+)-/) || [])[1] || 0);
  const repo = wk >= 9 ? 'aet-audio2' : wk >= 6 ? 'aet-audio4' : wk >= 3 ? 'aet-audio3' : 'aet-audio';
  return ['../' + repo + '/audio/', '../aet-audio/audio/', BASE + 'audio/'];   // the old home stays a fallback
}
async function audioURL(rel) {
  if (urls.has(rel)) return urls.get(rel);
  const name = rel.replace(/^audio\//, '').replace(/\.mp3$/, '.bin');
  let r = null;
  for (const b of audioBases(name)) { r = await fetch(b + name).catch(() => null); if (r && r.ok) break; }
  if (!r || !r.ok) throw new Error('audio ' + (r ? r.status : 'network'));
  const buf = new Uint8Array(await r.arrayBuffer());
  const plain = await crypto.subtle.decrypt({ name: 'AES-GCM', iv: buf.slice(0, 12) }, KEY, buf.slice(12));
  const url = URL.createObjectURL(new Blob([plain], { type: 'audio/mpeg' }));
  urls.set(rel, url);
  return url;
}
function lock() {
  DOC = null; KEY = null; forgetKey();
  for (const u of urls.values()) URL.revokeObjectURL(u);
  urls.clear(); weeksLoaded.clear();
}

/* ---------------- entry ---------------- */
export async function renderAetClass(el, arg, params) {
  if (live) { live.stop(); live = null; }
  if (!window.crypto || !crypto.subtle || typeof DecompressionStream === 'undefined') {
    el.innerHTML = `<div class="card"><h2>${ico('lock')} ${t('Class lectures', '课堂讲课')}</h2>
      <p>${t('This browser cannot open the lectures. Use a current version of Chrome, Edge, Safari or Firefox.', '这个浏览器打不开，请用新版 Chrome、Edge、Safari 或 Firefox。')}</p></div>`;
    return;
  }
  let v;
  try { v = await fetchVault(); } catch {
    el.innerHTML = `<a class="back-link" href="#/aet">← AET</a><div class="card"><h2>${t('Class lectures', '课堂讲课')}</h2><p class="muted">${t('Lectures are deploying — check back shortly.', '课程部署中，稍后再来。')}</p></div>`;
    return;
  }
  if (!DOC) await tryRemembered(v);
  if (!DOC) {
    lockScreen(el, v, { back: '#/aet', backLabel: 'AET', title: t('Class lectures', '课堂讲课'),
      blurb: t('Spoken lessons that follow the AET PCP course weekend by weekend. Password-protected for the class.', '按 AET PCP 课程的周末顺序讲的语音课，班级专用，需要密码。'),
      done: () => renderAetClass(el, 'class', params) });
    return;
  }
  if (params.brief) { await loadWeek(+params.brief); drawBrief(el, +params.brief, params.ch || ''); return; }
  if (params.test) { await loadWeek(+params.test); drawTest(el, +params.test); return; }
  if (params.quiz) { await loadWeek(+params.quiz); await drawQuiz(el, +params.quiz); return; }
  if (params.sc) { await loadWeek(+params.sc); await drawCases(el, +params.sc, +params.n || 0); return; }
  if (params.cards) { drawCards(el, +params.cards); return; }
  if (params.drill === 'news2') { drawDrill(el); return; }
  if (params.lab) { await drawLab(el, params); return; }
  if (params.l) {
    const meta = DOC.index.units.flatMap(u => u.lessons).find(l => l.id === params.l);
    if (meta && meta.ready) await loadWeek(wkOfId(meta.id));
    if (meta && meta.ready && DOC.lessons[meta.id]) { await drawLesson(el, DOC.lessons[meta.id], params.auto === '1'); return; }
  }
  drawCourse(el);
}

// The whole AET section (the #/aet hub, its module drills, the lectures) sits behind the one class password.
// The lecture vault is the check: whatever opens it opens the section, so no second secret lives in the repo.
export async function aetUnlocked() {
  if (DOC) return true;
  try { return await tryRemembered(await fetchVault()); } catch { return false; }
}
export async function aetGate(el, done) {
  let v;
  try { v = await fetchVault(); } catch {
    el.innerHTML = `<a class="back-link" href="#/study">← ${t('Learn', '上课')}</a><div class="card"><h2>${t('AET PCP Course', 'AET PCP 课程')}</h2><p class="muted">${t('Could not load — check back shortly.', '加载失败，请稍后再来。')}</p></div>`;
    return;
  }
  lockScreen(el, v, { back: '#/study', backLabel: t('Learn', '上课'), title: t('AET PCP Course', 'AET PCP 课程'),
    blurb: t('Lectures, module practice and the class portal for the AET PCP class. Password-protected for the class.', 'AET PCP 班的讲课、模块练习和班级门户，班级专用，需要密码。'),
    done });
}

function lockScreen(el, v, o) {
  el.innerHTML = `
    <a class="back-link" href="${o.back}">← ${o.backLabel}</a>
    <div class="card" style="max-width:520px;margin:0 auto">
      <h2 style="margin-top:0">${ico('lock')} ${o.title}</h2>
      <p class="muted">${o.blurb}</p>
      <form id="pwForm" autocomplete="off">
        <input id="pw" class="search-box" type="password" autocomplete="current-password" placeholder="${t('Password', '密码')}" style="width:100%;margin:8px 0" />
        <label class="tiny" style="display:flex;gap:8px;align-items:center;margin:6px 0 12px"><input type="checkbox" id="remember" /> ${t('Remember on this device', '在这台设备上记住')}</label>
        <div class="btn-row"><button class="btn" type="submit" id="unlock">${t('Unlock', '解锁')}</button></div>
        <p class="tiny" id="pwMsg" style="min-height:1.2em"></p>
      </form>
    </div>`;
  const pw = el.querySelector('#pw');
  pw.focus();
  el.querySelector('#pwForm').onsubmit = async e => {
    e.preventDefault();
    const msg = el.querySelector('#pwMsg'), btn = el.querySelector('#unlock');
    if (!pw.value) return;
    btn.disabled = true; msg.textContent = t('Checking…', '验证中…');
    try {
      let key = null;
      for (const cand of [...new Set([pw.value, pw.value.toUpperCase(), pw.value.toLowerCase()])]) {   // the class password is case-insensitive
        try { const k = await deriveKey(cand, v); DOC = await openVault(v, k); key = k; break; } catch {}
      }
      if (!key) throw new Error('wrong');
      KEY = key;
      if (el.querySelector('#remember').checked) {
        try { localStorage.setItem(KEY_LS, JSON.stringify({ salt: v.salt, key: b64e(await crypto.subtle.exportKey('raw', key)) })); } catch {}
      }
      o.done();
    } catch {
      msg.textContent = t('Wrong password.', '密码不对。'); btn.disabled = false; pw.select();
    }
  };
}

/* ---------------- course list ---------------- */
// priority: "digest" = the weekend's overview lesson, "core" = must-listen, "deep" = the rest (nothing is dropped)
const isCore = l => l.priority === 'digest' || l.priority === 'core' || !l.priority;
const wkOf = u => +((u.label.match(/Weekend (\d+)/) || [])[1] || 0);
const isReadingsUnit = u => /·\s*readings\s*$/.test(u.label);
const testOf = l => store.get('test:' + l.id, null);                                   // {r, n} from the weekend's test-first run
const mastered = l => { const r = testOf(l); return !!r && r.n > 0 && r.r === r.n; };
const filterMode = () => store.get('filter', store.get('coreOnly', false) ? 'core' : 'all');   // all | core | need
const isDone = l => store.get(l.id + ':done', false);
// Which lessons the current filter lists. "need" hides what is finished or tested as mastered; readings stay listed
// even when mastered, because the student's rule is to finish every reading first.
function shows(l, u) {
  const m = filterMode();
  if (m === 'core') return isCore(l);
  if (m === 'need') return !isDone(l) && (isReadingsUnit(u) || !mastered(l));
  return true;
}
function nextLessonId(id) {
  const seq = DOC.index.units.flatMap(u => u.lessons.filter(l => l.ready).map(l => ({ l, u })));
  const k = seq.findIndex(x => x.l.id === id);
  for (let j = k + 1; j < seq.length; j++) if (shows(seq[j].l, seq[j].u)) return seq[j].l.id;
  return null;
}
const quizzesOf = L => (L ? L.slides.filter(s => s.kind === 'quiz') : []);
const today = () => Math.floor(Date.now() / 864e5);
// flashcards: a Leitner box per card — box 1 every day, box 2 every 3 days, box 3 every week; new cards are due at once
const cardState = (wk, k) => store.get(`card:${wk}:${k}`, { box: 1, due: 0 });
const cardsDue = wk => ((DOC.cards || {})[wk] || []).filter((_, k) => cardState(wk, k).due <= today()).length;
// hours of listening, counted in the version that plays (the story lesson unless the student switched to full lessons)
const lessonMin = l => (store.get('lessonMode', 'story') === 'story' && l.miniMin) || l.minutes || 0;
const mins = ls => Math.round(ls.filter(l => l.ready).reduce((s, l) => s + lessonMin(l), 0) / 6) / 10;
let backFrom = null;   // the lesson just left, so the list can scroll back to it

function drawCourse(el) {
  const course = DOC.index;
  const all = course.units.flatMap(u => u.lessons);
  const ready = all.filter(l => l.ready).length;
  const done = all.filter(isDone).length;
  const mode = filterMode(), autoNext = store.get('autoNext', true);
  const prTag = l => l.priority === 'digest' ? `<span class="cls-pr pr-digest">${t('Overview', '速览')}</span>`
    : l.priority === 'core' ? `<span class="cls-pr pr-core">${t('Core', '必听')}</span>`
    : l.priority === 'deep' ? `<span class="cls-pr pr-deep">${t('Deep dive', '深入')}</span>` : '';
  const weekends = [...new Set(course.units.map(wkOf))];
  const wkUnits = wk => course.units.filter(u => wkOf(u) === wk);
  const wkReady = wk => wkUnits(wk).flatMap(u => u.lessons).filter(l => l.ready);
  const wkFinished = wk => { const rd = wkReady(wk); return rd.length > 0 && rd.every(isDone); };
  // Each weekend folds. Open: the ones the student opened herself, else only the weekend she is on (the last lesson
  // she opened, or the first weekend with lessons left), so the list is 17 short rows instead of 342 lessons.
  const openSt = store.get('wkOpen', {});
  // a weekend with a 精讲 (pass card + condensed book) shows those first, then its lessons under a "参考课程" heading
  // (always listed, never folded: a new student would not know to tap a fold)
  const briefOf = wk => (DOC.index.briefs || {})[wk];
  const bookName = bm => bm.pic ? t('Picture textbook', '图解教科书') : t('Condensed book', '精讲');
  const cur = store.get('lastWk', 0) || weekends.find(wk => !wkFinished(wk)) || weekends[0];
  const backWk = backFrom ? wkOfId(backFrom) : 0;                // back from a lesson: its weekend is always open
  const isOpen = wk => wk === backWk || (openSt[wk] ?? wk === cur);
  const wkSummary = wk => {
    const units = wkUnits(wk), rd = wkReady(wk), fin = rd.filter(isDone).length;
    const theme = (units[0].label.split('·')[1] || '').trim();
    const left = mins(units.flatMap(u => u.lessons.filter(l => shows(l, u) && !isDone(l))));
    return `<summary class="card cls-wk"><span class="cls-wk-h"><span><b>${t('Weekend', '周末')} ${wk}</b> · ${esc(theme)}</span>
      <span class="tiny muted">${fin}/${rd.length} ${t('done', '已学完')}${wkFinished(wk) ? ' ✓' : ` · ${t('left on your list', '还要听')} ${left} h`}</span></span></summary>`;
  };
  const wkTools = wk => {
    const nQ = wkReady(wk).reduce((s, l) => s + (l.nq ?? quizzesOf(DOC.lessons[l.id]).length), 0);
    const due = cardsDue(wk), hasCards = !!((DOC.cards || {})[wk] || []).length;
    const bm = briefOf(wk);
    const chip = (attrs, label) => `<button ${attrs}>${label}</button>`;
    const nZ = ((DOC.index.quiz || {})[wk]) || 0, zOk = nZ ? Object.values(store.get('quiz:w' + String(wk).padStart(2, '0'), {}).ans || {}).filter(x => x && x.ok).length : 0;
    const quizRow = nZ ? `<div class="cls-plan cls-quizrow"><div class="cls-plan-row"><button class="main" data-quiz="${wk}"><span class="n">?</span><span class="lab">${t('Detailed quiz', '详细测验')} <small>${nZ} ${t('questions, by topic, every answer explained', '题，按主题分组，每题有讲解')}</small></span><span class="meta">${zOk ? `${zOk} / ${nZ}` : t('new', '新')}</span></button></div></div>` : '';
    const SCs = ((DOC.index.cases || {})[wk]) || [], scDone = SCs.filter(c => store.get('case:' + c.id + ':best', null)).length;
    // Play & learn (边学边玩): the weekend's sticker drill (src/drill.js), shown when the head index says the weekend ships one
    const DRm = (DOC.index.drill || {})[wk], drSeen = DRm ? Object.keys(store.get('drill:w' + String(wk).padStart(2, '0'), {}).seen || {}).length : 0;
    const drillRow = DRm ? `<div class="cls-plan cls-quizrow"><div class="cls-plan-row"><button class="main" data-lab="drill${wk}"><span class="n ddx-n"></span><span class="lab">Play &amp; learn · 边学边玩 <small>${t(`${DRm.cards} sticker cards · 10 questions a round, about 3 min`, `${DRm.cards} 张贴纸卡 · 一轮 10 题，约 3 分钟`)}</small></span><span class="meta">${drSeen ? `${Math.min(drSeen, DRm.cards)} / ${DRm.cards}` : t('new', '新')}</span></button></div></div>` : '';
    const casesRow = SCs.length ? `<div class="cls-plan cls-quizrow"><div class="cls-plan-row"><button class="main" data-sc="${wk}"><span class="n">▶</span><span class="lab">${t('Full scenarios', '完整病例')} <small>${SCs.length} ${t('calls, every step is your choice', '个病例，每一步都由你选')}</small></span><span class="meta">${scDone ? `${scDone} / ${SCs.length}` : t('new', '新')}</span></button></div></div>` : '';
    const opts = [
      nQ ? chip(`data-test="${wk}"`, `${t('Test', '测验')} · ${nQ} ${t('Q', '题')} · ${Math.round(nQ * 0.35)} min`) : '',
      hasCards ? chip(`data-cards="${wk}"`, `${t('Flashcards', '闪卡')} · ${due}`) : '',
      bm && bm.school ? chip(`data-brief="${wk}" data-ch="school"`, `${t('School quiz', '学校小测')} · ${bm.school}`) : ''].filter(Boolean);
    if (!bm && !pathOf(wk)) return `<div class="cls-wk-tools">${drillRow}${quizRow}${casesRow}
      <div class="btn-row">${nQ ? `<button class="btn ghost" data-test="${wk}">${t('Test first', '先测后听')} · ${nQ} ${t('questions', '题')} · ~${Math.round(nQ * 0.35)} min</button>` : ''}
        ${hasCards ? `<button class="btn ghost" data-cards="${wk}">${t('Flashcards', '闪卡')} · ${due} ${t('due', '待复习')}</button>` : ''}</div>
      <div class="tiny muted" style="margin-top:6px">${t('Suggested week: Mon–Tue the readings · Wed the modules, and the case lesson before the live case · Thu–Fri the lab lessons · then test again and clear your flashcards.',
        '建议节奏：周一二阅读课 · 周三模块课，直播案例前先听案例课 · 周四五实操课 · 然后再测一次、把闪卡清完。')}</div>
    </div>`;
    if (pathOf(wk)) return `<div class="cls-wk-tools">${pathHTML(wk)}${drillRow}${quizRow}${casesRow}<div class="cls-plan-opt"><span class="k">${t('Companions', '配套')}</span>${[
      bm && bm.card !== false ? chip(`data-brief="${wk}" data-ch="card"`, t('Pass card', '必过卡')) : '', bm ? chip(`data-brief="${wk}"`, `${bookName(bm)} · ${bm.n} ${t('chapters', '章')}`) : '',
      bm && (bm.pdf || bm.pdfEn) ? chip(`data-brief="${wk}" data-ch="pdf"`, 'PDF') : '', ...opts].join('')}</div></div>`;
    // condensed weekend: two numbered steps (pass card, condensed book + PDF), then the optional extras as small chips.
    // A picture-textbook weekend (W7 on) has no pass card: the book is step 1 and the later steps move up one (o = -1).
    const o = bm.card !== false ? 0 : -1;
    return `<div class="cls-wk-tools"><div class="cls-plan">
      ${o ? '' : `<div class="cls-plan-row"><button class="main" data-brief="${wk}" data-ch="card"><span class="n">1</span><span class="lab">${t('Pass card', '必过卡')}</span><span class="meta">10 min</span></button></div>`}
      <div class="cls-plan-row"><button class="main" data-brief="${wk}"><span class="n">${2 + o}</span><span class="lab">${bookName(bm)} <small>${bm.n} ${t('chapters', '章')}</small></span><span class="meta">${S.lang === 'en' && bm.minEn ? bm.minEn : bm.min} min</span></button>
        ${bm.pdf || bm.pdfEn ? `<button class="side" data-brief="${wk}" data-ch="pdf">PDF</button>` : ''}</div>
      ${LABS[wk] ? `<div class="cls-plan-row"><button class="main" data-lab="${LABS[wk].id}"><span class="n">${3 + o}</span><span class="lab">${t(LABS[wk].en, LABS[wk].zh)} <small>${t(LABS[wk].sub, LABS[wk].subZh)}</small></span><span class="meta">${LABS[wk].min} min</span></button></div>` : ''}
      ${(CASES[wk] || []).map((c, i) => { const b = store.get('case:w' + String(wk).padStart(2, '0') + '-' + c.id + ':best', null); return `<div class="cls-plan-row"><button class="main" data-lab="${c.id}"><span class="n">${(LABS[wk] ? 4 : 3) + i + o}</span><span class="lab">${t(c.en, c.zh)} <small>${t(c.sub, c.subZh)}</small></span><span class="meta">${b ? `${b.ok}/${b.total}` : t('new', '新')}</span></button></div>`; }).join('')}
      ${opts.length ? `<div class="cls-plan-opt"><span class="k">${t('If you have time', '有时间再做')}</span>${opts.join('')}</div>` : ''}
    </div>${drillRow}${quizRow}${casesRow}</div>`;
  };
  // one obvious thing to do today, above everything else (she said the page had too much and she could not find things)
  const todayCard = () => {
    const P = pathOf(cur); if (P) { const sh = shortOn(cur), A = P.steps.filter(s => !sh || s.must), k = A.findIndex(s => !stepDone(s, cur)); if (k >= 0) { const s = A[k];
      return `<div class="card cls-today"><div class="k">${t('Do this one today', '今天就做这个')}</div><div class="row"><div><b>${t(esc(s.en), esc(s.zh))}</b><div class="tiny muted">${t('Weekend', '周末')} ${cur} · ${sh ? t('short route', '必做路线') : t('learning path', '学习路线')} ${k + 1} / ${A.length}${minsOf(s) ? ' · ' + Math.round(minsOf(s)) + ' min' : ''}</div></div><button class="btn" data-go="${esc(stepHash(s))}">${k === 0 ? t('Start', '开始') : t('Continue', '继续')} →</button></div></div>`; }
      // route finished: the numbers room is the five minutes a day that keeps it (new numbers each round)
      const lab = LABS[cur]; if (lab && isNum(lab.id)) { const d = new Date(), day = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
        if (!(store.get(numKey(lab.id), {}).days || {})[day]) return `<div class="card cls-today"><div class="k">${t('Today’s five minutes', '今天的 5 分钟')}</div><div class="row"><div><b>${t(lab.en, lab.zh)}</b><div class="tiny muted">${t('Weekend', '周末')} ${cur} · ${t(lab.sub, lab.subZh)} · ${t('new numbers every round', '每轮换新数字')}</div></div><button class="btn" data-lab="${lab.id}">${t('Start', '开始')} →</button></div></div>`; } }
    const c = Object.entries(CASES).flatMap(([wk, cs]) => cs.map(x => ({ ...x, wk: +wk }))).slice(-1)[0]; if (!c) return '';
    const b = store.get(`case:w${String(c.wk).padStart(2, '0')}-${c.id}:best`, null);
    return `<div class="card cls-today"><div class="k">${t('Do this one today', '今天就做这个')}</div><div class="row"><div><b>${t(c.en, c.zh)}</b><div class="tiny muted">${t('Weekend', '周末')} ${c.wk} · ${t(c.sub, c.subZh)}${b ? ` · ${t('best', '最好')} ${b.ok}/${b.total}` : ''}</div></div><button class="btn" data-lab="${c.id}">${b ? t('Run it again', '再跑一次') : t('Start', '开始')} →</button></div></div>`; };
  el.innerHTML = `
    <style>.cls-pr{display:inline-block;font-size:11px;font-weight:600;padding:1px 7px;border-radius:9px;margin-right:6px;vertical-align:1px}
      .pr-digest{background:#2563eb;color:#fff}.pr-core{background:#16a34a;color:#fff}.pr-deep{background:transparent;color:var(--muted,#888);border:1px solid currentColor}
      .cls-filter{display:flex;gap:6px;margin-top:10px;flex-wrap:wrap}.cls-filter .on{outline:2px solid currentColor}
      .cls-lesson .mast{color:#16a34a;border-color:#16a34a}</style>
    <a class="back-link" href="#/aet">← AET</a>
    ${todayCard()}
    <div class="card cls-intro">
      <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">
        <h2 style="margin:0">${ico('film')} ${esc(course.title)}</h2>
        <button class="btn ghost" id="lockBtn" style="margin-left:auto">${t('Lock', '锁定')}</button>
      </div>
      <div class="tiny">${ready} / ${all.length} ${t('lessons ready', '节已上线')} · ${done} ${t('finished', '节已学完')} · ${t('built', '更新')} ${esc(DOC.course.built || '')}</div>
      <details class="cls-how"><summary>${t('How this course works', '怎么用')}</summary>
      <p>Spoken lessons in English that follow the AET PCP program weekend by weekend: the week's online modules section by section, the assigned readings, the lab PPT topics and linked resources, the Wednesday cases and the lab skills — checked against the BCEHS clinical practice guidelines, with "module vs BCEHS vs the licensing exam" spelled out wherever they differ.</p>
      <p class="muted">${t('Subtitles show the teacher\'s words in English with the Chinese right underneath.', '课件和讲解都是英文；字幕同时显示英文和中文翻译。')}</p>
      <p class="muted" style="margin:8px 0 0">${t('Order each weekend: the Overview, then all the readings (required), then the online modules, then the lab and case lessons. To save time: tap "Test first" — the weekend\'s quiz questions, about 20 minutes — and the list then shows which lessons you can skip, skim or must hear. Lessons auto-continue to the next one, so a weekend can play like a podcast; the flashcards hold the numbers and rules to keep in your head.',
        '每个周末的顺序：先听「速览」，再把阅读课全部听完（必修），然后线上模块，最后实操和案例。省时间：点「先测后听」——做完这周所有随堂题（约 20 分钟），列表就会标出哪些课可以跳过、快听、必听。课会自动连播，一个周末可以像播客一样连着听；「闪卡」装的是要记住的数字和规则。')}</p>
      </details>
      <div class="cls-jump" aria-label="${t('Jump to a weekend', '跳到周末')}"><span class="tiny muted">${t('Weekend', '周末')}</span>
        ${weekends.map(wk => `<button data-jump="${wk}" class="${wkFinished(wk) ? 'fin' : ''}${wk === cur ? ' cur' : ''}">${wk}</button>`).join('')}
        <button class="btn ghost" id="foldAll">${t('Collapse all', '全部收起')}</button></div>
      <div class="cls-filter">
        <button class="btn ghost${mode === 'all' ? ' on' : ''}" data-filter="all">${t('All lessons', '全部课程')}</button>
        <button class="btn ghost${mode === 'core' ? ' on' : ''}" data-filter="core">${t('Overview + Core only', '只看速览 + 必听')}</button>
        <button class="btn ghost${mode === 'need' ? ' on' : ''}" data-filter="need">${t('Only what I still need', '只看还没学会的')}</button>
        <button class="btn ghost" id="drillBtn">${t('NEWS2 trainer', 'NEWS2 练习器')}</button>
        <button class="btn ghost" data-lab="ecg">${t('ECG lab', '心电图练习室')}</button>
        <button class="btn ghost" data-lab="${LABS[cur] && isNum(LABS[cur].id) ? LABS[cur].id : 'numbers'}">${t('Numbers room', '数字练习室')}</button>
        <button class="btn ghost" id="autoBtn" style="margin-left:auto">${t('Auto-continue', '自动连播')}: ${autoNext ? t('on', '开') : t('off', '关')}</button>
      </div>
    </div>
    ${weekends.map(wk => { const units = wkUnits(wk).map(u => {
      // lessons on the weekend's learning path are listed up there, not here — say so, instead of counting them as "hidden"
      const shown = u.lessons.filter(l => shows(l, u) && !onPath(l.id)), onP = u.lessons.filter(l => onPath(l.id)).length;
      if (!shown.length && !onP) return '';
      const coreMin = mins(u.lessons.filter(isCore)), allMin = mins(u.lessons), hidden = u.lessons.length - shown.length - onP;
      return `
      <div class="cls-unit">
        <h3>${esc(u.label)}</h3>
        <div class="tiny muted" style="margin:-4px 0 6px">${t('Core', '必听')} ${coreMin} h · ${t('all', '全部')} ${allMin} h${onP ? ` · ${onP} ${t('on the learning path above', '节在上面的学习路线里')}` : ''}${hidden ? ` · ${hidden} ${t('hidden by the filter', '节已按筛选隐藏')}` : ''}</div>
        <div class="list-wrap">
          ${shown.map(l => {
            const fin = isDone(l), r = testOf(l);
            const badge = !l.ready ? t('Soon', '待上线') : fin ? t('Done', '已学完') : mastered(l) ? t('Mastered', '已掌握') : t('Open', '上课');
            const tested = r && !fin ? `<span class="tiny"> · ${t('test', '测验')} ${r.r}/${r.n}${r.r === r.n ? (isReadingsUnit(u) ? ' · ' + t('reading: still on your list', '阅读课仍需听完') : ' · ' + t('skip or skim', '可跳过或快听')) : r.r ? ' · ' + t('skim at 1.3×', '可 1.3 倍速快听') : ' · ' + t('listen', '必听')}</span>` : '';
            return `<button class="list-item cls-lesson${fin ? ' done' : ''}" ${l.ready ? `data-l="${l.id}"` : 'disabled'}>
              <span>${prTag(l)}${esc(l.title)}<div class="tiny">${l.ready ? (l.miniMin ? `${t('Story', '故事版')} ${l.miniMin} min · ` : '') + l.minutes + ' min' : t('coming soon', '即将上线')}${tested}</div></span>
              <span class="tag-count${mastered(l) && !fin ? ' mast' : ''}">${badge}</span></button>`;
          }).join('')}
        </div>
      </div>`;
    }).join('');
      const body = briefOf(wk) ? `<div class="cls-ref"><div class="cls-ref-h">${t('Reference lessons — if you have time', '参考课程 · 有时间再上')} · ${wkReady(wk).filter(l => !onPath(l.id)).length} ${t('lessons', '节')} · ${mins(wkReady(wk).filter(l => !onPath(l.id)))} h</div>${units}</div>` : units;
      return `<details class="cls-wkd" data-wk="${wk}" id="wk${wk}"${isOpen(wk) ? ' open' : ''}>` + wkSummary(wk) + wkTools(wk) + body + `</details>`; }).join('')}`;
  el.querySelectorAll('[data-l]').forEach(b => b.onclick = () => { location.hash = '#/aet/class?l=' + b.dataset.l; });
  el.querySelectorAll('[data-go]').forEach(b => b.onclick = () => { location.hash = b.dataset.go; });
  el.querySelectorAll('[data-short]').forEach(b => b.onclick = () => { const [wk, on] = b.dataset.short.split(':'), y = window.scrollY;
    store.set('path:short:' + wk, on === '1'); drawCourse(el); window.scrollTo(0, y); });
  const saveOpen = (wk, open) => { const st = store.get('wkOpen', {}); st[wk] = open; store.set('wkOpen', st); };
  el.querySelectorAll('details.cls-wkd').forEach(d => d.addEventListener('toggle', () => saveOpen(d.dataset.wk, d.open)));
  el.querySelectorAll('[data-brief]').forEach(b => b.onclick = () => { location.hash = `#/aet/class?brief=${b.dataset.brief}` + (b.dataset.ch ? '&ch=' + b.dataset.ch : ''); });
  el.querySelectorAll('[data-lab]').forEach(b => b.onclick = () => { location.hash = '#/aet/class?lab=' + b.dataset.lab; });
  el.querySelectorAll('[data-jump]').forEach(b => b.onclick = () => {
    const d = el.querySelector('#wk' + b.dataset.jump);
    d.open = true; saveOpen(b.dataset.jump, true);
    d.scrollIntoView({ behavior: 'smooth', block: 'start' });
  });
  el.querySelector('#foldAll').onclick = () => {
    const st = {}; el.querySelectorAll('details.cls-wkd').forEach(d => { d.open = false; st[d.dataset.wk] = false; });
    store.set('wkOpen', st);
  };
  // back from a lesson: land on it, not on the top of a long list
  if (backFrom) {
    const b = el.querySelector(`details[open] [data-l="${backFrom}"]`);
    if (b) b.scrollIntoView({ block: 'center' });
    backFrom = null;
  }
  el.querySelectorAll('[data-test]').forEach(b => b.onclick = () => { location.hash = '#/aet/class?test=' + b.dataset.test; });
  el.querySelectorAll('[data-quiz]').forEach(b => b.onclick = () => { location.hash = '#/aet/class?quiz=' + b.dataset.quiz; });
  el.querySelectorAll('[data-sc]').forEach(b => b.onclick = () => { location.hash = '#/aet/class?sc=' + b.dataset.sc; });
  el.querySelectorAll('[data-cards]').forEach(b => b.onclick = () => { location.hash = '#/aet/class?cards=' + b.dataset.cards; });
  el.querySelectorAll('[data-filter]').forEach(b => b.onclick = () => { store.set('filter', b.dataset.filter); drawCourse(el); });
  el.querySelector('#drillBtn').onclick = () => { location.hash = '#/aet/class?drill=news2'; };
  el.querySelector('#autoBtn').onclick = () => { store.set('autoNext', !store.get('autoNext', true)); drawCourse(el); };
  el.querySelector('#lockBtn').onclick = () => { lock(); renderAetClass(el, 'class', {}); };
}

/* ---------------- 精讲: the weekend's pass card, condensed chapters, the school's quiz points and the PDF ---------------- */
// Built from D:\Claude\aet-class\condensed\wNN\ (EMALB answers first; school/BCEHS differences as flags). Chapter HTML is
// shipped inside the weekend part and rendered under .cls-book; "read" marks live in localStorage like lesson progress.
function drawBrief(el, wk, ch) {
  const B = (DOC.briefs || {})[wk];
  const back = `<a class="back-link" href="#/aet/class">← ${t('All lessons', '全部课程')}</a>`;
  if (!B) { el.innerHTML = `${back}<div class="card"><h2>${t('Condensed book', '精讲')} · ${t('Weekend', '周末')} ${wk}</h2><p class="muted">${t('Being prepared.', '制作中。')}</p></div>`; return; }
  const chaps = B.chapters, card = chaps.find(c => c.id === 'ch-card'), rest = chaps.filter(c => c.id !== 'ch-card');
  // the list follows the site language (every chapter carries its English title)
  const ttl = c => S.lang === 'en' && c.en ? esc(c.en) : S.lang === 'both' && c.en ? `${esc(c.title)}<div class="tiny" style="margin-top:2px">${esc(c.en)}</div>` : esc(c.title);
  const kick = c => S.lang === 'zh' ? esc(c.k) : esc(c.k.replace(/第 (\d+) 周末 · 精讲 (\d+)/, 'Weekend $1 · Chapter $2').replace(/第 (\d+) 周末 · 第 (\d+) 章/, 'Weekend $1 · Chapter $2').replace(/第 (\d+) 周末 · 必过卡/, 'Weekend $1 · Pass card').replace(/第 (\d+) 周末 · 附录/, 'Weekend $1 · Appendix'));
  // the chapter prose exists in Chinese (html) and, where written, as an English edition (htmlEn, condensed/wNN/en/):
  // English interface → English edition; Chinese → Chinese; bilingual → Chinese with a 中文 / English switch above the
  // text (the student's choice is kept; nothing is hidden by itself). A chapter without an English edition shows Chinese.
  const hasEn = c => !!c.htmlEn;
  const mins = c => S.lang === 'en' && c.minEn ? c.minEn : c.min;
  const bothEn = S.lang === 'both' && store.get('briefLang', 'zh') === 'en';
  // a picture textbook's chapters carry <img src="img/<hash>.jpg">: the lesson illustrations in aet-class-data
  const body = c => (hasEn(c) && (S.lang === 'en' || bothEn) ? c.htmlEn : c.html).replace(/(<img[^>]*\ssrc=")img\//g, '$1' + dataBase + 'img/').replace(/<img /g, '<img loading="lazy" ');
  const pic = !!B.pic, pdfTag = pic ? '图解教科书' : '精讲';
  const readKey = 'brief:' + wk + (B.ed ? ':' + B.ed : ''), read = store.get(readKey, {});   // B.ed: a new edition of the weekend's book starts with no chapter marked read
  const keyOf = c => c.id === 'ch-card' ? 'card' : c.id;
  const go = c => { location.hash = `#/aet/class?brief=${wk}` + (c ? '&ch=' + c : ''); };
  const chip = (id, label, cur) => `<button data-go="${id}" class="${cur === id ? 'cur' : read[id] ? 'read' : ''}">${label}</button>`;
  const nav = cur => `<div class="cls-book-nav">${chip('', t('Contents', '目录'), cur)}${card ? chip('card', t('Pass card', '必过卡'), cur) : ''}${rest.map((c, i) => chip(c.id, String(i + 1), cur)).join('')}${B.school && B.school.length ? chip('school', t('School quiz', '学校小测'), cur) : ''}</div>`;
  // the PDFs: one per edition (wNN-brief.bin Chinese, wNN-brief-en.bin English); the site language picks the button,
  // bilingual mode offers both. The first [data-pdf] button is what the weekend list's PDF chip (ch=pdf) presses.
  const pdfBtns = () => {
    const zh = B.pdf ? `<button class="btn ghost" data-pdf="${B.pdf}" data-tag="${pdfTag}">${S.lang === 'both' ? '下载 PDF（中文）' : t('Download PDF', '下载 PDF')}</button>` : '';
    const en = B.pdfEn ? `<button class="btn ghost" data-pdf="${B.pdfEn}" data-tag="condensed-EN">${S.lang === 'both' ? 'Download PDF (English)' : t('Download PDF', '下载 PDF')}</button>` : '';
    // the printable practice workbook (wNN-workbook.bin): strips at true paper scale, printed at 100 % and measured with a ruler
    const wb = B.workbook ? `<button class="btn ghost" data-pdf="${B.workbook}" data-tag="ECG-workbook">${t('ECG practice workbook (print at 100 %, measure with a ruler)', '心电图练习册（100 % 打印，拿尺子量）')}</button>` : '';
    return (S.lang === 'en' ? (en || zh) : S.lang === 'zh' ? (zh || en) : zh + en) + wb;
  };
  const wire = () => {
    el.querySelectorAll('[data-go]').forEach(b => b.onclick = () => go(b.dataset.go));
    el.querySelectorAll('[data-pdf]').forEach(p => p.onclick = () => downloadBrief(wk, p.dataset.pdf, p, p.dataset.tag));
  };
  window.scrollTo({ top: 0, behavior: 'instant' });   // html has scroll-behavior: smooth; a new page must start at the top
  if (!ch || ch === 'pdf') {                                                   // contents page
    const total = rest.reduce((s, c) => s + mins(c), 0), done = rest.filter(c => read[c.id]).length;
    el.innerHTML = `${back}<div class="card"><h2>${t('Weekend', '周末')} ${wk} · ${pic ? t('Picture textbook', '图解教科书') : t('Condensed book', '精讲版')}</h2>
      <p class="muted">${pic ? t('Each chapter follows one patient: pictures with numbered notes, worked examples, then a short list to remember. Written in Chinese with the English terms beside them.', '每一章跟着一个病人：看图讲道理，配例题，最后是「记住这几件事」。') : t('Everything this weekend tests, with the EMALB answer first; the full lessons stay under the weekend as reference.', '这个周末会考的都在这里，答案以 EMALB 为准；完整课程折在周末下面当参考，有时间再上。')}</p>
      <p class="tiny muted">${card ? `${t('Pass card', '必过卡')} ~10 min · ` : ''}${rest.length} ${t('chapters', '章')} ~${total} min · ${t('read', '已读')} ${done}/${rest.length}</p>
      ${nav('')}
      <div class="list-wrap">
        ${card ? `<button class="list-item${read.card ? ' done' : ''}" data-go="card"><span><b>${ttl(card)}</b><div class="tiny">${kick(card)} · ~10 min</div></span><span class="tag-count">${read.card ? t('Read', '已读') : t('Open', '打开')}</span></button>` : ''}
        ${rest.map(c => `<button class="list-item${read[c.id] ? ' done' : ''}" data-go="${c.id}"><span>${ttl(c)}<div class="tiny">${kick(c)} · ${mins(c)} min</div></span><span class="tag-count">${read[c.id] ? t('Read', '已读') : t('Open', '打开')}</span></button>`).join('')}
      </div>
      <div class="btn-row" style="margin-top:10px">
        ${pdfBtns()}
        ${B.school && B.school.length ? `<button class="btn ghost" data-go="school">${t('School quiz points', '学校小测要点')} · ${B.school.length} · ${t('optional', '可选')}</button>` : ''}
        <button class="btn ghost" id="briefTest">${t('Test', '测验')} · ${t('optional', '可选')}</button>
        <button class="btn ghost" id="briefCards">${t('Flashcards', '闪卡')} · ${t('optional', '可选')}</button>
        ${LABS[wk] ? `<button class="btn secondary" data-lab="${LABS[wk].id}">${t(LABS[wk].en, LABS[wk].zh)}</button>` : ''}${(CASES[wk] || []).map(c => `<button class="btn secondary" data-lab="${c.id}">${t(c.en, c.zh)}</button>`).join('')}
      </div></div>`;
    wire();
    el.querySelector('#briefTest').onclick = () => { location.hash = '#/aet/class?test=' + wk; };
    el.querySelectorAll('[data-lab]').forEach(b => b.onclick = () => { location.hash = '#/aet/class?lab=' + b.dataset.lab; });
    el.querySelector('#briefCards').onclick = () => { location.hash = '#/aet/class?cards=' + wk; };
    if (ch === 'pdf') { const p = el.querySelector('[data-pdf]'); if (p) p.click(); }
    return;
  }
  if (ch === 'school') {
    const groups = [...new Set(B.school.map(q => q.m))];
    el.innerHTML = `${back}<div class="card"><h2>${t('School quiz points', '学校小测要点')} · ${t('Weekend', '周末')} ${wk}</h2>
      <p class="muted">${t("The school's knowledge-check points for this weekend's modules, as question → answer. Optional; tap a question to see the answer.", '学校这周末各模块知识检查的题点，题 → 答案。可选；点题看答案。')}</p>${nav('school')}
      ${groups.map(g => `<h3>${esc(g)}</h3>` + B.school.filter(q => q.m === g).map(q => `<details class="cls-qa"><summary>${esc(q.q)}</summary><p>${esc(q.a)}</p></details>`).join('')).join('')}</div>`;
    read.school = true; store.set(readKey, read);
    wire(); return;
  }
  const k = chaps.findIndex(c => keyOf(c) === ch);
  if (k < 0) { go(''); return; }
  const c = chaps[k], prev = chaps[k - 1], next = chaps[k + 1], key = keyOf(c);
  const sw = S.lang === 'both' && hasEn(c) ? `<div class="cls-book-lang"><button data-blang="zh" class="${bothEn ? '' : 'cur'}">中文</button><button data-blang="en" class="${bothEn ? 'cur' : ''}">English</button></div>` : '';
  const note = S.lang === 'en' && !hasEn(c) ? `<p class="tiny muted">${pic ? t('This book is written in Chinese, with the English terms beside them.', '') : t('This chapter is in Chinese for now; its English edition is being written.', '')}</p>` : '';
  el.innerHTML = `${back}<div class="card">${nav(key)}${sw}${note}<div class="cls-book">${body(c)}</div>
    <div class="btn-row" style="margin-top:14px">
      ${prev ? `<button class="btn ghost" data-go="${keyOf(prev)}">← ${S.lang === 'en' && prev.en ? esc(prev.en) : esc(prev.title)}</button>` : ''}
      <button class="btn" id="markRead">${read[key] ? t('Read ✓', '已读 ✓') : t('Mark as read', '标记已读')}${next ? ' → ' + t('next', '下一章') : ''}</button>
    </div></div>`;
  wire();
  el.querySelectorAll('[data-blang]').forEach(b => b.onclick = () => { store.set('briefLang', b.dataset.blang); drawBrief(el, wk, ch); });
  el.querySelector('#markRead').onclick = () => { read[key] = true; store.set(readKey, read); go(next ? keyOf(next) : ''); };
}
// the PDF is one more encrypted file in the audio repo (wNN-brief.bin, wNN-brief-en.bin): fetch, decrypt in memory, hand
// the browser a blob; `tag` names the saved file (AET-W3-精讲.pdf / AET-W3-condensed-EN.pdf)
async function downloadBrief(wk, name, btn, tag = '精讲') {
  btn.disabled = true; const label = btn.textContent; btn.textContent = t('Decrypting…', '解密中…');
  try {
    let r = null;
    for (const b of audioBases(name)) { r = await fetch(b + name).catch(() => null); if (r && r.ok) break; }
    if (!r || !r.ok) throw new Error('pdf');
    const buf = new Uint8Array(await r.arrayBuffer());
    const plain = await crypto.subtle.decrypt({ name: 'AES-GCM', iv: buf.slice(0, 12) }, KEY, buf.slice(12));
    const url = URL.createObjectURL(new Blob([plain], { type: 'application/pdf' }));
    const a = document.createElement('a'); a.href = url; a.download = `AET-W${wk}-${tag}.pdf`; a.target = '_blank'; a.rel = 'noopener';
    document.body.appendChild(a); a.click(); a.remove();
    btn.textContent = label; btn.disabled = false;
    if (!btn.nextElementSibling || !btn.nextElementSibling.matches('a')) btn.insertAdjacentHTML('afterend', ` <a class="tiny" href="${url}" target="_blank" rel="noopener">${t('Open in a new tab', '在新标签页打开')}</a>`);
  } catch { btn.textContent = t('Could not load the PDF', 'PDF 加载失败'); }
}

/* ---------------- test first: the weekend's own quiz questions, then a skip / skim / listen verdict per lesson ---------------- */
function drawTest(el, wk) {
  const units = DOC.index.units.filter(u => wkOf(u) === wk);
  const items = [];
  for (const u of units) for (const l of u.lessons.filter(l => l.ready)) {
    const qs = quizzesOf(DOC.lessons[l.id]);
    qs.forEach((s, k) => items.push({ lid: l.id, title: l.title, reading: isReadingsUnit(u), last: k === qs.length - 1, n: qs.length, s }));
  }
  if (!items.length) { location.hash = '#/aet/class'; return; }
  const key = 'testrun:' + wk;
  let run = store.get(key, { i: 0, got: {} });          // got[lid] = right answers so far in this run
  const $ = id => el.querySelector('#' + id);

  function finish() {
    const rows = [];
    for (const u of units) for (const l of u.lessons.filter(l => l.ready)) {
      const n = quizzesOf(DOC.lessons[l.id]).length, r = run.got[l.id] || 0;
      if (n) rows.push({ l, u, r, n });
    }
    const grp = (f, label, hint) => {
      const xs = rows.filter(f); if (!xs.length) return '';
      return `<h3>${label} <span class="tiny muted">(${xs.length})</span></h3><p class="tiny muted">${hint}</p><div class="list-wrap">` +
        xs.map(x => `<button class="list-item" data-l="${x.l.id}"><span>${esc(x.l.title)}<div class="tiny">${x.r}/${x.n} · ${x.l.minutes} min</div></span><span class="tag-count">${t('Open', '上课')}</span></button>`).join('') + `</div>`;
    };
    const listen = rows.filter(x => x.r === 0), skim = rows.filter(x => x.r > 0 && x.r < x.n), skip = rows.filter(x => x.r === x.n);
    const minutes = listen.reduce((s, x) => s + x.l.minutes, 0) + Math.round(skim.reduce((s, x) => s + x.l.minutes, 0) / 1.3) + skip.filter(x => isReadingsUnit(x.u)).reduce((s, x) => s + x.l.minutes, 0);
    el.innerHTML = `<a class="back-link" href="#/aet/class">← ${t('All lessons', '全部课程')}</a>
      <div class="card"><h2>${t('Weekend', '周末')} ${wk} · ${t('your listening plan', '你的听课计划')}</h2>
      <p class="muted">${t('From the test:', '按测验结果：')} ${listen.length} ${t('to listen', '节必听')}, ${skim.length} ${t('to skim', '节快听')}, ${skip.length} ${t('mastered', '节已掌握')} · ${t('about', '大约')} ${Math.round(minutes / 6) / 10} h ${t('instead of', '而不是')} ${mins(rows.map(x => x.l))} h.
      ${t('Mastered readings stay on your list (your rule: finish every reading); mastered module and lab lessons can be skipped.', '已掌握的阅读课仍留在清单里（你的规则：阅读课全部听完）；已掌握的模块和实操课可以跳过。')}</p>
      <div class="btn-row"><button class="btn" id="needBtn">${t('Show only what I still need', '只看还没学会的')}</button><button class="btn ghost" id="retake">${t('Retake the test', '重测')}</button></div></div>
      <div class="card">${grp(x => x.r === 0, t('Listen', '必听'), t('Both questions missed: hear the whole lesson.', '两题都错：整课听。'))}
      ${grp(x => x.r > 0 && x.r < x.n, t('Skim', '快听'), t('One missed: play it at 1.3× and watch for the point you missed.', '错一题：1.3 倍速听，注意错的那一点。'))}
      ${grp(x => x.r === x.n, t('Mastered', '已掌握'), t('All right: skip, or keep for revision.', '全对：可以跳过，或留作复习。'))}</div>`;
    el.querySelectorAll('[data-l]').forEach(b => b.onclick = () => { location.hash = '#/aet/class?l=' + b.dataset.l; });
  el.querySelectorAll('[data-go]').forEach(b => b.onclick = () => { location.hash = b.dataset.go; });
    $('needBtn').onclick = () => { store.set('filter', 'need'); location.hash = '#/aet/class'; };
    $('retake').onclick = () => { rows.forEach(x => store.set('test:' + x.l.id, null)); store.set(key, null); drawTest(el, wk); };
  }
  function show() {
    if (run.i >= items.length) { finish(); return; }
    const it = items[run.i], s = it.s;
    el.innerHTML = `<a class="back-link" href="#/aet/class">← ${t('All lessons', '全部课程')}</a>
      <div class="card cls-stage"><div class="cls-meta"><span>${t('Weekend', '周末')} ${wk} · ${t('test first', '先测后听')}</span><span>${run.i + 1} / ${items.length}</span></div>
      <div class="tiny muted">${esc(it.title)}</div>
      <h2>${esc(s.q)}</h2><div class="cls-opts">${s.options.map((o, k) => `<button class="cls-opt" data-k="${k}"><b>${'ABCD'[k]}</b><span>${esc(o)}</span></button>`).join('')}</div>
      <div id="tq"><p class="muted">${t('Tap an answer.', '点选答案。')}</p></div></div>`;
    el.querySelectorAll('.cls-opt').forEach(b => b.onclick = () => {
      const k = +b.dataset.k, right = k === s.answer;
      el.querySelectorAll('.cls-opt').forEach(x => { const kk = +x.dataset.k; x.disabled = true; if (kk === s.answer) x.classList.add('right'); else if (kk === k) x.classList.add('wrong'); });
      run.got[it.lid] = (run.got[it.lid] || 0) + (right ? 1 : 0);
      if (it.last) store.set('test:' + it.lid, { r: run.got[it.lid], n: it.n });
      run.i++; store.set(key, run);
      $('tq').innerHTML = `<p class="cls-explain"><b>${right ? t('Correct! ', '对！') : t('Not quite. ', '不对。')}</b>${esc(s.explain)}${s.explainZh ? `<br><span class="cls-zh">${esc(s.explainZh)}</span>` : ''}</p>
        <div class="btn-row"><button class="btn" id="nextQ">${run.i >= items.length ? t('See my plan', '看我的计划') : t('Next question', '下一题')}</button></div>`;
      $('nextQ').onclick = show; $('nextQ').focus();
    });
  }
  show();
}

/* ---------------- flashcards: the weekend's numbers and rules, Leitner boxes, a few minutes a day ---------------- */
function drawCards(el, wk) {
  const deck = (DOC.cards || {})[wk] || [];
  const $ = id => el.querySelector('#' + id);
  if (!deck.length) {
    el.innerHTML = `<a class="back-link" href="#/aet/class">← ${t('All lessons', '全部课程')}</a><div class="card"><h2>${t('Flashcards', '闪卡')} · ${t('Weekend', '周末')} ${wk}</h2><p class="muted">${t('Being prepared.', '制作中。')}</p></div>`;
    return;
  }
  let all = store.get('cardsAll:' + wk, false);
  const seen = new Set();                                // cards answered in this sitting (in "all" mode nothing is due-filtered)
  function queue() { return deck.map((c, k) => ({ c, k })).filter(x => !seen.has(x.k) && (all || cardState(wk, x.k).due <= today())); }
  function show() {
    const q = queue();
    if (!q.length) {
      if (all) { all = false; store.set('cardsAll:' + wk, false); }
      el.innerHTML = `<a class="back-link" href="#/aet/class">← ${t('All lessons', '全部课程')}</a><div class="card"><h2>${t('Flashcards', '闪卡')} · ${t('Weekend', '周末')} ${wk}</h2>
        <p class="muted">${t('Nothing due today. Cards come back after 1, 3 or 7 days depending on how well you knew them.', '今天没有要复习的卡。按掌握程度，卡会在 1、3 或 7 天后再出现。')}</p>
        <div class="btn-row"><button class="btn ghost" id="allBtn">${t('Go through all', '全部过一遍')} (${deck.length})</button></div></div>`;
      $('allBtn').onclick = () => { all = true; store.set('cardsAll:' + wk, true); show(); };
      return;
    }
    const { c, k } = q[0], st = cardState(wk, k);
    el.innerHTML = `<a class="back-link" href="#/aet/class">← ${t('All lessons', '全部课程')}</a>
      <div class="card cls-stage"><div class="cls-meta"><span>${t('Flashcards', '闪卡')} · ${t('Weekend', '周末')} ${wk}</span><span>${q.length} ${t('left', '张待复习')} · ${t('box', '盒')} ${st.box}</span></div>
      <h2>${esc(c.q)}</h2>${c.qZh ? `<p class="cls-zh muted">${esc(c.qZh)}</p>` : ''}
      <div id="ans" class="hidden"><div class="cls-body cls-card-a"><p><b>${esc(c.a)}</b></p>${c.aZh ? `<p class="cls-zh">${esc(c.aZh)}</p>` : ''}${c.src ? `<p class="tiny muted">${t('Source', '来源')}: ${esc(c.src)}</p>` : ''}</div>
        <div class="btn-row"><button class="btn" id="knew">${t('Knew it', '记得')}</button><button class="btn ghost" id="missed">${t("Didn't", '没记住')}</button></div></div>
      <div class="btn-row" id="rev"><button class="btn" id="flip">${t('Show answer', '看答案')}</button>${all ? '' : `<button class="btn ghost" id="allBtn">${t('All cards', '全部卡')}</button>`}</div></div>`;
    $('flip').onclick = () => { $('ans').classList.remove('hidden'); $('rev').classList.add('hidden'); };
    const allB = $('allBtn'); if (allB) allB.onclick = () => { all = true; store.set('cardsAll:' + wk, true); show(); };
    $('knew').onclick = () => { const box = Math.min(3, st.box + 1); store.set(`card:${wk}:${k}`, { box, due: today() + [0, 1, 3, 7][box] }); seen.add(k); show(); };
    $('missed').onclick = () => { store.set(`card:${wk}:${k}`, { box: 1, due: today() + 1 }); seen.add(k); show(); };
  }
  if (all && !queue().length) { all = false; store.set('cardsAll:' + wk, false); }
  show();
}

/* ---------------- interactive labs: a weekend's hands-on learning session (Weekend 3: the ECG lab) ---------------- */
const LABS = { 3: { id: 'ecg', en: 'ECG lab', zh: '心电图练习室', sub: '7 steps, drawn on real strips', subZh: '7 步，全画在真条带上', min: 60 },
  4: { id: 'numbers', en: 'Numbers room', zh: '数字练习室', sub: '8 questions, you type the number', subZh: '8 题，自己打数字', min: 5 },
  5: { id: 'numbers5', en: 'Numbers room', zh: '数字练习室', sub: '8 questions, you type the number', subZh: '8 题，自己打数字', min: 5 } };
// the numbers room exists per weekend: lab id "numbers" is Weekend 4 (kept for old links), "numbers5" is Weekend 5
const isNum = id => /^numbers\d*$/.test(id || ''), numWk = id => +String(id).slice(7) || 4, numKey = id => 'num:w' + String(numWk(id)).padStart(2, '0');
// case levels (出车关卡): one patient, one decision at a time; she answers first, the teacher talks after (src/caselevel.js)
const CASES = { 3: [{ id: 'chestpain', file: './case-w03-chestpain.js?v=99', en: 'Chest pain call', zh: '胸痛出车', sub: '14 decisions, about 10 min', subZh: '14 个决定，约 10 分钟' }],
  4: [{ id: 'thigh', file: './case-w04-thigh.js?v=99', en: 'The thigh under the coil', zh: '钢卷下的大腿', sub: '16 decisions, about 12 min', subZh: '16 个决定，约 12 分钟' }],
  5: [{ id: 'checkout', file: './case-w05-checkout.js?v=99', en: 'The arrest at the checkout', zh: '收银台前的心跳骤停', sub: '18 decisions, about 14 min', subZh: '18 个决定，约 14 分钟' }] };
// learning path (classroom/paths.json → index.paths[wk]): the one order to take a weekend in; steps are lessons or labs/case levels
const pathOf = wk => ((DOC.index && DOC.index.paths) || {})[wk] || null;
const onPath = id => Object.values((DOC.index && DOC.index.paths) || {}).some(P => P.steps.some(s => s.id === id));
const stepHash = s => s.id ? '#/aet/class?l=' + s.id : '#/aet/class?lab=' + s.lab;
const stepDone = (s, wk) => s.id ? isDone({ id: s.id }) : s.lab === 'ecg' ? Object.keys(store.get('ecg:done', {})).length >= 7 : isNum(s.lab) ? (store.get(numKey(s.lab), {}).rounds || 0) >= 1 : !!store.get(`case:w${String(wk).padStart(2, '0')}-${s.lab}:best`, null);
const lessonMeta = id => DOC.index.units.flatMap(u => u.lessons).find(l => l.id === id);
// short route: when a path marks some steps `must`, she can take just those (default on: "I do not have the time").
// Nothing is hidden: the other steps stay listed with their titles, only quieter, and one tap shows the full route.
const hasMust = wk => { const P = pathOf(wk); return !!P && P.steps.some(s => s.must); };
const shortOn = wk => hasMust(wk) && store.get('path:short:' + wk, true);
const minsOf = s => { const m = s.id ? lessonMeta(s.id) : null; return +(s.min || (m ? (m.miniMin || m.minutes) : 0)) || 0; };
const pathPos = id => { for (const [wk, P] of Object.entries((DOC.index && DOC.index.paths) || {})) { const k = P.steps.findIndex(s => s.id === id); if (k >= 0) { const sh = shortOn(wk);
  return { wk: +wk, P, k, next: P.steps.slice(k + 1).find(s => !sh || s.must) || null }; } } return null; };
// where the player goes when a lesson ends: the next step of its path (a lesson, or a lab), else the next listed lesson
function nextTarget(id) { const p = pathPos(id); if (p) return p.next ? stepHash(p.next) + (p.next.id ? '&auto=1' : '') : null; const nx = nextLessonId(id); return nx ? '#/aet/class?l=' + nx + '&auto=1' : null; }
const pathHTML = wk => { const P = pathOf(wk); if (!P) return ''; const sh = shortOn(wk), hm = hasMust(wk), act = s => !sh || s.must;
  const A = P.steps.filter(act), next = P.steps.findIndex(s => act(s) && !stepDone(s, wk)), pos = next >= 0 ? A.indexOf(P.steps[next]) : -1;
  const tot = ss => Math.round(ss.reduce((a, s) => a + minsOf(s), 0)), M = P.steps.filter(s => s.must);
  // the two routes with their real minutes, so the choice is an honest one
  const toggle = hm ? `<div class="cls-short" role="group"><button class="${sh ? 'on' : ''}" data-short="${wk}:1">${t('Short route', '只走必做')} · ${M.length} ${t('steps', '步')} · ≈${tot(M)} min</button><button class="${sh ? '' : 'on'}" data-short="${wk}:0">${t('Everything', '全部')} · ${P.steps.length} ${t('steps', '步')} · ≈${tot(P.steps)} min</button></div>` : '';
  return `<div class="cls-path"><div class="cls-path-h"><span class="k">${t('Learning path', '学习路线')} · ${A.length} ${t('steps', '步')}</span><b>${t(esc(P.en), esc(P.zh))}</b>${next >= 0 ? `<button class="btn small" data-go="${esc(stepHash(P.steps[next]))}">${pos === 0 ? t('Start', '开始') : t('Continue', '继续')} ${pos + 1}/${A.length} →</button>` : `<span class="tiny">✓ ${sh ? t('short route done', '必做全部完成') : t('all done', '全部完成')}</span>`}${toggle}</div>
    ${P.steps.map((s, i) => { const d = stepDone(s, wk), m = s.id ? lessonMeta(s.id) : null, mins = s.min || (m ? (m.miniMin || m.minutes) : '');
      // the step's story label, then the lesson's own title underneath, so a lesson can still be found by what it covers
      // ("Peripheral IV and tibial IO…" under "Call 4 · the flat veins") — without it the IV lessons looked deleted
      const tag = !hm ? '' : s.must ? `<em class="cls-tag must">${s.id ? t('Must', '必听') : t('Must', '必做')}</em>` : sh ? `<em class="cls-tag">${t('Later', '有空再听')}</em>` : '';
      return `<div class="cls-plan-row"><button class="main${d ? ' done' : ''}${i === next ? ' next' : ''}${sh && !s.must ? ' opt' : ''}" data-go="${esc(stepHash(s))}"><span class="n">${d ? '✓' : i + 1}</span><span class="lab">${t(esc(s.en), esc(s.zh))}${tag}${m && m.title ? `<small class="ttl">${esc(m.title)}</small>` : ''}</span><span class="meta">${mins ? mins + ' min' : ''}</span></button></div>`; }).join('')}</div>`; };
const caseOf = id => Object.entries(CASES).flatMap(([wk, cs]) => cs.map(c => ({ ...c, wk: +wk }))).find(c => c.id === id);
async function drawQuiz(el, wk) {
  const QZ = (DOC.quizzes || {})[wk];
  if (!QZ) { location.hash = '#/aet/class'; return; }
  el.innerHTML = `<a class="back-link" href="#/aet/class">← ${t('All lessons', '全部课程')}</a><div class="card cls-stage"><h2>${t('Detailed quiz', '详细测验')} · ${t('Weekend', '周末')} ${wk}</h2>
    <p class="muted">${t(esc(QZ.title), esc(QZ.titleZh || QZ.title))}</p><div id="labHost">${t('Loading…', '加载中…')}</div></div>`;
  const { weekQuiz } = await import('./weekquiz.js?v=99');
  weekQuiz(el.querySelector('#labHost'), store, QZ, wk);
}
async function drawCases(el, wk, n) {
  const ALL = (DOC.cases || {})[wk];
  if (!ALL || !ALL.length) { location.hash = '#/aet/class'; return; }
  const S = n ? ALL.find(c => c.n === n) : null;
  if (S) {
    el.innerHTML = `<a class="back-link" href="#/aet/class?sc=${wk}">← ${t('All scenarios', '全部病例')}</a><div class="card cls-stage"><h2>${t(esc(S.title.en), esc(S.title.zh))}</h2>
      <p class="muted">${t('Full scenario', '完整病例')} ${n} / ${ALL.length} · ${t('Weekend', '周末')} ${wk} · ${t(esc(S.sub.en), esc(S.sub.zh))}</p>
      <div id="labHost">${t('Loading…', '加载中…')}</div></div>`;
    const { caseLevel } = await import('./caselevel.js?v=99');
    caseLevel(el.querySelector('#labHost'), store, S, { audio: audioURL });
    const nx = ALL.find(c => c.n === n + 1);
    if (nx) { const host = el.querySelector('#labHost'); new MutationObserver((m, o) => { const e = host.querySelector('.case-end .btn-row'); if (e && !e.querySelector('[data-scnext]')) {
      e.insertAdjacentHTML('afterbegin', `<a class="btn" data-scnext href="#/aet/class?sc=${wk}&n=${nx.n}">${t('Next scenario', '下一个病例')} →</a>`); } }).observe(host, { childList: true, subtree: true }); }
    return;
  }
  el.innerHTML = `<a class="back-link" href="#/aet/class">← ${t('All lessons', '全部课程')}</a><div class="card cls-stage"><h2>${t('Full scenarios', '完整病例')} · ${t('Weekend', '周末')} ${wk}</h2>
    <p class="muted">${t('One patient from the call to the hand-over. Every step is a choice; a wrong one shows what happens to the patient, then you choose again. Together they cover the whole weekend.',
      '一个病人，从接警到交接。每一步都由你选；选错了先看病人会怎样，再选一次。这几个病例合起来覆盖整个周末的内容。')}</p>
    <div class="cls-plan">${ALL.map(c => { const b = store.get('case:' + c.id + ':best', null), mid = store.get('case:' + c.id + ':state', null);
      return `<div class="cls-plan-row"><a class="main${b ? ' done' : ''}" href="#/aet/class?sc=${wk}&n=${c.n}"><span class="n">${b ? '✓' : c.n}</span><span class="lab">${t(esc(c.title.en), esc(c.title.zh))}<small class="ttl">${t(esc(c.sub.en), esc(c.sub.zh))}</small></span><span class="meta">${b ? `${b.ok}/${b.total}` : mid && mid.idx ? t('continue', '继续') : `${(c.steps || []).filter(x => ['choose', 'multi', 'order'].includes(x.kind)).length} ${t('steps', '步')}`}</span></a></div>`; }).join('')}</div></div>`;
}
async function drawLab(el, params) {
  const dm = /^drill(\d+)$/.exec(params.lab || '');
  if (dm) {   // Play & learn: the weekend's sticker drill, shipped in its vault part; stickers in aet-class-data/img/drill/wNN/
    const wk = +dm[1], w2 = String(wk).padStart(2, '0');
    await loadWeek(wk);
    const DR = (DOC.drills || {})[wk];
    if (!DR) { location.hash = '#/aet/class'; return; }
    el.innerHTML = `<a class="back-link" href="#/aet/class">← ${t('All lessons', '全部课程')}</a><div id="labHost"></div>`;
    const { drillLab } = await import('./drill.js?v=99');
    drillLab(el.querySelector('#labHost'), store, DR, { wk, img: id => `${dataBase}img/drill/w${w2}/${encodeURIComponent(id)}.webp` });
    return;
  }
  const c = caseOf(params.lab);
  if (c) {
    el.innerHTML = `<a class="back-link" href="#/aet/class">← ${t('All lessons', '全部课程')}</a><div class="card cls-stage"><h2>${t(c.en, c.zh)} · ${t('Weekend', '周末')} ${c.wk}</h2>
      <p class="muted">${t('One patient, one decision at a time. You answer first; the teacher talks after. A wrong answer shows what it does to the patient, then you choose again. What you miss comes back next time.',
        '一个病人，一次一个决定。你先答，老师后说。选错了先看病人会怎样，再选一次。没记住的下次开头再考。')}</p>
      <div id="labHost">${t('Loading…', '加载中…')}</div></div>`;
    const [{ caseLevel }, { LEVEL }] = await Promise.all([import('./caselevel.js?v=99'), import(c.file)]);
    caseLevel(el.querySelector('#labHost'), store, LEVEL, { audio: audioURL });
    return;
  }
  if (isNum(params.lab)) {
    el.innerHTML = `<a class="back-link" href="#/aet/class">← ${t('All lessons', '全部课程')}</a><div class="card cls-stage"><h2>${t('Numbers room', '数字练习室')} · ${t('Weekend', '周末')} ${numWk(params.lab)}</h2>
      <div id="labHost">${t('Loading…', '加载中…')}</div></div>`;
    const { numLab } = await import('./numlab.js?v=99');
    numLab(el.querySelector('#labHost'), store, numWk(params.lab));
    return;
  }
  el.innerHTML = `<a class="back-link" href="#/aet/class">← ${t('All lessons', '全部课程')}</a><div class="card cls-stage"><h2>${t('ECG lab', '心电图练习室')} · ${t('Weekend', '周末')} 3</h2>
    <p class="muted">${t('Seven short steps. Every idea is drawn on a real-scale strip, and every step ends in practice. Do them in order the first time; after that, jump to the drill.', '七个短步骤。每个概念都画在真实比例的条带上，每一步都以练习收尾。第一遍按顺序做；之后直接跳到训练。')}</p>
    <div id="labHost">${t('Loading…', '加载中…')}</div></div>`;
  const { ecgLab } = await import('./ecglab.js?v=99');
  ecgLab(el.querySelector('#labHost'), store, params, { audio: audioURL });
}

/* ---------------- NEWS2 trainer page (the same trainer sits inside the scoring lesson's practice slide) ---------------- */
function drawDrill(el) {
  el.innerHTML = `<a class="back-link" href="#/aet/class">← ${t('All lessons', '全部课程')}</a>
    <div class="card cls-stage"><h2>${t('NEWS2 trainer', 'NEWS2 练习器')}</h2>
    <p class="muted">${t('Row drill until the border numbers are automatic, then the patient drill until 10 in a row are right. Scored on the published NEWS2 chart that BCEHS uses.',
      '先用「单项练习」练到分界数字成条件反射，再用「整个病人」练到连续 10 个全对。按 BCEHS 使用的 NEWS2 官方评分表打分。')}</p>
    <div id="n2Host"></div></div>`;
  news2Drill(el.querySelector('#n2Host'), store);
}

/* ---------------- lesson player ---------------- */
// slide.ecg: the slide's picture is drawn by ecgstrip.js, so every box and interval is exact (an AI-drawn grid is not).
//   { id, seed, sec, win: [a, b] | { beat, before, after }, height, base, text, fixed: [overlays], marks: [{ at, ov: [overlays] }], caption, captionZh }
//   { twelve: pattern, seed, marks: true | [{ at, leads: [...] }] }      { heart: { on, at: { sa, av, v } } }
// marks get data-at, so the player reveals them with the narration like a visual's blocks; the ⤢ button switches to paper scale.
function ecgHTML(e) {
  if (!e) return '';
  if (Array.isArray(e)) return e.map(ecgHTML).join('');          // several strips stacked (e.g. the four AV blocks side by side)
  const cap = e.caption ? `<div class="ecg-cap">${t(esc(e.caption), esc(e.captionZh || e.caption))}</div>` : '';
  const dA = e.at != null ? ` data-at="${e.at}"` : '';            // the whole block appears when the narration reaches it
  if (e.torso) return `<div class="cls-ecg"${dA}>${torsoSVG({ mode: e.torso.mode || 'twelve', at: e.torso.at || null, show: e.torso.show || null, labels: { notch: t('sternal notch', '胸骨上切迹'), louis: t('Angle of Louis · 2nd rib', 'Louis 角 · 第 2 肋'), mcl: t('mid-clavicular', '锁骨中线'), aal: t('ant. axillary', '腋前线'), mal: t('mid-axillary', '腋中线'), right: t('patient’s RIGHT', '病人的右侧'), left: t('patient’s LEFT', '病人的左侧') } })}${cap}</div>`;
  if (e.map) return `<div class="cls-ecg"${dA}><div class="ecg-l12 names">${LAYOUT.flat().map(L => { const w = wallOf(L), W = WALLS[w], c = W ? W.color : 'var(--line-strong)', d = e.map.at && W && e.map.at[w] != null ? ` data-at="${e.map.at[w]}"` : '';
    return `<div style="border-color:${c};color:${c}"${d}>${L}<small>${W ? t(W.en, W.zh) + (e.map.artery ? ' · ' + W.artery : '') : t('cavity', '心腔')}</small></div>`; }).join('')}</div>${cap}</div>`;
  if (e.heart) return `<div class="cls-ecg"${dA}>${heartSVG({ on: e.heart.on || '', at: e.heart.at || null, labels: { ra: t('Right atrium', '右心房'), la: t('Left atrium', '左心房'), rv: t('Right ventricle', '右心室'), lv: t('Left ventricle', '左心室'), purk: t('Purkinje 20–40', '浦肯野 20–40') } })}${cap}</div>`;
  const uniform = svg => svg.replace(/ preserveAspectRatio="none"/, ' preserveAspectRatio="xMidYMid meet"').replace(/ style="[^"]*"/, ' style="width:100%;height:auto"');
  if (e.twelve) {
    const E = make12(e.twelve, e.seed || 1);
    const atOf = L => { const m = Array.isArray(e.marks) ? e.marks.find(x => x.leads && x.leads.includes(L)) : null; return m ? m.at : null; };
    return `<div class="cls-ecg"${dA}><div class="ecg-l12">${LAYOUT.flat().map(L => { const ld = E.leads.find(x => x.id === L), st = E.pat.st[L] || 0, at = atOf(L), mark = e.marks === true || at != null, cls = st >= 1 ? 'up' : st <= -0.8 ? 'down' : '', d = at != null ? ` data-at="${at}"` : '';
      let svg = stripSVG(ld, { pxPerMm: 2.6, heightMm: 36, baseMm: 20, label: L, fit: true });
      if (mark && st) svg = svg.replace('</svg>', `<g class="ovl"${d}>${overlaysSVG(ld, { heightMm: 36, baseMm: 20, overlays: [{ type: 'baseline' }, { type: 'j', n: 9 }] })}</g></svg>`);
      return `<div class="tile">${svg}${mark && cls ? `<span class="frame ${cls}"${d}></span><span class="st"${d}>${st > 0 ? '↑' : '↓'} ${Math.abs(st).toFixed(1)} mm</span>` : ''}</div>`; }).join('')}</div>${cap}</div>`;
  }
  const strip = e.custom ? customStrip(e.custom.beats.map(b => beat(b)), [], e.custom.sec || 2, e.seed || 1) : makeStrip(e.id || 'nsr', e.seed || 1, e.sec || 6);
  let win = e.win;
  if (win && !Array.isArray(win)) { const b = strip.beats.filter(x => !x.dropped && !x.pOnly && x.t0 >= 0.05)[win.beat ?? 1]; win = b ? [Math.max(0, b.t0 - (win.before ?? 0.4)), b.t0 + (win.after ?? 0.6)] : undefined; }
  const o = { pxPerMm: 4, heightMm: e.height || 34, baseMm: e.base || 18, textMm: e.text || (win && win[1] - win[0] < 2 ? 1.6 : 2.6), win, overlays: e.fixed || [], label: e.label || '' };   // 34 mm tall: a QRS bracket's label (at -1.0 mV) stays inside
  const W = (win ? win[1] - win[0] : strip.sec) * 25;
  let svg = uniform(stripSVG(strip, o));
  const groups = (e.marks || []).map(m => `<g class="ovl" data-at="${m.at}">${overlaysSVG(strip, { ...o, overlays: m.ov || [] })}</g>`).join('');
  svg = svg.replace('</svg>', groups + '</svg>');
  return `<div class="cls-ecg"${dA}><div class="ecg-wrap zoomable" style="--zw:${Math.round(W * 4.6)}px"><button class="ecg-zoom" type="button" title="zoom">⤢</button><div class="ecg-svg">${svg}</div></div>${cap}</div>`;
}
// The school's own videos, articles and module pages a lesson teaches from (lesson.links / slide.links):
// {label, url, kind: video | article | module | page, note?}. Module pages open in the student's own Moodle / AET University login.
// kind "todo" = something the school counts as done (a Moodle module, form or file; an AET University course or quiz):
// shown first, with a checkbox the student ticks herself (kept on this device under todo:<label>).
function linksHtml(list) {
  const KIND = { todo: t('TO DO', '要做'), video: t('Video', '视频'), article: t('Article', '文章'), module: t('School module', '学校模块'), page: t('Page', '网页') };
  const row = x => x.kind === 'todo'
    ? `<li class="cls-todo"><label><input type="checkbox" data-todo="${esc(x.label)}" ${store.get('todo:' + x.label, false) ? 'checked' : ''}/> <b>${KIND.todo}</b> <a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.label)}</a></label> <span class="tiny muted">${x.note ? esc(x.note) : ''}</span></li>`
    : `<li><a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.label)}</a> <span class="tiny muted">${KIND[x.kind] || ''}${x.note ? ' · ' + esc(x.note) : ''}</span></li>`;
  const todos = list.filter(x => x.kind === 'todo'), rest = list.filter(x => x.kind !== 'todo');
  return (todos.length ? `<p class="tiny muted" style="margin:6px 0 0">${t('The school records these — tick them off as you finish them there.', '学校会记录这些完成情况——在那边做完就在这里打勾。')}</p>` : '') +
    `<ul class="cls-links">` + todos.map(row).join('') + rest.map(row).join('') + `</ul>`;
}
function wireTodos(el) {
  el.querySelectorAll('input[data-todo]').forEach(c => c.onchange = () => store.set('todo:' + c.dataset.todo, c.checked));
}

// Text language of everything on screen and in the subtitles: 'en' | 'zh' | 'both', the 中 / EN / 中英 switch at the
// top right. Story slides carry both languages as <span class="l-en">/<span class="l-zh">; CSS on #view[data-tl] shows
// the one(s) asked for. The narration is always English.
const TL = () => store.get('tl', 'both');
const tlSwitch = () => `<div class="cls-tl" role="group" aria-label="Text language">${[['zh', '中'], ['en', 'EN'], ['both', '中英']]
  .map(([k, l]) => `<button data-tl="${k}" class="${TL() === k ? 'on' : ''}">${l}</button>`).join('')}</div>`;
const two = (en, zh, inl) => zh ? `<span class="l-en">${esc(en)}</span><span class="l-zh${inl ? ' inl' : ''}">${esc(zh)}</span>` : esc(en);

// A lesson can carry a story micro-lesson (L0.mini: ~7 min, English narration in a natural voice, picture slides, a call
// story to open and a question every few pages). It plays by default; the full lesson stays one tap away. Progress
// (pos, answers) is kept per version; "done" and auto-continue use the lesson's own id either way.
async function drawLesson(el, L0, autoStart) {
  const story = !!L0.mini && store.get('lessonMode', 'story') === 'story';
  store.set('lastWk', wkOfId(L0.id)); backFrom = L0.id;          // the list opens this weekend and lands on this lesson
  const L = story ? { ...L0, id: L0.id + '~mini', title: L0.mini.title, titleZh: L0.mini.titleZh, minutes: L0.mini.minutes || '~7', slides: L0.mini.slides } : L0;
  const baseId = L0.id;
  const answers = store.get(L.id + ':ans', {});
  const links = L.links || [];
  const linksHead = t('From the school: videos, articles and modules', '学校的视频、文章和模块');
  const quizzes = L.slides.filter(s => s.kind === 'quiz').length;
  let i = 0, playing = false, speedIx = store.get('speed', 0), timer = null, playToken = 0;
  // skill slides (s.dia, s.guess, s.ask → src/skilldia.js): she guesses on the drawing before the teacher explains,
  // and the last slide ends in numbers she types. answers['g' + i] = her pick ('-' = skipped), answers['a' + i + '_' + j] = a typed number
  let cueDone = -1;
  const guessOf = s => (s && s.kind !== 'quiz' && s.guess && GUESS[s.guess]) || null;
  const pend = k => !!guessOf(L.slides[k]) && answers['g' + k] == null;
  const askGet = k => j => answers['a' + k + '_' + j];

  el.innerHTML = `
    <a class="back-link" href="#/aet/class">← ${t('All lessons', '全部课程')}</a>
    <section class="card cls-start" id="clsStart">
      <div class="cls-start-top"><div class="cls-kicker">${esc(L.book)}</div>${tlSwitch()}</div>
      <h2>${two(L.title, L.titleZh)}</h2>
      ${(() => { const p = pathPos(baseId); return p ? `<div class="cls-path-pos">${t('Learning path', '学习路线')} ${p.k + 1} / ${p.P.steps.length} · ${t('then', '然后')}: ${p.next ? t(esc(p.next.en), esc(p.next.zh)) : t('the pass card and the test', '必过卡和测验')}</div>` : ''; })()}
      <ul class="muted">${story ? `<li>${two(`Story lesson: about ${L.minutes} minutes, ${L.slides.length} picture slides`, `故事版：约 ${L.minutes} 分钟，${L.slides.length} 页图示`)}</li>`
        : `<li>${two(`Full lesson: about ${L.minutes} minutes, ${L.slides.length} slides`, `完整版：约 ${L.minutes} 分钟，${L.slides.length} 页`)}</li>`}
        <li>${two(`${quizzes} quick questions along the way`, `${quizzes} 道随堂小题`)}</li>
        <li>${two('Top right: 中 / EN / 中英 switches the text on screen and the subtitles. The teacher speaks English.', '右上角「中 / EN / 中英」切换页面文字和字幕，老师讲英文。')}</li></ul>
      <div class="btn-row"><button class="btn" id="clsGo">Start class</button>
        ${store.get(L.id + ':pos', 0) > 0 ? `<button class="btn ghost" id="clsResume">Continue where I left off</button>` : ''}
        ${L0.mini ? `<button class="btn ghost" id="clsLang">${story ? `Full lesson · ${L0.minutes} min` : `Story lesson · ${L0.mini.minutes || '~7'} min`}</button>` : ''}</div>
      ${links.length ? `<h4>${linksHead}</h4>` + linksHtml(links) : ''}
    </section>
    <div class="cls-progress hidden" id="clsProg"></div>
    <section class="card cls-stage hidden" id="clsStage" aria-live="polite"></section>
    <section class="card cls-panel hidden" id="clsSubs"><div class="cls-tx" id="clsTx"></div><div class="cls-tx cls-zh" id="clsZh" style="margin-top:10px"></div></section>
    ${links.length ? `<details class="card cls-panel hidden" id="clsLinksP"><summary>${linksHead} (${links.length})</summary>${linksHtml(links)}</details>` : ''}
    <section class="card cls-panel hidden" id="clsAskP"><h4>Ask the teacher</h4>
      <textarea id="clsQ" class="cls-q" rows="3" placeholder="e.g. When does the school want the 12-lead done? (中文也可以问)"></textarea>
      <div class="btn-row"><button class="btn" id="clsAskGo">Ask</button><button class="btn ghost hidden" id="clsRead">Read it to me</button></div>
      <div class="cls-tx" id="clsAns"></div>
      <div class="tiny" id="clsAskHint">The teacher answers about the slide you're on. On the licensing exam, the EMALB guidelines always win.</div>
    </section>
    <nav class="cls-bar hidden" id="clsBar">
      <button id="clsPrev" aria-label="Previous slide">‹‹</button>
      <button id="clsSpeed" aria-label="Speed"></button>
      <button id="clsSubBtn" aria-label="Subtitles"></button>
      <button id="clsPlay" class="cls-play" aria-label="Play">▶</button>
      <button id="clsAskBtn" aria-pressed="false">Ask</button>
      <button id="clsNext" aria-label="Next slide">››</button>
    </nav>
    <audio id="clsAudio" preload="auto"></audio>`;

  const $ = id => el.querySelector('#' + id);
  wireTodos(el);
  // text language: the 中 / EN / 中英 switch on the slide and the site's own language button (top bar) are one setting;
  // either one changes the text in place, so the lesson keeps playing
  function setTL(v) {
    store.set('tl', v); el.dataset.tl = v;
    el.querySelectorAll('.cls-tl button').forEach(x => x.classList.toggle('on', x.dataset.tl === v));
    applySub();
  }
  el.dataset.tl = TL();
  el.onclick = e => {
    const b = e.target.closest('.cls-tl button'); if (!b) return;
    setTL(b.dataset.tl);
    S.lang = b.dataset.tl; S.langChosen = true; save();                 // the top bar follows ('both' | 'en' | 'zh')
    const lb = document.getElementById('langBtn'); if (lb) lb.textContent = S.lang === 'both' ? 'EN+中' : (S.lang === 'en' ? 'EN' : '中文');
  };
  window.langInPlace = lang => { setTL(lang === 'en' || lang === 'zh' ? lang : 'both'); return true; };
  const audio = $('clsAudio');
  const setPlaying = p => { playing = p; $('clsPlay').textContent = p ? '❚❚' : '▶'; $('clsPlay').setAttribute('aria-label', p ? 'Pause' : 'Play'); };
  const speedLabel = () => SPEEDS[speedIx].toFixed(2).replace(/0$/, '') + '×';
  $('clsSpeed').textContent = speedLabel();

  function texts() {
    const s = L.slides[i], a = answers[i] != null;
    if (s.kind === 'quiz') return [s.say + (a ? '\n\n' + s.explain : ''), (s.sayZh || '') + (a && s.explainZh ? '\n\n' + s.explainZh : '')];
    if (pend(i)) return guessOf(s).cue;                    // "you tell me first": the teacher's question, not the lecture yet
    return [s.say, s.sayZh || ''];
  }
  function render() {
    const s = L.slides[i], st = $('clsStage');
    const head = `<div class="cls-meta"><span>${s.kind === 'quiz' ? 'Quick question' : 'Slide ' + (i + 1)}</span><span class="cls-meta-r">${i + 1} / ${L.slides.length} ${tlSwitch()}</span></div>`;
    if (s.kind === 'quiz') {
      // qZh / optionsZh: the Chinese line under the question and each option, when the lesson has them
      st.innerHTML = head + `<h2>${two(s.q, s.qZh)}</h2>` + ecgHTML(s.ecg) + `<div class="cls-opts">` +
        s.options.map((o, k) => `<button class="cls-opt" data-k="${k}"><b>${'ABCD'[k]}</b><span>${two(o, s.optionsZh && s.optionsZh[k])}</span></button>`).join('') +
        `</div><div id="clsQx"></div>`;
      st.querySelectorAll('.cls-opt').forEach(b => b.onclick = () => choose(+b.dataset.k));
      if (answers[i] != null) markQuiz(answers[i], false);
      else st.querySelector('#clsQx').innerHTML = `<p class="muted">${two('Pick an answer and the teacher will explain.', '选一个答案，老师会讲解。')}</p>`;
    } else {
      // s.visual = the slide drawn as an infographic (icons, charts, flows); its [data-at] parts appear as the narration
      // reaches them (fraction of the clip). The plain bullet body stays one tap away ("Text version").
      const vis = s.visual && !store.get('textMode', false);
      // s.img: the slide's illustrated diagram (GPT Image, public, under data/aet-class/img); its numbers are explained below it
      const wait = pend(i), asks = s.ask && s.ask.length ? s.ask : null;
      const fig = s.dia ? skFigure(s, answers['g' + i]) : s.img && s.img.src ? `<figure class="cls-fig"><div class="cls-fig-in"><img src="${dataBase + s.img.src}" alt=""></div>${s.img.caption ? `<figcaption>${two(s.img.caption, s.img.captionZh, 1)}</figcaption>` : ''}</figure>` : '';
      st.innerHTML = head + `<h2>${two(s.title, s.titleZh)}</h2>` + fig + (wait ? '' : ecgHTML(s.ecg) +
        (vis ? `<div class="cls-visual">${s.visual}</div>` : `<div class="cls-body">${s.body}</div>`) +   // our own lesson HTML, decrypted
        (s.bodyZh && !(vis && s.titleZh) ? `<div class="cls-body-zh l-zh">${esc(s.bodyZh)}</div>` : '') +   // story pictures carry their own Chinese                   // the slide's Chinese summary line
        (s.visual ? `<button class="btn ghost tiny cls-vt" id="clsVt">${store.get('textMode', false) ? t('Picture version', '图示版') : t('Text version', '文字版')}</button>` : '') +
        (s.drill ? `<div id="clsDrill"></div>` : '') +                                         // a practice tool on this slide (s.drill: 'news2')
        (s.links && s.links.length ? linksHtml(s.links) : '') +
        (asks ? `<div id="clsType"></div><div id="clsTypeNx"></div>` : ''));
      if (s.dia) wireSk(st, pickGuess);
      if (asks && !wait) {
        const k = i, done = () => { store.set(baseId + ':done', true); const nx = nextTarget(baseId), h = st.querySelector('#clsTypeNx');
          if (h) h.innerHTML = `<a class="btn sk-done" href="${nx ? esc(nx) : '#/aet/class'}">${nx ? two('Next step →', '下一步 →', 1) : two('Back to the class', '回到课程', 1)}</a>`; };
        askBlock(st.querySelector('#clsType'), asks, askGet(k), (j, v) => { answers['a' + k + '_' + j] = v; store.set(L.id + ':ans', answers); }, done);
        if (askDone(asks, askGet(k))) done();
      }
      wireTodos(st);
      st.querySelectorAll('.ecg-zoom').forEach(b => b.onclick = () => b.parentElement.classList.toggle('zoom'));
      if (playing) st.querySelectorAll('.cls-ecg [data-at]').forEach(e => e.classList.add('v-off'));
      if (s.drill === 'news2') news2Drill(st.querySelector('#clsDrill'), store);
      const vt = st.querySelector('#clsVt'); if (vt) vt.onclick = () => { store.set('textMode', !store.get('textMode', false)); render(); revealAll(); };
      if (vis) { if (playing) st.querySelectorAll('.cls-visual [data-at]').forEach(e => e.classList.add('v-off')); window.lucide?.createIcons(); }
    }
    const [en, zhLine] = texts(); $('clsTx').textContent = en; $('clsZh').textContent = zhLine;
    const pg = $('clsProg'); pg.innerHTML = '';
    L.slides.forEach((x, k) => {
      const b = document.createElement('button');
      b.setAttribute('aria-label', 'Slide ' + (k + 1));
      b.className = (k < i ? 'done' : k === i ? 'cur' : '') + (x.kind === 'quiz' ? ' q' : '');
      b.onclick = () => go(k, true);
      pg.append(b);
    });
    store.set(L.id + ':pos', i);
  }
  function markQuiz(k, speak) {
    const s = L.slides[i];
    $('clsStage').querySelectorAll('.cls-opt').forEach(b => {
      const kk = +b.dataset.k; b.disabled = true;
      if (kk === s.answer) b.classList.add('right'); else if (kk === k) b.classList.add('wrong');
    });
    $('clsStage').querySelector('#clsQx').innerHTML = `<p class="cls-explain"><b>${k === s.answer ? two('Correct!', '对！', 1) : two('Not quite.', '不对。', 1)}</b> ${two(s.explain, s.explainZh)}</p>`;
    const [en, zhLine] = texts(); $('clsTx').textContent = en; $('clsZh').textContent = zhLine;
    if (speak) play(s.audioA);
  }
  function choose(k) { if (answers[i] != null) return; answers[i] = k; store.set(L.id + ':ans', answers); markQuiz(k, true); }
  // her guess on a skill drawing: show where it really goes and why, then the teacher teaches the slide
  function pickGuess(k) { if (!pend(i)) return; answers['g' + i] = k; store.set(L.id + ':ans', answers); cueDone = -1; render(); play(L.slides[i].audio); }
  async function play(p) {
    clearTimeout(timer);
    const token = ++playToken;
    let url;
    try { url = await audioURL(p); } catch { setPlaying(false); revealAll(); return; }   // no clip: show the whole picture
    if (token !== playToken) return;                       // the student moved on while this clip was decrypting
    audio.src = url; audio.playbackRate = SPEEDS[speedIx];
    audio.play().then(() => setPlaying(true)).catch(() => { setPlaying(false); revealAll(); });
  }
  const srcFor = s => s.kind === 'quiz' ? (answers[i] != null ? s.audioA : s.audioQ) : pend(i) ? 'audio/' + guessOf(s).clip + '.mp3' : s.audio;
  function go(k, auto) {
    if (k < 0 || k >= L.slides.length) return;
    clearTimeout(timer); audio.pause();
    i = k; render(); window.scrollTo({ top: 0, behavior: 'smooth' });
    if (auto) play(srcFor(L.slides[i])); else setPlaying(false);
    const n = L.slides[i + 1]; if (n) audioURL(n.audio || n.audioQ).catch(() => {});   // decrypt the next clip early
  }
  // reveal the visual's parts in step with the narration; anything still hidden when the clip ends or is paused shows.
  // Leaving the lesson detaches the audio, and the browser then pauses it (pause/timeupdate fire with the stage gone).
  function revealAll() { if (audio.isConnected) $('clsStage').querySelectorAll('.v-off').forEach(e => e.classList.remove('v-off')); }
  audio.addEventListener('play', () => {
    if (!audio.isConnected || L.slides[i].kind === 'quiz' || audio.currentTime > 0.5) return;
    $('clsStage').querySelectorAll('.cls-visual [data-at], .cls-ecg [data-at]').forEach(e => { if (+e.dataset.at > 0.02) e.classList.add('v-off'); });
  });
  audio.addEventListener('timeupdate', () => {
    if (!audio.isConnected || !audio.duration || L.slides[i].kind === 'quiz') return;
    const f = audio.currentTime / audio.duration;
    $('clsStage').querySelectorAll('.v-off').forEach(e => { if (+e.dataset.at <= f + 0.01) e.classList.remove('v-off'); });
  });
  audio.addEventListener('pause', () => setTimeout(() => { if (audio.paused) revealAll(); }, 400));
  audio.addEventListener('ended', () => {
    revealAll();
    setPlaying(false);
    const s = L.slides[i];
    if (pend(i)) { cueDone = i; return; }                                // the teacher asked; the drawing waits for her tap
    if ((s.kind === 'quiz' && answers[i] == null) || s.drill) return;   // wait for the student on a question or a practice slide
    if (i < L.slides.length - 1) timer = setTimeout(() => go(i + 1, true), 1100);
    else {
      store.set(baseId + ':done', true);
      if (s.ask && s.ask.length && !askDone(s.ask, askGet(i))) return;   // numbers still to type: the Next button appears when they are in
      // auto-continue: the next lesson the current filter lists, so a weekend plays through like a podcast
      const nx = store.get('autoNext', true) ? nextTarget(baseId) : null;
      if (nx) timer = setTimeout(() => { location.hash = nx; }, 1800);
    }
  });
  $('clsPlay').onclick = () => {
    if (playing) { audio.pause(); setPlaying(false); return; }
    if (pend(i) && cueDone === i) { pickGuess('-'); return; }
    if (!audio.src || audio.ended) { play(srcFor(L.slides[i])); return; }
    audio.play().then(() => setPlaying(true)).catch(() => {});
  };
  $('clsPrev').onclick = () => go(i - 1, true);
  $('clsNext').onclick = () => go(i + 1, true);
  $('clsSpeed').onclick = () => { speedIx = (speedIx + 1) % SPEEDS.length; audio.playbackRate = SPEEDS[speedIx]; $('clsSpeed').textContent = speedLabel(); store.set('speed', speedIx); };
  // subtitles: their language follows the 中 / EN / 中英 switch; the 字幕 button shows or hides them
  function applySub() {
    const m = TL(), on = store.get('subOn', true);
    $('clsSubs').classList.toggle('hidden', !on || $('clsStage').classList.contains('hidden'));
    $('clsTx').classList.toggle('hidden', m === 'zh');
    $('clsZh').classList.toggle('hidden', m === 'en');
    $('clsSubBtn').textContent = on ? '字幕 开' : '字幕 关'; $('clsSubBtn').setAttribute('aria-pressed', String(on));
  }
  $('clsSubBtn').onclick = () => { store.set('subOn', !store.get('subOn', true)); applySub(); };

  let lastAnswer = '';
  $('clsAskBtn').onclick = () => {
    const on = $('clsAskP').classList.contains('hidden');
    $('clsAskP').classList.toggle('hidden', !on); $('clsAskBtn').setAttribute('aria-pressed', String(on));
    if (on) { audio.pause(); setPlaying(false); clearTimeout(timer); $('clsQ').focus(); $('clsAskP').scrollIntoView({ behavior: 'smooth', block: 'center' }); }
  };
  $('clsAskGo').onclick = async () => {
    const q = $('clsQ').value.trim(); if (!q) return;
    const s = L.slides[i];
    const tmp = document.createElement('div'); tmp.innerHTML = s.body || '';
    const slide = s.kind === 'quiz'
      ? `Quiz question: ${s.q}\nOptions: ${s.options.join(' / ')}\nExplanation: ${s.explain}`
      : `Slide title: ${s.title}\nSlide content: ${tmp.textContent.replace(/\s+/g, ' ').trim()}\nWhat the teacher said: ${s.say}`;
    $('clsAskGo').disabled = true; $('clsRead').classList.add('hidden'); $('clsAns').textContent = 'Thinking…';
    try {
      const r = await fetch(API + '/api/class/ask', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Device': deviceId() },
        body: JSON.stringify({ lesson: `${L.book} — ${L.title}`, slide, question: q }) });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.detail || 'The teacher could not answer right now. Try again in a few minutes.');
      lastAnswer = d.answer; $('clsAns').textContent = d.answer;
      $('clsAskHint').textContent = `${d.left} questions left today.`;
      $('clsRead').classList.toggle('hidden', !('speechSynthesis' in window));
    } catch (e) {
      $('clsAns').textContent = '';
      $('clsAskHint').textContent = e.message === 'Failed to fetch' ? 'The teacher is waking up (the server sleeps when idle). Wait 30 seconds and tap Ask again.' : e.message;
    } finally { $('clsAskGo').disabled = false; }
  };
  $('clsRead').onclick = () => {
    try { speechSynthesis.cancel(); const u = new SpeechSynthesisUtterance(lastAnswer); u.lang = 'en-US'; u.rate = 0.95; speechSynthesis.speak(u); } catch {}
  };

  function begin(fromStart) {
    $('clsStart').classList.add('hidden');
    ['clsProg', 'clsStage', 'clsBar', 'clsLinksP'].forEach(id => $(id)?.classList.remove('hidden'));
    applySub();
    document.body.classList.add('cls-playing');
    go(fromStart ? 0 : store.get(L.id + ':pos', 0), true);
    try { navigator.wakeLock?.request('screen').catch(() => {}); } catch {}
  }
  $('clsGo').onclick = () => begin(true);
  const lg = $('clsLang'); if (lg) lg.onclick = () => { store.set('lessonMode', story ? 'full' : 'story'); drawLesson(el, L0, false); };
  const r = $('clsResume'); if (r) r.onclick = () => begin(false);
  live = { stop() { clearTimeout(timer); audio.pause(); playToken++; document.body.classList.remove('cls-playing'); window.langInPlace = null; } };
  if (autoStart) begin(true);
}
