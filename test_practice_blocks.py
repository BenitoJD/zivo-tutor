#!/usr/bin/env python3
"""Unit tests for deterministic practice block grading (practice_blocks.py)."""
import unittest

import practice_blocks as pb

SHORT = {
    'type': 'shortanswer', 'prompt': 'How many states are in India?',
    'accepted': ['28', 'twenty-eight', 'twenty eight'], 'explanation': 'India has 28 states.',
}
SHORT_NUMERIC = {
    'type': 'shortanswer', 'prompt': 'What is the speed?', 'accepted': ['10 m/s'],
    'numeric': {'value': 10.0, 'tolerance': 0.1, 'unit': 'm/s'}, 'explanation': '10 m/s.',
}
SHORT_CASE = {
    'type': 'shortanswer', 'prompt': 'Chemical symbol for sodium?', 'accepted': ['Na'],
    'case_sensitive': True, 'explanation': 'Na.',
}
CLOZE = {
    'type': 'cloze',
    'items': [
        {'text': 'The capital of France is {{Paris}} and the river is the {{Seine|River Seine}}.',
         'answers': [['Paris'], ['Seine', 'River Seine']]},
        {'text': 'Water freezes at {{0|zero}} degrees Celsius.'},
    ],
}
WORKED = {
    'type': 'worked', 'problem': 'A car travels 100 m in 10 s. Find its speed.',
    'steps': [{'title': 'Identify values', 'detail': 'distance = 100 m, time = 10 s'}, {'title': 'Divide', 'detail': '100 / 10'}],
    'answer': {'value': 10, 'unit': 'm/s', 'tolerance': 0.05}, 'explanation': '10 m/s.',
}


class NormalizeTests(unittest.TestCase):
    def test_normalize_answer_text(self):
        self.assertEqual(pb.normalize_answer_text('  Twenty   Eight. '), 'twenty eight')
        self.assertEqual(pb.normalize_answer_text('“Na”', case_sensitive=True), 'Na')
        self.assertEqual(pb.normalize_answer_text('na', case_sensitive=True), 'na')
        self.assertEqual(pb.normalize_answer_text('Café'), 'café')
        self.assertEqual(pb.normalize_answer_text('A - B'), 'a - b')
        self.assertEqual(pb.normalize_answer_text('hello,   world', strip_punct=False), 'hello, world')
        self.assertEqual(pb.normalize_answer_text(None), '')

    def test_parse_quantity(self):
        self.assertEqual(pb._parse_quantity('10 m/s'), (10.0, 'm/s'))
        self.assertEqual(pb._parse_quantity(' 3/4 '), (0.75, ''))
        self.assertEqual(pb._parse_quantity('1,200 kg'), (1200.0, 'kg'))
        self.assertEqual(pb._parse_quantity('2.5e3'), (2500.0, ''))
        self.assertEqual(pb._parse_quantity(''), (None, ''))
        self.assertEqual(pb._parse_quantity('abc'), (None, ''))


class ShortAnswerTests(unittest.TestCase):
    def test_accepted_bank_matching(self):
        for good in ['28', ' 28. ', 'twenty-eight', 'twenty eight', '  Twenty   Eight  ']:
            res = pb.grade_shortanswer(SHORT, good)
            self.assertTrue(res['correct'], good)
            self.assertEqual(res['reason'], 'Correct.')
        bad = pb.grade_shortanswer(SHORT, '29')
        self.assertFalse(bad['correct'])
        self.assertTrue(bad['reason'])
        self.assertFalse(pb.grade_shortanswer(SHORT, '')['correct'])
        self.assertFalse(pb.grade_shortanswer(SHORT, '   ')['correct'])
        self.assertIn('Type an answer', pb.grade_shortanswer(SHORT, '')['reason'])

    def test_numeric_and_units(self):
        self.assertTrue(pb.grade_shortanswer(SHORT_NUMERIC, '10')['correct'])
        self.assertTrue(pb.grade_shortanswer(SHORT_NUMERIC, '10.05 m/s')['correct'])
        self.assertTrue(pb.grade_shortanswer(SHORT_NUMERIC, '36 km/h')['correct'])
        self.assertTrue(pb.grade_shortanswer(SHORT_NUMERIC, '36 km/hr')['correct'])
        bad_unit = pb.grade_shortanswer(SHORT_NUMERIC, '10 kg')
        self.assertFalse(bad_unit['correct'])
        self.assertIn('unit', bad_unit['reason'].lower())
        self.assertFalse(pb.grade_shortanswer(SHORT_NUMERIC, '12 m/s')['correct'])
        self.assertFalse(pb.grade_shortanswer(SHORT_NUMERIC, 'not a number')['correct'])

    def test_case_sensitive_and_missing_block(self):
        self.assertTrue(pb.grade_shortanswer(SHORT_CASE, 'Na')['correct'])
        self.assertFalse(pb.grade_shortanswer(SHORT_CASE, 'na')['correct'])
        # Numeric-only accepted values accept equivalent numeric text.
        blk = {'type': 'shortanswer', 'accepted': ['56'], 'explanation': 'x'}
        self.assertTrue(pb.grade_shortanswer(blk, '56.0')['correct'])
        self.assertFalse(pb.grade_shortanswer(blk, '57')['correct'])
        self.assertFalse(pb.grade_shortanswer(None, 'x')['correct'])
        self.assertFalse(pb.grade_shortanswer({'type': 'shortanswer', 'accepted': []}, 'x')['correct'])

    def test_accepted_with_numeric_spec_prefers_exact_bank(self):
        res = pb.grade_shortanswer(SHORT_NUMERIC, '10 m/s')
        self.assertTrue(res['correct'])
        self.assertEqual(res.get('matched'), 'accepted')


class ClozeTests(unittest.TestCase):
    def test_full_and_partial_grading(self):
        res = pb.grade_cloze(CLOZE, ['Paris', 'Seine', '0'])
        self.assertTrue(res['correct'])
        self.assertEqual(res['score'], 3); self.assertEqual(res['total'], 3)
        self.assertEqual([b['correct'] for b in res['items'][0]['blanks']], [True, True])
        # Alternatives, case-insensitivity, punctuation trim
        res = pb.grade_cloze(CLOZE, [' paris. ', 'River Seine', 'zero'])
        self.assertTrue(res['correct'])
        partial = pb.grade_cloze(CLOZE, ['Paris', 'Thames', '0'])
        self.assertFalse(partial['correct'])
        self.assertEqual(partial['score'], 2)
        self.assertEqual(partial['items'][0]['blanks'][1]['correct'], False)
        self.assertFalse(partial['items'][0]['correct'])
        # Nested responses per item
        nested = pb.grade_cloze(CLOZE, [['Paris', 'Seine'], ['0']])
        self.assertTrue(nested['correct'])
        # Empty / short responses fail safely
        empty = pb.grade_cloze(CLOZE, [])
        self.assertFalse(empty['correct']); self.assertEqual(empty['score'], 0); self.assertEqual(empty['total'], 3)
        self.assertFalse(pb.grade_cloze(CLOZE, ['', '', ''])['correct'])
        self.assertFalse(pb.grade_cloze(None, [])['correct'])
        self.assertEqual(pb.grade_cloze({'type': 'cloze', 'items': []}, []) ['total'], 0)

    def test_cloze_blanks_extraction(self):
        blanks = pb.cloze_blanks(CLOZE['items'][0])
        self.assertEqual(len(blanks), 2)
        self.assertEqual(blanks[0][1], ['Paris'])
        self.assertEqual(blanks[1][1], ['Seine', 'River Seine'])


class WorkedTests(unittest.TestCase):
    def test_worked_numeric_and_units(self):
        self.assertTrue(pb.grade_worked(WORKED, '10 m/s')['correct'])
        self.assertTrue(pb.grade_worked(WORKED, '10.02 m/s')['correct'])
        self.assertTrue(pb.grade_worked(WORKED, '10')['correct'])
        self.assertTrue(pb.grade_worked(WORKED, '36 km/h')['correct'])
        wrong_unit = pb.grade_worked(WORKED, '10 kg')
        self.assertFalse(wrong_unit['correct'])
        self.assertFalse(pb.grade_worked(WORKED, '12 m/s')['correct'])
        self.assertFalse(pb.grade_worked(WORKED, '')['correct'])
        self.assertIn('final answer', pb.grade_worked(WORKED, '')['reason'].lower())
        accepted = {'type': 'worked', 'answer': {'accepted': ['x = 5', '5']}}
        self.assertTrue(pb.grade_worked(accepted, ' 5. ')['correct'])
        self.assertFalse(pb.grade_worked({'type': 'worked', 'answer': {}}, '5')['correct'])
        self.assertFalse(pb.grade_worked(None, '5')['correct'])
        relative = {'type': 'worked', 'answer': {'value': 100, 'rel_tolerance': 0.05}}
        self.assertTrue(pb.grade_worked(relative, '104')['correct'])
        self.assertFalse(pb.grade_worked(relative, '110')['correct'])

    def test_dispatch_and_public_progress(self):
        self.assertTrue(pb.grade_block(CLOZE, ['Paris', 'Seine', '0'])['correct'])
        self.assertTrue(pb.grade_block(SHORT, '28')['correct'])
        self.assertTrue(pb.grade_block(WORKED, '10 m/s')['correct'])
        self.assertFalse(pb.grade_block({'type': 'unknown'}, 'x')['correct'])
        self.assertFalse(pb.grade_block(None, 'x')['correct'])
        state = pb.public_progress(CLOZE, pb.grade_cloze(CLOZE, ['Paris', 'wrong', '0']))
        self.assertEqual(state['type'], 'cloze'); self.assertFalse(state['correct'])
        self.assertEqual(state['score'], 2); self.assertEqual(state['total'], 3)
        self.assertEqual(len(state['blanks']), 2)
        self.assertEqual(state['blanks'][0][1]['correct'], False)
        s2 = pb.public_progress(SHORT, pb.grade_shortanswer(SHORT, '28'))
        self.assertTrue(s2['correct']); self.assertEqual(s2['response'], '28')
        self.assertNotIn('accepted', state); self.assertNotIn('explanation', state)



ALGEBRA_SHORT = {
    'type': 'shortanswer', 'prompt': 'Factor x^2 - 1', 'explanation': 'Difference of squares.',
    'accepted': [], 'algebra': {'accepted': ['(x-1)(x+1)', 'x^2-1'], 'variables': ['x']},
}
ALGEBRA_WORKED = {
    'type': 'worked', 'problem': 'Simplify', 'steps': [{'title': 'a'}, {'title': 'b'}],
    'answer': {'algebra': {'accepted': ['x+1', '1+x'], 'variables': ['x']}},
}
STEP_BLOCK = {
    'type': 'worked', 'problem': 'p', 'steps': [
        {'title': 'Convert', 'check': {'numeric': {'value': 10, 'unit': 'm', 'tolerance': 0.1}}},
        {'title': 'Name', 'check': {'accepted': ['x=2', '2']}},
        {'title': 'Simplify', 'check': {'algebra': {'accepted': ['x+1'], 'variables': ['x']}}},
        {'title': 'No check'},
    ],
    'answer': {'value': 10, 'unit': 'm'},
}
SQL_REF = {
    'dataset': 'school', 'reference_sql': 'SELECT name FROM students ORDER BY name',
    'order_matters': True, 'float_tol': 1e-6, 'check_columns': True, 'max_rows': 200,
}


class AlgebraGradingTests(unittest.TestCase):
    def test_shortanswer_and_worked_algebra(self):
        res = pb.grade_shortanswer(ALGEBRA_SHORT, 'x^2 - 1')
        self.assertTrue(res['correct'])
        self.assertEqual(res['matched'], 'algebra')
        self.assertTrue(pb.grade_shortanswer(ALGEBRA_SHORT, '(x+1)(x-1)')['correct'])
        self.assertFalse(pb.grade_shortanswer(ALGEBRA_SHORT, 'x^2 + 1')['correct'])
        self.assertTrue(pb.grade_worked(ALGEBRA_WORKED, '1 + x')['correct'])
        self.assertEqual(pb.grade_worked(ALGEBRA_WORKED, 'x + 1')['matched'], 'algebra')
        self.assertFalse(pb.grade_worked(ALGEBRA_WORKED, 'x + 2')['correct'])
        self.assertTrue(pb.grade_block(ALGEBRA_SHORT, 'y=(x-1)(x+1)')['correct'])
        # Accepted and numeric checks keep priority over algebra.
        exact = {'type': 'shortanswer', 'accepted': ['x+1'], 'explanation': 'x',
                 'algebra': {'accepted': ['x+1'], 'variables': ['x']}}
        self.assertEqual(pb.grade_shortanswer(exact, 'x+1')['matched'], 'accepted')
        # Malformed algebra specs are ignored safely.
        bad = {'type': 'shortanswer', 'accepted': ['5'], 'explanation': 'x',
               'algebra': {'accepted': ['x'], 'variables': ['sin']}}
        self.assertTrue(pb.grade_shortanswer(bad, '5')['correct'])
        self.assertFalse(pb.grade_shortanswer(bad, 'x')['correct'])


class StepGradingTests(unittest.TestCase):
    def test_step_types_and_shape(self):
        num = pb.grade_step(STEP_BLOCK, 0, '10.05 m')
        self.assertTrue(num['correct'])
        self.assertEqual(num['matched'], 'numeric')
        self.assertEqual(set(num), {'correct', 'reason', 'step_index', 'matched'})
        self.assertEqual(num['step_index'], 0)
        wrong = pb.grade_step(STEP_BLOCK, 0, '12 m')
        self.assertFalse(wrong['correct'])
        self.assertEqual(wrong['matched'], '')
        self.assertTrue(pb.grade_step(STEP_BLOCK, 1, ' 2 ')['correct'])
        self.assertEqual(pb.grade_step(STEP_BLOCK, 1, '2')['matched'], 'accepted')
        alg = pb.grade_step(STEP_BLOCK, 2, '1+x')
        self.assertTrue(alg['correct'])
        self.assertEqual(alg['matched'], 'algebra')
        # Never leaks expected values or final answer.
        for res in (num, wrong, alg):
            self.assertEqual(set(res), {'correct', 'reason', 'step_index', 'matched'})
            self.assertNotIn('10', str(res.get('reason')) if not res['correct'] else '')
            self.assertNotIn('x+1', str(res['reason']))

    def test_step_validation_errors(self):
        for args in [(STEP_BLOCK, -1, 'x'), (STEP_BLOCK, 4, 'x'), (STEP_BLOCK, True, 'x'),
                     (STEP_BLOCK, '0', 'x'), (STEP_BLOCK, 0.0, 'x'), (STEP_BLOCK, 3, 'x'),
                     (None, 0, 'x'), ({'type': 'worked', 'steps': 'bad'}, 0, 'x')]:
            with self.assertRaises(ValueError):
                pb.grade_step(*args)
        with self.assertRaises(ValueError):
            pb.grade_step(STEP_BLOCK, 0, None)
        with self.assertRaises(ValueError):
            pb.grade_step(STEP_BLOCK, 0, True)
        num2 = pb.grade_step(STEP_BLOCK, 0, '10 m')
        state = pb.public_step_progress(STEP_BLOCK, 0, '10 m', num2)
        self.assertEqual(state['type'], 'worked')
        self.assertTrue(state['correct'])
        self.assertEqual(state['step_index'], 0)


class SqlGradingTests(unittest.TestCase):
    def test_sql_ordered_and_multiset_matching(self):
        block = {'type': 'sql', 'dataset': 'school'}
        ok = pb.grade_sql(block, 'SELECT name FROM students ORDER BY name', SQL_REF)
        self.assertTrue(ok['correct'])
        self.assertEqual(ok['matched'], 'sql')
        self.assertEqual(ok['columns'], ['name'])
        self.assertEqual(len(ok['rows']), 5)
        self.assertFalse(ok['truncated'])
        self.assertFalse(pb.grade_sql(block, 'SELECT name FROM students ORDER BY name DESC', SQL_REF)['correct'])
        unordered = dict(SQL_REF, order_matters=False)
        self.assertTrue(pb.grade_sql(block, 'SELECT name FROM students', unordered)['correct'])
        wrong_count = pb.grade_sql(block, 'SELECT name FROM students WHERE grade = 10', SQL_REF)
        self.assertFalse(wrong_count['correct'])
        self.assertEqual(len(wrong_count['rows']), 2)
        self.assertIn('rows', wrong_count['reason'].lower())

    def test_sql_columns_nulls_numbers_and_truncation(self):
        block = {'type': 'sql', 'dataset': 'shop'}
        ref = dict(SQL_REF, dataset='shop', reference_sql='SELECT name, city FROM customers ORDER BY id',
                   order_matters=True, check_columns=True)
        self.assertTrue(pb.grade_sql(block, 'SELECT name, city FROM customers ORDER BY id', ref)['correct'])
        self.assertTrue(pb.grade_sql(block, 'SELECT name AS n, city AS c FROM customers ORDER BY id', dict(ref, check_columns=False))['correct'])
        bad_cols = pb.grade_sql(block, 'SELECT name AS n, city AS c FROM customers ORDER BY id', ref)
        self.assertFalse(bad_cols['correct'])
        self.assertIn('column', bad_cols['reason'].lower())
        one_col = pb.grade_sql(block, 'SELECT name FROM customers ORDER BY id', ref)
        self.assertFalse(one_col['correct'])
        # NULL is distinct from text and numbers.
        null_ref = dict(SQL_REF, dataset='shop', reference_sql="SELECT id FROM customers WHERE city IS NULL", order_matters=False)
        self.assertTrue(pb.grade_sql(block, "SELECT id FROM customers WHERE city IS NULL", null_ref)['correct'])
        self.assertFalse(pb.grade_sql(block, "SELECT id FROM customers WHERE city = ''", null_ref)['correct'])
        # Numeric tolerance.
        price_ref = dict(SQL_REF, dataset='shop', reference_sql='SELECT price FROM products WHERE id = 1',
                         order_matters=False, float_tol=1e-3)
        self.assertTrue(pb.grade_sql(block, 'SELECT price + 0.0002 AS price FROM products WHERE id = 1', price_ref)['correct'])
        self.assertFalse(pb.grade_sql(block, 'SELECT price + 0.2 AS price FROM products WHERE id = 1', price_ref)['correct'])
        # Truncation / too many rows fails closed.
        huge_ref = dict(SQL_REF, reference_sql='SELECT 1')
        too_many = pb.grade_sql(block, 'SELECT a.id FROM students a, students b, students c, students d', huge_ref)
        self.assertFalse(too_many['correct'])
        self.assertTrue(too_many['truncated'])

    def test_sql_errors_never_leak_reference_sql(self):
        block = {'type': 'sql', 'dataset': 'school'}
        secret = 'SELECT name FROM students ORDER BY name'
        ref = dict(SQL_REF, reference_sql=secret)
        err = pb.grade_sql(block, 'SELECT missing_column FROM students', ref)
        self.assertFalse(err['correct'])
        self.assertNotIn(secret, err['reason'])
        self.assertNotIn('reference', err['reason'].lower())
        too_long = pb.grade_sql(block, 'SELECT ' + 'x' * 5000, ref)
        self.assertFalse(too_long['correct'])
        empty = pb.grade_sql(block, '', ref)
        self.assertFalse(empty['correct'])
        self.assertIn('SQL', empty['reason'])
        no_ref = pb.grade_sql(block, 'SELECT 1', None)
        self.assertFalse(no_ref['correct'])
        self.assertNotIn(secret, str(no_ref))
        bad_ds = pb.grade_sql(block, 'SELECT 1', dict(ref, dataset='nope'))
        self.assertFalse(bad_ds['correct'])
        state = pb.public_progress(block, {**pb.grade_sql(block, secret, ref), 'raw_input': secret})
        self.assertEqual(state['type'], 'sql')
        self.assertTrue(state['correct'])
        self.assertIn('columns', state)
        self.assertNotIn('reference_sql', state)

if __name__ == '__main__':
    unittest.main(verbosity=2)
