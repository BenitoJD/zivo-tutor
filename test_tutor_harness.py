#!/usr/bin/env python3
"""Unit tests for the Pi tutor harness contract (no live Pi process or provider calls).

A fake subprocess feeds real RPC-shaped JSONL events so these tests pin down:
  * the Pi command line (--no-builtin-tools plus the explicit zivo-research extension);
  * env hand-off for the keyless helper scripts and per-turn attachments file;
  * tool_execution_start/end -> progress trace events + sources/tool call results;
  * usage accumulation, error paths and the extension's safety wording.
"""
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import tutor_harness as th

ROOT = Path(__file__).resolve().parent


class FakeStdin:
    def __init__(self):
        self.lines = []
        self.closed = False

    def write(self, data):
        self.lines.append(data.decode('utf-8') if isinstance(data, (bytes, bytearray)) else str(data))

    def flush(self):
        pass

    def close(self):
        self.closed = True


class FakeProc:
    def __init__(self, events, rc=0):
        payload = ''.join(json.dumps(e, ensure_ascii=False) + '\n' for e in events).encode('utf-8')
        self.stdout = io.BytesIO(payload)
        self.stderr = io.BytesIO(b'')
        self.stdin = FakeStdin()
        self.pid = 4242
        self.returncode = rc
        self._rc = rc
        self.killed = False

    def wait(self, timeout=None):
        return self._rc

    def poll(self):
        return self._rc

    def terminate(self):
        self.killed = True

    def kill(self):
        self.killed = True


def usage(input_=10, output=5, cache_read=20, cache_write=0, reasoning=2, total=35, cost=0.001):
    return {'input': input_, 'output': output, 'cacheRead': cache_read, 'cacheWrite': cache_write,
            'reasoning': reasoning, 'totalTokens': total, 'cost': {'total': cost}}


def text_message_end(text, usage_obj=None, stop='stop', error=None):
    msg = {'role': 'assistant', 'stopReason': stop,
           'content': [{'type': 'text', 'text': text}] if text is not None else [{'type': 'thinking', 'thinking': 'hidden'}],
           'usage': usage_obj or usage()}
    if error:
        msg['errorMessage'] = error
    return {'type': 'message_end', 'message': msg}


def tool_call_message_end(name, args, call_id='tc1'):
    return {'type': 'message_end', 'message': {
        'role': 'assistant', 'stopReason': 'toolUse', 'usage': usage(),
        'content': [{'type': 'toolCall', 'id': call_id, 'name': name, 'arguments': args}]}}


def web_stream(query='latest node lts', urls=None):
    sources = [
        {'n': 1, 'title': 'Node.js Releases', 'url': 'https://nodejs.org/en/about/previous-releases', 'site': 'nodejs.org',
         'published': '2026-10-29', 'fetched': True, 'chars': 2734, 'excerpted': False},
        {'n': 2, 'title': 'Node.js - Wikipedia', 'url': 'https://en.wikipedia.org/wiki/Node.js', 'site': 'en.wikipedia.org',
         'published': '2026-12-09', 'fetched': True, 'chars': 18000, 'excerpted': True},
        {'n': 2, 'title': 'Duplicate copy', 'url': 'https://nodejs.org/en/about/previous-releases#top', 'site': 'nodejs.org'},
        {'n': 3, 'title': 'Script', 'url': 'javascript:alert(1)', 'site': 'evil'},
    ]
    return [
        {'type': 'response', 'id': 'prompt', 'command': 'prompt', 'success': True},
        {'type': 'agent_start'},
        {'type': 'message_start', 'message': {'role': 'assistant'}},
        {'type': 'message_update', 'assistantMessageEvent': {'type': 'thinking_start'}},
        {'type': 'message_update', 'assistantMessageEvent': {'type': 'thinking_delta', 'delta': 'I should check the live web. '}},
        {'type': 'message_update', 'assistantMessageEvent': {'type': 'toolcall_start'}},
        {'type': 'message_update', 'assistantMessageEvent': {'type': 'toolcall_end'}},
        tool_call_message_end('web_research', {'query': query, 'urls': urls or []}),
        {'type': 'tool_execution_start', 'toolCallId': 'tc1', 'toolName': 'web_research',
         'args': {'query': query, 'urls': urls or ['https://nodejs.org/en/']}},
        {'type': 'tool_execution_end', 'toolCallId': 'tc1', 'toolName': 'web_research', 'isError': False, 'durationMs': 1234,
         'result': {'content': [{'type': 'text', 'text': 'evidence brief'}],
                    'details': {'ok': True, 'query': query, 'engine': 'bing+searx', 'pages_read': 2, 'elapsed': 1.3,
                                'sources': sources, 'errors': []}}},
        {'type': 'message_start', 'message': {'role': 'assistant'}},
        {'type': 'message_update', 'assistantMessageEvent': {'type': 'thinking_start'}},
        {'type': 'message_update', 'assistantMessageEvent': {'type': 'thinking_delta', 'delta': 'Now I can answer.'}},
        {'type': 'message_update', 'assistantMessageEvent': {'type': 'text_start'}},
        {'type': 'message_update', 'assistantMessageEvent': {'type': 'text_delta', 'delta': 'Node 26 is the latest LTS.'}},
        text_message_end('Node 26 is the latest LTS.', usage(10, 7, 30, 0, 3, 47, 0.0005)),
        {'type': 'agent_settled', 'aborted': False},
    ]


class HarnessTestBase(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.td = Path(self._td.name)
        self.system_file = self.td / 'system.md'
        self.system_file.write_text('Tutor policy text long enough to satisfy the harness check.', encoding='utf-8')
        self.work = self.td / 'work'
        self.sessions = self.work / 'sessions'
        self.patches = [
            mock.patch.object(th, 'TUTOR_WORK', self.work),
            mock.patch.object(th, 'TUTOR_SESSIONS', self.sessions),
            mock.patch.object(th, 'SYSTEM_FILE', self.system_file),
            mock.patch.object(th, 'pi_tutor_available', return_value=True),
            mock.patch.object(th, '_api_key', return_value='test-key'),
            mock.patch.object(th, '_record_pi_usage'),
            mock.patch.object(th.llm_models, 'active_selection',
                              return_value={'provider': 'amr-link', 'model': 'deepseek-v4.1-flash-eco-1214'}),
        ]
        for p in self.patches:
            p.start()
        self.popens = []

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self._td.cleanup()

    def run_with(self, events, rc=0, **kwargs):
        captured = {}

        def fake_popen(cmd, **kw):
            captured['cmd'] = list(cmd)
            captured['env'] = dict(kw.get('env') or {})
            captured['cwd'] = kw.get('cwd')
            proc = FakeProc(events, rc=rc)
            captured['proc'] = proc
            self.popens.append(proc)
            return proc

        progress = []
        kwargs.setdefault('thinking', 'low')
        with mock.patch.object(th.subprocess, 'Popen', side_effect=fake_popen):
            result = th.run_tutor_turn('unit-sess-' + str(time.time()), 'hello learner', on_progress=progress.append, **kwargs)
        return result, captured, progress


class CommandAndEnvTests(HarnessTestBase):
    def test_command_and_env_wire_extension_without_builtin_tools(self):
        result, cap, progress = self.run_with(web_stream())
        cmd = cap['cmd']
        self.assertIn('--no-builtin-tools', cmd)
        self.assertNotIn('--no-tools', cmd)
        self.assertEqual(cmd.count('-e'), 3)
        self.assertEqual(cmd[cmd.index('-e') + 1], str(th.EXTENSION_FILE))
        self.assertEqual(cmd[cmd.index('-e', cmd.index('-e') + 1) + 1], str(th.MEMORY_EXTENSION_FILE))
        self.assertEqual(cmd[cmd.index('-e', cmd.index('-e', cmd.index('-e') + 1) + 1) + 1], str(th.TOOLS_EXTENSION_FILE))
        spool = cap['env'].get('ZIVO_MEMORY_SPOOL', '')
        self.assertTrue(spool.endswith('.jsonl'))
        self.assertFalse(th.os.path.exists(spool))
        self.assertIn('--no-extensions', cmd)
        self.assertIn('--no-mcp', cmd)
        self.assertIn('--no-skills', cmd)
        self.assertEqual(cmd[cmd.index('--thinking') + 1], 'low')
        self.assertEqual(cmd[cmd.index('--system-prompt') + 1], str(self.system_file))
        self.assertEqual(cap['env']['AMR_LINK_API_KEY'], 'test-key')
        self.assertEqual(cap['env']['PI_CACHE_RETENTION'], 'long')
        self.assertNotIn('OPENCODE_API_KEY', cap['env'])
        self.assertNotIn('CMD_API_KEY', cap['env'])
        self.assertEqual(cap['env']['ZIVO_REPO_ROOT'], str(th.TUTOR_REPO_ROOT))
        self.assertEqual(cap['env']['ZIVO_PYTHON'], str(th.TUTOR_PYTHON))
        self.assertNotIn('ZIVO_ATTACHMENTS_FILE', cap['env'])
        self.assertNotIn('ZIVO_WEB_RESEARCH', cap['env'])
        self.assertEqual(cap['cwd'], str(self.work))
        lines = [json.loads(x) for x in cap['proc'].stdin.lines]
        self.assertEqual(lines[0], {'id': 'autocompact', 'type': 'set_auto_compaction', 'enabled': True})
        self.assertEqual(lines[1], {'id': 'think', 'type': 'set_thinking_level', 'level': 'low'})
        self.assertEqual(lines[2], {'id': 'prompt', 'type': 'prompt', 'message': 'hello learner'})
        self.assertTrue(cap['proc'].stdin.closed)
        self.assertTrue(th.EXTENSION_FILE.exists())
        self.assertEqual(result['text'], 'Node 26 is the latest LTS.')
        self.assertEqual(result['memory_updates'], {'profile': {}, 'memories': []})

    def test_attachments_file_and_disabled_web_flag_reach_the_child_env(self):
        att = self.td / 'attachments-unit.json'
        att.write_text(json.dumps({'files': [{'filename': 'handbook.pdf', 'text': 'Override code ZEBRA-4417'}]}), encoding='utf-8')
        events = [
            {'type': 'response', 'id': 'prompt', 'command': 'prompt', 'success': True},
            {'type': 'tool_execution_start', 'toolCallId': 'sd1', 'toolName': 'search_documents',
             'args': {'query': 'override code', 'attachment': 'handbook.pdf', 'top_k': 6}},
            {'type': 'tool_execution_end', 'toolCallId': 'sd1', 'toolName': 'search_documents', 'isError': False, 'durationMs': 45,
             'result': {'content': [{'type': 'text', 'text': 'Document search results'}],
                        'details': {'ok': True, 'query': 'override code', 'match_count': 3, 'files_searched': 1,
                                    'matches': [{'filename': 'handbook.pdf', 'passage': 1}, {'filename': 'handbook.pdf', 'passage': 2},
                                                {'filename': 'other.txt', 'passage': 4}]}}},
            {'type': 'message_start', 'message': {'role': 'assistant'}},
            {'type': 'message_update', 'assistantMessageEvent': {'type': 'text_start'}},
            text_message_end('The override code is ZEBRA-4417.'),
            {'type': 'agent_settled', 'aborted': False},
        ]
        result, cap, progress = self.run_with(events, attachments_file=str(att), web_research=False)
        self.assertEqual(cap['env']['ZIVO_ATTACHMENTS_FILE'], str(att))
        self.assertEqual(cap['env']['ZIVO_WEB_RESEARCH'], '0')
        starts = [e for e in progress if e.get('type') == 'tool_start']
        ends = [e for e in progress if e.get('type') == 'tool_end']
        self.assertEqual(starts[0]['name'], 'search_documents')
        self.assertEqual(starts[0]['args']['query'], 'override code')
        self.assertEqual(ends[0]['name'], 'search_documents')
        self.assertTrue(ends[0]['ok'])
        self.assertEqual(ends[0]['match_count'], 3)
        self.assertEqual(ends[0]['files'], ['handbook.pdf', 'other.txt'])
        self.assertEqual(ends[0]['files_searched'], 1)
        self.assertEqual(result['tools_used'], ['search_documents'])
        self.assertEqual(result['tool_calls'][0]['name'], 'search_documents')
        self.assertTrue(result['tool_calls'][0]['ok'])
        # A missing attachment path is never handed to the child.
        _, cap2, _ = self.run_with([
            {'type': 'response', 'id': 'prompt', 'command': 'prompt', 'success': True},
            text_message_end('Plain answer.'),
            {'type': 'agent_settled', 'aborted': False},
        ], attachments_file=str(self.td / 'missing.json'))
        self.assertNotIn('ZIVO_ATTACHMENTS_FILE', cap2['env'])

    def test_extension_definition_carries_policy_and_safety_wording(self):
        src = th.EXTENSION_FILE.read_text(encoding='utf-8')
        for needle in ('name: "web_research"', 'name: "search_documents"', 'promptSnippet', 'promptGuidelines',
                       'ATTACHMENTS_FILE', 'existsSync(ATTACHMENTS_FILE)', 'ZIVO_WEB_RESEARCH', 'ZIVO_REPO_ROOT',
                       'never invent URLs', 'Attached documents always come first', 'no embedding index',
                       'max_pages', 'top_k', 'web_research.py', 'doc_retrieval.py', 'pi.exec'):
            self.assertIn(needle, src, needle)
        self.assertNotIn('--no-tools', (ROOT / 'tutor_harness.py').read_text(encoding='utf-8').split('def _run_tutor_turn_locked')[1][:1400])


class MemoryExtensionTests(HarnessTestBase):
    def test_memory_extension_definition_has_both_tools_and_spool(self):
        src = th.MEMORY_EXTENSION_FILE.read_text(encoding='utf-8')
        for needle in ('name: "remember_learner"', 'name: "get_current_datetime"', 'ZIVO_MEMORY_SPOOL',
                       'appendFileSync', 'get_current_datetime', 'remember_learner', 'promptGuidelines',
                       'Never save passwords', 'timezone', 'utcOffset'):
            self.assertIn(needle, src, needle)

    def test_remember_learner_spool_entries_reach_result_and_file_is_removed(self):
        captured = {}
        done_events = [
            {'type': 'response', 'id': 'prompt', 'command': 'prompt', 'success': True},
            text_message_end('Saved.'),
            {'type': 'agent_settled', 'aborted': False},
        ]

        def fake_popen(cmd, **kw):
            env = kw.get('env') or {}
            spool = env.get('ZIVO_MEMORY_SPOOL')
            captured['spool'] = spool
            with open(spool, 'a', encoding='utf-8') as fh:
                fh.write(json.dumps({'type': 'profile', 'name': '  Benito ', 'location': 'Pune', 'profession': '', 'about': 'x' * 900}) + '\n')
                fh.write(json.dumps({'type': 'profile', 'location': 'Mumbai'}) + '\n')
                fh.write(json.dumps({'type': 'memory', 'text': 'Prefers short answers with one example.', 'kind': 'preference'}) + '\n')
                fh.write(json.dumps({'type': 'memory', 'text': 'Uses ' + chr(0x2014) + ' dashes', 'kind': 'weird'}) + '\n')
                fh.write('not json at all\n')
                fh.write(json.dumps({'type': 'memory', 'text': '   '}) + '\n')
                fh.write(json.dumps({'type': 'other', 'name': 'Ignored'}) + '\n')
            proc = FakeProc(done_events, rc=0)
            captured['proc'] = proc
            return proc

        events = [
            {'type': 'response', 'id': 'prompt', 'command': 'prompt', 'success': True},
            text_message_end('Saved.'),
            {'type': 'agent_settled', 'aborted': False},
        ]
        with mock.patch.object(th.subprocess, 'Popen', side_effect=lambda cmd, **kw: fake_popen(cmd, **kw)):
            result = th.run_tutor_turn('unit-sess-memory', 'Hi, I am Benito', thinking='low')
        self.assertEqual(result['text'], 'Saved.')
        upd = result['memory_updates']
        self.assertEqual(upd['profile']['name'], 'Benito')
        self.assertEqual(upd['profile']['location'], 'Mumbai')
        self.assertNotIn('profession', upd['profile'])
        self.assertEqual(len(upd['profile']['about']), 800)
        self.assertEqual(upd['memories'][0], {'text': 'Prefers short answers with one example.', 'kind': 'preference'})
        self.assertEqual(upd['memories'][1], {'text': 'Uses - dashes', 'kind': 'fact'})
        self.assertEqual(len(upd['memories']), 2)
        self.assertFalse(os.path.exists(captured['spool']))

    def test_read_memory_spool_handles_missing_and_caps_entries(self):
        self.assertEqual(th._read_memory_spool(None), {'profile': {}, 'memories': []})
        self.assertEqual(th._read_memory_spool(str(self.td / 'missing.jsonl')), {'profile': {}, 'memories': []})
        f = self.td / 'spool.jsonl'
        lines = [json.dumps({'type': 'memory', 'text': 'Fact %d' % i}) for i in range(15)]
        lines.append(json.dumps({'type': 'profile', 'name': 'A' * 120}))
        f.write_text('\n'.join(lines), encoding='utf-8')
        out = th._read_memory_spool(str(f))
        self.assertEqual(len(out['memories']), 10)
        self.assertEqual(len(out['profile']['name']), 80)


class EventCollectionTests(HarnessTestBase):
    def test_tool_events_stream_to_progress_and_sources_are_clean(self):
        result, cap, progress = self.run_with(web_stream())
        kinds = [(e.get('type'), e.get('phase') or e.get('name')) for e in progress if e.get('type') != 'answer']
        self.assertEqual(kinds, [('phase', 'thinking'), ('thinking', None), ('tool_start', 'web_research'),
                                 ('tool_end', 'web_research'), ('phase', 'thinking'), ('thinking', None), ('phase', 'writing')])
        delta = [e for e in progress if e.get('type') == 'thinking'][0]['delta']
        self.assertEqual(delta, 'I should check the live web. ')
        end = [e for e in progress if e.get('type') == 'tool_end'][0]
        self.assertTrue(end['ok'])
        self.assertEqual(end['query'], 'latest node lts')
        self.assertEqual(end['pages_read'], 2)
        self.assertEqual(end['sites'], ['nodejs.org', 'en.wikipedia.org'])
        self.assertEqual(end['urls'], ['https://nodejs.org/en/'])
        self.assertEqual(end['seconds'], 1.3)
        # Sources are deduplicated (fragment duplicate dropped), unsafe URLs dropped and renumbered.
        self.assertEqual([s['n'] for s in result['sources']], [1, 2])
        self.assertEqual([s['url'] for s in result['sources']], ['https://nodejs.org/en/about/previous-releases', 'https://en.wikipedia.org/wiki/Node.js'])
        self.assertEqual(result['sources'][0]['title'], 'Node.js Releases')
        self.assertEqual(result['sources'][0]['published'], '2026-10-29')
        self.assertTrue(result['sources'][1]['excerpted'])
        self.assertEqual(result['tools_used'], ['web_research'])
        self.assertEqual(len(result['tool_calls']), 1)
        self.assertEqual(result['tool_calls'][0]['name'], 'web_research')
        self.assertTrue(result['tool_calls'][0]['ok'])
        self.assertEqual(result['tool_calls'][0]['args']['query'], 'latest node lts')
        # Usage accumulates across the tool loop's assistant messages.
        self.assertEqual(result['usage']['input'], 20)
        self.assertEqual(result['usage']['output'], 12)
        self.assertEqual(result['usage']['cacheRead'], 50)
        self.assertEqual(result['usage']['reasoning'], 5)
        self.assertAlmostEqual(result['usage']['cost']['total'], 0.0015, places=8)
        self.assertEqual(result['first_sec'] is not None, True)
        self.assertEqual(result['stop_reason'], 'stop')

    def test_failed_tool_is_marked_and_does_not_crash(self):
        events = [
            {'type': 'response', 'id': 'prompt', 'command': 'prompt', 'success': True},
            {'type': 'tool_execution_start', 'toolCallId': 'w1', 'toolName': 'web_research', 'args': {'query': 'obscure thing'}},
            {'type': 'tool_execution_end', 'toolCallId': 'w1', 'toolName': 'web_research', 'isError': False, 'result': {
                'content': [{'type': 'text', 'text': 'Web research failed'}],
                'details': {'ok': False, 'error': 'No web results found', 'pages_read': 0, 'sources': []}}},
            # An end without a recorded start falls back gracefully.
            {'type': 'tool_execution_end', 'toolCallId': 'orphan', 'toolName': 'web_research', 'isError': True, 'result': {}},
            {'type': 'message_start', 'message': {'role': 'assistant'}},
            text_message_end('I could not check the web, so here is what I know.'),
            {'type': 'agent_settled', 'aborted': False},
        ]
        result, _, progress = self.run_with(events)
        ends = [e for e in progress if e.get('type') == 'tool_end']
        self.assertEqual(len(ends), 2)
        self.assertFalse(ends[0]['ok'])
        self.assertEqual(ends[0]['error'], 'No web results found')
        self.assertEqual(ends[0]['pages_read'], 0)
        self.assertFalse(ends[1]['ok'])
        self.assertEqual(result['sources'], [])
        self.assertEqual(result['tools_used'], ['web_research'])
        self.assertEqual([c['ok'] for c in result['tool_calls']], [False, False])
        self.assertEqual(result['text'], 'I could not check the web, so here is what I know.')

    def test_clean_sources_validation_rules(self):
        self.assertEqual(th._clean_sources(None), [])
        self.assertEqual(th._clean_sources('nope'), [])
        long_title = 'A' * 400
        raw = [{'title': long_title, 'url': 'https://example.com/a', 'site': 'S' * 200, 'chars': 'not-a-number'},
               {'url': 'http://example.com/b'}, {'url': 'https://example.com/a#frag'}, {'url': 'ftp://example.com/c'}, 7]
        out = th._clean_sources(raw)
        self.assertEqual(len(out), 2)
        self.assertEqual([o['n'] for o in out], [1, 2])
        self.assertLessEqual(len(out[0]['title']), 200)
        self.assertLessEqual(len(out[0]['site']), 120)
        self.assertEqual(out[0]['chars'], 0)
        self.assertTrue(out[0]['fetched'])
        self.assertEqual(out[1]['title'], 'http://example.com/b')
        many = [{'title': 'T%d' % i, 'url': 'https://example.com/%d' % i} for i in range(40)]
        self.assertEqual(len(th._clean_sources(many)), 24)


class CompactionTests(HarnessTestBase):
    def test_compaction_settings_read_agent_settings_and_env_override(self):
        agent = self.td / 'agent-custom'
        agent.mkdir()
        (agent / 'settings.json').write_text(json.dumps({'compaction': {'enabled': True, 'reserveTokens': 900000, 'keepRecentTokens': 1234}}), encoding='utf-8')
        with mock.patch.object(th, 'AGENT_DIR', agent):
            cfg = th.compaction_settings()
            self.assertEqual(cfg['enabled'], True)
            self.assertEqual(cfg['reserve_tokens'], 900000)
            self.assertEqual(cfg['keep_recent_tokens'], 1234)
            self.assertEqual(cfg['source'], str(agent / 'settings.json'))
            with mock.patch.dict(os.environ, {'ZIVO_AUTO_COMPACT': '0'}):
                self.assertFalse(th.compaction_settings()['enabled'])
        # Tracked tutor settings declare auto-compaction for the 1M-token model.
        tracked = json.loads((ROOT / 'harness' / 'agent' / 'settings.json').read_text(encoding='utf-8'))
        self.assertTrue(tracked['compaction']['enabled'])
        self.assertEqual(tracked['compaction']['reserveTokens'], th.DEFAULT_COMPACT_RESERVE)
        self.assertEqual(tracked['compaction']['keepRecentTokens'], th.DEFAULT_COMPACT_KEEP_RECENT)
        self.assertGreater(tracked['compaction']['reserveTokens'], 0)
        self.assertLess(tracked['compaction']['reserveTokens'], 1000000)
        # Missing or malformed settings fall back to the tutor defaults.
        (agent / 'settings.json').write_text('{not json', encoding='utf-8')
        with mock.patch.object(th, 'AGENT_DIR', agent):
            cfg2 = th.compaction_settings()
            self.assertTrue(cfg2['enabled'])
            self.assertEqual(cfg2['reserve_tokens'], th.DEFAULT_COMPACT_RESERVE)
            self.assertEqual(cfg2['source'], 'defaults')
        (agent / 'settings.json').write_text(json.dumps({'compaction': {'enabled': False, 'reserveTokens': -5}}), encoding='utf-8')
        with mock.patch.object(th, 'AGENT_DIR', agent):
            cfg3 = th.compaction_settings()
            self.assertFalse(cfg3['enabled'])
            self.assertEqual(cfg3['reserve_tokens'], th.DEFAULT_COMPACT_RESERVE)

    def test_auto_compaction_command_can_be_disabled_by_env(self):
        events = [
            {'type': 'response', 'id': 'prompt', 'command': 'prompt', 'success': True},
            text_message_end('Plain answer.'),
            {'type': 'agent_settled', 'aborted': False},
        ]
        with mock.patch.dict(os.environ, {'ZIVO_AUTO_COMPACT': '0'}):
            result, cap, _ = self.run_with(events)
        lines = [json.loads(x) for x in cap['proc'].stdin.lines]
        self.assertEqual(lines[0], {'id': 'autocompact', 'type': 'set_auto_compaction', 'enabled': False})
        self.assertFalse(result['auto_compaction'])
        self.assertEqual(result['compactions'], [])

    def test_compaction_events_emit_progress_add_usage_and_record_result(self):
        events = [
            {'type': 'compaction_start', 'reason': 'threshold'},
            {'type': 'compaction_end', 'reason': 'threshold', 'aborted': False, 'willRetry': False,
             'result': {'summary': 'Earlier chat summary.', 'firstKeptEntryId': 'e1', 'tokensBefore': 760000,
                        'estimatedTokensAfter': 42000,
                        'usage': {'input': 100, 'output': 50, 'cacheRead': 10, 'cacheWrite': 0, 'totalTokens': 160,
                                  'cost': {'total': 0.002}}}},
            {'type': 'response', 'id': 'prompt', 'command': 'prompt', 'success': True},
            {'type': 'message_start', 'message': {'role': 'assistant'}},
            {'type': 'message_update', 'assistantMessageEvent': {'type': 'text_start'}},
            text_message_end('Answer after compaction.', usage(10, 5, 20, 0, 2, 37, 0.001)),
            {'type': 'agent_settled', 'aborted': False},
        ]
        result, _, progress = self.run_with(events)
        compact_events = [e for e in progress if e.get('type') in ('compact_start', 'compact_end')]
        self.assertEqual([e['type'] for e in compact_events], ['compact_start', 'compact_end'])
        self.assertEqual(compact_events[0]['reason'], 'threshold')
        self.assertTrue(compact_events[0]['auto'])
        self.assertTrue(compact_events[1]['ok'])
        self.assertEqual(compact_events[1]['tokens_before'], 760000)
        self.assertEqual(compact_events[1]['tokens_after'], 42000)
        self.assertEqual(compact_events[1]['summary_chars'], len('Earlier chat summary.'))
        self.assertIsNotNone(compact_events[1]['elapsed'])
        self.assertEqual(len(result['compactions']), 1)
        rec = result['compactions'][0]
        self.assertEqual((rec['reason'], rec['ok'], rec['tokens_before'], rec['tokens_after'], rec['saved_tokens']),
                         ('threshold', True, 760000, 42000, 718000))
        self.assertEqual(rec['summary_chars'], len('Earlier chat summary.'))
        self.assertFalse(rec['will_retry'])
        self.assertTrue(result['auto_compaction'])
        self.assertEqual(result['usage']['input'], 110)
        self.assertEqual(result['usage']['output'], 55)
        self.assertEqual(result['usage']['cacheRead'], 30)
        self.assertEqual(result['usage']['totalTokens'], 197)
        self.assertAlmostEqual(result['usage']['cost']['total'], 0.003, places=8)
        self.assertEqual(result['text'], 'Answer after compaction.')

    def test_failed_and_aborted_compaction_are_recorded_without_crashing(self):
        events = [
            {'type': 'compaction_start', 'reason': 'overflow'},
            {'type': 'compaction_end', 'reason': 'overflow', 'aborted': False, 'willRetry': False,
             'errorMessage': 'summary model failed'},
            {'type': 'compaction_start', 'reason': 'manual'},
            {'type': 'compaction_end', 'reason': 'manual', 'aborted': True, 'willRetry': True},
            {'type': 'response', 'id': 'prompt', 'command': 'prompt', 'success': True},
            text_message_end('Still answered.'),
            {'type': 'agent_settled', 'aborted': False},
        ]
        result, _, progress = self.run_with(events)
        ends = [e for e in progress if e.get('type') == 'compact_end']
        self.assertEqual([e['ok'] for e in ends], [False, False])
        self.assertEqual(ends[0]['error'], 'summary model failed')
        self.assertEqual(ends[1]['error'], 'aborted')
        self.assertEqual(ends[1]['reason'], 'manual')
        recs = result['compactions']
        self.assertEqual([c['reason'] for c in recs], ['overflow', 'manual'])
        self.assertEqual(recs[0]['error'], 'summary model failed')
        self.assertNotIn('tokens_before', recs[0])
        self.assertTrue(recs[1]['aborted'])
        self.assertTrue(recs[1]['will_retry'])
        self.assertEqual(result['usage']['input'], 10)
        self.assertEqual(result['text'], 'Still answered.')


class WritingReviewHarnessTests(HarnessTestBase):
    def setUp(self):
        super().setUp()
        self.wsystem = self.td / 'writing_system.md'
        self.wsystem.write_text('Writing coach policy long enough to satisfy the system prompt check.', encoding='utf-8')
        self.wpatch = mock.patch.object(th, 'WRITING_SYSTEM_FILE', self.wsystem)
        self.wpatch.start()
        self.addCleanup(self.wpatch.stop)

    def run_writing(self, events, rc=0, prompt='Review my messages.', thinking=None):
        captured = {}

        def fake_popen(cmd, **kw):
            captured['cmd'] = list(cmd)
            captured['env'] = dict(kw.get('env') or {})
            captured['cwd'] = kw.get('cwd')
            proc = FakeProc(events, rc=rc)
            captured['proc'] = proc
            self.popens.append(proc)
            return proc

        kw = {}
        if thinking is not None:
            kw['thinking'] = thinking
        with mock.patch.object(th.subprocess, 'Popen', side_effect=fake_popen):
            result = th.run_writing_review(prompt, **kw)
        return result, captured

    def test_writing_review_command_env_isolated_session_and_usage(self):
        review_json = json.dumps({'overall': 'Nice clarity.', 'items': []})
        events = [
            {'type': 'response', 'id': 'autocompact', 'command': 'set_auto_compaction', 'success': True},
            {'type': 'response', 'id': 'think', 'command': 'set_thinking_level', 'success': True},
            {'type': 'response', 'id': 'prompt', 'command': 'prompt', 'success': True},
            {'type': 'message_start', 'message': {'role': 'assistant'}},
            {'type': 'message_update', 'assistantMessageEvent': {'type': 'thinking_start'}},
            {'type': 'message_update', 'assistantMessageEvent': {'type': 'text_delta', 'delta': review_json}},
            text_message_end(review_json, usage(12, 8, 4, 0, 2, 26, 0.0004)),
            {'type': 'agent_settled', 'aborted': False},
        ]
        result, cap = self.run_writing(events)
        cmd = cap['cmd']
        self.assertIn('--no-builtin-tools', cmd)
        self.assertIn('--no-skills', cmd)
        self.assertIn('--no-extensions', cmd)
        self.assertIn('--no-mcp', cmd)
        self.assertNotIn('-e', cmd)
        self.assertNotIn('--no-tools', cmd)
        self.assertEqual(cmd[cmd.index('--system-prompt') + 1], str(self.wsystem))
        self.assertEqual(cmd[cmd.index('--thinking') + 1], th.WRITING_THINKING)
        self.assertEqual(cap['env']['AMR_LINK_API_KEY'], 'test-key')
        self.assertEqual(cap['env']['PI_CACHE_RETENTION'], 'long')
        self.assertNotIn('OPENCODE_API_KEY', cap['env'])
        self.assertNotIn('CMD_API_KEY', cap['env'])
        self.assertEqual(cap['env']['PI_OFFLINE'], '1')
        self.assertEqual(cap['cwd'], str(self.work))
        sd = cmd[cmd.index('--session-dir') + 1]
        self.assertTrue(sd.startswith(str(self.work) + '/writing-'))
        self.assertFalse(Path(sd).exists())  # temporary session dir is removed after the call
        sid = cmd[cmd.index('--session-id') + 1]
        self.assertTrue(sid.startswith('review_'))
        lines = [json.loads(x) for x in cap['proc'].stdin.lines]
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0], {'id': 'think', 'type': 'set_thinking_level', 'level': th.WRITING_THINKING})
        self.assertEqual(lines[1], {'id': 'prompt', 'type': 'prompt', 'message': 'Review my messages.'})
        self.assertNotIn('set_auto_compaction', [x.get('type') for x in lines])
        self.assertTrue(cap['proc'].stdin.closed)
        self.assertEqual(result['text'], review_json)
        self.assertEqual(result['usage']['input'], 12)
        self.assertEqual(result['usage']['output'], 8)
        self.assertEqual(result['usage']['totalTokens'], 26)
        self.assertAlmostEqual(result['usage']['cost']['total'], 0.0004, places=8)
        self.assertEqual(result['cache']['cache_hit_rate'], 25.0)
        self.assertEqual(result['stop_reason'], 'stop')
        self.assertIsNotNone(result['first_sec'])
        self.assertEqual(result['events'], 8)
        th._record_pi_usage.assert_called_once()
        self.assertEqual(th._record_pi_usage.call_args.kwargs.get('role'), 'writing')

    def test_writing_review_honours_thinking_and_availability(self):
        _, cap = self.run_writing([
            {'type': 'response', 'id': 'prompt', 'command': 'prompt', 'success': True},
            text_message_end('{}'), {'type': 'agent_settled', 'aborted': False},
        ], thinking='medium')
        self.assertEqual(cap['cmd'][cap['cmd'].index('--thinking') + 1], 'medium')
        _, cap2 = self.run_writing([
            {'type': 'response', 'id': 'prompt', 'command': 'prompt', 'success': True},
            text_message_end('{}'), {'type': 'agent_settled', 'aborted': False},
        ], thinking='not-a-level')
        self.assertEqual(cap2['cmd'][cap2['cmd'].index('--thinking') + 1], th.WRITING_THINKING)
        with mock.patch.object(th, 'pi_writing_available', return_value=False):
            with self.assertRaises(RuntimeError) as ctx:
                th.run_writing_review('Review this.')
        self.assertIn('unavailable', str(ctx.exception))
        with self.assertRaises(ValueError):
            th.run_writing_review('   ')

    def test_writing_review_failure_paths_and_prompt_file(self):
        rejected = [{'type': 'response', 'id': 'prompt', 'command': 'prompt', 'success': False, 'error': 'nope'}]
        with self.assertRaises(RuntimeError) as ctx:
            self.run_writing(rejected)
        self.assertIn('rejected the prompt', str(ctx.exception))
        self.assertIn('nope', str(ctx.exception))
        unsettled = [{'type': 'response', 'id': 'prompt', 'command': 'prompt', 'success': True},
                     text_message_end('{}')]
        with self.assertRaises(RuntimeError) as ctx2:
            self.run_writing(unsettled)
        self.assertIn('exited before settling', str(ctx2.exception))
        aborted = [{'type': 'response', 'id': 'prompt', 'command': 'prompt', 'success': True},
                   text_message_end('{}', stop='aborted'), {'type': 'agent_settled', 'aborted': True}]
        with self.assertRaises(RuntimeError):
            self.run_writing(aborted)
        empty = [{'type': 'response', 'id': 'prompt', 'command': 'prompt', 'success': True},
                 text_message_end(None), {'type': 'agent_settled', 'aborted': False}]
        with self.assertRaises(RuntimeError):
            self.run_writing(empty)
        # Every failed run still cleans its temporary Pi session directory.
        work_dirs = list(self.work.glob('writing-*'))
        self.assertEqual(work_dirs, [])
        target = self.td / 'other-writing.md'
        with mock.patch.object(th, 'WRITING_SYSTEM_FILE', target):
            th.set_writing_system_prompt('A writing coach prompt that is long enough to pass validation.')
            self.assertEqual(target.read_text(encoding='utf-8'),
                             'A writing coach prompt that is long enough to pass validation.')
            with self.assertRaises(ValueError):
                th.set_writing_system_prompt('short')


class WarmProc(FakeProc):
    def __init__(self, events, rc=0):
        super().__init__(events, rc)
        self.alive = True

    def poll(self):
        return None if self.alive else self._rc


class WarmPoolTests(HarnessTestBase):
    def setUp(self):
        super().setUp()
        self.env_patch = mock.patch.dict(os.environ, {'ZIVO_PI_WARM': '1', 'ZIVO_PI_WARM_IDLE': '600'})
        self.env_patch.start()

    def tearDown(self):
        th._shutdown_warm_pool()
        self.env_patch.stop()
        super().tearDown()

    @staticmethod
    def turn_events(text):
        return [
            {'type': 'response', 'id': 'prompt', 'command': 'prompt', 'success': True},
            {'type': 'message_start', 'message': {'role': 'assistant'}},
            text_message_end(text),
            {'type': 'agent_settled', 'aborted': False},
        ]

    def test_warm_process_reused_across_turns_and_evicted_for_attachments(self):
        popens = []
        captured = []

        def fake_popen(cmd, **kw):
            idx = len(popens)
            events = (self.turn_events('First warm turn.') + self.turn_events('Second warm turn.')
                      if idx == 0 else self.turn_events('Attachment cold turn.'))
            proc = WarmProc(events, rc=0)
            popens.append(proc)
            captured.append({'proc': proc, 'cmd': list(cmd), 'env': dict(kw.get('env') or {})})
            return proc

        sid = 'unit-warm-sess-1'
        with mock.patch.object(th.subprocess, 'Popen', side_effect=fake_popen):
            r1 = th.run_tutor_turn(sid, 'first prompt', thinking='low')
            st = th.warm_pool_status()
            self.assertTrue(st['enabled'])
            self.assertEqual(st['size'], 1)
            self.assertEqual(st['sessions'], [th.pi_session_id(sid)])
            r2 = th.run_tutor_turn(sid, 'second prompt', thinking='high')
            self.assertEqual(len(popens), 1)
            self.assertFalse(popens[0].stdin.closed)
            lines = [json.loads(x) for x in popens[0].stdin.lines]
            self.assertEqual(len(lines), 6)
            self.assertEqual(lines[0]['type'], 'set_auto_compaction')
            self.assertEqual(lines[1], {'id': 'think', 'type': 'set_thinking_level', 'level': 'low'})
            self.assertEqual(lines[2], {'id': 'prompt', 'type': 'prompt', 'message': 'first prompt'})
            self.assertEqual(lines[4], {'id': 'think', 'type': 'set_thinking_level', 'level': 'high'})
            self.assertEqual(lines[5], {'id': 'prompt', 'type': 'prompt', 'message': 'second prompt'})
            self.assertTrue(th.warm_pool_status()['size'] == 1)
            att = self.td / 'att-warm.json'
            att.write_text(json.dumps({'files': [{'filename': 'notes.txt', 'text': 'Hi'}]}), encoding='utf-8')
            r3 = th.run_tutor_turn(sid, 'third prompt with attachment', thinking='low', attachments_file=str(att))
            self.assertEqual(len(popens), 2)
            self.assertTrue(popens[0].stdin.closed)
            self.assertEqual(captured[1]['env'].get('ZIVO_ATTACHMENTS_FILE'), str(att))
            self.assertEqual(th.warm_pool_status()['size'], 0)
        self.assertEqual((r1['text'], r2['text'], r3['text']),
                         ('First warm turn.', 'Second warm turn.', 'Attachment cold turn.'))

    def test_prewarm_spawns_idle_worker_reused_by_first_turn(self):
        popens = []

        def fake_popen(cmd, **kw):
            proc = WarmProc(self.turn_events('Prewarmed first turn.'), rc=0)
            popens.append(proc)
            return proc

        sid = 'unit-prewarm-sess-1'
        with mock.patch.object(th.subprocess, 'Popen', side_effect=fake_popen):
            self.assertTrue(th.prewarm_tutor_session(sid))
            st = th.warm_pool_status()
            self.assertEqual(st['size'], 1)
            self.assertEqual(st['sessions'], [th.pi_session_id(sid)])
            r = th.run_tutor_turn(sid, 'hello after prewarm', thinking='low')
            self.assertEqual(len(popens), 1)
            lines = [json.loads(x) for x in popens[0].stdin.lines]
            self.assertEqual(lines[2], {'id': 'prompt', 'type': 'prompt', 'message': 'hello after prewarm'})
        self.assertEqual(r['text'], 'Prewarmed first turn.')

    def test_answer_stream_resets_when_a_tool_loop_starts_its_final_message(self):
        events = [
            {'type': 'response', 'id': 'prompt', 'command': 'prompt', 'success': True},
            {'type': 'message_start', 'message': {'role': 'assistant'}},
            {'type': 'message_update', 'assistantMessageEvent': {'type': 'text_start'}},
            {'type': 'message_update', 'assistantMessageEvent': {'type': 'text_delta', 'delta': 'Let me check. '}},
            tool_call_message_end('web_research', {'query': 'latest node lts'}),
            {'type': 'message_start', 'message': {'role': 'assistant'}},
            {'type': 'message_update', 'assistantMessageEvent': {'type': 'text_start'}},
            {'type': 'message_update', 'assistantMessageEvent': {'type': 'text_delta', 'delta': 'Final answer.'}},
            text_message_end('Final answer.'),
            {'type': 'agent_settled', 'aborted': False},
        ]
        result, _cap, progress = self.run_with(events)
        self.assertEqual(result['text'], 'Final answer.')
        answers = [e for e in progress if e.get('type') == 'answer']
        self.assertEqual([(e.get('delta'), bool(e.get('reset'))) for e in answers],
                         [('Let me check. ', False), ('', True), ('Final answer.', False)])

    def test_context_overflow_classifier_and_answer_delta_progress(self):
        self.assertTrue(th.is_context_overflow_error('Pi tutor turn failed: context_length_exceeded'))
        self.assertTrue(th.is_context_overflow_error('prompt is too long: 210000 tokens'))
        self.assertFalse(th.is_context_overflow_error('provider unavailable'))
        # The warm path is off by default in unit tests; verify answer deltas via the
        # standard cold path with the existing harness helper.
        events = [
            {'type': 'response', 'id': 'prompt', 'command': 'prompt', 'success': True},
            {'type': 'message_start', 'message': {'role': 'assistant'}},
            {'type': 'message_update', 'assistantMessageEvent': {'type': 'text_delta', 'delta': 'Hel'}},
            {'type': 'message_update', 'assistantMessageEvent': {'type': 'text_delta', 'delta': 'lo.'}},
            text_message_end('Hello.'),
            {'type': 'agent_settled', 'aborted': False},
        ]
        with mock.patch.dict(os.environ, {'ZIVO_PI_WARM': '0'}):
            result, _cap, progress = self.run_with(events)
        self.assertEqual(result['text'], 'Hello.')
        answers = [e for e in progress if e.get('type') == 'answer']
        self.assertEqual([e.get('delta') for e in answers], ['Hel', 'lo.'])
        self.assertEqual([e.get('chars') for e in answers], [3, 3])


class FailurePathTests(HarnessTestBase):
    def test_cancel_event_stops_turn_promptly(self):
        import threading as _threading
        ev = _threading.Event(); ev.set()
        events = [{'type': 'response', 'id': 'prompt', 'command': 'prompt', 'success': True}, text_message_end('Late.')]
        progress = []
        with self.assertRaises(RuntimeError) as ctx:
            self.run_with(events, cancel_event=ev)
        self.assertIn('cancelled', str(ctx.exception).lower())
        self.assertTrue(self.popens[-1].killed)

    def test_watchdog_limits_env_parse_and_disable(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            for key in ('ZIVO_TUTOR_FIRST_TIMEOUT', 'ZIVO_TUTOR_IDLE_TIMEOUT', 'ZIVO_TUTOR_TIMEOUT'):
                os.environ.pop(key, None)
            self.assertEqual(th.tutor_watchdog_limits(), (60.0, 120.0, 600.0))
        with mock.patch.dict(os.environ, {'ZIVO_TUTOR_FIRST_TIMEOUT': '12.5', 'ZIVO_TUTOR_IDLE_TIMEOUT': '0', 'ZIVO_TUTOR_TIMEOUT': 'oops'}):
            self.assertEqual(th.tutor_watchdog_limits(), (12.5, 0.0, 600.0))

    def test_first_reply_watchdog_kills_stalled_pi_and_raises(self):
        procs = []
        started = time.time()
        real_popen = subprocess.Popen

        def fake_popen(cmd, **kw):
            proc = real_popen(
                [sys.executable, '-c', 'import time; time.sleep(10)'],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=False, bufsize=0, start_new_session=True,
            )
            procs.append(proc)
            return proc

        with mock.patch.dict(os.environ, {'ZIVO_PI_WARM': '0', 'ZIVO_TUTOR_FIRST_TIMEOUT': '0.25',
                                          'ZIVO_TUTOR_IDLE_TIMEOUT': '0', 'ZIVO_TUTOR_TIMEOUT': '5'}), \
             mock.patch.object(th.subprocess, 'Popen', side_effect=fake_popen):
            with self.assertRaises(RuntimeError) as ctx:
                th.run_tutor_turn('unit-stall-first', 'hello learner', thinking='low')
        msg = str(ctx.exception).lower()
        self.assertIn('stalled', msg)
        self.assertIn('zivo_tutor_first_timeout', msg)
        self.assertLess(time.time() - started, 5.0)
        self.assertIsNotNone(procs and procs[0].poll())
        for proc in procs:
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                try:
                    stream.close()
                except Exception:
                    pass

    def test_idle_watchdog_kills_pi_after_partial_activity(self):
        procs = []
        real_popen = subprocess.Popen
        script = (
            'import sys, time\n'
            'events = [\n'
            '  {"type": "response", "id": "prompt", "command": "prompt", "success": True},\n'
            '  {"type": "message_start", "message": {"role": "assistant"}},\n'
            '  {"type": "message_update", "assistantMessageEvent": {"type": "thinking_start"}},\n'
            '  {"type": "message_update", "assistantMessageEvent": {"type": "thinking_delta", "delta": "Starting."}},\n'
            ']\n'
            'for e in events:\n'
            '    import json; sys.stdout.write(json.dumps(e) + "\\n"); sys.stdout.flush()\n'
            'time.sleep(10)\n'
        )

        def fake_popen(cmd, **kw):
            proc = real_popen(
                [sys.executable, '-c', script],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=False, bufsize=0, start_new_session=True,
            )
            procs.append(proc)
            return proc

        progress = []
        with mock.patch.dict(os.environ, {'ZIVO_PI_WARM': '0', 'ZIVO_TUTOR_FIRST_TIMEOUT': '2',
                                          'ZIVO_TUTOR_IDLE_TIMEOUT': '0.25', 'ZIVO_TUTOR_TIMEOUT': '5'}), \
             mock.patch.object(th.subprocess, 'Popen', side_effect=fake_popen):
            with self.assertRaises(RuntimeError) as ctx:
                th.run_tutor_turn('unit-stall-idle', 'hello learner', thinking='low', on_progress=progress.append)
        msg = str(ctx.exception).lower()
        self.assertIn('stalled', msg)
        self.assertIn('zivo_tutor_idle_timeout', msg)
        self.assertIsNotNone(procs and procs[0].poll())
        self.assertTrue(any(e.get('type') == 'thinking' and 'Starting.' in (e.get('delta') or '') for e in progress))
        for proc in procs:
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                try:
                    stream.close()
                except Exception:
                    pass

    def test_cancel_event_stops_real_posix_child_promptly(self):
        import threading as _threading
        real_popen = subprocess.Popen
        procs = []

        def fake_popen(cmd, **kw):
            proc = real_popen(
                [sys.executable, '-c', 'import time; time.sleep(10)'],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=False, bufsize=0, start_new_session=True,
            )
            procs.append(proc)
            return proc

        ev = _threading.Event()
        timer = _threading.Timer(0.2, ev.set)
        timer.daemon = True
        timer.start()
        started = time.time()
        with mock.patch.dict(os.environ, {'ZIVO_PI_WARM': '0', 'ZIVO_TUTOR_FIRST_TIMEOUT': '5',
                                          'ZIVO_TUTOR_IDLE_TIMEOUT': '5', 'ZIVO_TUTOR_TIMEOUT': '10'}), \
             mock.patch.object(th.subprocess, 'Popen', side_effect=fake_popen):
            with self.assertRaises(RuntimeError) as ctx:
                th.run_tutor_turn('unit-cancel-real', 'hello learner', thinking='low', cancel_event=ev)
        timer.cancel()
        self.assertIn('cancelled', str(ctx.exception).lower())
        self.assertLess(time.time() - started, 3.0)
        self.assertIsNotNone(procs and procs[0].poll())
        for proc in procs:
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                try:
                    stream.close()
                except Exception:
                    pass

    def test_prompt_rejected_raises_clear_error(self):
        events = [{'type': 'response', 'id': 'prompt', 'command': 'prompt', 'success': False, 'error': 'model unavailable'}]
        with self.assertRaises(RuntimeError) as ctx:
            self.run_with(events)
        self.assertIn('rejected the prompt', str(ctx.exception))
        self.assertIn('model unavailable', str(ctx.exception))

    def test_unsettled_process_raises(self):
        events = [{'type': 'response', 'id': 'prompt', 'command': 'prompt', 'success': True}, text_message_end('Hi.')]
        with self.assertRaises(RuntimeError) as ctx:
            self.run_with(events)
        self.assertIn('exited before settling', str(ctx.exception))

    def test_error_stop_and_empty_text_raise(self):
        error_events = [{'type': 'response', 'id': 'prompt', 'command': 'prompt', 'success': True},
                        text_message_end('', stop='error', error='provider exploded'),
                        {'type': 'agent_settled', 'aborted': False}]
        with self.assertRaises(RuntimeError) as ctx:
            self.run_with(error_events)
        self.assertIn('provider exploded', str(ctx.exception))
        empty_events = [{'type': 'response', 'id': 'prompt', 'command': 'prompt', 'success': True},
                        text_message_end(None), {'type': 'agent_settled', 'aborted': False}]
        with self.assertRaises(RuntimeError) as ctx2:
            self.run_with(empty_events)
        self.assertIn('returned no text', str(ctx2.exception))
        aborted_events = [{'type': 'response', 'id': 'prompt', 'command': 'prompt', 'success': True},
                          text_message_end('partial', stop='aborted'), {'type': 'agent_settled', 'aborted': True}]
        with self.assertRaises(RuntimeError):
            self.run_with(aborted_events)


class QuizSlotWaitTests(unittest.TestCase):
    def test_eta_job_waits_for_slot_past_call_timeout(self):
        import threading
        sem = threading.BoundedSemaphore(1)
        sem.acquire()
        result = {}

        def worker():
            try:
                result['reply'] = th.run_mcq_chunk('quiz prompt', timeout=0.05,
                                                   cancel_event=threading.Event())
            except Exception as exc:
                result['error'] = exc

        with mock.patch.object(th, '_get_quiz_sem', return_value=sem), \
             mock.patch.object(th, '_eta_job_deadline', return_value=time.time() + 2.0), \
             mock.patch.object(th, '_ensure_mcq_system_file', return_value=True), \
             mock.patch.object(th, '_run_isolated_pi_turn', return_value={'text': 'ok'}) as run:
            t = threading.Thread(target=worker)
            t.start()
            time.sleep(0.25)
            self.assertTrue(t.is_alive())
            self.assertNotIn('error', result)
            sem.release()
            t.join(2.0)
            self.assertFalse(t.is_alive())
            self.assertEqual(result.get('reply'), {'text': 'ok'})
            self.assertNotIn('error', result)
            self.assertEqual(run.call_args.kwargs['timeout'], 0.05)

    def test_non_eta_call_still_times_out_waiting_for_slot(self):
        import threading
        sem = threading.BoundedSemaphore(1)
        sem.acquire()
        with mock.patch.object(th, '_get_quiz_sem', return_value=sem), \
             mock.patch.object(th, '_eta_job_deadline', return_value=None), \
             mock.patch.object(th, '_ensure_mcq_system_file', return_value=True):
            with self.assertRaises(RuntimeError) as ctx:
                th.run_mcq_chunk('quiz prompt', timeout=0.05, cancel_event=threading.Event())
        self.assertIn('timed out waiting for a slot', str(ctx.exception))

    def test_truncated_mcq_turn_retries_once_with_lower_thinking(self):
        with mock.patch.object(th, '_ensure_mcq_verify_system_file', return_value=True), \
             mock.patch.object(th, 'pi_mcq_verify_available', return_value=True), \
             mock.patch.object(th, '_run_isolated_pi_turn', side_effect=[
                 RuntimeError('Pi mcq verifier returned no text (stopReason=length)'),
                 {'text': '{"verifications":[]}', 'stop_reason': 'stop'},
             ]) as run:
            reply = th.run_mcq_verify('verify prompt')
        self.assertEqual(reply.get('text'), '{"verifications":[]}')
        self.assertEqual(run.call_count, 2)
        self.assertEqual(run.call_args_list[0].args[2], None)
        self.assertEqual(run.call_args_list[1].args[2], 'low')

    def test_partial_truncated_mcq_reply_retries_once_with_lower_thinking(self):
        with mock.patch.object(th, '_ensure_mcq_system_file', return_value=True), \
             mock.patch.object(th, 'pi_mcq_available', return_value=True), \
             mock.patch.object(th, '_run_isolated_pi_turn', side_effect=[
                 {'text': '{"items":[{"question":"cut', 'stop_reason': 'length'},
                 {'text': '{"items":[]}', 'stop_reason': 'stop'},
             ]) as run:
            reply = th.run_mcq_chunk('write prompt', thinking='low')
        self.assertEqual(reply.get('text'), '{"items":[]}')
        self.assertEqual(run.call_count, 2)
        self.assertEqual(run.call_args_list[1].args[2], 'minimal')

    def test_eta_run_timeout_capped_by_job_deadline(self):
        now = time.time()
        with mock.patch.object(th, '_eta_job_deadline', return_value=now + 1.0):
            wait, deadline = th._quiz_slot_limits(5.0)
            self.assertGreaterEqual(wait, 0.9)
            run = th._quiz_run_timeout(5.0, deadline)
            self.assertLessEqual(run, 1.0)
            self.assertGreater(run, 0.0)
        with mock.patch.object(th, '_eta_job_deadline', return_value=now + 100.0):
            wait, deadline = th._quiz_slot_limits(5.0)
            self.assertGreater(wait, 5.0)
            self.assertEqual(th._quiz_run_timeout(5.0, deadline), 5.0)


if __name__ == '__main__':
    unittest.main(verbosity=2)
