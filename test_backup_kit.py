#!/usr/bin/env python3
"""Unit tests for backup_kit.py (archive format, tamper checks, Markdown export)."""
import io
import json
import os
import stat
import tarfile
import tempfile
import unittest
from pathlib import Path

import backup_kit


class BackupArchiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.db = {
            'meta': {'schema_version': 9, 'database': 'zivo_tutor_test'},
            'tables': {
                'chat_sessions': [{'id': 'sess-1', 'title': 'Why is the sky blue?', 'created_at': '2026-12-18T10:00:00+00:00', 'pinned_at': '2026-12-18T10:05:00+00:00'}],
                'messages': [
                    {'id': 1, 'session_id': 'sess-1', 'turn_index': 1, 'role': 'user', 'content': 'Why is the sky blue?', 'attachments': [{'filename': 'notes.txt', 'document_id': 'doc-1'}]},
                    {'id': 2, 'session_id': 'sess-1', 'turn_index': 1, 'role': 'assistant', 'content': 'Sunlight scatters off air molecules.',
                     'quiz': {'question': 'Which color scatters most?', 'options': ['Red', 'Blue', 'Green', 'Yellow'], 'answer': 1, 'explanation': 'Shorter blue wavelengths scatter more.'},
                     'quiz_answer': 1, 'blocks': [{'type': 'flashcards', 'title': 'Scattering facts'}],
                     'sources': [{'title': 'Rayleigh scattering', 'url': 'https://example.org/rayleigh', 'site': 'example.org'}]},
                ],
                'learner_profile': [{'id': 1, 'name': 'Asha', 'location': 'Pune', 'profession': 'Student', 'about': 'Loves physics', 'prefs': {'tone': 'warm', 'goals': ['Ace physics']}}],
                'learner_memories': [{'id': 2, 'kind': 'preference', 'text': 'Prefers one concrete example.', 'created_at': '2026-12-18T09:00:00+00:00'}],
                'documents': [{'id': 'doc-1', 'filename': 'notes.txt', 'format': 'txt', 'chars': 120, 'collection_id': 3}],
                'review_items': [{'id': 1, 'topic': 'Scattering', 'kind': 'quiz'}],
                'review_attempts': [{'id': 1, 'grade': 'good', 'is_correct': True}],
                'question_bank': [{'id': 1}],
            },
        }

    def tearDown(self):
        self.tmp.cleanup()

    def test_write_verify_read_roundtrip_and_permissions(self):
        path = self.dir / 'backup.zivo.tar.gz'
        manifest = backup_kit.write_archive(path, self.db, {'pi_sessions/sess-1.jsonl': b'{"turn":1}\n'},
                                            schema_version=9, created_at='2026-12-18T12:00:00+00:00')
        self.assertTrue(path.is_file())
        self.assertEqual(manifest['format'], backup_kit.FORMAT)
        self.assertEqual(manifest['counts']['chat_sessions'], 1)
        self.assertEqual(manifest['counts']['messages'], 2)
        self.assertEqual(manifest['files']['database.json']['bytes'], len(backup_kit._json_bytes(self.db)))
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        verified = backup_kit.verify_archive(path)
        self.assertTrue(verified['ok'])
        self.assertEqual(verified['schema_version'], 9)
        summary = backup_kit.archive_summary(path)
        self.assertEqual(summary['counts']['documents'], 1)
        db, extras, man = backup_kit.read_archive(path)
        self.assertEqual(db['tables']['learner_profile'][0]['name'], 'Asha')
        self.assertEqual(db['tables']['messages'][1]['blocks'][0]['type'], 'flashcards')
        self.assertEqual(extras, {'pi_sessions/sess-1.jsonl': b'{"turn":1}\n'})
        self.assertEqual(man['created_at'], '2026-12-18T12:00:00+00:00')

    def test_empty_export_and_no_extra_files(self):
        path = self.dir / 'empty.tar.gz'
        backup_kit.write_archive(path, {'tables': {}})
        ok = backup_kit.verify_archive(path)
        self.assertTrue(ok['ok'])
        db, extras, _ = backup_kit.read_archive(path)
        self.assertEqual(db['tables'], {})
        self.assertEqual(extras, {})

    def test_atomic_overwrite_keeps_0600(self):
        path = self.dir / 'b.tar.gz'
        backup_kit.write_archive(path, {'tables': {'a': [1]}})
        backup_kit.write_archive(path, {'tables': {'a': [1, 2, 3]}})
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        db, _, _ = backup_kit.read_archive(path)
        self.assertEqual(len(db['tables']['a']), 3)
        self.assertEqual([p.name for p in self.dir.iterdir() if p.name.startswith('.zivo-backup-')], [])

    def test_rejects_bad_inputs_and_unsafe_extra_names(self):
        path = self.dir / 'bad.tar.gz'
        for bad in ('../escape.txt', '/etc/passwd', 'a/../../b', '', 'manifest.json', 'database.json', 'a\\..\\b'):
            with self.assertRaises(backup_kit.BackupError, msg=bad):
                backup_kit.write_archive(path, self.db, {bad: b'x'})
        with self.assertRaises(backup_kit.BackupError):
            backup_kit.write_archive(path, {'tables': {}}, {'f': 'not bytes'})
        with self.assertRaises(backup_kit.BackupError):
            backup_kit.write_archive(path, 'not a dict')
        with self.assertRaises(backup_kit.BackupError):
            backup_kit.write_archive(path, self.db, {'big': b'x' * (backup_kit.MAX_MEMBER_BYTES + 1)})
        self.assertFalse(path.exists())

    def test_verify_detects_tampering_missing_and_corrupt_files(self):
        path = self.dir / 'tampered.tar.gz'
        backup_kit.write_archive(path, self.db, {'pi_sessions/a.jsonl': b'abc'})
        # Rebuild tar with modified member bytes but original manifest.
        with tarfile.open(path, 'r:gz') as tf:
            members = {m.name: tf.extractfile(m).read() for m in tf.getmembers() if m.isfile()}
        bad = self.dir / 'changed.tar.gz'
        with tarfile.open(bad, 'w:gz') as tf:
            for name, data in members.items():
                if name == 'pi_sessions/a.jsonl':
                    data = b'abd'
                info = tarfile.TarInfo(name=name); info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
        with self.assertRaises(backup_kit.BackupError) as ctx:
            backup_kit.verify_archive(bad)
        self.assertIn('checksum mismatch', str(ctx.exception))
        # Missing member listed in manifest
        missing = self.dir / 'missing.tar.gz'
        with tarfile.open(missing, 'w:gz') as tf:
            for name, data in members.items():
                if name == 'pi_sessions/a.jsonl':
                    continue
                info = tarfile.TarInfo(name=name); info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
        with self.assertRaises(backup_kit.BackupError) as ctx2:
            backup_kit.verify_archive(missing)
        self.assertIn('missing file', str(ctx2.exception))
        # Unlisted extra member
        extra = self.dir / 'extra.tar.gz'
        with tarfile.open(extra, 'w:gz') as tf:
            for name, data in members.items():
                info = tarfile.TarInfo(name=name); info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
            info = tarfile.TarInfo(name='sneaky.txt'); info.size = 1
            tf.addfile(info, io.BytesIO(b'x'))
        with self.assertRaises(backup_kit.BackupError) as ctx3:
            backup_kit.verify_archive(extra)
        self.assertIn('unlisted', str(ctx3.exception))
        # Not a tar / path traversal member / wrong format
        corrupt = self.dir / 'corrupt.tar.gz'
        corrupt.write_bytes(b'not a gzip archive')
        with self.assertRaises(backup_kit.BackupError):
            backup_kit.verify_archive(corrupt)
        with self.assertRaises(backup_kit.BackupError):
            backup_kit.verify_archive(self.dir / 'nope.tar.gz')
        trav = self.dir / 'traversal.tar.gz'
        with tarfile.open(trav, 'w:gz') as tf:
            info = tarfile.TarInfo(name='../evil.txt'); info.size = 1
            tf.addfile(info, io.BytesIO(b'x'))
        with self.assertRaises(backup_kit.BackupError):
            backup_kit.verify_archive(trav)
        no_man = self.dir / 'noman.tar.gz'
        with tarfile.open(no_man, 'w:gz') as tf:
            info = tarfile.TarInfo(name='database.json'); info.size = 2
            tf.addfile(info, io.BytesIO(b'{}'))
        with self.assertRaises(backup_kit.BackupError):
            backup_kit.verify_archive(no_man)
        wrong = self.dir / 'wrongfmt.tar.gz'
        m = json.dumps({'format': 'something-else', 'files': {}}).encode()
        with tarfile.open(wrong, 'w:gz') as tf:
            info = tarfile.TarInfo(name='manifest.json'); info.size = len(m)
            tf.addfile(info, io.BytesIO(m))
        with self.assertRaises(backup_kit.BackupError):
            backup_kit.verify_archive(wrong)

    def test_markdown_export_is_readable_and_complete(self):
        md = backup_kit.database_to_markdown(self.db, generated_at='2026-12-18T12:00:00+00:00')
        self.assertTrue(md.startswith('# Zivo data export'))
        self.assertIn('Schema version: 9', md)
        self.assertIn('## Learner profile', md)
        self.assertIn('- **Name:** Asha', md)
        self.assertIn('tone: warm', md)
        self.assertIn('Prefers one concrete example.', md)
        self.assertIn('### Why is the sky blue?', md)
        self.assertIn('**Learner:** Why is the sky blue?', md)
        self.assertIn('**Zivo:** Sunlight scatters off air molecules.', md)
        self.assertIn('_Attachments: notes.txt_', md)
        self.assertIn('Quick check:** Which color scatters most?', md)
        self.assertIn('B. Blue (correct)', md)
        self.assertIn('Learner answered: B', md)
        self.assertIn('Study aid (flashcards): Scattering facts', md)
        self.assertIn('[Rayleigh scattering](https://example.org/rayleigh)', md)
        self.assertIn('**notes.txt** (txt, 120 chars, collection 3)', md)
        self.assertIn('Review items: 1', md)
        self.assertIn('question_bank (1 rows)', md)
        empty = backup_kit.database_to_markdown({'tables': {}})
        self.assertIn('_No profile details saved._', empty)
        self.assertIn('_No chats saved._', empty)


if __name__ == '__main__':
    unittest.main(verbosity=2)
