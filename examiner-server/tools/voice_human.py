# -*- coding: utf-8 -*-
"""A candidate who behaves like a person, played turn by turn by a model, against the live examiner API.

Unlike the scripted candidates (e2e_voice.py), this one does not know the patient: it hears only what the examiner,
the patient and the partner say back, and decides its next words from that - it repeats a number it was just told,
asks again when it got no answer, explains itself when asked "what are you looking for?", hesitates, corrects itself.
Its words arrive the way a phone's speech recognition types them (second-language English, no punctuation, clinical
words misheard). The clock is a real one: speaking time, the pause that ends an utterance, the examiner's thinking
time (as measured) and the time its voice takes to read the answer.

Usage: python examiner-server/tools/voice_human.py <station> [pcp|emr] [--dump file.json] [--max-lines 170] [--held]
  --held   count the clock the way the page does since v99: the wait for the examiner's answer is not the candidate's time
Needs CCVIBE_API_KEY (the candidate) and the local examiner server on :8787. About two model calls per line.
Ends with: the grading form, FAIRNESS (deductions for things the candidate tagged as done), the candidate's own
COMPLAINTS about the examiner's replies, the questions that got no answer, and where the time went.
"""
import io, json, os, re, sys, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import anthropic
import engine

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
args = [a for a in sys.argv[1:] if not a.startswith('--')]
sid = args[0]
track = args[1] if len(args) > 1 else 'pcp'
opt = lambda name, default=None: (sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default)
DUMP = opt('--dump')
MAX_LINES = int(opt('--max-lines', '230'))
HELD = '--held' in sys.argv
BASE = opt('--base', 'http://127.0.0.1:8787')
MODEL = os.environ.get('VOICE_HUMAN_MODEL', 'claude-sonnet-5-5')
sheet = engine.load_sheet(sid)
client = anthropic.Anthropic(api_key=os.environ['CCVIBE_API_KEY'], base_url=os.environ.get('CCVIBE_BASE_URL', 'https://cc-vibe.com'), max_retries=2, timeout=120.0)


def post(path, body):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode(), headers={'content-type': 'application/json', 'X-Device': 'voice-human'}, method='POST')
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.loads(r.read())


SYSTEM = """You are role-playing a paramedic student taking a spoken practical exam station (British Columbia, EMALB) on her phone.
An examiner bot voices the examiner, the patient, bystanders and your partner. You are the CANDIDATE. You talk; a phone types what it hears.

WHO YOU ARE
A well-prepared student whose first language is Mandarin. You know the routine and this kind of call well (see YOUR STUDY NOTES), but you
are a person in an exam: a little nervous, thinking aloud, simple words, short sentences, grammar slips (missing articles, "he have",
"is hurt where"). You are NOT reading a script.

WHAT YOU KNOW
Only the dispatch, and what has been said back to you in the conversation. You cannot see the patient. You never state a finding, a vital
sign, a history fact or a number that nobody has told you yet - you ask or assess, then you hear the answer.

HOW A PERSON BEHAVES (do these naturally, not on every line)
- One or two things at a time. Short bursts: 3 to 14 words each.
- When you get an answer you sometimes (about one answer in three, when it matters) repeat the important part in a few words - only
  what you were actually told - and you do it at the START of your next burst, in the same breath as what you do next
  ("ok 84 over 50 low. partner get the stretcher ready"). You do not spend a whole burst on "ok".
- When a question gets NO answer (or an answer to something else), you ask again in other words, once ("sorry what is her blood pressure").
  If there is still nothing, you move on.
- When the examiner asks what you are looking for, you say what you check for, specifically.
- Sometimes you hesitate or restart ("um", "ok so", "wait", "sorry i mean"), and now and then you correct yourself.
- You say what you do as you do it ("i put oxygen on her now"), you talk to the patient and to your partner by name or "partner".
- You keep an eye on the clock: a priority patient should be on the stretcher and loaded within about 13 minutes of the start; vital signs
  are repeated about every 5 minutes for a priority patient (15 for a stable one). You do not rush past assessments to do it.

WHAT THE PHONE TYPES (this is what you output - not clean English)
- lower case, no punctuation, no apostrophes, numbers as digits
- about one burst in four has a clinical word misheard the way speech recognition does it (phonetically close everyday words):
  c-spine -> "sea spine", radial pulse -> "radio pulse", auscultate -> "oscillate", Entonox -> "and tonox", ASA -> "essay", sats -> "sets",
  pupils -> "peoples", GCS -> "g c s", BP -> "b p", IV -> "i v", saline -> "sailing", tourniquet -> "tournament", CPAP -> "see pap" ...
  invent others in the same spirit; a real recogniser gets the word right more often than not.

THE CALL
Work through the station in exam order, doing everything in YOUR STUDY NOTES that is STILL TO DO: scene and safety, PPE, first look, level of
consciousness, c-spine decision, airway, breathing, circulation, rapid body survey, skin, oxygen decision, position, transport decision said
aloud, the treatments this call needs (each drug: ask about its cautions, then say the drug, the dose and the route when you give it), the
history, a full set of vital signs, moving and loading the patient (say it when it happens, then re-check airway breathing circulation),
the functional enquiry system by system and the head-to-toe exam region by region, repeat vital signs, the radio call to the hospital
(several bursts: age and sex, complaint, what happened, the vital sign numbers you were told, what you gave, findings, ETA), and at the
hospital the hand-over report (age and sex, complaint, history of it, medical history, medications, allergies, first and latest vital signs
with numbers, treatments, findings). After the hand-over is complete, set finished to true.

OUTPUT
Call the `say` tool with what you say NEXT: 1 to 3 bursts. Give several bursts only when you are doing things in a row that need no answer;
a burst that asks something is the last one of the call (you wait for the answer). For each burst list in `does` the ids from STILL TO DO /
YOUR STUDY NOTES that this burst does (often none). In `complaint` write, in a few plain words, what was wrong with the examiner's LAST reply
if anything was (it did not answer, it answered something else, it made no sense, it told me something I had not asked) - otherwise leave
it empty."""

SAY = {
    'name': 'say',
    'description': "The candidate's next bursts, as typed by the phone.",
    'input_schema': {'type': 'object', 'properties': {
        'bursts': {'type': 'array', 'items': {'type': 'object', 'properties': {
            'text': {'type': 'string'}, 'does': {'type': 'array', 'items': {'type': 'string'}}}, 'required': ['text', 'does']}},
        'complaint': {'type': 'string'},
        'finished': {'type': 'boolean'}},
        'required': ['bursts', 'complaint', 'finished']},
}
PCR_TOOL = {
    'name': 'pcr', 'description': 'The patient care report the candidate hands in.',
    'input_schema': {'type': 'object', 'properties': {k: {'type': 'string'} for k in ('cc', 'hxcc', 'pmhx', 'meds', 'allergies', 'vitals', 'treatments', 'findings', 'narrative')},
                     'required': ['cc', 'hxcc', 'pmhx', 'meds', 'allergies', 'vitals', 'treatments', 'findings', 'narrative']},
}

exp = engine.applicable_expected(sheet, track)
drugs = [{k: d.get(k) for k in ('namesEn', 'doseEn', 'cautionsEn', 'indicationsEn', 'contraindicationsEn') if d.get(k)} for d in sheet.get('drugs', [])
         if d.get('licence', 'both') in ('both', track)]
rules = [r['deduct']['errorEn'] + ' [' + r['id'].replace('-', ' ') + ']' for r in sheet.get('protocolRules', []) if r.get('licence', 'both') in ('both', track)]
NOTES = ('STATION: ' + sheet['titleEn'] + ' - you are tested at ' + track.upper() + ' level'
         + '\nDISPATCH (all you know at the start): ' + sheet['dispatchEn'] + (' ' + sheet.get('dispatchUpdateEn', '') if sheet.get('dispatchUpdateEn') else '')
         + '\n\nYOUR STUDY NOTES - what a good candidate does on this kind of call (ids in front):\n'
         + '\n'.join(f"{e['eid']} [{e.get('phase')}] {e['actionEn']}" for e in exp)
         + '\n\nDRUGS YOU MAY NEED (your level), as you learned them:\n' + json.dumps(drugs, ensure_ascii=False)
         + '\n\nMISTAKES THAT COST MARKS HERE:\n' + '\n'.join('- ' + r for r in rules)
         + '\n\nMOVES TO SAY ALOUD: ' + ', '.join(sheet.get('majorMoves', []))
         + '\n\nLEVEL NOTE: ' + (sheet.get('trackNotes') or {}).get(track + 'En', ''))

QUESTION = re.compile(r"^\s*(?:(?:ok(?:ay)?|so|and|um+|uh+|now|then|sir|ma'?am|partner|hello|hi|sorry|wait)[\s,]+)*"
                      r"(?:what|whats|how|when|where|who|which|why|is|are|was|were|do|does|did|can|could|has|have|had|any|will|would)\b"
                      r"|\b(?:what is|what are|whats|how is|how are|how much|how many|is there|are there|do i (?:see|hear|find|feel)|can you tell)\b", re.I)
fmt = lambda ms: f'{ms // 60000:02d}:{ms // 1000 % 60:02d}'
words = lambda s: len((s or '').split())

start = post('/api/examiner/start', {'scenarioId': sid, 'track': track})
print('STATION:', start['scenario']['titleEn'], '|', track, '| clock:', 'wait for the examiner not counted (v99 page)' if HELD else 'wall clock (v98 page)')
log, events, fired = [{'t': 0, 'role': 'examiner', 'text': 'Okay. You may begin.'}], [], []
convo = ['EXAMINER: Okay. You may begin.']
done_eids, tags = set(), {}          # tags: log time -> eids the candidate meant
complaints, silent_q, clarify = [], [], 0
clock = 0.0                          # seconds since "you may begin", as the page would report it
spent = {'speaking': 0.0, 'pause': 0.0, 'waiting': 0.0, 'listening': 0.0, 'thinking': 0.0}
lat, n_lines, finished, last_silent, spent_last_wait = [], 0, False, False, 0.0
ex_calls = cand_calls = 0

while not finished and n_lines < MAX_LINES and clock < 40 * 60:
    todo = [f"{e['eid']} {e['actionEn']}" for e in exp if e['eid'] not in done_eids]
    user = (f'[clock {fmt(int(clock * 1000))} of 40:00]\n\nSTILL TO DO (your own count):\n' + ('\n'.join(todo) or '(everything is done - give the hand-over if you have not, then finish)')
            + '\n\nCONVERSATION SO FAR:\n' + '\n'.join(convo[-120:]) + '\n\nWhat do you say next?')
    for attempt in range(3):
        try:
            msg = client.messages.create(model=MODEL, max_tokens=700, system=[{'type': 'text', 'text': SYSTEM + '\n\n' + NOTES, 'cache_control': {'type': 'ephemeral'}}],
                                         messages=[{'role': 'user', 'content': user}], tools=[SAY], tool_choice={'type': 'tool', 'name': 'say'})
            out = next(b.input for b in msg.content if b.type == 'tool_use')
            out = json.loads(out) if isinstance(out, str) else out
            break
        except Exception as e:
            out = None; err = e; time.sleep(3)
    cand_calls += 1
    if not out:
        print('candidate model failed:', err); break
    if (out.get('complaint') or '').strip():
        complaints.append((fmt(int(clock * 1000)), out['complaint'].strip(), convo[-1][:140]))
    bursts = [b for b in out.get('bursts', []) if (b.get('text') or '').strip()][:3]
    finished = bool(out.get('finished'))
    spent['thinking'] += 1.0; clock += 1.0
    for i, b in enumerate(bursts):
        text = b['text'].strip()
        speak = words(text) / 2.3
        pause = 2.8 if words(text) < 4 else 2.0
        if last_silent and not HELD:   # she kept talking while the examiner was (silently) working: that wait overlaps her own speech
            overlap = min(spent_last_wait, speak + pause)
            clock -= overlap; spent['waiting'] -= overlap
        clock += speak; spent['speaking'] += speak
        t_said = clock                                   # the moment she stopped speaking
        if not HELD:
            clock += pause                               # v98 page: the silence that ends an utterance is on her clock
        spent['pause'] += pause
        t = int((t_said if HELD else clock) * 1000)
        a = time.time()
        try:
            r = post('/api/examiner/turn', {'scenarioId': sid, 'track': track, 'elapsedMs': t, 'text': text, 'log': log, 'events': events, 'fired': fired})
        except Exception as e:
            print('examiner call failed:', e); finished = True; break
        dt = time.time() - a
        ex_calls += 1
        if r.get('channel') != 'engine':
            lat.append(dt)
        me = {'t': t, 'role': 'candidate', 'text': text, 'got': [e['name'] for e in r['events']], 'ch': r.get('channel')}
        if r.get('heard'):
            me['und'] = r['heard']
        if r.get('flags'):
            me['flags'] = r['flags']
        log.append(me); n_lines += 1
        ok = [x for x in b.get('does', []) if any(e['eid'] == x for e in exp)]
        tags[t] = ok; done_eids.update(ok)
        convo.append('YOU: ' + text)
        said = [(s['role'], s['text']) for s in r['say']] + [('examiner', l) for l in r['engineLines']]
        print(f'\n[{fmt(t)}] YOU: {text}' + (f"\n          (understood: {r['heard']})" if r.get('heard') else ''))
        for role, line in said:
            print(f'          {role.upper():9s} {line}'); log.append({'t': t, 'role': role, 'text': line}); convo.append(role.upper() + ': ' + line)
        if not said:
            print('          (silence)'); convo.append('(no reply)')
            if QUESTION.search(text):
                silent_q.append((fmt(t), text))
        if any(re.search(r'what (are|exactly are) you (assessing|checking|looking)', line, re.I) for _, line in said):
            clarify += 1
        print('          credited:', ', '.join(f"{e['name']}{e['eids'] or ''}" for e in r['events']) or 'NOTHING', f'  [{dt:.1f}s {r.get("channel")}]' + (f"  flags {r['flags']}" if r.get('flags') else ''), flush=True)
        events += r['events']; fired = r['fired']
        wait = 0.0 if HELD else dt                       # the page (v99) does not count the wait for the answer
        listen = sum((0.0 if HELD else 0.6) + words(line) / 2.7 for _, line in said)   # nor the wait for the voice to arrive
        clock += wait + listen; spent['waiting'] += dt; spent['listening'] += listen
        last_silent, spent_last_wait = (not said), wait
        if said and i < len(bursts) - 1 and QUESTION.search(text):
            finished = False
            break   # she asked something and got an answer: she reacts to it instead of carrying on with what she had in mind

# the PCR, written by the same candidate from what she was told
pcr = {}
try:
    msg = client.messages.create(model=MODEL, max_tokens=1500, system='You are the paramedic candidate. Write the patient care report you hand in after the call, from the conversation only '
                                 '(what you were told and what you did). Short field values in normal written English.',
                                 messages=[{'role': 'user', 'content': '\n'.join(convo)[-30000:]}], tools=[PCR_TOOL], tool_choice={'type': 'tool', 'name': 'pcr'})
    pcr = next(b.input for b in msg.content if b.type == 'tool_use')
    pcr = json.loads(pcr) if isinstance(pcr, str) else pcr
    cand_calls += 1
except Exception as e:
    print('PCR failed:', e)

end = min(int(clock * 1000) + 20000, 40 * 60000)
a = time.time()
fin = post('/api/examiner/finish', {'scenarioId': sid, 'track': track, 'endMs': end, 'log': log, 'events': events, 'pcr': pcr})
f = fin['form']
lat.sort()
print(f'\n{n_lines} lines, call length {fmt(int(clock * 1000))}, {ex_calls} examiner calls + {cand_calls} candidate calls; examiner latency median {lat[len(lat) // 2] if lat else 0:.1f}s p90 {lat[int(len(lat) * .9)] if lat else 0:.1f}s')
print('WHERE THE TIME WENT (min): ' + ', '.join(f'{k} {v / 60:.1f}' for k, v in spent.items()) + (' | pause and waiting are NOT on the clock (v99 page)' if HELD else ' | all of it is on the clock (v98 page)'))
print(f'\nSCORE {f["score"]}', 'PASS' if f['pass'] else 'FAIL', 'AUTOFAIL' if f['autofail'] else '', f'(graded in {time.time() - a:.0f}s)', '| finished by the candidate' if finished else '| NOT finished (ran out of lines or time)')
for row in f['rows']:
    print(f"  -{row['weight']:3d} {row['itemId']:24s} {row['errorEn'][:80]} | {row['evidence'].get('quote', '')[:100]} [{row['source']}]")
print('transport:', f.get('transport'), '| vitals sets:', [(fmt(s['start']), fmt(s['complete']) if s['complete'] is not None else None) for s in f.get('vitalsSets', [])])
print('audit:', fin.get('audit', {}).get('status'))
for n in fin.get('audit', {}).get('notes', []):
    print(f"  {n['kind']:9s} [{fmt(n['t'])}] {n['what'][:100]} | {n['quote'][:80]}")

by_action = {e['actionEn']: e for e in sheet['expected']}
said_for = {}
for l in log:
    if l['role'] == 'candidate':
        for eid in tags.get(l['t'], []):
            said_for.setdefault(eid, []).append(l)
print('\nFAIRNESS (deductions for actions the candidate tagged as done - read the lines before believing the tag):')
unfair = 0
for row in f['rows']:
    q = row['evidence'].get('quote', '')
    if row['source'] != 'engine-presence' or not q.startswith('not done / not verbalized: '):
        continue
    e = by_action.get(q[len('not done / not verbalized: '):])
    if e and e['eid'] in said_for:
        unfair += 1
        print(f"  UNFAIR? -{row['weight']} {e['eid']} {row['itemId']}: {e['actionEn'][:110]}")
        for l in said_for[e['eid']][:5]:
            print(f"      [{fmt(l['t'])}] {l['text'][:90]}  -> {', '.join(l.get('got') or []) or 'nothing'}")
never = [e for e in exp if e['eid'] not in said_for and e['itemId'] not in engine.PRESENCE_EXEMPT]
print(f"  {unfair} to review; the candidate never tagged {len(never)} actions: " + '; '.join(f"{e['eid']} {e['actionEn'][:40]}" for e in never[:12]))
print(f'\nQUESTIONS THAT GOT NO ANSWER ({len(silent_q)}):')
for t, x in silent_q:
    print(f'  [{t}] {x}')
print(f'"WHAT ARE YOU LOOKING FOR" asked {clarify} times')
print(f"\nTHE CANDIDATE'S COMPLAINTS ({len(complaints)}):")
for t, c, last in complaints:
    print(f'  [{t}] {c}   <- after: {last}')
if DUMP:
    json.dump({'log': log, 'events': events, 'fired': fired, 'fin': fin, 'sid': sid, 'track': track, 'end': end, 'tags': {str(k): v for k, v in tags.items()},
               'complaints': complaints, 'silent': silent_q, 'spent': spent, 'pcr': pcr, 'clock': clock, 'held': HELD},
              io.open(DUMP, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
