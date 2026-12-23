#!/usr/bin/env python3
"""Pure tests for static curriculum packs, topic normalization/matching and coverage."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import curriculum


class _FakeResult:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows


class _FakeConn:
    """Minimal DB-API-ish connection for coverage tests without PostgreSQL."""

    def __init__(self, review=(), bank=(), vocab=()):
        self.review = list(review)
        self.bank = list(bank)
        self.vocab = list(vocab)

    def execute(self, sql, params=None):
        if 'FROM review_items' in sql:
            return _FakeResult([{'topic': t} for t in self.review])
        if 'FROM question_bank' in sql:
            return _FakeResult([{'topic': t} for t in self.bank])
        if 'FROM vocabulary_entries' in sql:
            return _FakeResult([{'term': t, 'meaning': m} for t, m in self.vocab])
        return _FakeResult([])


class CurriculumFileTests(unittest.TestCase):
    def test_index_and_pack_files_are_valid_and_clean(self):
        root = Path(curriculum.CURRICULA_DIR)
        index = json.loads((root / 'index.json').read_text(encoding='utf-8'))
        self.assertEqual(index['version'], 1)
        self.assertEqual(len(index['packs']), 2)
        ids = {p['id'] for p in index['packs']}
        self.assertEqual(ids, {'cbse-class10-science', 'cbse-class10-maths'})
        forbidden = {chr(0x2012), chr(0x2013), chr(0x2014), chr(0x2015)}
        for meta in index['packs']:
            path = root / meta['file']
            self.assertTrue(path.is_file(), meta['file'])
            raw = path.read_text(encoding='utf-8')
            self.assertFalse(any(ch in raw for ch in forbidden), meta['file'])
            data = json.loads(raw)
            self.assertEqual(data['id'], meta['id'])
            self.assertEqual(data['subject'], meta['subject'])
            self.assertEqual(str(data['grade']), str(meta['grade']))
            self.assertEqual(data['board'], 'CBSE')
            topics = data['topics']
            self.assertGreaterEqual(len(topics), 10)
            self.assertLessEqual(len(topics), 16)
            self.assertEqual(len(topics), meta['topic_count'])
            topic_ids = [t['id'] for t in topics]
            codes = [t['code'] for t in topics]
            self.assertEqual(len(topic_ids), len(set(topic_ids)))
            self.assertEqual(len(codes), len(set(codes)))
            for t in topics:
                self.assertRegex(t['id'], r'^[a-z0-9][a-z0-9-]+$')
                self.assertTrue(t['code'])
                self.assertTrue(t['title'].strip())
                self.assertIsInstance(t['aliases'], list)
                self.assertIsInstance(t['keywords'], list)
                for a in t['aliases']:
                    self.assertEqual(a, a.lower())
                for k in t['keywords']:
                    self.assertEqual(k, k.lower())

    def test_expected_science_and_maths_topics_exist(self):
        sci = curriculum.get_pack('cbse-class10-science')
        maths = curriculum.get_pack('cbse-class10-maths')
        sci_titles = ' | '.join(t['title'] for t in sci['topics'])
        for needle in ('Chemical Reactions', 'Acids, Bases and Salts', 'Metals and Non-metals',
                       'Carbon and its Compounds', 'Life Processes', 'Control and Coordination',
                       'Heredity and Evolution', 'Light', 'Human Eye', 'Electricity',
                       'Magnetic Effects', 'Our Environment', 'Natural Resources'):
            self.assertIn(needle, sci_titles, needle)
        maths_titles = ' | '.join(t['title'] for t in maths['topics'])
        for needle in ('Real Numbers', 'Polynomials', 'Linear Equations', 'Quadratic Equations',
                       'Arithmetic Progressions', 'Triangles', 'Coordinate Geometry',
                       'Trigonometry', 'Circles', 'Areas Related to Circles',
                       'Surface Areas and Volumes', 'Statistics', 'Probability'):
            self.assertIn(needle, maths_titles, needle)


class NormalizeAndMatchTests(unittest.TestCase):
    def test_normalize_topic_deterministic(self):
        self.assertEqual(curriculum.normalize_topic('  Acids, Bases & Salts! '), 'acids bases and salts')
        self.assertEqual(curriculum.normalize_topic('Caf\u00e9 au lait'), 'cafe au lait')
        self.assertEqual(curriculum.normalize_topic("Ohm's Law"), 'ohms law')
        self.assertEqual(curriculum.normalize_topic('Non-metals & alloys'), 'non metals and alloys')
        self.assertEqual(curriculum.normalize_topic(None), '')
        self.assertEqual(curriculum.normalize_topic('   '), '')
        self.assertEqual(curriculum.normalize_topic('Light - Reflection'), 'light reflection')
        self.assertEqual(curriculum.normalize_topic('Caf\u00e9'), curriculum.normalize_topic('cafe'))

    def test_match_topic_science_by_title_alias_code_keyword(self):
        sci = 'cbse-class10-science'
        pack = curriculum.get_pack(sci)
        cases = {
            'Chemical Reactions and Equations': 'chemical-reactions-and-equations',
            'Chapter 1: Chemical Reactions': 'chemical-reactions-and-equations',
            'acids bases and salts': 'acids-bases-and-salts',
            'Metals and Non-metals': 'metals-and-non-metals',
            'Carbon Compounds': 'carbon-and-its-compounds',
            'Photosynthesis': 'life-processes',
            'Nervous System': 'control-and-coordination',
            'How do Organisms Reproduce?': 'how-do-organisms-reproduce',
            'Mendelian genetics': 'heredity-and-evolution',
            'sci-11': 'electricity',
            "Ohm's law": 'electricity',
            'Ohms law': 'electricity',
            'Electricity': 'electricity',
            'Magnetic Effects of Electric Current': 'magnetic-effects-of-electric-current',
            'Human Eye': 'human-eye-and-colourful-world',
            'Reflection and Refraction': 'light-reflection-and-refraction',
            'Our Environment': 'our-environment',
            'Natural Resources': 'management-of-natural-resources',
        }
        for text, expected in cases.items():
            self.assertEqual(curriculum.match_topic(text, pack), expected, text)
            self.assertEqual(curriculum.match_topic(text, sci), expected, text)
        self.assertIsNone(curriculum.match_topic('French Revolution', pack))
        self.assertIsNone(curriculum.match_topic('', pack))
        self.assertIsNone(curriculum.match_topic('   ', sci))
        self.assertIsNone(curriculum.match_topic('Photosynthesis', 'no-such-pack'))
        self.assertIsNone(curriculum.match_topic('Photosynthesis', None))

    def test_match_topic_maths_priorities_and_no_broad_short_alias(self):
        maths = curriculum.get_pack('cbse-class10-maths')
        cases = {
            'Real Numbers': 'real-numbers',
            'Polynomials': 'polynomials',
            'Pair of Linear Equations in Two Variables': 'pair-of-linear-equations-in-two-variables',
            'Quadratic Equations': 'quadratic-equations',
            'Arithmetic Progressions': 'arithmetic-progressions',
            'Triangles': 'triangles',
            'Coordinate Geometry': 'coordinate-geometry',
            'Trigonometry': 'introduction-to-trigonometry',
            'Some Applications of Trigonometry': 'some-applications-of-trigonometry',
            'Heights and Distances': 'some-applications-of-trigonometry',
            'Areas Related to Circles': 'areas-related-to-circles',
            'Circles': 'circles',
            'Surface Areas and Volumes': 'surface-areas-and-volumes',
            'Statistics': 'statistics',
            'Probability': 'probability',
            'math-03': 'pair-of-linear-equations-in-two-variables',
        }
        for text, expected in cases.items():
            self.assertEqual(curriculum.match_topic(text, maths), expected, text)
        # Short aliases/keywords ("ap", "sin" inside other words) must not match.
        self.assertIsNone(curriculum.match_topic('a map of india', maths))
        self.assertIsNone(curriculum.match_topic('using a pencil', maths))
        self.assertIsNone(curriculum.match_topic('Unrelated history chapter', maths))


class SelectionAndCacheTests(unittest.TestCase):
    def test_list_and_get_packs(self):
        packs = curriculum.list_packs()
        self.assertEqual([p['id'] for p in packs], ['cbse-class10-science', 'cbse-class10-maths'])
        for p in packs:
            self.assertEqual(p['topic_count'], 14)
            self.assertIn('board', p)
            self.assertIn('subject', p)
            self.assertIn('grade', p)
            self.assertIn('title', p)
        self.assertIsNone(curriculum.get_pack('nope'))
        self.assertIsNone(curriculum.get_pack(None))
        self.assertIsNone(curriculum.get_pack(123))
        self.assertEqual(curriculum.get_pack(' CBSC-CLASS10-SCIENCE '), None)
        self.assertEqual(curriculum.get_pack(' CBSE-CLASS10-SCIENCE ')['id'], 'cbse-class10-science')

    def test_validate_selection(self):
        sel = curriculum.validate_selection(
            'cbse-class10-science', 'science', 10,
            ['electricity', 'bogus-topic', 'Electricity', 'chemical-reactions-and-equations'],
        )
        self.assertEqual(sel, {
            'pack_id': 'cbse-class10-science', 'subject': 'Science', 'grade': '10',
            'topics': ['chemical-reactions-and-equations', 'electricity'],
        })
        sel2 = curriculum.validate_selection('cbse-class10-maths', None, None)
        self.assertEqual(sel2, {'pack_id': 'cbse-class10-maths', 'subject': 'Maths', 'grade': '10', 'topics': []})
        sel3 = curriculum.validate_selection('cbse-class10-maths', 'Maths', 'Class 10', 'probability, circles')
        self.assertEqual(sel3['topics'], ['circles', 'probability'])
        sel4 = curriculum.validate_selection('cbse-class10-maths', 'Maths', '10', ['bogus'])
        self.assertEqual(sel4['topics'], [])
        for args in (
            ('unknown-pack', 'Science', '10', None),
            ('', 'Science', '10', None),
            (None, 'Science', '10', None),
            ('cbse-class10-science', 'Maths', '10', None),
            ('cbse-class10-science', 'Science', '9', None),
            ('cbse-class10-science', 'Science', True, None),
            ('cbse-class10-science', 'Science', '10', 5),
        ):
            with self.assertRaises(ValueError, msg=repr(args)):
                curriculum.validate_selection(*args)

    def test_load_packs_cache_is_mtime_aware(self):
        curriculum.reset_cache()
        first = curriculum.load_packs()
        second = curriculum.load_packs()
        self.assertIs(first, second)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'sub').mkdir()
            pack = {
                'id': 'demo-pack', 'board': 'CBSE', 'subject': 'Science', 'grade': '10',
                'title': 'Demo Pack', 'topics': [
                    {'id': 'one', 'code': 'd-01', 'title': 'One', 'aliases': ['one'], 'keywords': ['alpha']},
                ],
            }
            index = {'version': 1, 'packs': [
                {'id': 'demo-pack', 'board': 'CBSE', 'subject': 'Science', 'grade': '10',
                 'title': 'Demo Pack', 'file': 'sub/demo.json', 'topic_count': 1},
            ]}
            (root / 'index.json').write_text(json.dumps(index), encoding='utf-8')
            pack_path = root / 'sub' / 'demo.json'
            pack_path.write_text(json.dumps(pack), encoding='utf-8')
            with mock.patch.object(curriculum, 'CURRICULA_DIR', root):
                curriculum.reset_cache()
                self.assertEqual([p['id'] for p in curriculum.list_packs()], ['demo-pack'])
                self.assertEqual(curriculum.get_pack('demo-pack')['topics'][0]['id'], 'one')
                pack['topics'].append({'id': 'two', 'code': 'd-02', 'title': 'Two', 'aliases': ['two'], 'keywords': []})
                pack_path.write_text(json.dumps(pack), encoding='utf-8')
                old_ns = pack_path.stat().st_mtime_ns
                os.utime(pack_path, ns=(old_ns + 1_000_000_000, old_ns + 1_000_000_000))
                self.assertEqual(curriculum.get_pack('demo-pack')['topics'][1]['id'], 'two')
                self.assertEqual(curriculum.list_packs()[0]['topic_count'], 2)
                # Traversal paths and malformed files are ignored rather than raising.
                bad_index = {'version': 1, 'packs': [
                    {'id': 'bad', 'file': '../escape.json', 'subject': 'X', 'grade': '1', 'title': 'Bad'},
                    {'id': 'missing', 'file': 'sub/missing.json', 'subject': 'X', 'grade': '1', 'title': 'Missing'},
                ]}
                (root / 'index.json').write_text(json.dumps(bad_index), encoding='utf-8')
                old_idx = (root / 'index.json').stat().st_mtime_ns
                os.utime(root / 'index.json', ns=(old_idx + 2_000_000_000, old_idx + 2_000_000_000))
                self.assertEqual(curriculum.list_packs(), [])
                self.assertIsNone(curriculum.get_pack('bad'))
        curriculum.reset_cache()
        self.assertEqual(curriculum.get_pack('cbse-class10-science')['id'], 'cbse-class10-science')


class CoverageTests(unittest.TestCase):
    def setUp(self):
        curriculum.reset_cache()

    def test_coverage_full_pack_evidence_and_ordering(self):
        conn = _FakeConn(
            review=['Chemical Reactions and Equations', 'Electricity'],
            bank=['Ohm\'s law', 'Completely Unknown Topic'],
            vocab=[('photosynthesis', 'process by which plants make food'), ('osmosis', 'movement of water')],
        )
        sel = curriculum.validate_selection('cbse-class10-science', 'Science', '10')
        cov = curriculum.coverage_for_goal_space(sel, conn=conn)
        self.assertEqual(cov['pack_id'], 'cbse-class10-science')
        self.assertEqual((cov['subject'], cov['grade']), ('Science', '10'))
        self.assertEqual((cov['total'], cov['covered']), (14, 3))
        self.assertEqual(cov['percent'], 21)
        by_id = {t['id']: t for t in cov['topics']}
        self.assertEqual(len(cov['topics']), 14)
        self.assertTrue(by_id['chemical-reactions-and-equations']['covered'])
        self.assertEqual(by_id['chemical-reactions-and-equations']['evidence_count'], 1)
        self.assertEqual(by_id['chemical-reactions-and-equations']['sources'], ['review_items'])
        self.assertTrue(by_id['electricity']['covered'])
        self.assertEqual(by_id['electricity']['evidence_count'], 2)
        self.assertEqual(by_id['electricity']['sources'], ['review_items', 'question_bank'])
        self.assertTrue(by_id['life-processes']['covered'])
        self.assertEqual(by_id['life-processes']['sources'], ['vocabulary_entries'])
        self.assertFalse(by_id['acids-bases-and-salts']['covered'])
        self.assertEqual(by_id['acids-bases-and-salts']['evidence_count'], 0)
        self.assertEqual(by_id['acids-bases-and-salts']['sources'], [])
        # First uncovered in pack order is acids-bases-and-salts; next uncovered is metals-and-non-metals.
        self.assertEqual(cov['current'], {'id': 'acids-bases-and-salts', 'title': 'Acids, Bases and Salts'})
        self.assertEqual(cov['next'], {'id': 'metals-and-non-metals', 'title': 'Metals and Non-metals'})
        # Every topic appears in deterministic pack order.
        self.assertEqual([t['id'] for t in cov['topics']], [t['id'] for t in curriculum.get_pack('cbse-class10-science')['topics']])
        # JSON-safe output.
        json.dumps(cov)

    def test_coverage_explicit_topics_restriction_and_all_covered(self):
        conn = _FakeConn(
            review=['Chemical Reactions and Equations', 'Electricity'],
            bank=[],
            vocab=[],
        )
        sel = {
            'pack_id': 'cbse-class10-science', 'subject': 'Science', 'grade': '10',
            'topics': ['electricity', 'chemical-reactions-and-equations'],
        }
        cov = curriculum.coverage_for_goal_space(sel, conn=conn)
        self.assertEqual([t['id'] for t in cov['topics']],
                         ['chemical-reactions-and-equations', 'electricity'])
        self.assertEqual((cov['total'], cov['covered'], cov['percent']), (2, 2, 100))
        self.assertIsNone(cov['current'])
        self.assertIsNone(cov['next'])
        sel2 = dict(sel, topics=['acids-bases-and-salts', 'electricity', 'chemical-reactions-and-equations'])
        cov2 = curriculum.coverage_for_goal_space(sel2, conn=conn)
        self.assertEqual((cov2['total'], cov2['covered'], cov2['percent']), (3, 2, 67))
        self.assertEqual(cov2['current'], {'id': 'acids-bases-and-salts', 'title': 'Acids, Bases and Salts'})
        self.assertIsNone(cov2['next'])
        self.assertEqual([t['title'] for t in curriculum.uncovered_topics(cov2)], ['Acids, Bases and Salts'])

    def test_coverage_empty_evidence_unknown_pack_and_invalid(self):
        sel = curriculum.validate_selection('cbse-class10-maths', 'Maths', '10')
        cov = curriculum.coverage_for_goal_space(sel, conn=_FakeConn())
        self.assertEqual((cov['total'], cov['covered'], cov['percent']), (14, 0, 0))
        self.assertEqual(cov['current'], {'id': 'real-numbers', 'title': 'Real Numbers'})
        self.assertEqual(cov['next'], {'id': 'polynomials', 'title': 'Polynomials'})
        self.assertEqual(len(curriculum.uncovered_topics(cov)), 14)
        self.assertIsNone(curriculum.coverage_for_goal_space({'pack_id': 'unknown'}, conn=_FakeConn()))
        self.assertIsNone(curriculum.coverage_for_goal_space(None, conn=_FakeConn()))
        self.assertIsNone(curriculum.coverage_for_goal_space('not-a-dict', conn=_FakeConn()))
        self.assertEqual(curriculum.uncovered_topics(None), [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
