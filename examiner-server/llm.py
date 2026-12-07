# -*- coding: utf-8 -*-
"""Model channel. Primary: cc-vibe (Anthropic-native passthrough). Fallback: official API.

Verified behaviour of cc-vibe (2026-10-11): /v1/messages works with x-api-key,
tool_use + strict schemas pass through, output_config.format and mid-conversation
system messages do NOT, so everything structured goes through tools and engine
notes ride inside the user turn.

Measured 2026-12-07: the relay throttles PER KEY. A key answers in 2-4 s for about twenty requests, then every
request on it queues for 10-50 s until it has rested a few minutes, whatever the prompt size or model; the other
key is unaffected. A spoken station sends a request every few seconds, so:
  - the relay keys take turns (each sees half the requests);
  - a key that answers slowly is rested and the other one is used;
  - a live turn that has waited HEDGE_S is asked again on the other key and the first answer wins.
"""
import concurrent.futures, json, os, time
import anthropic

CHANNELS = []
if os.environ.get('CCVIBE_API_KEY'):
    CHANNELS.append({'name': 'cc-vibe', 'rotate': True, 'client': anthropic.Anthropic(api_key=os.environ['CCVIBE_API_KEY'],
                                                                                      base_url=os.environ.get('CCVIBE_BASE_URL', 'https://cc-vibe.com'),
                                                                                      max_retries=1, timeout=120.0)})
if os.environ.get('CCVIBE_BACKUP_KEY'):   # same relay, second key
    CHANNELS.append({'name': 'cc-vibe-backup', 'rotate': True, 'client': anthropic.Anthropic(api_key=os.environ['CCVIBE_BACKUP_KEY'],
                                                                                             base_url=os.environ.get('CCVIBE_BASE_URL', 'https://cc-vibe.com'),
                                                                                             max_retries=1, timeout=120.0)})
if os.environ.get('ANTHROPIC_API_KEY'):   # last resort only: never part of the rotation
    CHANNELS.append({'name': 'anthropic', 'rotate': False, 'client': anthropic.Anthropic(max_retries=1, timeout=120.0)})

MODEL = os.environ.get('EXAMINER_MODEL', 'claude-opus-5-5')
FINISH_MODEL = os.environ.get('EXAMINER_FINISH_MODEL', MODEL)
SLOW_S = float(os.environ.get('EXAMINER_SLOW_S', '7'))              # a live turn slower than this: the key is being throttled
SLOW_REST_S = float(os.environ.get('EXAMINER_SLOW_REST_S', '150'))  # how long a throttled key is left alone (doubles while it stays slow, 15 min at most)
HEDGE_S = float(os.environ.get('EXAMINER_HEDGE_S', '5'))            # ask the other key after this long (0 = never)
_dead = {}   # channel name -> unix time until which it is skipped (errors, daily limit)
_slow = {}   # channel name -> unix time until which it is avoided (throttled)
_slow_n = {}  # channel name -> how many times in a row it has come back slow
_turn = 0
_pool = concurrent.futures.ThreadPoolExecutor(max_workers=8)


def _daily(e):
    m = str(e).lower()
    return 'daily' in m and 'limit' in m


def _order():
    """Channels to try, best first: rested relay keys taking turns, then throttled ones (longest rested first), then the fallback."""
    global _turn
    now = time.time()
    live = [c for c in CHANNELS if _dead.get(c['name'], 0) <= now]
    fast = [c for c in live if c['rotate'] and _slow.get(c['name'], 0) <= now]
    if len(fast) > 1:
        _turn += 1
        k = _turn % len(fast)
        fast = fast[k:] + fast[:k]
    slow = sorted([c for c in live if c['rotate'] and c not in fast], key=lambda c: _slow.get(c['name'], 0))
    return fast + slow + [c for c in live if not c['rotate']]


def _try(ch, fn, timed):
    """One attempt on one channel. Marks the channel dead (errors) or slow (throttled) for the next calls."""
    t0 = time.time()
    try:
        r = fn(ch['client'])
    except anthropic.AuthenticationError:
        _dead[ch['name']] = time.time() + 600; raise
    except anthropic.RateLimitError as e:
        _dead[ch['name']] = time.time() + (1800 if _daily(e) else 60); raise
    except anthropic.APIStatusError as e:
        if e.status_code >= 500:
            _dead[ch['name']] = time.time() + 30
        elif _daily(e):
            _dead[ch['name']] = time.time() + 1800   # daily quota gone: stop trying this key for half an hour
        raise
    except anthropic.APIConnectionError:
        _dead[ch['name']] = time.time() + 30; raise
    if timed:
        if time.time() - t0 > SLOW_S:
            _mark_slow(ch['name'])
        else:
            _slow_n[ch['name']] = 0
    return r


def _mark_slow(name):
    if _slow.get(name, 0) > time.time():
        return   # already resting (a hedged request reports twice)
    _slow_n[name] = _slow_n.get(name, 0) + 1
    _slow[name] = time.time() + min(900, SLOW_REST_S * 2 ** (_slow_n[name] - 1))


def _call(fn, fast=False):
    """Run fn(client) on the best channel. fast=True is a live turn: slow keys are noted, and a turn that waits
    longer than HEDGE_S is asked again on the next channel - whichever answers first is used."""
    order = _order()
    last = None
    if fast and HEDGE_S > 0 and len(order) > 1:
        first = _pool.submit(_try, order[0], fn, True)
        try:
            return first.result(timeout=HEDGE_S), order[0]['name']
        except concurrent.futures.TimeoutError:
            _mark_slow(order[0]['name'])
            pending = {first: order[0], _pool.submit(_try, order[1], fn, True): order[1]}
            while pending:
                done, _ = concurrent.futures.wait(pending, return_when=concurrent.futures.FIRST_COMPLETED)
                for f in done:
                    ch = pending.pop(f)
                    try:
                        return f.result(), ch['name']
                    except Exception as e:
                        last = e
            order = order[2:]
        except Exception as e:
            last = e
            order = order[1:]
    for ch in order:
        try:
            return _try(ch, fn, fast), ch['name']
        except anthropic.APIError as e:
            last = e
    raise RuntimeError(f'no model channel available: {last}')


def tool_call(system, messages, tool, model=None, max_tokens=2000, fast=False):
    """Ask the model to answer via one tool; returns (input dict, channel, status). The tool is forced, so the answer
    is never prose; if a channel rejects the forced choice the call is repeated without it."""
    def go(client, msgs, forced=False):
        kw = dict(model=model or MODEL, max_tokens=max_tokens, system=system, messages=msgs, tools=[tool])
        if forced:
            kw['tool_choice'] = {'type': 'tool', 'name': tool['name']}
        return client.messages.create(**kw)
    try:
        resp, ch = _call(lambda c: go(c, messages, True), fast)
    except RuntimeError as e:
        if 'tool_choice' not in str(e):
            raise
        resp, ch = _call(lambda c: go(c, messages), fast)
    blocks = [b for b in resp.content if b.type == 'tool_use' and b.name == tool['name']]
    if not blocks and resp.stop_reason != 'refusal':
        nudge = messages + [{'role': 'assistant', 'content': ''.join(b.text for b in resp.content if b.type == 'text') or '(no tool call)'},
                            {'role': 'user', 'content': f'[ENGINE] You must respond by calling the {tool["name"]} tool, nothing else.'}]
        resp, ch = _call(lambda c: go(c, nudge), fast)
        blocks = [b for b in resp.content if b.type == 'tool_use' and b.name == tool['name']]
    if resp.stop_reason == 'refusal':
        return None, ch, 'refusal'
    if not blocks:
        return None, ch, 'no-tool'
    inp = blocks[0].input
    if isinstance(inp, str):
        inp = json.loads(inp)
    return inp, ch, 'ok'
