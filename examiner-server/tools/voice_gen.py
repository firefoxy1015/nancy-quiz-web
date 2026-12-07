# -*- coding: utf-8 -*-
"""Write a 'voice candidate' script for any station: a competent PCP/EMR student who does the whole call properly,
the way a phone's speech recognition hands the words over (second-language English, no punctuation, clinical words
misheard, thoughts cut in two). Every line is tagged with the checklist actions it is meant to do, so a run can tell
"deducted although the candidate did it" from "the candidate really left it out".

Usage: python examiner-server/tools/voice_gen.py <station> [pcp|emr]      (needs CCVIBE_API_KEY; one model call)
Writes examiner-server/tools/voice_scripts/<station>-<track>.json; run it with  e2e_voice.py gen:<station>[-<track>]
"""
import io, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import anthropic
import engine

sid = sys.argv[1]
track = sys.argv[2] if len(sys.argv) > 2 else 'pcp'
sheet = engine.load_sheet(sid)
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'voice_scripts')
os.makedirs(OUT, exist_ok=True)

SYSTEM = """You write test scripts for a spoken paramedic exam simulator (British Columbia, EMALB practical).

You are given one station's marking sheet. Write everything a COMPETENT candidate SAYS during the station, from the
first word to the hand-off, doing the whole call properly and in exam order, so that a fair examiner would deduct
nothing. The candidate talks to an examiner (who voices the patient, the partner and the findings) through a phone.

What you write is NOT what the candidate said - it is what the phone's speech recognition TYPED:
- lower case, no punctuation at all, no apostrophes ("dont", "im"), numbers mostly as digits
- one line = one short burst between pauses: 3 to 14 words. A longer thought is cut into two or three lines, sometimes mid-sentence
- the speaker is a native Chinese speaker: simple words, short sentences, grammar slips (missing articles, "he have", "is hurt where"), never polished textbook phrasing
- about one line in four has a clinical word misheard the way a recogniser really does it: phonetically close everyday words.
  Examples: c-spine -> "sea spine"; radial pulse -> "radio pulse"; auscultate -> "oscillate"; Entonox -> "and tonox"; ASA -> "essay";
  salbutamol -> "sal beauty mall"; ipratropium -> "april tropium"; epinephrine -> "epi nephron"; glucagon -> "glue gone"; naloxone -> "no lock zone";
  dextrose -> "dex trolls"; tourniquet -> "tournament" / "turn a kit"; pupils -> "people's"; trachea -> "track ya"; sats -> "sets"; BVM -> "b v m";
  nasal cannula -> "nasal can you la"; OPA -> "o p a"; GCS -> "g c s"; CPAP -> "see pap"; occlusive dressing -> "a close of dressing".
  Invent others in the same spirit for this station's own words. Do not mishear every drug name every time: real recognisers get it right about half the time.
- do NOT copy the sheet's wording. Say it the way a student would say it aloud.

Content rules:
- Do every action in the EXPECTED list that applies (scene, PPE, first look, LOC, c-spine decision, airway, breathing, circulation, rapid body survey, skin,
  oxygen decision, transport decision said aloud, the scenario's treatments, history questions one or two at a time, baseline vitals asked for one by one or as
  "full set of vitals", the functional enquiry system by system, the head-to-toe exam region by region, reassessment of ABC after every move, further sets of vitals,
  radio notification, hand-off report). Ask the patient or bystanders real questions. Ask the examiner for findings ("what do i see", "any bleeding").
- Drugs: give each indicated drug properly - check the cautions by asking, say the drug, dose and route as the sheet's dose line gives them, and respect every ordering rule in RULES.
  Say clearly when you are GIVING it now.
- Say the moves aloud when they happen ("we lift him to the stretcher now", "loading in the ambulance now") and reassess A B C right after each.
- Timing: `sec` is seconds from the start. Lines are 6 to 14 seconds apart. A priority (rtc) patient is packaged and loaded before minute 13; a stable patient before minute 25.
  The second set of vitals starts no later than 5 minutes after the first set is complete for a priority patient (12 minutes for a stable one); each set (BP, pulse, respirations at least) is asked within one minute.
  The whole call ends between minute 16 and minute 26.
- Radio notification: one line that opens it ("radio hospital" / "i call the hospital"), then 3 to 5 lines giving age and sex, chief complaint, what happened, vital sign NUMBERS, treatments given, findings, ETA.
- Hand-off: one line that opens it ("hand over" / "i give my report to the nurse"), then 5 to 8 lines: age and sex, chief complaint, history of the complaint, medical history,
  medications, allergies, first vitals with numbers, latest vitals with numbers, treatments, exam findings. Use the numbers in VITALS and the facts in REPORT FACTS.
- `does`: for every line, the eids from EXPECTED that this line is meant to do (empty for questions that belong to no listed action, report lines, and filler).
  Every eid in EXPECTED must appear in at least one line's `does`.
- HARD LIMIT: 75 to 110 lines in all. Where a person would say two short things in one breath, put them on one line.

Also write the PCR the candidate would hand in afterwards (short field values in normal written English, consistent with what was said)."""

TOOL = {
    'name': 'voice_script',
    'description': 'The candidate lines as typed by speech recognition, and the PCR.',
    'input_schema': {
        'type': 'object',
        'properties': {
            'lines': {'type': 'array', 'items': {'type': 'object', 'properties': {
                'sec': {'type': 'integer'}, 'text': {'type': 'string'}, 'does': {'type': 'array', 'items': {'type': 'string'}}},
                'required': ['sec', 'text', 'does']}},
            'pcr': {'type': 'object', 'properties': {k: {'type': 'string'} for k in ('cc', 'hxcc', 'pmhx', 'meds', 'allergies', 'vitals', 'treatments', 'findings', 'narrative')},
                    'required': ['cc', 'hxcc', 'pmhx', 'meds', 'allergies', 'vitals', 'treatments', 'findings', 'narrative']},
        },
        'required': ['lines', 'pcr'],
    },
}

exp = [{'eid': e['eid'], 'phase': e.get('phase'), 'item': e['itemId'], 'action': e['actionEn']} for e in engine.applicable_expected(sheet, track)]
drugs = [{k: d.get(k) for k in ('key', 'namesEn', 'doseEn', 'licence', 'cautionsEn')} for d in sheet.get('drugs', []) if d.get('licence', 'both') in ('both', track)]
rules = [{'id': r['id'], 'check': r.get('check'), 'penalty': r['deduct']['errorEn']} | {k: v for k, v in r.items() if k not in ('id', 'check', 'deduct', 'licence')}
         for r in sheet.get('protocolRules', []) if r.get('licence', 'both') in ('both', track)]
user = ('STATION: ' + sheet['titleEn'] + '\nLICENCE LEVEL: ' + track.upper() + '\nPRIORITY: ' + sheet['priority']
        + '\nDISPATCH: ' + sheet['dispatchEn'] + '\nARRIVAL: ' + sheet.get('arrivalEn', '') + '\nFIRST LOOK: ' + sheet.get('firstLookEn', '')
        + '\nPATIENT: ' + json.dumps(sheet['patient'], ensure_ascii=False)
        + '\n\nEXPECTED:\n' + json.dumps(exp, ensure_ascii=False)
        + '\n\nDRUGS:\n' + json.dumps(drugs, ensure_ascii=False)
        + '\n\nMAJOR MOVES: ' + json.dumps(sheet.get('majorMoves', []))
        + '\n\nRULES (each is a deduction if broken):\n' + json.dumps(rules, ensure_ascii=False)
        + '\n\nPAIN MANAGEMENT: ' + json.dumps(sheet.get('painManagement', {}), ensure_ascii=False)
        + '\n\nSPECIAL EVENTS (things that must NOT happen, or scenario turns):\n' + json.dumps(sheet.get('specialEvents', []), ensure_ascii=False)
        + '\n\nVITALS (what the examiner will answer):\n' + json.dumps(sheet.get('vitalsSets', []), ensure_ascii=False)
        + '\n\nREPORT FACTS:\n' + json.dumps({k: sheet.get(k) for k in ('notificationFacts', 'handoffFacts', 'pcrFacts')}, ensure_ascii=False)
        + '\n\nTRACK NOTE: ' + (sheet.get('trackNotes') or {}).get(track + 'En', ''))

client = anthropic.Anthropic(api_key=os.environ['CCVIBE_API_KEY'], base_url=os.environ.get('CCVIBE_BASE_URL', 'https://cc-vibe.com'), max_retries=1, timeout=600.0)
with client.messages.stream(model=os.environ.get('VOICE_GEN_MODEL', 'claude-opus-5-5'), max_tokens=12000, system=SYSTEM,
                            messages=[{'role': 'user', 'content': user}], tools=[TOOL], tool_choice={'type': 'tool', 'name': 'voice_script'}) as st:
    msg = st.get_final_message()
out = next(b.input for b in msg.content if b.type == 'tool_use')
if isinstance(out, str):
    out = json.loads(out)
eids = {e['eid'] for e in exp}
tagged = {x for l in out['lines'] for x in l['does']}
out['lines'] = sorted(out['lines'], key=lambda l: l['sec'])
out.update({'sid': sid, 'track': track, 'untagged': sorted(eids - tagged)})
fp = os.path.join(OUT, f'{sid}-{track}.json')
json.dump(out, io.open(fp, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
print(f"{sid}-{track}: {len(out['lines'])} lines, ends {out['lines'][-1]['sec'] // 60} min, {len(eids - tagged)} expected actions not tagged {sorted(eids - tagged)}; stop={msg.stop_reason}; out_tokens={msg.usage.output_tokens}")
