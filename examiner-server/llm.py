# -*- coding: utf-8 -*-
"""Model channel. Primary: cc-vibe (Anthropic-native passthrough). Fallback: official API.

Verified behaviour of cc-vibe (2026-10-11): /v1/messages works with x-api-key,
tool_use + strict schemas pass through, output_config.format and mid-conversation
system messages do NOT, so everything structured goes through tools and engine
notes ride inside the user turn.

The channels are tried in the order they are configured, and that is the whole policy: main key, then the second
key, then the official API. A channel is skipped only while it is known to be down (bad key, daily allowance used
up, server errors, no connection). Measured 2026-12-07/08, and the reason nothing cleverer is done:
  - the main key is a flat daily allowance with prompt-cache reads (about 0.02 a turn) and stayed at ~3 s a turn
    through 2,000+ requests in a day, seven stations at once;
  - the second key is pay-per-use at about three times the rate, never gets a cache read (about 0.14 a turn), and
    is throttled hard: about twenty quick answers, then 10-50 s each until it has rested a few minutes;
  - taking turns between the keys, or asking the second key whenever the main one is a little slow ("hedging"), made
    everything worse: the second key's queued requests slowed the main key's answers from 3 s to 10-25 s.
"""
import json, os, time
import anthropic

CHANNELS = []
if os.environ.get('CCVIBE_API_KEY'):
    CHANNELS.append({'name': 'cc-vibe', 'client': anthropic.Anthropic(api_key=os.environ['CCVIBE_API_KEY'],
                                                                      base_url=os.environ.get('CCVIBE_BASE_URL', 'https://cc-vibe.com'),
                                                                      max_retries=1, timeout=120.0)})
if os.environ.get('CCVIBE_BACKUP_KEY'):   # same relay, second key: only when the main key is down
    CHANNELS.append({'name': 'cc-vibe-backup', 'client': anthropic.Anthropic(api_key=os.environ['CCVIBE_BACKUP_KEY'],
                                                                             base_url=os.environ.get('CCVIBE_BASE_URL', 'https://cc-vibe.com'),
                                                                             max_retries=1, timeout=120.0)})
if os.environ.get('ANTHROPIC_API_KEY'):   # last resort only
    CHANNELS.append({'name': 'anthropic', 'client': anthropic.Anthropic(max_retries=1, timeout=120.0)})

MODEL = os.environ.get('EXAMINER_MODEL', 'claude-opus-5-5')
FINISH_MODEL = os.environ.get('EXAMINER_FINISH_MODEL', MODEL)
_dead = {}   # channel name -> unix time until which it is skipped


def _daily(e):
    m = str(e).lower()
    return 'daily' in m and 'limit' in m


def _try(ch, fn):
    """One attempt on one channel. A failure marks the channel as down for a while, so the next calls go straight to the next one."""
    try:
        return fn(ch['client'])
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):   # bad key, or its plan has run out (403 SUBSCRIPTION_NOT_FOUND)
        _dead[ch['name']] = time.time() + 600; raise
    except anthropic.RateLimitError as e:
        _dead[ch['name']] = time.time() + (1800 if _daily(e) else 60); raise
    except anthropic.APIStatusError as e:
        if e.status_code >= 500:
            _dead[ch['name']] = time.time() + 30
        elif _daily(e):
            _dead[ch['name']] = time.time() + 1800   # daily allowance gone: stop trying this key for half an hour
        raise
    except anthropic.APIConnectionError:
        _dead[ch['name']] = time.time() + 30; raise


def _call(fn):
    """Run fn(client) on the first channel that is up; on an error, on the next one."""
    now = time.time()
    last = None
    for ch in [c for c in CHANNELS if _dead.get(c['name'], 0) <= now] or CHANNELS:   # everything marked down: try them all anyway
        try:
            return _try(ch, fn), ch['name']
        except anthropic.APIError as e:
            last = e
    raise RuntimeError(f'no model channel available: {last}')


def tool_call(system, messages, tool, model=None, max_tokens=2000, fast=False):
    """Ask the model to answer via one tool; returns (input dict, channel, status). The tool is forced, so the answer
    is never prose; if a channel rejects the forced choice the call is repeated without it.
    (`fast` marks a live turn; it is accepted for the callers' sake and changes nothing - see the note at the top.)"""
    def go(client, msgs, forced=False):
        kw = dict(model=model or MODEL, max_tokens=max_tokens, system=system, messages=msgs, tools=[tool])
        if forced:
            kw['tool_choice'] = {'type': 'tool', 'name': tool['name']}
        return client.messages.create(**kw)
    try:
        resp, ch = _call(lambda c: go(c, messages, True))
    except RuntimeError as e:
        if 'tool_choice' not in str(e):
            raise
        resp, ch = _call(lambda c: go(c, messages))
    blocks = [b for b in resp.content if b.type == 'tool_use' and b.name == tool['name']]
    if not blocks and resp.stop_reason != 'refusal':
        nudge = messages + [{'role': 'assistant', 'content': ''.join(b.text for b in resp.content if b.type == 'text') or '(no tool call)'},
                            {'role': 'user', 'content': f'[ENGINE] You must respond by calling the {tool["name"]} tool, nothing else.'}]
        resp, ch = _call(lambda c: go(c, nudge))
        blocks = [b for b in resp.content if b.type == 'tool_use' and b.name == tool['name']]
    if resp.stop_reason == 'refusal':
        return None, ch, 'refusal'
    if not blocks:
        return None, ch, 'no-tool'
    inp = blocks[0].input
    if isinstance(inp, str):
        inp = json.loads(inp)
    return inp, ch, 'ok'
