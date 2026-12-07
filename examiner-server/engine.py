# -*- coding: utf-8 -*-
"""Deterministic exam engine: state derivation, timing rules, and scoring.

The LLM never scores. It only reports *events* (what the candidate did/said,
mapped to rubric items) and speaks the examiner/patient/partner lines. This
module turns the event log into an EMALB-style grading form using the weights
and official error strings in data/practical/rubric.json.

Event record (as stored by the client and sent back on every call):
    {"t": <ms since start>, "name": "<event name>", "eids": ["E07"], "quote": "...", "components": [...]}
Event names:
    rubric item ids ("pulse", "airway", ...), "drug:<key>", "move:<key>",
    "transport:rtc" | "transport:non-rtc", special event keys from the sheet,
    and engine-derived "vitals-set-<n>-complete".
"""
import io, json, os, re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUBRIC_PATH = os.path.join(ROOT, 'data', 'practical', 'rubric.json')
SHEETS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'sheets')

EXAM_MS = 40 * 60000
PCR_MS = 5 * 60000
VITALS_SET_MAX_MS = 3 * 60000
VITAL_ITEMS = ('blood-pressure', 'pulse', 'respirations')          # a "set" needs these three
VITAL_ALL = ('gcs', 'blood-pressure', 'pulse', 'respirations', 'skin-vitals', 'pupils', 'pulse-oximetry', 'blood-glucose', 'temperature')
PRESENCE_EXEMPT = ('overall-call-management', 'overall-patient-care',   # judged at the end, never by presence alone
                   'notification', 'hand-off-report', 'documentation',  # judged by the closing review
                   'transport')                                         # judged by the engine: category + packaging time
# items the model may never add a "quality" deduction to: the engine or the closing review owns them
QUALITY_EXCLUDED = {'notification', 'hand-off-report', 'documentation', 'transport', 'ongoing-abc-i'}
CAPS = {'functional-enquiries': 15, 'physical-exam': 15}
# A missed *expected action* is never worth more than this for these items: the
# 100% protocol/skill errors are conditions (wrong dose, no baseline vitals...)
# and are enforced by sheet protocolRules, not by "did not verbalize X".
PRESENCE_CAP = {'protocols': 25, 'skill-airway-mgmt': 25, 'skill-breathing-mgmt': 25, 'skill-cpr-aed': 25, 'skill-spinal-mgmt': 25,
                'skill-fracture-mgmt': 25, 'skill-wound-mgmt': 25, 'skill-drug-admin': 25, 'transport': 25}
PREFERRED_MISS_VERBALIZE = {'protocols': 'Does not rule out all the cautions of a medication'}
PREFERRED_MISS = {   # official string to cite when an expected action was simply not done
    'protocols': 'Fails to administer a medication indicated by the protocol not detrimental to patient care (e.g Entonox for pain)',
    'transport': 'Fails to place the patient in the correct category (Priority or Non-Priority – Medical/Trauma) at the end of the initial assessment and treats as such detrimental to patient care and/or',
}
REASSESS_WINDOW_MS = 3 * 60000
MOVE_SEQUENCE_MS = 60000   # in a spoken simulation "lift him to the cot ... load him" takes seconds: one sequence, one reassessment

_rubric = None


def rubric():
    global _rubric
    if _rubric is None:
        _rubric = json.load(io.open(RUBRIC_PATH, encoding='utf-8'))
        _rubric['_items'] = {it['id']: dict(it, section=s['id']) for s in _rubric['sections'] for it in s['items']}
    return _rubric


def items():
    return rubric()['_items']


def load_sheet(sid):
    fp = os.path.join(SHEETS_DIR, sid + '.json')
    sh = json.load(io.open(fp, encoding='utf-8'))
    for i, e in enumerate(sh['expected']):
        e['eid'] = 'E%02d' % (i + 1)
    return sh


def list_sheets():
    out = []
    for f in sorted(os.listdir(SHEETS_DIR)):
        if f.endswith('.json') and '.skeleton' not in f:
            sh = json.load(io.open(os.path.join(SHEETS_DIR, f), encoding='utf-8'))
            out.append({'id': sh['id'], 'titleEn': sh['titleEn'], 'type': sh['type'], 'priority': sh['priority']})
    return out


def applicable_expected(sheet, track):
    return [e for e in sheet['expected'] if e.get('licence', 'both') in ('both', track)]


def official_error(item_id, weight, prefer=None):
    """Return (errorEn, errorZh) for an item at a weight; `prefer` picks a specific string."""
    it = items().get(item_id)
    if not it:
        return (prefer or '', '')
    bucket = next((b for b in it['errorsByWeight'] if b['weight'] == weight), None)
    if not bucket:
        return (prefer or '', '')
    if prefer:
        match = prefer if prefer in bucket['errorsEn'] else next((x for x in bucket['errorsEn'] if x.startswith(prefer[:35]) or prefer[:35] in x), None)
        if match:
            i = bucket['errorsEn'].index(match)
            return (match, bucket['errorsZh'][i] if i < len(bucket.get('errorsZh', [])) else '')
    return (bucket['errorsEn'][0], bucket.get('errorsZh', [''])[0] if bucket.get('errorsZh') else '')


# ---------------------------------------------------------------- state derivation

def first_time(events, name):
    for ev in events:
        if ev['name'] == name:
            return ev['t']
    return None


def times(events, name):
    return [ev['t'] for ev in events if ev['name'] == name]


def derive_vitals_sets(events):
    """Group vital-sign events into sets. A set is opened by a core vital
    (BP / pulse / resp) and completes when all three are in. Other vitals
    (GCS, skin, pupils, SpO2...) attach to the most recent set when they come
    within the set window, so a GCS taken just after the core three does not
    open a phantom set."""
    sets = []
    cur = None
    vit = [e for e in sorted(events, key=lambda e: e['t']) if e['name'] in VITAL_ALL]
    for i, ev in enumerate(vit):
        name = ev['name']
        core = name in VITAL_ITEMS
        if cur is None:
            if not core:
                if sets and ev['t'] - (sets[-1]['complete'] or sets[-1]['start']) <= VITALS_SET_MAX_MS:
                    sets[-1]['items'].setdefault(name, ev['t'])
                continue
            # a lone core vital (e.g. a BP recheck before a nitro dose) is a spot check, not a set; and a set is
            # anchored on a blood pressure - the primary survey's pulse / breathing checks never start one
            if name == 'blood-pressure':
                partner = any(x['name'] in VITAL_ITEMS and x['name'] != name and 0 <= x['t'] - ev['t'] <= VITALS_SET_MAX_MS for x in vit[i + 1:])
            else:
                partner = any(x['name'] == 'blood-pressure' and 0 <= x['t'] - ev['t'] <= VITALS_SET_MAX_MS for x in vit[i + 1:])
            if not partner:
                continue
            cur = {'start': ev['t'], 'items': {}, 'complete': None}
            sets.append(cur)
        cur['items'].setdefault(name, ev['t'])
        if core:
            cur.setdefault('last', {})[name] = ev['t']
        if cur['complete'] is None and all(k in cur['items'] for k in VITAL_ITEMS):
            cur['complete'] = ev['t']
            cur['start'] = min(cur['last'][k] for k in VITAL_ITEMS)
            cur = None
    return sets


def with_derived(events):
    """Append engine-derived events (vitals-set-N-complete)."""
    out = [dict(e) for e in events]
    for i, s in enumerate(derive_vitals_sets(events)):
        if s['complete'] is not None:
            out.append({'t': s['complete'], 'name': f'vitals-set-{i+1}-complete', 'eids': [], 'quote': '', 'components': []})
    return sorted(out, key=lambda e: e['t'])


def unlock_ok(cond, events, elapsed):
    if not cond or cond.get('always'):
        return True
    if 'anyOf' in cond:
        return any(unlock_ok(c, events, elapsed) for c in cond['anyOf'])
    if 'allOf' in cond:
        return all(unlock_ok(c, events, elapsed) for c in cond['allOf'])
    if 'elapsedMs' in cond and elapsed < cond['elapsedMs']:
        return False
    if 'afterEvent' in cond:
        n = len(times(events, cond['afterEvent']))
        if n < cond.get('count', 1):
            return False
    return True


def current_vitals_set(sheet, events, elapsed, fired=()):
    """The highest unlocked set, with the vitalsPatch of every fired state change applied."""
    ev = with_derived(events)
    sets, idx = sheet['vitalsSets'], 0
    for i, v in enumerate(sets):
        if unlock_ok(v.get('unlock'), ev, elapsed):
            idx = i
    cur = dict(sets[idx])
    for k in ('bgl', 'temp', 'pupils', 'skin', 'gcs', 'spo2'):   # not given again by the sheet = unchanged since it was last given
        if not cur.get(k):
            cur[k] = next((prev[k] for prev in reversed(sets[:idx]) if prev.get(k)), cur.get(k))
    for sc in sheet.get('stateChanges', []):
        if sc['id'] in fired and sc.get('vitalsPatch'):
            for k, val in sc['vitalsPatch'].items():
                if isinstance(val, dict) and isinstance(cur.get(k), dict):
                    cur[k] = dict(cur[k], **val)
                else:
                    cur[k] = val
    return cur


def due_state_changes(sheet, events, elapsed, fired):
    """State changes whose conditions are met and that have not fired yet."""
    out = []
    events = with_derived(events)
    for sc in sheet.get('stateChanges', []):
        if sc['id'] in fired:
            continue
        w = sc.get('when') or {}
        if 'elapsedMs' in w and elapsed < w['elapsedMs']:
            continue
        if w.get('missingEvent') and first_time(events, w['missingEvent']) is not None:
            continue
        if w.get('afterEvent') and first_time(events, w['afterEvent']) is None:
            continue
        out.append(sc)
    return out


def _bp_spoken(bp):
    return re.sub(r'\s*/\s*', ' over ', str(bp or '')).strip()


def _spo2_now(text, on_oxygen):
    text = _re.sub(r'(on CPAP)[ ,]+(?:at |of )?[0-9.]+ ?cm ?H2O', r'\1', str(text), flags=_re.I)   # she may be on another setting
    if on_oxygen is not False:
        return text
    parts = [x.strip(' )') for x in _re.split(r'[,;(]|\band\b', text) if x.strip(' )')]
    room = [x for x in parts if _re.search(r'room air|\bRA\b', x)]
    if room:
        return room[0]
    m = _re.match(r'\s*(\d{2,3} ?%)', text)
    return m.group(1) if m else text


def format_vital(vset, name, components, on_oxygen=None):
    """The examiner's reply for one requested vital, giving only what was asked for
    (manual: candidate reports "pulse 64" -> rate only), phrased the way it is said aloud."""
    comps = set(c.lower() for c in (components or []))
    if name == 'blood-pressure':
        return f"BP's {_bp_spoken(vset['bp'])}."
    if name == 'pulse':
        p = vset['pulse']
        extra = []
        if 'rhythm' in comps and p.get('rhythm'):
            extra.append(p['rhythm'])
        if 'strength' in comps and p.get('strength'):
            extra.append(p['strength'] if p['strength'] not in ('normal',) else 'normal strength')
        return f"Pulse is {p['rate']}" + (', ' + ' and '.join(extra) if extra else '') + '.'
    if name == 'respirations':
        r = vset['resp']
        extra = []
        if 'depth' in comps and r.get('depth'):
            extra.append(r['depth'])
        if comps & {'character', 'rhythm', 'quality', 'effort'} and r.get('character'):
            extra.append(r['character'])
        return f"Resps are {r['rate']}" + (', ' + ' and '.join(extra) if extra else '') + '.'
    if name == 'gcs':
        g = vset['gcs']
        return f"GCS is {g['total']}. Eyes {g['e']}, verbal {g['v']}, motor {g['m']}." if g.get('e') else f"GCS is {g['total']}."
    if name == 'skin-vitals':
        return f"Skin's {vset['skin']}."
    if name == 'pupils':
        return f"Pupils are {vset['pupils']}."
    if name == 'pulse-oximetry':
        # the sheet writes the reading with the setting it expects ("94% on CPAP 7.5 cmH2O"); the candidate may be on another
        # setting ("but i only set it at 5"), so the reading is given without one
        return f"SpO2 is {_spo2_now(vset['spo2'], on_oxygen)}."
    if name == 'blood-glucose':   # a value the sheet does not give is a normal one: the meter always reads something
        return f"Blood sugar is {vset.get('bgl') or '5.6 mmol/L'}."
    if name == 'temperature':
        return f"Temp is {vset.get('temp') or '36.8 C'}."
    return ''


# ---------------------------------------------------------------- event merging

import re as _re


def _norm(s):
    return _re.sub(r'[^a-z0-9]+', ' ', (s or '').lower()).strip()


REPORT_RX = _re.compile(r"\b(radio(?! (pulse|pause|polls|pools|post|pose|artery|is|was|us)\b)|patch(ing)?|pre-?alert|notif\w*|this is (unit|medic|ambulance)|hand[- ]?off|handover|(?<!my )(?<!your )(?<!his )(?<!her )(?<!glove )(?<!gloved )(?<!one )(?<!a )hand over(?! (it|the wound|the hole|the seal|the bleed\w*|his|her|your|my|top|that|this)\b)|"
                        r"report to|(give|giving|here is|here's) (my|the|a) report|my (verbal )?report|en route with|receiving (hospital|facility|team|ed)|"
                        r"(call|calling|phone|phoning) (the |to the )?hospital|(arriv\w+|we are|we're|now) at the hospital)\b", _re.I)
DRUG_SAME_DOSE_MS = 150000   # no BC drug repeats faster than q3 min: mentions closer together are one administration


RTC_WORDS = r"(?<!non )\b(rtc|rapid transport|priority|load and go|(?<!un)unstable|critical|lights and sirens|code 3|time critical|urgent transport)\b"
NON_RTC_WORDS = r"\b(non rtc|non priority|(?<!un)stable|routine|we have time|code 2|no rush)\b"


def transport_stated(name, line):
    """True when a sentence of the candidate's line states this category without a condition."""
    for s in _re.split(r'(?<=[.;!?])\s+', line or ''):
        if _re.search(TRANSPORT_COND_RX, s.lower()):
            continue
        n = ' ' + _norm(s) + ' '
        if name == 'transport:rtc' and _re.search(RTC_WORDS, n) and not _re.search(NON_RTC_WORDS, n):
            return True
        if name == 'transport:non-rtc' and _re.search(NON_RTC_WORDS, n):
            return True
    return False


def bad_act_names(sheet):
    """Events that cost points when they happen (absent / max_count / the 'then' of ordered rules)."""
    out = set()
    for r in sheet.get('protocolRules', []):
        if r.get('check') in ('absent', 'max_count') and isinstance(r.get('event'), str):
            out.add(r['event'])
        elif r.get('check') == 'ordered':
            out.add(r.get('then'))
    return out


REMEASURE_RX = r"\b(again|recheck\w*|re check\w*|repeat\w*|another|second|third|after (the|that|this|first|second|third|\d))\b"


def merge_events(existing, new, candidate_log, now_ms, strict=(), respeak=None):
    """Attach each newly reported event to the candidate utterance its quote came
    from (the model tends to re-list earlier actions), drop exact repeats, and
    return (accepted_events, newly_measured_vitals).

    candidate_log: [{'t', 'text'}] for candidate lines, newest last (incl. current).
    strict: event names that are only accepted with a quote from the candidate's own words
    (a bad act must never be pinned on an examiner / patient line)."""
    lines = [(c['t'], _norm(c['text'])) for c in candidate_log]
    raw_by_t = {}
    for c in candidate_log:   # one line may come in several spellings (as heard / repaired): judge them together
        raw_by_t[c['t']] = (raw_by_t[c['t']] + ' . ' if c['t'] in raw_by_t else '') + c['text']
    out = []
    seen = {(e['name'], e['t']) for e in existing}
    seen_eids = {x for e in existing for x in (e.get('eids') or [])}
    for ev in new:
        q = _norm(ev.get('quote', ''))[:60]
        t = now_ms
        if ev['name'] in strict and len(q) < 8:
            continue   # a bad act needs the candidate's words as evidence
        if q and len(q) >= 8:
            hit = next((lt for lt, txt in reversed(lines) if q[:40] in txt), None)
            if hit is None and ev['name'] in strict:
                continue
            if hit is None:
                # quote not from the candidate at all: keep only if it fulfils something new
                if not (set(ev.get('eids') or []) - seen_eids) and ev['name'] in {e['name'] for e in existing}:
                    continue
            else:
                t = hit
        if (ev['name'], t) in seen and not (set(ev.get('eids') or []) - seen_eids):
            continue
        if ev['name'].startswith('transport:') and not transport_stated(ev['name'], raw_by_t.get(t, '')):
            continue   # "if he deteriorates he becomes RTC" / a misread "non-RTC" is not the category decision
        if ev['name'].startswith('drug:'):
            if REPORT_RX.search(raw_by_t.get(t, '')):
                continue   # "given ASA 160" in a radio report or hand-off is a report, not a dose
            if any(e['name'] == ev['name'] and abs(e['t'] - t) < DRUG_SAME_DOSE_MS for e in existing + out):
                continue
        if ev['name'] in VITAL_ALL and any(e['name'] == ev['name'] and abs(e['t'] - t) < 45000 for e in existing + out) \
                and not (t >= now_ms - 1000 and any(e['name'] == ev['name'] and e['t'] < now_ms - 1000 for e in existing)
                         and not any(e['name'] == ev['name'] and e['t'] >= now_ms - 1000 for e in out)
                         and _re.search(REMEASURE_RX, ' ' + _norm(raw_by_t.get(t, '')) + ' ')):
            # the same vital asked again within 45 s is one measurement - but the question still gets its answer
            if respeak is not None and t >= now_ms - 1000 and not any(e['name'] == ev['name'] and e['t'] >= now_ms - 1000 for e in out + respeak):
                respeak.append(dict(ev, t=t))
            continue
        ev = dict(ev, t=t, eids=[x for x in (ev.get('eids') or []) if x not in seen_eids])
        seen.add((ev['name'], t)); seen_eids.update(ev['eids'])
        out.append(ev)
    fresh_vitals = [e for e in out if e['name'] in VITAL_ALL and e['t'] >= now_ms - 1000]
    return out, fresh_vitals


KEYWORD_EVENTS = [   # (event name, regex) — only phrases that are unambiguous in a BC practical
    ('move:load', r'\b(load(ing|ed)?\b[^.]{0,40}\b(ambulance|unit|truck|rig)|into the (ambulance|unit|truck|rig)\b|load(ing)? (him|her|them|the patient)\b|major move\W+(now\W+)?load|(in|inside) the (ambulance|unit|truck|rig) (now|already)\b|(now|already) (in|inside) the (ambulance|unit|truck|rig)\b)'),
    ('move:lift-to-cot', r'\b(onto the (cot|stretcher)|on to the (cot|stretcher)|to the (cot|stretcher)|(he|she|patient) (is|s) (now )?on the (cot|stretcher)|on the (cot|stretcher) (now|already)|(now|already) on the (cot|stretcher)|(lift\w*|transfer\w*|mov(e|ing))\b[^.]{0,30}\b(cot|stretcher)\b|straps? (are )?(secured|done up|on)|strapped (in|down))'),
    ('transport:rtc', r'(?<!non )\b(rtc|rapid transport|priority patient|load and go|unstable[, ]+(we are|we\'re) going)\b'),
    ('transport:non-rtc', r'\b(non[- ]?rtc|non[- ]?priority|stable patient|we have time)\b'),
    ('notification', r'\b(radio|patch|pre-?alert|notif(y|ication)|call(ing)? (the )?(hospital|receiving)|this is unit)\b'),
    ('hand-off-report', r'\b(hand[- ]?off|handover|report to the (nurse|doctor|hospital|receiving))\b'),
    ('ongoing-abc-i', r'\b(reassess\w*|re assess\w*|recheck\w*|re check\w*)\b.{0,20}\b(abc\w*|a b c\w*|airway)\b'),
    ('skill-spinal-mgmt', r'\b(hard collar|c collar|cervical collar|collar (is )?on|sized? (the |a )?collar|spinal (board|device)|backboard|long board|scoop( stretcher)?|vacuum mattress|head blocks|foam blocks)\b'),
]


MOVE_PLAN_RX = r"\b(before (we|i|you|the)|prior to|until|will|i'll|we'll|we will|going to|gonna|plan\w*|prepar\w*|anticipat\w*|expect\w*|consider\w*|should|would|could|might|may|need\w*|ready to|get ready|once|when we|after (we|the|splint\w*)|not|no|don'?t|won'?t|can'?t)\b"
TRANSPORT_COND_RX = r"\b(if|would|we'd|could|unless|in case|upgrade\w*|downgrade\w*|may|might|otherwise|not)\b"


VITALS_WORDS = [   # (event, regex on a normalized sentence, components to infer)
    ('blood-pressure', r'\b(bp|blood pressure)\b', []),
    ('pulse', r'\b(pulse|heart rate)\b', ['rate', 'rhythm', 'strength']),
    ('respirations', r'\b(resps|respirations?|respiratory rate|resp rate|breathing rate)\b', ['rate', 'depth', 'character']),
    ('pulse-oximetry', r'\b(spo2|sp o2|sats?|saturation|pulse ox\w*)\b', []),
]
VITALS_EXTRA = [   # named outright only (never implied by "vitals"); used for lines that are nothing but a vitals request
    ('gcs', r'\bgcs\b', []),
    ('pupils', r'\bpupils?\b', []),
    ('temperature', r'\b(temp|temperature)\b', []),
    ('blood-glucose', r'\b(blood glucose|blood sugar|bgl)\b', []),
]
# "pulse 96", "blood pressure is 148 over 92", "resps of 22": the candidate is STATING a value, not measuring
STATED_VALUE = r'\s+(is|was|are|were|of|at|about|around|s)?\s*(still\s+)?\d{2,3}\b'


def states_value(name, text):
    """True when the candidate's sentence gives a number for this vital (a report or a read-back, not a measurement)."""
    n = ' ' + _norm(text) + ' '
    for nm, rx, _ in VITALS_WORDS + VITALS_EXTRA:
        if nm == name and _re.search(rx[:-2] + STATED_VALUE, n):
            return True
    return False
READ_BACK_ASK = r"\b(what|whats|how|check\w*|recheck\w*|tak\w*|measur\w*|get\w*|obtain\w*|assess\w*|feel\w*|palpat\w*|auscultat\w*|count\w*|again|repeat\w*|is it|are they|is (he|she)|does)\b"


def reads_back(name, text):
    """True when the sentence only DESCRIBES this vital ("pulse is weak and very fast", "her breathing rate is still high"):
    the candidate is repeating or interpreting what they were told. Nothing in it asks for or takes the vital."""
    for sent in _re.split(r'(?<=[.;!?])\s+', text or ''):
        n = ' ' + _norm(sent) + ' '
        for nm, rx, _ in VITALS_WORDS:   # only the measured ones: nobody knows a BP, pulse, rate or saturation without asking
            if nm == name and _re.search(rx[:-2] + r' (is|are|was|s|still|now|remains?) ', n) and not _re.search(READ_BACK_ASK, n) and '?' not in sent:
                return True
    return False


VITALS_CONTEXT = r'\b(reassess\w*|re assess\w*|again|what s|what is|whats|vital signs?|vitals|baseline|repeat\w*|recheck\w*|re check\w*|taking|checking|measuring|getting|obtaining|by auscultation|second set|set of)\b'
VITALS_BLOCK = r"\b(after every|every \d+|each \d+|target\w*|goal|max\w*|do you|have you|does (he|she)|are you|any|then|sequence|protocol|order|steps?|will|i'll|we'll|going to|plan\w*|once|after (we|the)|later|before (we|the)|if|history|high blood pressure|low blood pressure|hypertension|medication\w*|meds|takes|normal for (him|her)|usually|last (bp|set)|was|were)\b"


# "baseline vitals are complete", "vitals done, now the nitro": the candidate is saying the set is finished, not asking for one
VITALS_DONE = r"\b(vital signs?|vitals|set)( are| is| now| all)* (complete\w*|done|finished|obtained|taken|recorded)\b|\b(after|finished|completed|done with) (the |my |her |his )?(baseline |first |second )?(vital signs?|vitals)\b"


def vitals_events(text, t, already_now):
    """Engine fallback for EXPLICIT vital-sign measurements ("Baseline vitals: BP by auscultation, pulse, resps",
    "Repeat vital signs"). The engine then speaks the values - the candidate named them, so this is not volunteering."""
    if REPORT_RX.search(text or ''):
        return []
    out, have = [], {e['name'] for e in already_now}
    for sent in _re.split(r'(?<=[.;!?])\s+', text or ''):
        low = sent.lower()
        if not _re.search(VITALS_CONTEXT, ' ' + _norm(sent) + ' ') or _re.search(VITALS_BLOCK, low) or _re.search(VITALS_DONE, _norm(sent)):
            continue
        n = ' ' + _norm(sent) + ' '
        full = _re.search(r'\b(vital signs?|vitals|second set|set of)\b', n) and not any(_re.search(rx, n) for _, rx, _ in VITALS_WORDS[:3])
        for name, rx, comps in VITALS_WORDS + VITALS_EXTRA:   # the extra ones (GCS, pupils, temperature, glucose) only when named outright
            if name in have or states_value(name, sent) or reads_back(name, sent):
                continue
            if _re.search(rx, n) or (full and name in VITAL_ITEMS):
                c = [x for x in comps if _re.search(r'\b' + x, n)] or comps[:1]
                out.append({'t': t, 'name': name, 'eids': [], 'quote': sent[:120], 'components': c})
                have.add(name)
    return out


MOVE_NOW_RX = r"\b(now|on 3|on three|1 2 3|one two three|is on the|is in the|loaded|lifted)\b"
MOVE_SOON_RX = r"\b(ready|fast|quick\w*|soon|asap|as soon as|right away|have to|must|we get (him|her))\b"
MOVE_COND_RX = r"\b(need\w*|have to|must|should|want\w*|before (we|i|you|the)|once|when we|after (we|the)|until|if|not|no|don'?t|won'?t|can'?t)\b"
# at the hospital: getting the patient out of the ambulance or onto their bed is the hand-over, not a move of the call
MOVE_ARRIVAL_RX = r"\b(unload\w*|e ?r (bed|stretcher)|hospital (bed|stretcher)|their (bed|stretcher)|to the (hospital |emergency |e ?r )?bed|trauma (bay|room|bed))\b"
MOVE_WORDS = r"\b(load\w*|lift\w*|stretcher|cot|ambulance|roll\w*|board|scoop|carry\w*|carri\w*|stair chair|transfer\w*|slide|sliding)\b"


MOVE_FETCH_RX = (r"\b(bring|get|grab|fetch|set up|position|park)\b[^.?!]{0,40}\b(stair ?chair|cot|stretcher|board|scoop|clamshell|ambulance|unit)\b"
                 r"|\bso (that )?(we|i) can\b")


def move_is_plan(sentence):
    """Is this sentence about a move still to come? "now" (or the count, or "he is on the cot") makes it the move itself,
    unless it hangs on a condition; without it, the plan words and the hurry words ("ready", "fast", "soon") make it a plan."""
    low = (sentence or '').lower()
    if _re.search(MOVE_FETCH_RX, low) and not _re.search(r"\b(1 2 3|one two three|on 3|on three|is on the|is in the|loaded|lifted)\b", low):
        return True   # sending for the stair chair or the cot ("... so we can carry him down") - with or without "now"
    if _re.search(MOVE_NOW_RX, low):
        return bool(_re.search(MOVE_COND_RX, low))
    return bool(_re.search(MOVE_PLAN_RX, low) or _re.search(MOVE_SOON_RX, low))


def keyword_events(text, sheet, t, already):
    """Engine-side fallback: add the events above when the candidate's words plainly
    state them and the model did not report them this turn. Only the move keys the
    sheet declares are used."""
    out = []
    low = ' ' + _norm(text) + ' '
    names = {e['name'] for e in already}
    moves = set(sheet.get('majorMoves', []))
    off = set(sheet.get('disableKeywords') or [])   # e.g. multi-patient triage: "P1 is a stable patient" is not this patient's category
    for name, rx in KEYWORD_EVENTS:
        if name in off or (name in names and name != 'ongoing-abc-i'):
            continue
        if name.startswith('move:') and name.split(':', 1)[1] not in moves:
            continue
        if name.startswith('transport:') and any(n.startswith('transport:') for n in names):
            continue
        if name in items() and name != 'ongoing-abc-i' and not any(e['itemId'] == name for e in sheet.get('expected', [])):
            continue   # (ABC-I after moves is checked on every sheet)
        if name.startswith('move:') or name.startswith('transport:'):   # plans / conditionals are not acts: judge each sentence
            plan = move_is_plan if name.startswith('move:') else (lambda x: bool(_re.search(TRANSPORT_COND_RX, x.lower())))
            if any(_re.search(rx, ' ' + _norm(s) + ' ') and not plan(s)
                   for s in _re.split(r'(?<=[.;!?])\s+', text or '')):
                out.append({'t': t, 'name': name, 'eids': [], 'quote': text[:120], 'components': ['keyword']})
            continue
        if _re.search(rx, low):
            out.append({'t': t, 'name': name, 'eids': [], 'quote': text[:120], 'components': ['keyword']})
    raw = (text or '').lower()
    for kw in sheet.get('keywordEvents', []):   # sheet-declared detectors for good acts the model may miss
        ev = kw.get('event')
        if not ev or ev in names or any(o['name'] == ev for o in out):
            continue
        try:
            for sent in _re.split(r'(?<=[.;!?])\s+', raw):
                if kw.get('blockRegex') and _re.search(kw['blockRegex'], sent, _re.I):
                    continue
                if _re.search(kw['regex'], sent, _re.I):
                    out.append({'t': t, 'name': ev, 'eids': [], 'quote': sent[:120], 'components': ['keyword']})
                    break
        except _re.error:
            pass
    return out


PRIMARY_RX = {   # initial-assessment items in the words every candidate uses (credited only before baseline vitals)
    'airway': r'\b(airway|patent|head tilt|jaw thrust|opa|npa|suction\w*)\b',
    'breathing': r'\b(breathing|respirat\w*|resps|chest rise|auscultat\w*|air entry|breath sounds|lung sounds|listen\w* to (his|her|the) (chest|lungs))\b',
    'circulation': r'\b(pulse|radial|carotid|circulation|major bleed\w*|bleeding)\b',
    'rapid-body-survey': r'\b(rapid body survey|rbs|rapid (trauma )?(survey|exam|assessment)|head to toe|modified (rbs|survey|body survey))\b',
    'delicate-spine': r'\b(c spine|manual (c spine|stabili[sz]\w*|inline)|in ?line stabili[sz]\w*|hold\w* (his|her|the) head|spinal precautions|spinal motion restriction|smr)\b',
    'skin-primary': r'\bskin\b',
}
GENERAL_HEALTH_RX = (r"\b((general|overall) health|health (problem|issue|condition|concern)s?|recent\w* (been )?(ill|sick|unwell)\w*|recent illness\w*|"
                     r"been (ill|sick|unwell)|(feeling|felt) (lately|recently|these days)|how (is|s|has) (your|her|his) health)\b")
TRIGGER_SKIP = set(VITAL_ALL) | set(PRESENCE_EXEMPT)   # vitals are measured (and spoken) only through the model + engine


def _phrase_rx(p):
    return r'(?<![a-z0-9])' + _re.escape(_norm(p)) + r'(?![a-z0-9])'


def trigger_events(text, sheet, track, t, already):
    """Engine-side credit for expected actions: the sheet's own trigger phrases (per action)
    and the plain words of the initial assessment (per item). A good act the model did not
    map must never become a false auto-fail. Primary-survey credit closes once the first
    full vitals set is in, and a radio report or hand-off never earns credit."""
    if REPORT_RX.search(text or ''):
        return []
    low = ' ' + _norm(text) + ' '
    if not low.strip():
        return []
    primary_open = not any(s['complete'] is not None for s in derive_vitals_sets(already))
    have = {x for e in already for x in (e.get('eids') or [])}
    exp = applicable_expected(sheet, track)
    out = []
    for e in exp:
        if e['eid'] in have or e['itemId'] in TRIGGER_SKIP or (e['phase'] == 'primary' and not primary_open):
            continue
        if any(len(_norm(p)) >= 3 and _re.search(_phrase_rx(p), low) for p in e.get('triggers') or []):
            out.append({'t': t, 'name': e['itemId'], 'eids': [e['eid']], 'quote': (text or '')[:120], 'components': ['trigger']})
    if any(e['itemId'] == 'fe-general-health' for e in exp) and _re.search(GENERAL_HEALTH_RX, low) \
            and not any(x['name'] == 'fe-general-health' for x in already + out):
        out.append({'t': t, 'name': 'fe-general-health', 'eids': [], 'quote': (text or '')[:120], 'components': ['keyword']})
    if primary_open:
        names = {e['name'] for e in already} | {o['name'] for o in out}
        exp_ids = {e['itemId'] for e in exp}
        for name, rx in PRIMARY_RX.items():
            if name in exp_ids and name not in names and _re.search(rx, low):
                out.append({'t': t, 'name': name, 'eids': [], 'quote': (text or '')[:120], 'components': ['keyword']})
    return out


DRUG_GIVE = r'\b(giv(e|ing)|administer(ing|ed)?|push(ing)?|spray(ing)?|squirt|chew|self[- ]administer\w*|inhal(e|ing)\b|breath(e|ing) (the|this|in|on)|hold(ing)? (the|this|your) mask|hand(ing)? (him|her) the|start(ing)? (the|an?)|hang(ing)?|bolus|onboard\w*|draw(ing)? up)\b'
DRUG_NOW = r"\b(giving|administering|pushing|spraying|starting|hanging|bolusing|i'?m giving|i am giving)\b"
DOSE = r'\b\d+(\.\d+)?\s*(mg|g|grams?|mcg|micrograms?|ml|millilit\w*|milligrams?|units?|puffs?|sprays?|l/min|litres?)\b'
DRUG_BLOCK = r"\b(given|gave|received|can'?t|cannot|unable|shouldn'?t|scope|ruled out|(is|are) out|had|already|last dose|was|were|will|i'll|we'll|going to|gonna|need\w*|once|plan\w*|did|do you|do we|have you|any|should|can give|could give|can be given|pcp|als|advanced care|criteria|en route|medications?|meds|uses|history|not|no|never|without|withh?old\w*|hold(ing)? off|don'?t|won'?t|contraindicat\w*|caution\w*|avoid\w*|if|consider\w*|would|could|may|might|later|instead of|rather than|allerg\w*|taken|took|takes|on (a|any)|prescrib\w*|home)\b"


def drug_events(text, sheet, track, t, reported):
    """A sentence that names an allowed drug AND says it is being given (a give-verb or a dose)
    AND has no negation/conditional/history word -> drug:<key>. Only for drugs the model did not
    report this turn. Conservative by design: a missed drug costs a point, a phantom drug can
    trigger an absent-rule."""
    out = []
    if REPORT_RX.search(text or ''):
        return out
    have = {e['name'] for e in reported}
    for sent in _re.split(r'(?<=[.;!?])\s+|\s+(?:but|then)\s+', text or ''):
        low = sent.lower()
        if not low.strip() or _re.search(DRUG_BLOCK, low) or _told_not_given(sent, text):
            continue
        if low.rstrip().endswith('?') or not (_re.search(DRUG_GIVE, low) or _re.search(DOSE, low)):
            continue   # questions are never doses
        if _re.search(r"\bmax(imum)?\b|/\s*kg\b|per kilo\w*|\bthat('s| is)\b|\bwhich is\b|works out|\bequals\b", low) and not _re.search(DRUG_NOW, low):
            continue   # a ceiling or a dose calculation is not a dose unless the drug is being given in the same breath
        for d in sheet.get('drugs', []):
            name = 'drug:' + d['key']
            if name in have:
                continue
            aliases = [d['key'].replace('-', ' ')] + [a.lower() for a in d.get('namesEn', [])]
            if any(_re.search(r'\b' + _re.escape(a) + r'\b', low) for a in aliases if len(a) >= 3):
                out.append({'t': t, 'name': name, 'eids': [], 'quote': sent[:120], 'components': ['keyword']})
                have.add(name)
    return out


CLOSING_EVIDENCE = {   # regex evidence that an element IS present in a report
    'ageSex': r'\b\d{1,3}[- ]?(year|yo|y/o|yr)s?[- ]?old\b|\b(male|female|man|woman)\b',
    'cc': r'\b(chief complaint|complain(ing|s)? of|c/c|presenting with)\b',
    'moi': r'\b(mechanism|fell|fall|crash|mvc|mva|saw|stab|gunshot|struck)\b',
    'hxcc': r'\b(onset|started|start|began|woke|since|ago|radiat\w*|opqrst|(go|goes|going|moves?|moving|spreads?) to|out of (10|ten)|from \d)',
    # "148 over 92" is a blood pressure whether or not the words "blood pressure" came through the microphone
    'vitals': r'\b\d{2,3}\s*(/|over)\s*\d{2,3}\b',
    'initialVitals': r'\b\d{2,3}\s*(/|over)\s*\d{2,3}\b',
    'finalVitals': r'(\b\d{2,3}\s*(/|over)\s*\d{2,3}\b[\s\S]*){2}|\b(latest|second set|now|current|final|last)\b[^.]{0,40}(\b(bp|pulse|vitals)\b|\d{2,3}\s*(/|over)\s*\d{2,3})',
    'pmhx': r'\b(history|hx of|pmhx|past medical|known (diabetic|hypertensive))\b',
    'meds': r'\b(meds?|medications?|medicines?|takes|taking|on (a )?(pill|tablet))\b',
    'allergies': r'\b(allerg\w*|nka|nkda)\b',
    'treatments': r'\b(given|gave|administered|treatment|tourniquet|splint|collar|oxygen|asa|nitro|entonox|txa|naloxone|glucagon|epi)\b',
    'findings': r'\b(exam|findings|auscultat|tender|clear|no jvd|deform|swell|bruis)\b',
}


QUALITY_VETO = [   # (substring of the official error string, regex in the candidate's words that refutes it)
    ('delay in reassessing vital signs', r'.'),          # timed by the engine
    ('set of vital signs in less than 3 minutes', r'.'),  # timed by the engine
    ('prime the S/L spray', r'\bprim(e|ed|ing)\b'),
    ('verbalize strength and/or rhythm', r'\b(strength|rhythm|regular|irregular|strong|weak|thready|bounding)\b'),
    ('verbalize depth', r'\b(depth|shallow|deep|adequate|laboured|labored)\b'),
    ('verbalize lubricating', r'\blubric'),
    ('does not verbalize a', r'\b(alert|avpu)\b'),
]


QUALITY_REQUIRES = [   # (substring of the official string, regex the candidate's words must contain for it to apply)
    ('S/L spray', r'\b(nitroglycerin|nitro|ntg)\b|\bspray\b'),   # not "nitrous oxide" (Entonox)
]


OMISSION_PICK_RX = _re.compile(r"^(does not|do not|fails to|failure to|not doing|consistently fails|insufficient|using only parts|repeated questioning)\b", _re.I)


def veto_quality(quality, candidate_text):
    low = ' ' + (candidate_text or '').lower() + ' '
    cand_norm = _norm(candidate_text)
    out = []
    for q in quality or []:
        if q.get('itemId') in QUALITY_EXCLUDED or q.get('itemId') in VITAL_ALL or (q.get('weight') or 0) > 15:
            continue   # engine/closing-owned items (vitals are counted and timed by the engine); a model judgement never fails a candidate on its own (max 15)
        err = (q.get('errorEn') or '').lower()
        if OMISSION_PICK_RX.search(err.strip()):
            continue   # "does not ... / fails to ...": whether something was done is settled by the event record and the audit, never by a model's impression of a spoken call
        if len(out) >= 2:
            break
        if any(sub.lower() in err and _re.search(rx, low) for sub, rx in QUALITY_VETO):
            continue
        if any(sub.lower() in err and not _re.search(rx, low) for sub, rx in QUALITY_REQUIRES):
            continue   # e.g. "prime the S/L spray" when no spray was ever used
        quote = q.get('quote') or ''
        if _re.search(r'\b(examiner|patient|partner|engine)\s*:', quote, _re.I):
            continue   # evidence must be the candidate's own words
        qn = _norm(_re.sub(r'^\s*\[?\d{1,2}:\d{2}\]?\s*(candidate\s*:)?', '', quote, flags=_re.I))
        if len(qn) >= 12 and qn[:30] not in cand_norm:
            continue
        out.append(q)
    return out


def finalize_closing(inp, sheet, candidate_log, pcr_submitted):
    """Turn the closing_review tool output into the engine's closing dict + vetted quality picks.
    The candidate's own words beat the model's 'missing' verdicts; elements the sheet marks
    as not applicable (fact is null) are never 'missing'; refuted quality picks are dropped."""
    closing = {'notification': {'given': False}, 'handoff': {'given': False},
               'pcr': {'submitted': pcr_submitted, 'missingFields': [], 'mismatches': []}}
    quality = []
    if not inp:
        return closing, quality
    if isinstance(inp.get('notification'), dict):
        closing['notification'] = inp['notification']
    if isinstance(inp.get('handoff'), dict):
        closing['handoff'] = inp['handoff']
    closing['pcr'] = dict(inp.get('pcr') if isinstance(inp.get('pcr'), dict) else {}, submitted=pcr_submitted)
    cand = [e for e in candidate_log if e.get('role') == 'candidate']
    facts = {'notification': sheet.get('notificationFacts') or {}, 'handoff': sheet.get('handoffFacts') or {}}

    spoken = [{'t': e.get('t', 0), 'text': ' '.join(spellings(e.get('text', ''), e.get('und'))), 'rep': read_as_report(e)} for e in cand]
    whole = reports_by_kind(spoken)   # each report with every line it was spoken in

    def report_near(tsec):
        tms = (tsec or 0) * 1000 if (tsec or 0) < 10000 else tsec
        near = sorted(cand, key=lambda e: abs(e.get('t', 0) - tms))[:2]
        return ' '.join(e.get('text', '') for e in near) + ' ' + report_text(spoken, tms)
    for key, kind in (('notification', 'notification'), ('handoff', 'hand-off-report')):
        c = closing[key]
        said = whole.get(kind, {'text': '', 't': 0})
        if not c.get('given') and len(said['text'].split()) >= 8:
            # the candidate plainly gave this report (it is in the record, line by line): it is judged, not called missing
            c = closing[key] = {'given': True, 't': said['t'] // 1000, 'missing': list(REPORT_ELEMENTS[key])}
        if c.get('given'):
            c['missing'] = [m for m in closing_sanity(c.get('missing'), report_near(c.get('t')) + ' ' + said['text']) if facts[key].get(m)]
    picks = inp.get('quality') if isinstance(inp.get('quality'), list) else []
    quality = veto_quality([q for q in picks if isinstance(q, dict)], ' '.join(e.get('text', '') for e in cand))
    return closing, quality


def closing_sanity(missing, report_text):
    """Drop 'missing' elements that the candidate's own report plainly contains."""
    low = ' ' + (report_text or '').lower() + ' '
    keep = []
    for m in missing or []:
        rx = CLOSING_EVIDENCE.get(m)
        if rx and _re.search(rx, low):
            continue
        keep.append(m)
    return keep


# ---------------------------------------------------------------- scoring

class Form:
    def __init__(self):
        self.rows = []       # {itemId, weight, errorEn, errorZh, evidence, source}

    def add(self, item_id, weight, error_en=None, evidence=None, source='engine', error_zh=None, name_en=None):
        en, zh = official_error(item_id, weight, error_en) if item_id in items() else (error_en or '', error_zh or '')
        it = items().get(item_id, {})
        self.rows.append({'itemId': item_id, 'nameEn': name_en or it.get('nameEn', item_id), 'nameZh': it.get('nameZh', ''),
                          'section': it.get('section', 'appendix'), 'weight': weight, 'errorEn': en, 'errorZh': zh or error_zh or '',
                          'evidence': evidence or {}, 'source': source})

    def consolidate(self):
        """One deduction per item at its highest level; section caps; total."""
        prio = {'engine': 2, 'engine-presence': 1, 'examiner-judgement': 0}
        best = {}
        for r in self.rows:
            k = r['itemId']
            key = (r['weight'], prio.get(r['source'], 0))
            if k not in best or key > (best[k]['weight'], prio.get(best[k]['source'], 0)):
                best[k] = r
        rows = sorted(best.values(), key=lambda r: -r['weight'])
        by_section = {}
        for r in rows:
            by_section.setdefault(r['section'], 0)
            by_section[r['section']] += r['weight']
        total = 0
        for sec, ded in by_section.items():
            total += min(ded, CAPS.get(sec, 10**9))
        score = max(0, 100 - total)
        autofail = any(r['weight'] >= 100 for r in rows)
        return {'rows': rows, 'deducted': min(100, total), 'score': 0 if autofail else score, 'autofail': autofail,
                'pass': (not autofail) and score >= 70}


def check_rule(rule, events, end_ms):
    """Evaluate one protocolRule; return evidence dict if it fires, else None."""
    c = rule['check']
    if c == 'present':   # event may be a list: any one of them satisfies the rule
        evs = rule['event'] if isinstance(rule['event'], list) else [rule['event']]
        if all(first_time(events, x) is None for x in evs):
            return {'t': end_ms, 'quote': f"never recorded: {' / '.join(evs)}"}
    elif c == 'absent':
        t = first_time(events, rule['event'])
        if t is not None:
            ev = next(e for e in events if e['name'] == rule['event'])
            return {'t': t, 'quote': ev.get('quote', '')}
    elif c == 'ordered':
        tf, tt = first_time(events, rule['first']), first_time(events, rule['then'])
        if tt is not None and (tf is None or tf > tt):
            ev = next(e for e in events if e['name'] == rule['then'])
            return {'t': tt, 'quote': ev.get('quote', '') or f"{rule['then']} before {rule['first']}"}
    elif c == 'max_count':
        ts = times(events, rule['event'])
        if len(ts) > rule['max']:
            return {'t': ts[rule['max']], 'quote': f"{rule['event']} x{len(ts)} (max {rule['max']})"}
    elif c == 'before_each':
        reqs = times(events, rule['requires'])
        for t in times(events, rule['event']):
            if not any(t - rule.get('withinMs', 10**9) <= r <= t for r in reqs):
                return {'t': t, 'quote': f"{rule['event']} without {rule['requires']} in the preceding {rule.get('withinMs', 0)//60000} min"}
    elif c == 'within_after':
        for t in times(events, rule['after']):
            if not any(t < x <= t + rule.get('withinMs', REASSESS_WINDOW_MS) for x in times(events, rule['event'])):
                return {'t': t, 'quote': f"no {rule['event']} within {rule.get('withinMs', REASSESS_WINDOW_MS)//60000} min after {rule['after']}"}
    return None


def pain_management(sheet, track, events, form):
    """Appendix A of the grading criteria."""
    pm = sheet.get('painManagement') or {}
    if not pm.get('applies'):
        return
    ent = first_time(events, 'drug:entonox')
    ace = first_time(events, 'drug:acetaminophen')
    ibu = first_time(events, 'drug:ibuprofen')
    realign = first_time(events, pm.get('realignmentEvent', 'skill-fracture-mgmt'))
    if pm.get('lateIsDetrimental') is False:
        realign = None
    name = 'Pain Management (Appendix A)'
    lic = {d['key']: d.get('licence', 'both') for d in sheet.get('drugs', [])}
    ind = pm.get('oralsIndicated', ['acetaminophen', 'ibuprofen'] if pm.get('indicatedForPcp', True) else [])
    ind = [k for k in ind if lic.get(k, 'both') in ('both', track)]   # contraindicated or out-of-licence orals are not "indicated"
    if ind:
        given = {'acetaminophen': ace, 'ibuprofen': ibu}
        got = sum(1 for k in ind if given.get(k) is not None)
        orals = 2 if got == len(ind) else (1 if got else 0)   # "both" = every indicated oral
        if ent is not None and orals == 2 and realign is not None and ent > realign:
            form.add('pain-management', 100, 'Delaying the Entonox until after they have realigned or performed fracture management when they have administered Acetaminophen and Ibuprofen', {'t': ent}, name_en=name)
        elif ent is not None and orals == 0:
            form.add('pain-management', 10, 'Administering Entonox for pain but not administering Acetaminophen and Ibuprofen (when indicated)', {'t': ent}, name_en=name)
        elif ent is not None and orals == 1:
            form.add('pain-management', 10, 'Administering one of either Acetaminophen and Ibuprofen for pain but not both and administers Entonox', {'t': ent}, name_en=name)
        elif ent is None and orals == 2:
            form.add('pain-management', 25, 'Administering Acetaminophen and Ibuprofen for pain but not Entonox', {'t': realign or 0}, name_en=name)
        elif ent is None and orals == 1:
            form.add('pain-management', 25, 'Administering one of either Acetaminophen and Ibuprofen for pain but not both and does not administer Entonox', {'t': realign or 0}, name_en=name)
    if ent is not None and realign is not None and ent > realign:
        # Entonox was indicated before the fracture management and came only after it: the
        # detriment the 100% line describes, at either licence level, with or without orals
        form.add('pain-management', 100, 'Does not administer Entonox in the instance when indicated where it does cause further detriment to the patient condition (realigning a limb/performed fracture management)', {'t': realign, 'quote': 'Entonox given only after the fracture management'}, name_en=name)
    elif ent is None and realign is not None:
        form.add('pain-management', 100, 'Does not administer Entonox in the instance when indicated where it does cause further detriment to the patient condition (realigning a limb/performed fracture management)', {'t': realign}, name_en=name)
    elif ent is None:
        form.add('pain-management', 25, 'Does not administer Entonox in the instance when it is indicated where it does not cause further detriment for the patient', {'t': 0}, name_en=name)


def same_figures(mismatch):
    """A 'mismatch' whose two sides carry the same numbers ("PCR says nitro at 09:30 and 13:30 vs nitro was given around
    09:30 and 13:30") is not a contradiction."""
    sides = _re.split(r'\bvs\.?\b|\bversus\b', mismatch, maxsplit=1, flags=_re.I)
    if len(sides) != 2:
        return False
    nums = [set(_re.findall(r'\d+(?:[:/.]\d+)?', s.split(':', 1)[1] if i == 0 and ':' in s else s)) for i, s in enumerate(sides)]
    return bool(nums[0]) and nums[0] == nums[1]


def score(sheet, track, events, end_ms, closing=None, quality=None):
    """Build the grading form.

    closing: {notification: {given, missing:[...]}, handoff: {given, missing:[...]},
              pcr: {submitted, missingFields:[...], mismatches:[...]}}   (from the finish pass)
    quality: [{itemId, weight, errorEn, quote, t}]                       (LLM picks, constrained)
    """
    ev = with_derived(events)
    form = Form()
    done_eids = set()
    for e in ev:
        done_eids.update(e.get('eids') or [])
    done_names = set(e['name'] for e in ev)
    drug_credit = set()
    if any(n.startswith('drug:') for n in done_names):   # giving a drug is initiating a protocol; the rules judge how well
        words = ['medication', 'drug', 'dose', 'analges'] + [a.lower() for d in sheet.get('drugs', []) for a in [d['key'].replace('-', ' ')] + (d.get('namesEn') or []) if len(a) >= 3]
        for e in applicable_expected(sheet, track):
            if e['itemId'] in ('protocols', 'skill-drug-admin') and any(_re.search(r'\b' + _re.escape(w), e['actionEn'].lower()) for w in words):
                drug_credit.add(e['eid'])

    # 1. presence of expected actions
    exp = applicable_expected(sheet, track)
    per_item = {}
    first100 = {}
    for e in exp:
        per_item[e['itemId']] = per_item.get(e['itemId'], 0) + 1
        if e['weight'] == 100 and e.get('phase', 'primary') == 'primary':
            first100.setdefault(e['itemId'], e['eid'])
    for e in exp:
        if e['itemId'] in PRESENCE_EXEMPT:
            continue
        # name-level credit: below 100, capped items, or the item's only action (no other action it could be confused with)
        if e['eid'] in done_eids or e['eid'] in drug_credit or (e['itemId'] in done_names and (e['weight'] < 100 or e['itemId'] in PRESENCE_CAP or per_item[e['itemId']] == 1)):
            continue
        w = min(e['weight'], PRESENCE_CAP.get(e['itemId'], 10**9))
        if w == 100 and (e.get('phase', 'primary') != 'primary' or e['eid'] != first100.get(e['itemId'])):
            w = 15   # the 100% strings describe the item's core initial-assessment act; other actions of the item are judged by the sheet's rules
        it = items().get(e['itemId'])
        if it and w not in it['weights']:
            w = max([x for x in it['weights'] if x <= w] or [it['weights'][-1]])
        if e['itemId'] in PRESENCE_CAP and e['actionEn'].lower().startswith('verbalize'):
            w = min(w, 15)   # not saying a ceiling/rule aloud is a caution, not a failed treatment
        form.add(e['itemId'], w, PREFERRED_MISS_VERBALIZE.get(e['itemId']) if w == 15 and e['actionEn'].lower().startswith('verbalize') else PREFERRED_MISS.get(e['itemId']),
                 {'t': end_ms, 'quote': 'not done / not verbalized: ' + e['actionEn']}, source='engine-presence')

    # 2. vitals timing (Overall Call Management)
    sets = derive_vitals_sets(ev)
    for s in sets:
        if s['complete'] is None:
            continue   # an unfinished set is a missing vital (presence rows), not a slow set
        took = s['complete'] - s['start']
        if took > VITALS_SET_MAX_MS:
            form.add('overall-call-management', 15, 'Does not complete a set of vital signs in less than 3 minutes and/or', {'t': s['start'], 'quote': f'set took {took/60000:.1f} min'})
            break
    priority = sheet['priority'] == 'rtc'
    mod_lo, mod_hi, major = (7, 8, 9) if priority else (17, 18, 19)
    if sets and sets[0]['complete'] is not None:
        nxt = sets[1]['start'] if len(sets) > 1 else end_ms
        gap_min = (nxt - sets[0]['complete']) / 60000
        if gap_min > major:
            form.add('overall-call-management', 15, 'Major delay in reassessing vital signs', {'t': nxt, 'quote': f'{gap_min:.0f} min between sets'})
        elif gap_min >= mod_lo:   # 7-9 (priority) / 17-19 (stable): moderate
            form.add('overall-call-management', 10, 'Moderate delay in reassessing vital signs', {'t': nxt, 'quote': f'{gap_min:.0f} min between sets'})

    # 3. transport decision and packaging time
    t_rtc, t_non = first_time(ev, 'transport:rtc'), first_time(ev, 'transport:non-rtc')
    correct = sheet['priority']
    accepted = sheet.get('acceptedPriorities') or [correct]   # e.g. post-ictal: guideline p.7 says altered LOC = unstable
    decided = 'rtc' if t_rtc is not None and (t_non is None or t_rtc < t_non) else ('non-rtc' if t_non is not None else None)
    if decided in accepted:
        correct = decided   # packaging limit follows the candidate's (acceptable) category
    if decided is None:
        form.add('transport', 25, 'Fails to place the patient in the correct category (Priority or Non-Priority – Medical/Trauma) at the end of the initial assessment and treats as such detrimental to patient care and/or', {'t': end_ms, 'quote': 'no transport decision'})
    elif decided != correct:
        form.add('transport', 25, 'Fails to place the patient in the correct category (Priority or Non-Priority – Medical/Trauma) at the end of the initial assessment and treats as such detrimental to patient care and/or', {'t': t_rtc if decided == 'rtc' else t_non, 'quote': f'decided {decided}, correct {correct}'})
    load_moves = [m for m in sheet.get('majorMoves', []) if m in ('load', 'lift-to-cot')]
    t_pack = min([x for x in (first_time(ev, 'move:load'), first_time(ev, 'move:lift-to-cot')) if x is not None], default=None)
    limit = 15 if correct == 'rtc' else 30
    t0 = 0
    pf = sheet.get('packagingFromEvent')   # e.g. ["state:rosc"]: an arrest is packaged from ROSC, not from the door
    if pf:
        starts = [x for x in (first_time(ev, k) for k in ([pf] if isinstance(pf, str) else pf)) if x is not None]
        t0 = min(starts) if starts else None
    if t0 is None:
        pass   # e.g. no ROSC in the run: packaging time is not judged
    elif t_pack is None or t_pack - t0 > limit * 60000:
        s = ('Does not assess, package, and have a Priority patient ready to load in 15 minutes or less where appropriate' if correct == 'rtc'
             else 'Does not assess, package, and have a non-Priority patient ready to load in 30 minutes or less where appropriate')
        form.add('transport', 25, s, {'t': t_pack or end_ms, 'quote': 'not packaged within %d min' % limit if t_pack else 'never packaged'})

    # 4. ongoing ABC-I after each major move
    handed = first_time(ev, 'hand-off-report')   # a move at the hand-over (onto the hospital's bed) is not followed by a reassessment
    moves = [e for e in ev if e['name'].startswith('move:') and (handed is None or e['t'] < handed - 60000)
             and not _re.search(MOVE_ARRIVAL_RX, (e.get('quote') or '').lower())]
    reassess = times(ev, 'ongoing-abc-i')
    if moves:
        groups = []
        for m in moves:
            gap = m['t'] - groups[-1][-1]['t'] if groups else None
            if groups and (gap <= MOVE_SEQUENCE_MS or (groups[-1][-1]['name'] == m['name'] and gap <= REASSESS_WINDOW_MS)):
                groups[-1].append(m)
            else:
                groups.append([m])
        for g in groups:
            first, last = g[0], g[-1]
            if end_ms - last['t'] < 60000:
                continue   # scenario ended right after the move; no chance to reassess
            if not any(first['t'] <= r <= last['t'] + REASSESS_WINDOW_MS for r in reassess):
                form.add('ongoing-abc-i', 15, 'Does not reassess A.B.C. I\'s after each major "move"', {'t': last['t'], 'quote': last.get('quote', last['name'])})
                break
    elif not reassess:
        form.add('ongoing-abc-i', 15, 'Does not reassess primary interventions at any time', {'t': end_ms})

    # 5. scenario protocol rules
    for rule in sheet.get('protocolRules', []):
        if rule.get('licence', 'both') not in ('both', track):
            continue
        hit = check_rule(rule, ev, end_ms)
        if hit:
            d = rule['deduct']
            form.add(d['itemId'], d['weight'], d['errorEn'], hit)

    # 6. Appendix A
    pain_management(sheet, track, ev, form)

    # 7. closing (notification / hand-off / PCR) from the finish pass
    c = closing or {}
    n = c.get('notification') or {}
    if not n.get('given'):
        form.add('notification', 5 if priority else 3, 'Fails to notify the hospital at any time for a critical patient' if priority else 'Fails to notify the hospital at any time for a non-critical patient', {'t': end_ms})
    else:
        miss = n.get('missing') or []
        crit = [m for m in miss if m in ('vitals', 'treatments', 'cc')]
        if crit:
            form.add('notification', 3, 'Failure to provide critical information potentially detrimental to patient care (e.g. not reporting ventilating the apneic patient)', {'t': n.get('t', end_ms), 'quote': 'missing: ' + ', '.join(crit)})
        elif miss:
            form.add('notification', 1, 'Failure to provide non-critical information in a record or report', {'t': n.get('t', end_ms), 'quote': 'missing: ' + ', '.join(miss)})
    h = c.get('handoff') or {}
    if not h.get('given'):
        form.add('hand-off-report', 5, 'Fails to provide a report and/or is unsure how to provide a handover report', {'t': end_ms})
    else:
        miss = h.get('missing') or []
        crit = [m for m in miss if m in ('initialVitals', 'finalVitals', 'treatments', 'allergies', 'meds', 'cc')]
        if len(miss) >= 5:
            form.add('hand-off-report', 5, 'Report given with gross deficiencies', {'t': h.get('t', end_ms), 'quote': 'missing: ' + ', '.join(miss)})
        elif crit:
            form.add('hand-off-report', 3, 'Fails to provide critical information in a record or report potentially detrimental to patient care', {'t': h.get('t', end_ms), 'quote': 'missing: ' + ', '.join(crit)})
        elif miss:
            form.add('hand-off-report', 1, 'Failure to provide non-critical information in a record or report', {'t': h.get('t', end_ms), 'quote': 'missing: ' + ', '.join(miss)})
    p = c.get('pcr') or {}
    if not p.get('submitted'):
        form.add('documentation', 5, 'Deduction if the candidate does not submit a PCR', {'t': end_ms})
    else:
        mf = p.get('missingFields') or []
        mm = [x for x in (p.get('mismatches') or []) if len(x) > 12 and (':' in x or '\u2014' in x or '-' in x) and not same_figures(x)]
        if len(mf) >= 3:
            form.add('documentation', 3, 'Deduction if the candidate misses significant data fields that are relevant to the simulation (e.g. missing three or more data fields)', {'t': end_ms, 'quote': 'missing: ' + ', '.join(mf)})
        elif mm:
            form.add('documentation', 3, "Deduction if the data entered does not match what occurred in the simulation (e.g. medications and allergies don't match between the scenario and the documentation)", {'t': end_ms, 'quote': '; '.join(mm)[:200]})
        elif mf:
            form.add('documentation', 1, 'Deduction if the candidate submits a PCR but it contains minor deficiencies (e.g. missing one or two data fields that are relevant to the simulation)', {'t': end_ms, 'quote': 'missing: ' + ', '.join(mf)})

    # 8. LLM quality picks (constrained to official strings; never raises a level the engine already set)
    for q in quality or []:
        it = items().get(q.get('itemId'))
        if not it:
            continue
        bucket = next((b for b in it['errorsByWeight'] if b['weight'] == q.get('weight')), None)
        if not bucket or q.get('errorEn') not in bucket['errorsEn']:
            continue
        form.add(q['itemId'], q['weight'], q['errorEn'], {'t': q.get('t', 0), 'quote': q.get('quote', '')}, source='examiner-judgement')

    result = form.consolidate()
    result['caps'] = CAPS
    result['vitalsSets'] = [{'start': s['start'], 'complete': s['complete'], 'items': s['items']} for s in sets]
    result['transport'] = {'decided': decided, 'correct': correct, 'packagedAt': t_pack}
    result['durationMs'] = end_ms
    return result


# ---------------------------------------------------------------- speech recognition
# The candidate talks into a phone; the browser hands over what it THINKS it heard. These are the mis-hearings of
# clinical words that come up again and again. The model does the real repair (its reading comes back as `heard`);
# this list is the safety net that keeps the engine's own detectors working when the model is slow or wrong.
ASR_FIXES = [(_re.compile(rx, _re.I), to) for rx, to in [
    (r"\b(?:sea|see|si|she)[ -]?spines?\b|\bc[ -]spines?\b|\bseaspine\b", 'c-spine'),
    (r"\bradio (?:pulse|pause|polls|pools|post)\b|\bradial (?:pause|polls|pools|post|pose)\b", 'radial pulse'),
    (r"\b(?:karate|corroded|carotene|corrupted|crowded|carotic|karate id) (?:pulse|pause|artery)\b", 'carotid pulse'),
    (r"\bnitro[ -]?(?:glistening|listening|glycerine|glisten|gliserin|glycerin)\b|\bnight ?row\b|\bnitroglycerine\b", 'nitroglycerin'),
    (r"\ba\.? s\.? a\b\.?|\bessay\b", 'ASA'),
    (r"\b(?:asprin|aspirine|ass prin)\b", 'aspirin'),
    (r"\b(?:and|an|in|on|end|ant) ?(?:tonox|tonics|tunics|tanox|tonex|to ?nox|tonnage|tannox)\b|\b(?:ento ?nox|intonox|antonox|entanox|entenox)\b", 'Entonox'),
    (r"\bs ?p ?o ?(?:2|two|to)\b|\bspeo ?2\b|\b(?:o2|oh ?2|oh two|oxygen) (?:sat(?:s|uration)?|sets?)\b|\bpulse ?ox(?:imeter|imetry)?\b", 'SpO2'),
    (r"\bsets\b(?! of\b)|\b(?<=her )set(?= (?:is|now|reading)\b)|\b(?<=his )set(?= (?:is|now|reading)\b)", 'sats'),
    (r"\bg c s\b|\bgc s\b|\bglasgow(?: coma)?(?: scale| score)?\b", 'GCS'),
    (r"\ba ?v ?p ?(?:u|you)\b", 'AVPU'),
    (r"\bo p a\b|\boral airway\b|\boro ?pharyngeal(?: airway)?\b", 'OPA'),
    (r"\bn p a\b|\bnasal airway\b|\bnaso ?pharyngeal(?: airway)?\b", 'NPA'),
    (r"\bb v m\b|\bbag[ -]?valve[ -]?mask\b|\bambu ?bag\b", 'BVM'),
    (r"\br t c\b|\barty ?c\b", 'RTC'),
    (r"\bb p\b|\bblood presser\b", 'blood pressure'),
    (r"\bb g l\b|\bglucometer\b|\b(?:sugar|glucose) (?:level|check|reading)\b", 'blood glucose'),
    (r"\b(?:rest|resp|rasp|respiration) rate\b", 'respiratory rate'),
    (r"\bpeople'?s?\b(?=(?: are| is)? (?:equal|reactive|round|dilated|pinpoint|constricted|size))", 'pupils'),
    (r"\b(?<=her )people'?s\b|\b(?<=his )people'?s\b|\b(?<=the )people'?s\b|\b(?<=check )people'?s\b|^\s*people'?s\s*$", 'pupils'),
    (r"\b(?:vito'?s|vittles|by tolls)\b", 'vitals'),
    (r"\b(?:ivy|eye v|i v)\b|\bintravenous\b", 'IV'),
    (r"\bt k o\b|\bto keep (?:the vein )?open\b", 'TKO'),
    (r"\b(?<=normal )(?:sailing|sailin|say line|sealing|celine)\b|\b(?<=IV )(?:sailing|say line|celine)\b|\b(?:sailing|say line|celine)(?= (?:bolus|running|lock|wide|tko|TKO))", 'saline'),
    (r"(?<=\d )m ?l\b|(?<=\d )mils?\b|(?<=\d )c ?c\b|(?<=\d )mls\b", 'mL'),
    (r"\bt x a\b|\btranexamic(?: acid)?\b|\btee x a\b", 'TXA'),
    (r"\bd ?(?:10|ten) ?w\b|\bdextrose 10\b", 'D10W'),
    (r"\bepi ?pen\b|\bepi nephron\b|\badrenalin\b|\badrenaline\b", 'epinephrine'),
    (r"\bnarcan\b|\bnalaxone\b|\b(?:no|na) lock zone\b", 'naloxone'),
    (r"\bventolin\b|\bsal butamol\b|\bsalbutomol\b|\balbuterol\b|\bsal beauty mall\b|\bsalbuta mall\b", 'salbutamol'),
    (r"\b(?:april|apra|ipra|a pra|eye pra) ?tropium\b|\batrovent\b", 'ipratropium'),
    (r"\b(?:see|sea|c|si) ?pap\b", 'CPAP'),
    (r"\bdex ?trolls\b|\bdextros\b", 'dextrose'),
    (r"\bdex a ?me ?tha ?zone\b|\bdexa methasone\b", 'dexamethasone'),
    (r"\bdi ?fen ?hydra ?mine\b|\bbenadryl\b", 'diphenhydramine'),
    (r"\bnew ?mo ?thorax\b", 'pneumothorax'),
    (r"\b(apply|applying|put|putting|place|placing|tighten|tightening|use|using|need)( a| the| on a| on the)? tournament\b", r'\1\2 tourniquet'),
    (r"\btournament(?= (?:on|above|high|time|is on|applied|tight))", 'tourniquet'),
    (r"\bglue ?cagon\b|\bglucogon\b|\bglue gone\b|\bgluca gone\b", 'glucagon'),
    (r"\bgravol\b|\bdimen hydrinate\b", 'dimenhydrinate'),
    (r"\btylenol\b|\bparacetamol\b", 'acetaminophen'),
    (r"\badvil\b|\bmotrin\b|\bi ?bu ?profen\b", 'ibuprofen'),
    (r"\bturn ?a ?kit\b|\btourney ?kit\b|\btorniquet\b|\btourniquette\b|\bturner kit\b", 'tourniquet'),
    (r"\b(?:hard|cervical|neck|c)[ -](?:caller|color|colour|kala|cola)\b", 'cervical collar'),
    (r"\b(?:oscar ?tate|a ?skull ?tate|oscillate|osculate|os ?cultate|ascultate|osculating|oscillating)\b", 'auscultate'),
    (r"\b(?:pal pate|pall pate|pulp ate|pal pating)\b", 'palpate'),
    (r"\bj v d\b|\bjay ?vd\b|\bjugular (?:vein|venous) distension\b", 'JVD'),
    (r"\btrack ?(?:ya|ia|ea)\b|\btrekkie ?a\b", 'trachea'),
    (r"\b(?:stare|steer|star|stairs)[ -]?chair\b", 'stair chair'),
    (r"\bstretch her\b", 'stretcher'),
    (r"\bglobes\b", 'gloves'),
    (r"\bb s i\b", 'BSI'),
    (r"\bp p e\b", 'PPE'),
    (r"\b(?:air|ear|airy) way\b", 'airway'),
    (r"\brapid (?:body|buddy|bodies|bali) (?:survey|server|surveys|servi)\b|\br b s\b", 'rapid body survey'),
    (r"\bhead ?(?:to|two|2|and) ?(?:toe|tow|toes|told)\b", 'head to toe'),
    (r"\bnon ?-?re ?-?(?:breather|breeder|breathing)\b|\bn r b\b", 'non-rebreather'),
    (r"\bnasal (?:canula|canola|prongs|kanula|prong|can you la|can ula)\b", 'nasal cannula'),
    (r"\bpelvi[cs] (?:bind her|finder|bender)\b", 'pelvic binder'),
    (r"\bexclusive dressing\b|\b(?:a|o|uh) ?clu?sive\b|\ba close of dressing\b", 'occlusive dressing'),
    (r"\bspleen ?t(?:ed|ing)?\b", 'splint'),
    (r"\bvia gra\b|\bviagara\b", 'Viagra'),
    (r"\bsee ?alice\b|\bc alice\b|\bsea ?list\b|\bsialis\b", 'Cialis'),
    (r"\blevy ?tra\b|\bla vitra\b", 'Levitra'),
    (r"\bre[ -]assess", 'reassess'),
    (r"\bre[ -]check", 'recheck'),
    (r"\ba b c(?:'?s)?\b", 'ABC'),
    (r"\b(?:o ?2|oh ?2|oh two)\b", 'oxygen'),
]]


def asr_fix(text):
    """The candidate's line with the common speech-recognition mistakes for clinical words put right."""
    out = text or ''
    for rx, to in ASR_FIXES:
        out = rx.sub(to, out)
    return out


def spellings(text, heard=None):
    """The readings of one candidate line the detectors look at: as recognised (repaired), and as the model understood it."""
    out = []
    for x in (asr_fix(text), asr_fix(heard) if heard else None):
        if x and x.strip() and _norm(x) not in [_norm(y) for y in out]:
            out.append(x.strip())
    return out or ['']


def detect(readings, sheet, track, t, history):
    """All of the engine's own detectors over every reading of one line; one event per name."""
    own = []
    for v in readings:
        own += keyword_events(v, sheet, t, history + own)
        own += drug_events(v, sheet, track, t, own)
        own += trigger_events(v, sheet, track, t, history + own)
        own += vitals_events(v, t, own)
    return own


# ---- a radio report or hand-off is often spoken as several short lines: once one starts, the lines that follow
# it (close in time, no question, nothing addressed to the patient or partner) are still the report.
# what ends a report: a question or a word to the patient / partner, or the candidate going back to work
REPORT_END_RX = _re.compile(r"\?|^\s*(any|do|does|did|how|what|can|could)\b|"
                            r"\b(sir|ma'?am|partner|you|your|you're|recheck\w*|reassess\w*|again|head to toe|"
                            r"(check|listen|look|palpate|auscultate|examine|feel)( to| at| for)? (the|his|her|him|both)|"
                            r"i('m| am| will|'ll)? (check|assess|apply|give|start|take|put|move|load|lift|look|listen|feel|palpate|auscultate|examine))\b", _re.I)
REPORT_SOFT_END_RX = _re.compile(r"\b(vitals?|vital signs?|set of)\b", _re.I)   # a vitals REQUEST ends a report; "first vitals 148 over 92" is the report itself
REPORT_DONE_RX = _re.compile(r"\b(that is|that's|end of) (my |the )?report\b|\bany questions\b", _re.I)
REPORT_GAP_MS = 45000


def read_as_report(entry):
    """How the live examiner read a candidate line of the log: 'notification' / 'hand-off-report', False (something else),
    or None when the line carries no record of it (older logs)."""
    got = entry.get('got')
    if not got:
        return None   # nothing recorded for the line: it does not say either way
    return next((g for g in got if g in ('notification', 'hand-off-report')), False)


HANDOFF_RX = _re.compile(r"\b(hand[- ]?off|handover|(?<!my )(?<!your )(?<!his )(?<!her )(?<!glove )(?<!gloved )(?<!one )(?<!a )hand over(?! (it|the wound|the hole|the seal|the bleed\w*|his|her|your|my|top|that|this)\b)|at the hospital|report to the (nurse|doctor|triage|receiving)|my (verbal )?report)\b", _re.I)


def report_chain(cand_lines):
    """The candidate lines that belong to a radio report / hand-off: {time: 'notification' | 'hand-off-report'}.
    cand_lines: [{'t', 'text', 'rep'}] oldest first. A report is opened by a line that says so (REPORT_RX); that line also
    says which of the two it is. Whether a later line still belongs to it is decided, when known, by how the live examiner
    read that line (rep: 'notification' / 'hand-off-report' = it recorded the line as that report, False = as something else); when that is not known
    (rep absent), by the words: a question, a word to the patient or partner, or going back to work ends the report."""
    inside, last_t, kind, out = False, None, 'notification', {}
    for c in cand_lines:
        txt = c.get('text') or ''
        if REPORT_RX.search(txt):
            if not inside or HANDOFF_RX.search(txt):
                kind = 'hand-off-report' if HANDOFF_RX.search(txt) else 'notification'
            inside = True
        elif inside and c['t'] - last_t > REPORT_GAP_MS:
            inside = bool(c.get('rep'))
            if inside:
                kind = c['rep'] if isinstance(c['rep'], str) else 'notification'
        elif inside and REPORT_DONE_RX.search(txt):
            out[c['t']] = kind; last_t = c['t']; inside = False   # "that's my report": the last line of it
            continue
        elif inside and c.get('rep') is not None:
            inside = bool(c['rep'])
        elif not inside and c.get('rep'):   # no opening words, but the examiner read the line as a report
            inside = True
            kind = c['rep'] if isinstance(c['rep'], str) else 'notification'
        elif inside and (REPORT_END_RX.search(txt) or (REPORT_SOFT_END_RX.search(txt) and not _re.search(r'\b\d{2,3}\b', txt))):
            inside = False
        if inside:
            out[c['t']] = kind; last_t = c['t']
    return out


REPORT_ELEMENTS = {'notification': ['ageSex', 'cc', 'moi', 'hxcc', 'vitals', 'treatments', 'findings'],
                   'handoff': ['ageSex', 'cc', 'moi', 'hxcc', 'initialVitals', 'finalVitals', 'pmhx', 'meds', 'allergies', 'treatments', 'findings']}


def reports_by_kind(cand_lines):
    """{'notification' | 'hand-off-report': {'t': first line's time, 'text': every line of it joined}} - the last report of each kind."""
    chain = report_chain(cand_lines)
    out, prev = {}, {}
    for c in cand_lines:
        k = chain.get(c['t'])
        if not k:
            continue
        if k not in out or c['t'] - prev[k] > REPORT_GAP_MS:
            out[k] = {'t': c['t'], 'text': ''}       # a later, separate report of the same kind replaces the earlier one
        out[k]['text'] = (out[k]['text'] + ' ' + (c.get('text') or '')).strip(); prev[k] = c['t']
    return out


def report_text(cand_lines, near_ms):
    """Everything said in the report that is nearest to near_ms (the whole chain, not just one line)."""
    chain = report_chain(cand_lines)
    if not chain:
        return ''
    groups, cur = [], []
    for c in cand_lines:
        if c['t'] in chain:
            if cur and c['t'] - cur[-1]['t'] > REPORT_GAP_MS:
                groups.append(cur); cur = []
            cur.append(c)
        elif cur:
            groups.append(cur); cur = []
    if cur:
        groups.append(cur)
    best = min(groups, key=lambda g: min(abs(c['t'] - near_ms) for c in g))
    return ' '.join(c.get('text', '') for c in best)


# ---- lines that are nothing but a vitals request are answered by the engine alone: instant, and no model call
PURE_VITALS_FILLER = set("""now i im am will ill take taking get getting check checking measure measuring obtain obtaining do doing want need
a an the his her their him please partner can could you me and also with what whats is are s again recheck rechecking repeat repeating
second third fourth fifth another new full complete set sets of vitals vital signs sign baseline okay ok so um uh next then let lets us we for on
by auscultation palpation left right arm rate rhythm strength depth character quality regularity effort size equality reactivity
colour color eyes verbal motor components score total reading level to give tell radial manual cuff stethoscope finger probe how about
one more time my it its actually wait just quickly first well sorry at this point current currently latest hey there""".split())


def pure_vitals_request(text, t, history):
    """Events for a line that only asks for vital signs ("pulse", "now the blood pressure", "second set of vitals"),
    or [] when the line says anything else. Never for a stated value, a plan with a condition, or a question about history."""
    raw = asr_fix(text or '')
    n = _norm(raw)
    if not n:
        return []
    named, rest = [], ' ' + n + ' '
    for name, rx, comps in VITALS_WORDS + VITALS_EXTRA:
        if _re.search(rx, rest):
            named.append((name, comps))
            rest = _re.sub(rx, ' ', rest)
    if _re.search(r'\d', rest):   # a number beside a vital is a value being stated, not a request
        return []
    generic = bool(_re.search(r'\b(vital signs?|vitals?)\b', rest))
    words = [w for w in rest.split() if w not in PURE_VITALS_FILLER]
    if words or not (named or generic):
        return []
    if generic and not any(nm in VITAL_ITEMS for nm, _ in named):
        named = [(nm, c) for nm, _, c in VITALS_WORDS[:3]] + named
    out = []
    for name, comps in named:
        out.append({'t': t, 'name': name, 'eids': [], 'quote': (text or '')[:120], 'components': named_components(name, n) or comps[:1]})
    return out


COMPONENT_WORDS = {
    'pulse': {'rate': r'\b(rate|fast|slow|how many)\b', 'rhythm': r'\b(rhythm|regular\w*|irregular\w*)\b', 'strength': r'\b(strength|strong|weak|thready|bounding|quality)\b'},
    'respirations': {'rate': r'\b(rate|fast|slow|how many)\b', 'depth': r'\b(depth|deep|shallow)\b', 'character': r'\b(character|quality|effort|rhythm|laboure?d|regular\w*|noisy|sounds?)\b'},
}


def named_components(name, norm_text):
    """Which parts of a pulse / respiration check the candidate's words ask for."""
    return [c for c, rx in COMPONENT_WORDS.get(name, {}).items() if _re.search(rx, norm_text)]


# ---- guards on what the model reports during the call
OMISSION_KEY_RX = _re.compile(r'(^|-)(not|without|never|no|left|unmanaged|ignored|unattended|unsealed|uncontrolled|delayed|skipped|abandoned)(-|$)')
GIVE_EVIDENCE = DRUG_GIVE[:-3] + r'|run(s|ning)?|wide open|connect(s|ing|ed)?|infus\w*|flow(s|ing)?|open(ing)? (it|the \w+) (up|wide)|gave|given|tablets?|tabs?|pills?|chewable|under (the|his|her|your) tongue|sublingual\w*|nebuli[sz]\w*|inhaler|mask on|here (is|are) (your|the|some)|take (this|these)|swallow|dose (number )?(one|two|three|1|2|3)|(first|second|third|another|next|one more) (dose|spray|puff|round)|breath\w*|hold (the|this|your) mask|mouthpiece|puffs?|inject\w*|drink|squeeze)\b'
# reading the checks aloud ("BP is over 110, heart rate between 50 and 150, no Viagra") is not giving the drug
CHECKS_ONLY = r"\b(blood pressure|bp|systolic|heart rate|pulse|sat\w*|spo2)\b.{0,40}\b(over|above|below|under|between|more than|less than|at least|greater than)\b|\bno (viagra|cialis|levitra|contraindication\w*)\b|\b(not|no) (allergic|allerg\w*)\b"
NOT_GIVING = r"\?\s*$|\b(any allerg\w*|allergic|do you|did you|have you|are you|can i|should i|may i|before i give|before giving|contraindicat\w*|can'?t give|cannot give|not giving|won'?t give|don'?t give|will not give|hold(ing)? off|withh?old\w*|rule out|ruling out|already|earlier|previously|we (gave|have given|administered)|(was|were|been) given|(two|three|2|3) times?|twice|eta|e t a|years? old|then (we )?(load|go|leave|transport))\b"


# Words a candidate uses for a drug without naming it. They count only when an examiner who read the line in context says
# the drug was given, and only when no OTHER drug of the station is named in the same sentence.
_FLUID = [r'bolus', r'fluids?', r'ringers?', r'crystalloid', r'\d{3,4} ?(ml|millilit\w*|cc)']
WEAK_ALIASES = {'normal-saline': _FLUID, 'iv-fluid-bolus': _FLUID, 'fluid-bolus': _FLUID,
                'cpap': [r'[0-9.]+ ?(cm|centimet\w*)( of)?( water| h2o)?'],
                'nitroglycerin': [r'sprays?( under| sublingual)', r'under (the|his|her|your) tongue'],
                'salbutamol': [r'inhaler', r'puffs?'], 'epinephrine': [r'auto ?injector'], 'asa': [r'chewable\w*'],
                'entonox': [r'gas'], 'd10w': [r'd ?10', r'd ten'], 'oral-glucose': [r'glucose gel', r'sugar gel', r'gel']}


def names_drug(low, drug, sheet=None, weak=False):
    """Does this (lower-case) sentence name the drug? weak=True also accepts the candidate's own words for it."""
    strong = [drug['key'].replace('-', ' ')] + [a.lower() for a in drug.get('namesEn', [])]
    if any(_re.search(r'\b' + _re.escape(a) + r'\b', low) for a in strong if len(a) >= 3):
        return True
    if weak and any(_re.search(r'\b' + rx + r'\b', low) for rx in WEAK_ALIASES.get(drug['key'], [])):
        return not any(names_drug(low, o) for o in (sheet or {}).get('drugs', []) if o['key'] != drug['key'])
    return False


CONTEXT_PLAN = r"\b(will|i'll|we'll|going to|gonna|plan\w*|if|should|would|could|might|may|can i|ready to|prepar\w*|before|after|until|max\w*|not|no|don'?t|peep|bvm)\b"


def context_drug_events(readings, sheet, t, prior, have):
    """Engine-side credit for a dose that does not name its drug ("i start at 5 centimetres of water", "i run the second
    500 mL now") when the candidate named that drug in the two minutes before. prior: [{'t', 'readings'}] earlier lines."""
    lines = [asr_fix(r).lower() for r in readings if r]
    if not lines or any(REPORT_RX.search(l) or _re.search(NOT_GIVING, l) or _re.search(CONTEXT_PLAN, l) for l in lines):
        return []
    out = []
    for d in sheet.get('drugs', []):
        name = 'drug:' + d['key']
        if name in have or any(names_drug(l, d) for l in lines):
            continue   # named outright: the ordinary detectors and the model deal with it
        if not any(names_drug(l, d, sheet, weak=True) and (_re.search(GIVE_EVIDENCE, l) or _re.search(r'\d', l)) for l in lines):
            continue
        if any(names_drug(asr_fix(r).lower(), d) for c in prior if 0 < t - c['t'] <= 120000 for r in c['readings']):
            out.append({'t': t, 'name': name, 'eids': [], 'quote': readings[0][:120], 'components': ['context']})
    return out


# "we give the epi here, then we load": the plan, told to the partner - the dose comes later, in its own words
PLAN_TOLD = r"\b(we|i) give\b[^.?!]{0,60}\bthen (we )?(load|go|leave|transport)\b"
# "we give tylenol 1000, advil 400 and entonox, traction splint and cold pack": a summary of what was done (a report), not a dose
WE_SUMMARY = r"\b(splint\w*|dressings?|bandag\w*|tourniquet|cold pack|ice pack|collar|backboard|clamshell|binder|blankets?)\b"


def _told_not_given(sentence, whole):
    low = sentence.lower()
    if _re.search(r'\b(eta|e t a|years? old)\b', low):
        return True   # a line of a radio report or hand-off
    if not _re.search(r'\b(we|i) give\b', low):
        return False
    if _re.search(PLAN_TOLD, (whole or '').lower()):
        return True
    return bool(_re.search(r'\bwe give\b', low)) and not _re.search(r'\b(now|right now)\b', low) \
        and bool(_re.search(WE_SUMMARY, low) or len(_re.findall(r'\band\b', low)) >= 2)


def drug_evidence(readings, drug, trusted=False, sheet=None):
    """Is this drug being GIVEN in one of the readings of the line? A clause that names it must not be a question, a
    screening question, a refusal or a report. On the engine's own account it must also carry a giving word or a dose;
    when an examiner who read the line in context says it was given (trusted), it is enough that the clause is not
    just the checks being read aloud."""
    for r in readings:
        whole = asr_fix(r or '')
        for sent in _re.split(r'(?<=[.;!?])\s+|\s+(?:but|then)\s+', whole):
            low = sent.lower()
            if not names_drug(low, drug, sheet, weak=trusted):
                continue
            if _re.search(NOT_GIVING, low) or _told_not_given(sent, whole):
                continue
            if _re.search(GIVE_EVIDENCE, low) or _re.search(DOSE, low) or (trusted and not _re.search(CHECKS_ONLY, low)):
                return True
    return False


DISTAL_RX = r"\b(distal|pedal|dorsalis|c ?s ?m|p ?m ?s|sensation|below the (injury|fracture|splint|wound|tourniquet)|(injured|affected|broken|hurt) (hand|arm|leg|foot|wrist|ankle|side)|foot|feet|toes?|fingers?)\b"
RATE_RX = r"\b(rate|vitals?|vital signs?|how fast|per minute|beats)\b"


def guard_model_events(events, readings, sheet):
    """Drop model-reported events the candidate's own words do not support:
    - a drug is credited only when the line gives it (not for a contraindication question or a checklist read aloud);
    - an omission ("not primed", "without a BP check") cannot be judged from one line - the end-of-station audit sees the whole call;
    - a vital whose value the candidate is stating is a read-back, not a measurement;
    - the rapid body survey is not the secondary exam: it earns no pe-* item."""
    drugs = {d['key']: d for d in sheet.get('drugs', [])}
    line = ' . '.join(readings)
    survey = any(e['name'] == 'rapid-body-survey' for e in events)
    out = []
    for e in events:
        n = e['name']
        if survey and n.startswith('pe-'):
            continue
        if n.startswith('drug:'):
            if not drug_evidence(readings, drugs.get(n[5:], {'key': n[5:]}), trusted=True, sheet=sheet):
                continue
        elif OMISSION_KEY_RX.search(n):
            continue
        elif n in VITAL_ALL and (states_value(n, line) or all(reads_back(n, r) for r in readings)):
            continue
        elif n.startswith('move:'):
            sents = [x for r in readings for x in _re.split(r'(?<=[.;!?])\s+', r or '') if x.strip()]
            about = [x for x in sents if _re.search(MOVE_WORDS, x.lower())] or sents
            if any(_re.search(MOVE_ARRIVAL_RX, x.lower()) for x in sents):
                continue
            if about and all(move_is_plan(x) for x in about):
                continue   # told to the partner as what comes next; the move itself is recorded when it happens (or by the audit)
        elif n == 'pulse' and _re.search(DISTAL_RX, _norm(line)) and not _re.search(RATE_RX, _norm(line)):
            continue   # the examiner answers it as a finding (present / absent, sensation, movement)
        out.append(e)
    return out


# ---------------------------------------------------------------- end-of-station audit
def audit_targets(sheet, track, events):
    """What the audit is asked to look at: expected actions with no credit yet, the sheet's special events, and the drugs."""
    ev = with_derived(events)
    done_eids = {x for e in ev for x in (e.get('eids') or [])}
    done_names = {e['name'] for e in ev}
    exp = applicable_expected(sheet, track)
    per_item = {}
    for e in exp:
        per_item[e['itemId']] = per_item.get(e['itemId'], 0) + 1
    missing = [{'eid': e['eid'], 'item': e['itemId'], 'action': e['actionEn']} for e in exp
               if e['itemId'] not in PRESENCE_EXEMPT and e['eid'] not in done_eids
               and not (e['itemId'] in done_names and (e['weight'] < 100 or e['itemId'] in PRESENCE_CAP or per_item[e['itemId']] == 1))]
    good, bad = set(), set()
    for r in sheet.get('protocolRules', []):
        if r.get('licence', 'both') not in ('both', track):
            continue
        if r['check'] in ('present',):
            good.update(r['event'] if isinstance(r['event'], list) else [r['event']])
        elif r['check'] == 'before_each':
            good.add(r['requires'])
        elif r['check'] == 'ordered':
            good.add(r['first'])
        elif r['check'] in ('absent', 'max_count') and isinstance(r.get('event'), str):
            bad.add(r['event'])
    desc = {sp['key']: sp.get('descriptionEn', '') for sp in sheet.get('specialEvents', [])}
    specials = []
    for k in sorted((good | bad) & set(desc)):
        specials.append({'key': k, 'kind': 'bad act' if k in bad else 'good act', 'recorded': k in done_names, 'description': desc[k]})
    return {'missing': missing, 'specials': specials, 'moves': [m for m in sheet.get('majorMoves', []) if 'move:' + m not in done_names],
            'transportRecorded': any(n.startswith('transport:') for n in done_names)}


# what a line must mention before the audit may credit it as an exam of a region or an enquiry about a body system
AUDIT_NEEDS = {
    'pe-head-neck': r'\b(head|neck|face|facial|scalp|skull|jvd|jugular|trache\w*|pupils?|eyes?|ears?|nose|mouth|jaw|throat|droop\w*|smile)\b',
    'pe-chest-lungs': r'\b(chest|lungs?|auscultat\w*|listen\w*|breath sounds?|air entry|ribs?|sternum|clavicle\w*|thorax)\b',
    'pe-abdomen': r'\b(abdom\w*|belly|stomach|tummy|quadrants?|guarding|distension|distended)\b',
    'pe-back': r'\b(back|spine|spinal|posterior|log ?roll\w*|behind|sacr\w*|flanks?|buttocks?)\b',
    'pe-lower-extremities': r'\b(legs?|feet|foot|ankles?|pedal|calf|calves|knees?|thighs?|toes?|lower (extremit\w*|limbs?)|femur)\b',
    'pe-upper-extremities': r'\b(arms?|hands?|wrists?|elbows?|shoulders?|fingers?|grips?|squeeze|radial\w*|upper (extremit\w*|limbs?))\b',
    'fe-general-health': r'\b(sleep\w*|slept|alcohol|drink\w*|meals?|eat\w*|ate|stress\w*|health\w*|ill\w*|sick\w*|fever\w*|weight|appetite|tired|fatigue\w*|feel\w*|felt|recent\w*|lately|unwell|well)\b',
    'fe-cns': r'\b(dizz\w*|faint\w*|headache\w*|pass\w* out|syncop\w*|seizure\w*|numb\w*|tingl\w*|weak\w*|vision|confus\w*|nervous|neuro\w*|memory|balance|conscious\w*|black ?out\w*|thinking)\b',
    'fe-respiratory': r'\b(breath\w*|cough\w*|lungs?|respirat\w*|wheez\w*|sputum|phlegm|asthma|copd|sob|pillows?|lying flat|lie flat|inhaler|puffer)\b',
    'fe-cardiovascular': r'\b(heart|cardi\w*|palpitation\w*|racing|chest pain|ankles?|swell\w*|swollen|edema|circulation|blood pressure|pillows?|pacemaker|angina|blood thinner\w*)\b',
    'fe-gi-gu': r'\b(nause\w*|vomit\w*|belly|abdom\w*|stomach|bowel\w*|urin\w*|pee\w*|diarrh\w*|indigestion|heartburn|constipat\w*|stool\w*|poop\w*|bladder|kidney\w*|g ?i|g ?u|toilet|washroom|period\w*|pregnan\w*|cramp\w*)\b',
    'fe-integumentary': r'\b(skin|rash\w*|wounds?|sores?|itch\w*|hives|bruis\w*|lesions?|cuts?|integument\w*)\b',
    'fe-musculoskeletal': r'\b(musc\w*|joints?|bones?|injur\w*|ache\w*|tender\w*|press\w*|stiff\w*|arthrit\w*|sprain\w*|fracture\w*|skeletal|pain in)\b',
    'fe-endocrine': r'\b(diabet\w*|thyroid|endocrine|insulin|hormone\w*|sugar (problem|disease|trouble)s?|(high|low) (blood )?sugar)\b',   # not "check the blood sugar"
    'fe-eent': r'\b(eyes?|ears?|nose|throat|vision|hearing|swallow\w*|sinus\w*|e ?e ?n ?t)\b',
}


def _find_line(quote, t_ms, cand):
    """The candidate line an audit quote comes from: by its words (in any reading), else the line at the stated time."""
    q = _norm(quote)[:40]
    if len(q) >= 6:
        for c in reversed(cand):
            if any(q in _norm(x) for x in c['readings']):
                return c
        words = [w for w in q.split() if len(w) >= 4]
        if len(words) >= 2:   # the audit often tidies the wording: accept the line that shares most of its content words
            best = max(cand, key=lambda c: sum(1 for w in words if any(w in _norm(x) for x in c['readings'])), default=None)
            if best and sum(1 for w in words if any(w in _norm(x) for x in best['readings'])) >= max(2, len(words) * 2 // 3):
                return best
    if t_ms is not None:
        near = [c for c in cand if abs(c['t'] - t_ms) <= 2000]
        if near:
            return min(near, key=lambda c: abs(c['t'] - t_ms))
    return None


def apply_audit(sheet, track, events, audit, cand, report_ts=()):
    """Correct the event record with the audit's findings. cand: [{'t', 'readings': [...]}] candidate lines, oldest first.
    Every correction must point at something the candidate actually said; anything else is ignored.
    report_ts: the times of the lines that belong to a radio report or hand-off - a drug named there is being reported, not given.
    Returns (events, notes) - notes say what was added or removed, for the candidate to see."""
    if not isinstance(audit, dict):
        return events, []
    events = [dict(e) for e in events]
    notes = []
    exp = {e['eid']: e for e in applicable_expected(sheet, track)}
    have = {x for e in events for x in (e.get('eids') or [])}
    tms = lambda v: int(v) * 1000 if isinstance(v, (int, float)) and v < 10000 else (int(v) if isinstance(v, (int, float)) else None)

    for c in audit.get('credits') or []:
        e = exp.get((c or {}).get('eid'))
        if not e or e['eid'] in have:
            continue
        line = _find_line(c.get('quote', ''), tms(c.get('t')), cand)
        if not line or len(_norm(c.get('quote', ''))) < 4:
            continue
        if e['itemId'].startswith('pe-') and any(x['name'] == 'rapid-body-survey' and x['t'] == line['t'] for x in events):
            continue   # the rapid body survey names the regions; it is not the secondary exam
        need = AUDIT_NEEDS.get(e['itemId'])
        if need and not _re.search(need, ' . '.join(asr_fix(r) for r in line['readings'] + [c.get('quote') or '']).lower()):
            continue   # the line is about another region / system: the audit was being generous, not fair
        events.append({'t': line['t'], 'name': e['itemId'], 'eids': [e['eid']], 'quote': (c.get('quote') or '')[:200], 'components': ['audit']})
        have.add(e['eid'])
        notes.append({'kind': 'credited', 't': line['t'], 'what': e['actionEn'], 'quote': (c.get('quote') or '')[:200]})

    drugs = {d['key']: d for d in sheet.get('drugs', [])}
    dname = lambda n: (drugs.get(n[5:], {}).get('namesEn') or [n[5:]])[0]
    if isinstance(audit.get('drugs'), list):
        given = []
        for d in audit['drugs']:
            k = ((d or {}).get('key') or '').strip().lower()
            if k not in drugs:
                continue
            line = _find_line(d.get('quote', ''), tms(d.get('t')), cand)
            if not line or line['t'] in report_ts or REPORT_RX.search(' '.join(line['readings'])):
                continue
            if not drug_evidence(line['readings'] + [d.get('quote', '')], drugs[k], trusted=True, sheet=sheet):
                # "i run the second 500 now", "okay it is running": no drug in the line itself - accept it when the line gives
                # something and the candidate named this drug in the two minutes before (never inside a report)
                fixed = [asr_fix(r).lower() for r in line['readings']]
                giving = any(_re.search(GIVE_EVIDENCE, r) or _re.search(DOSE, r) for r in fixed) and not any(_re.search(NOT_GIVING, r) for r in fixed)
                named = any(names_drug(asr_fix(r).lower(), drugs[k], sheet, weak=True) for c in cand
                            if 0 < line['t'] - c['t'] <= 120000 and c['t'] not in report_ts for r in c['readings'])
                if not (giving and named):
                    continue
            if any(g['name'] == 'drug:' + k and abs(g['t'] - line['t']) < DRUG_SAME_DOSE_MS for g in given):
                continue
            given.append({'t': line['t'], 'name': 'drug:' + k, 'eids': [], 'quote': (d.get('quote') or '')[:200], 'components': ['audit']})
        live = [e for e in events if e['name'].startswith('drug:')]
        for e in live:   # a dose recorded during the call stays when the candidate's own line plainly gives it
            line = next((c for c in cand if c['t'] == e['t']), None)
            if line and line['t'] not in report_ts and drug_evidence(line['readings'], drugs.get(e['name'][5:], {'key': e['name'][5:]}), trusted=True, sheet=sheet) \
                    and not any(g['name'] == e['name'] and abs(g['t'] - e['t']) < DRUG_SAME_DOSE_MS for g in given):
                given.append(e)
        for e in live:
            if not any(g['name'] == e['name'] and abs(g['t'] - e['t']) < DRUG_SAME_DOSE_MS for g in given):
                notes.append({'kind': 'removed', 't': e['t'], 'what': dname(e['name']) + ' was recorded as given on this line, but the line does not give it', 'quote': e.get('quote', '')})
        for g in given:
            if not any(e['name'] == g['name'] and abs(e['t'] - g['t']) < DRUG_SAME_DOSE_MS for e in live):
                notes.append({'kind': 'credited', 't': g['t'], 'what': dname(g['name']) + ' given', 'quote': g.get('quote', '')})
        events = [e for e in events if not e['name'].startswith('drug:')] + given

    keys = {sp['key'] for sp in sheet.get('specialEvents', [])}
    bad = bad_act_names(sheet)
    for sp in audit.get('specials') or []:
        k = (sp or {}).get('key')
        if k not in keys:
            continue
        recorded = [e for e in events if e['name'] == k]
        if sp.get('happened'):
            if recorded:
                continue
            line = _find_line(sp.get('quote', ''), tms(sp.get('t')), cand)
            if not line:
                continue
            events.append({'t': line['t'], 'name': k, 'eids': [], 'quote': (sp.get('quote') or '')[:200], 'components': ['audit']})
            if k not in bad:
                notes.append({'kind': 'credited', 't': line['t'], 'what': k.replace('-', ' '), 'quote': (sp.get('quote') or '')[:200]})
        elif recorded and k in bad:
            events = [e for e in events if e['name'] != k]
            notes.append({'kind': 'removed', 't': recorded[0]['t'], 'what': '"' + k.replace('-', ' ') + '" was recorded during the call, but it did not happen', 'quote': recorded[0].get('quote', '')})

    moves = set(sheet.get('majorMoves', []))
    for m in audit.get('moves') or []:
        k = ((m or {}).get('key') or '').strip().lower()
        if k not in moves or any(e['name'] == 'move:' + k for e in events):
            continue
        line = _find_line(m.get('quote', ''), tms(m.get('t')), cand)
        if line and (line['t'] in report_ts or any(_re.search(MOVE_ARRIVAL_RX, asr_fix(r).lower()) for r in line['readings'])):
            continue   # onto the hospital's bed, or a line of the hand-over: not a move of the call
        if line:
            events.append({'t': line['t'], 'name': 'move:' + k, 'eids': [], 'quote': (m.get('quote') or '')[:200], 'components': ['audit']})
            notes.append({'kind': 'credited', 't': line['t'], 'what': 'major move: ' + k.replace('-', ' '), 'quote': (m.get('quote') or '')[:200]})

    tr = audit.get('transport') or {}
    if tr.get('category') in ('rtc', 'non-rtc') and not any(e['name'].startswith('transport:') for e in events):
        line = _find_line(tr.get('quote', ''), tms(tr.get('t')), cand)
        if line:
            events.append({'t': line['t'], 'name': 'transport:' + tr['category'], 'eids': [], 'quote': (tr.get('quote') or '')[:200], 'components': ['audit']})
            notes.append({'kind': 'credited', 't': line['t'], 'what': 'transport category: ' + tr['category'].upper(), 'quote': (tr.get('quote') or '')[:200]})
    return sorted(events, key=lambda e: e['t']), notes


NUMBER_WORDS = r'\b(zero|oh|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|half|point|double|first|second|third)\b'


def _vitals_named(text):
    n = ' ' + _norm(asr_fix(text or '')) + ' '
    return {nm for nm, rx, _ in VITALS_WORDS + VITALS_EXTRA if _re.search(rx, n)}


def own_words(raw, heard):
    """The model's reading of ONE line must stay that line. When it comes back clearly longer than what was said (earlier
    lines repeated in front of it), keep only the last sentences - the fewest that cover the line itself."""
    if not heard:
        return ''
    figures = _re.sub(r'(?i)\b(spo2|o2|co2|n2o|h2o|d10w?|d5w|t3|t4|c[1-7]|l[1-5])\b', ' ', heard)   # names with a digit in them are not values
    if _re.search(r'\d', figures) and not _re.search(r'\d', raw) and not _re.search(NUMBER_WORDS, _norm(raw)):
        return ''   # a value the candidate never said: the reading is not theirs
    if _vitals_named(raw) - _vitals_named(heard):
        return ''   # the vital they named is gone from the reading ("blood pressure" -> "blood sugar"): a rewrite, not a repair
    n_raw = len(_norm(raw).split())
    if len(_norm(heard).split()) <= n_raw + max(3, n_raw * 0.3):
        return heard
    keep, words = [], 0
    for sent in reversed(_re.split(r'(?<=[.;!?])\s+', heard)):
        keep.insert(0, sent); words += len(_norm(sent).split())
        if words >= n_raw * 0.7:
            break
    out = ' '.join(keep).strip()
    return out if len(_norm(out).split()) <= n_raw * 2 + 6 else ''
