#!/usr/bin/env python3
"""Tests for code verification: live/fix deck, grading, projection and API."""
import importlib.util
import json
import os
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault('ZIVO_DATABASE_URL', 'postgresql:///zivo_tutor_test')

import chat_learning
import code_verify
import feature_learning_chat
import history_db
import learning_blocks as lb
import tutor_app
from test_history_db import HistoryDbBase, _FakeHandler


def _deck_card(language, task, verdict):
    for entry in code_verify.load_deck():
        b = entry['block']
        if b.get('language') == language and (b.get('task') or 'check') == task and (task == 'fix' or b.get('verdict') == verdict):
            return json.loads(json.dumps(b))
    raise AssertionError('missing deck card %s %s %s' % (language, task, verdict))


def _reason(block):
    return ' '.join(str(x) for x in (block.get('key_points') or []))


def _fix_reason(block):
    return ' '.join(str(x) for x in (block.get('fix_points') or []))


def _core_verifier(verdict='buggy', line=2, line_end=None, confidence='high', **extra):
    if verdict == 'buggy':
        out = {'verdict': 'buggy', 'line': line, 'line_end': line if line_end is None else line_end,
               'confidence': confidence, 'ambiguity_reason': '',
               'failing_input': 'sample input', 'expected': 'expected output', 'actual': 'wrong output'}
    elif verdict == 'sound':
        out = {'verdict': 'sound', 'line': 0, 'line_end': 0, 'confidence': confidence,
               'ambiguity_reason': '', 'edge_cases': ['empty input', 'single item']}
    else:
        out = {'verdict': verdict, 'line': 0, 'line_end': 0, 'confidence': confidence, 'ambiguity_reason': ''}
    out.update(extra)
    return out


def _meta_verifier(**extra):
    out = {'checks_ok': True, 'explanation_ok': True, 'key_points_ok': True, 'trace_ok': True,
           'fixes_ok': True, 'distractors_ok': True, 'why_points_ok': True, 'issue': ''}
    out.update(extra)
    return out


class CodeVerifyPureTests(unittest.TestCase):
    def test_deck_loads_and_balances_sound_and_fix_cards(self):
        deck = code_verify.load_deck()
        self.assertGreaterEqual(len(deck), 12)
        langs = {e['block'].get('language') for e in deck}
        self.assertEqual(langs, {'Python', 'JavaScript', 'SQL'})
        sound = [e for e in deck if (e['block'].get('task') or 'check') == 'check' and e['block'].get('verdict') == 'sound']
        fix = [e for e in deck if (e['block'].get('task') or 'check') == 'fix']
        self.assertGreaterEqual(len(sound), 3)
        self.assertGreaterEqual(len(fix), 3)
        for entry in deck:
            b = entry['block']
            self.assertNotIn('v', b)
            self.assertEqual((b.get('check_meta') or {}).get('source'), 'curated')
            if b.get('task') == 'fix':
                self.assertEqual(b.get('verdict'), 'buggy')
                self.assertEqual(sum(1 for o in b.get('fix_options', []) if o.get('correct')), 1)
                self.assertTrue(b.get('accepted_fixes'))
                self.assertTrue(b.get('fix_points'))

    def test_normalization_rules(self):
        raw = _deck_card('Python', 'check', 'sound')
        bad = json.loads(json.dumps(raw))
        bad['line'] = 2
        self.assertIsNone(lb.normalize_study_block(bad)[0])
        bad = json.loads(json.dumps(raw))
        bad['fix'] = 'return items[-1]'
        self.assertIsNone(lb.normalize_study_block(bad)[0])
        bad = json.loads(json.dumps(raw))
        bad['prompt'] = 'Find the bug in this function.'
        self.assertIsNone(lb.normalize_study_block(bad)[0])
        bad = json.loads(json.dumps(raw))
        bad['language'] = 'CobolScript'
        self.assertIsNone(lb.normalize_study_block(bad)[0])
        for extra_lang in ('Java', 'C++', 'TypeScript', 'C#', 'Go', 'Rust', 'Swift', 'Kotlin', 'Ruby', 'PHP', 'Bash', 'MySQL', 'PostgreSQL', 'Oracle', 'Pandas'):
            acc = json.loads(json.dumps(raw))
            acc['language'] = extra_lang
            ok_lang, err_lang = lb.normalize_study_block(acc)
            self.assertIsNone(err_lang, extra_lang)
            self.assertEqual(ok_lang['language'], extra_lang)
        bad = json.loads(json.dumps(raw))
        bad['key_points'] = ['one point only']
        self.assertIsNone(lb.normalize_study_block(bad)[0])
        fix = _deck_card('Python', 'fix', 'buggy')
        fix['fix_options'][0]['correct'] = True
        for o in fix['fix_options'][1:]:
            o['correct'] = False
        ok, err = lb.normalize_study_block(fix)
        self.assertIsNone(err)
        self.assertEqual(ok['task'], 'fix')
        old_shape, old_err = lb.normalize_study_block({
            'type': 'codereview', 'prompt': 'Find the bug.', 'language': 'JavaScript',
            'code': 'const x = 1;\nreturn arr[x];', 'line': 2, 'explanation': 'Off by one.',
        })
        self.assertIsNone(old_shape)
        self.assertTrue(old_err)

    def test_explain_coverage_is_lenient_but_rejects_filler(self):
        block = _deck_card('Python', 'check', 'buggy')
        good = lb.explain_coverage('items has length 3, so index 3 is one past the last valid index.', block['key_points'])
        self.assertTrue(good['pass'])
        short = lb.explain_coverage('len(items) is one past the last valid index.', block['key_points'])
        self.assertTrue(short['pass'])
        filler = lb.explain_coverage('xx', block['key_points'])
        self.assertFalse(filler['pass'])
        vague = lb.explain_coverage('it is wrong', block['key_points'])
        self.assertFalse(vague['pass'])

    def test_check_evaluation_matrix_sound_and_buggy(self):
        sound = _deck_card('Python', 'check', 'sound')
        solved = lb.evaluate_code_review(sound, action='check', verdict_choice='sound', marked=[], explanation=_reason(sound))
        self.assertEqual((solved['status'], solved['reason'], solved['stage'], solved['verdict_ok']), ('solved', 'exact', 'done', True))
        self.assertTrue(solved['first_try'])
        self.assertEqual(solved['source'], 'curated')
        bad_reason = lb.evaluate_code_review(sound, action='check', verdict_choice='sound', marked=[], explanation='xx')
        self.assertEqual((bad_reason['status'], bad_reason['reason']), ('wrong', 'missing_reason'))
        false_alarm = lb.evaluate_code_review(sound, action='check', verdict_choice='buggy', marked=[2], explanation=_reason(sound))
        self.assertEqual((false_alarm['status'], false_alarm['reason'], false_alarm['verdict_ok']), ('wrong', 'false_alarm', False))
        lines_marked = lb.evaluate_code_review(sound, action='check', verdict_choice='sound', marked=[2], explanation=_reason(sound))
        self.assertEqual((lines_marked['status'], lines_marked['reason']), ('wrong', 'false_alarm'))
        buggy = _deck_card('Python', 'check', 'buggy')
        wrong_verdict = lb.evaluate_code_review(buggy, action='check', verdict_choice='sound', marked=[], explanation=_reason(buggy))
        self.assertEqual((wrong_verdict['status'], wrong_verdict['reason']), ('wrong', 'wrong_verdict'))
        partial = lb.evaluate_code_review(buggy, action='check', verdict_choice='buggy', marked=[1], explanation=_reason(buggy))
        self.assertEqual((partial['status'], partial['reason']), ('wrong', 'wrong'))
        missing_reason = lb.evaluate_code_review(buggy, action='check', verdict_choice='buggy', marked=[2], explanation='it is wrong')
        self.assertEqual((missing_reason['status'], missing_reason['reason']), ('wrong', 'missing_reason'))
        solved_bug = lb.evaluate_code_review(buggy, action='check', verdict_choice='buggy', marked=[2], explanation=_reason(buggy), confidence='sure')
        self.assertEqual((solved_bug['status'], solved_bug['reason'], solved_bug['stage']), ('solved', 'exact', 'fix'))
        fixed_bug = lb.evaluate_code_review(buggy, prev=solved_bug, action='fix', fix_mode='edit', fix_input=buggy['fix'])
        self.assertEqual((fixed_bug['status'], fixed_bug['stage'], fixed_bug['fix_ok']), ('solved', 'done', True))
        revealed = lb.evaluate_code_review(buggy, action='reveal', verdict_choice='buggy', marked=[2], explanation='unsure note')
        self.assertEqual((revealed['status'], revealed['reason'], revealed['stage']), ('revealed', 'revealed', 'done'))
        self.assertEqual(revealed['marked'], [2])
        self.assertEqual(revealed['verdict_choice'], 'buggy')
        with self.assertRaises(ValueError):
            lb.evaluate_code_review(buggy, action='check', verdict_choice='unsure', marked=[2], explanation=_reason(buggy))

    def test_fix_stage_choice_edit_say_reveal(self):
        block = _deck_card('Python', 'fix', 'buggy')
        st = lb.evaluate_code_review(block, action='check', verdict_choice='buggy', marked=[block['line']], explanation=_reason(block))
        self.assertEqual((st['status'], st['stage']), ('solved', 'fix'))
        wrong_id = next(o['id'] for o in block['fix_options'] if not o['correct'])
        correct_id = next(o['id'] for o in block['fix_options'] if o['correct'])
        wrong = lb.evaluate_code_review(block, prev=st, action='fix', fix_mode='choice', fix_choice=wrong_id)
        self.assertEqual((wrong['fix_pass'], wrong['fix_reason'], wrong['stage'], wrong['fix_attempts']), (False, 'wrong_fix', 'fix', 1))
        right = lb.evaluate_code_review(block, prev=wrong, action='fix', fix_mode='choice', fix_choice=correct_id, fix_explanation=_fix_reason(block))
        self.assertEqual((right['fix_pass'], right['fix_ok'], right['stage'], right['fix_attempts']), (True, True, 'done', 2))
        self.assertTrue(right['fix_why_ok'])
        self.assertEqual(right['status'], 'solved')
        edit_ok = lb.evaluate_code_review(block, prev=st, action='fix', fix_mode='edit', fix_input='    total =    total + n   ')
        self.assertEqual((edit_ok['fix_pass'], edit_ok['fix_reason'], edit_ok['stage']), (True, 'equivalent', 'done'))
        self.assertTrue(edit_ok['alt_ok'])
        unmatched = lb.evaluate_code_review(block, prev=st, action='fix', fix_mode='edit', fix_input='return 42')
        self.assertEqual((unmatched['fix_pass'], unmatched['fix_reason'], unmatched['stage']), (None, 'unmatched', 'fix'))
        no_change = lb.evaluate_code_review(block, prev=st, action='fix', fix_mode='edit', fix_input='        total = n')
        self.assertEqual((no_change['fix_pass'], no_change['fix_reason']), (False, 'wrong_fix'))
        say = lb.evaluate_code_review(block, prev=st, action='fix', fix_mode='say', fix_input=_fix_reason(block))
        self.assertEqual((say['fix_pass'], say['fix_reason']), (True, 'equivalent'))
        rev = lb.evaluate_code_review(block, prev=st, action='reveal')
        self.assertEqual((rev['fix_seen'], rev['stage'], rev['fix_ok']), (True, 'done', False))
        with self.assertRaises(ValueError):
            lb.evaluate_code_review(block, action='fix', fix_mode='choice', fix_choice=correct_id)

    def test_projection_hides_answers_and_preserves_public_fix_options(self):
        block = _deck_card('Python', 'fix', 'buggy')
        pre = code_verify.project_block(block, None)
        for key in ('line', 'line_end', 'explanation', 'fix', 'fix_options', 'accepted_fixes',
                    'fix_points', 'fix_hints', 'key_points', 'checks', 'verdict', 'bug_family',
                    'reference_code', 'mutation'):
            self.assertNotIn(key, pre)
        self.assertEqual(pre['code'], block['code'])
        self.assertEqual(pre['task'], 'fix')
        st = lb.evaluate_code_review(block, action='check', verdict_choice='buggy', marked=[block['line']], explanation=_reason(block))
        mid = code_verify.project_block(block, st)
        self.assertIn('explanation', mid)
        self.assertIn('fix_options', mid)
        self.assertTrue(mid['fix_options'])
        self.assertTrue(all('correct' not in o and 'why' not in o for o in mid['fix_options']))
        self.assertNotIn('fix', mid)
        self.assertNotIn('accepted_fixes', mid)
        self.assertNotIn('fix_points', mid)
        done = lb.evaluate_code_review(block, prev=st, action='fix', fix_mode='choice', fix_choice=next(o['id'] for o in block['fix_options'] if o['correct']))
        full = code_verify.project_block(block, done)
        self.assertEqual(full.get('fix'), block.get('fix'))
        self.assertIn('fix_points', full)
        self.assertTrue(all('correct' not in o for o in full.get('fix_options', [])))

    def test_classify_request_language_pref_precedence(self):
        self.assertIsNone(code_verify.classify_request('Why does ice float?', None, {}, None))
        self.assertIsNone(code_verify.classify_request('Can I practice finding bugs in code?', None, {}, None))
        ask = code_verify.classify_request('Give me a practice code check.', None, {}, None)
        self.assertTrue(ask['ask_language'])
        py = code_verify.classify_request('Give me a Python practice code check.', None, {}, None)
        self.assertEqual((py['language'], py['task'], py['ask_language']), ('Python', 'check', False))
        self.assertFalse(py['needs_code'])
        deictic = code_verify.classify_request('Fix this Java code.', None, {}, None)
        self.assertEqual((deictic['language'], deictic['task']), ('Java', 'fix'))
        self.assertTrue(deictic['needs_code'])
        deictic_check = code_verify.classify_request('Check this Python code.', None, {}, None)
        self.assertTrue(deictic_check['needs_code'])
        fix = code_verify.classify_request('Give me a code snippet to fix.', None, {'code': {'lang': 'SQL', 'level': 'stretch'}}, None)
        self.assertEqual((fix['language'], fix['task'], fix['level']), ('SQL', 'fix', 'stretch'))
        payload = code_verify.classify_request('Give me a practice code check.', {'language': 'JavaScript', 'task': 'fix', 'level': 'intro'}, {'code': {'lang': 'Python'}}, None)
        self.assertEqual((payload['language'], payload['task'], payload['level']), ('JavaScript', 'fix', 'intro'))
        java = code_verify.classify_request('Give me a Java practice code check.', None, {}, None)
        self.assertFalse(java['ask_language'])
        self.assertEqual((java['language'], java['unsupported']), ('Java', ''))
        cpp = code_verify.classify_request('Give me a C++ practice code check.', None, {}, None)
        self.assertEqual((cpp['language'], cpp['ask_language']), ('C++', False))
        rust = code_verify.classify_request('Give me a Rust practice code fix.', None, {}, None)
        self.assertEqual((rust['language'], rust['task']), ('Rust', 'fix'))
        rust_pref = code_verify.classify_request('Give me a practice code check.', None, {'code': {'lang': 'TypeScript'}}, None)
        self.assertEqual(rust_pref['language'], 'TypeScript')
        mix = code_verify.classify_request('Give me a practice code check.', None, {'code': {'lang': 'mix'}}, {'verify': {'last_language': 'Python'}})
        self.assertIn(mix['language'], code_verify.available_languages())
        self.assertNotEqual(mix['language'], 'Python')
        for _ in range(8):
            again = code_verify.classify_request('Give me a practice code check.', None, {'code': {'lang': 'mix'}}, {'verify': {'last_language': 'Python'}})
            self.assertNotEqual(again['language'], 'Python')
        fenced = code_verify.classify_request('Check this code:\n```python\ndef f(x):\n    return x + 1\n```', None, {}, None)
        self.assertTrue(fenced['pasted'])
        self.assertEqual(fenced['language'], 'Python')
        self.assertFalse(fenced['needs_code'])
        unfenced = code_verify.classify_request('Fix this Java code:\npublic int add(int a, int b) {\n  return a - b;\n}', None, {}, None)
        self.assertTrue(unfenced['pasted'])
        self.assertEqual(unfenced['language'], 'Java')
        self.assertIn('return a - b', unfenced['pasted_code'])

    def test_author_payload_mutation_roundtrip_and_gate(self):
        author = {
            'language': 'Python', 'task': 'check', 'verdict': 'buggy', 'difficulty': 'intro',
            'title': 'Check this function',
            'prompt': 'This should return the last item of a non-empty list. Does it meet that contract?',
            'reference_code': 'def last_item(items):\n    return items[len(items) - 1]',
            'checks': [{'input': '[1, 2]', 'expected': '2'}, {'input': '[9]', 'expected': '9'}],
            'trace_cases': [{'input': '[1, 2]', 'steps': [{'line': 2, 'vars': [{'name': 'len(items)', 'value': '2'}], 'note': 'Index 2 is past the end.'}]}],
            'mutation': {'family': 'boundary', 'line': 2, 'from': 'len(items) - 1', 'to': 'len(items)'},
            'explanation': 'len(items) is one past the last valid index, so it raises IndexError.',
            'key_points': ['len(items) is one past the last valid index', 'valid indexes stop at len(items) - 1'],
            'hint': 'Which index is last?', 'bug_family': 'boundary', 'fix': 'return items[len(items) - 1]',
        }
        spec = {'language': 'Python', 'task': 'check', 'level': 'intro', 'required_verdict': 'buggy'}
        block, err = code_verify.apply_author_payload(author, spec)
        self.assertFalse(err)
        self.assertIsNotNone(block)
        self.assertEqual(block['code'], 'def last_item(items):\n    return items[len(items)]')
        self.assertEqual(block['line'], 2)
        self.assertEqual(block['fix'], 'return items[len(items) - 1]')
        indented = dict(author, mutation={'family': 'boundary', 'line': 2,
                                          'from': '    len(items) - 1', 'to': '    len(items)'})
        block_indented, err_indented = code_verify.apply_author_payload(indented, spec)
        self.assertFalse(err_indented)
        self.assertIsNotNone(block_indented)
        self.assertEqual(block_indented['code'], 'def last_item(items):\n    return items[len(items)]')
        single_trace = dict(author, trace_cases=author['trace_cases'][0])
        block_trace, err_trace = code_verify.apply_author_payload(single_trace, spec)
        self.assertFalse(err_trace)
        self.assertIsNotNone(block_trace)
        self.assertEqual(block_trace['trace_cases'][0]['input'], '[1, 2]')
        bad = dict(author, mutation={'family': 'boundary', 'line': 2, 'from': 'not-there', 'to': 'x'})
        self.assertIsNone(code_verify.apply_author_payload(bad, spec)[0])
        seq = [author, _core_verifier('buggy', 2), _meta_verifier()]
        with mock.patch.object(code_verify, '_coach_json', side_effect=seq) as coach:
            live = code_verify.generate_live_card(dict(spec, session_id='live-1'), {})
        self.assertIsNotNone(live)
        self.assertEqual(live['source'], 'generated')
        self.assertEqual((live['block'].get('check_meta') or {}).get('source'), 'generated')
        self.assertEqual((live['block'].get('check_meta') or {}).get('method'), 'static')

    def test_code_verify_coach_calls_have_hard_timeout(self):
        import tutor_harness
        with mock.patch.object(tutor_harness, 'set_learning_coach_system_prompt'), \
                mock.patch.object(tutor_harness, 'run_learning_coach', return_value={'text': '{"ok": true}'}) as runner:
            self.assertEqual(code_verify._coach_json('code_verify', {}), {'ok': True})
        self.assertEqual(runner.call_args.kwargs.get('timeout'), 120.0)
        with mock.patch.dict(os.environ, {'ZIVO_VERIFY_CALL_TIMEOUT': '7'}), \
                mock.patch.object(tutor_harness, 'set_learning_coach_system_prompt'), \
                mock.patch.object(tutor_harness, 'run_learning_coach', return_value={'text': '{"ok": true}'}) as runner2:
            self.assertEqual(code_verify._coach_json('code_verify', {}), {'ok': True})
        self.assertEqual(runner2.call_args.kwargs.get('timeout'), 7.0)
        for bad in ("not-a-number", "", "-5"):
            with mock.patch.dict(os.environ, {'ZIVO_VERIFY_CALL_TIMEOUT': bad}), \
                    mock.patch.object(tutor_harness, 'set_learning_coach_system_prompt'), \
                    mock.patch.object(tutor_harness, 'run_learning_coach', return_value={'text': '{"ok": true}'}) as runner3:
                self.assertEqual(code_verify._coach_json('code_verify', {}), {'ok': True})
            self.assertEqual(runner3.call_args.kwargs.get('timeout'), 120.0)

        author = {
            'language': 'Python', 'task': 'check', 'verdict': 'buggy', 'difficulty': 'intro',
            'title': 'Check this function',
            'prompt': 'This should return the last item of a non-empty list. Does it meet that contract?',
            'reference_code': 'def last_item(items):\n    return items[len(items) - 1]',
            'checks': [{'input': '[1, 2]', 'expected': '2'}],
            'mutation': {'family': 'boundary', 'line': 2, 'from': 'len(items) - 1', 'to': 'len(items)'},
            'explanation': 'len(items) is one past the last valid index, so it raises IndexError.',
            'key_points': ['len(items) is one past the last valid index', 'valid indexes stop at len(items) - 1'],
            'hint': 'Which index is last?', 'bug_family': 'boundary', 'fix': 'return items[len(items) - 1]',
        }
        spec = {'language': 'Python', 'task': 'check', 'level': 'intro', 'required_verdict': 'buggy',
                'session_id': 'no-timeout-1'}
        with mock.patch.object(code_verify, '_coach_json', side_effect=[author, _core_verifier('buggy', 2), _meta_verifier()]) as coach:
            live = code_verify.generate_live_card(spec, {})
        self.assertIsNotNone(live)
        self.assertEqual(len(coach.call_args_list), 3)
        self.assertEqual([call[0][0] for call in coach.call_args_list],
                         ['code_generate', 'code_verify', 'code_verify_meta'])
        for call in coach.call_args_list:
            self.assertNotIn('timeout', call.kwargs)
            self.assertEqual(call.kwargs.get('thinking'), 'high')

    def test_live_author_tolerates_missing_trace_and_fix_option_aliases(self):
        # Live authors may omit or slightly mis-shape optional trace/option fields.
        # A malformed optional trace must not block an otherwise valid card.
        author = {
            'language': 'Python', 'task': 'check', 'verdict': 'buggy', 'difficulty': 'intro',
            'title': 'Check this function',
            'prompt': 'This should return the last item of a non-empty list. Does it meet that contract?',
            'reference_code': 'def last_item(items):\n    return items[len(items) - 1]',
            'checks': [{'input': '[1, 2]', 'expected': '2'}],
            'trace_cases': [{'input': '[1, 2]', 'steps': [{'line': 99, 'vars': [], 'note': 'bad line'}]}],
            'mutation': {'family': 'boundary', 'line': 2, 'from': 'len(items) - 1', 'to': 'len(items)'},
            'explanation': 'len(items) is one past the last valid index, so it raises IndexError.',
            'key_points': ['len(items) is one past the last valid index', 'valid indexes stop at len(items) - 1'],
            'hint': 'Which index is last?', 'bug_family': 'boundary', 'fix': 'return items[len(items) - 1]',
        }
        spec = {'language': 'Python', 'task': 'check', 'level': 'intro', 'required_verdict': 'buggy'}
        block, err = code_verify.apply_author_payload(author, spec)
        self.assertFalse(err)
        self.assertIsNotNone(block)
        self.assertNotIn('trace_cases', block)
        self.assertEqual(len(block.get('checks') or []), 1)

        fix_author = {
            'language': 'JavaScript', 'task': 'fix', 'verdict': 'buggy', 'difficulty': 'intro',
            'title': 'Weekend check',
            'prompt': 'This function should return true only for Saturday or Sunday.',
            'reference_code': 'function isWeekend(day) {\n  return day === "Saturday" || day === "Sunday";\n}',
            'checks': [{'input': '"Sunday"', 'expected': 'true'}],
            'mutation': {'family': 'control_logic', 'line': 2, 'from': 'day === "Saturday" || day === "Sunday"', 'to': 'day === "Saturday" || "Sunday"'},
            'explanation': 'The right side is a non-empty string, so the condition is always truthy.',
            'key_points': ['the right side is a non-empty string', 'the OR condition is always truthy'],
            'hint': 'Check both sides of the OR.', 'bug_family': 'control_logic',
            'fix': '  return day === "Saturday" || day === "Sunday";',
            'fix_options': [
                {'label': 'A', 'code': '  return day === "Saturday" || day === "Sunday";', 'correct': True, 'say': 'Compares both', 'why': 'Both sides check day.'},
                {'label': 'B', 'code': '  return day === "Saturday" || day;', 'correct': False, 'say': 'Still truthy', 'why': 'A non-empty day string is truthy.'},
                {'label': 'C', 'code': '  return "Saturday" || day === "Sunday";', 'correct': False, 'say': 'First side always truthy', 'why': 'The first operand makes the check always true.'},
                {'label': 'D', 'code': '  return day == "Saturday" || day === "Sunday";', 'correct': False, 'say': 'Loose equality', 'why': 'The bare string matches are still wrong.'},
            ],
            'accepted_fixes': [{'label': 'A', 'code': '  return day === "Saturday" || day === "Sunday";', 'kind': 'minimal', 'say': 'Compares both'}],
            'fix_points': ['the right operand is a bare string', 'every non-empty day returns true'],
            'fix_hints': ['Inspect both operands of OR.'],
        }
        fix_spec = {'language': 'JavaScript', 'task': 'fix', 'level': 'intro', 'session_id': 'mock-js-fix'}
        with mock.patch.object(code_verify, '_coach_json', side_effect=[fix_author, _core_verifier('buggy', 2), _meta_verifier()]):
            live = code_verify.generate_live_card(fix_spec, {})
        self.assertIsNotNone(live)
        block = live['block']
        self.assertEqual(block.get('task'), 'fix')
        self.assertNotIn('trace_cases', block)
        self.assertEqual(len(block.get('fix_options') or []), 4)
        self.assertTrue(all(o.get('line') == 2 for o in block.get('fix_options') or []))
        self.assertEqual([o['id'] for o in block['fix_options']], ['A', 'B', 'C', 'D'])
        self.assertTrue(block['fix_options'][0]['correct'])
        self.assertEqual(block['accepted_fixes'][0]['replacement'], 'return day === "Saturday" || day === "Sunday";')

    def test_live_generation_accepts_java_and_non_python_languages(self):
        author = {
            'language': 'Java', 'task': 'check', 'verdict': 'buggy', 'difficulty': 'core',
            'title': 'Check this loop',
            'prompt': 'This method should add all values in the array. Does it meet the contract?',
            'reference_code': 'int sum(int[] a) {\n    int total = 0;\n    for (int n : a) total += n;\n    return total;\n}',
            'checks': [{'input': '[1,2,3]', 'expected': '6'}, {'input': '[]', 'expected': '0'}],
            'trace_cases': [{'input': '[1,2,3]', 'steps': [{'line': 2, 'vars': [{'name': 'total', 'value': '1'}], 'note': 'Starts at 1.'}]}],
            'mutation': {'family': 'data_state', 'line': 2, 'from': 'int total = 0', 'to': 'int total = 1'},
            'explanation': 'total starts at 1 so every sum is one too high.',
            'key_points': ['total starts at 1 instead of 0', 'every sum is off by one'],
            'hint': 'Which line sets the starting total?', 'bug_family': 'data_state',
            'fix': '    int total = 0;',
        }
        spec = {'language': 'Java', 'task': 'check', 'level': 'core', 'required_verdict': 'buggy',
                'session_id': 'mock-java-1'}
        seq = [author, _core_verifier('buggy', 2), _meta_verifier()]
        with mock.patch.object(code_verify, '_coach_json', side_effect=seq):
            live = code_verify.generate_live_card(spec, {})
        self.assertIsNotNone(live)
        self.assertEqual(live['block']['language'], 'Java')
        self.assertEqual(live['block']['code'].split('\n')[1].strip(), 'int total = 1;')

    def test_trace_cases_validation_projection_and_deck_validator(self):
        self.assertEqual(code_verify.validate_deck(), [])
        deck = code_verify.load_deck()
        self.assertGreaterEqual(len(deck), 18)
        self.assertTrue(all(entry['block'].get('trace_cases') for entry in deck))
        block = _deck_card('Python', 'check', 'buggy')
        self.assertTrue(block.get('trace_cases'))
        pre = code_verify.project_block(block, None)
        self.assertIn('trace_cases', pre)
        self.assertEqual(pre['trace_cases'][0]['input'], block['trace_cases'][0]['input'])
        bad = json.loads(json.dumps(block))
        bad['trace_cases'] = [{'input': '[1]', 'steps': [{'line': 99, 'vars': [{'name': 'x', 'value': '1'}], 'note': 'bad'}]}]
        self.assertIsNone(lb.normalize_study_block(bad)[0])
        bad2 = json.loads(json.dumps(block))
        bad2['trace_cases'] = [{'input': '[1]', 'steps': [{'line': 1, 'vars': [], 'note': ''}]}]
        self.assertIsNone(lb.normalize_study_block(bad2)[0])

    def test_classify_required_verdict_and_secret_screen(self):
        sound = code_verify.classify_request('Code Sense 1 of 4: Give me a sound Python practice code check.', None, {}, None)
        self.assertEqual((sound['language'], sound['required_verdict']), ('Python', 'sound'))
        buggy = code_verify.classify_request('Code Sense 2 of 4: Give me a buggy Java practice code check.', None, {}, None)
        self.assertEqual((buggy['language'], buggy['required_verdict']), ('Java', 'buggy'))
        secret = code_verify.classify_request('Check this code:\n```python\nAPI_KEY = "sk-1234567890abcdefghijklmnop"\n```', None, {}, None)
        self.assertTrue(secret.get('pasted_secret'))
        self.assertFalse(secret.get('pasted'))

    def test_pending_language_answer_is_classified_conversationally(self):
        vstate = {'verify': {'pending': {'kind': 'language', 'task': 'check', 'level': 'core',
                                         'required_verdict': 'sound'}}}
        spec = code_verify.classify_request('Python Standard', None, {}, vstate)
        self.assertIsNotNone(spec)
        self.assertEqual((spec['language'], spec['task'], spec['level'], spec['required_verdict'], spec['ask_language']),
                         ('Python', 'check', 'core', 'sound', False))
        self.assertTrue(spec['from_pending'])
        fix_spec = code_verify.classify_request('Java Challenge fix', None, {}, vstate)
        self.assertEqual((fix_spec['language'], fix_spec['task'], fix_spec['level'], fix_spec['required_verdict']),
                         ('Java', 'fix', 'stretch', 'buggy'))
        unclear = code_verify.classify_request('hmm', None, {}, vstate)
        self.assertTrue(unclear.get('clarify_language'))
        self.assertTrue(unclear.get('ask_language'))
        vpaste = {'verify': {'pending': {'kind': 'language', 'task': 'check', 'level': 'core',
                                         'pasted_code': 'public int add(int a, int b) {\n  return a - b;\n}'}}}
        pasted = code_verify.classify_request('Java', None, {}, vpaste)
        self.assertTrue(pasted['pasted'])
        self.assertEqual(pasted['language'], 'Java')
        self.assertFalse(pasted['ask_language'])
        vneed = {'verify': {'pending': {'kind': 'paste', 'task': 'check', 'level': 'core', 'language': 'Java'}}}
        pasted2 = code_verify.classify_request('public int add(int a, int b) {\n  return a - b;\n}', None, {}, vneed)
        self.assertTrue(pasted2['pasted'])
        self.assertEqual(pasted2['language'], 'Java')
        canceled = code_verify.classify_request('cancel', None, {}, vstate)
        self.assertTrue(canceled.get('cancel_pending'))
        self.assertTrue(code_verify.update_verify_state_after_card(vstate, _deck_card('Python', 'check', 'sound'))['pending'] == {})

    def test_pool_feedback_flags_and_family_helpers(self):
        block = _deck_card('Python', 'fix', 'buggy')
        state = code_verify.update_verify_state_after_card({}, block, source='generated')
        self.assertTrue(state['pool'])
        entry = state['pool'][0]
        self.assertNotIn('block', entry)
        for key in ('verdict', 'line', 'explanation', 'fix', 'fix_options', 'accepted_fixes', 'checks'):
            self.assertNotIn(key, entry)
        pooled = {'verify': {'pool': [{'fp': 'abc', 'block': block}]}}
        pub = code_verify.verify_state_public(pooled)
        self.assertNotIn('block', pub['pool'][0])
        for key in ('verdict', 'line', 'explanation', 'fix', 'fix_options'):
            self.assertNotIn(key, pub['pool'][0])
        sound = _deck_card('Python', 'check', 'sound')
        wrong = lb.evaluate_code_review(sound, action='check', verdict_choice='sound', explanation='xx')
        fb = code_verify.judge_feedback(sound, wrong)
        self.assertIn('covered', fb)
        self.assertIn('missed_count', fb)
        self.assertNotIn('missed', fb)
        wit = code_verify.witness_payload(sound, wrong)
        self.assertTrue(wit and wit['input'] and wit['expected'])
        with mock.patch.dict(os.environ, {'ZIVO_VERIFY_GATE': '0'}):
            self.assertIsNone(code_verify.generate_live_card(
                {'language': 'Rust', 'task': 'check', 'level': 'core', 'session_id': 'flag-gate'},
                {}))
        with mock.patch.dict(os.environ, {'ZIVO_VERIFY_FIX': '0'}):
            spec = code_verify.classify_request('Give me a Rust practice code fix.', None, {}, None)
            self.assertEqual(spec['task'], 'check')
        fam_state = code_verify.record_family_outcome(
            {}, {'bug_family': 'boundary', 'status': 'wrong', 'first_attempt': True, 'fix_ok': False})
        self.assertEqual(fam_state['families']['boundary']['wrong'], 1)
        weak = code_verify.classify_request(
            'Give me another practice code check.', None, {'code': {'lang': 'Python'}},
            {'verify': fam_state})
        self.assertEqual(weak['family'], 'boundary')

    def test_review_pasted_code_uses_blind_gate(self):
        message = 'Check this code:\n```python\ndef total(xs):\n    return sum(xs) + 1\n```'
        spec = code_verify.classify_request(message, None, {}, None)
        self.assertTrue(spec['pasted'])
        self.assertEqual(spec['language'], 'Python')
        paste = {
            'verdict': 'buggy', 'line': 2, 'line_end': 2,
            'title': 'Check your sum', 'prompt': 'This should return the sum of a list.',
            'explanation': 'Adding 1 makes every total one too high.',
            'key_points': ['the extra 1 makes the total too high', 'the contract asks for plain sum'],
            'hint': 'Look at the return line.', 'fix': 'return sum(xs)',
            'bug_family': 'numeric_text',
            'checks': [{'input': '[1, 2]', 'expected': '3'}],
            'trace_cases': [{'input': '[1, 2]', 'steps': [{'line': 2, 'vars': [{'name': 'result', 'value': '4'}], 'note': 'Adds an extra 1.'}]}],
        }
        with mock.patch.object(code_verify, '_coach_json', side_effect=[paste, _core_verifier('buggy', 2), _meta_verifier()]) as coach:
            picked, err = code_verify.review_pasted_code(
                message, spec['pasted_code'], spec['language'], spec)
        self.assertFalse(err)
        self.assertIsNotNone(picked)
        self.assertEqual(picked['source'], 'pasted')
        self.assertEqual(picked['block']['check_meta']['source'], 'pasted')
        self.assertEqual(picked['block']['line'], 2)
        self.assertEqual([call[0][0] for call in coach.call_args_list],
                         ['code_review_paste', 'code_verify', 'code_verify_meta'])
        for call in coach.call_args_list:
            self.assertNotIn('timeout', call.kwargs)
            self.assertEqual(call.kwargs.get('thinking'), 'high')

    def test_live_generation_avoids_recent_duplicates_and_reports_progress(self):
        author = {
            'language': 'Python', 'task': 'check', 'verdict': 'buggy', 'difficulty': 'intro',
            'title': 'Check this sum function',
            'prompt': 'This should return the sum of a non-empty list. Does it meet that contract?',
            'reference_code': 'def total(nums):\n    return sum(nums)',
            'checks': [{'input': '[1, 2]', 'expected': '3'}, {'input': '[4]', 'expected': '4'}],
            'trace_cases': [{'input': '[1, 2]', 'steps': [{'line': 2, 'vars': [{'name': 'result', 'value': '4'}], 'note': 'Adds an extra 1.'}]}],
            'mutation': {'family': 'numeric_text', 'line': 2, 'from': 'sum(nums)', 'to': 'sum(nums) + 1'},
            'explanation': 'Adding 1 makes every total one too high.',
            'key_points': ['the total adds an extra 1', 'the contract asks for the plain sum'],
            'hint': 'Compare the returned value with sum.', 'bug_family': 'numeric_text',
            'fix': '    return sum(nums)',
        }
        fresh = dict(author, title='Check this product function',
                     prompt='This should return the product of a non-empty list. Does it meet that contract?',
                     reference_code='def product(nums):\n    out = 1\n    for n in nums:\n        out *= n\n    return out',
                     mutation={'family': 'data_state', 'line': 2, 'from': 'out = 1', 'to': 'out = 0'},
                     explanation='Starting at 0 keeps every product at 0.',
                     key_points=['out starts at 0 instead of 1', 'every product becomes 0'],
                     fix='    out = 1', checks=[{'input': '[2, 3]', 'expected': '6'}, {'input': '[5]', 'expected': '5'}],
                     trace_cases=[{'input': '[2, 3]', 'steps': [{'line': 2, 'vars': [{'name': 'out', 'value': '0'}], 'note': 'Starts at 0.'}]}])
        vstate = {'pool': [{'block': {'title': 'Old', 'prompt': author['prompt'], 'verdict': 'buggy'}}]}
        spec = {'language': 'Python', 'task': 'check', 'level': 'intro', 'required_verdict': 'buggy',
                'session_id': 'mock-dedupe-1'}
        seq = [author, fresh, _core_verifier('buggy', 2), _meta_verifier()]
        progress = []
        with mock.patch.object(code_verify, '_coach_json', side_effect=seq) as coach:
            live = code_verify.generate_live_card(spec, vstate, on_progress=progress.append)
        self.assertIsNotNone(live)
        self.assertEqual(live['block']['prompt'], fresh['prompt'])
        first_req = coach.call_args_list[0][0][1]
        self.assertEqual(first_req['recent_cards'][0]['prompt'], author['prompt'])
        second_req = coach.call_args_list[1][0][1]
        self.assertIn('repeats a recent prompt', second_req.get('repair_note', ''))
        self.assertEqual(progress, ['code_gen', 'code_gen', 'code_verify', 'code_verify_meta'])

    def test_split_verifier_isolates_blind_payload_and_checks_metadata(self):
        author = {
            'language': 'Python', 'task': 'check', 'verdict': 'buggy', 'difficulty': 'intro',
            'title': 'Check this list helper',
            'prompt': 'This should return the last item of a non-empty list. Does it meet that contract?',
            'reference_code': 'def last_item(items):\n    return items[len(items) - 1]',
            'checks': [{'input': '[1, 2]', 'expected': '2'}],
            'trace_cases': [{'input': '[1, 2]', 'steps': [{'line': 2, 'vars': [{'name': 'result', 'value': '2'}], 'note': 'Returns the last item.'}]}],
            'mutation': {'family': 'boundary', 'line': 2, 'from': 'len(items) - 1', 'to': 'len(items)'},
            'explanation': 'len(items) is one past the last valid index, so it raises IndexError.',
            'key_points': ['len(items) is one past the last valid index', 'valid indexes stop at len(items) - 1'],
            'hint': 'Which index is last?', 'bug_family': 'boundary', 'fix': 'return items[len(items) - 1]',
        }
        spec = {'language': 'Python', 'task': 'check', 'level': 'intro', 'required_verdict': 'buggy',
                'session_id': 'split-verifier-1'}
        progress = []
        seq = [author, _core_verifier('buggy', 2), _meta_verifier()]
        with mock.patch.object(code_verify, '_coach_json', side_effect=seq) as coach:
            live = code_verify.generate_live_card(spec, {}, on_progress=progress.append)
        self.assertIsNotNone(live)
        self.assertEqual(progress, ['code_gen', 'code_verify', 'code_verify_meta'])
        core_call = coach.call_args_list[1]
        self.assertEqual(core_call[0][0], 'code_verify')
        self.assertEqual(core_call[0][1], {'language': 'Python', 'task': 'check',
                                           'prompt': author['prompt'],
                                           'code': 'def last_item(items):\n    return items[len(items)]'})
        meta_call = coach.call_args_list[2]
        self.assertEqual(meta_call[0][0], 'code_verify_meta')
        meta_payload = meta_call[0][1]
        self.assertIn('checks', meta_payload)
        self.assertIn('trace_cases', meta_payload)
        self.assertIn('reference_code', meta_payload)
        self.assertEqual(meta_payload.get('fix'), 'return items[len(items) - 1]')
        self.assertEqual(meta_payload.get('verdict'), 'buggy')

    def test_verifier_requires_quality_evidence_and_metadata_flags(self):
        buggy = _deck_card('Python', 'check', 'buggy')
        sound = _deck_card('Python', 'check', 'sound')
        buggy_line = int(buggy.get('line') or 1)
        with mock.patch.object(code_verify, '_coach_json', return_value=_core_verifier('buggy', buggy_line, failing_input='', expected='x', actual='y')):
            ok, reason, _parsed = code_verify._verify_candidate(buggy, {})
        self.assertFalse(ok)
        self.assertIn('failing input', reason)
        with mock.patch.object(code_verify, '_coach_json', return_value=_core_verifier('sound', edge_cases=[])):
            ok, reason, _parsed = code_verify._verify_candidate(sound, {})
        self.assertFalse(ok)
        self.assertIn('edge cases', reason)
        with mock.patch.object(code_verify, '_coach_json', return_value=_meta_verifier(trace_ok=False, issue='trace line 2 is wrong')):
            ok, reason, _parsed = code_verify._verify_metadata(buggy)
        self.assertFalse(ok)
        self.assertIn('trace steps', reason)
        self.assertIn('trace line 2 is wrong', reason)

    def test_challenge_best_of_two_uses_critic_and_records_metrics(self):
        author1 = {
            'language': 'Python', 'task': 'check', 'verdict': 'buggy', 'difficulty': 'stretch',
            'title': 'Check this list helper',
            'prompt': 'This should return the last item of a non-empty list. Does it meet that contract?',
            'reference_code': 'def last_item(items):\n    return items[len(items) - 1]',
            'checks': [{'input': '[1, 2]', 'expected': '2'}],
            'mutation': {'family': 'boundary', 'line': 2, 'from': 'len(items) - 1', 'to': 'len(items)'},
            'explanation': 'len(items) is one past the last valid index, so it raises IndexError.',
            'key_points': ['len(items) is one past the last valid index', 'valid indexes stop at len(items) - 1'],
            'hint': 'Which index is last?', 'bug_family': 'boundary', 'fix': 'return items[len(items) - 1]',
        }
        author2 = {
            'language': 'Python', 'task': 'check', 'verdict': 'buggy', 'difficulty': 'stretch',
            'title': 'Check this positive counter',
            'prompt': 'This function should count strictly positive numbers. Does it meet that contract?',
            'reference_code': 'def count_positive(nums):\n    count = 0\n    for n in nums:\n        if n > 0:\n            count += 1\n    return count',
            'checks': [{'input': '[1, 0, -2]', 'expected': '1'}],
            'mutation': {'family': 'boundary', 'line': 4, 'from': 'if n > 0:', 'to': 'if n >= 0:'},
            'explanation': 'Counting zero makes the result one too high when zero appears.',
            'key_points': ['zero is not strictly positive', 'the test includes zero'],
            'hint': 'Check what happens for zero.', 'bug_family': 'boundary',
            'fix': '        if n > 0:',
        }
        spec = {'language': 'Python', 'task': 'check', 'level': 'stretch', 'required_verdict': 'buggy',
                'session_id': 'best-of-1'}
        critic = {'winner': 2, 'reason': 'Candidate 2 is clearer and more precise.',
                  'scores': [
                      {'candidate': 1, 'clarity': 4, 'unambiguity': 4, 'bug_quality': 4, 'freshness': 3},
                      {'candidate': 2, 'clarity': 5, 'unambiguity': 5, 'bug_quality': 5, 'freshness': 5},
                  ]}
        seq = [author1, _core_verifier('buggy', 2), _meta_verifier(),
               author2, _core_verifier('buggy', 4), _meta_verifier(), critic]
        progress = []
        before = code_verify.live_quality_metrics()
        with mock.patch.object(code_verify, '_coach_json', side_effect=seq) as coach:
            live = code_verify.generate_live_card(spec, {}, on_progress=progress.append)
        after = code_verify.live_quality_metrics()
        self.assertIsNotNone(live)
        self.assertEqual(live['block']['title'], author2['title'])
        self.assertEqual([call[0][0] for call in coach.call_args_list],
                         ['code_generate', 'code_verify', 'code_verify_meta',
                          'code_generate', 'code_verify', 'code_verify_meta', 'code_pick'])
        self.assertEqual(progress, ['code_gen', 'code_verify', 'code_verify_meta',
                                    'code_gen', 'code_verify', 'code_verify_meta', 'code_pick'])
        second_author_req = coach.call_args_list[3][0][1]
        self.assertTrue(second_author_req.get('exclude_fps'))
        self.assertEqual(second_author_req['recent_cards'][-1]['prompt'], author1['prompt'])
        self.assertEqual(after['author_calls'] - before['author_calls'], 2)
        self.assertEqual(after['core_checks'] - before['core_checks'], 2)
        self.assertEqual(after['meta_checks'] - before['meta_checks'], 2)
        self.assertEqual(after['critic_calls'] - before['critic_calls'], 1)
        self.assertEqual(after['critic_picks'] - before['critic_picks'], 1)
        self.assertEqual(after['best_of_runs'] - before['best_of_runs'], 1)
        self.assertEqual(after['best_of_candidates'] - before['best_of_candidates'], 2)
        self.assertEqual(after['live_cards_ok'] - before['live_cards_ok'], 1)
        self.assertTrue(after['last']['ok'])
        self.assertTrue(after['last']['critic_ok'])

    def test_best_of_critic_failure_falls_back_deterministically(self):
        b1 = _deck_card('Python', 'check', 'buggy')
        b2 = json.loads(json.dumps(b1))
        b2.pop('trace_cases', None)
        b2['prompt'] = 'A different contract sentence.'
        spec = {'language': 'Python', 'task': 'check', 'level': 'stretch', 'required_verdict': 'buggy'}
        before = code_verify.live_quality_metrics()
        with mock.patch.object(code_verify, '_coach_json', return_value=None):
            picked, meta = code_verify._pick_best_candidate(
                [{'block': b1, 'fp': 'fp1'}, {'block': b2, 'fp': 'fp2'}], spec)
        after = code_verify.live_quality_metrics()
        self.assertFalse(meta['critic_ok'])
        self.assertEqual(picked['fp'], 'fp1')
        self.assertEqual(after['critic_calls'] - before['critic_calls'], 1)
        self.assertEqual(after['critic_fallbacks'] - before['critic_fallbacks'], 1)

    def test_quality_eval_fixture_and_script(self):
        script = Path(__file__).resolve().parent / 'scripts' / 'eval_codereview_quality.py'
        spec = importlib.util.spec_from_file_location('eval_codereview_quality', script)
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(mod)
        fixture = mod.load_fixture()
        self.assertEqual(mod.validate_fixture(fixture), [])
        self.assertGreaterEqual(len(fixture['specs']), 6)
        languages = {item['language'] for item in fixture['specs']}
        self.assertGreaterEqual(len(languages), 4)
        self.assertTrue(any(item['level'] == 'stretch' for item in fixture['specs']))
        self.assertTrue(any(item['task'] == 'fix' for item in fixture['specs']))

        def fake_runner(spec_n, _vstate):
            block = {
                'language': spec_n['language'],
                'task': spec_n['task'],
                'verdict': spec_n.get('required_verdict') or 'buggy',
                'trace_cases': [{'input': 'x', 'steps': []}],
                'checks': [{'input': 'x', 'expected': 'y'}],
            }
            return {'block': block, 'fp': spec_n['id']}

        summary = mod.evaluate(fake_runner, fixture, runs=1)
        self.assertEqual(summary['total'], len(fixture['specs']))
        self.assertEqual(summary['acceptance_rate'], 1.0)
        self.assertEqual(summary['verdict_match_rate'], 1.0)
        self.assertEqual(summary['task_match_rate'], 1.0)
        self.assertEqual(summary['duplicate_rate'], 0.0)

    def test_live_generation_honours_cancel_before_calls(self):
        import threading
        ev = threading.Event()
        ev.set()
        spec = {'language': 'Rust', 'task': 'check', 'level': 'core', 'session_id': 'mock-cancel-1'}
        with mock.patch.object(code_verify, '_coach_json') as coach:
            live = code_verify.generate_live_card(spec, {}, cancel_event=ev)
        self.assertIsNone(live)
        coach.assert_not_called()
        with mock.patch.object(code_verify, 'pick_curated') as picker:
            fallback = code_verify.supply_card(spec, {}, {}, cancel_event=ev)
        self.assertIsNone(fallback)
        picker.assert_not_called()

    def test_live_generation_total_budget_stops_retrying(self):
        import time as _time
        author = {
            'language': 'Rust', 'task': 'check', 'verdict': 'buggy', 'difficulty': 'intro',
            'title': 'Check this function',
            'prompt': 'This should return the last item of a non-empty list. Does it meet that contract?',
            'reference_code': 'fn last(xs: &[i32]) -> i32 { *xs.last().unwrap() }',
            'checks': [{'input': '[1, 2]', 'expected': '2'}],
            'mutation': {'family': 'boundary', 'line': 2, 'from': 'xs.last().unwrap()', 'to': 'xs.first().unwrap()'},
            'explanation': 'It reads the first item instead of the last.',
            'key_points': ['first is not last', 'last item belongs at the end'],
            'hint': 'Which end does it read?', 'bug_family': 'boundary',
            'fix': '*xs.last().unwrap()',
        }
        progress = []

        def slow_coach(kind, payload, **kwargs):
            _time.sleep(0.06)
            return author

        spec = {'language': 'Rust', 'task': 'check', 'level': 'core', 'session_id': 'budget-1'}
        with mock.patch.dict(os.environ, {'ZIVO_VERIFY_GEN_BUDGET': '0.05'}), \
                mock.patch.object(code_verify, '_coach_json', side_effect=slow_coach) as coach:
            live = code_verify.generate_live_card(spec, {}, on_progress=progress.append)
        self.assertIsNone(live)
        self.assertEqual(len(coach.call_args_list), 1)
        self.assertEqual(progress, ['code_gen'])
        self.assertIn('deadline_at', coach.call_args_list[0].kwargs)
        self.assertIsInstance(coach.call_args_list[0].kwargs['deadline_at'], float)
        with mock.patch.dict(os.environ, {'ZIVO_VERIFY_GEN_BUDGET': '0.05'}), \
                mock.patch.object(code_verify, 'generate_live_card', return_value=None) as gen, \
                mock.patch.object(code_verify, 'pick_curated', return_value=None):
            picked = code_verify.supply_card(spec, {}, {})
        self.assertIsNone(picked)
        gen.assert_called_once()

    def test_coach_json_skips_expired_budget_without_running_pi(self):
        import time as _time
        import tutor_harness
        with mock.patch.object(tutor_harness, 'run_learning_coach') as runner:
            out = code_verify._coach_json('code_verify', {}, deadline_at=_time.time() - 1.0)
        self.assertIsNone(out)
        runner.assert_not_called()
        with mock.patch.dict(os.environ, {'ZIVO_VERIFY_CALL_TIMEOUT': '120'}), \
                mock.patch.object(tutor_harness, 'set_learning_coach_system_prompt'), \
                mock.patch.object(tutor_harness, 'run_learning_coach', return_value={'text': '{"ok": true}'}) as runner2:
            out2 = code_verify._coach_json('code_verify', {}, deadline_at=_time.time() + 2.0)
        self.assertEqual(out2, {'ok': True})
        self.assertLessEqual(runner2.call_args.kwargs.get('timeout'), 2.0)

    def test_flaw_sound_branch_is_accepted_and_graded(self):
        lesson, err = chat_learning.normalize_lesson_block({
            'flaw': {'title': 'Is it sound?', 'lines': ['x = 1', 'x += 1'],
                     'buggy': -1, 'why': 'The code adds one using a valid assignment.'}
        })
        self.assertIsNone(err)
        self.assertEqual(lesson['flaw']['buggy'], -1)
        res, _ = feature_learning_chat._flaw_local(lesson, {'choice': -1, 'text': 'x is incremented using a valid assignment', 'why': lesson['flaw']['why']})
        self.assertEqual(res['verdict'], 'correct')
        self.assertEqual(res['score'], 100)
        res2, _ = feature_learning_chat._flaw_local(lesson, {'choice': 0, 'text': 'line one is wrong', 'why': lesson['flaw']['why']})
        self.assertEqual(res2['verdict'], 'not yet')


class CodeVerifyHistoryTests(HistoryDbBase):
    def test_check_flow_persists_projects_and_locks(self):
        block = _deck_card('Python', 'check', 'sound')
        r = history_db.save_turn('cv-check-1', 'Check this Python code.', 'Check this code. Is it right?', blocks=[block])
        mid = r['assistant_message_id']
        got = history_db.get_session_with_messages('cv-check-1')['messages'][1]['blocks'][0]
        self.assertEqual(got['type'], 'codereview')
        self.assertNotIn('v', got)
        self.assertNotIn('explanation', got)
        self.assertNotIn('line', got)
        wrong = history_db.save_code_review('cv-check-1', mid, 0, [2], _reason(block),
                                            'check', verdict_choice='buggy')
        self.assertFalse(wrong['locked'])
        self.assertEqual((wrong['state']['status'], wrong['state']['reason']), ('wrong', 'false_alarm'))
        no_reason = history_db.save_code_review('cv-check-1', mid, 0, [], 'xx', 'check', verdict_choice='sound')
        self.assertEqual((no_reason['state']['status'], no_reason['state']['reason']), ('wrong', 'missing_reason'))
        solved = history_db.save_code_review('cv-check-1', mid, 0, [], _reason(block), 'check', verdict_choice='sound')
        self.assertTrue(solved['locked'])
        self.assertEqual((solved['state']['status'], solved['state']['stage']), ('solved', 'done'))
        self.assertIn('explanation', solved.get('solution') or {})
        lock = history_db.save_code_review('cv-check-1', mid, 0, [2], 'regress', 'check', verdict_choice='buggy')
        self.assertTrue(lock['locked'])
        self.assertEqual(lock['state']['status'], 'solved')
        reloaded = history_db.get_session_with_messages('cv-check-1')['messages'][1]['blocks'][0]
        self.assertIn('explanation', reloaded)
        rep = history_db.save_code_review('cv-check-1', mid, 0, action='report', report_kind='wrong_snippet')
        self.assertTrue(rep['state']['reported'])
        self.assertEqual(rep['state']['report_kind'], 'wrong_snippet')

    def test_fix_stage_lock_flow_and_api(self):
        block = _deck_card('Python', 'fix', 'buggy')
        r = history_db.save_turn('cv-fix-1', 'Give me a Python code fix.', 'Check this code.', blocks=[block])
        mid = r['assistant_message_id']
        h = _FakeHandler('/api/code_review')
        tutor_app.H.api_code_review(h, {
            'session_id': 'cv-fix-1', 'message_id': mid, 'block_index': 0, 'action': 'check',
            'verdict_choice': 'buggy', 'marked': [block['line']], 'explanation': _reason(block),
        })
        self.assertEqual(h.sent[0], 200, h.sent)
        self.assertFalse(h.sent[1]['locked'])
        self.assertEqual((h.sent[1]['state']['stage'], h.sent[1]['state']['status']), ('fix', 'solved'))
        mid_block = history_db.get_session_with_messages('cv-fix-1')['messages'][1]['blocks'][0]
        self.assertIn('fix_options', mid_block)
        self.assertNotIn('fix', mid_block)
        self.assertTrue(all('correct' not in o for o in mid_block['fix_options']))
        wrong_id = next(o['id'] for o in block['fix_options'] if not o['correct'])
        h2 = _FakeHandler('/api/code_review')
        tutor_app.H.api_code_review(h2, {
            'session_id': 'cv-fix-1', 'message_id': mid, 'block_index': 0, 'action': 'fix',
            'fix_mode': 'choice', 'fix_choice': wrong_id,
        })
        self.assertEqual(h2.sent[0], 200)
        self.assertFalse(h2.sent[1]['locked'])
        self.assertEqual(h2.sent[1]['state']['fix_reason'], 'wrong_fix')
        self.assertTrue(h2.sent[1].get('fix_feedback'))
        correct_id = next(o['id'] for o in block['fix_options'] if o['correct'])
        h3 = _FakeHandler('/api/code_review')
        tutor_app.H.api_code_review(h3, {
            'session_id': 'cv-fix-1', 'message_id': mid, 'block_index': 0, 'action': 'fix',
            'fix_mode': 'choice', 'fix_choice': correct_id, 'fix_explanation': _fix_reason(block),
        })
        self.assertEqual(h3.sent[0], 200)
        self.assertTrue(h3.sent[1]['locked'])
        self.assertTrue(h3.sent[1]['state']['fix_ok'])
        self.assertEqual(h3.sent[1]['state']['stage'], 'done')
        full = history_db.get_session_with_messages('cv-fix-1')['messages'][1]['blocks'][0]
        self.assertEqual(full.get('fix'), block.get('fix'))
        h4 = _FakeHandler('/api/code_review')
        tutor_app.H.api_code_review(h4, {
            'session_id': 'cv-fix-1', 'message_id': mid, 'block_index': 0, 'action': 'fix',
            'fix_mode': 'edit', 'fix_input': 'total = 999',
        })
        self.assertEqual(h4.sent[0], 200)
        self.assertTrue(h4.sent[1]['locked'])
        self.assertTrue(h4.sent[1]['state']['fix_ok'])
        bad = _FakeHandler('/api/code_review')
        tutor_app.H.api_code_review(bad, {
            'session_id': 'cv-fix-1', 'message_id': mid, 'block_index': 0, 'action': 'check',
            'verdict_choice': 'unsure', 'marked': [], 'explanation': 'x',
        })
        self.assertEqual(bad.sent[0], 400)

    def test_live_fast_turn_api_chat_generates_curated_card_without_pi(self):
        sid = 'cv-fast-1'
        h = _FakeHandler()
        # No language pref yet -> asks language and never calls Pi.
        with mock.patch.object(tutor_app, 'run_tutor_turn', side_effect=AssertionError('Pi should not run')) as rt:
            tutor_app.H.api_chat(h, {'session_id': sid, 'text': 'Give me a practice code check.'})
        self.assertEqual(h.sent[0], 200, h.sent)
        self.assertTrue(h.sent[1].get('verify_language_ask'))
        self.assertEqual(h.sent[1]['blocks'], [])
        rt.assert_not_called()
        with mock.patch.object(code_verify, 'generate_live_card', return_value=None):
            h2 = _FakeHandler()
            with mock.patch.object(tutor_app, 'run_tutor_turn', side_effect=AssertionError('Pi should not run')):
                tutor_app.H.api_chat(h2, {'session_id': sid, 'text': 'Give me a Python practice code check.'})
            body = h2.sent[1]
            self.assertEqual(h2.sent[0], 200, body)
            self.assertEqual(body['verify']['language'], 'Python')
            self.assertEqual(len(body['blocks']), 1)
            block = body['blocks'][0]
            self.assertNotIn('v', block)
            self.assertNotIn('explanation', block)
            self.assertNotIn('line', block)
            saved = history_db.get_session_with_messages(sid)['messages'][-1]
            self.assertEqual(saved['blocks'][0]['type'], 'codereview')
            # Second check in the same session falls back to the next curated card.
            h3 = _FakeHandler()
            with mock.patch.object(tutor_app, 'run_tutor_turn', side_effect=AssertionError('Pi should not run')):
                tutor_app.H.api_chat(h3, {'session_id': sid, 'text': 'Give me another Python practice code check.'})
            self.assertEqual(h3.sent[0], 200)
            self.assertEqual(len(h3.sent[1]['blocks']), 1)

    def test_supply_prefers_live_generation_over_curated_deck(self):
        live = {'block': {'type': 'codereview', 'language': 'Rust', 'code': 'fn f() {}',
                          'check_meta': {'source': 'generated'}}, 'fp': 'fpx', 'source': 'generated'}
        spec = {'language': 'Rust', 'task': 'check', 'level': 'core', 'session_id': 'live-pref-1'}
        with mock.patch.object(code_verify, 'generate_live_card', return_value=live) as gen:
            picked = code_verify.supply_card(spec, {}, {})
        self.assertEqual(picked['source'], 'generated')
        self.assertEqual(picked['block']['language'], 'Rust')
        gen.assert_called_once()

    def test_language_registry_is_dynamic_and_covers_leetcode_languages(self):
        import code_languages
        old_live = os.environ.get('ZIVO_CODE_LANGS_LIVE')
        os.environ['ZIVO_CODE_LANGS_LIVE'] = '0'
        code_languages.reset_cache()
        try:
            langs = code_verify.available_languages()
            for name in ('C++', 'Java', 'Python3', 'Python', 'JavaScript', 'TypeScript', 'C#', 'C',
                         'Go', 'Kotlin', 'Swift', 'Rust', 'Ruby', 'PHP', 'Dart', 'Scala',
                         'Elixir', 'Erlang', 'Racket', 'Bash', 'MySQL', 'MS SQL Server',
                         'PostgreSQL', 'Oracle', 'Pandas', 'SQL'):
                self.assertIn(name, langs)
            self.assertEqual(code_languages.canonical_language('golang'), 'Go')
            self.assertEqual(code_languages.canonical_language('csharp'), 'C#')
            self.assertEqual(code_languages.canonical_language('postgres'), 'PostgreSQL')
            self.assertEqual(code_languages.detect_language('Check this code in Go.'), 'Go')
            self.assertEqual(code_languages.detect_language('Check this code, go easy on me.'), '')
            h = _FakeHandler('/api/learning/code_languages')
            feature_learning_chat.handle_get(h, '/api/learning/code_languages')
            self.assertEqual(h.sent[0], 200, h.sent)
            self.assertIn('Rust', h.sent[1]['languages'])
            self.assertEqual(h.sent[1]['source'], 'fallback')
        finally:
            if old_live is None:
                os.environ.pop('ZIVO_CODE_LANGS_LIVE', None)
            else:
                os.environ['ZIVO_CODE_LANGS_LIVE'] = old_live
            code_languages.reset_cache()

    def test_feedback_witness_and_unified_fix_stage(self):
        block = _deck_card('Python', 'check', 'buggy')
        r = history_db.save_turn('cv-feedback-1', 'Give me a Python practice code check.', 'Check this code.', blocks=[block])
        mid = r['assistant_message_id']
        wrong = history_db.save_code_review('cv-feedback-1', mid, 0, [block['line']], 'it is wrong',
                                            'check', verdict_choice='buggy')
        self.assertEqual(wrong['state']['reason'], 'missing_reason')
        self.assertIn('judge_feedback', wrong)
        self.assertNotIn('missed', wrong['judge_feedback'])
        self.assertGreaterEqual(wrong['judge_feedback']['missed_count'], 1)
        self.assertIn('witness', wrong)
        self.assertTrue(wrong['witness']['input'])
        self.assertFalse(wrong['locked'])
        solved = history_db.save_code_review('cv-feedback-1', mid, 0, [block['line']], _reason(block),
                                             'check', verdict_choice='buggy')
        self.assertEqual((solved['state']['status'], solved['state']['stage']), ('solved', 'fix'))
        self.assertFalse(solved['locked'])
        self.assertIn('missed', solved['judge_feedback'])
        fixed = history_db.save_code_review('cv-feedback-1', mid, 0, action='fix', fix_mode='edit',
                                            fix_input=block['fix'])
        self.assertEqual((fixed['state']['status'], fixed['state']['stage'], fixed['state']['fix_ok']),
                         ('solved', 'done', True))
        self.assertTrue(fixed['locked'])
        reloaded = history_db.get_session_with_messages('cv-feedback-1')['messages'][1]['blocks'][0]
        self.assertEqual(reloaded.get('fix'), block.get('fix'))

    def test_conversational_language_ask_persists_pending_and_answers(self):
        sid = 'cv-conv-1'
        h = _FakeHandler()
        with mock.patch.object(tutor_app, 'run_tutor_turn', side_effect=AssertionError('Pi should not run')):
            tutor_app.H.api_chat(h, {'session_id': sid, 'text': 'Check code'})
        self.assertEqual(h.sent[0], 200, h.sent)
        self.assertIn('Which language', h.sent[1]['reply'])
        self.assertTrue(h.sent[1].get('verify_language_ask'))
        self.assertEqual(h.sent[1]['blocks'], [])
        pending = chat_learning.get_state(sid)['verify']['pending']
        self.assertEqual((pending['kind'], pending['task'], pending['level']), ('language', 'check', 'core'))
        h2 = _FakeHandler()
        with mock.patch.object(tutor_app, 'run_tutor_turn', side_effect=AssertionError('Pi should not run')), \
             mock.patch.object(code_verify, 'generate_live_card', return_value=None):
            tutor_app.H.api_chat(h2, {'session_id': sid, 'text': 'Python Standard'})
        self.assertEqual(h2.sent[0], 200, h2.sent)
        body = h2.sent[1]
        self.assertEqual(body['verify']['language'], 'Python')
        self.assertEqual(len(body['blocks']), 1)
        self.assertEqual(body['blocks'][0]['language'], 'Python')
        self.assertEqual(chat_learning.get_state(sid)['verify']['pending'], {})

    def test_fast_turn_uses_eta_job_cancel_event(self):
        import threading
        from eta import context as eta_context
        ev = threading.Event()
        tokens = eta_context.set_job_context(job_id=None, schema_name='public', cancel_event=ev)
        try:
            self.assertIs(tutor_app._current_chat_cancel_event(), ev)
        finally:
            eta_context.reset_job_context(tokens)
        sid = 'cv-eta-cancel-1'

        def fake_supply(_spec, _state, _prefs, on_progress=None, cancel_event=None):
            self.assertIs(cancel_event, ev)
            ev.set()
            return None

        h = _FakeHandler()
        with mock.patch.object(tutor_app, '_current_chat_cancel_event', return_value=ev), \
                mock.patch.object(code_verify, 'supply_card', side_effect=fake_supply), \
                mock.patch.object(tutor_app, 'run_tutor_turn', side_effect=AssertionError('Pi should not run')):
            tutor_app.H.api_chat(h, {'session_id': sid, 'text': 'Give me a Rust practice code check.'})
        self.assertEqual(h.sent[0], 200, h.sent)
        self.assertTrue(h.sent[1].get('cancelled'))
        self.assertEqual(h.sent[1].get('session_id'), sid)
        self.assertNotIn(sid, tutor_app.active_chat_cancels)

    def test_needs_code_fast_turn_asks_for_paste(self):
        sid = 'cv-needs-code-1'
        h = _FakeHandler()
        with mock.patch.object(tutor_app, 'run_tutor_turn', side_effect=AssertionError('Pi should not run')):
            tutor_app.H.api_chat(h, {'session_id': sid, 'text': 'Fix this Java code.'})
        self.assertEqual(h.sent[0], 200, h.sent)
        body = h.sent[1]
        self.assertTrue(body['verify']['needs_code'])
        self.assertEqual(body['verify']['language'], 'Java')
        self.assertEqual(body['blocks'], [])
        self.assertIn('Paste', body['reply'])

    def test_pasted_secret_fast_turn_refuses_without_block(self):
        sid = 'cv-secret-1'
        h = _FakeHandler()
        with mock.patch.object(tutor_app, 'run_tutor_turn', side_effect=AssertionError('Pi should not run')):
            tutor_app.H.api_chat(h, {
                'session_id': sid,
                'text': 'Check this code:\n```python\npassword = "supersecret123"\n```',
            })
        self.assertEqual(h.sent[0], 200, h.sent)
        body = h.sent[1]
        self.assertTrue(body['verify']['pasted_secret'])
        self.assertEqual(body['blocks'], [])
        self.assertIn('Remove API keys', body['reply'])

    def test_live_failure_returns_retryable_verify_failure(self):
        sid = 'cv-fail-1'
        h = _FakeHandler()
        with mock.patch.object(code_verify, 'generate_live_card', return_value=None):
            tutor_app.H.api_chat(h, {'session_id': sid, 'text': 'Give me a Rust practice code check.'})
        self.assertEqual(h.sent[0], 200, h.sent)
        body = h.sent[1]
        self.assertTrue(body['verify']['failed'])
        self.assertEqual(body['verify']['language'], 'Rust')
        self.assertEqual(body['blocks'], [])
        self.assertIn('could not generate', body['reply'])

    def test_verify_set_pref_action_persists_language_and_level(self):
        h = _FakeHandler('/api/learning/action')
        feature_learning_chat.execute_action(h, {
            'action': 'verify_set', 'session_id': 'cv-pref-1', 'lang': 'javascript', 'level': 'stretch',
        })
        self.assertEqual(h.sent[0], 200, h.sent)
        prefs = chat_learning.load_prefs()
        self.assertEqual(prefs['code']['lang'], 'JavaScript')
        self.assertEqual(prefs['code']['level'], 'stretch')
        self.assertTrue(prefs['code']['asked_at'])
        h2 = _FakeHandler('/api/learning/action')
        feature_learning_chat.execute_action(h2, {
            'action': 'verify_set', 'session_id': 'cv-pref-1', 'lang': 'Python', 'level': 'intro', 'persist': False,
        })
        st = chat_learning.get_state('cv-pref-1')
        self.assertEqual(st['verify']['lang_override'], 'Python')
        self.assertEqual(st['verify']['level_override'], 'intro')
        self.assertEqual(chat_learning.load_prefs()['code']['lang'], 'JavaScript')


if __name__ == '__main__':
    unittest.main()
