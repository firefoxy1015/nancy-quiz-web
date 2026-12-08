# -*- coding: utf-8 -*-
"""AI Examiner API for the BC EMR/PCP exam-prep site.

Stateless: the browser keeps the whole run (log + events) and sends it back on
every call. The server owns the sheets, the model channel and the scoring engine.
"""
import concurrent.futures, datetime, json, os, re, time
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import Any, Dict, List, Optional

import engine, prompts, llm

app = FastAPI(title='bcprep examiner')
# Addresses the site is served from. Always allowed, on top of EXAMINER_ORIGINS (the Render variable replaces the default list).
SITE_ORIGINS = ['https://firefoxy1015.github.io', 'https://bcmedicprep.com']
ORIGINS = sorted(set(SITE_ORIGINS) | {o.strip() for o in os.environ.get('EXAMINER_ORIGINS', 'http://localhost:8765,http://127.0.0.1:8765').split(',') if o.strip()})
app.add_middleware(CORSMiddleware, allow_origins=ORIGINS, allow_methods=['*'], allow_headers=['*'])

DAILY_CAP = int(os.environ.get('EXAMINER_DAILY_CAP', '4'))
_usage: Dict[str, Dict[str, int]] = {}


def _today():
    return datetime.date.today().isoformat()


def _count(device, inc=0):
    day = _usage.setdefault(_today(), {})
    for k in [k for k in _usage if k != _today()]:
        _usage.pop(k, None)
    day[device] = day.get(device, 0) + inc
    return day[device]


def fmt_t(ms):
    s = max(0, int(ms // 1000))
    return f'{s // 60:02d}:{s % 60:02d}'


class StartReq(BaseModel):
    scenarioId: str
    track: str


class TurnReq(BaseModel):
    scenarioId: str
    track: str
    elapsedMs: int
    text: str
    log: List[Dict[str, Any]] = []
    events: List[Dict[str, Any]] = []
    fired: List[str] = []
    alts: List[str] = []   # the speech recogniser's other guesses for this line (optional)


class FinishReq(BaseModel):
    scenarioId: str
    track: str
    endMs: int
    log: List[Dict[str, Any]] = []
    events: List[Dict[str, Any]] = []
    pcr: Dict[str, Any] = {}


@app.get('/health')
def health():
    return {'ok': True, 'channels': [c['name'] for c in llm.CHANNELS], 'model': llm.MODEL, 'sheets': engine.list_sheets()}


@app.get('/api/examiner/scenarios')
def scenarios():
    return {'scenarios': engine.list_sheets()}


@app.post('/api/examiner/start')
def start(req: StartReq, x_device: Optional[str] = Header(default=None)):
    if req.track not in ('emr', 'pcp'):
        raise HTTPException(400, 'track must be emr or pcp')
    try:
        sheet = engine.load_sheet(req.scenarioId)
    except FileNotFoundError:
        raise HTTPException(404, 'unknown scenario')
    device = x_device or 'anon'
    if _count(device) >= DAILY_CAP:
        raise HTTPException(429, f'daily limit of {DAILY_CAP} examiner sessions reached')
    n = _count(device, 1)
    sc = sheet['scene']
    return {
        'scenario': {'id': sheet['id'], 'titleEn': sheet['titleEn'], 'type': sheet['type'],
                     'patientSex': (sheet.get('patient') or {}).get('sex', '')},
        'brief': {'dispatchEn': sheet['dispatchEn'], 'dispatchUpdateEn': sheet.get('dispatchUpdateEn'),
                  'equipmentEn': sc.get('equipmentEn', []), 'partnerEn': sc.get('partnerEn', ''),
                  'trackNoteEn': (sheet.get('trackNotes') or {}).get(req.track + 'En', '')},
        'expectedCount': len(engine.applicable_expected(sheet, req.track)),
        'dailyLeft': max(0, DAILY_CAP - n),
    }


def _normalize_events(sheet, track, raw, t):
    drug_keys = {d['key'] for d in sheet.get('drugs', [])}   # out-of-licence drugs too: the sheet's guard rules judge them
    moves = set(sheet.get('majorMoves', []))
    specials = {s['key'] for s in sheet.get('specialEvents', [])}
    valid_eids = {e['eid'] for e in sheet['expected']}
    out = []
    for e in raw or []:
        typ, key = e.get('type', ''), (e.get('key') or '').strip().lower()
        if typ == 'drug':
            if key not in drug_keys:
                continue
            name = f'drug:{key}'
        elif typ == 'move':
            if key not in moves:
                continue
            name = f'move:{key}'
        elif typ == 'special':
            if key not in specials:
                continue
            name = key
        elif typ == 'transport':
            if key not in ('rtc', 'non-rtc'):
                continue
            name = f'transport:{key}'
        elif typ == 'unclear':
            continue
        elif typ in engine.items():
            name = typ
        else:
            continue
        out.append({'t': t, 'name': name, 'eids': [x for x in (e.get('eids') or []) if x in valid_eids],
                    'quote': (e.get('quote') or '')[:300], 'components': [c.lower() for c in (e.get('components') or [])][:8]})
    return out


HISTORY_WINDOW = 40   # log lines sent back with every turn: answering one line never needs the whole call


def _history_messages(log):
    """Rebuild the recent conversation. Candidate turns become user messages (with the
    engine note that preceded them); simulation lines become assistant text."""
    cut = len(log) > HISTORY_WINDOW
    msgs = []
    buf_user, buf_asst = [], []
    for entry in log[-HISTORY_WINDOW:]:
        role = entry.get('role')
        line = entry.get('text', '')
        if role == 'candidate':
            if buf_asst:
                msgs.append({'role': 'assistant', 'content': '\n'.join(buf_asst)}); buf_asst = []
            buf_user.append(f"[{fmt_t(entry.get('t', 0))}] Candidate: {entry.get('und') or line}")
        elif role == 'engine':
            buf_user.append(f"[ENGINE] {line}")
        else:
            if buf_user:
                msgs.append({'role': 'user', 'content': '\n'.join(buf_user)}); buf_user = []
            buf_asst.append(f"[{role.capitalize()}] {line}")
    if buf_asst:
        msgs.append({'role': 'assistant', 'content': '\n'.join(buf_asst)})
    if buf_user:
        msgs.append({'role': 'user', 'content': '\n'.join(buf_user)})
    # the API requires alternation starting with user; merge any accidental doubles
    merged = []
    for m in msgs:
        if merged and merged[-1]['role'] == m['role']:
            merged[-1]['content'] += '\n' + m['content']
        else:
            merged.append(m)
    if merged and merged[0]['role'] == 'assistant':
        merged.insert(0, {'role': 'user', 'content': '[ENGINE] (earlier part of the call not shown)' if cut else '[ENGINE] Simulation started.'})
    return merged


VITAL_WORDS = {'blood-pressure': ['bp', 'blood pressure', 'systolic'],
               'pulse': ['pulse', 'heart rate', 'regular', 'strong', 'weak', 'thready', 'bounding', 'strength', 'rhythm'],
               'respirations': ['resp', 'breath', 'shallow', 'laboured', 'labored', 'depth'],
               'gcs': ['gcs'], 'pulse-oximetry': ['spo2', 'sat', 'oximet'], 'blood-glucose': ['bgl', 'glucose', 'sugar'],
               'temperature': ['temp'], 'pupils': ['pupil', 'reactive'],
               'skin-vitals': ['skin', 'pale', 'cool', 'diaphoretic', 'sweaty', 'clammy', 'flushed', 'cyanotic']}   # incl. the words of a vital's components


VALUE_LINE = re.compile(r'\b\d+(\.\d+)?\s*(mmol|millimol\w*|percent|%|over \d+|beats|breaths|degrees|celsius|per minute|a minute)|\b\d{2,3}\b', re.I)
VITAL_STOP = {'pulse', 'resps', 'skin', 'pupils', 'blood', 'sugar', 'temp', 'spo2', 'with', 'that', 'this', 'equal', 'room', 'still', 'both'}


def _strip_vital_lines(say, vital_events, engine_lines=()):
    """The engine speaks vitals. Drop the model's own examiner lines that would say the same thing twice: a line with a
    value in it (the engine is the only source of values), or a line about that vital that shares its words with the
    engine's line. A line about something ELSE in the same assessment (skin turgor, capillary refill) stays."""
    if not vital_events:
        return say
    names = [w for v in vital_events for w in VITAL_WORDS.get(v['name'], [])]
    said = set(w for l in engine_lines for w in re.findall(r'[a-z]{4,}', l.lower())) - VITAL_STOP

    def twice(s):
        low = s['text'].lower()
        if s['role'] != 'examiner':
            return False
        if VALUE_LINE.search(low) and len(low.split()) <= 10:   # a short line with a figure in it is a value being given
            return True
        if not any(w in low for w in names):
            return False
        return not engine_lines or bool(said & set(re.findall(r'[a-z]{4,}', low)))
    return [s for s in say if not twice(s)]


FILLER = re.compile(r"^\s*(ok(ay)?|alright|all right|noted|understood|acknowledged|sure|go ahead|proceed|continue|carry on)"
                    r"([\s,.!-]+(go ahead|and|then|please|count|counting|proceed|continue|carry on|noted))*[\s.!]*$", re.I)


CLARIFY = re.compile(r'\bwhat (are|exactly are) you (assessing|checking|looking for|looking at|asking)\b|\brepeat (that|it)\b|\bsay (that|it) again\b|\bcan.?t answer that\b', re.I)   # dropped whenever the engine gave the vital asked for


# a line of history told by someone at the scene ("Care aide: ...", "Her husband says ..."): never the examiner giving a dose away
ATTRIBUTED = re.compile(r"^\s*(?:the |her |his |a )?[a-z][\w' -]{1,28}?(?: says| adds| tells you| answers| replies| explains)?\s*:"
                        r"|^\s*(?:he|she|they|the \w+|her \w+|his \w+)(?: \w+)? (?:says|say|adds|tells you|answers|replies|explains)\b", re.I)
QUESTION_RX = re.compile(r"^\s*(?:(?:ok(?:ay)?|so|and|um+|uh+|now|then|sir|ma'?am|partner|hello|hi)[\s,]+)*"
                         r"(?:what|whats|what's|how|when|where|who|which|why|is|are|was|were|do|does|did|can|could|has|have|had|any|will|would)\b"
                         r"|\b(?:what is|what are|what's|whats|how is|how are|how much|how many|is there|are there|do i (?:see|hear|find|feel)|can you tell)\b", re.I)


def _is_question(raw, heard):
    return '?' in (heard or '') or bool(QUESTION_RX.search(raw or ''))


def _dose_leak(line, sheet, readings, question):
    """The examiner must not tell the candidate a treatment dose ("160 milligrams, chewed" after "i give ASA").
    Not a leak: the patient or a bystander giving the history (home medications come with their doses), an answer to a
    question, and any line that is not about one of the station's own drugs."""
    if question or line.get('role') != 'examiner' or not re.search(engine.DOSE, line['text'].lower()) or ATTRIBUTED.search(line['text']):
        return False
    names = [a.lower() for d in sheet.get('drugs', []) for a in [d['key'].replace('-', ' ')] + (d.get('namesEn') or []) if len(a) >= 3]
    hay = (line['text'] + ' . ' + ' . '.join(readings)).lower()
    return any(re.search(r'\b' + re.escape(a) + r'\b', hay) for a in names)


def _mistake_keys(sheet):
    """Special events that are mistakes (they cost points, and many of them make the patient deteriorate)."""
    return {sp['key'] for sp in sheet.get('specialEvents', [])} & engine.bad_act_names(sheet)


VITAL_FIGURE = re.compile(r"\b(resp\w*( rate)?|breathing( rate)?|rate|pulse|heart rate|spo2|sats?|saturation|bp|blood pressure|gcs|temp\w*|glucose|sugar)\b[^,.;]{0,30}?\b\d{1,3}(\.\d)?\b"
                          r"|\b\d{2,3} over \d{2,3}\b|\b\d{2,3} ?(%|percent)", re.I)


def _no_invented_figures(line, known):
    """The examiner model may quote a figure the sheet gives or one that was already said; a vital-sign figure from
    nowhere ("respiratory rate 24, SpO2 94%" in a reassessment) is taken out - the engine is the only source of those."""
    if line.get('role') != 'examiner' or not VITAL_FIGURE.search(line['text']):
        return line
    keep = []
    for clause in re.split(r'(?<=[.;])\s+|,\s+', line['text']):
        figs = re.findall(r'\d+(?:\.\d+)?', clause)
        if VITAL_FIGURE.search(clause) and any(f not in known for f in figs):
            continue
        keep.append(clause)
    text = ', '.join(keep).strip()
    text = re.sub(r',\s*(?=[A-Z])', '. ', text)   # clauses that were sentences stay sentences
    if not text:
        return None
    return dict(line, text=text if text[-1] in '.!?' else text + '.')


def _filler(line):
    """Examiner acknowledgements carry no information; real examiners stay silent."""
    return line.get('role') == 'examiner' and bool(FILLER.match(line.get('text', '')))


def _recorded_note(events):
    seen = []
    for e in events:
        n = e.get('name', '')
        if n and not n.startswith('state:') and n not in seen:
            seen.append(n)
    return ', '.join(seen[-80:])


def _labels(events, sheet):
    """What was credited for a line, in words the candidate can read. Bad acts are not shown during the call (that would be a warning)."""
    bad = engine.bad_act_names(sheet)
    drug = {d['key']: (d.get('namesEn') or [d['key']])[0] for d in sheet.get('drugs', [])}
    out, seen = [], set()
    for e in events:
        n = e['name']
        if n in seen or n in bad or n.startswith('state:'):
            continue
        seen.add(n)
        it = engine.items().get(n)
        if it:
            en, zh = it['nameEn'], it.get('nameZh') or it['nameEn']
        elif n.startswith('drug:'):
            en, zh = 'gave ' + drug.get(n[5:], n[5:]), '给药 ' + drug.get(n[5:], n[5:])
        elif n.startswith('move:'):
            en, zh = 'move: ' + n[5:].replace('-', ' '), '搬运：' + n[5:].replace('-', ' ')
        elif n.startswith('transport:'):
            en, zh = 'transport category ' + n[10:].upper(), '转运分级 ' + n[10:].upper()
        else:
            en = zh = n.replace('-', ' ')
        out.append({'name': n, 'en': en, 'zh': zh})
    return out


def _candidate_spellings(log):
    """Every candidate line of the log in each of its readings (as recognised, repaired, as understood)."""
    out = []
    for e in log:
        if e.get('role') != 'candidate':
            continue
        seen = []
        for r in engine.spellings(e.get('text', ''), e.get('und')) + [e.get('text', '')]:
            if r and r not in seen:
                seen.append(r)
        out.append({'t': e.get('t', 0), 'readings': seen, 'said': ' '.join(engine.spellings(e.get('text', ''), e.get('und'))),
                    'rep': engine.read_as_report(e)})   # whether the live examiner read that line as a report
    return out


def _report_lines(prior, now=None):
    """Input for engine.report_chain: the earlier candidate lines (as repaired, never the raw mis-hearing) and, if given, the newest."""
    return [{'t': c['t'], 'text': c['said'], 'rep': c['rep']} for c in prior] + ([now] if now else [])


@app.post('/api/examiner/turn')
def turn(req: TurnReq):
    sheet = engine.load_sheet(req.scenarioId)
    track = req.track
    t = req.elapsedMs
    fired = set(req.fired)
    vset = engine.current_vitals_set(sheet, req.events, t, fired)
    due = engine.due_state_changes(sheet, req.events, t, fired)
    engine_lines = []
    prior = _candidate_spellings(req.log)
    # a radio report / hand-off is usually spoken as several short lines: the candidate is reporting, not measuring or treating
    before = engine.report_chain(_report_lines(prior))
    last = prior[-1]['t'] if prior else None
    maybe_report = bool(engine.REPORT_RX.search(engine.asr_fix(req.text))) or (last in before and t - last <= engine.REPORT_GAP_MS)
    # fast lane: a line that is nothing but a vitals request is answered by the engine alone (instant, no model call)
    quick = [] if (due or t >= engine.EXAM_MS or engine.REPORT_RX.search(engine.asr_fix(req.text))) else engine.pure_vitals_request(req.text, t, req.events)
    if quick:
        inp, ch, status = {'heard': '', 'say': [], 'events': [], 'flags': []}, 'engine', 'ok'
    else:
        note = [f'time {fmt_t(t)}']
        for sc in due:
            note.append(f'STATE CHANGE "{sc["id"]}" is now in effect; deliver its examinerLineEn now: "{sc.get("examinerLineEn","")}"')
            fired.add(sc['id'])
        if t >= engine.EXAM_MS:
            note.append('TIME IS UP: say only "[Examiner] Time. The scenario is over. Please complete your patient care report." and record events for this final utterance.')
        if t >= 12 * 60000 and not maybe_report and not any(e['name'].startswith('transport:') for e in req.events):
            note.append('No transport category recorded yet: if the candidate has not conveyed RTC/non-RTC by action, you may ask "What is your transport category and where are we in your timeline?"')
        if maybe_report:
            note.append('the candidate is giving (or has just been giving) a radio report / hand-off: if this line is part of that report, '
                        'record it as notification or hand-off-report and NOTHING else - no vitals, no drugs; if they have gone back to the '
                        'patient, record the line normally')
        g = vset.get('gcs') or {}
        if isinstance(g, dict) and g.get('v') in (1, 2, 3, 4):   # so that the patient who is played matches the GCS the engine will state
            note.append('patient right now: ' + {1: 'makes no sound at all', 2: 'only moans, no words', 3: 'only odd words that do not fit the question - cannot answer; a bystander answers',
                                                 4: 'answers, but confused and slow'}[g['v']] + ' (do not say a score)')
        rec = _recorded_note(req.events)
        if rec:
            note.append('recorded so far: ' + rec)
        system = prompts.build_system(sheet, track, vset, fired)
        user = f"[ENGINE] {' | '.join(note)}\n[{fmt_t(t)}] Candidate: {req.text}"
        alts = [a.strip()[:300] for a in (req.alts or []) if a and a.strip() and a.strip().lower() != req.text.strip().lower()][:3]
        if alts:
            user += "\n(the speech recogniser's other guesses for this same line: " + ' / '.join(alts) + ')'
        try:
            inp, ch, status = llm.tool_call(system, _history_messages(req.log) + [{'role': 'user', 'content': user}], prompts.turn_tool(sheet, track), fast=True)
        except RuntimeError:
            inp, ch, status = None, 'none', 'unavailable'
        if status != 'ok' or not inp:   # the model failed: the engine still credits what the words plainly say
            inp = {'heard': '', 'say': [], 'events': [], 'flags': [f'model-{status}']}
    heard = engine.own_words(req.text, (inp.get('heard') or '').strip()[:600])
    readings = engine.spellings(req.text, heard)
    model_ok = not quick and not any(f.startswith('model-') for f in inp.get('flags', []))
    as_report = next((e.get('type') for e in (inp.get('events') or []) if e.get('type') in ('notification', 'hand-off-report')), False)
    said_else = bool(quick) or (model_ok and bool(inp.get('events')))   # recorded something that is not a report: the candidate has moved on
    chain = engine.report_chain(_report_lines(prior, {'t': t, 'text': ' '.join(readings), 'rep': as_report or (False if said_else else None)}))
    in_report = t in chain
    raw_events = engine.guard_model_events(_normalize_events(sheet, track, inp.get('events'), t), readings, sheet)
    # the engine's own detectors look only at ACCEPTED history: a model event that merge_events later rejects
    # (bad quote, conditional transport, report line) must not have suppressed the engine's correct one
    if in_report:   # every line of a report is that report (the line that opened it says which): nothing else is credited from it
        kind = chain[t]
        raw_events = [dict(e, name=kind) for e in raw_events if e['name'] in ('notification', 'hand-off-report')][:1]
        own = [] if raw_events else [{'t': t, 'name': kind, 'eids': [], 'quote': req.text[:120], 'components': ['keyword']}]
    else:
        own = list(quick)
        own += [e for e in engine.detect(readings, sheet, track, t, req.events) if e['name'] not in {q['name'] for q in quick}]
        own += engine.context_drug_events(readings, sheet, t, prior, {e['name'] for e in raw_events + own})
    raw_events += own
    if any(e['name'] == 'rapid-body-survey' for e in raw_events):   # the survey names the regions, it does not examine them: no pe-* from it,
        raw_events = [e for e in raw_events if not e['name'].startswith('pe-')]   # whoever reported it (the model or the sheet's trigger words)
    cand_lines = [{'t': c['t'], 'text': r} for c in prior for r in c['readings']] + [{'t': t, 'text': r} for r in readings + [req.text]]
    respeak = []
    events, vital_events = engine.merge_events(req.events, raw_events, cand_lines, t, strict=engine.bad_act_names(sheet), respeak=respeak)
    question = _is_question(req.text, heard)
    # a vital asked again within the same minute is one measurement, but the question is still answered - when it IS a question:
    # "ok pupils equal and reactive" is the candidate noting the answer, not asking again
    if not (quick or question or re.search(engine.READ_BACK_ASK, ' ' + engine._norm(' '.join(readings)) + ' ')):
        respeak = []
    asked = vital_events + respeak
    # the engine speaks the vitals, only what was measured, from the unlocked set (re-evaluated with the new events)
    vset_now = engine.current_vitals_set(sheet, req.events + events, t, fired)
    on_o2 = any(e['name'] in ('oxygen', 'state:oxygen-applied', 'skill-breathing-mgmt', 'drug:cpap') for e in req.events + events)
    spoken = {id(v): engine.format_vital(vset_now, v['name'], v.get('components'), on_oxygen=on_o2) for v in asked}

    # figures the examiner model may repeat: the sheet's own, anything already said in the call, and the candidate's words now
    known = set(re.findall(r'\d+(?:\.\d+)?', json.dumps(prompts.sheet_for_prompt(sheet, track, vset, fired)) + ' '
                           + ' '.join(e.get('text', '') for e in req.log) + ' ' + ' '.join(readings) + ' ' + req.text))

    def clean(lines):
        say = _strip_vital_lines([s for s in (lines or []) if s.get('text') and not _filler(s)], asked, [x for x in spoken.values() if x])
        if not due:   # the examiner never tells the candidate a treatment dose: that is the candidate's knowledge to show
            say = [s for s in say if not _dose_leak(s, sheet, readings, question)]
        if t < engine.EXAM_MS:   # only the clock ends the scenario (the browser announces it at 40:00); the model has been seen to say it early
            say = [s for s in say if not re.search(r'scenario is over|time is up|complete your patient care report', s['text'], re.I)]
        if asked:   # a pulse/BP/resp check is a defined assessment: the manual says give the value, not "what are you assessing?"
            say = [s for s in say if not (s['role'] == 'examiner' and CLARIFY.search(s['text']))]
        if question:   # a question is never answered with "what are you looking for?"
            say = [s for s in say if not (s['role'] == 'examiner' and re.search(r'what (are|exactly are) you (assessing|checking|looking)', s['text'], re.I))]
        if not due:
            say = [x for x in (_no_invented_figures(s, known) for s in say) if x]
        return say
    say = clean(inp.get('say'))
    flags = [f for f in inp.get('flags', []) if f]
    # a mistake that the live model pins on one line (and that may make the patient deteriorate) needs a second opinion
    mistakes = _mistake_keys(sheet)
    for e in [e for e in events if e['name'] in mistakes]:
        desc = next((sp.get('descriptionEn', '') for sp in sheet.get('specialEvents', []) if sp['key'] == e['name']), '')
        try:
            v, _, st = llm.tool_call(prompts.VERIFY_SYSTEM, [{'role': 'user', 'content': prompts.build_verify_user(
                e['name'], desc, _transcript(req.log[-12:]), req.text + (f' (understood as: {heard})' if heard else ''))}],
                prompts.verify_tool(), max_tokens=300, fast=True)
        except RuntimeError:
            v, st = None, 'unavailable'
        if st != 'ok' or not v or not v.get('happened'):
            events = [x for x in events if x is not e]
            flags.append('unconfirmed:' + e['name'])
    # a question that got nothing back (the model stayed silent, or its line was filtered): ask once more for the answer alone
    if model_ok and not in_report and question and not say and not asked and t < engine.EXAM_MS:
        nudge = (user + '\n[ENGINE] That line asks something and nothing was said back. Answer it now in ONE short line, in the right voice: '
                 'the finding from the sheet, the patient, or the bystander who knows (a bystander answers for a patient who cannot). '
                 'Already answered: say it again briefly. Not on the sheet: the examiner says "Nothing remarkable." or the person says "No." '
                 'Never a question back, never a dose of a drug the candidate is about to give. If the line truly asks nothing, return an empty say.')
        try:
            again, _, st = llm.tool_call(system, _history_messages(req.log) + [{'role': 'user', 'content': nudge}], prompts.turn_tool(sheet, track), fast=True)
        except RuntimeError:
            again, st = None, 'unavailable'
        if st == 'ok' and again:
            say = clean(again.get('say'))
            if say:
                flags.append('answered-on-retry')
    for v in asked:
        line = spoken[id(v)]
        if v in respeak and any(s['role'] == 'examiner' and any(w in s['text'].lower() for w in VITAL_WORDS.get(v['name'], [])) for s in say):
            continue   # asked again about a detail of it (skin turgor, capillary refill): the examiner's own answer stands, not the same line twice
        if line and line not in engine_lines:
            engine_lines.append(line)
    if not say and not engine_lines and not events and any(f.startswith('model-') for f in inp.get('flags', [])):
        say = [{'role': 'examiner', 'text': 'Sorry, say that again?'}]
    for sc in due:   # a fired state change is part of the record (e.g. ROSC starts the packaging clock)
        if sc['id'] in fired:
            events.append({'t': t, 'name': 'state:' + sc['id'], 'eids': [], 'quote': '', 'components': ['state']})
    return {'say': say, 'events': events, 'fired': sorted(fired), 'engineLines': engine_lines,
            'flags': flags[:6], 'channel': ch,
            'heard': heard if engine._norm(heard) != engine._norm(req.text) else '', 'credited': _labels(events, sheet)}


def _transcript(log):
    out = []
    for e in log:
        txt = e.get('text', '')
        if e.get('role') == 'candidate' and e.get('und') and engine._norm(e['und']) != engine._norm(txt):
            txt += f" (understood as: {e['und']})"
        out.append(f"[{fmt_t(e.get('t', 0))}] {e.get('role', '').capitalize()}: {txt}")
    return '\n'.join(out)


@app.post('/api/examiner/finish')
def finish(req: FinishReq):
    sheet = engine.load_sheet(req.scenarioId)
    track = req.track
    end_ms = min(req.endMs, engine.EXAM_MS)
    transcript = _transcript(req.log)
    # pass 1: engine-only form to know which items are already at their top weight
    pre = engine.score(sheet, track, req.events, end_ms)
    already_top = {r['itemId'] for r in pre['rows'] if r['weight'] >= engine.items().get(r['itemId'], {'weights': [r['weight']]})['weights'][0]}
    pcr_submitted = any((v or '').strip() for v in req.pcr.values()) if req.pcr else False
    targets = engine.audit_targets(sheet, track, req.events)

    def run_audit():   # re-read the whole call: credit what the live turns missed, drop what did not happen
        try:
            return llm.tool_call(prompts.AUDIT_SYSTEM, [{'role': 'user', 'content': prompts.build_audit_user(sheet, track, targets, transcript[-80000:])}],
                                 prompts.audit_tool(sheet, targets), model=llm.FINISH_MODEL, max_tokens=6000)
        except Exception as e:
            return None, 'none', f'error: {type(e).__name__}'

    said = engine.reports_by_kind([{'t': e.get('t', 0), 'text': e.get('und') or engine.asr_fix(e.get('text', '')), 'rep': engine.read_as_report(e)}
                                   for e in req.log if e.get('role') == 'candidate'])

    def run_closing():
        user = ('TRANSCRIPT:\n' + transcript[-60000:]
                + '\n\nTHE REPORTS, EACH PUT TOGETHER FROM ALL THE LINES IT WAS SPOKEN IN (judge what is missing on these):'
                + '\nRADIO NOTIFICATION: ' + (said.get('notification', {}).get('text') or '(none found by the engine - check the transcript)')
                + '\nHAND-OFF AT THE HOSPITAL: ' + (said.get('hand-off-report', {}).get('text') or '(none found by the engine - check the transcript)')
                + '\n\nSUBMITTED PCR:\n' + json.dumps(req.pcr, ensure_ascii=False, indent=1)
                + '\n\nENGINE DEDUCTIONS ALREADY MADE (do not duplicate):\n' + json.dumps([{k: r[k] for k in ('itemId', 'weight', 'errorEn')} for r in pre['rows']], ensure_ascii=False)
                + '\n\nQUALITY_CATALOGUE:\n' + json.dumps(prompts.quality_catalogue(already_top), ensure_ascii=False))
        return llm.tool_call(prompts.build_finish_system(sheet, track), [{'role': 'user', 'content': user}], prompts.finish_tool(),
                             model=llm.FINISH_MODEL, max_tokens=4000)

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        f_audit, f_closing = pool.submit(run_audit), pool.submit(run_closing)
        audit, _, audit_status = f_audit.result()
        inp, ch, status = f_closing.result()
    cand = _candidate_spellings(req.log)
    events, notes = engine.apply_audit(sheet, track, req.events, audit if audit_status == 'ok' else None, cand,
                                       report_ts=set(engine.report_chain(_report_lines(cand))))
    # (an omission - "not primed", "without a check" - is the audit's own job and cannot be shown from one line: only acts are re-read)
    found = [e for e in events if e['name'] in _mistake_keys(sheet) and 'audit' in (e.get('components') or []) and not engine.OMISSION_KEY_RX.search(e['name'])]
    if found:
        doses = [f"{(d.get('namesEn') or [d['key']])[0]}: {d.get('doseEn', '')}" for d in sheet.get('drugs', []) if d.get('licence', 'both') in ('both', track)]

        def holds(e):
            desc = next((sp.get('descriptionEn', '') for sp in sheet.get('specialEvents', []) if sp['key'] == e['name']), '')
            try:
                v, _, st = llm.tool_call(prompts.PICK_SYSTEM, [{'role': 'user', 'content': prompts.build_pick_user(
                    'a mistake', {'errorEn': e['name'].replace('-', ' ') + ' - ' + desc, 'weight': 'see the sheet', 'quote': e.get('quote', '')},
                    transcript[-60000:], doses)}], prompts.pick_tool(), model=llm.FINISH_MODEL, max_tokens=500)
                return st == 'ok' and bool(v) and bool(v.get('happened')) and len((v.get('error') or '').strip()) >= 12
            except Exception:
                return False
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            real = list(pool.map(holds, found))
        for e, k in zip(found, real):
            if not k:
                events = [x for x in events if x is not e]
                notes.append({'kind': 'removed', 't': e['t'], 'what': '"' + e['name'].replace('-', ' ') + '" was found by the first review, but it did not hold on a second reading',
                              'quote': (e.get('quote') or '')[:200]})
    closing, quality = engine.finalize_closing(inp if status == 'ok' else None, sheet, req.log, pcr_submitted)
    # the PCR (optional, never scored - only notes for a candidate who chose to write one): a field is missing only when
    # it is empty, and a "does not match" needs both sides quoted, word for word
    pc = closing.get('pcr') or {}
    pc['scored'] = False
    pc['missingFields'] = [k for k in (pc.get('missingFields') or []) if not str((req.pcr or {}).get(k) or '').strip()] if pcr_submitted else []
    claims = [m for m in (pc.get('mismatches') or []) if isinstance(m, str) and len(m) > 12 and not engine.same_figures(m)][:4] if pcr_submitted else []
    pc['mismatches'] = claims
    if claims:
        pcr_text, call_text = engine._norm(' '.join(str(v) for v in (req.pcr or {}).values())), engine._norm(transcript)
        # what the patient has, takes and shows is what the examiner / patient / bystanders said - never the candidate's own report
        told_text = engine._norm(' . '.join(e.get('text', '') for e in req.log if e.get('role') != 'candidate'))

        def real(claim):
            try:
                v, _, st = llm.tool_call(prompts.PCR_SYSTEM, [{'role': 'user', 'content': prompts.build_pcr_user(claim, req.pcr, transcript[-60000:])}],
                                         prompts.pcr_tool(), model=llm.FINISH_MODEL, max_tokens=400)
            except Exception:
                return False
            if st != 'ok' or not v or not v.get('happened'):
                return False
            pq, cq = engine._norm(v.get('pcrQuote', '')), engine._norm(v.get('callQuote', ''))
            field = claim.split(':', 1)[0].strip().lower()
            where = call_text if field in ('treatments', 'narrative') else told_text
            return len(pq) >= 3 and pq in pcr_text and len(cq) >= 3 and cq[:60] in where
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            kept = list(pool.map(real, claims))
        for c, k in zip(claims, kept):
            if not k:
                notes.append({'kind': 'removed', 't': end_ms, 'what': 'a PCR "does not match" claim from the first review did not hold: ' + c[:140], 'quote': ''})
        pc['mismatches'] = [c for c, k in zip(claims, kept) if k]
    closing['pcr'] = pc

    def confirmed(q):   # a judgement call costs points only when a second reader of the whole call agrees
        try:
            name = (engine.items().get(q.get('itemId')) or {}).get('nameEn', q.get('itemId') or '')
            expected = [e['actionEn'] for e in engine.applicable_expected(sheet, track) if e['itemId'] == q.get('itemId')]
            if q.get('itemId') in ('protocols', 'skill-drug-admin'):   # how each drug is meant to be given here
                expected += [f"{(d.get('namesEn') or [d['key']])[0]}: {d.get('doseEn', '')}" for d in sheet.get('drugs', []) if d.get('licence', 'both') in ('both', track)]
            v, _, st = llm.tool_call(prompts.PICK_SYSTEM, [{'role': 'user', 'content': prompts.build_pick_user(name, q, transcript[-60000:], expected)}],
                                     prompts.pick_tool(), model=llm.FINISH_MODEL, max_tokens=500)
            return st == 'ok' and bool(v) and bool(v.get('happened')) and len((v.get('error') or '').strip()) >= 12
        except Exception:
            return False
    if quality:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            keep = list(pool.map(confirmed, quality))
        dropped = [q for q, k in zip(quality, keep) if not k]
        quality = [q for q, k in zip(quality, keep) if k]
        for q in dropped:
            notes.append({'kind': 'removed', 't': int(q.get('t') or 0) * 1000 if (q.get('t') or 0) < 10000 else int(q.get('t') or 0),
                          'what': 'a deduction the first review proposed ("' + (q.get('errorEn') or '')[:90] + '") did not hold on a second reading',
                          'quote': (q.get('quote') or '')[:200]})
    form = engine.score(sheet, track, events, end_ms, closing=closing, quality=quality)
    # feedback
    fb_user = ('GRADING FORM:\n' + json.dumps({k: form[k] for k in ('score', 'pass', 'autofail', 'rows', 'vitalsSets', 'transport')}, ensure_ascii=False, indent=1)
               + '\n\nTRANSCRIPT (for wording the debrief):\n' + transcript[-30000:])
    try:   # the form is already final: a model that is down for the debrief must not cost the candidate their grade
        fb, ch2, st2 = llm.tool_call(prompts.build_feedback_system(), [{'role': 'user', 'content': fb_user}], prompts.feedback_tool(),
                                     model=llm.FINISH_MODEL, max_tokens=3000)
    except Exception:
        fb, st2 = None, 'error'
    feedback = fb if (st2 == 'ok' and fb) else {'examinerFeedbackEn': 'Feedback unavailable.', 'coachDebriefEn': '', 'coachDebriefZh': ''}
    return {'form': form, 'closing': closing, 'feedback': feedback, 'channel': ch, 'finishStatus': status,
            'audit': {'status': audit_status, 'notes': notes}, 'events': events}


# ---------------------------------------------------------------- neural voices
# Microsoft neural voices via edge-tts: examiner, patient (by sex) and partner each get their own voice.
# Only simulation lines are sent (never the candidate's words).
import asyncio, collections, hashlib
from fastapi.responses import Response

VOICES = {   # chosen by the site owner 2026-10-11: examiner Clara, (male) patient Andrew
    'examiner': os.environ.get('EXAMINER_VOICE', 'en-CA-ClaraNeural'),
    'partner': os.environ.get('PARTNER_VOICE', 'en-CA-LiamNeural'),
    'patient-male': os.environ.get('PATIENT_MALE_VOICE', 'en-US-AndrewMultilingualNeural'),
    'patient-female': os.environ.get('PATIENT_FEMALE_VOICE', 'en-US-EmmaMultilingualNeural'),
    'patient-child': 'en-US-AnaNeural',
}
_tts_cache = collections.OrderedDict()


class TtsReq(BaseModel):
    text: str
    role: str = 'examiner'
    sex: str = ''


async def _edge(text, voice, rate):
    import edge_tts
    buf = b''
    async for ch in edge_tts.Communicate(text, voice, rate=rate).stream():
        if ch['type'] == 'audio':
            buf += ch['data']
    return buf


@app.post('/api/examiner/tts')
async def tts(req: TtsReq):
    text = (req.text or '').strip()[:600]
    if not text:
        raise HTTPException(400, 'empty')
    if req.role == 'patient':
        sx = (req.sex or '').lower()
        voice = VOICES['patient-child'] if 'child' in sx or 'girl' in sx or 'boy' in sx else (VOICES['patient-female'] if sx.startswith('f') else VOICES['patient-male'])
        rate = '-8%'
    elif req.role == 'partner':
        voice, rate = VOICES['partner'], '+4%'
    else:
        voice, rate = VOICES['examiner'], '+0%'
    key = hashlib.sha1(f'{voice}|{rate}|{text}'.encode()).hexdigest()
    if key in _tts_cache:
        _tts_cache.move_to_end(key)
        audio = _tts_cache[key]
    else:
        try:
            audio = await asyncio.wait_for(_edge(text, voice, rate), timeout=12)
        except Exception as e:
            raise HTTPException(502, f'tts unavailable: {type(e).__name__}')
        if not audio:
            raise HTTPException(502, 'tts returned no audio')
        _tts_cache[key] = audio
        while len(_tts_cache) > 400:
            _tts_cache.popitem(last=False)
    return Response(content=audio, media_type='audio/mpeg', headers={'Cache-Control': 'public, max-age=86400'})


# ---------------- PCP Classroom: "Ask the teacher" ----------------
# The public site's spoken lessons let a student ask about the slide they're on. Each call spends the
# shared cc-vibe quota, so it is capped per device, per IP and site-wide per day.
ASK_DEVICE_CAP = int(os.environ.get('ASK_DAILY_CAP', '20'))
ASK_GLOBAL_CAP = int(os.environ.get('ASK_GLOBAL_CAP', '300'))
ASK_MODEL = os.environ.get('ASK_MODEL', llm.MODEL)
_ask_usage: Dict[str, Dict[str, int]] = {}

ASK_SYSTEM = """You are an instructor in a British Columbia PCP (Primary Care Paramedic) course. Your students already hold an EMR licence and are stepping up to PCP practice; many are native Chinese speakers preparing for the BC EMALB exams and the COPR, using Nancy Caroline's Emergency Care in the Streets (Canadian 8th edition).
Answer like a teacher speaking in class: clear, simple English, short sentences, under 180 words, correct exam terminology. When it matters, say what a PCP does versus an EMR.
If the question involves BC scope of practice, drug doses or exam rules, tell the student to confirm against the BC EMALB Provincial Examination Guidelines, and never invent a specific BC rule, dose or scope item. If you are not sure, say so.
Keep two things apart: the EMALB licensing exam tests 18 drugs and the exam protocols; working BC PCPs may do more after EMA Regulation Schedule 1/2 training (for example opioid analgesia, ketorolac, IO access, needle decompression, manual defibrillation, as taught in the school course from BCEHS practice). Say "not on the licensing exam" rather than "not in PCP scope" for those items, and tell the student the exam answer follows the EMALB guidelines.
If the student wrote in Chinese, end with one short sentence in Simplified Chinese that sums up the answer. Stay on paramedic study topics; politely decline anything else. Output only the answer."""


class AskReq(BaseModel):
    lesson: str = ''
    slide: str = ''
    question: str


def _ask_count(key, inc=0):
    day = _ask_usage.setdefault(_today(), {})
    for k in [k for k in _ask_usage if k != _today()]:
        _ask_usage.pop(k, None)
    day[key] = day.get(key, 0) + inc
    return day[key]


@app.post('/api/class/ask')
def class_ask(req: AskReq, request: Request, x_device: Optional[str] = Header(default=None)):
    q = (req.question or '').strip()
    if not q:
        raise HTTPException(400, 'empty question')
    ip = (request.headers.get('x-forwarded-for') or (request.client.host if request.client else 'unknown')).split(',')[0].strip()
    dev = 'dev:' + (x_device or 'anon')[:64]
    if _ask_count('__all__') >= ASK_GLOBAL_CAP:
        raise HTTPException(429, 'The class question box is full for today. Try again tomorrow.')
    if _ask_count(dev) >= ASK_DEVICE_CAP or _ask_count('ip:' + ip) >= ASK_DEVICE_CAP:
        raise HTTPException(429, f'You have used today\'s {ASK_DEVICE_CAP} questions. Try again tomorrow.')
    user = (f"Lesson: {req.lesson[:300]}\nThe slide the student is on:\n{req.slide[:4000]}\n\n"
            f"Student's question: {q[:600]}")
    try:
        resp, ch = llm._call(lambda c: c.messages.create(model=ASK_MODEL, max_tokens=700, system=ASK_SYSTEM,
                                                         messages=[{'role': 'user', 'content': user}]))
    except RuntimeError:
        raise HTTPException(503, 'The teacher is unavailable right now. Try again in a few minutes.')
    text = ''.join(b.text for b in resp.content if getattr(b, 'type', '') == 'text').strip()
    if not text:
        raise HTTPException(502, 'No answer came back. Try asking in a different way.')
    _ask_count('__all__', 1); n = _ask_count(dev, 1); _ask_count('ip:' + ip, 1)
    return {'answer': text, 'left': max(0, ASK_DEVICE_CAP - n)}
