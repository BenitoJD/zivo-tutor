#!/usr/bin/env python3
"""Regression tests for voice-mode repetition bugs.

Covers:
- Listen and chat TTS clients post async text plus language (no legacy GET params).
- Listen plays one continuous whole-reply WAV with transcript segments for captions and seek.
- Spoken review TTS ignores stale responses and stops the previous audio.
- Listen queue fallback stops at the end instead of wrapping modulo.
- Non-streaming chat sentence plans cancel stale/gap/stopped playback.
- Steerable Speech barge-in stops during direct replay/pause, ignores echoed
  reply text, and bounds/backs off recognizer restarts.
- Call Mode repeat cancels main/listen playback and avoids duplicate streams.
"""
import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault('ZIVO_DATABASE_URL', os.environ.get('ZIVO_TEST_DATABASE_URL') or 'postgresql:///zivo_tutor_test')

import history_db
import tutor_app
import tts_cache

ROOT = Path(__file__).resolve().parent


class FakeHandler:
    def __init__(self, path):
        self.path = path
        self.sent = None
        self.headers = {}

    def _send(self, code, body, ctype='application/json', extra_headers=None):
        self.sent = (code, body)


NODE_LOADER = r"""
const fs = require('fs');
const vm = require('vm');
function makeDoc(overrides) {
  const base = {
    readyState: 'loading',
    addEventListener() {}, removeEventListener() {},
    getElementById() { return null; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    createElement() {
      return {
        style: {}, dataset: {},
        classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
        setAttribute() {}, appendChild() {}, addEventListener() {},
        querySelector() { return null; }
      };
    },
    body: {
      classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
      dataset: {}, appendChild() {}
    },
    head: { appendChild() {} },
    hidden: false
  };
  return Object.assign(base, overrides || {});
}
function loadModule(file, injection, setup) {
  let src = fs.readFileSync(file, 'utf8');
  const idx = src.lastIndexOf('})();');
  if (idx < 0) throw new Error('module wrapper not found: ' + file);
  src = src.slice(0, idx) + '\nwindow.__testExports = ' + injection + ';\n' + src.slice(idx);
  const ctx = { readyState: 'loading' };
  ctx.window = ctx;
  ctx.globalThis = ctx;
  ctx.console = console;
  ctx.addEventListener = function () {};
  ctx.document = makeDoc();
  if (setup) setup(ctx);
  vm.createContext(ctx);
  vm.runInContext(src, ctx, { filename: file });
  return ctx;
}
function assert(cond, msg) {
  if (!cond) throw new Error('ASSERT: ' + (msg || 'failed'));
}
const sleep = function (ms) { return new Promise(function (r) { setTimeout(r, ms); }); };
"""


class FrontendVoiceRepetitionTests(unittest.TestCase):
    def _node(self, body):
        node = shutil.which('node')
        if not node:
            self.skipTest('node is not installed')
        script = NODE_LOADER + '\n' + body
        proc = subprocess.run([node, '-e', script], cwd=str(ROOT), capture_output=True, text=True, timeout=30)
        if proc.returncode != 0:
            self.fail('node failed: ' + (proc.stderr or proc.stdout)[:1200])
        lines = [ln for ln in (proc.stdout or '').splitlines() if ln.strip()]
        return json.loads(lines[-1]) if lines else {}

    def test_listen_tts_uses_async_text_and_language(self):
        out = self._node(r"""
const ctx = loadModule('web/features/listen_pipeline.js', '{playListenItem: playListenItem}');
const calls = [];
ctx.listenState = { token: 1, duration: 0, segments: [] };
ctx.listenAudio = { play: function () { return Promise.resolve(); }, pause: function () {}, src: '' };
ctx.window.ZivoEta = {
  ttsAsync: function (payload) {
    calls.push(payload);
    return Promise.resolve({ ok: true, status: 200, data: { ok: true, audio_b64: 'QQ==', audio_sec: 1, speed: 1, text: 'Second part text.', timing: null } });
  }
};
(async function () {
  const pipe = { token: 1, item: { text: 'Second part text.', language: 'en' }, segments: [], index: 0 };
  await ctx.__testExports.playListenItem(pipe, pipe.item, 1, 1);
  assert(calls.length === 1, 'one tts call');
  assert(calls[0].text === 'Second part text.', 'reply text sent');
  assert(calls[0].language === 'en', 'language sent to async tts');
  assert(!('part' in calls[0]) && !('seg' in calls[0]) && !('lang' in calls[0]), 'no legacy params');
  assert(pipe.segments.length === 1 && pipe.segments[0].text === 'Second part text.', 'transcript segments built');
  console.log(JSON.stringify({ ok: true, calls: calls }));
})();
""")
        self.assertTrue(out['ok'])
        self.assertEqual(out['calls'][0]['text'], 'Second part text.')
        self.assertEqual(out['calls'][0]['language'], 'en')

    def test_spoken_review_speech_sequence_cancels_stale(self):
        out = self._node(r"""
const ctx = loadModule('web/features/listen_pipeline.js',
  '{srSpeak: srSpeak, stopSrSpeech: stopSrSpeech, srState: srState}',
  function (c) {
    c.document = makeDoc({ getElementById: function (id) { return id === 'spokenReviewOverlay' ? { hidden: false } : null; } });
  });
const played = [];
const audios = [];
function FakeAudio(src) {
  this.src = src;
  this.paused = false;
  this.removed = false;
  audios.push(this);
  this.play = function () { played.push(src); return Promise.resolve(); };
  this.pause = function () { this.paused = true; };
  this.removeAttribute = function (k) { if (k === 'src') this.removed = true; };
}
ctx.Audio = FakeAudio;
ctx.window.Audio = FakeAudio;
const pending = [];
ctx.window.ZivoEta = {
  ttsAsync: function (payload) {
    return new Promise(function (resolve) { pending.push({ text: payload.text, resolve: resolve }); });
  }
};
function respond(item, b64) {
  item.resolve({ ok: true, status: 200, data: { ok: true, audio_b64: b64 } });
}
(async function () {
  ctx.__testExports.srSpeak('first sentence');
  ctx.__testExports.srSpeak('second sentence');
  respond(pending[0], 'FIRST');
  respond(pending[1], 'SECOND');
  await sleep(10);
  assert(played.length === 1 && played[0].indexOf('SECOND') >= 0, 'stale response must not play');
  assert(ctx.__testExports.srState.audio === audios[0], 'current audio tracked');
  ctx.__testExports.srSpeak('third sentence');
  assert(audios[0].paused === true && audios[0].removed === true, 'previous audio stopped before new speech');
  respond(pending[2], 'THIRD');
  await sleep(10);
  assert(played.length === 2 && played[1].indexOf('THIRD') >= 0, 'third sentence plays');
  ctx.__testExports.srSpeak('fourth sentence');
  ctx.__testExports.stopSrSpeech();
  respond(pending[3], 'FOURTH');
  await sleep(10);
  assert(played.length === 2, 'stopped pending speech must not play');
  console.log(JSON.stringify({ ok: true, played: played, audioCount: audios.length }));
})();
""")
        self.assertEqual(out['audioCount'], 2)
        self.assertTrue(out['played'][-1].endswith('THIRD'))

    def test_chat_sentence_plan_stop_restart_and_listen_chain_no_wrap(self):
        out = self._node(r"""
const ctx = loadModule('web/features/listen_pipeline.js',
  '{playChatSentencePlan: playChatSentencePlan, finishListenChain: finishListenChain}');
const plays = [];
const audio = {
  src: '', onended: null, onerror: null, defaultPlaybackRate: 1, playbackRate: 1,
  paused: true, ended: false, duration: 2, currentTime: 0,
  play: function () { plays.push(this.src); this.paused = false; this.ended = false; return Promise.resolve(); },
  pause: function () { this.paused = true; }
};
ctx.audioEl = audio;
ctx.audioBaseSpeed = 1;
const states = [];
ctx.setState = function (s) { states.push(s); };
ctx.activeAnswerPlay = null;
ctx.answerPlaySeq = 0;
ctx.cancelActiveAnswerPlayback = function () {
  ctx.answerPlaySeq++;
  const a = ctx.activeAnswerPlay;
  ctx.activeAnswerPlay = null;
  if (audio && !audio.paused) audio.pause();
  audio.onended = null;
  audio.onerror = null;
  if (a && typeof a.cancel === 'function') { a.cancel(); return true; }
  return false;
};
const calls = [];
const pending = [];
ctx.window.ZivoEta = {
  ttsAsync: function (payload) {
    calls.push(payload);
    return new Promise(function (resolve) { pending.push({ text: payload.text, payload: payload, resolve: resolve }); });
  }
};
const reveal = { wordCount: 9, startRegion() {}, startReading() {}, complete() {} };
function plan(mid, firstText) {
  return {
    messageId: mid, audio_b64: firstText, speed: 1, voice: 'nora', language: 'en',
    segments: [{ i: 0, text: 'One sentence here.' }, { i: 1, text: 'Two sentence here.' }, { i: 2, text: 'Three sentence here.' }],
    part: 0, timing: null
  };
}
(async function () {
  const p1 = ctx.__testExports.playChatSentencePlan(plan(42, 'AAA'), reveal, 1, function () { return Promise.resolve(); });
  await sleep(1);
  assert(plays.length === 1 && plays[0].indexOf('AAA') >= 0, 'first part plays');
  assert(ctx.activeAnswerPlay && typeof ctx.activeAnswerPlay.cancel === 'function', 'active handle registered');
  assert(calls.length >= 1 && calls[0].text === 'Two sentence here.', 'next part sends its segment text');
  assert(calls.every(function (c) { return c.text !== 'One sentence here.'; }), 'first part is already supplied');
  assert(calls[0].language === 'en' && calls[0].voice === 'nora' && calls[0].speed === 1, 'voice and language preserved');
  assert(!('part' in calls[0]) && !('seg' in calls[0]) && !('lang' in calls[0]), 'no legacy params');
  // Natural end requests part 1; a new reply before it resolves must cancel it.
  audio.ended = true; audio.currentTime = audio.duration; audio.onended();
  await sleep(1);
  const p1Seg = pending.find(function (x) { return x.text === 'Two sentence here.'; });
  const p2 = ctx.__testExports.playChatSentencePlan(plan(43, 'PPP'), reveal, 1, function () { return Promise.resolve(); });
  await sleep(1);
  p1Seg.resolve({ ok: true, status: 200, data: { ok: true, audio_b64: 'OLD1', speed: 1 } });
  await sleep(10);
  assert(plays.indexOf('data:audio/wav;base64,OLD1') < 0, 'stale reply must not play after restart');
  assert(plays[plays.length - 1].indexOf('PPP') >= 0, 'new reply plays');
  // Manual stop during a pending gap must cancel without auto-playing the next part.
  audio.ended = true; audio.currentTime = audio.duration; audio.onended();
  await sleep(1);
  const stoppedPending = pending.filter(function (x) { return x.text === 'Two sentence here.' && x !== p1Seg; });
  ctx.cancelActiveAnswerPlayback();
  stoppedPending.forEach(function (x) {
    x.resolve({ ok: true, status: 200, data: { ok: true, audio_b64: 'STOPPED', speed: 1 } });
  });
  await sleep(10);
  assert(plays.indexOf('data:audio/wav;base64,STOPPED') < 0, 'stopped gap must not play');
  assert(ctx.activeAnswerPlay === null, 'stopped handle cleared');
  // Synthetic onended while paused must not advance to the next sentence.
  plays.length = 0; calls.length = 0; pending.length = 0; states.length = 0;
  ctx.__testExports.playChatSentencePlan(plan(44, 'NM1'), reveal, 1, function () { return Promise.resolve(); });
  await sleep(1);
  audio.paused = true; audio.ended = false;
  const beforeSynth = plays.length;
  audio.onended();
  await sleep(10);
  assert(plays.length === beforeSynth, 'paused stop must not auto-play next sentence');
  assert(states[states.length - 1] === 'idle', 'paused stop settles idle');
  // finishListenChain fallback must stop at queue end instead of wrapping.
  ctx.listenState = { token: 3, playing: true, paused: false, loading: true };
  ctx.listenQueue = [{ title: 'a' }, { title: 'b' }];
  ctx.listenIndex = 1;
  let playedNext = 0;
  ctx.window.listenPlayIndex = function () { playedNext++; };
  ctx.listenOnEnded = function () { throw new Error('boom'); };
  ctx.listenCaption = function () {};
  ctx.__testExports.finishListenChain(3);
  assert(playedNext === 0, 'queue end must not wrap');
  assert(ctx.listenState.playing === false && ctx.listenState.loading === false, 'chain stops cleanly');
  console.log(JSON.stringify({ ok: true, plays: plays, states: states }));
})();
""")
        self.assertTrue(out['ok'])

    def test_steerable_barge_in_guards(self):
        out = self._node(r"""
const timers = [];
let timerId = 0;
const ctx = loadModule('web/features/learning_voice.js',
  '{Strip: Strip, V: V, handleBargeUtterance: handleBargeUtterance, stripStartRec: stripStartRec, startBargeIn: startBargeIn, stripPauseToggle: stripPauseToggle, stripReplayWithTts: stripReplayWithTts, stripNext: stripNext, stopBargeIn: stopBargeIn}',
  function (c) {
    c.setTimeout = function (fn, ms) { const id = ++timerId; timers.push({ id: id, fn: fn, ms: ms, cleared: false }); return id; };
    c.clearTimeout = function (id) { timers.forEach(function (t) { if (t.id === id) t.cleared = true; }); };
    c.document = makeDoc();
  });
const T = ctx.__testExports;
const Strip = T.Strip;
const recs = [];
function FakeRec() { this.aborted = false; this.started = false; recs.push(this); }
FakeRec.prototype.start = function () { this.started = true; };
FakeRec.prototype.abort = function () { this.aborted = true; };
FakeRec.prototype.stop = function () {};
ctx.window.SpeechRecognition = FakeRec;
let asked = 0;
ctx.window.ZivoLearning = { ask: function () { asked++; } };
ctx.window.ZivoEta = { ttsAsync: function (payload) { return Promise.resolve({ ok: true, status: 200, data: { ok: true, audio_b64: 'QUJD', audio_sec: 1, speed: payload.speed || 1 } }); } };
const audio = {
  paused: false, currentTime: 0, duration: 10,
  pause: function () { this.paused = true; },
  play: function () { this.paused = false; return Promise.resolve(); }
};
ctx.audioEl = audio;
ctx.fetch = function () { return new Promise(function () {}); };
ctx.window.fetch = ctx.fetch;
function clearTimers() { timers.forEach(function (t) { t.cleared = true; }); timers.length = 0; }
function arm(sentences) {
  clearTimers();
  recs.length = 0;
  const item = {
    token: ++Strip.seq, meta: {}, sentences: sentences,
    counts: sentences.map(function (s) { return s.split(/\s+/).length; }),
    starts: [0, 1, 2], row: null, manualPaused: false, replayText: '', onAudio: null
  };
  Strip.active = item;
  Strip.rec = null; Strip.recWanted = false; Strip.recBlocked = false;
  Strip.recExhausted = false; Strip.recFailures = 0; Strip.recTimer = 0;
  Strip.directPlaying = false; Strip.directSeq++;
  Strip.lastHeard = ''; Strip.lastAction = ''; Strip.lastActedAt = 0;
  audio.paused = false; audio.currentTime = 1.5;
  return item;
}
function lastRec() { return recs[recs.length - 1]; }

// 1. Direct replay TTS stops barge-in and ignores stale/example utterances.
let item = arm(['For example photosynthesis converts light into sugar.', 'Second sentence.']);
T.startBargeIn(item, { resetBlocked: true, resetFailures: true });
let rec = lastRec();
assert(rec && Strip.rec === rec, 'barge-in rec started');
T.stripReplayWithTts(item, 0, 0.75, 'Replaying...', 'ok', 'fail');
assert(Strip.directPlaying === true, 'direct replay flagged');
assert(Strip.rec === null && Strip.recWanted === false, 'barge-in stopped during direct replay');
assert(rec.aborted === true, 'old recognizer aborted');
const askedBefore = asked;
T.handleBargeUtterance('example');
assert(asked === askedBefore, 'direct replay must not self-trigger example');
assert(timers.filter(function (t) { return !t.cleared; }).length === 0, 'no barge restart timer while direct');

// 2. Echoed reply text is ignored; real bare command still works.
item = arm(['For example photosynthesis converts light into sugar.', 'Second sentence.']);
T.handleBargeUtterance('for example photosynthesis converts light into sugar');
assert(asked === askedBefore, 'echoed reply sentence ignored');
T.handleBargeUtterance('example');
assert(asked === askedBefore + 1, 'legitimate example command works');

// 3. Pause stops barge-in and cancels restarts; resume restarts once.
item = arm(['First sentence here.', 'Second sentence here.']);
T.startBargeIn(item, { resetBlocked: true, resetFailures: true });
rec = lastRec();
const oldOnEnd = rec.onend;
T.stripPauseToggle(true);
assert(item.manualPaused === true && audio.paused === true, 'pause applied');
assert(Strip.rec === null && Strip.recWanted === false && rec.aborted === true, 'pause stops barge-in');
if (oldOnEnd) oldOnEnd();
assert(timers.filter(function (t) { return !t.cleared; }).length === 0, 'paused recognizer does not restart');
const recCountBeforeResume = recs.length;
T.stripPauseToggle(false);
assert(item.manualPaused === false && audio.paused === false, 'resume applied');
assert(Strip.recWanted === true && recs.length === recCountBeforeResume + 1, 'resume restarts barge-in once');

// 4. Recognizer restarts back off and are bounded.
item = arm(['First sentence here.', 'Second sentence here.']);
T.startBargeIn(item, { resetBlocked: true, resetFailures: true });
rec = lastRec();
rec.onerror({ error: 'no-speech' });
rec.onend();
const delays = [];
let guard = 0;
while (guard++ < 30) {
  const next = timers.find(function (t) { return !t.cleared; });
  if (!next) break;
  next.cleared = true;
  delays.push(next.ms);
  next.fn();
  const r = lastRec();
  if (!r || !r.onend) break;
  r.onend();
}
assert(delays.length >= 2 && delays.length <= 6, 'restarts bounded');
for (let i = 1; i < delays.length; i++) assert(delays[i] >= delays[i - 1], 'backoff non-decreasing');
assert(Math.max.apply(null, delays) <= 4000, 'backoff capped');
assert(Strip.recExhausted === true, 'restart budget exhausted');
assert(timers.filter(function (t) { return !t.cleared; }).length === 0, 'no timer after exhaustion');

// 5. Legitimate stop/wait/slower/back commands still work during playback.
item = arm(['First sentence here.', 'Second sentence here.', 'Third sentence here.']);
T.startBargeIn(item, { resetBlocked: true, resetFailures: true });
T.handleBargeUtterance('wait');
assert(item.manualPaused === true && audio.paused === true, 'wait pauses');
assert(Strip.rec === null && Strip.recWanted === false, 'wait stops barge-in');

item = arm(['First sentence here.', 'Second sentence here.', 'Third sentence here.']);
T.handleBargeUtterance('slower');
assert(Strip.directPlaying === true && Strip.rec === null, 'slower triggers direct replay safely');

item = arm(['First sentence here.', 'Second sentence here.', 'Third sentence here.']);
T.handleBargeUtterance('go back one idea');
assert(Strip.directPlaying === true && Strip.rec === null, 'back triggers direct replay safely');

item = arm(['First sentence here.', 'Second sentence here.', 'Third sentence here.']);
T.startBargeIn(item, { resetBlocked: true, resetFailures: true });
T.handleBargeUtterance('stop');
assert(Strip.active === null && Strip.rec === null, 'stop ends strip and barge-in');

// 6. Pause/wait during the inter-sentence gap delegates to the active answer handle.
let handlePaused = 0, handleResumed = 0;
ctx.activeAnswerPlay = {
  pause: function () { handlePaused++; },
  resume: function () { handleResumed++; }
};
item = arm(['First sentence here.', 'Second sentence here.']);
item.manualPaused = false;
audio.paused = true; audio.ended = true;
T.startBargeIn(item, { resetBlocked: true, resetFailures: true });
T.handleBargeUtterance('wait');
assert(handlePaused === 1, 'wait in gap pauses active answer handle');
assert(item.manualPaused === true && Strip.rec === null, 'wait stops barge-in in gap');
T.stripPauseToggle(false);
assert(handleResumed === 1 && item.manualPaused === false, 'resume delegates to active answer handle and restarts barge-in');
// 7. Direct replay and Next during a gap also pause/resume the active handle.
item = arm(['First sentence here.', 'Second sentence here.']);
audio.paused = true; audio.ended = true;
T.stripReplayWithTts(item, 0, 0.75, 'Replaying...', 'ok', 'fail');
assert(handlePaused === 2, 'direct replay pauses active answer handle so pending gap fetch stays held');
assert(item.manualPaused === true && Strip.directPlaying === true, 'direct replay holds playback state');
item = arm(['First sentence here.', 'Second sentence here.']);
audio.paused = true; audio.ended = false; audio.currentTime = 1.5; audio.duration = 10;
const resumedBefore = handleResumed;
T.stripNext(item);
assert(handleResumed === resumedBefore + 1, 'Next resumes through active answer handle');
assert(item.manualPaused === false && Strip.directPlaying === false, 'Next clears pause state');
ctx.activeAnswerPlay = null;

console.log(JSON.stringify({ ok: true, delays: delays, restarts: delays.length }));
""")
        self.assertTrue(out['ok'])

    def test_call_repeat_holds_hands_free_until_audio_ends(self):
        out = self._node(r"""
const ctx = loadModule('web/features/learning_access.js',
  '{callRepeat: callRepeat, setPanel: function (p) { callPanel = p; }, state: function () { return { on: callRepeatOn }; }}',
  function (c) {
    c.setTimeout = function () { return 1; };
    c.clearTimeout = function () {};
    c.document = makeDoc({
      querySelectorAll: function (sel) {
        if (sel.indexOf('#thread .msg.ai') === 0) {
          return [{ hidden: false, classList: { contains: function () { return false; } }, dataset: {},
            querySelector: function (s) { return s === '.ai-text' ? { textContent: 'Held answer.' } : null; } }];
        }
        return [];
      }
    });
  });
function el() {
  return { textContent: '', attrs: {}, disabled: false, isConnected: true,
    setAttribute: function (k, v) { this.attrs[k] = v; }, getAttribute: function (k) { return this.attrs[k]; },
    querySelector: function (s) { return s === '.zl-read-label' ? (this.label || (this.label = { textContent: '' })) : el(); },
    appendChild: function () {}, addEventListener: function () {},
    classList: { add: function () {}, remove: function () {}, contains: function () { return false; } } };
}
const repeatBtn = el(); const statusEl = el();
ctx.__testExports.setPanel({ isConnected: true, querySelector: function (s) {
  if (s === '[data-zl-call="repeat"]') return repeatBtn;
  if (s === '[data-zl-call="status"]') return statusEl;
  return el();
} });
let clears = 0, listens = 0, resolveSpeak = null;
ctx.handsFreeHold = false;
ctx.clearHandsFreeTimer = function () { clears++; };
ctx.maybeHandsFreeListen = function () { listens++; };
ctx.ZivoLearning = {
  stopSpeak: function () {},
  speak: function () { return new Promise(function (r) { resolveSpeak = r; }); }
};
(async function () {
  ctx.__testExports.callRepeat();
  assert(clears >= 1, 'repeat clears pending hands-free timer');
  assert(ctx.handsFreeHold === true, 'repeat holds hands-free while audio plays');
  assert(listens === 0, 'no mic re-arm while repeat audio still plays');
  resolveSpeak(true);
  await sleep(10);
  assert(ctx.handsFreeHold === false, 'hands-free hold released after audio ends');
  assert(listens === 1, 'hands-free re-arms only after repeat audio ends');
  console.log(JSON.stringify({ ok: true, clears: clears, listens: listens }));
})();
""")
        self.assertTrue(out['ok'])
        self.assertEqual(out['listens'], 1)

    def test_call_mode_repeat_cancels_main_audio_and_dedupes(self):
        out = self._node(r"""
const ctx = loadModule('web/features/learning_access.js',
  '{callRepeat: callRepeat, setPanel: function (p) { callPanel = p; }, state: function () { return { on: callRepeatOn, timer: callRepeatTimer }; }, statusText: function () { return callStatusText; }}',
  function (c) {
    c.setTimeout = function () { return 1; };
    c.clearTimeout = function () {};
    c.document = makeDoc({
      querySelectorAll: function (sel) {
        if (sel.indexOf('#thread .msg.ai') === 0) {
          return [{
            hidden: false,
            classList: { contains: function () { return false; } },
            dataset: {},
            querySelector: function (s) { return s === '.ai-text' ? { textContent: 'Last answer text.' } : null; }
          }];
        }
        return [];
      }
    });
  });
function el() {
  return {
    textContent: '', attrs: {}, disabled: false, isConnected: true,
    setAttribute: function (k, v) { this.attrs[k] = v; },
    getAttribute: function (k) { return this.attrs[k]; },
    querySelector: function (s) {
      if (s === '.zl-read-label') return this.label || (this.label = { textContent: '' });
      return el();
    },
    appendChild: function () {}, addEventListener: function () {},
    classList: { add: function () {}, remove: function () {}, contains: function () { return false; } }
  };
}
const repeatBtn = el();
const statusEl = el();
ctx.__testExports.setPanel({
  isConnected: true,
  querySelector: function (s) {
    if (s === '[data-zl-call="repeat"]') return repeatBtn;
    if (s === '[data-zl-call="status"]') return statusEl;
    return el();
  }
});
const order = [];
let speakCalls = 0;
let zlStops = 0;
const mainAudio = { paused: false, pause: function () { this.paused = true; order.push('mainPause'); } };
ctx.audioEl = mainAudio;
ctx.ZivoLearning = {
  speak: function (text) { order.push('speak:' + text); speakCalls++; },
  stopSpeak: function () { zlStops++; order.push('zlStop'); }
};
ctx.stopSpokenPlayback = function () { order.push('stopSpoken'); };
ctx.stopAck = function () { order.push('stopAck'); };
ctx.ZivoListen = { pause: function () { order.push('listenPause'); } };
ctx.ZivoVoice = { stop: function () { order.push('zivoVoiceStop'); } };

ctx.__testExports.callRepeat();
const speakIdx = order.findIndex(function (x) { return x.indexOf('speak:') === 0; });
assert(speakCalls === 1, 'single repeat stream started');
assert(speakIdx > 0 && order.indexOf('stopSpoken') < speakIdx, 'main playback cancelled before repeat');
assert(order.indexOf('listenPause') >= 0 && order.indexOf('listenPause') < speakIdx, 'listen playback cancelled before repeat');
assert(order.indexOf('stopAck') >= 0 && order.indexOf('stopAck') < speakIdx, 'ack cancelled before repeat');
assert(order.indexOf('zivoVoiceStop') >= 0, 'other speech cancelled before repeat');
assert(mainAudio.paused === true, 'main audio element paused');
assert(order[speakIdx] === 'speak:Last answer text.', 'repeat reads last answer');
assert(ctx.__testExports.state().on === true, 'repeat marked active');
assert(repeatBtn.getAttribute('aria-pressed') === 'true', 'repeat button pressed');
assert(repeatBtn.label.textContent === 'Stop repeat', 'repeat button label');
assert(zlStops >= 1, 'ZL speech stopped');

ctx.__testExports.callRepeat();
assert(speakCalls === 1, 'second click must not start a duplicate stream');
assert(ctx.__testExports.state().on === false, 'second click stops repeat');
assert(repeatBtn.getAttribute('aria-pressed') === 'false', 'repeat button released');
assert(repeatBtn.label.textContent === 'Repeat last answer', 'repeat button label restored');

// Unavailable path still reports cleanly and does not claim active repeat.
ctx.ZivoLearning = { stopSpeak: function () {} };
mainAudio.paused = false;
ctx.__testExports.callRepeat();
assert(ctx.__testExports.state().on === false, 'unavailable repeat not active');
assert(ctx.__testExports.statusText() === 'Read aloud is not available right now.', 'unavailable status kept');
assert(mainAudio.paused === true, 'unavailable repeat still cancels main audio');

console.log(JSON.stringify({ ok: true, speakCalls: speakCalls, order: order }));
""")
        self.assertTrue(out['ok'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
