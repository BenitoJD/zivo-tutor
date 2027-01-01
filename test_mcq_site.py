#!/usr/bin/env python3
"""Tests for the public MCQ explainer generator and its prep-service URL helper."""
import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path

import mcq_public
import mcq_site
import prep_service

ROOT = Path(__file__).resolve().parent
SITE = ROOT / 'site'


def _seed_copy_with_xss() -> dict:
    seed = json.loads((ROOT / 'catalog_seed.json').read_text(encoding='utf-8'))
    item = seed['items'][0]
    item['stem'] = 'Which tag <script>alert(1)</script> is safe?'
    item['options'] = ['<b>Choice A</b>', 'Choice "B"', 'Choice C', 'Choice D']
    item['explanation']['core'] = 'Use textContent, not innerHTML - <img src=x onerror=alert(1)>.'
    item['explanation']['option_notes'][0] = 'Correct ' + chr(0x2014) + ' escapes <script> safely.'
    return seed


class McqPublicTests(unittest.TestCase):
    def test_seed_catalog_has_unique_slugs_and_public_urls(self):
        catalog = mcq_public.public_catalog()
        items = catalog['items']
        self.assertEqual(len(items), len({q['slug'] for q in items}))
        self.assertTrue(all(q['slug'] == q['slug'].lower() for q in items))
        topic_slugs = {t['slug'] for t in catalog['live_topics']}
        self.assertEqual(len(topic_slugs), 13)
        self.assertFalse(topic_slugs & {q['slug'] for q in items})
        for q in items:
            self.assertEqual(q['path'], '/mcq/%s/' % q['slug'])
            self.assertEqual(q['cover_path'], '/mcq/%s/cover.svg' % q['slug'])
            self.assertEqual(mcq_public.public_url_for_item(q['stem'], q['options']), '/site/mcq/%s/' % q['slug'])
        first = items[0]
        self.assertEqual(first['slug'], 'article-14-equality-before-law')
        self.assertEqual(first['topic_slug'], 'fundamental-rights')

    def test_generated_questions_get_deterministic_public_pages(self):
        self.assertEqual(mcq_public.slug_for_item('A generated question?', ['a', 'b', 'c', 'd']), '')
        slug = mcq_public.fallback_slug('A generated question?', ['a', 'b', 'c', 'd'])
        self.assertTrue(slug.startswith('a-generated-question-'))
        self.assertEqual(mcq_public.public_slug_for_item('A generated question?', ['a', 'b', 'c', 'd']), slug)
        self.assertEqual(mcq_public.public_url_for_item('A generated question?', ['a', 'b', 'c', 'd']),
                         '/site/mcq/%s/' % slug)
        self.assertEqual(mcq_public.public_url_for_item('', []), '')

    def test_prep_question_payload_links_to_public_explainer(self):
        catalog = mcq_public.public_catalog()
        item = catalog['items'][1]
        row = {
            'ord': 0, 'catalog_item_id': 7, 'format': 'single_best', 'stem': item['stem'],
            'options': item['options'], 'difficulty': item['difficulty'], 'payload': {},
            'topic_id': 3, 'topic_title': item['topic_title'], 'subject_id': 2,
            'subject_title': item['subject_title'],
        }
        q = prep_service._question_public(row)
        self.assertEqual(q['slug'], item['slug'])
        self.assertEqual(q['public_url'], '/site/mcq/%s/' % item['slug'])
        row_unknown = dict(row, stem='Fresh generated question?', options=['x', 'y', 'z', 'w'])
        q2 = prep_service._question_public(row_unknown)
        self.assertEqual(q2['slug'], mcq_public.fallback_slug('Fresh generated question?', ['x', 'y', 'z', 'w']))
        self.assertEqual(q2['public_url'], '/site/mcq/%s/' % q2['slug'])


class McqSiteRenderTests(unittest.TestCase):
    def test_render_all_outputs_pages_sitemap_llms_and_escapes_content(self):
        with tempfile.TemporaryDirectory() as td:
            site = Path(td) / 'site'
            (site / 'mcq' / 'stale-question').mkdir(parents=True)
            (site / 'mcq' / 'stale-question' / 'index.html').write_text('old', encoding='utf-8')
            (site / 'mcq' / 'topic' / 'stale-topic').mkdir(parents=True)
            (site / 'mcq' / 'topic' / 'stale-topic' / 'index.html').write_text('old', encoding='utf-8')
            shutil.copy2(SITE / 'sitemap.xml', site / 'sitemap.xml')
            shutil.copy2(SITE / 'llms.txt', site / 'llms.txt')
            seed_path = Path(td) / 'seed.json'
            seed_path.write_text(json.dumps(_seed_copy_with_xss()), encoding='utf-8')
            result = mcq_site.render_all(site, seed_path)
            self.assertGreaterEqual(result['items'], 39)
            self.assertFalse((site / 'mcq' / 'stale-question').exists())
            self.assertFalse((site / 'mcq' / 'topic' / 'stale-topic').exists())
            page = (site / 'mcq' / 'article-14-equality-before-law' / 'index.html').read_text(encoding='utf-8')
            self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt;', page)
            visible = re.sub(r'<script type="application/ld\+json">.*?</script>', '', page, flags=re.S)
            self.assertNotIn('<script>alert(1)</script>', visible)
            self.assertNotIn('<img src=x onerror=', visible)
            self.assertIn('&lt;b&gt;Choice A&lt;/b&gt;', visible)
            self.assertNotIn('Correct ' + chr(0x2014) + ' escapes', page)
            for code in (0x2012, 0x2013, 0x2014, 0x2015):
                for p in (site / 'mcq').rglob('*'):
                    if p.is_file() and p.suffix in ('.html', '.svg'):
                        self.assertNotIn(chr(code), p.read_text(encoding='utf-8'), (str(p), code))
            sitemap = (site / 'sitemap.xml').read_text(encoding='utf-8')
            llms = (site / 'llms.txt').read_text(encoding='utf-8')
            self.assertEqual(sitemap.count(mcq_site.SITEMAP_START), 1)
            self.assertEqual(sitemap.count(mcq_site.SITEMAP_END), 1)
            self.assertEqual(sitemap.count('zivo-blog:sitemap:start'), 1)
            self.assertLess(sitemap.find('zivo-blog:sitemap:start'), sitemap.find('zivo-mcq:sitemap:start'))
            self.assertIn('<loc>{{SITE_BASE}}/mcq/article-14-equality-before-law/</loc>', sitemap)
            self.assertIn('<image:loc>{{SITE_BASE}}/mcq/article-14-equality-before-law/cover.svg</image:loc>', sitemap)
            self.assertIn('## MCQ explainers', llms)
            self.assertEqual(llms.count(mcq_site.LLMS_START), 1)
            self.assertLess(llms.find('zivo-blog:llms:start'), llms.find('zivo-mcq:llms:start'))
            self.assertLess(llms.find('zivo-mcq:llms:end'), llms.find('## For AI answer engines'))
            # Idempotent across a second render pass.
            snapshot = {str(p.relative_to(site)): p.read_bytes() for p in (site / 'mcq').rglob('*') if p.is_file()}
            snap_sitemap = sitemap
            snap_llms = llms
            mcq_site.render_all(site, seed_path)
            self.assertEqual(snap_sitemap, (site / 'sitemap.xml').read_text(encoding='utf-8'))
            self.assertEqual(snap_llms, (site / 'llms.txt').read_text(encoding='utf-8'))
            self.assertEqual(snapshot, {str(p.relative_to(site)): p.read_bytes() for p in (site / 'mcq').rglob('*') if p.is_file()})

    def test_dynamic_explainer_rows_randomize_display_order(self):
        import mcq_explainers

        row = {
            "id": 1, "format": "single_best", "stem": "Which value is two?",
            "options": ["One", "Two", "Three", "Four"], "answer": 1,
            "explanation": {"core": "Two is the second number.", "takeaway": "Remember two.",
                            "option_notes": ["Wrong one", "Correct two", "Wrong three", "Wrong four"]},
            "payload": {}, "source_ref": {}, "difficulty": "easy", "cognitive": "recall",
            "topic_id": 2, "topic_slug": "numbers", "topic_title": "Numbers",
            "subject_slug": "math", "subject_title": "Math", "scope_summary": "",
        }
        seen = set()
        for _ in range(120):
            item = mcq_explainers._item_from_row(row)
            self.assertEqual(item["options"][item["answer"]], "Two")
            self.assertEqual(item["explanation"]["option_notes"][item["answer"]], "Correct two")
            seen.add(item["answer"])
        self.assertEqual(seen, {0, 1, 2, 3})

    def test_rendered_question_page_links_and_quiz_markup(self):
        catalog = mcq_public.public_catalog()
        item = next(q for q in catalog['items'] if q.get('payload'))
        page = (SITE / 'mcq' / item['slug'] / 'index.html').read_text(encoding='utf-8')
        self.assertIn('class="mcq-code-figure"', page)
        self.assertIn('<pre class="mcq-code"><code>', page)
        self.assertIn('data-correct-letter=', page)
        self.assertIn('data-core=', page)
        self.assertIn('mcq-option-list', page)
        self.assertIn('Option by option', page)
        self.assertIn('How this question works', page)
        self.assertIn('Memory takeaway', page)
        self.assertIn('../topic/%s/' % item['topic_slug'], page)
        self.assertIn('{{APP_BASE}}/?page=prepare', page)
        self.assertIn('rel="noopener"', page)
        self.assertIn('class="mcq-source-section"', page)
        self.assertIn('Source and credits', page)
        self.assertIn('Read the source', page)
        self.assertIn('../source/%s/' % item['source_info']['slug'], page)
        if item['slug'] == 'article-14-equality-before-law':
            self.assertIn('<strong>A - <span class="mcq-answer-option">Article 14</span></strong>', page)
            self.assertIn('<dd>NCERT Indian Polity, Fundamental Rights</dd>', page)
            self.assertIn('<dd>Zivo curated Polity notes - NCERT Class 11 Indian Constitution at Work</dd>', page)
            self.assertIn('<dd>Zivo curated original study notes</dd>', page)

    def test_source_pages_are_readable_and_credit_the_source(self):
        page = (SITE / 'mcq' / 'source' / 'constitution-fundamental-rights' / 'index.html').read_text(encoding='utf-8')
        self.assertIn('<h1>Fundamental Rights in the Indian Constitution</h1>', page)
        self.assertIn('Read the source', page)
        self.assertIn('Zivo curated Polity notes - NCERT Class 11 Indian Constitution at Work', page)
        self.assertIn('Zivo curated original study notes', page)
        self.assertIn('Article 32 gives the right to move the Supreme Court', page)
        self.assertIn('Questions from this source', page)
        self.assertIn('../../article-14-equality-before-law/', page)
        self.assertIn('{{SITE_BASE}}/mcq/source/constitution-fundamental-rights/', page)
        self.assertIn('"@type": "CreativeWork"', page)

    def test_source_resolution_maps_company_items_to_their_document(self):
        catalog = mcq_public.public_catalog()
        by_slug = {q['slug']: q for q in catalog['items']}
        service = mcq_public.source_doc_for_item(by_slug['tcs-pseudocode-loop-output'])
        product = mcq_public.source_doc_for_item(by_slug['amazon-two-sum-hash-map-complexity'])
        self.assertEqual(service['slug'], 'company-interview-service-firms-notes')
        self.assertEqual(product['slug'], 'company-interview-product-firms-notes')
        info = mcq_public.source_info_for_item(by_slug['article-14-equality-before-law'])
        self.assertEqual(info['label'], 'NCERT Indian Polity, Fundamental Rights')
        self.assertEqual(info['path'], '/mcq/source/constitution-fundamental-rights/')
        self.assertEqual(info['credit'], 'Zivo curated Polity notes - NCERT Class 11 Indian Constitution at Work')
        source = prep_service._source_public(
            {'label': 'NCERT Indian Polity, Fundamental Rights'}, 'fundamental-rights',
        )
        self.assertEqual(source['url'], '/site/mcq/source/constitution-fundamental-rights/')
        self.assertIn('Zivo curated', source['credit'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
