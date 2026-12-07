# -*- coding: utf-8 -*-
"""Drive a 'real voice user' through the examiner API: short fragments, natural phrasing,
speech-recognition mistakes. Prints every exchange with what was credited, then the form and the audit notes.

Usage: python examiner-server/tools/e2e_voice.py <script> [base_url] [--pace seconds] [--dump file.json]
  md-02-voice   light accent; skips the functional enquiry, the back / arm exam, priming and the PCR (must lose those points and nothing else)
  md-02-heavy   heavy accent, every clinical word misheard, the whole call done properly   (must PASS; only its 9-minute vitals gap and the missing PCR cost points)
  tr-08-heavy   trauma, non-RTC: three-drug analgesia before the traction splint            (must PASS: the drug order is what the rules judge)
  md-02-we      md-02-heavy with the drugs given as "we give ..." and the second spray named only as a spray   (must score what md-02-heavy scores)
  gen:<station> a script written by tools/voice_gen.py (tools/voice_scripts/<station>-pcp.json): the whole call done properly in very short
                bursts, every line tagged with the checklist actions it does - the run ends with a FAIRNESS list of deductions for things it DID do
                (a tag is the generator's opinion: read an UNFAIR line before believing it)
Run these before and after any change to the prompts, the engine's detectors or the finish pass.
--pace 3 keeps a human rhythm. --merge 3 (gen: scripts) sends up to three bursts said within 8 s as one line, the way the page does
when she keeps talking while the examiner is thinking. Spends real model calls: one per line that is not a plain vitals request, plus
three or four at the end. Start the local server with the MAIN key only and EXAMINER_DAILY_CAP=3000.
"""
import io, json, sys, time, urllib.request
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
name = sys.argv[1]
BASE = next((a for a in sys.argv[2:] if a.startswith('http')), 'http://127.0.0.1:8787')
dump = sys.argv[sys.argv.index('--dump') + 1] if '--dump' in sys.argv else None
PACE = float(sys.argv[sys.argv.index('--pace') + 1]) if '--pace' in sys.argv else 0   # seconds between turns: a human pace
MERGE = int(sys.argv[sys.argv.index('--merge') + 1]) if '--merge' in sys.argv else 1   # gen: scripts only - send N bursts as one line, the way the page does when she keeps talking while the examiner thinks


def post(path, body):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode(), headers={'content-type': 'application/json', 'X-Device': 'voice-run'}, method='POST')
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.loads(r.read())


# (seconds, text). Text is what Chrome's speech recognition typically hands over for an accented
# speaker who pauses to think: no punctuation, lower case, medical words misheard, sentences cut in two.
S = {}
S['md-02-voice'] = ('md-02', 'pcp', [
    (8, "okay so um scene safe"),
    (14, "i put on my gloves and my glasses"),
    (22, "how many patient do i have"),
    (30, "do i need any additional resources"),
    (38, "what do i see when i walk in"),
    (50, "hello sir my name is judy i am a paramedic what is your name"),
    (60, "what happened today why you call us"),
    (72, "he is alert so he is a on the avpu"),
    (80, "no sea spine because is medical"),
    (88, "air way is open and clear he is talking to me"),
    (98, "i check his breathing rate rhythm and quality"),
    (110, "i check his radio pulse"),
    (120, "is it strong and regular"),
    (130, "what is his skin"),
    (140, "i do a rapid body survey"),
    (150, "anything i find"),
    (160, "partner please put him on oxygen"),
    (170, "actually wait what is his oxygen saturation"),
    (182, "okay so no oxygen because is above 94"),
    (192, "this patient is unstable load and go"),
    (200, "partner can you get the stretcher ready and the stair chair"),
    (212, "sir when did the pain start"),
    (220, "what were you doing"),
    (228, "what does it feel like"),
    (236, "does the pain go anywhere"),
    (244, "how bad is the pain from 0 to 10"),
    (252, "does anything make it better or worse"),
    (262, "do you have any allergies"),
    (270, "what medication do you take"),
    (278, "did you take any viagra or cialis in the last two days"),
    (288, "do you have any medical history"),
    (296, "when did you last eat"),
    (306, "now i take the vitals blood pressure"),
    (316, "pulse"),
    (322, "respiration"),
    (330, "gcs"),
    (338, "pupils"),
    (346, "temperature and blood sugar"),
    (358, "okay i want to give asa do you have any allergy to aspirin"),
    (368, "any bleeding or ulcer"),
    (376, "i give a s a 160 milligram chew it"),
    (390, "now nitro his blood pressure is over 110 and heart rate is between 50 and 150 and no viagra"),
    (402, "i give nitro glistening 0.4 milligram under the tongue one spray"),
    (420, "partner let's put him on the stair chair and carry him down"),
    (450, "now he is on the stretcher"),
    (460, "i reassess abc"),
    (475, "load him in the ambulance"),
    (490, "recheck the blood pressure"),
    (505, "how is your pain now"),
    (600, "second nitro 0.4 milligram sublingual"),
    (625, "i start an iv normal saline tko"),
    (650, "i call the hospital this is ambulance 12 we are coming with 62 year old male chest pain"),
    (665, "blood pressure 148 over 92 pulse 96 we gave asa and two nitro eta 10 minutes"),
    (690, "second set of vitals blood pressure pulse respiration and spo2"),
    (730, "now i do the head to toe exam"),
    (740, "i check the neck for jvd and trachea"),
    (750, "i listen to the lungs"),
    (760, "i palpate the chest and the abdomen"),
    (770, "check the legs for swelling"),
    (810, "we arrive at the hospital i give my report this is 62 year old male chest pain started at 6 15 in the morning"),
    (830, "pressure in the chest goes to left arm and jaw 8 out of 10 history of high blood pressure he takes amlodipine no allergies"),
    (850, "first vitals 148 over 92 pulse 96 resps 22 now 122 over 78 we gave asa 160 and nitro two times"),
])

# the same candidate, heavier accent: more of the clinical words come through wrong, and the thoughts are chopped smaller
S['md-02-heavy'] = ('md-02', 'pcp', [
    (6, "seen is safe"),
    (12, "globes on"),
    (20, "one patient only"),
    (28, "what i can see"),
    (40, "hi sir i am paramedic what is wrong today"),
    (52, "he is a lot and talking"),
    (60, "no need see spine is medical call"),
    (68, "ear way is clear"),
    (76, "breathing"),
    (82, "rate and quality"),
    (92, "radio pause"),
    (100, "is regular or not"),
    (110, "skin color"),
    (120, "rapid buddy survey"),
    (132, "oh two sat"),
    (142, "no need oxygen"),
    (150, "keep him sitting don't let him walk"),
    (160, "he is our tc"),
    (166, "r t c load and go"),
    (176, "partner bring stare chair"),
    (190, "when the pain start sir"),
    (198, "what make it better or worse"),
    (206, "how you describe the pain"),
    (214, "is the pain moving to other place"),
    (222, "pain score zero to ten"),
    (230, "you have this before"),
    (240, "any allergy"),
    (246, "what medicine you take everyday"),
    (254, "you take via gra or see alice"),
    (262, "past medical history"),
    (270, "last meal"),
    (280, "baseline vital"),
    (286, "b p"),
    (292, "pulse rate rhythm strength"),
    (300, "rest rate"),
    (306, "g c s"),
    (312, "people's"),
    (318, "skin"),
    (328, "now essay"),
    (334, "you allergic to aspirin"),
    (340, "you have stomach bleeding"),
    (346, "chew this essay 160 milligram"),
    (360, "now nitro"),
    (366, "pressure is more than 110"),
    (372, "i prime the spray"),
    (378, "one spray night row under tongue 0.4 milligram"),
    (395, "put him on stare chair go down"),
    (425, "on the stretcher now"),
    (432, "check a b c again"),
    (445, "in the ambulance now"),
    (452, "a b c again"),
    (470, "b p again"),
    (480, "pain now how much"),
    (570, "b p before second nitro"),
    (580, "second spray night row 0.4"),
    (600, "i v normal sailing t k o"),
    (620, "radio hospital"),
    (626, "62 year old man chest pain from 6 15"),
    (634, "pain go to left arm and jaw"),
    (642, "b p 148 over 92 pulse 96 resps 22"),
    (650, "we give essay and two nitro"),
    (656, "no j v d chest clear e t a ten minute"),
    (680, "any dizzy or faint"),
    (688, "any cough or short of breath"),
    (696, "any nausea vomiting"),
    (704, "any problem pee"),
    (712, "any rash"),
    (720, "you have diabetes"),
    (728, "any problem with eye or ear"),
    (736, "how is your health recently any fever"),
    (744, "any pain in muscle or joint"),
    (752, "heart beating fast or leg swelling"),
    (765, "head and neck j v d and track ya"),
    (775, "oscillate the chest six place"),
    (785, "pal pate chest"),
    (793, "belly four quadrant"),
    (801, "back"),
    (806, "any pain or deformity"),
    (814, "legs swelling and pulse"),
    (822, "arms both radio pulse same"),
    (840, "vital again b p pulse rest rate"),
    (870, "hand over"),
    (876, "62 year old man chest pain woke him 6 15 heavy pressure go to left jaw and arm 8 out of 10"),
    (888, "history high blood pressure high cholesterol"),
    (896, "medicine amlodipine and rosuvastatin no allergy"),
    (904, "first b p 148 over 92 pulse 96 now 122 over 78 pulse 88"),
    (912, "we give essay 160 and nitro two time i v saline"),
    (920, "no j v d chest clear pain not reproducible"),
])


# trauma, non-RTC: isolated femur fracture, three-drug analgesia before the traction splint (the order is what the rules judge)
S['tr-08-heavy'] = ('tr-08', 'pcp', [
    (6, "seen is safe no hazard"),
    (12, "globes and glasses on"),
    (18, "one patient mechanism is direct hit to the thigh"),
    (26, "what i can see"),
    (36, "hi i am paramedic what happen to you"),
    (46, "he is a lot a v p u is a"),
    (54, "did you hit your head or you have neck pain"),
    (62, "any numb or tingling in arms or legs"),
    (70, "he is a lot no neck pain no numbness no alcohol so no need see spine"),
    (80, "ear way is clear he is talking"),
    (88, "breathing rate and quality"),
    (98, "radio pause rate rhythm strength"),
    (108, "rapid buddy survey i expose the thigh and hold the leg"),
    (120, "check foot pulse sensation and movement"),
    (130, "skin color and temperature"),
    (138, "oh two sat"),
    (146, "no need oxygen sat is 98"),
    (154, "keep him lying flat leg straight i support the leg"),
    (164, "he is stable non r t c"),
    (172, "partner bring the stretcher to here"),
    (180, "coach please clear the way for us"),
    (192, "where is your pain"),
    (200, "what make the pain worse"),
    (208, "how you describe the pain"),
    (216, "pain go to other place"),
    (224, "pain score zero to ten"),
    (232, "is the pain all the time"),
    (242, "any allergy to advil or tylenol"),
    (250, "what medicine you take any blood thinner"),
    (258, "you take tylenol or advil today"),
    (266, "any medical history liver problem stomach ulcer or bleeding problem"),
    (276, "last meal"),
    (286, "baseline vital b p"),
    (292, "pulse rate rhythm strength"),
    (300, "rest rate and depth"),
    (308, "g c s"),
    (314, "people's"),
    (320, "skin"),
    (326, "oh two sat"),
    (340, "now pain management"),
    (346, "you have asthma or lung problem"),
    (354, "any chest injury or you go diving recently"),
    (364, "i give tylenol 1000 milligram by mouth"),
    (374, "i give advil 400 milligram by mouth"),
    (384, "i turn the and tonox cylinder upside down three times"),
    (394, "you hold the mask yourself and breathe the and tonox"),
    (430, "pain now how much"),
    (445, "check foot pulse sensation movement before the splint"),
    (458, "i put traction splint ten percent of body weight maximum 15 pound"),
    (480, "check foot pulse sensation movement after the splint"),
    (492, "cold pack on the thigh ten minute on five minute off"),
    (520, "we lift him to the stretcher"),
    (530, "check a b c again and the traction and foot pulse"),
    (560, "in the ambulance now"),
    (568, "a b c again and traction and foot pulse again"),
    (590, "pain score now"),
    (610, "second set vital b p pulse rest rate"),
    (640, "radio hospital"),
    (646, "19 year old man tackled in soccer right thigh broken"),
    (654, "pain 9 out of 10 now better with gas"),
    (662, "b p pulse and breathing are normal foot pulse is good"),
    (670, "we give tylenol 1000 advil 400 and and tonox and traction splint e t a 18 minute"),
    (700, "how is your health recently"),
    (708, "any dizzy or headache"),
    (716, "any chest pain or heart problem"),
    (724, "any belly pain or problem pee"),
    (732, "any wound or rash on the skin"),
    (740, "any other pain in bone or joint"),
    (748, "you have diabetes"),
    (756, "any problem eye ear or throat"),
    (770, "head and neck any pain or deformity"),
    (780, "oscillate the chest six place"),
    (790, "belly four quadrant"),
    (800, "back any pain"),
    (810, "hips and pelvis and both legs compare foot pulse sensation movement"),
    (822, "arms pulse sensation movement"),
    (850, "hand over"),
    (856, "19 year old man tackled in soccer direct hit right thigh closed femur fracture"),
    (866, "pain 9 out of 10 at first now lower no head or neck injury"),
    (876, "no medical history no medicine no allergy"),
    (884, "first vital and second vital normal foot pulse sensation movement good before and after splint"),
    (894, "we give tylenol 1000 advil 400 and and tonox traction splint and cold pack"),
])


# the same call, the drugs given the way many candidates say it: "we give ...", and the second spray without the drug's name
S['md-02-we'] = ('md-02', 'pcp', [(t, {346: "ok we give essay 160 milligram chew it now", 378: "we give one spray night row under the tongue now",
                                        580: "second spray under the tongue now"}.get(t, x)) for t, x in S['md-02-heavy'][2]])
PCR, DOES = {}, {}
if name.startswith('gen:'):   # a script written by tools/voice_gen.py: every line says which checklist actions it is meant to do
    import os
    g = name[4:] if name[4:].rsplit('-', 1)[-1] in ('pcp', 'emr') else name[4:] + '-pcp'
    d = json.load(io.open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'voice_scripts', g + '.json'), encoding='utf-8'))
    lines = d['lines']
    if MERGE > 1:   # bursts less than 8 s apart go out together, joined the way the page joins them
        merged = []
        for l in lines:
            if merged and merged[-1]['n'] < MERGE and l['sec'] - merged[-1]['sec'] < 8:
                m = merged[-1]
                m.update(sec=l['sec'], text=m['text'] + '. ' + l['text'], does=m['does'] + [x for x in l['does'] if x not in m['does']], n=m['n'] + 1)
            else:
                merged.append(dict(l, n=1))
        lines = merged
    sid, track, script, PCR = d['sid'], d['track'], [(l['sec'], l['text']) for l in lines], d.get('pcr') or {}
    DOES = {l['sec'] * 1000: l['does'] for l in lines}
else:
    sid, track, script = S[name]
start = post('/api/examiner/start', {'scenarioId': sid, 'track': track})
print('BRIEF:', start['scenario']['titleEn'])
print('DISPATCH:', start['brief']['dispatchEn'])
log, events, fired = [{'t': 0, 'role': 'examiner', 'text': 'Okay. You may begin.'}], [], []
lat = []
for sec, text in script:
    t = sec * 1000
    a = time.time()
    r = post('/api/examiner/turn', {'scenarioId': sid, 'track': track, 'elapsedMs': t, 'text': text, 'log': log, 'events': events, 'fired': fired})
    dt = time.time() - a
    if r.get('channel') != 'engine':
        lat.append(dt)
    me = {'t': t, 'role': 'candidate', 'text': text, 'got': [e['name'] for e in r['events']], 'ch': r.get('channel')}
    if r.get('heard'):
        me['und'] = r['heard']
    log.append(me)
    print(f'\n[{sec // 60:02d}:{sec % 60:02d}] YOU: {text}' + (f"\n          (understood: {r['heard']})" if r.get('heard') else ''))
    for s in r['say']:
        print(f'          {s["role"].upper():9s} {s["text"]}'); log.append({'t': t, 'role': s['role'], 'text': s['text']})
    for l in r['engineLines']:
        print(f'          ENGINE    {l}'); log.append({'t': t, 'role': 'examiner', 'text': l})
    if not r['say'] and not r['engineLines']:
        print('          (silence)')
    print('          credited:', ', '.join(f"{e['name']}{e['eids'] or ''}" for e in r['events']) or 'NOTHING', f'  [{dt:.1f}s {r.get("channel")}]', flush=True)
    if r.get('flags'):
        print('          flags:', r['flags'])
    events += r['events']; fired = r['fired']
    if PACE and r.get('channel') != 'engine':
        time.sleep(max(0, PACE - dt))
lat.sort()
print(f'\n{len(script)} lines, {len(lat)} model calls, latency median {lat[len(lat) // 2]:.1f}s, p90 {lat[int(len(lat) * .9)]:.1f}s, max {lat[-1]:.1f}s')
end = script[-1][0] * 1000 + 30000
a = time.time()
fin = post('/api/examiner/finish', {'scenarioId': sid, 'track': track, 'endMs': end, 'log': log, 'events': events, 'pcr': PCR})
f = fin['form']
print(f'\nSCORE {f["score"]}', 'PASS' if f['pass'] else 'FAIL', 'AUTOFAIL' if f['autofail'] else '', f'(graded in {time.time() - a:.0f}s)')
for row in f['rows']:
    print(f"  -{row['weight']:3d} {row['itemId']:24s} {row['errorEn'][:80]} | {row['evidence'].get('quote', '')[:90]} [{row['source']}]")
print('closing:', json.dumps(fin['closing'])[:600])
print('audit:', fin.get('audit', {}).get('status'))
for n in fin.get('audit', {}).get('notes', []):
    print(f"  {n['kind']:9s} [{n['t'] // 60000:02d}:{n['t'] // 1000 % 60:02d}] {n['what'][:90]} | {n['quote'][:80]}")
if DOES:   # fairness: a deduction for an action the script DID do is the examiner's mistake, not the candidate's
    import os
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import engine
    sheet = engine.load_sheet(sid)
    by_action = {e['actionEn']: e for e in sheet['expected']}
    said = {}
    for l in log:
        if l['role'] == 'candidate':
            for eid in DOES.get(l['t'], []):
                said.setdefault(eid, []).append(l)
    unfair = 0
    print()
    print('FAIRNESS (deductions for actions the script did say):')
    for row in f['rows']:
        q = row['evidence'].get('quote', '')
        if row['source'] != 'engine-presence' or not q.startswith('not done / not verbalized: '):
            continue
        e = by_action.get(q[len('not done / not verbalized: '):])
        if e and e['eid'] in said:
            unfair += 1
            print(f"  UNFAIR -{row['weight']} {e['eid']} {row['itemId']}: {e['actionEn'][:110]}")
            for l in said[e['eid']][:6]:
                print(f"      [{l['t'] // 60000:02d}:{l['t'] // 1000 % 60:02d}] {l['text'][:80]}  -> {', '.join(l.get('got') or []) or 'nothing'}")
    blank = [l for l in log if l['role'] == 'candidate' and DOES.get(l['t']) and not l.get('got')]
    print(f"  {unfair} unfair presence deductions; {len(blank)} of {sum(1 for t in DOES if DOES[t])} action lines were credited nothing when said (the audit may have caught them later)")
    print('OTHER DEDUCTIONS TO REVIEW:')
    for row in f['rows']:
        if row['source'] != 'engine-presence':
            print(f"  -{row['weight']:3d} {row['itemId']:24s} {row['errorEn'][:90]} | {row['evidence'].get('quote', '')[:110]} [{row['source']}]")
if dump:
    json.dump({'log': log, 'events': events, 'fired': fired, 'fin': fin, 'sid': sid, 'track': track, 'end': end}, io.open(dump, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
