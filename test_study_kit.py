#!/usr/bin/env python3
"""Unit tests for study planner, Anki export and iCalendar helpers (study_kit.py)."""
import io
import sqlite3
import tempfile
import unittest
import zipfile
from datetime import date, datetime, timezone

import study_kit


class AnkiExportTests(unittest.TestCase):
    def test_tsv_export(self):
        items = [
            {'kind': 'flashcard', 'prompt': 'What is LIFO?', 'answer_text': 'Last in, first out.'},
            {'kind': 'quiz', 'prompt': 'Which is LIFO?', 'options': ['Queue', 'Stack', 'Tree', 'Graph'], 'answer': 1, 'explanation': 'A stack is LIFO.'},
            {'front': 'Front <raw>', 'back': 'Back\nline2'},
            {'front': '', 'back': 'skip me'},
        ]
        tsv = study_kit.build_tsv(items, deck_name='My Deck')
        lines = tsv.splitlines()
        self.assertEqual(lines[:5], ['#separator:tab', '#html:true', '#notetype:Basic', '#deck:My Deck', '#tags:zivo'])
        self.assertTrue(lines[5].startswith('What is LIFO?\tLast in, first out.'))
        self.assertIn('A. Queue<br>B. Stack<br>C. Tree<br>D. Graph', lines[6])
        self.assertIn('Correct answer: B. Stack', lines[6])
        self.assertIn('A stack is LIFO.', lines[6])
        self.assertIn('Front &lt;raw&gt;\tBack<br>line2', lines[7])
        self.assertEqual(len(lines), 8)

    def test_apkg_structure_and_content(self):
        items = [
            {'kind': 'flashcard', 'prompt': 'LIFO?', 'answer_text': 'Stack'},
            {'kind': 'quiz', 'prompt': '2+2?', 'options': ['3', '4', '5', '6'], 'answer': 1, 'explanation': 'Two plus two is four.'},
            {'front': 'Custom', 'back': 'Card'},
            {'front': '', 'back': 'skip'},
        ]
        data = study_kit.build_apkg(items, deck_name='Zivo Test', now=1700000000)
        self.assertTrue(data.startswith(b'PK'))
        stats = study_kit.apkg_stats(data)
        self.assertEqual(sorted(stats['files']), ['collection.anki2', 'media'])
        self.assertEqual(stats['notes'], 3)
        self.assertEqual(stats['cards'], 3)
        self.assertEqual(stats['models'], 1)
        self.assertEqual(stats['decks'], 1)
        self.assertIn('LIFO?', stats['sample_flds'])
        # Inspect the zip directly for the media JSON and the fields.
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            self.assertEqual(zf.read('media'), b'{}')
            raw = zf.read('collection.anki2')
        with tempfile.NamedTemporaryFile(suffix='.sqlite') as tf:
            tf.write(raw); tf.flush()
            conn = sqlite3.connect(tf.name)
            try:
                cols = [r[1] for r in conn.execute('PRAGMA table_info(notes)').fetchall()]
                self.assertIn('flds', cols)
                flds = [r[0] for r in conn.execute('SELECT flds FROM notes ORDER BY id').fetchall()]
                self.assertEqual(len(flds), 3)
                self.assertIn('Correct answer: B. 4', flds[1].replace('<br>', '\n'))
                self.assertEqual(conn.execute('SELECT count(*) FROM col').fetchone()[0], 1)
                self.assertEqual(conn.execute('SELECT ver FROM col').fetchone()[0], 11)
                card = conn.execute('SELECT did, ord, type, queue, due, factor FROM cards ORDER BY id LIMIT 1').fetchone()
                self.assertEqual(card, (1, 0, 0, 0, 1, 2500))
                models = study_kit.json.loads(conn.execute('SELECT models FROM col').fetchone()[0])
                model = next(iter(models.values()))
                self.assertEqual([f['name'] for f in model['flds']], ['Front', 'Back'])
                self.assertEqual(model['tmpls'][0]['qfmt'], '{{Front}}')
            finally:
                conn.close()

    def test_apkg_empty_and_deterministic_ids(self):
        data = study_kit.build_apkg([], deck_name='Empty', now=1700000000)
        self.assertEqual(study_kit.apkg_stats(data)['notes'], 0)
        a = study_kit.apkg_stats(study_kit.build_apkg([{'front': 'Q', 'back': 'A'}], now=1700000000))
        b = study_kit.apkg_stats(study_kit.build_apkg([{'front': 'Q', 'back': 'A'}], now=1700000000))
        self.assertEqual(a['models'], b['models'])
        long_item = {'kind': 'quiz', 'prompt': 'P' * 500, 'options': ['A' * 100] * 4, 'answer': 2, 'explanation': 'E' * 900}
        stats = study_kit.apkg_stats(study_kit.build_apkg([long_item], now=1700000000))
        self.assertEqual(stats['notes'], 1)


class ICalTests(unittest.TestCase):
    def test_build_and_parse_roundtrip(self):
        events = [
            {'summary': 'Review: biology, cells', 'start': '2026-12-20T18:00:00', 'end': '2026-12-20T18:30:00',
             'description': 'Line one\nLine two; with, punctuation \\ backslash', 'url': 'http://127.0.0.1:8787/', 'alarm_minutes': 10},
            {'summary': 'All-day deadline', 'start': '2026-12-22', 'all_day': True, 'description': 'Submit essay'},
            {'summary': 'No end event', 'start': datetime(2026, 12, 21, 9, 0, 0)},
        ]
        ics = study_kit.build_ics(events, calendar_name='Zivo plan', now=datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc))
        self.assertTrue(ics.startswith('BEGIN:VCALENDAR\r\n'))
        self.assertIn('END:VCALENDAR\r\n', ics)
        self.assertIn('BEGIN:VALARM', ics)
        self.assertIn('TRIGGER:-PT10M', ics)
        self.assertIn('DTSTART;VALUE=DATE:20261222', ics)
        self.assertIn('DTEND;VALUE=DATE:20261223', ics)
        self.assertIn('DTSTAMP:20261218T120000Z', ics)
        # Every physical line must be <= 75 octets.
        for ln in ics.split('\r\n'):
            self.assertLessEqual(len(ln.encode('utf-8')), 75, ln[:80])
        parsed = study_kit.parse_ics_events(ics)
        self.assertEqual(len(parsed), 3)
        by_summary = {e['summary']: e for e in parsed}
        self.assertEqual(by_summary['Review: biology, cells']['start'], '20261220T180000')
        self.assertIn('Line one\nLine two; with, punctuation \\ backslash', by_summary['Review: biology, cells']['description'])
        self.assertEqual(by_summary['Review: biology, cells']['url'], 'http://127.0.0.1:8787/')
        self.assertEqual(by_summary['Review: biology, cells']['start'], '20261220T180000')
        self.assertTrue(by_summary['All-day deadline']['all_day'])
        self.assertEqual(by_summary['All-day deadline']['start'], '20261222')
        self.assertEqual(by_summary['No end event']['end'], '20261221T100000')
        self.assertEqual([e['start'] for e in parsed], ['20261220T180000', '20261221T090000', '20261222'])

    def test_parse_folded_and_tzid_feed(self):
        feed = (
            'BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\n'
            'UID:assign-1@example.edu\r\n'
            'DTSTART;TZID=America/New_York:20261223T235900\r\n'
            'DTEND;TZID=America/New_York:20261224T000000\r\n'
            'SUMMARY:Problem set 4 \r\n due Friday\r\n'
            'DESCRIPTION:Submit on Canvas\\, before midnight.\r\n'
            'END:VEVENT\r\nEND:VCALENDAR\r\n'
        )
        events = study_kit.parse_ics_events(feed)
        self.assertEqual(len(events), 1)
        ev = events[0]
        self.assertEqual(ev['summary'], 'Problem set 4 due Friday')
        self.assertEqual(ev['description'], 'Submit on Canvas, before midnight.')
        self.assertEqual(ev['start'], '20261223T235900')
        self.assertEqual(study_kit.normalize_ics_datetime(ev['start']), '2026-12-23T23:59:00')
        self.assertEqual(study_kit.normalize_ics_datetime('20261222'), '2026-12-22')
        self.assertEqual(study_kit.normalize_ics_datetime('20261220T090000Z'), '2026-12-20T09:00:00Z')
        self.assertEqual(study_kit.parse_ics_events(''), [])
        self.assertEqual(study_kit.parse_ics_events('not a calendar'), [])
        self.assertEqual(study_kit.build_ics([{'summary': 'skip', 'start': 'not a date'}, {'start': ''}]), study_kit.build_ics([]))

    def test_uid_stability_and_all_day_end(self):
        ev = {'summary': 'Study', 'start': '2026-12-20', 'all_day': True}
        ics1 = study_kit.build_ics([ev], now=datetime(2026, 1, 1, tzinfo=timezone.utc))
        ics2 = study_kit.build_ics([ev], now=datetime(2026, 1, 2, tzinfo=timezone.utc))
        u1 = [l for l in ics1.split('\r\n') if l.startswith('UID:')][0]
        u2 = [l for l in ics2.split('\r\n') if l.startswith('UID:')][0]
        self.assertEqual(u1, u2)
        self.assertIn('DTEND;VALUE=DATE:20261221', ics1)
        self.assertIn('DESCRIPTION:', study_kit.build_ics([{'summary': 'S', 'start': '2026-12-20T10:00:00', 'description': 'x' * 200}]))


class StudyPlanTests(unittest.TestCase):
    def test_plan_prioritizes_due_and_weak_topics(self):
        due = [{'id': i, 'topic': 'Cells'} for i in range(1, 10)]
        topics = [
            {'topic': 'Cells', 'accuracy': 50.0, 'total': 8, 'due': 2, 'mastered': 1},
            {'topic': 'Stacks', 'accuracy': 85.0, 'total': 4, 'due': 0, 'mastered': 2},
            {'topic': 'General', 'accuracy': 10.0, 'total': 1},
        ]
        plan = study_kit.build_study_plan(due_items=due, mastery_topics=topics, minutes_per_day=40, days=5, start=date(2026, 12, 18), loose_ends=2, learner_name='Asha')
        self.assertEqual(plan['days_count'], 5)
        self.assertEqual(plan['due_total'], 9)
        self.assertEqual(plan['topics'], ['Cells', 'Stacks'])
        self.assertEqual(plan['learner_name'], 'Asha')
        self.assertEqual(len(plan['days']), 5)
        self.assertEqual(plan['days'][0]['date'], '2026-12-18')
        self.assertEqual(plan['days'][0]['weekday'], 'Friday')
        first = plan['days'][0]
        self.assertEqual(first['blocks'][0]['kind'], 'review')
        self.assertTrue(any(b['kind'] == 'practice' and 'Cells' in b['title'] for b in first['blocks']))
        self.assertTrue(any(b['kind'] == 'tidy' for b in first['blocks']))
        all_days_review = sum(b.get('item_count', 0) for d in plan['days'] for b in d['blocks'] if b['kind'] == 'review')
        self.assertEqual(all_days_review, 9)
        for d in plan['days']:
            self.assertLessEqual(d['minutes'], 40)
            self.assertTrue(d['blocks'])
        self.assertNotIn('General', plan['topics'])

    def test_plan_clamps_and_handles_empty_state(self):
        plan = study_kit.build_study_plan(due_items=[], mastery_topics=[], minutes_per_day=1, days=999, start=date(2026, 1, 1))
        self.assertEqual(plan['minutes_per_day'], 5)
        self.assertEqual(len(plan['days']), 60)
        self.assertEqual(plan['days'][0]['blocks'][0]['kind'], 'read')
        self.assertTrue(plan['days'][0]['blocks'][0]['title'])
        plan2 = study_kit.build_study_plan(due_items=[], mastery_topics=None, minutes_per_day=9999, days=0)
        self.assertEqual(plan2['minutes_per_day'], 600)
        self.assertEqual(plan2['days_count'], 1)
        self.assertEqual(plan2['due_total'], 0)

    def test_plan_calendar_events(self):
        due = [{'id': 1}]
        plan = study_kit.build_study_plan(due_items=due, mastery_topics=[{'topic': 'Cells', 'accuracy': 40, 'total': 3}], minutes_per_day=30, days=3, start=date(2026, 12, 18))
        events = study_kit.plan_to_ics_events(plan, start_hour=18)
        self.assertEqual(len(events), 3)
        self.assertIn('2026-12-18T18:00:00', events[0]['start'])
        self.assertEqual(events[0]['alarm_minutes'], 10)
        self.assertIn('Due reviews', events[0]['description'])
        parsed = study_kit.parse_ics_events(study_kit.build_ics(events))
        self.assertEqual(len(parsed), 3)
        self.assertTrue(parsed[0]['summary'].startswith('Zivo study:'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
