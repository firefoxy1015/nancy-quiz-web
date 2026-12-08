// AI Examiner — a simulated EMALB practical station: dispatch → live call → PCR → grading form.
// The browser owns the run (crash-safe in localStorage); the server owns the sheet, the model and the scoring.
// Voice: browser SpeechRecognition for the candidate, speechSynthesis for the examiner/patient/partner. No backend.
// Every station is also kept word for word in this browser (localStorage bcprepExaminerLog, last 12) with how each
// line got in (voice / typed / recognition confidence) and what the examiner credited for it — viewer at #/examiner-log/<sid>.
import { S, save, bi, t, esc, nav, ico } from './app.js?v=99';

const API = (() => {
  try { const o = localStorage.getItem('bcprep2.examinerApi'); if (o) return o; } catch (e) {}
  return (location.hostname === 'localhost' || location.hostname === '127.0.0.1') ? 'http://localhost:8787' : 'https://bcprep-examiner.onrender.com';
})();
const EXAM_MS = 40 * 60000, PCR_MS = 5 * 60000, AUTOSEND_MS = 3000;
const SR = window.SpeechRecognition || window.webkitSpeechRecognition || null;
const TTS = 'speechSynthesis' in window;

function deviceId() {
  if (!S.deviceId) { S.deviceId = Math.random().toString(36).slice(2) + Date.now().toString(36); save(); }
  return S.deviceId;
}
async function api(path, body) {
  const r = await fetch(API + path, { method: body ? 'POST' : 'GET', headers: { 'Content-Type': 'application/json', 'X-Device': deviceId() }, body: body ? JSON.stringify(body) : undefined });
  if (!r.ok) { let m = r.statusText; try { m = (await r.json()).detail || m; } catch (e) {} throw new Error(m); }
  return r.json();
}
const fmt = ms => { const s = Math.max(0, Math.floor(ms / 1000)); return `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`; };
let run = null;
const persist = (keep = true) => { S.examinerRun = run; save(); if (keep) archiveRun(run); };

/* ---------------- session records ----------------
   The server stores nothing, so the only copy of a station is the one in this browser. Every station is kept here turn by
   turn (last ARCH_MAX): what the microphone heard, what the examiner answered, what the examiner credited for each line,
   and the grading form — so a wrong deduction or a misheard sentence can be traced afterwards. */
const ARCH_KEY = 'bcprepExaminerLog', ARCH_MAX = 12, APP_V = 99;
const newSid = () => Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
function archLoad() {
  try { const a = JSON.parse(localStorage.getItem(ARCH_KEY) || '[]'); return Array.isArray(a) ? a : []; } catch (e) { return []; }
}
function archSave(list) {
  list = list.slice(-ARCH_MAX);
  while (list.length) {
    try { localStorage.setItem(ARCH_KEY, JSON.stringify(list)); return; } catch (e) { list.shift(); }   // storage full: drop the oldest
  }
  try { localStorage.removeItem(ARCH_KEY); } catch (e) {}
}
function archiveRun(r, status) {
  if (!r || !r.startedAt || !r.sid) return;   // nothing said yet
  const list = archLoad(), i = list.findIndex(x => x.sid === r.sid);
  const sc = (r.brief && r.brief.scenario) || {}, b = (r.brief && r.brief.brief) || {};
  const rec = {
    sid: r.sid, id: r.id, title: sc.titleEn || r.id, type: sc.type || '', track: r.track,
    startedAt: r.startedAt, savedAt: Date.now(), endMs: r.endMs != null ? r.endMs : null,
    heldMs: r.heldMs || 0,   // time the clock stood still waiting for the examiner's answers
    status: status || (r.result ? 'graded' : r.phase),
    voice: voiceOn(), handsFree: handsFree(), app: APP_V, ua: navigator.userAgent,
    dispatch: [b.dispatchEn, b.dispatchUpdateEn].filter(Boolean).join(' '),
    log: r.log, events: r.events, pcr: r.pcr, result: r.result || null,
  };
  if (i >= 0) list[i] = rec; else list.push(rec);
  archSave(list);
}

/* ---------------- voice ---------------- */
// Hands-free conversation: the candidate just talks; a pause sends what was said; the examiner answers; and so on.
// The microphone is closed while the examiner speaks so the synthetic voice is never transcribed as the candidate.
const voiceOn = () => !!S.examinerVoice;
const handsFree = () => voiceOn() && !!SR && S.examinerHandsFree !== false;
const patientSex = () => (run && run.brief && run.brief.scenario && run.brief.scenario.patientSex) || '';
// --- neural voices (server) ---
let actx = null, curSrc = null, speakToken = 0, speaking = false;
function audioUnlock() {   // call inside a tap: lets later replies play without another tap (iOS/Android autoplay rules)
  try {
    actx = actx || new (window.AudioContext || window.webkitAudioContext)();
    if (actx.state === 'suspended') actx.resume();
    const b = actx.createBuffer(1, 1, 22050), src = actx.createBufferSource();
    src.buffer = b; src.connect(actx.destination); src.start(0);
  } catch (e) { actx = null; }
}
async function fetchVoice(line) {
  const r = await fetch(API + '/api/examiner/tts', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Device': deviceId() },
    body: JSON.stringify({ text: line.text, role: line.role, sex: patientSex() }) });
  if (!r.ok) throw new Error('tts ' + r.status);
  const buf = await r.arrayBuffer();
  return await new Promise((ok, bad) => actx.decodeAudioData(buf, ok, bad));
}
function playBuffer(ab) {
  return new Promise(res => {
    let done = false;
    const end = () => { if (done) return; done = true; clearTimeout(guard); if (curSrc === src) curSrc = null; res(); };
    const src = actx.createBufferSource();
    src.buffer = ab; src.connect(actx.destination);
    src.onended = end;
    const guard = setTimeout(end, ab.duration * 1000 + 1500);   // never let a missing onended stall the conversation
    curSrc = src;
    try { src.start(0); } catch (e) { end(); }
  });
}
// --- browser voices (fallback): a different voice per role where the device has them ---
const FEMALE = /(zira|linda|clara|jenny|aria|samantha|karen|moira|tessa|victoria|allison|ava|susan|serena|fiona|catherine|heather|natasha|libby|sonia|female|woman)/i;
const MALE = /(david|mark|richard|guy|liam|davis|daniel|alex|fred|tom|aaron|eric|christopher|ryan|thomas|william|male|\bman\b)/i;
const vscore = v => (/natural|neural|online|premium|enhanced|google/i.test(v.name) ? 10 : 0) + (/en-CA/i.test(v.lang) ? 3 : /^en-(US|GB|AU)/i.test(v.lang) ? 2 : 0);
let roleVoices = null;
function browserVoices() {
  if (roleVoices || !TTS) return roleVoices;
  const vs = speechSynthesis.getVoices().filter(v => /^en/i.test(v.lang)).sort((x, y) => vscore(y) - vscore(x));
  if (!vs.length) return null;
  const examiner = vs[0];
  const male = /^m/i.test(patientSex()) || !/^f/i.test(patientSex());
  const patient = vs.find(v => v !== examiner && (male ? MALE : FEMALE).test(v.name)) || vs.find(v => v !== examiner) || examiner;
  const partner = vs.find(v => v !== examiner && v !== patient) || examiner;
  roleVoices = { examiner, patient, partner };
  return roleVoices;
}
if (TTS) speechSynthesis.onvoiceschanged = () => { roleVoices = null; };
const sentences = text => (String(text).match(/[^.!?;]+[.!?;]*|\S+/g) || [String(text)]).map(x => x.trim()).filter(Boolean);
function browserSpeak(lines, token) {
  if (!TTS) return Promise.resolve();
  const rv = browserVoices() || {};
  return new Promise(resolve => {
    const parts = [];
    for (const l of lines) for (const c of sentences(l.text)) parts.push({ role: l.role, text: c });   // short chunks: long utterances get cut off in Chrome
    if (!parts.length) { resolve(); return; }
    let left = parts.length, done = false;
    const finish = () => { if (done) return; done = true; clearTimeout(guard); resolve(); };
    const guard = setTimeout(finish, parts.reduce((n, x) => n + 700 + x.text.length * 80, 3000));   // onend is unreliable on some browsers
    for (const x of parts) {
      if (token !== speakToken) { finish(); return; }
      const u = new SpeechSynthesisUtterance(x.text);
      u.lang = 'en-CA'; u.rate = x.role === 'patient' ? 0.95 : 1.02;
      const v = rv[x.role] || rv.examiner; if (v) u.voice = v;
      if (rv.patient === rv.examiner && x.role === 'patient') u.pitch = 0.85;   // only one voice on this device
      u.onend = u.onerror = () => { if (--left <= 0) finish(); };
      speechSynthesis.speak(u);
    }
  });
}
function speak(lines, force) {
  if ((!voiceOn() && !force) || !lines.length) return Promise.resolve();
  const token = ++speakToken;
  speaking = true;
  const done = () => { if (token === speakToken) speaking = false; holdFloor = Date.now(); };
  if (S.examinerNeural !== false && actx && actx.state === 'running') {   // a context the browser has not unlocked plays nothing: use device voices
    return (async () => {
      const bufs = lines.map(l => fetchVoice(l).catch(() => null));   // all lines synthesised in parallel, played in order
      for (let i = 0; i < lines.length; i++) {
        const held = holdStart();   // waiting for the voice to arrive is not the candidate's time either
        const b = await bufs[i].finally(() => holdEnd(held));
        if (token !== speakToken) break;
        if (b) await playBuffer(b); else await browserSpeak([lines[i]], token);
      }
      done();
    })();
  }
  return browserSpeak(lines, token).then(done);
}
function hush() {
  speakToken++; speaking = false;
  if (curSrc) { try { curSrc.stop(); } catch (e) {} curSrc = null; }
  if (TTS) speechSynthesis.cancel();
}

// The microphone stays open the whole time the candidate may be talking — also while the examiner is working out a reply —
// and closes only while the examiner's voice is playing. A pause ends an utterance; utterances wait in a queue and everything
// queued goes out together as soon as the previous line has been answered. Nothing the candidate says is dropped.
const SILENCE_MS = 2000, SHORT_SILENCE_MS = 2800, MAX_UTTER_MS = 45000;
const conv = { state: 'off', rec: null, prev: '', sess: '', base: 0, seen: 0, lastAt: 0, silenceT: null, maxT: null, conf: [], sessConf: [], alts: [], sessAlts: [], queue: [] };
let pumping = false;
// how sure the browser's speech recognition was (0–1; many phones report nothing) — kept with the line in the session record
const confOf = (results, from = 0) => { const c = []; try { for (let i = from; i < results.length; i++) if (results[i].isFinal && results[i][0].confidence > 0) c.push(results[i][0].confidence); } catch (e) {} return c; };
const meanConf = c => c.length ? Math.round(c.reduce((a, b) => a + b, 0) / c.length * 100) / 100 : null;
let micText = '', micConf = null;   // what the microphone last put in the text box (to tell voice from typing)
// One utterance from a list of recognition results. Android Chrome often reports a sentence as a run of "final" results, each
// one repeating the last with more words ("i check", "i check his", "i check his pulse"): joined naively that becomes
// "i check i check his i check his pulse". A result that only extends (or repeats) the one before it replaces it.
function joinResults(results, from, k) {
  const best = i => String(results[i][0].transcript || '').trim().toLowerCase();
  const idx = [];   // which results make up the utterance — decided on the best guess, then read in guess k
  for (let i = from; i < results.length; i++) {
    const low = best(i);
    if (!low) continue;
    const last = idx.length ? best(idx[idx.length - 1]) : null;
    if (last !== null && low.startsWith(last)) idx[idx.length - 1] = i;
    else if (last === null || !last.startsWith(low)) idx.push(i);
  }
  return idx.map(i => String((results[i][k] || results[i][0]).transcript || '').trim()).join(' ');
}
const pendingText = () => (conv.prev + ' ' + conv.sess).trim();
const pendingAlts = () => [0, 1].map(k => ((conv.alts[k] || '') + ' ' + (conv.sessAlts[k] || '')).trim());
function convStatus(el) {
  const box = el && el.querySelector('#exConv');
  const mic = el && el.querySelector('#exMic');
  const map = {
    listening: ['🎙', t('Listening — just talk. A short pause sends it.', '正在听——直接说，停顿一下就发送')],
    thinking: ['⏳', t('The examiner is working on it — keep talking, the microphone is still open', '考官在处理——你可以接着说，麦克风一直开着')],
    speaking: ['🔊', t('The examiner is speaking — tap 🎤 to cut in', '考官说话中——点 🎤 可打断')],
    paused: ['⏸', t('Paused — tap 🎤 to talk, or type below', '已暂停——点 🎤 继续说，或在下面打字')],
    off: ['', ''],
  };
  const shown = conv.state === 'listening' && busy ? 'thinking' : conv.state;
  const [icon, label] = map[shown] || map.off;
  if (box) { box.className = 'ex-conv ' + shown; box.innerHTML = icon ? `<span class="ex-conv-dot"></span>${icon} ${esc(label)}` : ''; box.hidden = !handsFree(); }
  if (mic) { mic.classList.toggle('listening', conv.state === 'listening' || listening); mic.textContent = conv.state === 'listening' || listening ? '⏸' : '🎤'; }
}
function clearConvTimers() { clearTimeout(conv.silenceT); clearTimeout(conv.maxT); conv.silenceT = conv.maxT = null; }
function stopRec() {
  const r = conv.rec; conv.rec = null;
  if (r) { try { r.abort(); } catch (e) {} }
}
function resetHeard() { conv.prev = conv.sess = ''; conv.conf = []; conv.sessConf = []; conv.alts = []; conv.sessAlts = []; }
function stopConv(el, state = 'paused') {
  clearConvTimers(); stopRec(); resetHeard();
  if (state === 'off') conv.queue = [];
  conv.state = state; convStatus(el);
}
function convListen(el) {
  if (!SR || !run || run.phase !== 'live' || !document.getElementById('exChat')) return;
  hush(); stopRec(); clearConvTimers(); resetHeard();
  conv.state = 'listening'; convStatus(el);
  startRec(el);
}
function startRec(el) {
  const r = new SR();
  r.lang = S.examinerLang || 'en-CA'; r.interimResults = true; r.continuous = true; r.maxAlternatives = 3;
  conv.rec = r; conv.base = 0; conv.seen = 0;
  const born = Date.now(); let got = false;
  const ta = el.querySelector('#exText');
  r.onresult = e => {
    // results before `base` belong to an utterance already sent; [0] is the best guess, [1] and [2] the recogniser's other guesses
    const txt = joinResults(e.results, conv.base, 0);
    conv.seen = e.results.length; got = true;
    conv.sess = txt; conv.sessConf = confOf(e.results, conv.base); conv.sessAlts = [1, 2].map(k => joinResults(e.results, conv.base, k));
    conv.lastAt = Date.now();
    const all = pendingText();
    if (ta) ta.value = all;
    micText = all; micConf = meanConf(conv.conf.concat(conv.sessConf));
    clearTimeout(conv.silenceT);
    if (!all) return;
    // one or two words are usually the start of a thought: give them a little longer before sending
    conv.silenceT = setTimeout(() => finalize(el), all.split(/\s+/).length < 4 ? SHORT_SILENCE_MS : SILENCE_MS);
    if (!conv.maxT) conv.maxT = setTimeout(() => finalize(el), MAX_UTTER_MS);
  };
  r.onerror = ev => {
    if (ev.error === 'not-allowed' || ev.error === 'service-not-allowed') {
      stopConv(el, 'paused');
      alert(t('Microphone blocked — allow it in the browser settings, or type instead.', '麦克风被禁用——在浏览器设置里允许，或改用打字。'));
    }
  };
  r.onend = () => {   // Android Chrome ends a session at every pause: keep the words, reopen the mic
    if (conv.rec !== r) return;
    conv.rec = null;
    conv.alts = pendingAlts(); conv.sessAlts = [];
    conv.prev = pendingText(); conv.sess = '';
    conv.conf = conv.conf.concat(conv.sessConf); conv.sessConf = [];
    // a session that dies at once without hearing anything (microphone taken by another app, no network, the speech
    // service refusing) must not restart for ever: back off, and after four in a row hand the microphone back
    conv.fails = (!got && Date.now() - born < 1200) ? (conv.fails || 0) + 1 : 0;
    if (conv.state !== 'listening') return;
    if (conv.fails >= 4) {
      conv.fails = 0; stopConv(el, 'paused');
      const box = el.querySelector('#exConv');
      if (box) box.innerHTML = '<span class="ex-conv-dot"></span>⏸ ' + esc(t('The microphone stopped on its own. Tap 🎤 to try again, or type below.', '麦克风自己停了。点 🎤 再试一次，或在下面打字。'));
      return;
    }
    setTimeout(() => { if (conv.state === 'listening' && !conv.rec) startRec(el); }, conv.fails ? 500 * conv.fails : 120);
  };
  try { r.start(); } catch (e) { stopConv(el, 'paused'); }
}
// the end of an utterance: put it in the queue and keep listening
function finalize(el) {
  if (conv.state !== 'listening') return;
  const text = pendingText();
  const conf = meanConf(conv.conf.concat(conv.sessConf));
  const alts = [...new Set(pendingAlts().filter(x => x && x.toLowerCase() !== text.toLowerCase()))];
  const endAt = conv.lastAt;   // when the last word was heard: the silence after it is the system waiting, not the candidate
  clearConvTimers(); resetHeard(); conv.base = conv.seen;   // the open session carries on: what comes next is a new utterance
  if (!document.getElementById('exChat')) { conv.state = 'off'; return; }
  const ta = el.querySelector('#exText'); if (ta) ta.value = '';
  micText = '';
  if (!text) return;
  conv.queue.push({ text, meta: { via: 'voice', conf, alts, endAt } });
  pump(el);
}
// one request at a time, in order; whatever was said while a request was out goes together in the next one
async function pump(el) {
  if (pumping) return;
  pumping = true;
  try {
    while (conv.queue.length && run && run.phase === 'live' && document.getElementById('exChat')) {
      const items = conv.queue.splice(0);
      const confs = items.map(i => i.meta.conf).filter(c => c != null);
      const meta = items.length === 1 ? items[0].meta : {
        via: items.every(i => i.meta.via === 'typed') ? 'typed' : items.some(i => i.meta.via === 'voice-edited') ? 'voice-edited' : 'voice',
        conf: confs.length ? meanConf(confs) : null, heard: items.map(i => i.meta.heard).filter(Boolean).join('. ') || undefined, alts: [],
        endAt: items[items.length - 1].meta.endAt };
      await candidateSays(el, items.map(i => i.text).join('. '), meta);
    }
  } finally { pumping = false; }
}
// let the candidate finish the sentence they are in the middle of (6 s at most) before the examiner's voice starts
function waitForPause() {
  return new Promise(res => {
    const t0 = Date.now();
    const chk = () => (conv.state === 'listening' && pendingText() && Date.now() - conv.lastAt < 1500 && Date.now() - t0 < 6000) ? setTimeout(chk, 200) : res();
    chk();
  });
}
window.addEventListener('hashchange', () => { if (!/^#\/examiner-run\//.test(location.hash)) { stopConv(null, 'off'); hush(); } });

// push-to-talk (voice on, hands-free off)
let rec = null, listening = false, autoTimer = null, autoLeft = 0;
function setMic(el) { convStatus(el); }
function cancelAuto(el) {
  clearInterval(autoTimer); autoTimer = null;
  const x = el.querySelector('#exAuto'); if (x) x.textContent = '';
}
function scheduleAuto(el, send) {
  cancelAuto(el);
  autoLeft = AUTOSEND_MS / 1000;
  const x = el.querySelector('#exAuto');
  const tickFn = () => {
    if (x) x.textContent = t(`Sending in ${autoLeft}s — tap the text to edit`, `${autoLeft} 秒后发送——点文字可修改`);
    if (autoLeft <= 0) { cancelAuto(el); send(); }
    autoLeft--;
  };
  tickFn(); autoTimer = setInterval(tickFn, 1000);
}
function listen(el, send) {
  if (!SR) return;
  if (listening) { try { rec.stop(); } catch (e) {} return; }
  hush(); cancelAuto(el);
  rec = new SR(); rec.lang = S.examinerLang || 'en-CA'; rec.interimResults = true; rec.continuous = false; rec.maxAlternatives = 1;
  const ta = el.querySelector('#exText');
  listening = true; setMic(el);
  rec.onresult = e => {
    const all = [...e.results];
    const heard = joinResults(all.filter(r => r.isFinal), 0, 0) || joinResults(all, 0, 0);
    if (ta) ta.value = heard;
    micText = heard; micConf = meanConf(confOf(e.results));
  };
  rec.onend = () => { listening = false; setMic(el); if (ta && ta.value.trim()) scheduleAuto(el, send); };
  rec.onerror = ev => { listening = false; setMic(el); if (ev.error === 'not-allowed') alert(t('Microphone blocked — allow it in the browser, or type instead.', '麦克风被禁用——在浏览器里允许，或改用打字。')); };
  try { rec.start(); } catch (e) { listening = false; setMic(el); }
}

/* ---------------- hub ---------------- */
export async function renderExaminerHub(el) {
  const tr = S.track;
  let list = [], err = null;
  try { list = (await api('/api/examiner/scenarios')).scenarios; } catch (e) { err = e.message; }
  const hist = S.examinerHistory || [];
  const live = S.examinerRun && !S.examinerRun.finished ? S.examinerRun : null;
  const mock = S.examinerMock;
  const canMock = list.some(x => x.type === 'medical') && list.some(x => x.type === 'trauma');
  el.innerHTML = `
    <a class="back-link" href="#/practical">← ${t('Practical', '实操')}</a>
    <div class="card">
      <h2>${ico('ambulance')} ${t('AI Examiner', '考官机器人')} <span class="pill ${tr}">${tr.toUpperCase()}</span> <span class="pill gray">BETA</span></h2>
      ${bi('A simulated EMALB station. The examiner reads the dispatch, then only answers what you actually assess or ask — in English, like the real exam. You talk; it never coaches. At 40 minutes the call ends; writing the PCR after it is optional and never scored. Then you get the official-style grading form with every deduction tied to your own words.',
           '模拟 EMALB 考站。考官念完派遣信息后，只回答你真正评估到或问到的内容——全程英文，和真实考试一样。你说，它不教。40 分钟到自动收卷；之后写 PCR 是选做、不算分。最后拿到官方格式的扣分表，每条扣分都对应你自己说过的话。')}
      <div class="notice" style="margin-top:10px">${bi('It grades what you say; the real examiner grades what you do. Narrate every action with specifics: "Radial pulse, 15 seconds times 4 — 92, strong and regular."',
        '它评你说的；真考官评你做的。所以每个动作都要说具体："Radial pulse, 15 seconds times 4 — 92, strong and regular."')}</div>
      <label class="chk" style="margin-top:10px"><input type="checkbox" id="exVoicePref" ${voiceOn() ? 'checked' : ''} ${SR || TTS ? '' : 'disabled'}/>
        <span>${bi(`Voice conversation — the examiner reads the dispatch and speaks every reply; you just talk, and a short pause sends it. You never have to wait: the microphone stays open while the examiner works on its answer. ${SR ? '' : '(This browser has no speech recognition: use Chrome on Android or desktop.)'}${TTS ? '' : ' (No speech output in this browser.)'}`,
                   `语音对话——考官念派遣信息、念出每一句回复；你直接开口说，停顿一下就自动发送。不用等它：考官在想的时候麦克风一直开着，你可以接着说。${SR ? '' : '（本浏览器不支持语音识别，请用安卓或电脑上的 Chrome。）'}${TTS ? '' : '（本浏览器不支持朗读。）'}`, 'span')}</span></label>
      ${SR ? `<label class="tiny muted" style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-top:8px">${t('If the microphone keeps getting your words wrong, try another listening accent:', '如果麦克风老是把你的话听错，换一种听写口音试试：')}
        <select id="exLang">${[['en-CA', 'English (Canada)'], ['en-US', 'English (US)'], ['en-GB', 'English (UK)'], ['en-AU', 'English (Australia)'], ['en-SG', 'English (Singapore)'], ['en-HK', 'English (Hong Kong)'], ['en-IN', 'English (India)']]
          .map(([v, n]) => `<option value="${v}" ${(S.examinerLang || 'en-CA') === v ? 'selected' : ''}>${n}</option>`).join('')}</select></label>` : ''}
      <p class="tiny muted" style="margin:8px 0 0">${t('You do not need perfect English. The examiner works out what you meant from what the microphone heard, shows you how it read each line, and before grading it reads the whole call again so nothing you did is left out.',
        '英文不用说得很标准。考官会根据麦克风听到的内容判断你的意思，每句下面会显示它听成了什么；打分前还会把整场对话从头再读一遍，做过的不会漏记。')}</p>
    </div>
    ${live ? `<div class="notice" style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">${ico('clock')} ${bi('A station is in progress.', '有一场考站进行中。', 'span')}
      <a class="btn" style="margin-left:auto" href="#/examiner-run/${live.id}">${t('Resume', '继续')} →</a>
      <button class="btn ghost" id="exAbandon">${t('Abandon', '放弃')}</button></div>` : ''}
    ${mock && mock.active ? `<div class="notice" style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">${ico('cap')} ${bi(`Exam-day mock in progress — next: the ${mock.stage} station.`, `考试日模考进行中——下一场：${mock.stage === 'medical' ? '内科' : '创伤'}站。`, 'span')}
      <a class="btn" style="margin-left:auto" href="#/examiner-run/${mock.ids[mock.stage]}">${t('Continue', '继续')} →</a>
      <button class="btn ghost" id="exMockAbandon">${t('Abandon', '放弃')}</button></div>` : ''}
    <div class="card" style="border-color:var(--accent)">
      <h3 style="margin-top:0">${ico('cap')} ${t('Exam-day mock — one medical + one trauma', '考试日模考——1 内科 + 1 创伤')}</h3>
      ${bi('Like the real day: one medical and one trauma station drawn at random, back to back. You need 70% on each, with no critical deduction, to pass.',
           '和真实考试日一样：随机抽 1 个内科站 + 1 个创伤站，连考两场。每场都要 70% 以上且没有 100% 扣分项才算通过。')}
      <div class="btn-row"><button class="btn big" id="exMockStart" ${live || (mock && mock.active) || !canMock ? 'disabled' : ''}>▶ ${t('Draw my two stations', '抽签开考')}</button></div>
    </div>
    <div class="card">
      <h3 style="margin-top:0">${ico('film')} ${t('Choose a station', '选一个考站')}</h3>
      ${err ? `<p class="muted">${t('Examiner server unreachable:', '考官服务器连不上：')} ${esc(err)}</p>` : ''}
      <div class="list">${list.map(s => `
        <div class="list-row">
          <div><b>${esc(s.titleEn)}</b><div class="tiny"><span class="pill ${s.type}">${s.type}</span> <span class="pill ${s.priority === 'rtc' ? 'rtc' : 'nonrtc'}">${s.priority.toUpperCase()}</span></div></div>
          <a class="btn" href="#/examiner-run/${s.id}" ${live ? 'style="pointer-events:none;opacity:.5"' : ''}>${t('Start', '开始')}</a>
        </div>`).join('')}</div>
    </div>
    ${recordsCard()}
    ${hist.length ? `<div class="card"><h3 style="margin-top:0">${ico('list')} ${t('Your stations', '你的考站记录')}</h3>
      <table class="vitals-table">${hist.slice().reverse().slice(0, 12).map(h => `<tr><td>${h.date}</td><td>${esc(h.title)}</td><td><b style="color:${h.pass ? 'var(--green)' : 'var(--red)'}">${h.autofail ? 'FAIL (critical)' : h.score + '%'}</b></td></tr>`).join('')}</table></div>` : ''}`;
  const lg = el.querySelector('#exLang');
  if (lg) lg.onchange = e => { S.examinerLang = e.target.value; save(); };
  el.querySelector('#exVoicePref').onchange = e => { S.examinerVoice = e.target.checked; save(); if (S.examinerVoice) { audioUnlock(); speak([{ role: 'examiner', text: "Voice is on. I'll read you the dispatch when you start." }]); } };
  const ab = el.querySelector('#exAbandon');
  if (ab) ab.onclick = () => armed(ab, t('Tap again to abandon', '再点一次确认放弃'), () => { archiveRun(S.examinerRun, 'abandoned'); S.examinerRun = null; run = null; save(); renderExaminerHub(el); });
  const ms = el.querySelector('#exMockStart');
  if (ms) ms.onclick = () => {
    const pick = arr => arr[Math.floor(Math.random() * arr.length)];
    const ids = { medical: pick(list.filter(x => x.type === 'medical')).id, trauma: pick(list.filter(x => x.type === 'trauma')).id };
    S.examinerMock = { active: true, ids, stage: 'medical', results: {} }; archiveRun(S.examinerRun, 'abandoned'); S.examinerRun = null; run = null; save();
    nav('/examiner-run/' + ids.medical);
  };
  const ma = el.querySelector('#exMockAbandon');
  if (ma) ma.onclick = () => armed(ma, t('Tap again to abandon the mock', '再点一次放弃模考'), () => { archiveRun(S.examinerRun, 'abandoned'); S.examinerMock = null; S.examinerRun = null; run = null; save(); renderExaminerHub(el); });
}
// two-tap confirmation (confirm() dialogs are blocked in some embedded browsers and awkward on phones)
function armed(btn, label, fn) {
  if (btn.dataset.armed) { delete btn.dataset.armed; fn(); return; }
  const orig = btn.textContent;
  btn.dataset.armed = '1'; btn.textContent = label; btn.classList.add('danger');
  setTimeout(() => { if (btn.dataset.armed) { delete btn.dataset.armed; btn.textContent = orig; btn.classList.remove('danger'); } }, 4000);
}

/* ---------------- exam-day mock ---------------- */
function inMock() {
  const m = S.examinerMock;
  return !!(m && m.active && run && m.ids[m.stage] === run.id);
}
function mockPanel() {
  const m = S.examinerMock;
  if (!m || !run || !run.mockStage) return '';
  if (run.mockStage === 'medical') {
    return `<div class="card" style="border-color:var(--accent)"><h3 style="margin-top:0">${ico('cap')} ${t('Exam-day mock: station 1 of 2 done', '考试日模考：第 1 场完成')}</h3>
      ${bi('Take a breath. The trauma station is next — on the real day you would move straight to the next room.', '缓口气，接下来是创伤站——真实考试日你会直接进下一个考场。')}
      <div class="btn-row"><button class="btn big" id="exMockNext">${t('Next station: trauma', '下一场：创伤站')} →</button></div></div>`;
  }
  const r = m.results, both = r.medical && r.trauma && r.medical.pass && r.trauma.pass;
  const cell = x => x ? `<b style="color:${x.pass ? 'var(--green)' : 'var(--red)'}">${x.autofail ? 'FAIL (critical)' : x.score + '%'}</b>` : '—';
  return `<div class="card" style="border-color:${both ? 'var(--green)' : 'var(--red)'}"><h3 style="margin-top:0">${ico('cap')} ${t('Exam-day mock result', '考试日模考结果')}: ${both ? t('PASS', '通过') : t('NOT YET', '未通过')}</h3>
    <table class="vitals-table"><tr><th>${t('Medical', '内科')}</th><td>${esc(r.medical ? r.medical.title : '')}</td><td>${cell(r.medical)}</td></tr>
    <tr><th>${t('Trauma', '创伤')}</th><td>${esc(r.trauma ? r.trauma.title : '')}</td><td>${cell(r.trauma)}</td></tr></table>
    ${both ? '' : bi('On the real exam only the failed station type is retaken (another scenario of that type).', '真实考试中只补考没过的那一类（换一个同类场景）。')}</div>`;
}

/* ---------------- run ---------------- */
export async function renderExaminerRun(el, id) {
  if (!run || run.id !== id) {
    const saved = S.examinerRun;
    run = (saved && saved.id === id) ? saved : { id, sid: newSid(), track: S.track, phase: 'brief', startedAt: null, log: [], events: [], fired: [], pcr: {}, pcrStartedAt: null, result: null, finished: false, brief: null };
  }
  if (!run.sid) run.sid = newSid();   // a station begun before records existed
  if (!run.brief) {
    try { run.brief = await api('/api/examiner/start', { scenarioId: id, track: run.track }); persist(); }
    catch (e) { el.innerHTML = `<a class="back-link" href="#/examiner">← ${t('AI Examiner', '考官机器人')}</a><div class="card"><p>${esc(e.message)}</p></div>`; return; }
  }
  draw(el);
}
function draw(el) {
  if (run.phase === 'brief') return drawBrief(el);
  if (run.phase === 'live') return drawLive(el);
  if (run.phase === 'pcr') return drawPcr(el);
  return drawResult(el);
}
function drawBrief(el) {
  const b = run.brief.brief, sc = run.brief.scenario;
  el.innerHTML = `
    <a class="back-link" href="#/examiner">← ${t('AI Examiner', '考官机器人')}</a>
    <div class="card">
      <div class="q-meta"><h2 style="font-size:1.05rem">${esc(sc.titleEn)}</h2><span style="display:flex;gap:6px">${inMock() ? `<span class="pill gray">${ico('cap')} ${t('MOCK', '模考')} ${S.examinerMock.stage === 'medical' ? '1/2' : '2/2'}</span>` : ''}<span class="pill ${sc.type}">${sc.type}</span></span></div>
      <div class="btn-row" style="margin-top:4px"><button class="btn big ex-begin">▶ ${t('Begin the station', '开始考站')}</button></div>
      <div class="sc-info"><div class="sc-label">Dispatch</div><p>${esc(b.dispatchEn)}</p>${b.dispatchUpdateEn ? `<p>${esc(b.dispatchUpdateEn)}</p>` : ''}</div>
      <div class="sc-info"><div class="sc-label">Equipment on scene</div><p>${(b.equipmentEn || []).map(esc).join(' · ')}</p></div>
      <div class="sc-info"><div class="sc-label">Your partner</div><p>${esc(b.partnerEn || '')}</p></div>
      <div class="notice">${bi('Like the real exam, the examiner only answers what you ask or assess — nothing is volunteered. You cannot see the patient here, so say what you look at or check ("What do I see on approach?", "I\'m looking at his chest — what do I see?", "Radial pulse, rate, rhythm and strength"). If you are vague, the examiner will ask what you are assessing.',
        '和真实考试一样，考官只回答你问到的、你做了评估的内容，不会主动告诉你任何东西。这里你看不到病人，所以要说出你在看什么、查什么（"What do I see on approach?"、"I\'m looking at his chest — what do I see?"、"Radial pulse, rate, rhythm and strength"）。说得含糊，考官会反问你在评估什么。')}</div>
      ${bi(`${voiceOn() ? 'Voice conversation is on: when you press Begin the examiner reads the dispatch aloud, then says "You may begin" and the 40-minute clock starts. From then on just talk — a short pause sends what you said. You do not have to wait for the examiner: the microphone stays open while it works on a reply, and closes only while its voice is playing.' : 'When you press Begin, the 40-minute clock starts and the examiner says "You may begin." Everything you type is heard by the examiner.'} The clock stands still while the examiner is working out its answer: that wait is not counted against you. ${run.brief.dailyLeft} station(s) left today.`,
           `${voiceOn() ? '语音对话已开：按开始后考官先念派遣信息，然后说 "You may begin"，40 分钟计时开始。之后直接开口说——停顿一下就发送。不用等考官：它在处理时麦克风一直开着，你可以接着说；只有它出声的那几秒麦克风才关。' : '按下开始后 40 分钟计时启动，考官会说 "You may begin."。你输入的每句话考官都听得到。'}考官在想怎么回答的那几秒，考试时钟是停着的，不算你的时间。今天还剩 ${run.brief.dailyLeft} 场。`)}
      <div class="btn-row"><button class="btn big ex-begin">▶ ${t('Begin the station', '开始考站')}</button></div>
    </div>`;
  const beginBtns = [...el.querySelectorAll('.ex-begin')];
  beginBtns.forEach(btn => btn.onclick = async () => {
    beginBtns.forEach(x => x.disabled = true);
    audioUnlock();
    if (voiceOn() && TTS) {
      beginBtns.forEach(x => x.textContent = t('The examiner is reading the dispatch…', '考官正在念派遣信息…'));
      await speak([{ role: 'examiner', text: 'Dispatch. ' + b.dispatchEn + (b.dispatchUpdateEn ? ' ' + b.dispatchUpdateEn : '') }]);
    }
    run.phase = 'live'; run.startedAt = Date.now();
    const first = { t: 0, role: 'examiner', text: 'Okay. You may begin.' };
    run.log.push(first); persist();
    const said = speak([first]);   // sets speaking before the live view opens, so the mic waits
    if (handsFree()) conv.state = 'speaking';
    draw(el);
    await said;
    if (handsFree()) convListen(el);
  });
}
// The scenario clock. Face to face, the examiner answers the moment the candidate stops talking. Here an utterance is only sent
// after 2-3 s of silence, the examiner then needs a few seconds to think, and its voice has to be fetched. A person who talks
// to it the way people talk (about 170 short utterances a station) loses nine or ten minutes to that - and used to be marked
// down for it (15 minutes to package a priority patient, the time between sets of vital signs, the 40 minutes).
// So the clock stands still from the moment the candidate stopped speaking until the answer has arrived, and while a voice
// line is on its way. The held time is kept with the run (run.heldMs).
let holdAt = 0, holdN = 0, holdFloor = 0;
const elapsed = () => (holdAt || Date.now()) - run.startedAt - (run.heldMs || 0);
function holdStart(since) {   // -> a token for holdEnd. since: when the candidate stopped speaking (voice), if known
  if (!run || run.phase !== 'live') return null;
  if (!holdN++) holdAt = Math.min(Date.now(), Math.max(since || Date.now(), holdFloor, run.startedAt));
  return { open: true };
}
function holdEnd(tok) {
  if (!tok || !tok.open) return;
  tok.open = false;
  if (!holdN || --holdN) return;
  const now = Date.now();
  if (run && holdAt) run.heldMs = (run.heldMs || 0) + (now - holdAt);
  holdAt = 0; holdFloor = now;
}
let tick = null, busy = false;
function drawLive(el) {
  const sc = run.brief.scenario;
  el.innerHTML = `
    <div class="card ex-card">
      <div class="q-meta"><h2 style="font-size:1rem;margin:0">${esc(sc.titleEn)}</h2><span class="pill ${sc.type}">${sc.type}</span></div>
      <div class="timer-bar">
        <span>⏱ <b id="exClock">40:00</b></span>
        <span id="exPkg" class="hidden">${ico('list')} <b id="exPkgClock">--:--</b> <span class="tiny">${t('to package', '打包')}</span></span>
        <span id="exVit" style="margin-left:auto" class="tiny">${t('vitals', '体征')}: <b id="exVitAge">—</b></span>
      </div>
      <div class="ex-chat" id="exChat"></div>
      <div id="exConv" class="ex-conv" hidden></div>
      <div class="ex-input">
        ${SR ? `<button class="btn ghost ex-mic" id="exMic" title="${t('Speak', '说话')}">🎤</button>` : ''}
        <textarea id="exText" rows="2" placeholder="${t('What are you doing / saying? (English)', '你在做什么、说什么？（英文）')}"></textarea>
        <button class="btn" id="exSend">${t('Say', '说')}</button>
      </div>
      <div class="tiny muted" id="exAuto" style="min-height:1.2em"></div>
      <div class="btn-row" style="justify-content:space-between">
        <span style="display:flex;gap:14px;flex-wrap:wrap">
          <label class="tiny muted" style="display:flex;align-items:center;gap:6px"><input type="checkbox" id="exVoiceLive" ${voiceOn() ? 'checked' : ''} ${SR || TTS ? '' : 'disabled'}/> 🔊 ${t('voice', '语音')}</label>
          ${SR ? `<label class="tiny muted" style="display:flex;align-items:center;gap:6px"><input type="checkbox" id="exHandsFree" ${handsFree() ? 'checked' : ''} ${voiceOn() ? '' : 'disabled'}/> 🎙 ${t('hands-free', '免手动对话')}</label>` : ''}
          ${inMock() ? '' : `<label class="tiny muted" style="display:flex;align-items:center;gap:6px"><input type="checkbox" id="exShowCred" ${showCred() ? 'checked' : ''}/> ✓ ${t('show what was recorded', '显示记到了什么')}</label>`}
        </span>
        <button class="btn ghost" id="exEnd">${t('Hand-off done → end the call', '交接完毕 → 结束出车')}</button>
      </div>
    </div>`;
  renderChat(el);
  const ta = el.querySelector('#exText');
  const send = () => {
    const v = ta.value.trim(); cancelAuto(el); if (!v) return;
    // for the session record: was this line spoken, spoken then corrected by hand (keep what the mic heard), or typed?
    const meta = micText && v === micText ? { via: 'voice', conf: micConf } : micText ? { via: 'voice-edited', heard: micText, conf: micConf } : { via: 'typed' };
    micText = ''; micConf = null; ta.value = '';
    if (conv.state === 'listening') { clearConvTimers(); resetHeard(); conv.base = conv.seen; }   // what the mic had put in the box is going out now, once
    else if (handsFree()) conv.state = 'thinking';   // typed while paused: the microphone reopens after the reply
    conv.queue.push({ text: v, meta }); pump(el);
  };
  el.querySelector('#exSend').onclick = send;
  ta.onkeydown = e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); } };
  ta.onfocus = () => { cancelAuto(el); if (conv.state === 'listening' && !ta.value.trim()) stopConv(el, 'paused'); };   // tapping the box to type pauses the mic
  ta.oninput = () => { cancelAuto(el); if (!ta.value.trim()) micText = ''; };
  const mic = el.querySelector('#exMic');
  if (mic) mic.onclick = () => {
    audioUnlock();
    if (!handsFree()) { listen(el, send); return; }
    if (conv.state === 'listening') { if (pendingText()) finalize(el); else stopConv(el, 'paused'); }   // tap while talking = send now
    else convListen(el);                                                                                // cut in / resume
  };
  el.querySelector('#exVoiceLive').onchange = e => {
    S.examinerVoice = e.target.checked; save();
    if (!S.examinerVoice) { hush(); stopConv(el, 'off'); }
    const hf = el.querySelector('#exHandsFree'); if (hf) { hf.disabled = !S.examinerVoice; hf.checked = handsFree(); }
    if (handsFree()) convListen(el); else convStatus(el);
  };
  const hfBox = el.querySelector('#exHandsFree');
  if (hfBox) hfBox.onchange = e => {
    S.examinerHandsFree = e.target.checked; save();
    if (handsFree() && !speaking) convListen(el); else stopConv(el, handsFree() ? 'paused' : 'off');
  };
  const credBox = el.querySelector('#exShowCred');
  if (credBox) credBox.onchange = e => { S.examinerShowCredit = e.target.checked; save(); renderChat(el); };
  convStatus(el);
  if (handsFree() && !speaking && conv.state !== 'speaking') setTimeout(() => convListen(el), 300);   // resume after a refresh
  const endBtn = el.querySelector('#exEnd');
  endBtn.onclick = () => armed(endBtn, t('Tap again to end the call', '再点一次结束出勤'), () => endCall(el));
  clearInterval(tick);
  tick = setInterval(() => {
    const c = document.getElementById('exClock'); if (!c || run.phase !== 'live') { clearInterval(tick); return; }
    const left = EXAM_MS - elapsed();
    c.textContent = fmt(left); c.style.color = left < 5 * 60000 ? 'var(--red)' : left < 10 * 60000 ? 'var(--yellow)' : '';
    const tr = run.events.find(e => e.name.startsWith('transport:'));
    const pk = document.getElementById('exPkg');
    if (tr && pk) { pk.classList.remove('hidden'); const lim = (tr.name.endsWith('non-rtc') ? 30 : 15) * 60000; const pl = lim - elapsed(); const pc = document.getElementById('exPkgClock'); pc.textContent = fmt(pl); pc.style.color = pl < 0 ? 'var(--red)' : pl < 3 * 60000 ? 'var(--yellow)' : ''; }
    const vit = run.events.filter(e => ['blood-pressure', 'pulse', 'respirations'].includes(e.name));
    const va = document.getElementById('exVitAge');
    if (va) { if (!vit.length) va.textContent = t('none yet', '还没测'); else { const age = elapsed() - Math.max(...vit.map(e => e.t)); va.textContent = fmt(age) + ' ' + t('ago', '前'); va.style.color = age > 9 * 60000 ? 'var(--red)' : age > 7 * 60000 ? 'var(--yellow)' : ''; } }
    if (left <= 0 && !busy) { clearInterval(tick); timeUp(el); }
  }, 500);
  if (!voiceOn()) ta.focus();
}
// Under each of the candidate's lines: how the examiner read it (when the microphone got words wrong) and what it recorded.
// Practice only — the real examiner shows nothing; it is hidden in the exam-day mock and can be switched off.
const showCred = () => S.examinerShowCredit !== false && !inMock();
const lineNotes = l => (l.und ? `<div class="ex-und">${t('understood as', '考官听成')}: ${esc(l.und)}</div>` : '')
  + (showCred() && l.cred && l.cred.length ? `<div class="ex-cred">✓ ${l.cred.map(c => esc(t(c.en, c.zh))).join(' · ')}</div>` : '');
function renderChat(el) {
  const box = el.querySelector('#exChat'); if (!box) return;
  box.innerHTML = run.log.map(l => `<div class="ex-line ${l.role}"><span class="ex-who">${l.role === 'candidate' ? 'You' : l.role.charAt(0).toUpperCase() + l.role.slice(1)} <i>${fmt(l.t)}</i></span><div>${esc(l.text)}</div></div>`
      + (l.role === 'candidate' ? lineNotes(l) : '')
      + (l.silent ? `<div class="ex-silent">${t('(heard — the examiner has nothing to say to that)', '（已收到——考官对这句没有回应）')}</div>` : '')).join('')
    + (busy ? `<div class="ex-line examiner"><span class="ex-who">Examiner</span><div class="muted">…</div></div>` : '');
  box.scrollTop = box.scrollHeight;
}
async function candidateSays(el, text, meta) {
  const held = holdStart(meta && meta.endAt);   // the clock stops where she stopped speaking, until the examiner has answered
  const tms = Math.min(elapsed(), EXAM_MS);
  const me = { t: tms, role: 'candidate', text };
  if (meta) {   // session record only — the server reads role / text / t and ignores the rest
    me.via = meta.via;
    if (meta.conf != null) me.conf = meta.conf;
    if (meta.heard) me.heard = meta.heard;
  }
  run.log.push(me); persist();
  busy = true; renderChat(el); hush(); convStatus(el);   // the microphone stays open: the candidate can go on talking
  const spoken = [];
  try {
    const r = await api('/api/examiner/turn', { scenarioId: run.id, track: run.track, elapsedMs: tms, text, log: run.log.slice(0, -1), events: run.events, fired: run.fired, alts: (meta && meta.alts) || [] }).finally(() => holdEnd(held));
    for (const s of r.say) { const l = { t: tms, role: s.role, text: s.text }; run.log.push(l); spoken.push(l); }
    for (const l of r.engineLines) { const x = { t: tms, role: 'examiner', text: l }; run.log.push(x); spoken.push(x); }
    if (!spoken.length) me.silent = true;
    if (r.heard) me.und = r.heard;                 // how the examiner read the line (sent back with the log, so it is remembered)
    if (r.credited && r.credited.length) me.cred = r.credited;
    me.got = (r.events || []).map(e => e.name);   // what the examiner credited for this line
    if (r.flags && r.flags.length) me.flags = r.flags;
    if (r.channel) me.ch = r.channel;
    run.events.push(...r.events); run.fired = r.fired;
  } catch (e) {
    me.err = e.message;
    run.log.push({ t: tms, role: 'examiner', text: '(connection problem — please repeat that) ' + e.message });
  }
  holdEnd(held);
  busy = false; persist(); renderChat(el); convStatus(el);
  if (tms >= EXAM_MS || run.phase !== 'live') { if (run.phase === 'live') timeUp(el); return; }
  if (!handsFree()) { await speak(spoken); return; }
  if (!spoken.length) { if (conv.state !== 'listening' && conv.state !== 'paused') convListen(el); return; }
  await waitForPause();
  if (run.phase !== 'live') return;
  if (conv.state === 'listening' && pendingText()) finalize(el);   // words not sent yet go to the queue, not in the bin
  clearConvTimers(); stopRec(); resetHeard();
  conv.state = 'speaking'; convStatus(el);
  await speak(spoken);
  if (run.phase === 'live' && conv.state === 'speaking') convListen(el);
}
function timeUp(el) {
  const l = { t: EXAM_MS, role: 'examiner', text: 'Time. The scenario is over.' };
  run.log.push(l); speak([l]);
  endCall(el, true);
}
function endCall(el, timed) {
  stopConv(el, 'off'); if (listening) { try { rec.stop(); } catch (e) {} }
  if (!timed) hush();
  run.phase = 'pcr'; run.endMs = timed ? EXAM_MS : Math.min(elapsed(), EXAM_MS); run.pcrStartedAt = Date.now(); persist(); draw(el);
}
const PCR_FIELDS = [['cc', 'Chief complaint'], ['hxcc', 'History of chief complaint'], ['pmhx', 'Past medical history'], ['meds', 'Medications'], ['allergies', 'Allergies'],
  ['vitals', 'Vital signs (all sets, with times)'], ['treatments', 'Treatments / protocols (with times, doses, routes)'], ['findings', 'Physical findings'], ['narrative', 'Narrative']];
let pcrTick = null;
// The PCR is optional practice: it never changes the score (2026-12-08 — sometimes a student only wants the scenario itself).
const pcrWritten = p => PCR_FIELDS.some(([k]) => p && String(p[k] || '').trim());
function drawPcr(el) {
  el.innerHTML = `
    <div class="card">
      <div class="timer-bar"><span>📝 PCR <b id="pcrClock">05:00</b></span><span class="tiny" style="margin-left:auto">${t('optional · not scored', '选做 · 不算分')}</span></div>
      ${bi('The call is over. The PCR is optional and never changes your score — skip it if you only want to practise the scenario. If you write one (5 minutes, like the real exam), your results show which fields are missing and anything that does not match the call.',
           '出车结束。PCR 是选做，写不写都不影响分数——只想练场景就直接跳过。想练 PCR 就写（限时 5 分钟，和真考一样），出成绩时会告诉你漏了哪些栏、哪里和现场对不上。')}
      <div class="btn-row" id="pcrSkipRow"${pcrWritten(run.pcr) ? ' style="display:none"' : ''}><button class="btn big" id="pcrSkip">${t('Skip the PCR → see my score', '跳过 PCR，直接出成绩')}</button></div>
      ${PCR_FIELDS.map(([k, label]) => `<label class="pcr-field"><span>${label}</span><textarea data-pcr="${k}" rows="${k === 'narrative' ? 4 : 2}">${esc(run.pcr[k] || '')}</textarea></label>`).join('')}
      <div class="btn-row"><button class="btn big" id="pcrSubmit">${t('Submit the PCR → see my score', '交 PCR，出成绩')}</button></div>
    </div>`;
  const skipRow = el.querySelector('#pcrSkipRow');
  el.querySelectorAll('[data-pcr]').forEach(ta => ta.oninput = () => { run.pcr[ta.dataset.pcr] = ta.value; skipRow.style.display = pcrWritten(run.pcr) ? 'none' : ''; persist(false); });
  const submit = () => { clearInterval(pcrTick); finish(el); };
  el.querySelector('#pcrSubmit').onclick = submit;
  el.querySelector('#pcrSkip').onclick = () => { run.pcr = {}; persist(false); submit(); };
  clearInterval(pcrTick);
  pcrTick = setInterval(() => {
    const c = document.getElementById('pcrClock'); if (!c) { clearInterval(pcrTick); return; }
    const left = PCR_MS - (Date.now() - run.pcrStartedAt);
    c.textContent = fmt(left); c.style.color = left < 60000 ? 'var(--red)' : '';
    if (left <= 0) submit();
  }, 500);
}
async function finish(el) {
  el.innerHTML = `<div class="card"><p class="muted">${t('The examiner is grading your station…', '考官正在打分…')}</p></div>`;
  try {
    run.result = await api('/api/examiner/finish', { scenarioId: run.id, track: run.track, endMs: run.endMs, log: run.log, events: run.events, pcr: run.pcr });
  } catch (e) {
    el.innerHTML = `<div class="card"><p>${t('Grading failed:', '打分失败：')} ${esc(e.message)}</p><div class="btn-row"><button class="btn" id="retry">${t('Retry', '重试')}</button></div></div>`;
    el.querySelector('#retry').onclick = () => finish(el); return;
  }
  run.phase = 'result'; run.finished = true;
  if (run.result.events) run.events = run.result.events;   // the record after the end-of-station audit
  const f = run.result.form;
  (S.examinerHistory = S.examinerHistory || []).push({ id: run.id, title: run.brief.scenario.titleEn, date: new Date().toISOString().slice(0, 10), score: f.score, pass: f.pass, autofail: f.autofail });
  if (inMock()) {
    const m = S.examinerMock;
    m.results[m.stage] = { id: run.id, title: run.brief.scenario.titleEn, score: f.score, pass: f.pass, autofail: f.autofail };
    run.mockStage = m.stage;
    if (m.stage === 'trauma') {
      m.active = false;
      (S.examinerMockHistory = S.examinerMockHistory || []).push({ date: new Date().toISOString().slice(0, 10), results: m.results, pass: !!(m.results.medical && m.results.medical.pass && m.results.trauma.pass) });
    }
  }
  archiveRun(run, 'graded');
  S.examinerRun = null; save();
  draw(el);
}
// grading form + timeline — used by the result page and by the saved-record viewer
function formCards(r, zh) {
  const f = r.form, secs = {};
  for (const row of f.rows) (secs[row.section] = secs[row.section] || []).push(row);
  return `
    <div class="card">
      <h3 style="margin-top:0">${ico('list')} ${t('Grading form', '评分表')}</h3>
      ${!f.rows.length ? `<p>${t('No deductions.', '无扣分。')}</p>` : Object.entries(secs).map(([sec, rows]) => `
        <h4 class="ex-sec">${esc(sec)}${f.caps && f.caps[sec] && rows.reduce((a, r) => a + r.weight, 0) > f.caps[sec] ? ` <span class="pill gray">${t(`capped at −${f.caps[sec]}%`, `本节封顶 −${f.caps[sec]}%`)}</span>` : ''}</h4>
        ${rows.map(row => `<div class="ex-row"><div class="ex-row-h"><b>${esc(row.nameEn)}</b>${zh && row.nameZh ? ` <span class="muted">${esc(row.nameZh)}</span>` : ''}<span class="ex-w">−${row.weight}%</span></div>
          <div class="tiny">${esc(row.errorEn)}${zh && row.errorZh ? `<br>${esc(row.errorZh)}` : ''}</div>
          ${row.evidence && (row.evidence.quote || row.evidence.t != null) ? `<div class="ex-ev">${row.evidence.t != null ? `<i>${fmt(row.evidence.t)}</i> ` : ''}${esc(row.evidence.quote || '')}${row.source === 'examiner-judgement' ? ` <span class="pill gray">${t('examiner judgement', '考官判断')}</span>` : ''}</div>` : ''}
        </div>`).join('')}`).join('')}
    </div>
    <div class="card">
      <h3 style="margin-top:0">${ico('clock')} ${t('Timeline', '时间线')}</h3>
      <table class="vitals-table">
        ${f.vitalsSets.map((v, i) => `<tr><th>${t('Vitals set', '体征组')} ${i + 1}</th><td>${fmt(v.start)} → ${v.complete != null ? fmt(v.complete) : t('incomplete', '未完成')}</td></tr>`).join('')}
        <tr><th>${t('Packaged', '打包完成')}</th><td>${f.transport.packagedAt != null ? fmt(f.transport.packagedAt) : '—'}</td></tr>
        <tr><th>${t('Notification', '医院通报')}</th><td>${r.closing.notification.given ? '✓' : '✗'}</td></tr>
        <tr><th>${t('Hand-off', '交接')}</th><td>${r.closing.handoff.given ? '✓' : '✗'}</td></tr>
      </table>
    </div>`;
}
// what the end-of-station re-read of the whole call added or took away
function auditCard(r) {
  const notes = (r.audit && r.audit.notes) || [];
  if (!notes.length) return '';
  return `<div class="card"><h3 style="margin-top:0">${ico('list')} ${t('Second look at the whole call', '整场复核')}</h3>
    ${bi('Before grading, the whole conversation is read again from start to finish. Anything you did that was missed during the call is credited here, and anything recorded by mistake is removed.',
         '打分前，整场对话会从头到尾再读一遍：当时漏记的在这里补上，记错的在这里撤掉。')}
    ${notes.map(n => `<div class="ex-row"><div class="ex-row-h"><b style="color:${n.kind === 'credited' ? 'var(--green)' : 'var(--ink-3)'}">${n.kind === 'credited' ? t('credited', '补记') : t('removed', '撤销')}</b> <span class="muted"><i>${fmt(n.t)}</i></span></div>
      <div class="tiny">${esc(n.what)}</div>${n.quote ? `<div class="ex-ev">“${esc(n.quote)}”</div>` : ''}</div>`).join('')}
  </div>`;
}
// the PCR the candidate chose to write, with what is missing or does not match the call (notes only, never scored)
function pcrNotes(pcrIn, r) {
  const p = r && r.closing && r.closing.pcr;
  if (!pcrWritten(pcrIn) || !p) return null;
  const label = k => (PCR_FIELDS.find(f => f[0] === k) || [k, k])[1];
  return { missing: (p.missingFields || []).map(label), mismatches: p.mismatches || [], scored: p.scored !== false };
}
function pcrCard(pcrIn, r) {
  const rows = PCR_FIELDS.filter(([k]) => pcrIn && String(pcrIn[k] || '').trim());
  if (!rows.length) return '';
  const n = pcrNotes(pcrIn, r);
  const notes = !n ? '' : `
    ${n.scored ? '' : `<p class="tiny muted">${t('Not scored — these are notes for your practice only.', '不算分——只是给你练习用的提示。')}</p>`}
    ${n.missing.length ? `<div class="ex-row"><b>${t('Empty fields', '空着的栏')}</b><div class="tiny">${n.missing.map(esc).join(', ')}</div></div>` : ''}
    ${n.mismatches.map(m => `<div class="ex-row"><b>${t('Does not match the call', '和现场对不上')}</b><div class="tiny">${esc(m)}</div></div>`).join('')}
    ${!n.missing.length && !n.mismatches.length ? `<p class="tiny">${t('Nothing missing, and nothing that contradicts the call.', '没有漏栏，也没有和现场矛盾的地方。')}</p>` : ''}`;
  return `<div class="card"><h3 style="margin-top:0">📝 ${t('Your PCR', '你的 PCR')}</h3>${notes}
    ${rows.map(([k, label]) => `<div class="ex-row"><b>${label}</b><div class="tiny" style="white-space:pre-wrap">${esc(pcrIn[k].trim())}</div></div>`).join('')}</div>`;
}
function drawResult(el) {
  const r = run.result, f = r.form, fb = r.feedback;
  const zh = S.lang !== 'en';
  el.innerHTML = `
    <a class="back-link" href="#/examiner">← ${t('AI Examiner', '考官机器人')}</a>
    <div class="card" style="border-color:${f.pass ? 'var(--green)' : 'var(--red)'}">
      <h2 style="margin-top:0">${esc(run.brief.scenario.titleEn)}</h2>
      <div class="stat-row">
        <div class="stat"><b style="color:${f.pass ? 'var(--green)' : 'var(--red)'}">${f.autofail ? 'FAIL' : f.score + '%'}</b><span>${f.autofail ? t('critical deduction', '100% 扣分项') : t('score (pass 70%)', '得分（70% 及格）')}</span></div>
        <div class="stat"><b>${f.rows.length}</b><span>${t('deductions', '扣分项')}</span></div>
        <div class="stat"><b>${fmt(f.durationMs)}</b><span>${t('call length', '出勤时长')}</span></div>
        <div class="stat"><b>${f.transport.decided ? f.transport.decided.toUpperCase() : '—'}</b><span>${t('your category', '你的分级')} (${f.transport.correct.toUpperCase()})</span></div>
      </div>
      ${f.autofail ? `<div class="notice" style="background:var(--red-soft);border-color:var(--red)">${bi('A 100% deduction was recorded — in the real exam this station is failed regardless of everything else.', '记录到 100% 扣分项——真实考试中本站直接不及格，其余表现不计。')}</div>` : ''}
    </div>
    ${formCards(r, zh)}
    ${auditCard(r)}
    ${pcrCard(run.pcr, r)}
    <div class="card"><h3 style="margin-top:0">${t("Examiner's verbal feedback", '考官口头反馈')}</h3><p>${esc(fb.examinerFeedbackEn)}</p>
      ${TTS ? `<div class="btn-row"><button class="btn ghost" id="exReadFb">🔊 ${t('Read it to me', '读给我听')}</button></div>` : ''}</div>
    <details class="acc card"><summary>${ico('cap')} ${t('Coach debrief (not part of the real exam)', '教练复盘（真实考试没有这个）')}</summary>
      <div class="acc-body"><p>${esc(zh ? fb.coachDebriefZh || fb.coachDebriefEn : fb.coachDebriefEn)}</p>
        ${run.brief && run.brief.brief && run.brief.brief.trackNoteEn ? `<p><strong>${t('What this station expects at your level', '这个考站对你这个级别的要求')} (${run.track.toUpperCase()}):</strong> ${esc(run.brief.brief.trackNoteEn)}</p>` : ''}</div></details>
    ${mockPanel()}
    <div class="notice">${bi('The whole conversation of this station is saved on this device — every line the microphone heard and what the examiner credited for it. If a deduction looks wrong, open it and check.', '这一场的完整对话已经存在这台设备上——麦克风听到的每一句、考官每句话记到了什么。觉得哪条扣分不对，点开核对。', 'span')}
      <div class="btn-row" style="margin-top:8px"><a class="btn secondary" href="#/examiner-log/${run.sid}">${ico('list')} ${t('Full conversation record', '完整对话记录')}</a></div></div>
    <div class="btn-row"><a class="btn" href="#/examiner">${t('Another station', '再来一场')}</a><a class="btn ghost" href="#/practical">${t('Practical', '实操')}</a></div>`;
  const nx = el.querySelector('#exMockNext');
  if (nx) nx.onclick = () => { S.examinerMock.stage = 'trauma'; save(); run = null; nav('/examiner-run/' + S.examinerMock.ids.trauma); };
  const rb = el.querySelector('#exReadFb');
  if (rb) rb.onclick = () => speak([{ role: 'examiner', text: fb.examinerFeedbackEn }], true);
}

/* ---------------- saved session records: list + viewer ---------------- */
const pad2 = n => String(n).padStart(2, '0');
const stamp = ms => { const d = new Date(ms); return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(d.getHours())}:${pad2(d.getMinutes())}`; };
const WHO = { candidate: 'You', examiner: 'Examiner', patient: 'Patient', partner: 'Partner' };
const who = r => WHO[r] || (String(r).charAt(0).toUpperCase() + String(r).slice(1));
const recLen = rec => rec.endMs != null ? rec.endMs : (rec.log.length ? rec.log[rec.log.length - 1].t : 0);
function recStatus(rec) {
  const f = rec.result && rec.result.form;
  if (f) return { text: f.autofail ? 'FAIL (critical)' : f.score + '%', color: f.pass ? 'var(--green)' : 'var(--red)' };
  const liveNow = S.examinerRun && S.examinerRun.sid === rec.sid;
  return { text: liveNow ? t('in progress', '进行中') : rec.status === 'abandoned' ? t('abandoned', '已放弃') : t('not finished', '未完成'), color: 'var(--ink-3)' };
}
// what the examiner credited for one candidate line: stored on the line, or (older lines) matched by its time
const gotOf = (rec, l) => [...new Set(l.got || (rec.events || []).filter(e => e.t === l.t).map(e => e.name))];
const undLabel = l => l.und ? `${t('understood as', '考官听成')}: “${esc(l.und)}”` : '';
const viaLabel = l => l.via === 'voice' ? '🎤 ' + t('voice', '语音') : l.via === 'voice-edited' ? '🎤 ' + t('voice, then corrected by hand', '语音，手动改过') : l.via === 'typed' ? '⌨ ' + t('typed', '打字') : '';
function recordsCard() {
  const recs = archLoad().slice().reverse();
  return `<div class="card"><h3 style="margin-top:0">${ico('list')} ${t('Saved conversations', '保存的完整对话')}</h3>
    ${bi(`Your last ${ARCH_MAX} stations, word for word: every line the microphone heard, every reply, what the examiner credited for each line, and the grading form. Stored only in this browser — open one to copy or download it.`,
         `最近 ${ARCH_MAX} 场考站的完整记录：麦克风听到的每一句、考官的每一句回答、每句话记到了什么、还有扣分表。只存在这台设备的浏览器里——点开可以复制或下载。`)}
    ${recs.length ? `<div class="list">${recs.map(r => { const st = recStatus(r); return `
      <div class="list-row">
        <div><b>${esc(r.title)}</b><div class="tiny muted">${stamp(r.startedAt)} · ${esc(String(r.track).toUpperCase())} · ${r.log.filter(l => l.role === 'candidate').length} ${t('lines', '句')} · <b style="color:${st.color}">${st.text}</b></div></div>
        <a class="btn ghost" href="#/examiner-log/${r.sid}">${t('Open', '打开')}</a>
      </div>`; }).join('')}</div>` : `<p class="tiny muted">${t('Nothing saved yet — records start with your next station.', '还没有记录——从你下一场考站开始保存。')}</p>`}
  </div>`;
}
function recText(rec) {
  const L = [], f = rec.result && rec.result.form;
  L.push('BC Medic Prep - AI Examiner - session record');
  L.push(`Station : ${rec.title} (${rec.id})${rec.type ? ' - ' + rec.type : ''}`);
  L.push(`Level   : ${String(rec.track).toUpperCase()}`);
  L.push(`Started : ${stamp(rec.startedAt)} - call length ${fmt(recLen(rec))}` + (rec.heldMs ? ` on the exam clock (+ ${fmt(rec.heldMs)} waiting for the examiner's answers, not counted)` : ''));
  L.push('Result  : ' + (f ? (f.autofail ? 'FAIL (critical deduction)' : `${f.score}% (${f.pass ? 'PASS' : 'FAIL'})`) + `, ${f.rows.length} deductions` : rec.status === 'abandoned' ? 'abandoned, not graded' : 'not finished, not graded'));
  L.push(`Input   : voice ${rec.voice ? 'on' : 'off'}${rec.voice ? ', hands-free ' + (rec.handsFree ? 'on' : 'off') : ''} - site v${rec.app}`);
  L.push(`Browser : ${rec.ua}`);
  if (rec.dispatch) L.push('', 'Dispatch: ' + rec.dispatch);
  L.push('', '==== TRANSCRIPT ====');
  for (const l of rec.log) {
    if (l.role !== 'candidate') { L.push(`[${fmt(l.t)}] ${who(l.role).toUpperCase()}: ${l.text}`); continue; }
    const tag = [l.via, l.conf != null ? `recognition confidence ${Math.round(l.conf * 100)}%` : ''].filter(Boolean).join(', ');
    L.push(`[${fmt(l.t)}] YOU${tag ? ' (' + tag + ')' : ''}: ${l.text}`);
    if (l.heard) L.push(`        microphone heard: ${l.heard}`);
    if (l.und) L.push(`        examiner understood: ${l.und}`);
    const g = gotOf(rec, l);
    L.push(`        -> credited: ${g.length ? g.join(', ') : 'nothing'}`);
    if (l.silent) L.push('        -> the examiner said nothing to this line');
    if (l.flags) L.push('        -> flags: ' + l.flags.join(', '));
    if (l.err) L.push('        -> connection error: ' + l.err);
  }
  L.push('', '==== EVERYTHING THE EXAMINER CREDITED ====');
  if (!(rec.events || []).length) L.push('(nothing)');
  for (const e of rec.events || []) L.push(`[${fmt(e.t)}] ${e.name}${e.components && e.components.length ? ' {' + e.components.join(', ') + '}' : ''}${e.quote ? ' - "' + e.quote + '"' : ''}`);
  if (f) {
    L.push('', '==== GRADING FORM ====');
    let sec = null;
    for (const row of f.rows) {
      if (row.section !== sec) { sec = row.section; L.push(`[${sec}]`); }
      L.push(`  -${row.weight}%  ${row.nameEn} - ${row.errorEn}`);
      const ev = row.evidence;
      if (ev && (ev.quote || ev.t != null)) L.push(`         evidence: ${ev.t != null ? '[' + fmt(ev.t) + '] ' : ''}${ev.quote || ''}${row.source === 'examiner-judgement' ? ' (examiner judgement)' : ''}`);
    }
    if (!f.rows.length) L.push('No deductions.');
    L.push('', '==== TIMELINE ====');
    (f.vitalsSets || []).forEach((v, i) => L.push(`Vitals set ${i + 1}: ${fmt(v.start)} -> ${v.complete != null ? fmt(v.complete) : 'incomplete'}`));
    const tr = f.transport || {}, cl = rec.result.closing || {};
    L.push(`Transport category: ${tr.decided ? String(tr.decided).toUpperCase() : 'none'} (correct: ${String(tr.correct || '').toUpperCase()}) - packaged: ${tr.packagedAt != null ? fmt(tr.packagedAt) : 'no'}`);
    L.push(`Notification: ${cl.notification && cl.notification.given ? 'given' : 'not given'} - Hand-off: ${cl.handoff && cl.handoff.given ? 'given' : 'not given'}`);
    const an = (rec.result.audit && rec.result.audit.notes) || [];
    if (an.length) { L.push('', '==== SECOND LOOK AT THE WHOLE CALL ===='); for (const n of an) L.push(`${n.kind === 'credited' ? '+ credited' : '- removed'} [${fmt(n.t)}] ${n.what}${n.quote ? ' - "' + n.quote + '"' : ''}`); }
  }
  const pcr = PCR_FIELDS.filter(([k]) => rec.pcr && (rec.pcr[k] || '').trim());
  if (pcr.length) {
    L.push('', '==== PCR ====');
    const n = pcrNotes(rec.pcr, rec.result);
    if (n) {
      if (!n.scored) L.push('(not scored - notes only)');
      if (n.missing.length) L.push('Empty fields: ' + n.missing.join(', '));
      for (const m of n.mismatches) L.push('Does not match the call: ' + m);
    }
    for (const [k, label] of pcr) L.push(`${label}: ${rec.pcr[k].trim()}`);
  }
  const fb = rec.result && rec.result.feedback;
  if (fb) {
    L.push('', '==== EXAMINER FEEDBACK ====', fb.examinerFeedbackEn || '');
    if (fb.coachDebriefEn) L.push('', '==== COACH DEBRIEF ====', fb.coachDebriefEn);
  }
  return L.join('\n');
}
async function copyText(text) {
  try { await navigator.clipboard.writeText(text); return true; } catch (e) {}
  try {
    const ta = document.createElement('textarea');
    ta.value = text; ta.style.cssText = 'position:fixed;top:0;left:0;opacity:0';
    document.body.appendChild(ta); ta.select();
    const ok = document.execCommand('copy'); ta.remove(); return ok;
  } catch (e) { return false; }
}
export async function renderExaminerLog(el, sid) {
  const rec = archLoad().find(r => r.sid === sid);
  const back = `<a class="back-link" href="#/examiner">← ${t('AI Examiner', '考官机器人')}</a>`;
  if (!rec) { el.innerHTML = `${back}<div class="card"><p>${t('This record is no longer on this device.', '这台设备上已经没有这条记录了。')}</p></div>`; return; }
  const st = recStatus(rec), zh = S.lang !== 'en', fb = rec.result && rec.result.feedback;
  const said = rec.log.filter(l => l.role === 'candidate');
  el.innerHTML = `${back}
    <div class="card">
      <h2 style="margin-top:0">${esc(rec.title)}</h2>
      <div class="tiny muted">${stamp(rec.startedAt)} · ${esc(String(rec.track).toUpperCase())}${rec.type ? ' · ' + esc(rec.type) : ''} · ${rec.voice ? '🎤 ' + t('voice', '语音') + (rec.handsFree ? ' (' + t('hands-free', '免手动') + ')' : '') : '⌨ ' + t('typing', '打字')}</div>
      <div class="stat-row" style="margin-top:10px">
        <div class="stat"><b style="color:${st.color}">${st.text}</b><span>${t('result', '结果')}</span></div>
        <div class="stat"><b>${said.length}</b><span>${t('lines you said', '你说的句数')}</span></div>
        <div class="stat"><b>${(rec.events || []).length}</b><span>${t('actions credited', '记到的动作')}</span></div>
        <div class="stat"><b>${fmt(recLen(rec))}</b><span>${t('call length', '出勤时长')}</span></div>
      </div>
      <div class="btn-row">
        <button class="btn" id="lgCopy">${t('Copy everything', '复制全部')}</button>
        <button class="btn secondary" id="lgDl">${t('Download .txt', '下载 .txt')}</button>
        ${navigator.share ? `<button class="btn secondary" id="lgShare">${t('Share', '发送 / 分享')}</button>` : ''}
        <button class="btn ghost" id="lgDel">${t('Delete', '删除')}</button>
      </div>
      <p class="tiny" id="lgMsg" style="min-height:1.2em"></p>
      <p class="tiny muted">${t('This record exists only in this browser. To report a problem with the examiner, copy or download it and send it along.', '这份记录只存在这台设备的浏览器里。要反馈考官的问题，复制或下载后发出来就行。')}</p>
    </div>
    <div class="card">
      <h3 style="margin-top:0">${ico('film')} ${t('The whole conversation', '完整对话')}</h3>
      ${bi('Your lines are exactly what the examiner received. Under each one: how it got in (voice or typing) and what the examiner credited for it. If the words are not what you said, the microphone misheard; if the words are right but nothing was credited, the examiner missed it.',
           '你的每一句都是考官实际收到的原文。每句下面写着：怎么输入的（语音还是打字）、考官从这句话里记到了什么。字不是你说的那样＝麦克风听错了；字是对的却什么都没记到＝考官漏判了。')}
      <div class="ex-chat full">${rec.log.map(l => {
        const line = `<div class="ex-line ${esc(l.role)}"><span class="ex-who">${who(l.role)} <i>${fmt(l.t)}</i></span><div>${esc(l.text)}</div></div>`;
        if (l.role !== 'candidate') return line;
        const g = gotOf(rec, l), bits = [];
        if (viaLabel(l)) bits.push(viaLabel(l) + (l.conf != null ? ` · ${t('recognition confidence', '识别把握')} ${Math.round(l.conf * 100)}%` : ''));
        if (l.heard) bits.push(`${t('microphone heard', '麦克风原本听到')}: “${esc(l.heard)}”`);
        if (l.und) bits.push(undLabel(l));
        bits.push(g.length ? `${t('credited', '记到')}: <b>${g.map(esc).join(', ')}</b>` : `<span class="none">${t('nothing credited', '什么都没记到')}</span>`);
        if (l.silent) bits.push(t('examiner said nothing', '考官没回应'));
        if (l.flags) bits.push('⚠ ' + l.flags.map(esc).join(', '));
        if (l.err) bits.push('⚠ ' + esc(l.err));
        return line + `<div class="ex-got">${bits.join(' · ')}</div>`;
      }).join('')}</div>
    </div>
    ${rec.result ? formCards(rec.result, zh) + auditCard(rec.result) : `<div class="notice">${bi('This station was not graded, so there is no grading form — only the conversation above.', '这一场没有打分，所以没有扣分表——只有上面的对话。', 'span')}</div>`}
    ${pcrCard(rec.pcr, rec.result)}
    ${fb ? `<div class="card"><h3 style="margin-top:0">${t("Examiner's verbal feedback", '考官口头反馈')}</h3><p>${esc(fb.examinerFeedbackEn || '')}</p>
      ${fb.coachDebriefEn ? `<h4 class="ex-sec">${t('Coach debrief', '教练复盘')}</h4><p>${esc(zh ? fb.coachDebriefZh || fb.coachDebriefEn : fb.coachDebriefEn)}</p>` : ''}</div>` : ''}`;
  const msg = el.querySelector('#lgMsg'), text = () => recText(rec);
  const name = `examiner-${rec.id}-${stamp(rec.startedAt).replace(/[: ]/g, '-')}.txt`;
  el.querySelector('#lgCopy').onclick = async () => {
    msg.textContent = (await copyText(text())) ? t('Copied — paste it wherever you want to send it.', '已复制——到要发的地方粘贴就行。') : t('Copy was blocked by the browser — use Download instead.', '浏览器不让复制——改用下载。');
  };
  el.querySelector('#lgDl').onclick = () => {
    // the readable record, then the raw data (event ids, evidence) for whoever debugs it
    const blob = new Blob([text() + '\n\n==== RAW DATA ====\n' + JSON.stringify(rec)], { type: 'text/plain;charset=utf-8' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob); a.download = name; a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 5000);
    msg.textContent = t('Saved as ', '已保存为 ') + name;
  };
  const sh = el.querySelector('#lgShare');
  if (sh) sh.onclick = () => { navigator.share({ title: 'AI Examiner — ' + rec.title, text: text() }).catch(() => {}); };
  const del = el.querySelector('#lgDel');
  del.onclick = () => armed(del, t('Tap again to delete', '再点一次确认删除'), () => { archSave(archLoad().filter(r => r.sid !== sid)); nav('/examiner'); });
}
