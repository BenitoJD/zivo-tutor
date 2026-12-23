#!/usr/bin/env python3
"""Unit tests for doc_retrieval.py: index-free upload context + BM25 keyword search.

The point of this module is that no embedding model, no vector database and no stored
search index exist: uploaded text is read directly, ranked on the fly with a tiny
lexical scorer, and searchable on demand through the Pi search_documents tool.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import doc_retrieval as dr

ROOT = Path(__file__).resolve().parent
PYTHON = sys.executable


def make_item(name, text, **kw):
    rec = {
        'id': kw.pop('id', 'id-' + name),
        'filename': name,
        'format': kw.pop('format', 'txt'),
        'chars': len(text),
        'truncated': kw.pop('truncated', False),
        'text': text,
    }
    rec.update(kw)
    return rec


def long_doc(topic, marker=None, marker_at=None, sections=150):
    paras = []
    for i in range(1, sections + 1):
        paras.append('Section %d. ' % i + (topic + ' ') * 18)
    if marker is not None:
        paras[marker_at] = 'Section %d. %s' % (marker_at + 1, marker)
    return '\n\n'.join(paras)


class TokenizerTests(unittest.TestCase):
    def test_tokenize_lowercases_stems_and_skips_stopwords(self):
        toks = dr.tokenize('The Floating Ice-bergs are running in 2026')
        self.assertIn('float', toks)
        self.assertIn('ice-bergs', toks)
        self.assertIn('ice', toks)
        self.assertIn('berg', toks)
        self.assertIn('run', toks)
        self.assertIn('2026', toks)
        for stop in ('the', 'are', 'in'):
            self.assertNotIn(stop, toks)

    def test_tokenize_handles_empty_none_and_punctuation(self):
        self.assertEqual(dr.tokenize(''), [])
        self.assertEqual(dr.tokenize(None), [])
        self.assertEqual(dr.tokenize('... !!! ,,, ???'), [])
        self.assertIn('photolytic', dr.tokenize("photolytic's"))

    def test_query_terms_dedupes_and_keeps_order(self):
        self.assertEqual(dr.query_terms('Ice floats on ice and floats'), ['ice', 'float'])
        self.assertEqual(dr.query_terms(''), [])

    def test_stem_rules(self):
        self.assertEqual(dr._stem('studies'), 'study')
        self.assertEqual(dr._stem('classes'), 'class')
        self.assertEqual(dr._stem('boxes'), 'box')
        self.assertEqual(dr._stem('walked'), 'walk')
        self.assertEqual(dr._stem('running'), 'run')
        self.assertEqual(dr._stem('stopped'), 'stop')
        self.assertEqual(dr._stem('calling'), 'call')
        self.assertEqual(dr._stem('go'), 'go')
        self.assertEqual(dr._stem('is'), 'is')


class ChunkingTests(unittest.TestCase):
    def test_split_passages_empty(self):
        self.assertEqual(dr.split_passages(''), [])
        self.assertEqual(dr.split_passages('   \n\n  '), [])
        self.assertEqual(dr.split_passages(None), [])

    def test_normalize_text_collapses_whitespace_and_controls(self):
        raw = 'Hello\r\nworld\t\twide\x00ok\fpage\n\n\n\nnext'
        out = dr.normalize_text(raw)
        self.assertEqual(out, 'Hello\nworld wide ok\n\npage\n\nnext')

    def test_split_passages_merges_paragraphs_under_target(self):
        p = 'Alpha paragraph about glaciers. ' * 3
        text = '\n\n'.join([p.strip(), p.strip(), p.strip(), p.strip()])
        chunks = dr.split_passages(text, target_chars=220)
        self.assertGreaterEqual(len(chunks), 2)
        for c in chunks:
            self.assertLessEqual(len(c), 260)
            self.assertIn('Alpha paragraph', c)
        self.assertEqual(sum(c.count('Alpha paragraph') for c in chunks), 12)

    def test_split_passages_splits_long_paragraph_at_sentences(self):
        sent = 'This sentence explains how water molecules form an open lattice when they freeze.'
        chunks = dr.split_passages(' '.join([sent] * 7), target_chars=200)
        self.assertGreater(len(chunks), 1)
        for c in chunks:
            self.assertLessEqual(len(c), 200)
            self.assertTrue(c.endswith('.'))
        self.assertIn('open lattice', ' '.join(chunks))

    def test_split_passages_hard_splits_unbroken_text(self):
        chunks = dr.split_passages('a' * 550, target_chars=100)
        self.assertEqual(len(chunks), 6)
        self.assertTrue(all(len(c) <= 100 for c in chunks))
        self.assertEqual(''.join(chunks), 'a' * 550)


class Bm25Tests(unittest.TestCase):
    def test_no_terms_gives_zero_scores(self):
        self.assertEqual(dr.bm25_rank('', ['alpha beta', 'gamma delta']), [0.0, 0.0])
        self.assertEqual(dr.bm25_rank('what is it', ['alpha beta']), [0.0])
        self.assertEqual(dr.bm25_rank('ice', []), [])

    def test_relevant_chunk_ranks_first(self):
        chunks = [
            'Income tax brackets change every year and payroll deductions depend on them.',
            'Ice floats on liquid water because hydrogen bonds hold water molecules in an open lattice.',
            'Basketball teams play four quarters and the court has a three point line.',
            'When ice melts, the open lattice collapses and the molecules pack more closely together.',
        ]
        scores = dr.bm25_rank('why does ice float on water explain hydrogen bonds', chunks)
        self.assertEqual(len(scores), 4)
        self.assertIn(max(range(4), key=lambda i: scores[i]), (1, 3))
        self.assertLess(scores[0], max(scores))
        self.assertLess(scores[2], max(scores))
        self.assertGreater(scores[1], 0.0)

    def test_rare_term_outweighs_common_term(self):
        chunks = [
            'water cycle notes mention condensation and clouds in the sky',
            'water cycle notes mention evaporation and precipitation',
            'chlorophyll absorbs light during photosynthesis using water',
            'water cycle notes mention collection and runoff downhill',
        ]
        scores = dr.bm25_rank('photosynthesis water', chunks)
        self.assertEqual(max(range(4), key=lambda i: scores[i]), 2)
        self.assertGreater(scores[2], scores[0])

    def test_phrase_bonus_and_precomputed_tokens(self):
        chunks = ['an open lattice of ice', 'an open structure with a lattice of ice']
        scores = dr.bm25_rank('open lattice', chunks)
        self.assertGreater(scores[0], scores[1])
        pre = [dr.tokenize(c) for c in chunks]
        self.assertEqual(scores, dr.bm25_rank('open lattice', chunks, chunk_tokens=pre))


class SelectionTests(unittest.TestCase):
    def test_select_passages_relevant_sorted_by_document_order(self):
        paras = ['Paragraph %d about farming and weather patterns in the valley. ' % i * 25 for i in range(1, 21)]
        paras[9] = 'Paragraph 10 explains the unique term zygomorphic flower symmetry in detail. ' * 20
        paras[14] = 'Paragraph 15 also mentions zygomorphic petals and zygomorphic buds. ' * 22
        passages, total, matched = dr.select_passages('zygomorphic petals', '\n\n'.join(paras), budget_chars=4000, max_passages=4)
        self.assertTrue(matched)
        self.assertEqual(total, 20)
        self.assertTrue(passages)
        indices = [p['index'] for p in passages]
        self.assertEqual(indices, sorted(indices))
        self.assertIn(10, indices)
        self.assertIn(15, indices)
        self.assertLessEqual(len(passages), 4)

    def test_select_passages_even_spread_when_no_match(self):
        paras = ['Routine paragraph %d with no query words at all. ' % i * 30 for i in range(1, 13)]
        passages, total, matched = dr.select_passages('xylophone', '\n\n'.join(paras), budget_chars=9000, max_passages=5)
        self.assertFalse(matched)
        self.assertEqual(total, 12)
        indices = [p['index'] for p in passages]
        self.assertEqual(indices[0], 1)
        self.assertEqual(indices[-1], 12)
        self.assertEqual(len(indices), 5)
        self.assertTrue(all(p['score'] == 0.0 for p in passages))

    def test_select_passages_respects_budget(self):
        text = '\n\n'.join(['haystack paragraph %d ' % i + 'needle ' * 30 for i in range(12)])
        passages, _, matched = dr.select_passages('needle', text, budget_chars=700, max_passages=12)
        self.assertTrue(matched)
        self.assertTrue(passages)
        self.assertLessEqual(sum(len(p['text']) for p in passages), 900)

    def test_allocate_budgets_is_fair_and_bounded(self):
        texts = ['a' * 1000, 'b' * 50000, 'c' * 80000]
        alloc = dr._allocate_budgets(texts, [1.0, 5.0, 0.0], 60000)
        self.assertLessEqual(sum(alloc), 60000)
        self.assertEqual(alloc[0], 1000)
        for got, length in zip(alloc, [1000, 50000, 80000]):
            self.assertLessEqual(got, length)
        self.assertGreater(alloc[1], alloc[2])
        self.assertEqual(dr._allocate_budgets(texts, [0, 0, 0], 500000), [1000, 50000, 80000])
        self.assertEqual(dr._allocate_budgets([], [], 100), [])

    def test_even_indices(self):
        self.assertEqual(dr._even_indices(5, 5), [0, 1, 2, 3, 4])
        self.assertEqual(dr._even_indices(0, 3), [])
        self.assertEqual(dr._even_indices(10, 1), [0])


class ContextTests(unittest.TestCase):
    def test_empty_and_small_full_text(self):
        self.assertEqual(dr.build_document_context('anything', []), '')
        a = make_item('notes.pdf', 'Ice floats because it is less dense than water.', format='pdf')
        b = make_item('lab.txt', 'Density equals mass divided by volume.', truncated=True)
        ctx = dr.build_document_context('why does ice float', [a, b])
        self.assertIn('===== ATTACHED FILE: notes.pdf (format pdf, %d chars) =====' % len(a['text']), ctx)
        self.assertIn('Ice floats because it is less dense than water.', ctx)
        self.assertIn('Density equals mass divided by volume.', ctx)
        self.assertIn('(format txt, %d chars (extraction truncated))' % len(b['text']), ctx)
        self.assertNotIn('Document map', ctx)

    def test_large_batch_uses_document_map_and_relevant_passages(self):
        marker = 'The observatory records quasar redshift values for every bright quasar in the northern sky.'
        a_text = long_doc('Astronomy telescopes measure faint light from distant galaxies.', marker=marker, marker_at=97)
        b_text = long_doc('Gardening calendars list watering days and soil compost tips.')
        self.assertGreater(len(a_text) + len(b_text), 5000)
        items = [make_item('astronomy.txt', a_text), make_item('gardening.txt', b_text)]
        ctx = dr.build_document_context('what quasar redshift values are recorded', items, total_budget_chars=6000)
        self.assertIn('===== ATTACHED FILE: astronomy.txt', ctx)
        self.assertIn('===== ATTACHED FILE: gardening.txt', ctx)
        self.assertIn('Document map:', ctx)
        self.assertIn('search_documents', ctx)
        self.assertIn('quasar redshift values', ctx)
        self.assertIn('Passage', ctx)
        self.assertNotIn(a_text, ctx)
        self.assertNotIn(b_text, ctx)
        self.assertLess(len(ctx), 9000)
        astro_section, garden_section = ctx.split('===== ATTACHED FILE: gardening.txt')
        self.assertGreater(len(astro_section), len(garden_section))

    def test_large_file_without_matches_shows_even_passages(self):
        text = long_doc('Neutral handbook paragraphs describe office hours and room booking steps.')
        ctx = dr.build_document_context('xylophone', [make_item('handbook.txt', text)], total_budget_chars=4000)
        self.assertIn('Document map:', ctx)
        self.assertIn('No direct keyword matches', ctx)
        self.assertIn('Passage 1 of', ctx)
        self.assertLessEqual(len(ctx), 4600)

    def test_empty_text_file_in_large_batch(self):
        a = make_item('empty.pdf', '', format='pdf')
        b = make_item('big.txt', long_doc('Long notes about geography and rivers.'))
        ctx = dr.build_document_context('rivers', [a, b], total_budget_chars=4000)
        self.assertIn('===== ATTACHED FILE: empty.pdf', ctx)
        self.assertIn('(no extractable text)', ctx)

    def test_default_budget_keeps_six_normal_files_in_full(self):
        items = [make_item('f%d.txt' % i, ('File %d content about density and buoyancy. ' % i) * 3500) for i in range(3)]
        total = sum(len(i['text']) for i in items)
        self.assertGreater(total, 400000)
        ctx = dr.build_document_context('density', items)
        # Default budget is 240k chars: these 3 x ~154k files exceed it, so a map is used.
        self.assertIn('Document map:', ctx)
        small = [make_item('s%d.txt' % i, 'Small file %d about buoyancy.' % i) for i in range(3)]
        ctx_small = dr.build_document_context('buoyancy', small)
        self.assertNotIn('Document map', ctx_small)
        self.assertEqual(ctx_small.count('===== ATTACHED FILE:'), 3)


class SearchDocumentsTests(unittest.TestCase):
    def setUp(self):
        self.bio = make_item('biology.docx', '\n\n'.join([
            'Chapter 1. Cells are the basic unit of life and contain organelles.',
            'Mitochondria produce ATP through cellular respiration and the electron transport chain.',
            'The nucleus stores DNA and controls which proteins a cell makes.',
        ]), format='docx')
        self.space = make_item('space.pdf', '\n\n'.join([
            'Rockets need a lot of propellant to reach orbit around Earth.',
            'The James Webb Space Telescope observes infrared light from early galaxies.',
            'Astronauts exercise daily on the station to limit bone and muscle loss.',
        ]), format='pdf')

    def test_empty_query_and_no_files(self):
        bad = dr.search_documents('', [self.bio])
        self.assertFalse(bad['ok'])
        self.assertEqual(bad['match_count'], 0)
        none = dr.search_documents('mitochondria', [])
        self.assertTrue(none['ok'])
        self.assertIn('No files are attached', none['text'])
        self.assertEqual(none['files_searched'], 0)

    def test_ranks_matching_passages_and_returns_metadata(self):
        out = dr.search_documents('mitochondria ATP cellular respiration', [self.bio, self.space])
        self.assertTrue(out['ok'])
        self.assertEqual(out['files_searched'], 2)
        self.assertGreaterEqual(out['match_count'], 1)
        top = out['matches'][0]
        self.assertEqual(top['filename'], 'biology.docx')
        self.assertEqual(set(top.keys()), {'filename', 'id', 'passage', 'total', 'score'})
        self.assertIn('Mitochondria produce ATP', out['text'])
        self.assertIn('[biology.docx, passage 1 of 1]', out['text'])
        self.assertIn('Document search results for:', out['text'])
        self.assertNotIn('propellant', out['text'])

    def test_attachment_filter_by_filename_substring_and_id(self):
        only_space = dr.search_documents('astronauts exercise station', [self.bio, self.space], attachment='space')
        self.assertEqual(only_space['files_searched'], 1)
        self.assertTrue(only_space['match_count'] >= 1)
        self.assertTrue(all(m['filename'] == 'space.pdf' for m in only_space['matches']))
        by_id = dr.search_documents('nucleus DNA proteins', [self.bio, self.space], attachment='id-biology.docx')
        self.assertEqual(by_id['files_searched'], 1)
        self.assertGreaterEqual(by_id['match_count'], 1)
        missing = dr.search_documents('anything', [self.bio, self.space], attachment='chemistry')
        self.assertTrue(missing['ok'])
        self.assertEqual(missing['match_count'], 0)
        self.assertIn('No attached file matched "chemistry"', missing['text'])
        self.assertIn('biology.docx', missing['text'])
        self.assertIn('space.pdf', missing['text'])

    def test_filename_bonus_makes_named_file_searchable(self):
        a = make_item('photosynthesis_notes.txt', 'Overview of the topic in general terms only.')
        b = make_item('general.txt', 'Overview of the topic in general terms only.')
        out = dr.search_documents('photosynthesis', [a, b])
        self.assertEqual(out['match_count'], 1)
        self.assertEqual(out['matches'][0]['filename'], 'photosynthesis_notes.txt')
        self.assertGreater(out['matches'][0]['score'], 0.0)

    def test_no_match_returns_helpful_message(self):
        out = dr.search_documents('xylophone orchestra', [self.bio, self.space])
        self.assertTrue(out['ok'])
        self.assertEqual(out['match_count'], 0)
        self.assertEqual(out['matches'], [])
        self.assertIn('No passages matched', out['text'])
        self.assertIn('Try different keywords', out['text'])

    def test_respects_max_chars_and_top_k_limits(self):
        paras = ['Passage %d discusses density buoyancy and floating objects in water. ' % i * 3 for i in range(1, 30)]
        big = make_item('density.txt', '\n\n'.join(paras))
        out = dr.search_documents('density buoyancy floating', [big], max_chars=1600, top_k=3)
        self.assertLessEqual(out['match_count'], 3)
        self.assertLessEqual(len(out['text']), 2300)
        many = dr.search_documents('density', [big], max_chars=39000, top_k=99)
        self.assertLessEqual(many['match_count'], dr.MAX_SEARCH_TOP_K)
        low = dr.search_documents('density', [big], top_k=-5, max_chars=10)
        self.assertGreaterEqual(low['match_count'], 1)


class CliTests(unittest.TestCase):
    def _write(self, td, files):
        path = os.path.join(td, 'attachments.json')
        with open(path, 'w', encoding='utf-8') as f:
            json.dump({'files': files}, f)
        return path

    def test_cli_json_argument_and_env_attachments_file(self):
        with tempfile.TemporaryDirectory() as td:
            att = self._write(td, [make_item('lab.txt', 'Copper sulfate solution turns deep blue when heated with ammonia.')])
            req = json.dumps({'mode': 'search', 'query': 'copper sulfate blue ammonia', 'attachments_file': att})
            r = subprocess.run([PYTHON, str(ROOT / 'doc_retrieval.py'), req], capture_output=True, text=True, timeout=20)
            out = json.loads(r.stdout)
            self.assertTrue(out['ok'], r.stdout)
            self.assertEqual(out['match_count'], 1)
            self.assertEqual(out['matches'][0]['filename'], 'lab.txt')
            env = dict(os.environ, ZIVO_ATTACHMENTS_FILE=att)
            req2 = json.dumps({'mode': 'search', 'query': 'copper sulfate blue'})
            r2 = subprocess.run([PYTHON, str(ROOT / 'doc_retrieval.py'), req2], capture_output=True, text=True, timeout=20, env=env)
            out2 = json.loads(r2.stdout)
            self.assertTrue(out2['ok'])
            self.assertEqual(out2['match_count'], 1)

    def test_cli_legacy_argv_mode_and_context_mode(self):
        with tempfile.TemporaryDirectory() as td:
            att = self._write(td, [make_item('leaf.txt', 'Chlorophyll makes leaves green and absorbs red and blue light.')])
            r = subprocess.run([PYTHON, str(ROOT / 'doc_retrieval.py'), 'search',
                                json.dumps({'query': 'chlorophyll green', 'attachments_file': att})],
                               capture_output=True, text=True, timeout=20)
            self.assertTrue(json.loads(r.stdout)['ok'])
            ctx_req = json.dumps({'query': 'light', 'files': [make_item('leaf.txt', 'Chlorophyll absorbs light.')]})
            r2 = subprocess.run([PYTHON, str(ROOT / 'doc_retrieval.py'), 'context', ctx_req],
                                capture_output=True, text=True, timeout=20)
            out2 = json.loads(r2.stdout)
            self.assertTrue(out2['ok'])
            self.assertIn('Chlorophyll absorbs light.', out2['text'])
            self.assertEqual(out2['chars'], len(out2['text']))

    def test_cli_errors_are_reported_as_json(self):
        r = subprocess.run([PYTHON, str(ROOT / 'doc_retrieval.py'), '{not json'], capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 0)
        out = json.loads(r.stdout)
        self.assertFalse(out['ok'])
        self.assertIn('Document search failed', out['text'])
        r2 = subprocess.run([PYTHON, str(ROOT / 'doc_retrieval.py'),
                             json.dumps({'mode': 'search', 'query': 'x', 'attachments_file': '/no/such/file.json'})],
                            capture_output=True, text=True, timeout=20)
        out2 = json.loads(r2.stdout)
        self.assertFalse(out2['ok'])


class NoIndexGuardTests(unittest.TestCase):
    def test_module_stays_embedding_and_index_free(self):
        src = (ROOT / 'doc_retrieval.py').read_text(encoding='utf-8').lower()
        for banned in ('sentence_transformers', 'faiss', 'sklearn', 'chromadb', 'pinecone', 'qdrant',
                       'openai', 'requests.', 'embedding =', 'embed('):
            self.assertNotIn(banned, src, banned)
        self.assertNotIn('requests', src)
        self.assertIn('def bm25_rank', src)
        self.assertIn('def build_document_context', src)
        self.assertIn('def search_documents', src)


if __name__ == '__main__':
    unittest.main(verbosity=2)
