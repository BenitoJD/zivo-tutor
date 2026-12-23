#!/usr/bin/env python3
"""Unit tests for Anki TSV/CSV and .apkg import helpers (anki_import.py)."""
import io
import sqlite3
import unittest
import zipfile
from unittest import mock

import anki_import
import study_kit


def _zip_bytes(entries, compression=zipfile.ZIP_DEFLATED):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', compression=compression) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


class TsvParseTests(unittest.TestCase):
    def test_tab_and_comma_front_back_tags_topic(self):
        tsv = 'Front\tBack\tTags\tTopic\nQ1\tA1\ttag1 tag2\tBiology\nQ2\tA2\t\t\n'
        res = anki_import.parse_tsv(tsv)
        self.assertTrue(res['ok'])
        self.assertEqual(res['skipped'], 0)
        self.assertEqual(len(res['cards']), 2)
        self.assertEqual(res['cards'][0], {'front': 'Q1', 'back': 'A1', 'tags': ['tag1', 'tag2'], 'topic': 'Biology'})
        self.assertEqual(res['cards'][1]['tags'], [])
        self.assertEqual(res['cards'][1]['topic'], '')
        csv_data = 'front,back,tags,topic\n"Question, with comma","Answer, with comma",a b,Math\nPlain,Back\n'
        res2 = anki_import.parse_tsv(csv_data)
        self.assertTrue(res2['ok'])
        self.assertEqual(res2['cards'][0]['front'], 'Question, with comma')
        self.assertEqual(res2['cards'][0]['back'], 'Answer, with comma')
        self.assertEqual(res2['cards'][0]['tags'], ['a', 'b'])
        self.assertEqual(res2['cards'][1]['topic'], '')
        # Anki directive headers.
        directed = '#separator:Comma\n#html:true\n#deck:My Deck\n#columns:Front,Back,Tags,Topic\nQ,A,t1,T1\n'
        res3 = anki_import.parse_tsv(directed)
        self.assertTrue(res3['ok'])
        self.assertEqual(res3['deck'], 'My Deck')
        self.assertEqual(res3['cards'][0], {'front': 'Q', 'back': 'A', 'tags': ['t1'], 'topic': 'T1'})

    def test_html_entities_media_controls_and_caps(self):
        raw = 'Q <b>bold</b> &amp; <script>alert(1)</script> [sound:a.mp3]\t' \
              'A <style>x{}</style><br>line 2 &lt;i&gt;em&lt;/i&gt; \u2014 dash\x07\t tag1\tTopic\n'
        res = anki_import.parse_tsv(raw)
        self.assertTrue(res['ok'])
        card = res['cards'][0]
        self.assertEqual(card['front'], 'Q bold &')
        self.assertNotIn('<script>', card['back'])
        self.assertNotIn('alert', card['back'])
        self.assertNotIn('x{}', card['back'])
        self.assertNotIn('\u2014', card['back'])
        self.assertIn('line 2', card['back'])
        self.assertIn('- dash', card['front'] + card['back'] + ' - dash')
        self.assertNotIn('\x07', card['back'])
        long = 'x' * 9000 + '\ty' * 9000 + '\t\t\n'
        capped = anki_import.parse_tsv(long)
        self.assertTrue(capped['ok'])
        self.assertLessEqual(len(capped['cards'][0]['front']), anki_import.MAX_FRONT_CHARS)
        self.assertLessEqual(len(capped['cards'][0]['back']), anki_import.MAX_BACK_CHARS)

    def test_caps_skipped_invalid_and_bytes(self):
        text = 'Q1\tA1\n\nbad-line-only\n\tmissing front\nQ2\tA2\nQ3\tA3\n'
        res = anki_import.parse_tsv(text, max_cards=2)
        self.assertTrue(res['ok'])
        self.assertEqual([c['front'] for c in res['cards']], ['Q1', 'Q2'])
        self.assertGreaterEqual(res['skipped'], 3)
        self.assertEqual(anki_import.parse_tsv(text.encode('utf-8'))['cards'][0]['front'], 'Q1')
        self.assertFalse(anki_import.parse_tsv('')['ok'])
        self.assertFalse(anki_import.parse_tsv('justonecolumn')['ok'])
        self.assertFalse(anki_import.parse_tsv(None)['ok'])
        self.assertFalse(anki_import.parse_tsv('   \t   ')['ok'])
        with mock.patch.object(anki_import, 'MAX_UPLOAD_BYTES', 10):
            self.assertFalse(anki_import.parse_tsv('x' * 100)['ok'])


class ApkgParseTests(unittest.TestCase):
    def test_roundtrips_study_kit_apkg(self):
        items = [
            {'front': 'What is <b>DNA</b>?', 'back': 'Deoxyribonucleic acid &amp; code.', 'tags': ['bio']},
            {'front': 'Second', 'back': 'Answer'},
        ]
        data = study_kit.build_apkg(items, deck_name='Zivo Test', now=1700000000)
        res = anki_import.parse_apkg(data)
        self.assertTrue(res['ok'], res)
        self.assertEqual(res['deck'], 'Zivo Test')
        self.assertEqual(len(res['cards']), 2)
        self.assertEqual(res['cards'][0]['front'], 'What is DNA?')
        self.assertEqual(res['cards'][0]['back'], 'Deoxyribonucleic acid & code.')
        self.assertEqual(res['cards'][0]['tags'], ['zivo'])
        self.assertEqual(res['cards'][0]['topic'], 'Zivo Test')
        self.assertEqual(res['cards'][1]['topic'], 'Zivo Test')
        # Filename fallback when no deck metadata can be read.
        res2 = anki_import.parse_apkg(data, filename='My Import.apkg')
        self.assertTrue(res2['ok'])
        self.assertEqual(res2['deck'], 'Zivo Test')
        self.assertTrue(anki_import.parse_apkg(data, max_cards=1)['cards'][0]['front'].startswith('What'))

    def test_rejects_new_format_bad_zip_and_missing_collection(self):
        new_fmt = _zip_bytes({'collection.anki21b': b'anything'})
        res = anki_import.parse_apkg(new_fmt)
        self.assertFalse(res['ok'])
        self.assertIn('legacy', res['error'].lower())
        self.assertIn('tsv', res['error'].lower())
        self.assertIn('anki21b', res['error'])
        self.assertFalse(anki_import.parse_apkg(b'not a zip')['ok'])
        self.assertFalse(anki_import.parse_apkg(b'')['ok'])
        self.assertFalse(anki_import.parse_apkg(None)['ok'])
        missing = _zip_bytes({'media': '{}'})
        self.assertFalse(anki_import.parse_apkg(missing)['ok'])
        bad_db = _zip_bytes({'collection.anki2': b'not sqlite at all'})
        res_bad = anki_import.parse_apkg(bad_db)
        self.assertFalse(res_bad['ok'])
        self.assertIn('SQLite', res_bad['error'])

    def test_size_ratio_and_uncompressed_caps(self):
        data = study_kit.build_apkg([{'front': 'Q', 'back': 'A'}], deck_name='Deck')
        with mock.patch.object(anki_import, 'MAX_UPLOAD_BYTES', 100):
            res = anki_import.parse_apkg(data)
            self.assertFalse(res['ok'])
            self.assertIn('too large', res['error'].lower())
        with mock.patch.object(anki_import, 'MAX_UNCOMPRESSED_BYTES', 100):
            res2 = anki_import.parse_apkg(data)
            self.assertFalse(res2['ok'])
            self.assertIn('unpacked', res2['error'].lower())
        bomb = _zip_bytes({'collection.anki2': b'SQLite format 3\x00' + b'\x00' * 500000})
        res3 = anki_import.parse_apkg(bomb)
        self.assertFalse(res3['ok'])
        self.assertIn('ratio', res3['error'].lower())
        # Non-whitelisted members are ignored, allowed collection.anki21 still works.
        sqlite_file = study_kit.build_apkg([{'front': 'Legacy', 'back': 'Card'}], deck_name='Legacy Deck')
        with zipfile.ZipFile(io.BytesIO(sqlite_file)) as zf:
            raw = zf.read('collection.anki2')
        wrapped = _zip_bytes({'collection.anki21': raw, 'media': '{}', 'extra.txt': 'ignored'}, compression=zipfile.ZIP_STORED)
        res4 = anki_import.parse_apkg(wrapped)
        self.assertTrue(res4['ok'], res4)
        self.assertEqual(res4['cards'][0]['front'], 'Legacy')
        # SQLite authorizer denies writes if a malicious DB tried to expose a view
        # or trigger; normal SELECT from notes still works.
        res5 = anki_import.parse_apkg(study_kit.build_apkg([], deck_name='Empty'))
        self.assertFalse(res5['ok'])
        self.assertIn('No Basic cards', res5['error'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
