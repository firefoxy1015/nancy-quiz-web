# -*- coding: utf-8 -*-
"""Golden tests for the deterministic engine (no model, no sheets on disk)."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import engine

M = 60000


def sheet(priority='rtc', pain=False):
    exp = [
        ('loc-avpu', 15), ('delicate-spine', 100), ('airway', 100), ('breathing', 100), ('circulation', 100),
        ('rapid-body-survey', 100), ('oxygen', 15), ('transport', 25), ('chief-complaint', 15), ('history-of-cc', 15),
        ('blood-pressure', 15), ('pulse', 15), ('respirations', 15), ('gcs', 5), ('ongoing-abc-i', 15),
        ('notification', 5), ('hand-off-report', 5), ('documentation', 5), ('fe-cns', 5),
    ]
    return {'id': 'test', 'titleEn': 'T', 'type': 'trauma', 'priority': priority,
            'expected': [{'eid': 'E%02d' % (i + 1), 'itemId': k, 'weight': w, 'licence': 'pcp' if k.startswith('fe-') else 'both', 'actionEn': k}
                         for i, (k, w) in enumerate(exp)],
            'vitalsSets': [{'set': 1, 'unlock': {'always': True}}], 'majorMoves': ['lift-to-cot', 'load'],
            'drugs': [{'key': 'entonox'}, {'key': 'acetaminophen'}, {'key': 'ibuprofen'}],
            'protocolRules': [
                {'id': 'spine-first', 'check': 'ordered', 'first': 'delicate-spine', 'then': 'move:lift-to-cot',
                 'deduct': {'itemId': 'delicate-spine', 'weight': 100, 'errorEn': 'Fails to initiate C-spine control at any time when indicated'}}],
            'painManagement': {'applies': pain, 'indicatedForPcp': True, 'realignmentEvent': 'skill-fracture-mgmt'}}


def ev(t, name, eids=(), comps=()):
    return {'t': int(t * M), 'name': name, 'eids': list(eids), 'quote': name, 'components': list(comps)}


def perfect(priority='rtc'):
    s = sheet(priority)
    b = {e['itemId']: e['eid'] for e in s['expected']}
    e = [ev(0.5, 'loc-avpu', [b['loc-avpu']]), ev(0.6, 'delicate-spine', [b['delicate-spine']]), ev(0.8, 'airway', [b['airway']]),
         ev(1.0, 'breathing', [b['breathing']]), ev(1.2, 'circulation', [b['circulation']]), ev(2.0, 'rapid-body-survey', [b['rapid-body-survey']]),
         ev(2.5, 'oxygen', [b['oxygen']]), ev(3.0, 'transport:' + priority, [b['transport']]),
         ev(4.0, 'chief-complaint', [b['chief-complaint']]), ev(5.0, 'history-of-cc', [b['history-of-cc']]),
         ev(6.0, 'blood-pressure', [b['blood-pressure']]), ev(6.5, 'pulse', [b['pulse']], ['rate', 'rhythm', 'strength']),
         ev(7.0, 'respirations', [b['respirations']], ['rate', 'depth']), ev(7.2, 'gcs', [b['gcs']]),
         ev(10.0, 'move:lift-to-cot'), ev(10.5, 'ongoing-abc-i', [b['ongoing-abc-i']]), ev(12.0, 'move:load'), ev(12.3, 'ongoing-abc-i'),
         ev(13.0, 'blood-pressure'), ev(13.2, 'pulse', [], ['rate', 'rhythm', 'strength']), ev(13.4, 'respirations', [], ['rate', 'depth']),
         ev(14.0, 'notification', [b['notification']]), ev(20.0, 'hand-off-report', [b['hand-off-report']]), ev(20.0, 'fe-cns', [b['fe-cns']])]
    closing = {'notification': {'given': True, 'missing': []}, 'handoff': {'given': True, 'missing': []},
               'pcr': {'submitted': True, 'missingFields': [], 'mismatches': []}}
    return s, e, closing


def test_perfect_run_scores_100():
    s, e, c = perfect()
    r = engine.score(s, 'pcp', e, 22 * M, closing=c)
    assert r['score'] == 100 and r['pass'] and not r['autofail'], r['rows']


def test_emr_ignores_pcp_items():
    s, e, c = perfect()
    e = [x for x in e if x['name'] != 'fe-cns']
    r = engine.score(s, 'emr', e, 22 * M, closing=c)
    assert r['score'] == 100, r['rows']


def test_missing_cspine_is_autofail():
    s, e, c = perfect()
    e = [x for x in e if x['name'] != 'delicate-spine']
    r = engine.score(s, 'pcp', e, 22 * M, closing=c)
    assert r['autofail'] and not r['pass'] and r['score'] == 0
    assert any(x['itemId'] == 'delicate-spine' and x['weight'] == 100 for x in r['rows'])


def test_slow_vitals_set_and_major_gap():
    s, e, c = perfect()
    e = [x for x in e if x['name'] not in ('blood-pressure', 'pulse', 'respirations')]
    e += [ev(6.0, 'blood-pressure'), ev(8.0, 'pulse', [], ['rate']), ev(9.5, 'respirations', [], ['rate'])]   # 3.5-minute set
    e += [ev(22.0, 'blood-pressure'), ev(22.2, 'pulse'), ev(22.4, 'respirations')]                             # 12.5-minute gap: major for a priority patient
    r = engine.score(s, 'pcp', e, 25 * M, closing=c)
    ocm = [x for x in r['rows'] if x['itemId'] == 'overall-call-management']
    assert len(ocm) == 1 and ocm[0]['weight'] == 15, r['rows']


def test_rtc_packaged_late_and_wrong_category():
    s, e, c = perfect('rtc')
    e = [x for x in e if not x['name'].startswith('move:') and not x['name'].startswith('transport:')]
    e += [ev(3.0, 'transport:non-rtc'), ev(18.0, 'move:lift-to-cot'), ev(18.2, 'ongoing-abc-i'), ev(19.0, 'move:load'), ev(19.1, 'ongoing-abc-i')]
    r = engine.score(s, 'pcp', e, 25 * M, closing=c)
    tr = [x for x in r['rows'] if x['itemId'] == 'transport']
    assert len(tr) == 1 and tr[0]['weight'] == 25


def test_move_without_reassessment():
    s, e, c = perfect()
    e = [x for x in e if x['name'] != 'ongoing-abc-i']
    r = engine.score(s, 'pcp', e, 22 * M, closing=c)
    row = next(x for x in r['rows'] if x['itemId'] == 'ongoing-abc-i')
    assert row['weight'] == 15 and 'move' in row['errorEn']


def test_pain_management_appendix_a():
    s, e, c = perfect()
    s['painManagement']['applies'] = True
    e += [ev(8.0, 'drug:acetaminophen'), ev(8.1, 'drug:ibuprofen'), ev(9.0, 'skill-fracture-mgmt'), ev(9.5, 'drug:entonox')]
    r = engine.score(s, 'pcp', e, 22 * M, closing=c)
    assert r['autofail'] and any(x['itemId'] == 'pain-management' and x['weight'] == 100 for x in r['rows'])
    e2 = [x for x in e if not x['name'].startswith('drug:')] + [ev(8.5, 'drug:entonox')]
    r2 = engine.score(s, 'emr', e2, 22 * M, closing=c)   # orals are within EMR licence too (guidelines p.58/68)
    assert [x['weight'] for x in r2['rows'] if x['itemId'] == 'pain-management'] == [10], r2['rows']
    s['painManagement']['oralsIndicated'] = []          # e.g. NPO / contraindicated: Entonox alone is complete
    r3 = engine.score(s, 'emr', e2, 22 * M, closing=c)
    assert not any(x['itemId'] == 'pain-management' for x in r3['rows']), r3['rows']


def test_closing_deductions():
    s, e, c = perfect()
    c = {'notification': {'given': False}, 'handoff': {'given': True, 'missing': ['allergies']},
         'pcr': {'submitted': True, 'missingFields': ['meds', 'allergies', 'vitals'], 'mismatches': []}}
    r = engine.score(s, 'pcp', e, 22 * M, closing=c)
    w = {x['itemId']: x['weight'] for x in r['rows']}
    assert w['notification'] == 5 and w['hand-off-report'] == 3 and 'documentation' not in w   # the PCR is never scored


def test_pcr_is_optional_and_never_scored():
    s, e, c = perfect()
    for pcr in ({'submitted': False, 'missingFields': [], 'mismatches': []},
                {'submitted': True, 'missingFields': ['meds', 'allergies', 'vitals', 'cc'], 'mismatches': ['meds: PCR says metoprolol vs patient said ramipril only']}):
        c['pcr'] = pcr
        r = engine.score(s, 'pcp', e, 22 * M, closing=c)
        assert r['score'] == 100 and not [x for x in r['rows'] if x['itemId'] == 'documentation'], r['rows']


def test_quality_pick_only_official_strings():
    s, e, c = perfect()
    q = [{'itemId': 'pulse', 'weight': 3, 'errorEn': 'Consistently fails to verbalize strength and/or rhythm two or more times', 'quote': 'pulse 92', 't': 6 * M},
         {'itemId': 'pulse', 'weight': 3, 'errorEn': 'made up', 'quote': '', 't': 0}]
    r = engine.score(s, 'pcp', e, 22 * M, closing=c, quality=q)
    rows = [x for x in r['rows'] if x['itemId'] == 'pulse']
    assert len(rows) == 1 and rows[0]['weight'] == 3 and rows[0]['source'] == 'examiner-judgement'
    assert r['score'] == 97


def test_vitals_reply_rate_only():
    v = {'set': 1, 'bp': '128/82', 'pulse': {'rate': 92, 'rhythm': 'regular', 'strength': 'strong'},
         'resp': {'rate': 18, 'depth': 'normal', 'character': 'regular'}, 'gcs': {'total': 15, 'e': 4, 'v': 5, 'm': 6},
         'skin': 'pink', 'pupils': 'PERL', 'spo2': '97% RA'}
    assert engine.format_vital(v, 'pulse', ['rate']) == 'Pulse is 92.'                       # rate only
    assert engine.format_vital(v, 'pulse', ['rate', 'rhythm', 'strength']) == 'Pulse is 92, regular and strong.'
    assert engine.format_vital(v, 'respirations', ['rate']) == 'Resps are 18.'
    assert engine.format_vital(v, 'blood-pressure', []) == "BP's 128 over 82."
    assert 'Eyes 4, verbal 5, motor 6' in engine.format_vital(v, 'gcs', [])


def test_merge_events_dedupes_relisted_actions():
    log = [{'t': 30000, 'text': 'Gloves on. Scene is safe, one patient.'}, {'t': 90000, 'text': 'Checking his radial pulse for rate, strength and regularity.'},
           {'t': 150000, 'text': 'Blood pressure on the left arm.'}]
    existing = [{'t': 30000, 'name': 'scene-ppe', 'eids': ['E04'], 'quote': 'Gloves on', 'components': []},
                {'t': 90000, 'name': 'circulation', 'eids': ['E11'], 'quote': 'radial pulse', 'components': ['rate']}]
    new = [{'t': 150000, 'name': 'scene-ppe', 'eids': ['E04'], 'quote': 'Gloves on. Scene is safe', 'components': []},
           {'t': 150000, 'name': 'circulation', 'eids': ['E11'], 'quote': 'radial pulse for rate', 'components': []},
           {'t': 150000, 'name': 'blood-pressure', 'eids': ['E28'], 'quote': 'Blood pressure on the left arm', 'components': []},
           {'t': 150000, 'name': 'visual-assessment', 'eids': ['E05'], 'quote': 'Scene is safe, one patient', 'components': []}]
    out, fresh = engine.merge_events(existing, new, log, 150000)
    names = [(e['name'], e['t']) for e in out]
    assert ('blood-pressure', 150000) in names and ('visual-assessment', 30000) in names   # late catch keeps the real time
    assert not any(n in ('scene-ppe', 'circulation') for n, _ in names)                # relisted actions dropped
    assert [e['name'] for e in fresh] == ['blood-pressure']


def test_lone_bp_recheck_is_not_a_vitals_set():
    s, e, c = perfect()
    e += [ev(11.0, 'blood-pressure')]   # BP recheck before a nitro dose, nothing else for 2 min
    r = engine.score(s, 'pcp', e, 22 * M, closing=c)
    assert not any(x['itemId'] == 'overall-call-management' for x in r['rows']), r['rows']
    assert len(r['vitalsSets']) == 2


def test_keyword_fallback_catches_packaging_and_rtc():
    sheet = {'majorMoves': ['lift-to-cot', 'load']}
    out = engine.keyword_events("He's on the cot, straps secured, loading into the ambulance.", sheet, 5000, [])
    names = {e['name'] for e in out}
    assert names == {'move:lift-to-cot', 'move:load'}
    out2 = engine.keyword_events("This is a cardiac chest pain, he's unstable, we're RTC.", sheet, 5000, [])
    assert {e['name'] for e in out2} == {'transport:rtc'}
    out3 = engine.keyword_events("Radio to the hospital: this is unit 4 en route.", sheet, 5000, [{'name': 'notification'}])
    assert out3 == []   # already reported by the model


def test_closing_sanity_trusts_the_candidates_words():
    report = 'Initial vitals BP 148/92, pulse 96 regular; latest BP 122/78, pulse 88. Meds amlodipine and rosuvastatin. Allergies none known.'
    assert engine.closing_sanity(['initialVitals', 'finalVitals', 'meds', 'allergies', 'pmhx'], report) == ['pmhx']


def test_same_utterance_vitals_form_a_complete_set():
    s, e, c = perfect()
    e = [x for x in e if x['name'] not in ('blood-pressure', 'pulse', 'respirations', 'gcs')]
    e += [ev(8.2, 'blood-pressure'), ev(8.2, 'pulse', [], ['rate', 'rhythm', 'strength']), ev(8.2, 'respirations', [], ['rate', 'depth']), ev(8.2, 'gcs')]
    e += [ev(11.0, 'blood-pressure')]                                                   # lone recheck before a dose
    e += [ev(15.0, 'blood-pressure'), ev(15.0, 'pulse'), ev(15.0, 'respirations')]   # 6.8 min after set 1: inside the priority interval
    r = engine.score(s, 'pcp', e, 22 * M, closing=c)
    assert [v['complete'] for v in r['vitalsSets']] == [int(8.2 * M), 15 * M], r['vitalsSets']
    assert not any(x['itemId'] == 'overall-call-management' for x in r['rows']), r['rows']
    sheet = dict(s, protocolRules=[{'id': 'x', 'check': 'ordered', 'first': 'vitals-set-1-complete', 'then': 'drug:entonox',
                                    'deduct': {'itemId': 'protocols', 'weight': 100, 'errorEn': 'Does not complete baseline vital signs prior to initiating the protocol'}}])
    r2 = engine.score(sheet, 'pcp', e + [ev(9.5, 'drug:entonox')], 22 * M, closing=c)
    assert not any(x['itemId'] == 'protocols' for x in r2['rows']), r2['rows']


def test_reassessment_in_same_utterance_as_move_counts():
    s, e, c = perfect()
    e = [x for x in e if x['name'] not in ('ongoing-abc-i',) and not x['name'].startswith('move:')]
    e += [ev(10.0, 'move:lift-to-cot'), ev(10.0, 'ongoing-abc-i'), ev(12.0, 'move:load'), ev(12.0, 'ongoing-abc-i')]
    r = engine.score(s, 'pcp', e, 22 * M, closing=c)
    assert not any(x['itemId'] == 'ongoing-abc-i' for x in r['rows']), r['rows']


def test_quality_veto_drops_refuted_picks():
    q = [{'itemId': 'skill-drug-admin', 'weight': 10, 'errorEn': 'Does not verbalize they would prime the S/L spray prior to use', 'quote': 'priming', 't': 1},
         {'itemId': 'pulse', 'weight': 3, 'errorEn': 'Consistently fails to verbalize strength and/or rhythm two or more times', 'quote': 'pulse 96', 't': 2}]
    # since 2026-12 neither kind of pick survives: "does not ..." is an omission claim (settled by the event record and the
    # end-of-station audit), and vital signs belong to the engine
    assert engine.veto_quality(q, "I'm priming the nitro spray. Pulse 96.") == []
    assert engine.veto_quality(q, "Pulse 96, strong and regular. Nitro spray, one spray.") == []
    wrong = [{'itemId': 'oxygen', 'weight': 5, 'errorEn': 'Oxygen is applied but with an incorrect flow rate for the device', 'quote': 'nasal cannula at 15 litres', 't': 3}]
    assert [x['itemId'] for x in engine.veto_quality(wrong, 'Putting him on a nasal cannula at 15 litres per minute.')] == ['oxygen']


def test_rule_row_beats_presence_row_on_a_tie():
    s, e, c = perfect('rtc')
    s['expected'].append({'eid': 'E98', 'itemId': 'transport', 'weight': 25, 'licence': 'both', 'actionEn': 'Ready to load within 15 minutes'})
    e = [x for x in e if not x['name'].startswith('move:')] + [ev(18.0, 'move:lift-to-cot'), ev(18.1, 'ongoing-abc-i'), ev(19.0, 'move:load'), ev(19.1, 'ongoing-abc-i')]
    r = engine.score(s, 'pcp', e, 22 * M, closing=c)
    row = next(x for x in r['rows'] if x['itemId'] == 'transport')
    assert row['weight'] == 25 and 'ready to load in 15 minutes' in row['errorEn'] and row['source'] == 'engine'


def test_verbalize_items_cap_at_15():
    s, e, c = perfect()
    s['expected'].append({'eid': 'E97', 'itemId': 'protocols', 'weight': 100, 'licence': 'both', 'actionEn': 'Verbalize the maximum of 3 doses'})
    r = engine.score(s, 'pcp', e, 22 * M, closing=c)
    row = next(x for x in r['rows'] if x['itemId'] == 'protocols')
    assert row['weight'] == 15 and 'cautions' in row['errorEn']


def test_finalize_closing_vets_the_model():
    sheet = {'notificationFacts': {'ageSex': 'x', 'cc': 'x', 'moi': None, 'vitals': 'x'}, 'handoffFacts': {'ageSex': 'x', 'meds': 'x', 'allergies': 'x', 'moi': None}}
    log = [{'t': 9 * M + 30000, 'role': 'candidate', 'text': "I'm priming the nitro spray and giving one spray."},
           {'t': 18 * M, 'role': 'candidate', 'text': 'Radio to the hospital: 62-year-old male, chest pain, BP 148 over 92.'},
           {'t': 24 * M, 'role': 'candidate', 'text': 'Hand-off: meds amlodipine, allergies none known.'}]
    inp = {'notification': {'given': True, 't': 1080, 'missing': ['moi', 'vitals']},
           'handoff': {'given': True, 't': 1440, 'missing': ['moi', 'meds', 'allergies', 'ageSex']},
           'pcr': {'missingFields': [], 'mismatches': []},
           'quality': [{'itemId': 'skill-drug-admin', 'weight': 10, 'errorEn': 'Does not verbalize they would prime the S/L spray prior to use', 'quote': 'priming', 't': 570},
                       {'itemId': 'pulse', 'weight': 3, 'errorEn': 'Consistently fails to verbalize strength and/or rhythm two or more times', 'quote': 'pulse', 't': 1}]}
    closing, quality = engine.finalize_closing(inp, sheet, log, True)
    assert closing['notification']['missing'] == []                      # vitals present in the radio report; moi not applicable
    assert closing['handoff']['missing'] == []                           # meds/allergies present; age/sex found in the adjacent radio line; moi n/a
    assert quality == []                                                 # an omission claim / a vitals pick is never a model judgement
    assert closing['pcr']['submitted'] is True


def test_drug_event_counts_as_protocol_initiated():
    s, e, c = perfect()
    s['expected'].append({'eid': 'E96', 'itemId': 'protocols', 'weight': 100, 'licence': 'both', 'actionEn': 'Initiate the Entonox protocol with correct indications'})
    r0 = engine.score(s, 'pcp', e, 22 * M, closing=c)
    assert any(x['itemId'] == 'protocols' for x in r0['rows'])            # nothing given: the umbrella item is missed
    r1 = engine.score(s, 'pcp', e + [ev(9.0, 'drug:entonox')], 22 * M, closing=c)
    assert not any(x['itemId'] == 'protocols' for x in r1['rows'])        # a drug was given: the protocol was initiated
    s['expected'][-1]['actionEn'] = 'Newborn ladder: dry, warm, stimulate, then ventilate'
    r2 = engine.score(s, 'pcp', e + [ev(9.0, 'drug:entonox')], 22 * M, closing=c)
    assert any(x['itemId'] == 'protocols' for x in r2['rows'])            # a drug does not credit a non-drug protocol action


def test_transport_items_are_engine_judged():
    s, e, c = perfect('rtc')
    s['expected'].append({'eid': 'E95', 'itemId': 'transport', 'weight': 25, 'licence': 'both', 'actionEn': 'Ready to load within 15 minutes'})
    r = engine.score(s, 'pcp', e, 22 * M, closing=c)
    assert not any(x['itemId'] == 'transport' for x in r['rows']), r['rows']   # packaged at 12 min: nothing to deduct


DRUG_SHEET = {'drugs': [{'key': 'txa', 'namesEn': ['TXA', 'tranexamic acid'], 'licence': 'pcp'},
                        {'key': 'entonox', 'namesEn': ['Entonox', 'nitrous'], 'licence': 'both'},
                        {'key': 'asa', 'namesEn': ['ASA', 'aspirin'], 'licence': 'both'}]}


def test_drug_keyword_fallback_affirmative_only():
    f = lambda text, track='pcp', rep=(): [e['name'] for e in engine.drug_events(text, DRUG_SHEET, track, 1000, list(rep))]
    assert f('TXA 2 g IV over 1 minute with the 6 rights.') == ['drug:txa']
    assert f("Giving Entonox now, he'll self-administer.") == ['drug:entonox']
    assert f('No Entonox, he is in shock.') == []
    assert f('Entonox is contraindicated with a pneumothorax.') == []
    assert f('If his pain gets worse I would consider Entonox.') == []
    assert f('Have you taken any aspirin today?') == []
    assert f('TXA 2 g IV over 1 minute.', track='emr') == ['drug:txa']            # out of scope is still recorded: the sheet's guard judges it
    assert f('Giving ASA 160 mg chewed.', rep=[{'name': 'drug:asa'}]) == []        # model already reported it


def test_quality_picks_filtered():
    cand = 'Radio to the receiving hospital: 52-year-old male. Pulse 120. Pulse 118.'
    q = [{'itemId': 'notification', 'weight': 5, 'errorEn': 'x', 'quote': 'Radio to the receiving hospital', 't': 1},
         {'itemId': 'rapid-body-survey', 'weight': 15, 'errorEn': 'y', 'quote': '[01:30] Examiner: The time of tourniquet application is 1006 hours.', 't': 2},
         {'itemId': 'protocols', 'weight': 100, 'errorEn': 'z', 'quote': 'Pulse 120', 't': 3},
         {'itemId': 'pulse', 'weight': 3, 'errorEn': 'Consistently fails to verbalize strength and/or rhythm two or more times', 'quote': '[00:30] Candidate: Pulse 120. Pulse 118.', 't': 4},
         {'itemId': 'pulse', 'weight': 3, 'errorEn': 'Consistently fails to verbalize strength and/or rhythm two or more times', 'quote': 'words the candidate never said at all', 't': 5}]
    q += [{'itemId': 'history-of-cc', 'weight': 5, 'errorEn': 'Obtains an incorrect Hx C/C for the patient', 'quote': '[00:30] Candidate: Pulse 120. Pulse 118.', 't': 6},
          {'itemId': 'history-of-cc', 'weight': 5, 'errorEn': 'Obtains an incorrect Hx C/C for the patient', 'quote': 'words the candidate never said at all', 't': 7}]
    kept = engine.veto_quality(q, cand)
    assert [(x['itemId'], x['t']) for x in kept] == [('history-of-cc', 6)]   # own words, not an omission claim, not a vital, not engine-owned


def test_late_entonox_is_100_at_every_level():
    s, e, c = perfect()
    s['painManagement']['applies'] = True
    late = e + [ev(9.0, 'skill-fracture-mgmt'), ev(9.5, 'drug:entonox')]          # no orals
    for track in ('emr', 'pcp'):
        r = engine.score(s, track, late, 22 * M, closing=c)
        assert r['autofail'] and any(x['itemId'] == 'pain-management' and x['weight'] == 100 for x in r['rows']), (track, r['rows'])
    early = e + [ev(8.0, 'drug:acetaminophen'), ev(8.1, 'drug:ibuprofen'), ev(8.5, 'drug:entonox'), ev(9.0, 'skill-fracture-mgmt')]
    r = engine.score(s, 'emr', early, 22 * M, closing=c)
    assert not any(x['itemId'] == 'pain-management' for x in r['rows']), r['rows']


def test_accepted_priorities():
    s, e, c = perfect('non-rtc')
    e = [x for x in e if not x['name'].startswith('transport:')] + [ev(3.0, 'transport:rtc')]
    r = engine.score(s, 'pcp', e, 22 * M, closing=c)
    assert any(x['itemId'] == 'transport' for x in r['rows'])                    # single category: RTC is wrong
    s['acceptedPriorities'] = ['non-rtc', 'rtc']
    r = engine.score(s, 'pcp', e, 22 * M, closing=c)
    assert not any(x['itemId'] == 'transport' for x in r['rows']), r['rows']     # both accepted; packaged at 12 < 15 min


def test_drug_mentions_are_not_extra_doses():
    log = [{'t': 300000, 'text': 'Giving TXA 2 grams IV over one minute.'},
           {'t': 360000, 'text': 'TXA 2 g IV over 1 min with the 6 rights.'},                       # same dose, re-stated
           {'t': 700000, 'text': 'Radio to the hospital: given TXA 2 grams at 5 minutes.'},          # report
           {'t': 900000, 'text': 'Second nitro, giving TXA again.'}]
    ev = lambda t, q: {'t': t, 'name': 'drug:txa', 'eids': [], 'quote': q, 'components': []}
    out1, _ = engine.merge_events([], [ev(300000, 'Giving TXA 2 grams IV over one minute.')], log, 300000)
    out2, _ = engine.merge_events(out1, [ev(360000, 'TXA 2 g IV over 1 min with the 6 rights.')], log, 360000)
    out3, _ = engine.merge_events(out1, [ev(700000, 'Radio to the hospital: given TXA 2 grams')], log, 700000)
    out4, _ = engine.merge_events(out1, [ev(900000, 'Second nitro, giving TXA again.')], log, 900000)
    assert len(out1) == 1 and out2 == [] and out3 == [] and len(out4) == 1
    sheet = {'drugs': [{'key': 'txa', 'namesEn': ['TXA'], 'licence': 'pcp'}]}
    assert engine.drug_events('Radio to the hospital: TXA 2 g given.', sheet, 'pcp', 1, []) == []
    assert engine.drug_events('TXA was given at 0957.', sheet, 'pcp', 1, []) == []


def test_sheet_keyword_block_regex():
    sheet = {'expected': [], 'majorMoves': [], 'keywordEvents': [
        {'event': 'traction-splint-applied', 'regex': r'\b(traction splint|sager)\b', 'blockRegex': r'\b(will|going to|after|once|get the)\b'}]}
    f = lambda txt: [e['name'] for e in engine.keyword_events(txt, sheet, 1, [])]
    assert f("Once the Entonox is working I'll get the traction splint.") == []
    assert f('Applying the Sager traction splint now, 10 percent of body weight.') == ['traction-splint-applied']


def test_presence_miss_is_capped_for_protocol_items():
    s, e, c = perfect()
    s['expected'].append({'eid': 'E99', 'itemId': 'protocols', 'weight': 100, 'licence': 'both', 'actionEn': 'Administer Entonox for pain when indicated'})
    r = engine.score(s, 'pcp', e, 22 * M, closing=c)
    row = next(x for x in r['rows'] if x['itemId'] == 'protocols')
    assert row['weight'] == 25 and not r['autofail'] and 'Fails to administer' in row['errorEn']


def test_trigger_credit_from_the_candidates_words():
    sh = sheet()
    for e in sh['expected']:
        e['phase'] = 'primary' if e['itemId'] in ('airway', 'breathing', 'circulation', 'rapid-body-survey') else 'history'
    sh['expected'].append({'eid': 'E99', 'itemId': 'breathing', 'weight': 100, 'licence': 'both', 'phase': 'primary',
                           'actionEn': 'Auscultate', 'triggers': ['auscultate the chest', 'listen to his lungs', 'air entry']})
    sh['expected'][11]['triggers'] = ['check a pulse', 'radial pulse', 'pulse rate']   # 'pulse' vital: never from triggers
    got = engine.trigger_events('Auscultating the chest... I will auscultate the chest now, radial pulse is next.', sh, 'pcp', M, [])
    names = {(e['name'], tuple(e['eids'])) for e in got}
    assert ('breathing', ('E99',)) in names
    assert not any(e['name'] == 'pulse' for e in got)                      # vitals are never credited by words
    assert ('circulation', ()) in names                                    # plain initial-assessment words, item level
    assert engine.trigger_events('Radio report: we auscultated the chest', sh, 'pcp', M, []) == []
    full_set = [ev(0.5, 'blood-pressure'), ev(0.6, 'pulse'), ev(0.7, 'respirations')]
    assert engine.trigger_events('I will auscultate the chest', sh, 'pcp', M, full_set) == []   # primary window closed


def test_single_action_item_credited_by_name_but_shared_item_needs_eid():
    sh = sheet()
    sh['expected'].append({'eid': 'E99', 'itemId': 'breathing', 'weight': 100, 'licence': 'both', 'actionEn': 'Auscultate'})
    base = [ev(0.5, n, [e['eid'] for e in sh['expected'] if e['itemId'] == n][:1]) for n in
            ('loc-avpu', 'delicate-spine', 'airway', 'chief-complaint', 'history-of-cc', 'blood-pressure', 'pulse', 'respirations',
             'gcs', 'ongoing-abc-i', 'oxygen', 'fe-cns')]
    f = engine.score(sh, 'pcp', base + [ev(1, 'circulation'), ev(1, 'rapid-body-survey'), ev(1, 'breathing', ['E04'])], 20 * M)
    rows = {(r['itemId'], r['weight']) for r in f['rows'] if r['source'] == 'engine-presence'}
    assert ('circulation', 100) not in rows and ('rapid-body-survey', 100) not in rows   # only one action: the name is enough
    assert ('breathing', 15) in rows                                                     # E99 (auscultation) still missing: the item's 2nd action, capped


def test_move_keywords_are_acts_not_plans():
    sh = sheet()
    k = lambda s: {e['name'] for e in engine.keyword_events(s, sh, M, [])}
    assert 'move:lift-to-cot' in k('Lifting the patient onto the cot now.')
    assert 'move:load' in k('Loading him into the ambulance.')
    assert 'move:lift-to-cot' not in k("Once he's splinted we'll lift him onto the cot.")
    assert 'move:load' not in k("Partner, start packaging; we'll be ready to load within 15 minutes.")


def test_max_dose_wording_and_abc_reassessment_keywords():
    sh = sheet()
    sh['drugs'] = [{'key': 'normal-saline', 'namesEn': ['normal saline'], 'licence': 'pcp'}, {'key': 'nitroglycerin', 'namesEn': ['nitro']}]
    d = lambda s: {e['name'] for e in engine.drug_events(s, sh, 'pcp', M, [])}
    assert 'drug:normal-saline' in d('Giving normal saline 20 mL/kg to a maximum of 2 L.')
    assert 'drug:nitroglycerin' not in d('Nitro max is 3 sprays.')
    k = lambda s: {e['name'] for e in engine.keyword_events(s, sh, M, [])}
    assert 'ongoing-abc-i' in k('On the cot. Reassessing airway, breathing, circulation and interventions.')
    assert 'ongoing-abc-i' not in k('Airway is clear.')


def test_agent_reported_false_positives():
    sh = sheet()
    sh['drugs'] = [{'key': 'entonox', 'namesEn': ['entonox']}, {'key': 'acetaminophen', 'namesEn': ['tylenol']},
                   {'key': 'ibuprofen', 'namesEn': ['ibuprofen', 'advil']}, {'key': 'txa', 'namesEn': ['TXA']}]
    d = lambda s: {e['name'] for e in engine.drug_events(s, sh, 'pcp', M, [])}
    for s in ["We can't give Entonox because of the pneumothorax.", 'I cannot give him Entonox.',
              'Did you give him any Tylenol or Advil before we got here?', 'I will give TXA once vitals are done.',
              'Ibuprofen 10 mg/kg, that is 200 mg.', 'She had 1000 mg of Tylenol at 1500.', 'Giving IV fluids is out of my scope.']:
        assert not d(s), (s, d(s))
    assert d('Giving Entonox now, self-administered.') == {'drug:entonox'}
    for s in ['Should I give glucagon?', 'The PCP can give dexamethasone 0.5 mg/kg.', 'We will give salbutamol after baseline vitals.']:
        assert not d(s), (s, d(s))
    k = lambda s: {e['name'] for e in engine.keyword_events(s, sh, M, [])}
    assert 'move:load' not in k('You can ride with us in the ambulance.')
    assert 'move:lift-to-cot' not in k("We're not moving her to the cot yet.")
    assert 'transport:rtc' not in k('If his GCS drops he becomes RTC.')
    assert k('This patient is non-RTC, stable.') & {'transport:rtc', 'transport:non-rtc'} == {'transport:non-rtc'}
    assert 'transport:rtc' not in k('Transport decision: non-RTC.') and 'transport:rtc' in k('Transport decision: RTC, unstable.')
    sh['disableKeywords'] = ['transport:rtc', 'transport:non-rtc']
    assert not k('P1 is a stable patient.') & {'transport:rtc', 'transport:non-rtc'}


def test_vitals_gap_8_to_9_is_moderate_and_packaging_is_ready_to_load():
    s, e, c = perfect()
    e = [x for x in e if x['name'] not in engine.VITAL_ALL and not x['name'].startswith('move:')]
    e += [ev(4, 'blood-pressure'), ev(4.2, 'pulse'), ev(4.4, 'respirations'), ev(12.9, 'blood-pressure'), ev(13, 'pulse'), ev(13.1, 'respirations')]
    e += [ev(10, 'move:lift-to-cot'), ev(10.5, 'ongoing-abc-i'), ev(17, 'move:load'), ev(17.5, 'ongoing-abc-i')]
    r = engine.score(s, 'pcp', e, 22 * M, closing=c)
    ocm = [x['weight'] for x in r['rows'] if x['itemId'] == 'overall-call-management']
    assert 10 in ocm, r['rows']                                                   # 8.5 min gap on a priority call
    assert not any(x['itemId'] == 'transport' for x in r['rows']), r['rows']      # strapped on the cot at 10 min


def test_state_change_can_key_on_derived_vitals_set():
    sh = sheet()
    sh['stateChanges'] = [{'id': 'after-set-1', 'when': {'afterEvent': 'vitals-set-1-complete'}}]
    evs = [ev(1, 'blood-pressure'), ev(1.2, 'pulse'), ev(1.4, 'respirations')]
    assert [x['id'] for x in engine.due_state_changes(sh, evs, 2 * M, set())] == ['after-set-1']


def test_late_100_action_outside_primary_is_not_an_initial_assessment_autofail():
    s, e, c = perfect()
    s['expected'].append({'eid': 'E97', 'itemId': 'airway', 'weight': 100, 'licence': 'both', 'phase': 'ongoing', 'actionEn': 'Keep suction ready'})
    r = engine.score(s, 'pcp', e, 22 * M, closing=c)
    assert [x['weight'] for x in r['rows'] if x['itemId'] == 'airway'] == [15] and not r['autofail'], r['rows']


def test_packaging_clock_can_start_at_rosc():
    s, e, c = perfect()
    s['packagingFromEvent'] = 'rosc'
    e = [x for x in e if not x['name'].startswith('move:')] + [ev(9, 'rosc'), ev(20, 'move:lift-to-cot'), ev(20.5, 'ongoing-abc-i')]
    r = engine.score(s, 'pcp', e, 30 * M, closing=c)
    assert not any(x['itemId'] == 'transport' for x in r['rows']), r['rows']        # 11 min after ROSC
    r = engine.score(s, 'pcp', [x for x in e if x['name'] != 'rosc'], 30 * M, closing=c)
    assert not any(x['itemId'] == 'transport' for x in r['rows']), r['rows']        # no ROSC: not judged


def test_second_primary_100_action_of_an_item_is_capped():
    s, e, c = perfect()
    s['expected'].append({'eid': 'E98', 'itemId': 'rapid-body-survey', 'weight': 100, 'licence': 'both', 'phase': 'primary', 'actionEn': 'Shorten scene time'})
    r = engine.score(s, 'pcp', e, 22 * M, closing=c)
    assert [x['weight'] for x in r['rows'] if x['itemId'] == 'rapid-body-survey'] == [15] and not r['autofail'], r['rows']


def test_early_pulse_check_does_not_start_a_slow_vitals_set():
    sets = engine.derive_vitals_sets([ev(1, 'pulse'), ev(3.5, 'blood-pressure'), ev(3.8, 'pulse'), ev(4.2, 'respirations')])
    assert sets[0]['complete'] == int(4.2 * M) and sets[0]['start'] == int(3.5 * M)
    s, e, c = perfect()
    e = [x for x in e if x['name'] not in engine.VITAL_ALL] + [ev(1, 'pulse'), ev(3.5, 'blood-pressure'), ev(3.8, 'pulse'), ev(4.2, 'respirations'),
                                                             ev(9, 'blood-pressure'), ev(9.2, 'pulse'), ev(9.4, 'respirations')]
    r = engine.score(s, 'pcp', e, 22 * M, closing=c)
    assert not any('less than 3 minutes' in x['errorEn'] for x in r['rows']), r['rows']


def test_malformed_closing_output_and_quality_requirements():
    closing, q = engine.finalize_closing({'notification': 'yes', 'quality': ['some string', {'itemId': 'skill-drug-admin', 'weight': 10,
                                          'errorEn': 'Does not verbalize they would prime the S/L spray prior to use', 'quote': 'Giving ibuprofen 400 mg'}]},
                                         sheet(), [{'t': 1, 'role': 'candidate', 'text': 'Giving ibuprofen 400 mg'}], True)
    assert closing['notification'] == {'given': False} and q == []


def test_present_rule_accepts_any_of_several_events():
    rule = {'id': 'x', 'check': 'present', 'event': ['hypoglycemia-corrected', 'drug:oral-glucose']}
    assert engine.check_rule(rule, [ev(5, 'drug:oral-glucose')], 20 * M) is None
    assert engine.check_rule(rule, [], 20 * M) is not None


def test_bad_act_needs_the_candidates_words():
    sh = sheet()
    sh['protocolRules'].append({'id': 'no-water', 'check': 'absent', 'event': 'oral-fluids-given',
                                'deduct': {'itemId': 'overall-patient-care', 'weight': 25, 'errorEn': 'x'}})
    strict = engine.bad_act_names(sh)
    log = [{'t': 600000, 'text': "No, nothing to drink for now, I'm sorry."}]
    new = [{'name': 'oral-fluids-given', 'eids': [], 'quote': 'Can I please have some water?'}]
    out, _ = engine.merge_events([], new, log, 600000, strict=strict)
    assert out == []
    out, _ = engine.merge_events([], [dict(new[0], quote='Here, have a sip of water')], [{'t': 600000, 'text': 'Here, have a sip of water.'}], 600000, strict=strict)
    assert [e['name'] for e in out] == ['oral-fluids-given']


def test_model_transport_category_must_be_stated_unconditionally():
    st = engine.transport_stated
    assert st('transport:rtc', 'Transport decision: this patient is RTC, unstable.')
    assert not st('transport:rtc', 'Transport decision: this patient is non-RTC, stable.')
    assert st('transport:non-rtc', 'Transport decision: this patient is non-RTC, stable.')
    assert not st('transport:rtc', 'If his GCS drops he becomes RTC.')
    assert not st('transport:rtc', 'Checking his pupils now.')
    log = [{'t': 60000, 'text': 'Transport decision: non-RTC, stable.'}]
    out, _ = engine.merge_events([], [{'name': 'transport:rtc', 'eids': [], 'quote': 'Transport decision: non-RTC, stable.'}], log, 60000)
    assert out == []


def test_primary_pulse_and_breathing_checks_do_not_open_a_vitals_set():
    evs = [ev(2.1, 'respirations'), ev(2.1, 'pulse'), ev(6.9, 'blood-pressure'), ev(6.9, 'pulse'), ev(7.5, 'respirations')]
    sets = engine.derive_vitals_sets(evs)
    assert len(sets) == 1 and sets[0]['start'] == int(6.9 * M) and sets[0]['complete'] == int(7.5 * M)
    slow = engine.derive_vitals_sets([ev(0, 'blood-pressure'), ev(2, 'pulse'), ev(4, 'respirations')])
    assert slow[0]['complete'] - slow[0]['start'] == 4 * M          # a genuinely slow set is still caught


def test_explicit_vitals_statements_are_recorded_by_the_engine():
    v = lambda s: sorted(e['name'] for e in engine.vitals_events(s, M, []))
    assert v('Repeat vital signs: blood pressure by auscultation, pulse rate strength and rhythm, respirations rate depth and character, SpO2.') == \
        ['blood-pressure', 'pulse', 'pulse-oximetry', 'respirations']
    assert v("Taking a full set of vitals now.") == ['blood-pressure', 'pulse', 'respirations']
    assert v("What's the BP?") == ['blood-pressure']
    for s in ['Initiate the SOB protocol with correct sequence: position, oxygen, auscultate, baseline vitals, then salbutamol.',
              'Do you have high blood pressure?', "I'll take vitals after the splint.", 'Any history of high blood pressure?',
              'Is he on blood pressure medication?', 'Radio report: vitals were BP 148/92, pulse 96.', 'Gloves on, scene is safe.']:
        assert v(s) == [], (s, v(s))


def test_prime_spray_pick_needs_nitro_not_nitrous():
    pick = [{'itemId': 'skill-drug-admin', 'weight': 10, 'errorEn': 'Does not verbalize they would prime the S/L spray prior to use', 'quote': 'Giving Entonox, nitrous oxide'}]
    assert engine.veto_quality(pick, 'Giving Entonox, nitrous oxide 50:50, self-administered.') == []
    assert engine.veto_quality(pick, 'Giving Entonox, nitrous oxide. Nitro 0.4 mg spray under the tongue.') == []   # an omission: the audit's call, not a pick


# ---------------------------------------------------------------- spoken candidates (2026-12): speech recognition, fragments
VOICE_SHEET = {
    'id': 'v', 'titleEn': 'V', 'type': 'medical', 'priority': 'rtc', 'vitalsSets': [{'set': 1, 'unlock': {'always': True}}],
    'majorMoves': ['lift-to-cot', 'load'],
    'expected': [{'eid': 'E01', 'itemId': 'airway', 'weight': 100, 'licence': 'both', 'phase': 'primary', 'actionEn': 'Assess airway', 'triggers': []},
                 {'eid': 'E02', 'itemId': 'circulation', 'weight': 100, 'licence': 'both', 'phase': 'primary', 'actionEn': 'Radial pulse', 'triggers': []},
                 {'eid': 'E03', 'itemId': 'delicate-spine', 'weight': 5, 'licence': 'both', 'phase': 'primary', 'actionEn': 'C-spine not indicated', 'triggers': []},
                 {'eid': 'E04', 'itemId': 'pe-back', 'weight': 5, 'licence': 'both', 'phase': 'exam', 'actionEn': 'Back exam', 'triggers': []},
                 {'eid': 'E05', 'itemId': 'protocols', 'weight': 100, 'licence': 'both', 'phase': 'interventions', 'actionEn': 'Administer ASA', 'triggers': []}],
    'drugs': [{'key': 'asa', 'namesEn': ['ASA', 'aspirin']}, {'key': 'nitroglycerin', 'namesEn': ['nitro', 'nitroglycerin', 'nitro spray']}],
    'specialEvents': [{'key': 'nitro-spray-not-primed', 'descriptionEn': 'spray not primed'}, {'key': 'patient-walks', 'descriptionEn': 'walks'},
                      {'key': 'pde5-screened', 'descriptionEn': 'asked about Viagra'}],
    'protocolRules': [
        {'id': 'prime', 'check': 'absent', 'event': 'nitro-spray-not-primed', 'deduct': {'itemId': 'skill-drug-admin', 'weight': 10, 'errorEn': 'x'}},
        {'id': 'walk', 'check': 'absent', 'event': 'patient-walks', 'deduct': {'itemId': 'overall-patient-care', 'weight': 100, 'errorEn': 'x'}},
        {'id': 'pde5', 'check': 'before_each', 'event': 'drug:nitroglycerin', 'requires': 'pde5-screened', 'deduct': {'itemId': 'protocols', 'weight': 100, 'errorEn': 'x'}},
        {'id': 'asa', 'check': 'present', 'event': 'drug:asa', 'deduct': {'itemId': 'protocols', 'weight': 100, 'errorEn': 'x'}}],
}


def test_speech_recognition_mistakes_are_put_right():
    f = engine.asr_fix
    assert f('no sea spine because is medical') == 'no c-spine because is medical'
    assert f('i check his radio pulse') == 'i check his radial pulse'
    assert f('i give a s a 160 milligram') == 'i give ASA 160 milligram'
    assert 'nitroglycerin' in f('i give nitro glistening under the tongue')
    assert f('what is his oxygen saturation') == 'what is his SpO2'
    assert f('i give him and tonox') == 'i give him Entonox'
    assert f("people's are equal and reactive").startswith('pupils')
    for same in ['as a paramedic i check him', "he's alert and talks to me", 'the people in the room', 'he has palpitations']:
        assert f(same) == same, same                      # ordinary English is left alone
    k = lambda s: {e['name'] for e in engine.detect(engine.spellings(s), engine.load_sheet('md-02'), 'pcp', M, [])}
    assert 'notification' not in k('i check his radio pulse')   # "radio pulse" is a radial pulse, not a radio call
    assert 'delicate-spine' in k('no sea spine because is medical')
    assert 'move:lift-to-cot' in k('now he is on the stretcher')


def test_a_line_that_only_asks_for_vitals_needs_no_model():
    p = lambda s: [(e['name'], e['components']) for e in engine.pure_vitals_request(s, M, [])]
    assert p('pulse') == [('pulse', ['rate'])]
    assert p('pulse rate rhythm and strength') == [('pulse', ['rate', 'rhythm', 'strength'])]
    assert p('recheck the blood pressure') == [('blood-pressure', [])]
    assert [n for n, _ in p('second set of vitals blood pressure pulse respiration and spo2')] == ['blood-pressure', 'pulse', 'respirations', 'pulse-oximetry']
    assert [n for n, _ in p('actually wait what is his oxygen saturation')] == ['pulse-oximetry']
    assert [n for n, _ in p('temperature and blood sugar')] == ['temperature', 'blood-glucose']
    assert [n for n, _ in p('baseline vitals')] == ['blood-pressure', 'pulse', 'respirations']
    for other in ['blood pressure 148 over 92 pulse 96', 'do you have high blood pressure', 'recheck the blood pressure before the next dose',
                  'is it strong and regular', 'what is his skin', 'after that i will take the vitals', 'pulse is weak so he is in shock']:
        assert p(other) == [], other


def test_unmeasured_vitals_read_normal():
    v = {'set': 1, 'bgl': None, 'temp': None}
    assert engine.format_vital(v, 'blood-glucose', []) == 'Blood sugar is 5.6 mmol/L.'
    assert engine.format_vital(v, 'temperature', []) == 'Temp is 36.8 C.'
    assert engine.format_vital({'bgl': '1.8 mmol/L'}, 'blood-glucose', []) == 'Blood sugar is 1.8 mmol/L.'


def test_a_stated_value_is_not_a_measurement():
    assert engine.states_value('pulse', 'pulse 96') and engine.states_value('blood-pressure', 'blood pressure is 148 over 92')
    assert not engine.states_value('blood-pressure', 'his blood pressure is over 110') and not engine.states_value('pulse', 'check the pulse')
    assert engine.vitals_events('Checking: pulse 96 and resps 22.', M, []) == []
    g = engine.guard_model_events([{'name': 'pulse', 'eids': [], 'quote': 'pulse 96', 'components': []}], ['first vitals 148 over 92 pulse 96'], VOICE_SHEET)
    assert g == []


def test_a_vital_asked_again_is_answered_but_counted_once():
    existing = [{'t': 100000, 'name': 'pulse', 'eids': [], 'quote': 'pulse', 'components': ['rate']}]
    again, respeak = [{'name': 'pulse', 'eids': [], 'quote': 'is it strong and regular', 'components': ['rhythm', 'strength']}], []
    out, fresh = engine.merge_events(existing, again, [{'t': 110000, 'text': 'is it strong and regular'}], 110000, respeak=respeak)
    assert out == [] and fresh == [] and [e['name'] for e in respeak] == ['pulse']
    assert engine.format_vital({'pulse': {'rate': 96, 'rhythm': 'regular', 'strength': 'normal'}}, 'pulse', respeak[0]['components']) == 'Pulse is 96, regular and normal strength.'


def test_a_drug_is_credited_only_when_the_line_gives_it():
    asa, ntg = VOICE_SHEET['drugs']
    yes = lambda s, d: engine.drug_evidence(engine.spellings(s), d)
    assert yes('i give a s a 160 milligram chew it', asa) and yes('here sir chew these two aspirin', asa) and yes('i am going to give him aspirin now', asa)
    assert yes('i give nitro glistening 0.4 milligram under the tongue one spray', ntg) and yes('second nitro 0.4 milligram sublingual', ntg)
    assert not yes('any bleeding or ulcer', asa)
    assert not yes('okay i want to give asa do you have any allergy to aspirin', asa)
    assert not yes('now nitro his blood pressure is over 110 and heart rate is between 50 and 150 and no viagra', ntg)
    assert not yes('nitro is contraindicated because of viagra', ntg) and not yes('i already gave him nitro', ntg)
    model = [{'name': 'drug:asa', 'eids': [], 'quote': 'any bleeding or ulcer', 'components': []},
             {'name': 'nitro-spray-not-primed', 'eids': [], 'quote': 'now nitro', 'components': []},
             {'name': 'patient-walks', 'eids': [], 'quote': 'walk to the stairs', 'components': []}]
    kept = engine.guard_model_events(model, ['any bleeding or ulcer'], VOICE_SHEET)
    assert [e['name'] for e in kept] == ['patient-walks']    # a question gives no drug; an omission is never judged from one line


def test_a_report_spoken_in_several_lines_is_one_report():
    cand = [{'t': 500000, 'text': 'recheck the blood pressure'},
            {'t': 560000, 'text': 'i call the hospital this is ambulance 12 we are coming with 62 year old male chest pain'},
            {'t': 575000, 'text': 'blood pressure 148 over 92 pulse 96 we gave asa and two nitro eta 10 minutes'},
            {'t': 600000, 'text': 'second set of vitals blood pressure pulse respiration and spo2'},
            {'t': 720000, 'text': 'we arrive at the hospital i give my report this is 62 year old male chest pain started at 6 15'},
            {'t': 740000, 'text': 'history of high blood pressure he takes amlodipine no allergies'},
            {'t': 760000, 'text': 'first vitals 148 over 92 pulse 96 resps 22 now 122 over 78 we gave asa 160 and nitro two times'},
            {'t': 800000, 'text': 'sir how is your pain now'}]
    assert sorted(engine.report_chain(cand)) == [560000, 575000, 720000, 740000, 760000]
    whole = engine.report_text(cand, 720000)
    assert 'amlodipine' in whole and '122 over 78' in whole
    assert engine.closing_sanity(['initialVitals', 'finalVitals', 'treatments', 'meds', 'allergies', 'findings'], whole) == ['findings']


def test_audit_credits_what_was_missed_and_removes_what_did_not_happen():
    cand = [{'t': 60000, 'readings': ['ear way is clear', 'Airway is clear.']},
            {'t': 90000, 'readings': ['any pain in your back']},
            {'t': 300000, 'readings': ['any bleeding or ulcer']},
            {'t': 310000, 'readings': ['chew this essay 160 milligram', 'chew this ASA 160 milligram']},
            {'t': 400000, 'readings': ['i prime the spray']},
            {'t': 405000, 'readings': ['one spray night row under tongue', 'one spray nitroglycerin under tongue']},
            {'t': 500000, 'readings': ['on the stretcher now']}]
    live = [{'t': 300000, 'name': 'drug:asa', 'eids': [], 'quote': 'any bleeding or ulcer', 'components': []},      # wrongly credited on a question
            {'t': 405000, 'name': 'nitro-spray-not-primed', 'eids': [], 'quote': 'one spray', 'components': []}]
    targets = engine.audit_targets(VOICE_SHEET, 'pcp', live)
    assert {m['eid'] for m in targets['missing']} == {'E01', 'E02', 'E03', 'E04', 'E05'}
    assert {s['key'] for s in targets['specials']} == {'nitro-spray-not-primed', 'patient-walks', 'pde5-screened'}
    audit = {'credits': [{'eid': 'E01', 't': 60, 'quote': 'ear way is clear'}, {'eid': 'E04', 't': 90, 'quote': 'any pain in your back'},
                         {'eid': 'E02', 't': 200, 'quote': 'the examiner said the pulse is 96'}],          # no such candidate line: ignored
             'drugs': [{'key': 'asa', 't': 310, 'quote': 'chew this essay 160 milligram'}, {'key': 'nitroglycerin', 't': 405, 'quote': 'one spray night row under tongue'},
                       {'key': 'asa', 't': 300, 'quote': 'any bleeding or ulcer'}],                         # a question is not a dose: ignored
             'specials': [{'key': 'nitro-spray-not-primed', 'happened': False, 't': 405, 'quote': ''},
                          {'key': 'patient-walks', 'happened': False, 't': 0, 'quote': ''}],
             'moves': [{'key': 'lift-to-cot', 't': 500, 'quote': 'on the stretcher now'}],
             'transport': {'category': 'rtc', 't': 0, 'quote': 'nothing like this was said'}}
    events, notes = engine.apply_audit(VOICE_SHEET, 'pcp', live, audit, cand)
    names = [(e['t'], e['name']) for e in events]
    assert (60000, 'airway') in names and (90000, 'pe-back') in names and (500000, 'move:lift-to-cot') in names
    assert [x for x in names if x[1] == 'drug:asa'] == [(310000, 'drug:asa')]            # moved to the line that gave it
    assert (405000, 'drug:nitroglycerin') in names
    assert not any(n == 'nitro-spray-not-primed' for _, n in names)                      # she primed it one line earlier
    assert not any(n == 'circulation' for _, n in names) and not any(n.startswith('transport:') for _, n in names)
    assert {n['kind'] for n in notes} == {'credited', 'removed'}
    assert engine.apply_audit(VOICE_SHEET, 'pcp', live, None, cand) == (live, [])        # no audit: the record is left as it was


def test_a_misheard_radial_pulse_never_opens_a_report():
    said = lambda s: engine.asr_fix(s)
    cand = [{'t': 98000, 'text': said('radio pause rate rhythm strength')},
            {'t': 108000, 'text': said('rapid buddy survey i expose the thigh and hold the leg')},
            {'t': 120000, 'text': 'check foot pulse sensation and movement'}]
    assert engine.report_chain(cand) == {}
    assert not engine.REPORT_RX.search('radio pulse is strong') and engine.REPORT_RX.search('radio hospital') and engine.REPORT_RX.search('Radio to the hospital: this is unit 4')


def test_the_live_examiner_decides_which_lines_continue_a_report():
    lines = [{'t': 620000, 'text': 'radio hospital', 'rep': 'notification'},
             {'t': 626000, 'text': '62 year old man chest pain from 6 15', 'rep': 'notification'},
             {'t': 634000, 'text': 'pain go to left arm and jaw', 'rep': 'hand-off-report'},     # mislabelled kind: still the same radio report
             {'t': 642000, 'text': 'keep him sitting', 'rep': False},                              # back to the patient
             {'t': 650000, 'text': 'we give ASA and two nitro', 'rep': False}]
    assert engine.report_chain(lines) == {620000: 'notification', 626000: 'notification', 634000: 'notification'}
    started_by_examiner = [{'t': 10000, 'text': 'hospital 62 year old man with chest pain', 'rep': 'notification'},
                           {'t': 16000, 'text': 'vitals 148 over 92', 'rep': 'notification'}]
    assert sorted(engine.report_chain(started_by_examiner)) == [10000, 16000]
    assert engine.read_as_report({'got': ['airway']}) is False and engine.read_as_report({}) is None and engine.read_as_report({'got': ['hand-off-report']}) == 'hand-off-report'


def test_a_drug_the_examiner_says_was_given_needs_the_drug_named_not_a_fixed_verb():
    ent = {'key': 'entonox', 'namesEn': ['Entonox', 'nitrous']}
    asa, ntg = VOICE_SHEET['drugs']
    said = lambda s: engine.spellings(s)
    assert engine.drug_evidence(said('you hold the mask yourself and breathe the and tonox'), ent)                 # the engine sees it on its own
    assert not engine.drug_evidence(said('and tonox for the pain'), ent) and engine.drug_evidence(said('and tonox for the pain'), ent, trusted=True)
    for line, drug in [('any bleeding or ulcer', asa), ('now nitro his blood pressure is over 110 and heart rate is between 50 and 150 and no viagra', ntg),
                       ('we give tylenol 1000 advil 400 and and tonox traction splint and cold pack', ent), ('i already gave him nitro', ntg)]:
        assert not engine.drug_evidence(said(line), drug, trusted=True), line    # a question, the checks read aloud, a report, a look back: never a dose


def test_a_pcr_mismatch_with_the_same_figures_on_both_sides_is_dropped():
    assert engine.same_figures('treatments: PCR says nitro given at 09:30 and 13:30 vs nitro was given around 09:30 and 13:30')
    assert not engine.same_figures('vitals: PCR shows BP at 10:00 as 122/78 vs transcript shows 148/92 at 10:00')
    assert not engine.same_figures('allergies: PCR says penicillin vs patient said no allergies')
    s, e, closing = perfect()
    closing['pcr'] = {'submitted': True, 'missingFields': [], 'mismatches': ['treatments: PCR says nitro given at 09:30 and 13:30 vs nitro was given around 09:30 and 13:30']}
    assert not [r for r in engine.score(s, 'pcp', e, 21 * M, closing=closing)['rows'] if r['itemId'] == 'documentation']


# ---------------------------------------------------------------- v98: found by the generated voice candidates (tools/voice_gen.py)
def test_saying_the_vitals_are_done_is_not_asking_for_them():
    for line in ['baseline vitals are complete this is anaphylaxis with airway threat', 'okay baseline vitals done now i give the medication',
                 'after baseline vitals i give nitro', 'vitals are done']:
        assert engine.vitals_events(line, 0, []) == [] and engine.pure_vitals_request(line, 0, []) == [], line
    for line in ['i need baseline vitals now', 'second set of vitals', 'repeat vitals']:
        assert {e['name'] for e in engine.vitals_events(line, 0, [])} == {'blood-pressure', 'pulse', 'respirations'}, line


def test_describing_a_vital_is_a_read_back_not_a_new_measurement():
    assert engine.reads_back('pulse', 'pulse is weak and very fast') and engine.reads_back('blood-pressure', engine.asr_fix('b p is still low'))
    assert engine.reads_back('pulse-oximetry', engine.asr_fix('sets are better now'))
    for line in ['what is the pulse like is it strong', 'pulse is it strong', 'i check pulse again', 'Her pulse is?']:
        assert not engine.reads_back('pulse', line), line
    got = engine.guard_model_events([{'t': 0, 'name': 'pulse', 'eids': [], 'quote': 'pulse is weak', 'components': ['strength']}], ['pulse is weak and very fast'], VOICE_SHEET)
    assert got == []
    got = engine.guard_model_events([{'t': 0, 'name': 'pulse', 'eids': [], 'quote': 'pulse', 'components': ['strength']}], ['pulse is it strong', 'Pulse, is it strong?'], VOICE_SHEET)
    assert [e['name'] for e in got] == ['pulse']


def test_more_speech_recognition_repairs():
    fix = engine.asr_fix
    assert fix('sets now') == 'sats now' and fix('two sets of vitals') == 'two sets of vitals'
    assert [e['name'] for e in engine.pure_vitals_request('what is her sets now', 0, [])] == ['pulse-oximetry']
    assert fix('can i check her peoples') == 'can i check her pupils' and fix('peoples') == 'pupils'
    assert fix('i apply see pap at 5') == 'i apply CPAP at 5' and fix('sal beauty mall and april tropium') == 'salbutamol and ipratropium'
    assert fix('apply a tournament high and tight') == 'apply a tourniquet high and tight' and fix('tournament time is 1405') == 'tourniquet time is 1405'
    assert fix('he was hurt at a soccer tournament') == 'he was hurt at a soccer tournament'


def test_the_reading_of_a_line_never_brings_numbers_the_candidate_did_not_say():
    assert engine.own_words('sets now', 'SpO2 is 96% now.') == ''                   # the model answered instead of repairing
    assert engine.own_words('sets now', 'Sats now?') == 'Sats now?'
    assert engine.own_words('b p one forty eight over ninety two', 'BP 148 over 92.') == 'BP 148 over 92.'
    assert engine.own_words('i give 160 essay', 'I give 160 mg ASA.') == 'I give 160 mg ASA.'


def test_we_give_is_giving_but_the_plan_and_the_summary_are_not():
    asa, ntg = VOICE_SHEET['drugs']
    said = lambda s: engine.spellings(s)
    for line in ['we give asa 160 milligram chew now', 'ok we give him the aspirin now', 'we give essay']:
        assert engine.drug_evidence(said(line), asa) and engine.drug_evidence(said(line), asa, trusted=True), line
    for line in ['partner can you prep the stretcher we give asa here then load fast',    # the plan, told to the partner
                 'we give asa 160 and two nitro e t a 12 minutes', '62 year old male chest pain we give asa',   # lines of a report
                 'we give asa and nitro and oxygen', 'we gave asa 160 already']:           # a summary, a look back
        assert not engine.drug_evidence(said(line), asa, trusted=True), line
        assert not [e for e in engine.drug_events(engine.asr_fix(line), VOICE_SHEET, 'pcp', 0, []) if e['name'] == 'drug:asa'], line
    assert engine.drug_evidence(said('i give asa first then nitro'), asa)


def test_the_audit_never_takes_a_dose_from_a_line_of_a_report():
    cand = [{'t': 310000, 'readings': ['we give essay 160 chew now', 'We give ASA 160, chew now.']},
            {'t': 650000, 'readings': ['we give essay 160 chew']}]                           # the same words, said inside the radio report
    live = [{'t': 310000, 'name': 'drug:asa', 'eids': [], 'quote': 'we give essay 160 chew now', 'components': []}]
    audit = {'drugs': [{'key': 'asa', 't': 310, 'quote': 'we give essay 160 chew now'}, {'key': 'asa', 't': 650, 'quote': 'we give essay 160 chew'}]}
    events, _ = engine.apply_audit(VOICE_SHEET, 'pcp', live, audit, cand, report_ts={650000})
    assert [(e['t'], e['name']) for e in events] == [(310000, 'drug:asa')]
    events, _ = engine.apply_audit(VOICE_SHEET, 'pcp', live, {'drugs': []}, cand, report_ts={650000})
    assert [(e['t'], e['name']) for e in events] == [(310000, 'drug:asa')]                  # the audit listed nothing: a plainly given dose stays


def test_history_told_by_a_bystander_is_never_filtered_as_a_dose_leak():
    import main
    sheet = {'drugs': [{'key': 'glucagon', 'namesEn': ['glucagon']}, {'key': 'asa', 'namesEn': ['ASA', 'aspirin']}], 'specialEvents': [], 'protocolRules': []}
    line = lambda text, role='examiner': {'role': role, 'text': text}
    leak = lambda text, said, q=False, role='examiner': main._dose_leak(line(text, role), sheet, [said], q)
    assert leak('160 milligrams, chewed.', 'i give asa')                                                       # the examiner supplying the dose
    assert not leak('Care aide: She took her usual 18 units of long-acting insulin at 0700.', 'did she take insulin today', q=True)
    assert not leak('He says apixaban 5 milligrams twice a day.', 'what medications she taking', q=True)
    assert not leak('Her husband says she takes aspirin 81 milligrams every day.', 'i give asa')              # history, told by someone at the scene
    assert not leak('SpO2 is 90 percent on 15 litres.', 'what is her sats')                                    # not about a station drug
    assert not leak('Two tablets of 80 milligrams.', 'i give asa', role='patient')
    assert main._is_question('what medications she taking', '') and main._is_question('sir any allergy', 'Sir, any allergy?')
    assert main._is_question('ok so is her airway open', '') and not main._is_question('i put on my gloves', 'I put on my gloves.')


def test_only_mistakes_need_a_second_opinion():
    import main
    assert main._mistake_keys(VOICE_SHEET) == {'nitro-spray-not-primed', 'patient-walks'}   # pde5-screened is a good act: recorded as reported


FLUID_SHEET = dict(VOICE_SHEET, drugs=[{'key': 'normal-saline', 'namesEn': ['normal saline', 'NS', 'saline', 'fluid bolus', 'IV fluids']},
                                       {'key': 'txa', 'namesEn': ['TXA', 'tranexamic acid']}, {'key': 'd10w', 'namesEn': ['D10W', 'dextrose']}])


def test_a_drug_in_the_candidates_own_words_is_that_drug_when_the_examiner_says_so():
    ns, txa, d10 = FLUID_SHEET['drugs']
    said = lambda s: engine.spellings(s)
    ev = lambda line, drug, trusted=True: engine.drug_evidence(said(line), drug, trusted=trusted, sheet=FLUID_SHEET)
    assert engine.asr_fix('i v is in normal sailing running') == 'IV is in normal saline running' and engine.asr_fix('500 m l bolus') == '500 mL bolus'
    for line in ['i v is in left arm 18 g normal sailing running', 'i give 500 m l bolus first then reassess', 'i run second 500 m l now',
                 'bp is still not 90 i give more fluid']:
        assert ev(line, ns), line                                              # the live examiner or the audit says saline: accepted
    assert not ev('i give 500 m l bolus first', ns, trusted=False)             # the engine alone does not guess from "bolus"
    for line in ['do you want the fluid bolus', 'any allergy to saline', 'im giving t x a 2 gram i v over 1 minute now',     # a question; another drug
                 'i give d 10 w 250 m l bolus']:
        assert not ev(line, ns), line
    ntg = VOICE_SHEET['drugs'][1]
    assert engine.drug_evidence(said('second spray under the tongue now'), ntg, trusted=True, sheet=VOICE_SHEET)
    assert not engine.drug_evidence(said('lift your tongue'), ntg, trusted=True, sheet=VOICE_SHEET)


def test_the_audit_credits_a_dose_named_in_the_lines_just_before_it():
    cand = [{'t': 590000, 'readings': ['i v is in left arm normal sailing t k o', 'IV is in left arm, normal saline TKO.']},
            {'t': 631000, 'readings': ['first 500 running now']},
            {'t': 900000, 'readings': ['okay it is running now']}]                           # five minutes later: nothing near it names the drug
    audit = {'drugs': [{'key': 'normal-saline', 't': 631, 'quote': 'first 500 running now'}, {'key': 'normal-saline', 't': 900, 'quote': 'okay it is running now'}]}
    events, notes = engine.apply_audit(FLUID_SHEET, 'pcp', [], audit, cand)
    assert [(e['t'], e['name']) for e in events] == [(631000, 'drug:normal-saline')]
    assert [n['kind'] for n in notes] == ['credited']


def test_an_audit_credit_must_be_about_that_region_or_system():
    sh = dict(VOICE_SHEET, expected=VOICE_SHEET['expected'] + [
        {'eid': 'E06', 'itemId': 'pe-upper-extremities', 'weight': 5, 'licence': 'both', 'phase': 'exam', 'actionEn': 'Arms', 'triggers': []},
        {'eid': 'E07', 'itemId': 'fe-cardiovascular', 'weight': 5, 'licence': 'both', 'phase': 'fe', 'actionEn': 'FE - Cardiovascular', 'triggers': []},
        {'eid': 'E08', 'itemId': 'fe-gi-gu', 'weight': 5, 'licence': 'both', 'phase': 'fe', 'actionEn': 'FE - GI/GU', 'triggers': []}])
    cand = [{'t': 100000, 'readings': ['i palpate the chest and the abdomen']}, {'t': 110000, 'readings': ['check the legs for swelling']},
            {'t': 120000, 'readings': ['does the pain go anywhere']}, {'t': 130000, 'readings': ['any nausea or problem pee']},
            {'t': 140000, 'readings': ['any pain in your back'], }, {'t': 150000, 'readings': ['squeeze my hands']}]
    audit = {'credits': [{'eid': 'E04', 't': 100, 'quote': 'i palpate the chest and the abdomen'},     # not the back
                         {'eid': 'E06', 't': 110, 'quote': 'check the legs for swelling'},              # not the arms
                         {'eid': 'E07', 't': 120, 'quote': 'does the pain go anywhere'},                # not a cardiovascular enquiry
                         {'eid': 'E08', 't': 130, 'quote': 'any nausea or problem pee'}]}
    events, _ = engine.apply_audit(sh, 'pcp', [], audit, cand)
    assert [e['name'] for e in events] == ['fe-gi-gu']
    audit = {'credits': [{'eid': 'E04', 't': 140, 'quote': 'any pain in your back'}, {'eid': 'E06', 't': 150, 'quote': 'squeeze my hands'}]}
    events, _ = engine.apply_audit(sh, 'pcp', [], audit, cand)
    assert [e['name'] for e in events] == ['pe-back', 'pe-upper-extremities']


def test_the_audit_gives_no_exam_credit_for_the_rapid_body_survey_line():
    cand = [{'t': 150000, 'readings': ['rapid body survey chest abdomen pelvis legs arms back']}, {'t': 700000, 'readings': ['any pain in your back']}]
    live = [{'t': 150000, 'name': 'rapid-body-survey', 'eids': [], 'quote': 'rapid body survey', 'components': []}]
    events, _ = engine.apply_audit(VOICE_SHEET, 'pcp', live, {'credits': [{'eid': 'E04', 't': 150, 'quote': 'rapid body survey chest abdomen pelvis legs arms back'}]}, cand)
    assert not any(e['name'] == 'pe-back' for e in events)
    events, _ = engine.apply_audit(VOICE_SHEET, 'pcp', live, {'credits': [{'eid': 'E04', 't': 700, 'quote': 'any pain in your back'}]}, cand)
    assert any(e['name'] == 'pe-back' and e['t'] == 700000 for e in events)


# ---------------------------------------------------------------- v99: found by the person-like candidate (tools/voice_human.py)
def test_a_value_the_sheet_does_not_repeat_is_carried_forward():
    sh = dict(VOICE_SHEET, vitalsSets=[{'set': 1, 'unlock': {'always': True}, 'bgl': '5.2 mmol/L', 'temp': '37.8 C', 'spo2': '95% on room air'},
                                       {'set': 2, 'unlock': {'elapsedMs': 600000}, 'spo2': '98% on 15 L NRB'}])
    later = engine.current_vitals_set(sh, [], 700000)
    assert later['bgl'] == '5.2 mmol/L' and later['temp'] == '37.8 C' and later['spo2'] == '98% on 15 L NRB'
    assert engine.format_vital(later, 'blood-glucose', []) == 'Blood sugar is 5.2 mmol/L.'
    assert engine.format_vital({'spo2': '94% on CPAP 7.5 cmH2O'}, 'pulse-oximetry', []) == 'SpO2 is 94% on CPAP.'   # she may be on another setting


def test_before_we_load_is_a_plan_not_a_move():
    sh = dict(sheet(), keywordEvents=[])
    got = engine.keyword_events('and we preheat the ambulance to 30 degrees before we load the patient', sh, 22000, [])
    assert not [e for e in got if e['name'].startswith('move:')]
    got = engine.keyword_events('now we load her into the ambulance', sh, 22000, [])
    assert [e['name'] for e in got if e['name'].startswith('move:')] == ['move:load']


def test_roll_and_roll_back_is_one_move_with_one_reassessment():
    s, e, closing = perfect()
    s = dict(s, majorMoves=['log-roll', 'lift-to-cot', 'load'])
    base = [x for x in e if not x['name'].startswith('move:') and x['name'] != 'ongoing-abc-i']
    moves = [ev(10, 'move:log-roll'), ev(10.2, 'ongoing-abc-i'), ev(10.8, 'move:log-roll'),          # roll, re-check, roll back
             ev(12, 'move:lift-to-cot'), ev(12.3, 'ongoing-abc-i'), ev(12.6, 'move:load'), ev(12.9, 'ongoing-abc-i')]
    rows = engine.score(s, 'pcp', sorted(base + moves, key=lambda x: x['t']), 21 * M, closing=closing)['rows']
    assert not [r for r in rows if r['itemId'] == 'ongoing-abc-i'], rows
    moves = [ev(10, 'move:log-roll'), ev(10.8, 'move:log-roll'),                                      # no re-check anywhere near the roll
             ev(16, 'move:lift-to-cot'), ev(16.3, 'ongoing-abc-i'), ev(16.6, 'move:load'), ev(16.9, 'ongoing-abc-i')]
    rows = engine.score(s, 'pcp', sorted(base + moves, key=lambda x: x['t']), 21 * M, closing=closing)['rows']
    assert [r for r in rows if r['itemId'] == 'ongoing-abc-i']


def test_the_reading_keeps_the_vital_the_candidate_named():
    assert engine.own_words('helen i need check your blood pressure now', 'Helen, I need to check your blood sugar now.') == ''
    assert engine.own_words('b p again', 'BP again?') == 'BP again?'
    assert engine.own_words('what is her sets now', 'What is her SpO2 now?') == 'What is her SpO2 now?'
    assert engine.own_words('can i check her peoples', 'Can I check her pupils?') == 'Can I check her pupils?'


def test_the_examiners_own_line_about_a_detail_is_not_replaced_by_the_vital():
    import main
    asked = [{'name': 'skin-vitals'}]
    keep = main._strip_vital_lines([{'role': 'examiner', 'text': 'Poor turgor - the skin tents slowly when you pinch it.'}], asked, ["Skin's cool, pale, clammy."])
    assert len(keep) == 1                                                                       # skin turgor is not the skin vital said again
    assert main._strip_vital_lines([{'role': 'examiner', 'text': 'Her skin is pale, cool and clammy.'}], asked, ["Skin's cool, pale, clammy."]) == []
    assert main._strip_vital_lines([{'role': 'examiner', 'text': '5.2 millimoles per litre.'}], [{'name': 'blood-glucose'}], ['Blood sugar is 5.2 mmol/L.']) == []
    assert main._strip_vital_lines([{'role': 'patient', 'text': 'I feel sick.'}], asked, ["Skin's cool, pale, clammy."]) == [{'role': 'patient', 'text': 'I feel sick.'}]


def test_a_hand_over_a_wound_is_not_a_hand_over_report():
    for line in ['i put my glove hand over it right now to seal it', 'put your hand over the wound', 'i keep one hand over the hole']:
        assert not engine.REPORT_RX.search(engine.asr_fix(line)) and not engine.HANDOFF_RX.search(engine.asr_fix(line)), line
    for line in ['hand over', 'we arrive at hospital i hand over to the nurse', 'i give the hand over now', 'handover report']:
        assert engine.REPORT_RX.search(line) and engine.HANDOFF_RX.search(line), line


def test_a_vital_named_beside_vital_signs_is_answered_too():
    got = [e['name'] for e in engine.vitals_events(engine.asr_fix('now i do vital signs jordan what is your g c s'), 0, [])]
    assert got == ['blood-pressure', 'pulse', 'respirations', 'gcs']
    assert [e['name'] for e in engine.vitals_events('repeat vitals', 0, [])] == ['blood-pressure', 'pulse', 'respirations']   # nothing extra unless named
    assert engine.vitals_events('do you have a history of high blood sugar', 0, []) == []


def test_lift_then_load_within_a_minute_is_one_sequence():
    s, e, closing = perfect()
    base = [x for x in e if not x['name'].startswith('move:') and x['name'] != 'ongoing-abc-i']
    moves = [ev(12, 'move:lift-to-cot'), ev(12.1, 'ongoing-abc-i'), ev(12.3, 'move:load')]            # lift, re-check, load 13 s later, then vitals
    rows = engine.score(s, 'pcp', sorted(base + moves, key=lambda x: x['t']), 21 * M, closing=closing)['rows']
    assert not [r for r in rows if r['itemId'] == 'ongoing-abc-i'], rows
    moves = [ev(8, 'move:lift-to-cot'), ev(8.2, 'ongoing-abc-i'), ev(12.3, 'move:load')]              # the load four minutes later is its own move
    rows = engine.score(s, 'pcp', sorted(base + moves, key=lambda x: x['t']), 21 * M, closing=closing)['rows']
    assert [r for r in rows if r['itemId'] == 'ongoing-abc-i']


CPAP_SHEET = dict(VOICE_SHEET, drugs=[{'key': 'cpap', 'namesEn': ['CPAP', 'CPAP mask']}, {'key': 'normal-saline', 'namesEn': ['normal saline', 'saline']}])


def test_a_dose_in_her_own_words_counts_during_the_call_when_the_drug_was_just_named():
    prior = [{'t': 538000, 'readings': ['ok sir i am going to put a see pap mask on you now', 'Okay sir, I am going to put a CPAP mask on you now.']}]
    go = lambda line, t=558000, p=prior: [e['name'] for e in engine.context_drug_events(engine.spellings(line), CPAP_SHEET, t, p, set())]
    assert go('i start at 5 centimeters of water at 5 liters per minute') == ['drug:cpap']
    assert go('i will start at 5 centimeters of water') == [] and go('peep valve at 5 centimeters water') == []     # a plan; another device
    assert go('i start at 5 centimeters of water', t=900000) == []                                                 # the drug was named too long ago
    saline = [{'t': 596000, 'readings': ['i v is in normal sailing running', 'IV is in, normal saline running.']}]
    assert go('i run second 500 m l now', t=650000, p=saline) == ['drug:normal-saline']
    assert go('do you want 500 m l', t=650000, p=saline) == []


def test_the_examiner_model_cannot_invent_a_vital_figure():
    import main
    known = {'32', '84', '89', '15', '112'}
    fix = lambda t: (main._no_invented_figures({'role': 'examiner', 'text': t}, known) or {}).get('text')
    assert fix("Breathing's easier now, respiratory rate 24, SpO2 is 94%.") == "Breathing's easier now."
    assert fix("He's breathing 32 times a minute, shallow and laboured.") == "He's breathing 32 times a minute, shallow and laboured."   # the sheet's own figure
    assert fix("Airway's clear, breathing's unchanged, radial pulse is present.") == "Airway's clear, breathing's unchanged, radial pulse is present."
    assert fix('Resps were 24 and SpO2 was 94%.') is None
    assert main._no_invented_figures({'role': 'patient', 'text': 'About 8 out of 10.'}, known)['text'] == 'About 8 out of 10.'


def test_general_health_in_the_words_candidates_use_and_a_distal_pulse_is_not_the_pulse():
    sh = dict(VOICE_SHEET, expected=VOICE_SHEET['expected'] + [
        {'eid': 'E09', 'itemId': 'fe-general-health', 'weight': 5, 'licence': 'both', 'phase': 'fe', 'actionEn': 'FE - General health', 'triggers': []}])
    after_vitals = [{'t': 300000, 'name': 'vitals-set-1-complete', 'eids': []}]
    assert 'fe-general-health' in [e['name'] for e in engine.trigger_events('does she have any other health problems like asthma', sh, 'pcp', 600000, after_vitals)]
    assert 'fe-general-health' in [e['name'] for e in engine.trigger_events('how is your general health have you been sick recently', sh, 'pcp', 600000, after_vitals)]
    assert 'fe-general-health' not in [e['name'] for e in engine.trigger_events('any chest pain', sh, 'pcp', 600000, after_vitals)]
    pulse = [{'t': 0, 'name': 'pulse', 'eids': [], 'quote': 'x', 'components': []}]
    assert engine.guard_model_events(pulse, ['i check the distal pulse and sensation in his right hand'], VOICE_SHEET) == []
    assert [e['name'] for e in engine.guard_model_events(pulse, ['i check his radial pulse rate'], VOICE_SHEET)] == ['pulse']
    assert [e['name'] for e in engine.vitals_events(engine.asr_fix('i reassess his breathing and sets again'), 0, [])] == ['pulse-oximetry']


def test_the_plan_told_to_the_partner_is_not_the_move():
    for line in ['partner get the scoop stretcher ready we load him fast', 'partner we get him on spine board head up 30 degrees and load fast',
                 'before we load him i check a b c', 'i want him on the stretcher soon', 'we will load him when the splint is on']:
        assert engine.move_is_plan(line), line
    for line in ['we load him now lets go', 'partner lets load', 'on 3 we lift', 'we going to lift you to the stretcher now', 'he is on the stretcher',
                 'i will now lift him to the cot now']:
        assert not engine.move_is_plan(line), line
    load = [{'t': 0, 'name': 'move:load', 'eids': [], 'quote': 'we load him fast', 'components': []}]
    assert engine.guard_model_events(load, ['partner get the scoop stretcher ready we load him fast'], sheet()) == []
    assert [e['name'] for e in engine.guard_model_events(load, ['ok partner lets load him to the ambulance now'], sheet())] == ['move:load']
    assert not [e for e in engine.keyword_events('partner get the stretcher ready we load him into the ambulance fast', sheet(), 0, []) if e['name'] == 'move:load']


def test_analgesia_after_a_burn_dressing_is_not_the_fracture_line():
    s, e, closing = perfect('non-rtc')
    s = dict(s, painManagement={'applies': True, 'indicatedForPcp': True, 'realignmentEvent': 'burn-dressed'})
    late = [x for x in e if not x['name'].startswith('drug:') and x['name'] != 'skill-fracture-mgmt'] + [
        ev(11.6, 'burn-dressed'), ev(12.2, 'drug:acetaminophen'), ev(12.3, 'drug:ibuprofen'), ev(12.4, 'drug:entonox')]
    rows = engine.score(s, 'pcp', sorted(late, key=lambda x: x['t']), 21 * M, closing=closing)['rows']
    assert [r['weight'] for r in rows if r['itemId'] == 'pain-management'] == [100]                    # a sheet that says nothing: the fracture rule
    s2 = dict(s, painManagement=dict(s['painManagement'], lateIsDetrimental=False))
    rows = engine.score(s2, 'pcp', sorted(late, key=lambda x: x['t']), 21 * M, closing=closing)['rows']
    assert not [r for r in rows if r['itemId'] == 'pain-management'], rows


def test_the_saturation_is_given_for_what_the_patient_is_on():
    f = lambda text, o2: engine.format_vital({'spo2': text}, 'pulse-oximetry', [], on_oxygen=o2)
    assert f('98% on 15 L NRB', False) == 'SpO2 is 98%.'                                   # "but i had not put oxygen on him yet"
    assert f('98% on 15 L NRB', True) == 'SpO2 is 98% on 15 L NRB.'
    assert f('84% on room air, 89% on 15 L NRB (still 89% with a nasal cannula added at 15 L)', False) == 'SpO2 is 84% on room air.'
    assert f('92% on room air; 96% on 15 L NRB', True) == 'SpO2 is 92% on room air; 96% on 15 L NRB.'
    assert f('94% on CPAP 7.5 cmH2O', True) == 'SpO2 is 94% on CPAP.' and f('96%', None) == 'SpO2 is 96%.'


def test_a_move_at_the_hospital_is_not_a_move_of_the_call():
    s, e, closing = perfect()
    extra = [ev(19.9, 'move:lift-to-cot')]                                                   # "we move him to the e r bed", then the hand-off at 20:00
    extra[0]['quote'] = 'we move him to the e r bed'
    rows = engine.score(s, 'pcp', sorted(e + extra, key=lambda x: x['t']), 22 * M, closing=closing)['rows']
    assert not [r for r in rows if r['itemId'] == 'ongoing-abc-i'], rows
    load = [{'t': 0, 'name': 'move:load', 'eids': [], 'quote': 'x', 'components': []}]
    assert engine.guard_model_events(load, ['we arrive at trauma centre now help me unload the stretcher'], sheet()) == []
    assert engine.move_is_plan('ok we need to get him on the cot now with spine control')    # still what must happen, not the lift


def test_a_pressure_taken_again_on_purpose_counts_even_seconds_later():
    bp = lambda t, q: {'t': t, 'name': 'blood-pressure', 'eids': [], 'quote': q, 'components': []}
    had = [bp(808000, 'what is his b p')]
    log = [{'t': 808000, 'text': 'what is his b p'}, {'t': 834000, 'text': 'what is his b p after the first 500 m l'}]
    got, fresh = engine.merge_events(had, [bp(834000, 'what is his b p after the first 500 m l')], log, 834000, respeak=[])
    assert [e['name'] for e in got] == ['blood-pressure'] and fresh                                  # a new measurement: the next set can unlock
    log[1] = {'t': 834000, 'text': 'sorry what was the b p'}
    rs = []
    got, fresh = engine.merge_events(had, [bp(834000, 'sorry what was the b p')], log, 834000, respeak=rs)
    assert got == [] and [e['name'] for e in rs] == ['blood-pressure']                               # asked to hear it: answered, counted once
    assert engine.vitals_events(engine.asr_fix('we reassess b p and chest after every 500 m l target is systolic 90'), 0, []) == []
    assert [e['name'] for e in engine.vitals_events(engine.asr_fix('i reassess his b p again'), 0, [])] == ['blood-pressure']


def test_onto_the_hospital_bed_is_not_a_move_of_the_call():
    cand = [{'t': 1165000, 'readings': ['we move her to the bed']}]
    events, _ = engine.apply_audit(VOICE_SHEET, 'pcp', [], {'moves': [{'key': 'lift-to-cot', 't': 1165, 'quote': 'we move her to the bed'}]}, cand)
    assert events == []
    cand = [{'t': 600000, 'readings': ['ok we lift her from the bed to the stretcher now']}]
    events, _ = engine.apply_audit(VOICE_SHEET, 'pcp', [], {'moves': [{'key': 'lift-to-cot', 't': 600, 'quote': 'we lift her from the bed to the stretcher now'}]}, cand)
    assert [e['name'] for e in events] == ['move:lift-to-cot']


def test_sending_for_the_equipment_is_not_the_move():
    for line in ['Partner, bring the stair chair and the cot to the bottom of the stairs so we can carry him down.',
                 'partner get the stair chair up here we are carrying him down he is not walking', 'partner bring the stretcher now',
                 'get the cot ready at the door']:
        assert engine.move_is_plan(line), line
    for line in ['we carry him down on the stair chair now', 'ok he is on the stretcher now', 'get him on the cot on 3 1 2 3 lift', 'we lift him to the cot now']:
        assert not engine.move_is_plan(line), line
    chair = [{'t': 0, 'name': 'move:lift-to-cot', 'eids': [], 'quote': 'bring the stair chair and the cot', 'components': []}]
    line = 'Scene is safe. Partner, bring the stair chair and the cot to the bottom of the stairs so we can carry him down.'
    assert engine.guard_model_events(chair, [line], sheet()) == []
