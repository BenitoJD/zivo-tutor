#!/usr/bin/env python3
"""Tests for the Zivo Blog schema/renderer, content agent and static blog routes."""
from __future__ import annotations

import hashlib
import http.client
import json
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

import blog_agent
import blog_site
import tutor_app
import tutor_harness

ROOT = Path(__file__).resolve().parent
SITE = ROOT / 'site'
CONTENT = ROOT / 'blog_content'
POSTS = CONTENT / 'posts'


def _words(count_needed: int = 760) -> str:
    sentence = ('Retrieval practice asks you to produce an answer from memory and then check the missing pieces carefully '
                'before returning to the source for one targeted repair. ')
    out = []
    total = 0
    while total < count_needed:
        out.append(sentence)
        total += len(sentence.split())
    return ' '.join(out)


def fake_article(**overrides):
    slug = overrides.pop('slug', 'new-study-guide')
    title = overrides.pop('title', 'A Practical Study Guide for New Learners')
    article = {
        'title': title,
        'slug': slug,
        'excerpt': 'A practical study guide with clear steps, a routine and a check so learners can use it right away.',
        'quick_answer': ('To study this topic well, explain one idea in plain language, answer a check from memory and '
                         'return to the missed piece after a short gap. Short active sessions beat passive rereading.'),
        'key_takeaways': [
            'Answer one question from memory before checking the source.',
            'Start each session with a clear target and finish with a recall check.',
            'Bring missed ideas back after a day and again later in the week.',
        ],
        'category': 'study-systems',
        'tags': ['study', 'memory', 'routine'],
        'seo_title': 'A Practical Study Guide for New Learners and Students',
        'seo_description': ('A practical study guide with a clear routine, recall check and tips for remembering '
                            'what you study.'),
        'cta': {
            'heading': 'Try this with your own topic.',
            'body': 'Bring one topic to Zivo and get a clear explanation, a quick check and a review plan.',
            'button_label': 'Open Zivo free',
            'prompt': 'Explain one topic I am studying clearly',
        },
        'blocks': [
            {'type': 'paragraph', 'text': _words(170)},
            {'type': 'heading', 'level': 2, 'text': 'Start with one clear question'},
            {'type': 'paragraph', 'text': _words(170)},
            {'type': 'list', 'style': 'bullet', 'items': [
                'Write one question from memory before opening the notes.',
                'Check the gap and repair one detail at a time.',
                'Return to the same question tomorrow.',
            ]},
            {'type': 'callout', 'tone': 'tip', 'heading': 'A small tip', 'body': _words(30)},
            {'type': 'heading', 'level': 2, 'text': 'Build a short routine'},
            {'type': 'paragraph', 'text': _words(170)},
            {'type': 'table', 'caption': 'A sample week', 'headers': ['Day', 'Task'],
             'rows': [['Day one', 'Read and write questions'], ['Day two', 'Answer from memory']]},
            {'type': 'steps', 'title': 'Four steps', 'items': [
                {'title': 'Choose', 'text': 'Pick one small idea.'},
                {'title': 'Explain', 'text': 'Say it in your own words.'},
                {'title': 'Check', 'text': 'Answer one question without notes.'},
                {'title': 'Return', 'text': 'Review the missed piece later.'},
            ]},
            {'type': 'heading', 'level': 2, 'text': 'Keep the routine going'},
            {'type': 'paragraph', 'text': _words(170)},
            {'type': 'faq', 'items': [
                {'q': 'How long should a session be?', 'a': 'Aim for a short focused block of twenty to forty minutes and finish with one recall check.'},
                {'q': 'What if I miss a question?', 'a': 'Repair only the missing piece, then retry the same question out loud before moving on.'},
            ]},
            {'type': 'heading', 'level': 2, 'text': 'Try it today'},
            {'type': 'paragraph', 'text': _words(80)},
        ],
        'published_at': '2026-12-26T09:00:00+05:30',
        'updated_at': '2026-12-26T09:00:00+05:30',
        'source_urls': ['https://example.edu/study-guide'],
    }
    article.update(overrides)
    return article


def fake_post(**overrides):
    article = fake_article()
    allowed = ['https://example.edu/study-guide']
    data = {
        'slug': article['slug'],
        'title': article['title'],
        'excerpt': article['excerpt'],
        'quick_answer': article['quick_answer'],
        'key_takeaways': article['key_takeaways'],
        'category': article['category'],
        'tags': article['tags'],
        'seo_title': article['seo_title'],
        'seo_description': article['seo_description'],
        'published_at': '2026-12-26T09:00:00+05:30',
        'updated_at': '2026-12-26T09:00:00+05:30',
        'cta': article['cta'],
        'blocks': article['blocks'],
        'sources': [{'title': 'Study guide', 'url': allowed[0], 'publisher': 'example.edu'}],
    }
    data.update(overrides)
    return blog_site.validate_post(data, source_urls=allowed)


def fake_research(query='active recall'):
    return {
        'ok': True,
        'query': query,
        'signals': [
            {'title': 'Evidence on retrieval practice', 'url': 'https://example.edu/study-guide',
             'site': 'example.edu', 'snippet': 'Testing yourself improves recall compared with rereading.', 'query': query},
        ],
        'sources': [
            {'title': 'Evidence on retrieval practice', 'url': 'https://example.edu/study-guide',
             'publisher': 'example.edu', 'published': '', 'fetched': True},
        ],
        'context': ('Web research for: "active recall"\n[Source 1] Evidence on retrieval practice\n'
                    'URL: https://example.edu/study-guide\nTesting yourself improves recall compared with rereading.'),
        'pages_read': 1,
    }


def temp_site(tmp: Path) -> Path:
    site = tmp / 'site'
    site.mkdir()
    (site / 'sitemap.xml').write_text((SITE / 'sitemap.xml').read_text(encoding='utf-8'), encoding='utf-8')
    (site / 'llms.txt').write_text((SITE / 'llms.txt').read_text(encoding='utf-8'), encoding='utf-8')
    return site


class BlogSchemaTests(unittest.TestCase):
    def test_parse_json_object_accepts_fences_and_surrounding_text(self):
        obj = {'slug': 'ok', 'n': 2}
        self.assertEqual(blog_site.parse_json_object('```json\n' + json.dumps(obj) + '\n```'), obj)
        self.assertEqual(blog_site.parse_json_object('Here is the JSON:\n' + json.dumps(obj) + '\nDone.'), obj)
        self.assertEqual(blog_site.parse_json_object('prefix {"a":1} suffix'), {'a': 1})
        with self.assertRaises(ValueError):
            blog_site.parse_json_object('not json at all')
        with self.assertRaises(ValueError):
            blog_site.parse_json_object('')

    def test_validate_post_normalises_text_cta_and_counts(self):
        raw = fake_article()
        em = chr(0x2014)
        en = chr(0x2013)
        raw['blocks'][0]['text'] = raw['blocks'][0]['text'] + ' One ' + em + ' two ' + en + ' three.'
        raw['tags'] = ['Study', 'MEMORY', 'routine']
        raw['slug'] = 'Bad Slug!'
        raw.pop('cta')
        post = blog_site.validate_post(raw, source_urls=['https://example.edu/study-guide'])
        first_text = post['blocks'][0]['text']
        self.assertNotIn(em, first_text)
        self.assertNotIn(en, first_text)
        self.assertIn('One - two - three', first_text)
        self.assertEqual(post['tags'], ['study', 'memory', 'routine'])
        self.assertEqual(post['slug'], 'bad-slug')
        self.assertIn('cta', post)
        self.assertTrue(post['cta']['prompt'])
        self.assertGreater(post['word_count'], 600)
        self.assertGreaterEqual(post['read_time_min'], 2)
        self.assertEqual(post['published'], True)
        # deterministic slug / datetime normalisation
        raw['published_at'] = '2026-12-01'
        raw['updated_at'] = '2026-11-01'
        post2 = blog_site.validate_post(raw, source_urls=['https://example.edu/study-guide'])
        self.assertEqual(post2['updated_at'], post2['published_at'])
        self.assertTrue(post2['published_at'].startswith('2026-12-01T09:00:00'))

    def test_validate_post_rejects_bad_fields_blocks_and_sources(self):
        base = fake_article()
        cases = [
            ('missing title', {k: v for k, v in base.items() if k != 'title'}),
            ('bad category', dict(base, category='nonsense')),
            ('bad block type', dict(base, blocks=base['blocks'] + [{'type': 'script', 'text': 'x'}])),
            ('bad table row', dict(base, blocks=base['blocks'] + [{'type': 'table', 'headers': ['A', 'B'], 'rows': [['one']]}])),
            ('bad url', dict(base, source_urls=['javascript:alert(1)'])),
            ('too short', dict(base, blocks=[{'type': 'paragraph', 'text': 'Short text only.'}] * 4)),
            ('too long seo title', dict(base, seo_title='T' * 90)),
            ('too many tags', dict(base, tags=['a1', 'b2', 'c3', 'd4', 'e5', 'f6', 'g7'])),
        ]
        for label, raw in cases:
            with self.subTest(label=label):
                with self.assertRaises(blog_site.PostValidationError):
                    blog_site.validate_post(raw, source_urls=['https://example.edu/study-guide'])

    def test_validate_post_approves_only_supplied_source_urls(self):
        raw = fake_article(source_urls=['https://not-approved.example/article'])
        with self.assertRaises(blog_site.PostValidationError) as ctx:
            blog_site.validate_post(raw, source_urls=['https://example.edu/study-guide'])
        self.assertIn('approved research source list', str(ctx.exception))
        ok = blog_site.validate_post(fake_article(), source_urls=['https://example.edu/study-guide/'])
        self.assertEqual(len(ok['sources']), 1)
        self.assertEqual(ok['sources'][0]['publisher'], 'example.edu')
        # sources supplied directly with the approved URL also work
        data = fake_article()
        data.pop('source_urls')
        data['sources'] = [{'title': 'Study guide', 'url': 'https://example.edu/study-guide', 'publisher': 'example.edu'}]
        ok2 = blog_site.validate_post(data, source_urls=['https://example.edu/study-guide'])
        self.assertEqual(ok2['sources'][0]['url'], 'https://example.edu/study-guide')

    def test_block_renderer_escapes_html_and_builds_toc(self):
        post = fake_post()
        post['blocks'].insert(0, {'type': 'paragraph', 'text': 'Watch <script>alert(1)</script> and & copy.'})
        html, toc = blog_site.render_blocks(post['blocks'])
        self.assertNotIn('<script>alert', html)
        self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt;', html)
        self.assertIn('&amp; copy', html)
        labels = [label for _anchor, label in toc]
        self.assertIn('Start with one clear question', labels)
        self.assertIn('Frequently asked questions', labels)
        self.assertIn('class="blog-callout blog-callout-tip"', html)
        self.assertIn('<table class="blog-table">', html)
        self.assertIn('<ol class="blog-steps">', html)
        self.assertIn('class="faq-grid"', html)
        # duplicate headings get unique anchors
        html2, toc2 = blog_site.render_blocks([
            {'type': 'heading', 'level': 2, 'text': 'Same'},
            {'type': 'heading', 'level': 2, 'text': 'Same'},
        ])
        self.assertEqual([a for a, _ in toc2], ['same', 'same-2'])
        self.assertIn('id="same-2"', html2)

    def test_cover_svg_is_valid_deterministic_and_escaped(self):
        post = fake_post(title='Cats, Dogs & <Tags>: A Study Guide')
        svg = blog_site.render_cover_svg(post)
        root = ET.fromstring(svg)
        self.assertTrue(root.tag.endswith('svg'))
        self.assertIn('Cats, Dogs &amp; &lt;Tags&gt;', svg)
        self.assertNotIn('<Tags>', svg)
        self.assertEqual(svg, blog_site.render_cover_svg(dict(post)))
        other = fake_post(slug='another-slug')
        self.assertNotEqual(svg, blog_site.render_cover_svg(other))
        self.assertNotIn('{aria}', svg)
        self.assertIn('viewBox="0 0 1200 630"', svg)

    def test_post_page_metadata_jsonld_faq_and_related_links(self):
        post = fake_post()
        other = fake_post(slug='second-guide', title='Second Guide for Learners')
        page, toc = blog_site.render_post_page(post, [post, other])
        self.assertIn('<link rel="canonical" href="{{SITE_BASE}}/blog/new-study-guide/">', page)
        self.assertIn('<meta property="og:type" content="article">', page)
        self.assertIn('<meta property="og:image" content="{{SITE_BASE}}/blog/new-study-guide/cover.svg">', page)
        self.assertIn('<meta name="twitter:card" content="summary_large_image">', page)
        self.assertNotIn('googlesyndication.com/pagead/js/adsbygoogle.js', page)
        self.assertIn('rel="alternate" type="application/rss+xml"', page)
        self.assertIn('class="answer blog-answer"', page)
        self.assertIn('class="blog-takeaways"', page)
        self.assertIn('blog-toc', page)
        self.assertIn('class="blog-cta-site"', page)
        self.assertIn('Open Zivo free at', page)
        self.assertIn('https://zivo.fyi', page)
        self.assertIn('aria-current="page">Blog</a>', page)
        self.assertIn('<meta name="author" content="Zivo Learning Team">', page)
        self.assertIn('<meta property="article:author" content="{{SITE_BASE}}/about/">', page)
        self.assertIn('<a href="../../about/">Zivo Learning Team</a>', page)
        self.assertIn('<a class="blog-chip" href="../category/study-systems/">Study Systems</a>', page)
        self.assertIn('<a href="../category/study-systems/">Study Systems</a><span>/</span><span aria-current="page">', page)
        self.assertIn('<span>Published <time datetime="2026-12-26">26 December 2026</time></span>', page)
        self.assertIn('<span>Updated <time datetime="2026-12-26">26 December 2026</time></span>', page)
        self.assertIn('class="blog-cite"', page)
        self.assertIn('Cite this guide:</b> Zivo Learning Team', page)
        blocks = re.findall(r'<script type="application/ld\+json">(.*?)</script>', page, re.S)
        self.assertEqual(len(blocks), 1)
        data = json.loads(blocks[0])
        graph = data['@graph']
        types = [n['@type'] for n in graph]
        for expected_type in ('Organization', 'WebSite', 'Blog', 'WebPage', 'BreadcrumbList', 'BlogPosting', 'FAQPage', 'HowTo'):
            self.assertIn(expected_type, types)
        org = [n for n in graph if n['@type'] == 'Organization' and n.get('@id', '').endswith('/#organization')][0]
        self.assertEqual(org['name'], 'Zivo')
        self.assertEqual(org['logo']['url'], '{{APP_BASE}}/logo-512.png')
        self.assertEqual(org['logo']['width'], 512)
        self.assertEqual(org['contactPoint']['url'], 'https://github.com/BenitoJD/zivo-tutor/issues')
        website = [n for n in graph if n['@type'] == 'WebSite'][0]
        self.assertEqual(website['publisher']['@id'], org['@id'])
        self.assertEqual(website['url'], '{{APP_BASE}}/')
        breadcrumb = [n for n in graph if n['@type'] == 'BreadcrumbList'][0]
        self.assertEqual(len(breadcrumb['itemListElement']), 4)
        self.assertEqual(breadcrumb['itemListElement'][2]['item'], '{{SITE_BASE}}/blog/category/study-systems/')
        faq = [n for n in graph if n['@type'] == 'FAQPage'][0]
        self.assertEqual(len(faq['mainEntity']), 2)
        for item in faq['mainEntity']:
            self.assertIn(item['name'], page)
            self.assertIn(item['acceptedAnswer']['text'], page)
        posting = [n for n in graph if n['@type'] == 'BlogPosting'][0]
        self.assertEqual(posting['headline'], post['title'])
        self.assertEqual(posting['author']['name'], 'Zivo Learning Team')
        self.assertEqual(posting['publisher']['@id'], '{{APP_BASE}}/#organization')
        self.assertEqual(posting['url'], '{{SITE_BASE}}/blog/new-study-guide/')
        self.assertTrue(posting['isAccessibleForFree'])
        self.assertIn('citation', posting)
        self.assertTrue(posting['about'])
        self.assertIn('speakable', posting)
        self.assertIn('.blog-answer p', posting['speakable']['cssSelector'])
        howto = [n for n in graph if n['@type'] == 'HowTo'][0]
        self.assertEqual(howto['name'], 'Four steps')
        self.assertEqual(len(howto['step']), 4)
        self.assertEqual(howto['step'][0]['name'], 'Choose')
        self.assertEqual(howto['step'][0]['@type'], 'HowToStep')
        # Related cards on a post page use ../slug/ links and ../slug/cover.svg images.
        self.assertIn('href="../second-guide/"', page)
        self.assertIn('src="../second-guide/cover.svg"', page)
        self.assertNotIn('href="second-guide/"', page)
        # app CTA links carry encoded study intent without spaces (skip JSON-LD entity IDs)
        page_links = re.sub(r'<script type="application/ld\+json">.*?</script>', '', page, flags=re.S)
        app_refs = re.findall(r'\{\{APP_BASE\}\}([^"\'\s<>]*)', page_links)
        self.assertTrue(app_refs)
        for suffix in app_refs:
            self.assertTrue(suffix.startswith('/?q=') or suffix in ('/file-share/', '/audiobooks/', '/tools/'), suffix)
            self.assertNotIn(' ', suffix)
        self.assertFalse(any(ord(ch) in (0x2012, 0x2013, 0x2014, 0x2015) for ch in page))
        self.assertTrue(toc)
        # Related section uses the blog grid and shows the other post only.
        self.assertEqual(page.count('class="blog-card"'), 1)

    def test_faq_heading_renders_once_with_custom_title(self):
        post = fake_post()
        blocks = list(post['blocks'])
        faq_index = [i for i, b in enumerate(blocks) if b['type'] == 'faq'][0]
        blocks.insert(faq_index, {'type': 'heading', 'level': 2, 'text': 'Common questions about study habits'})
        html, toc = blog_site.render_blocks(blocks)
        self.assertEqual(html.count('>Frequently asked questions</h2>'), 0)
        self.assertEqual(html.count('>Common questions about study habits</h2>'), 1)
        labels = [label for _anchor, label in toc]
        self.assertEqual(labels.count('Common questions about study habits'), 1)
        self.assertIn('class="blog-faq"', html)
        self.assertIn('How long should a session be?', html)
        self.assertEqual(len(re.findall(r'<h2\b', html)), len([b for b in blocks if b['type'] == 'heading' and b.get('level', 2) == 2]))

    def test_index_manifest_and_rss(self):
        posts = [
            fake_post(),
            fake_post(slug='second-guide', title='Second Guide for Learners',
                      category='learning-science', published_at='2026-12-20T09:00:00+05:30'),
        ]
        index = blog_site.render_blog_index(posts)
        self.assertIn('<link rel="canonical" href="{{SITE_BASE}}/blog/">', index)
        self.assertIn('class="blog-card blog-card-featured"', index)
        self.assertIn('href="new-study-guide/"', index)
        self.assertIn('src="new-study-guide/cover.svg"', index)
        self.assertIn('href="#learning-science"', index)
        self.assertIn('href="category/learning-science/"', index)
        self.assertIn('href="feed.xml"', index)
        # 1 featured card plus 1 card in each category section (2 posts, two categories).
        self.assertEqual(index.count('<article class="blog-card'), 3)
        ld = json.loads(re.findall(r'<script type="application/ld\+json">(.*?)</script>', index, re.S)[0])
        types = [n['@type'] for n in ld['@graph']]
        self.assertIn('Organization', types)
        self.assertIn('WebSite', types)
        self.assertIn('Blog', types)
        self.assertIn('ItemList', types)
        category_lists = [n for n in ld['@graph'] if n.get('@id') == '{{SITE_BASE}}/blog/#categories']
        self.assertEqual(len(category_lists), 1)
        self.assertEqual(len(category_lists[0]['itemListElement']), 2)
        manifest = json.loads(blog_site.render_manifest(posts))
        self.assertEqual(manifest['count'], 2)
        self.assertEqual(manifest['posts'][0]['url'], '{{SITE_BASE}}/blog/new-study-guide/')
        self.assertEqual(manifest['posts'][0]['category_name'], 'Study Systems')
        self.assertEqual(manifest['posts'][0]['category_path'], '/blog/category/study-systems/')
        study_cat = [c for c in manifest['categories'] if c['slug'] == 'study-systems'][0]
        self.assertEqual(study_cat['post_count'], 1)
        self.assertEqual(study_cat['url'], '{{SITE_BASE}}/blog/category/study-systems/')
        rss = blog_site.render_rss(posts)
        root = ET.fromstring(rss)
        items = root.findall('./channel/item')
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0].findtext('link'), '{{SITE_BASE}}/blog/new-study-guide/')
        self.assertEqual(items[0].findtext('category'), 'Study Systems')
        self.assertTrue(items[0].findtext('pubDate').endswith('+0530'))
        self.assertEqual(items[0].findtext('{http://purl.org/dc/elements/1.1/}creator'), 'Zivo Learning Team')
        encoded = items[0].findtext('{http://purl.org/rss/1.0/modules/content/}encoded')
        self.assertIn('Quick answer:', encoded)
        self.assertIn('Read the full guide on Zivo Blog', encoded)

    def test_render_all_updates_site_files_idempotently_and_removes_stale(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            site = temp_site(tmp)
            posts_dir = tmp / 'content' / 'posts'
            blog_site.save_post_json(fake_post(), posts_dir)
            blog_site.save_post_json(fake_post(slug='second-guide', title='Second Guide for Learners'), posts_dir)
            # an unpublished post stays out of the public site
            draft_post = fake_post(slug='draft-only', title='Draft Guide for Later Learners')
            draft_post['published'] = False
            blog_site.save_post_json(draft_post, posts_dir)
            result = blog_site.render_all(site, posts_dir)
            self.assertEqual(result['posts'], 2)
            for rel in ('blog/index.html', 'blog/feed.xml', 'blog/posts.json',
                        'blog/category/study-systems/index.html',
                        'blog/new-study-guide/index.html', 'blog/new-study-guide/cover.svg',
                        'blog/second-guide/index.html'):
                self.assertTrue((site / rel).is_file(), rel)
            self.assertFalse((site / 'blog' / 'draft-only').exists())
            sitemap_once = (site / 'sitemap.xml').read_text(encoding='utf-8')
            llms_once = (site / 'llms.txt').read_text(encoding='utf-8')
            self.assertIn('{{SITE_BASE}}/blog/new-study-guide/', sitemap_once)
            self.assertIn('{{SITE_BASE}}/blog/category/study-systems/', sitemap_once)
            self.assertIn('<image:image>', sitemap_once)
            self.assertIn('xmlns:image="http://www.google.com/schemas/sitemap-image/1.1"', sitemap_once)
            ET.fromstring(sitemap_once.replace('{{SITE_BASE}}', 'https://zivo.test/site'))
            self.assertEqual(sitemap_once.count('zivo-blog:sitemap:start'), 1)
            self.assertEqual(llms_once.count('zivo-blog:llms:start'), 1)
            self.assertIn('## Blog', llms_once)
            self.assertIn('Second Guide for Learners', llms_once)
            self.assertIn('{{SITE_BASE}}/blog/category/study-systems/', llms_once)
            self.assertIn('Quick answer:', llms_once)
            # Idempotent second pass leaves the managed blocks unchanged.
            blog_site.render_all(site, posts_dir)
            self.assertEqual(sitemap_once, (site / 'sitemap.xml').read_text(encoding='utf-8'))
            self.assertEqual(llms_once, (site / 'llms.txt').read_text(encoding='utf-8'))
            # A removed post's directory is cleaned up on the next render.
            (posts_dir / 'second-guide.json').unlink()
            blog_site.render_all(site, posts_dir)
            self.assertFalse((site / 'blog' / 'second-guide').exists())
            self.assertNotIn('/blog/second-guide/', (site / 'sitemap.xml').read_text(encoding='utf-8'))
            manifest = json.loads((site / 'blog' / 'posts.json').read_text(encoding='utf-8'))
            self.assertEqual(manifest['count'], 1)

    def test_image_metadata_validation_and_rendering(self):
        hero = {
            'file': 'hero-photo.jpg', 'alt': 'Student writing notes at a desk', 'caption': 'A quiet study desk.',
            'credit': 'Tester / Openverse', 'license': 'CC0 1.0', 'source_url': 'https://images.example.org/hero',
            'content_hash': 'a' * 64, 'provider': 'openverse', 'width': 1600, 'height': 1000,
        }
        inline = {
            'file': 'inline-photo.jpg', 'alt': 'Open notebook and pen', 'caption': 'Notes on a study desk.',
            'credit': 'Tester / Wikimedia Commons', 'license': 'Public domain',
            'source_url': 'https://commons.example.org/inline', 'content_hash': 'b' * 64,
            'provider': 'wikimedia', 'width': 1200, 'height': 800,
        }
        post = fake_post(hero_image=hero, inline_image=inline)
        page, _toc = blog_site.render_post_page(post, [post])
        self.assertIn('<figure class="blog-cover blog-cover-photo">', page)
        self.assertIn('<img src="hero-photo.jpg" alt="Student writing notes at a desk" width="1600" height="1000" decoding="async" fetchpriority="high">', page)
        self.assertIn('<figure class="blog-figure">', page)
        self.assertIn('src="inline-photo.jpg"', page)
        self.assertIn('<figcaption>Notes on a study desk.</figcaption>', page)
        self.assertIn('<meta property="og:image" content="{{SITE_BASE}}/blog/new-study-guide/hero-photo.jpg">', page)
        self.assertIn('<meta property="og:image:width" content="1600">', page)
        self.assertIn('<meta property="og:image:height" content="1000">', page)
        data = json.loads(re.findall(r'<script type="application/ld\+json">(.*?)</script>', page, re.S)[0])
        posting = [n for n in data['@graph'] if n['@type'] == 'BlogPosting'][0]
        self.assertEqual(posting['image']['url'], '{{SITE_BASE}}/blog/new-study-guide/hero-photo.jpg')
        self.assertEqual((posting['image']['width'], posting['image']['height']), (1600, 1000))
        # Inline figure sits inside the prose before a later H2 heading.
        prose_start = page.index('class="blog-prose"')
        inline_pos = page.index('class="blog-figure"')
        h2_positions = [m.start() for m in re.finditer('</h2>', page) if m.start() > inline_pos]
        self.assertGreater(inline_pos, prose_start)
        self.assertTrue(h2_positions)
        # Blog index cards use the hero photo rather than the generated SVG cover.
        index = blog_site.render_blog_index([post])
        self.assertIn('src="new-study-guide/hero-photo.jpg"', index)
        self.assertNotIn('src="new-study-guide/cover.svg"', index)
        summary = blog_site.post_summary(post)
        self.assertEqual(summary['hero_image']['file'], 'hero-photo.jpg')
        self.assertEqual(summary['inline_image']['license'], 'Public domain')
        # Invalid image metadata fails validation.
        bad_cases = [
            {'file': '../secret.jpg', 'alt': 'x', 'source_url': 'https://images.example.org/x'},
            {'file': 'hero.jpg', 'alt': 'x', 'source_url': 'javascript:alert(1)'},
            {'file': 'hero.jpg', 'alt': 'x', 'content_hash': 'short'},
            {'file': 'hero.jpg', 'alt': 'x', 'width': -1},
            {'file': 'hero.svg', 'alt': 'x'},
        ]
        for bad in bad_cases:
            with self.subTest(bad=bad):
                with self.assertRaises(blog_site.PostValidationError):
                    fake_post(hero_image=bad)

    def test_anchor_slug_and_date_helpers(self):
        self.assertEqual(blog_site.slugify('  How to Learn: Faster & Better!  '), 'how-to-learn-faster-better')
        self.assertEqual(blog_site.slugify('!!!'), 'post')
        self.assertEqual(blog_site.format_date('2026-12-26T09:00:00+05:30'), '26 December 2026')
        self.assertEqual(blog_site._rfc822('2026-12-26T09:00:00+05:30'), 'Sat, 26 Dec 2026 09:00:00 +0530')
        self.assertEqual(blog_site.category_for('missing')['slug'], 'learning-science')


class BlogTimeTests(unittest.TestCase):
    def test_resolve_slot_edges(self):
        tz = 'Asia/Kolkata'
        # Before 06:00 local -> yesterday evening.
        s = blog_agent.resolve_slot('2026-12-26T05:00:00+05:30', tz)
        self.assertEqual((s['slot'], s['date'], s['key']), ('evening', '2026-12-25', '2026-12-25:evening'))
        # At and after 06:00 -> today morning.
        s = blog_agent.resolve_slot('2026-12-26T06:00:00+05:30', tz)
        self.assertEqual((s['slot'], s['key']), ('morning', '2026-12-26:morning'))
        s = blog_agent.resolve_slot('2026-12-26T12:00:00+05:30', tz)
        self.assertEqual(s['key'], '2026-12-26:morning')
        # At and after 18:00 -> today evening.
        s = blog_agent.resolve_slot('2026-12-26T18:00:00+05:30', tz)
        self.assertEqual((s['slot'], s['key']), ('evening', '2026-12-26:evening'))
        s = blog_agent.resolve_slot('2026-12-26T23:30:00+05:30', tz)
        self.assertEqual(s['key'], '2026-12-26:evening')
        # Explicit slot before its due time stays on the most recent occurrence.
        s = blog_agent.resolve_slot('2026-12-26T05:00:00+05:30', tz, 'morning')
        self.assertEqual(s['key'], '2026-12-25:morning')
        s = blog_agent.resolve_slot('2026-12-26T12:00:00+05:30', tz, 'evening')
        self.assertEqual(s['key'], '2026-12-25:evening')
        s = blog_agent.resolve_slot('2026-12-26T19:00:00+05:30', tz, 'evening')
        self.assertEqual(s['key'], '2026-12-26:evening')
        with self.assertRaises(ValueError):
            blog_agent.resolve_slot('2026-12-26T19:00:00+05:30', tz, 'noon')
        # UTC instant equivalent to 09:00 IST is 03:30 UTC on the same date.
        s = blog_agent.resolve_slot('2026-12-26T03:30:00+00:00', tz)
        self.assertEqual(s['key'], '2026-12-26:morning')

    def test_due_slots_returns_ordered_catch_up_list(self):
        slots = blog_agent.due_slots('2026-12-26T12:00:00+05:30')
        self.assertEqual([s['slot'] for s in slots], ['morning'])
        slots = blog_agent.due_slots('2026-12-26T19:00:00+05:30')
        self.assertEqual([s['slot'] for s in slots], ['morning', 'evening'])
        slots = blog_agent.due_slots('2026-12-26T05:00:00+05:30')
        self.assertEqual([(s['slot'], s['date']) for s in slots], [('evening', '2026-12-25')])


class BlogResearchTests(unittest.TestCase):
    def test_collect_research_filters_domains_and_dedupes(self):
        hits = [
            {'title': 'Learning study retrieval evidence', 'url': 'https://good.edu/recall', 'snippet': 'test memory', 'score': 2.0},
            {'title': 'Same page duplicate', 'url': 'https://www.good.edu/recall/', 'snippet': 'duplicate', 'score': 1.0},
            {'title': 'YouTube video about study', 'url': 'https://youtube.com/watch?v=1', 'snippet': 'video', 'score': 5.0},
            {'title': 'Facebook post study', 'url': 'https://facebook.com/x', 'snippet': 'social', 'score': 5.0},
            {'title': 'Second study memory article', 'url': 'https://notes.edu/space', 'snippet': 'spacing memory', 'score': 1.5},
        ]
        with mock.patch.object(blog_agent.web_research, 'search_web', return_value=(hits, 'test', ['q'])):
            with mock.patch.object(blog_agent.web_research, 'research', return_value={
                'ok': True, 'sources': [{'title': 'Read page', 'url': 'https://good.edu/recall',
                                         'site': 'good.edu', 'published': '2026', 'fetched': True}],
                'context': 'Evidence text about retrieval practice.', 'pages_read': 1,
            }):
                res = blog_agent.collect_research(['active recall study'], max_pages=2)
        self.assertTrue(res['ok'])
        urls = [s['url'] for s in res['signals']]
        self.assertEqual(urls, ['https://good.edu/recall', 'https://notes.edu/space'])
        self.assertEqual(res['sources'][0]['url'], 'https://good.edu/recall')
        self.assertEqual(res['sources'][0]['publisher'], 'good.edu')
        self.assertIn('retrieval practice', res['context'])
        # The direct-fetch call passes no search query, so untrusted search results cannot enter the brief.
        self.assertTrue(blog_agent._is_trusted_source('https://pubmed.ncbi.nlm.nih.gov/16507066/'))
        self.assertTrue(blog_agent._is_trusted_source('https://en.wikipedia.org/wiki/Forgetting_curve'))
        self.assertTrue(blog_agent._is_trusted_source('https://zivo.fyi/site/how-it-works/'))
        self.assertFalse(blog_agent._is_trusted_source('https://studyharderai.com/post'))
        self.assertFalse(blog_agent._is_trusted_source('https://aiverse.live/prompts'))
        self.assertFalse(blog_agent._is_trusted_source('https://learningharness.org/ai-tutor'))
        self.assertFalse(blog_agent._is_trusted_source('https://learnsimple.org/topic/example'))
        for trusted in ('https://www.edsurge.com/news/story', 'https://www.insidehighered.com/news/story',
                        'https://www.edweek.org/teaching-learning/story', 'https://hechingerreport.org/story',
                        'https://www.educationendowmentfoundation.org.uk/projects', 'https://eric.ed.gov/?id=1',
                        'https://www.unesco.org/en/education', 'https://arxiv.org/abs/1234.5678'):
            self.assertTrue(blog_agent._is_trusted_source(trusted), trusted)

    def test_collect_research_without_trusted_sources_returns_empty_brief(self):
        hits = [
            {'title': 'Study faster with our AI app', 'url': 'https://studyharderai.com/blog/post', 'snippet': 'study memory'},
            {'title': 'Best prompts for students', 'url': 'https://aiverse.live/gemini-prompts-for-students/', 'snippet': 'exam prep'},
        ]
        with mock.patch.object(blog_agent.web_research, 'search_web', return_value=(hits, 'test', ['q'])):
            with mock.patch.object(blog_agent.web_research, 'research') as research_mock:
                res = blog_agent.collect_research(['memory study prompts'])
        self.assertTrue(res['ok'])
        self.assertEqual(res['signals'], [])
        self.assertEqual(res['sources'], [])
        self.assertEqual(res['context'], '')
        self.assertEqual(res['notice'], 'no-approved-sources')
        research_mock.assert_not_called()
        prompt = blog_agent.build_article_prompt(
            {'topic': 'A study guide', 'angle': 'A useful study angle.', 'why_now': '', 'category': 'study-systems',
             'keywords': ['study'], 'queries': [], 'source_urls': []},
            res, [], [], '2026-12-26')
        self.assertIn('No approved source pages were found', prompt)
        self.assertIn('return [] when the approved source list is empty', prompt)

    def test_collect_research_falls_back_to_snippets_when_pages_fail(self):
        hits = [{'title': 'Memory and study notes', 'url': 'https://good.edu/a', 'snippet': 'A useful snippet.'}]
        with mock.patch.object(blog_agent.web_research, 'search_web', return_value=(hits, 'test', ['q'])):
            with mock.patch.object(blog_agent.web_research, 'research', return_value={'ok': False, 'sources': [], 'context': ''}):
                res = blog_agent.collect_research(['memory study'])
        self.assertTrue(res['ok'])
        self.assertIn('Search results only', res['context'])
        self.assertIn('A useful snippet', res['context'])
        self.assertEqual(res['sources'][0]['url'], 'https://good.edu/a')

    def test_collect_research_raises_when_no_signals(self):
        with mock.patch.object(blog_agent.web_research, 'search_web', return_value=([], 'test', [])):
            with self.assertRaises(blog_agent.ResearchUnavailable):
                blog_agent.collect_research(['no results topic'])
        with mock.patch.object(blog_agent.web_research, 'search_web', return_value=(
                [{'title': 'Study video', 'url': 'https://youtube.com/watch?v=x', 'snippet': 'study'}], 'test', [])):
            with self.assertRaises(blog_agent.ResearchUnavailable):
                blog_agent.collect_research(['study'])

    def test_backlog_is_unique_and_skips_used_ideas(self):
        slugs = [i['slug'] for i in blog_agent.EDITORIAL_BACKLOG]
        self.assertEqual(len(slugs), len(set(slugs)))
        self.assertGreaterEqual(len(slugs), 100)
        posts = blog_site.load_posts(POSTS)
        unused = blog_agent.unused_backlog(posts)
        used = {i['slug'] for i in blog_agent.EDITORIAL_BACKLOG} - {i['slug'] for i in unused}
        self.assertEqual(len(posts), len(used))
        backlog_slugs = {i['slug'] for i in blog_agent.EDITORIAL_BACKLOG}
        for post in posts:
            idea_slug = (post.get('agent') or {}).get('idea') or ''
            manual_label = idea_slug.startswith('topic:') or idea_slug == 'open-discovery'
            self.assertTrue(manual_label or post['slug'] in backlog_slugs or idea_slug in backlog_slugs,
                            (post['slug'], idea_slug))
        idea = blog_agent.next_backlog_idea(posts)
        self.assertIsNotNone(idea)
        self.assertNotIn(idea['slug'], {p['slug'] for p in posts})

    def test_research_queries_dedupe_and_planner_prompt_contains_context(self):
        self.assertEqual(blog_agent._search_queries(['a', ' a ', 'b', 'c', 'd'], 3), ['a', 'b', 'c'])
        idea = blog_agent.EDITORIAL_BACKLOG[0]
        research = fake_research()
        plan_prompt = blog_agent.build_plan_prompt(idea, research, ['Existing Post Title'], [idea], '2026-12-26')
        self.assertIn('Evidence on retrieval practice', plan_prompt)
        self.assertIn('Existing Post Title', plan_prompt)
        self.assertIn('how to learn faster', plan_prompt.lower())
        self.assertIn('source_urls', plan_prompt)
        plan = {'topic': 'Active recall basics', 'angle': 'Why recall beats rereading.',
                'why_now': 'Learners are revising.', 'category': 'learning-science',
                'keywords': ['active recall'], 'queries': [], 'source_urls': []}
        article_prompt = blog_agent.build_article_prompt(plan, research, ['Existing Post Title'], ['existing-post'], '2026-12-26')
        self.assertIn('https://example.edu/study-guide', article_prompt)
        self.assertIn('APPROVED SOURCES', article_prompt)
        self.assertIn('1100 to 1600 words', article_prompt)
        self.assertIn('Blocks', article_prompt.replace('blocks', 'Blocks'))
        self.assertIn('existing-post', article_prompt)


class BlogPipelineTests(unittest.TestCase):
    def test_mock_pipeline_creates_renders_skips_and_forces(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            content = tmp / 'content'
            site = temp_site(tmp)
            result = blog_agent.run_blog_agent(now='2026-12-26T09:00:00+05:30', mock=True, publish=True,
                                               content_dir=content, site_dir=site)
            self.assertEqual(result['status'], 'created')
            self.assertEqual(result['slug'], 'how-to-learn-faster')
            self.assertEqual(result['slot_key'], '2026-12-26:morning')
            self.assertTrue(result['published'])
            self.assertTrue((content / 'posts' / 'how-to-learn-faster.json').is_file())
            self.assertTrue((site / 'blog' / 'how-to-learn-faster' / 'index.html').is_file())
            post = json.loads((content / 'posts' / 'how-to-learn-faster.json').read_text(encoding='utf-8'))
            self.assertTrue(post['agent']['generated'])
            self.assertEqual(post['agent']['slot_key'], '2026-12-26:morning')
            state = blog_agent.load_state(content)
            self.assertEqual(state['slots']['2026-12-26:morning']['status'], 'success')
            self.assertEqual(state['runs'][-1]['status'], 'success')
            # Same slot is skipped, and stays skipped even if the post file is removed (tombstone).
            second = blog_agent.run_blog_agent(now='2026-12-26T10:00:00+05:30', mock=True, publish=True,
                                               content_dir=content, site_dir=site)
            self.assertEqual(second['status'], 'skipped')
            self.assertEqual(second['slug'], 'how-to-learn-faster')
            (content / 'posts' / 'how-to-learn-faster.json').unlink()
            third = blog_agent.run_blog_agent(now='2026-12-26T10:05:00+05:30', mock=True, publish=True,
                                              content_dir=content, site_dir=site)
            self.assertEqual(third['status'], 'skipped')
            # Restore the post (the tombstone above checked the deleted-post case), then force creates
            # the next backlog idea at the same slot.
            blog_site.save_post_json(post, content / 'posts')
            forced = blog_agent.run_blog_agent(now='2026-12-26T10:10:00+05:30', mock=True, publish=True,
                                               force=True, content_dir=content, site_dir=site)
            self.assertEqual(forced['status'], 'created')
            self.assertEqual(forced['slug'], 'active-recall-vs-rereading')
            self.assertEqual(forced['slot_key'], '2026-12-26:morning')
            # Evening slot uses its own key.
            evening = blog_agent.run_blog_agent(now='2026-12-26T19:00:00+05:30', mock=True, publish=True,
                                                content_dir=content, site_dir=site)
            self.assertEqual(evening['slot_key'], '2026-12-26:evening')
            self.assertEqual(evening['slug'], 'spaced-repetition-schedule')
            # A batch creates fresh posts under distinct batch keys without needing force.
            batch = blog_agent.run_blog_agent(now='2026-12-26T20:00:00+05:30', mock=True, publish=True,
                                              count=2, content_dir=content, site_dir=site)
            self.assertEqual(batch['status'], 'created')
            self.assertEqual(batch['count'], 2)
            self.assertEqual(len({p['slug'] for p in batch['posts']}), 2)
            self.assertEqual(len({p['slot_key'] for p in batch['posts']}), 2)
            self.assertTrue(all(':batch:' in p['slot_key'] for p in batch['posts']))
            self.assertEqual(len(blog_agent._existing_posts(content)), 5)

    def test_fake_llm_pipeline_uses_research_sources_and_retries_bad_reply(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            content = tmp / 'content'
            site = temp_site(tmp)
            calls = []
            article = fake_article(slug='retrieval-guide', title='Retrieval Guide for Busy Learners')

            def llm(prompt: str) -> str:
                calls.append(prompt)
                if 'Plan ONE new Zivo Blog guide' in prompt:
                    return json.dumps({
                        'topic': 'Retrieval practice for busy learners',
                        'angle': 'A short daily recall routine.',
                        'why_now': 'Exam season.',
                        'category': 'learning-science',
                        'keywords': ['retrieval practice', 'study'],
                        'queries': ['retrieval practice daily routine'],
                        'source_urls': ['https://example.edu/study-guide'],
                    })
                # First article reply is broken JSON; the repair retry returns a valid one.
                if sum(1 for c in calls if 'Write the complete Zivo Blog guide now' in c) == 1:
                    return '```json\n{"title": "broken", bad json\n```'
                return json.dumps(article)

            researched = []
            def research_fn(queries):
                researched.append(list(queries))
                return fake_research(' '.join(queries))

            result = blog_agent.run_blog_agent(now='2026-12-26T09:30:00+05:30', publish=True,
                                               content_dir=content, site_dir=site, llm=llm,
                                               research_fn=research_fn)
            self.assertEqual(result['status'], 'created')
            self.assertEqual(result['slug'], 'retrieval-guide')
            self.assertEqual(result['sources'], 1)
            self.assertEqual(result['mode'], 'pi')
            self.assertEqual(researched[0], ['how to learn faster evidence based study techniques',
                                             'best study methods active recall spaced repetition'])
            post = json.loads((content / 'posts' / 'retrieval-guide.json').read_text(encoding='utf-8'))
            self.assertEqual(post['sources'][0]['url'], 'https://example.edu/study-guide')
            self.assertTrue(post['agent']['generated'])
            self.assertEqual(post['agent']['idea'], 'how-to-learn-faster')
            self.assertIn('RESEARCH BRIEF', ''.join(c for c in calls if 'Write the complete' in c))
            self.assertIn('https://example.edu/study-guide', ''.join(c for c in calls if 'Write the complete' in c))
            # Repair retry includes validation feedback about the broken JSON.
            write_calls = [c for c in calls if 'Write the complete Zivo Blog guide now' in c]
            self.assertGreaterEqual(len(write_calls), 2)
            self.assertIn('failed validation', write_calls[1])
            # The approved follow-up query triggered a second research call.
            self.assertGreaterEqual(len(researched), 2)
            # Next morning planner sees the new title in its existing list.
            calls.clear()
            def second_llm(prompt: str) -> str:
                calls.append(prompt)
                if 'Plan ONE new Zivo Blog guide' in prompt:
                    self.assertIn('Retrieval Guide for Busy Learners', prompt)
                    return json.dumps({'topic': 'Second guide topic here', 'angle': 'Another specific study angle.',
                                       'why_now': 'Always useful.', 'category': 'study-systems',
                                       'keywords': ['study'], 'queries': [],
                                       'source_urls': ['https://example.edu/study-guide']})
                return json.dumps(fake_article(slug='second-llm-guide', title='Second LLM Guide for Learners'))
            # First, slot should be skipped because it succeeded earlier without force.
            skipped = blog_agent.run_blog_agent(now='2026-12-26T09:45:00+05:30', publish=True,
                                                content_dir=content, site_dir=site, llm=second_llm,
                                                research_fn=lambda qs: fake_research(' '.join(qs)))
            self.assertEqual(skipped['status'], 'skipped')
            self.assertEqual(calls, [])
            # Force runs the planner and includes the existing title.
            created2 = blog_agent.run_blog_agent(now='2026-12-26T09:50:00+05:30', force=True, publish=True,
                                                 content_dir=content, site_dir=site, llm=second_llm,
                                                 research_fn=lambda qs: fake_research(' '.join(qs)))
            self.assertEqual(created2['slug'], 'second-llm-guide')
            self.assertTrue(any('Retrieval Guide for Busy Learners' in c for c in calls))

    def test_unapproved_source_triggers_repair_or_fails(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            content = tmp / 'content'
            site = temp_site(tmp)
            bad_article = fake_article(slug='bad-source', source_urls=['https://evil.example/made-up'])

            def llm(prompt: str) -> str:
                if 'Plan ONE' in prompt:
                    return json.dumps({'topic': 'A topic grounded in sources', 'angle': 'A specific study angle.',
                                       'why_now': 'Useful now.', 'category': 'learning-science',
                                       'keywords': ['study'], 'queries': [], 'source_urls': []})
                return json.dumps(bad_article)

            with self.assertRaises(blog_agent.AgentError) as ctx:
                blog_agent.run_blog_agent(now='2026-12-26T09:30:00+05:30', publish=True,
                                          content_dir=content, site_dir=site, llm=llm,
                                          research_fn=lambda qs: fake_research(' '.join(qs)))
            self.assertIn('approved research source list', str(ctx.exception))
            self.assertFalse((content / 'posts' / 'bad-source.json').exists())
            state = blog_agent.load_state(content)
            self.assertEqual(state['slots']['2026-12-26:morning']['status'], 'failed')
            self.assertEqual(state['runs'][-1]['status'], 'failed')
            self.assertIn('approved research source list', state['runs'][-1]['error'])

    def test_planner_failure_and_research_failure_log_failed_run(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            content = tmp / 'content'
            site = temp_site(tmp)
            with self.assertRaises(blog_agent.AgentError):
                blog_agent.run_blog_agent(
                    now='2026-12-26T09:00:00+05:30', publish=True, content_dir=content, site_dir=site,
                    llm=lambda prompt: 'not json', research_fn=lambda qs: fake_research(' '.join(qs)),
                )
            state = blog_agent.load_state(content)
            self.assertEqual(state['runs'][-1]['status'], 'failed')
            # A failed slot is retried by a later call (not permanently skipped).
            retry = blog_agent.run_blog_agent(now='2026-12-26T10:00:00+05:30', mock=True, publish=True,
                                              content_dir=content, site_dir=site)
            self.assertEqual(retry['status'], 'created')
            self.assertEqual(retry['slug'], 'how-to-learn-faster')
            # Now succeeds; a later call with failing research is skipped before research.
            called = []
            def failing_research(queries):
                called.append(queries)
                raise blog_agent.ResearchUnavailable('offline')
            skipped = blog_agent.run_blog_agent(now='2026-12-26T10:15:00+05:30', publish=True,
                                                content_dir=content, site_dir=site, research_fn=failing_research)
            self.assertEqual(skipped['status'], 'skipped')
            self.assertEqual(called, [])

    def test_draft_mode_and_publish_draft(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            content = tmp / 'content'
            site = temp_site(tmp)
            result = blog_agent.run_blog_agent(now='2026-12-26T09:00:00+05:30', mock=True, publish=False,
                                               content_dir=content, site_dir=site)
            self.assertEqual(result['status'], 'created')
            self.assertFalse(result['published'])
            draft_path = content / 'drafts' / 'how-to-learn-faster.json'
            self.assertTrue(draft_path.is_file())
            self.assertFalse((content / 'posts' / 'how-to-learn-faster.json').exists())
            self.assertFalse((site / 'blog' / 'how-to-learn-faster').exists())
            published = blog_agent.publish_draft('how-to-learn-faster', content, site)
            self.assertEqual(published['slug'], 'how-to-learn-faster')
            self.assertFalse(draft_path.exists())
            self.assertTrue((content / 'posts' / 'how-to-learn-faster.json').is_file())
            self.assertTrue((site / 'blog' / 'how-to-learn-faster' / 'index.html').is_file())
            with self.assertRaises(blog_agent.AgentError):
                blog_agent.publish_draft('missing-draft', content, site)

    def test_run_article_conversion_builds_agent_metadata_and_sources(self):
        article = fake_article(slug='meta-test', source_urls=['https://example.edu/study-guide'])
        plan = {'topic': 'Meta test', 'angle': 'Angle for meta.', 'why_now': '', 'category': 'study-systems',
                'keywords': ['study'], 'queries': [], 'source_urls': []}
        idea = {'slug': 'meta-idea', 'title': 'Meta test', 'category': 'study-systems', 'angle': 'Angle.',
                'queries': [], 'keywords': []}
        now_local = blog_agent._now_local('2026-12-26T09:00:00+05:30')
        post = blog_agent.article_to_post(article, plan=plan, idea=idea, research=fake_research(),
                                          now_local=now_local, slot_key='2026-12-26:morning',
                                          existing_slugs=['meta-test'], model='test-model')
        self.assertEqual(post['slug'], 'meta-test-2')
        self.assertEqual(post['agent']['slot_key'], '2026-12-26:morning')
        self.assertEqual(post['agent']['model'], 'test-model')
        self.assertEqual(post['agent']['idea'], 'meta-idea')
        self.assertEqual(post['sources'][0]['url'], 'https://example.edu/study-guide')
        self.assertEqual(post['published_at'], '2026-12-26T09:00:00+05:30')

    def test_cli_list_backlog_and_render_only(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            content = tmp / 'content'
            site = temp_site(tmp)
            proc = subprocess.run([sys.executable, str(ROOT / 'blog_agent.py'), '--list-backlog',
                                   '--content-dir', str(content)],
                                  capture_output=True, text=True, timeout=30)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn('backlog ideas', proc.stdout)
            blog_site.save_post_json(fake_post(), content / 'posts')
            proc = subprocess.run([sys.executable, str(ROOT / 'blog_agent.py'), '--render-only',
                                   '--content-dir', str(content), '--site-dir', str(site)],
                                  capture_output=True, text=True, timeout=30)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn('"posts": 1', proc.stdout)
            self.assertTrue((site / 'blog' / 'new-study-guide' / 'index.html').is_file())


    def test_topic_override_and_open_discovery_use_manual_slots(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            content = tmp / 'content'
            site = temp_site(tmp)
            calls = []
            research_calls = []

            def llm(prompt: str) -> str:
                calls.append(prompt)
                if 'Plan ONE new Zivo Blog guide' in prompt:
                    cat = 'edtech' if ('ai tutor' in prompt.lower() or 'education technology' in prompt.lower()) else 'study-systems'
                    return json.dumps({'topic': 'What Is an AI Tutor for Students and Teachers',
                                       'angle': 'A plain guide to AI tutoring.', 'why_now': 'Useful now.',
                                       'category': cat, 'keywords': ['ai tutor'], 'queries': [],
                                       'source_urls': ['https://example.edu/study-guide']})
                return json.dumps(fake_article(slug='what-is-ai-tutor-guide',
                                               title='What Is an AI Tutor for Students and Teachers',
                                               category='edtech'))

            def research_fn(queries):
                research_calls.append(list(queries))
                return fake_research(' '.join(queries))

            topic = 'What Is an AI Tutor? A Plain-Language Guide for Students and Teachers'
            topic_result = blog_agent.run_blog_agent(
                now='2026-12-26T09:00:00+05:30', topic=topic, publish=True, content_dir=content, site_dir=site,
                llm=llm, research_fn=research_fn)
            self.assertEqual(topic_result['status'], 'created')
            self.assertTrue(topic_result['manual'])
            self.assertIn(':topic:', topic_result['slot_key'])
            self.assertEqual(topic_result['category'], 'edtech')
            self.assertEqual(topic_result['slug'], 'what-is-ai-tutor-guide')
            self.assertEqual(research_calls[0][0], topic)
            self.assertTrue(any(topic in c for c in calls if 'Plan ONE' in c))
            post = json.loads((content / 'posts' / 'what-is-ai-tutor-guide.json').read_text(encoding='utf-8'))
            self.assertTrue(post['agent']['idea'].startswith('topic:'))
            self.assertEqual(post['category'], 'edtech')
            # The manual topic key must not block the normal scheduled slot for the same day.
            scheduled = blog_agent.run_blog_agent(now='2026-12-26T09:05:00+05:30', mock=True, publish=True,
                                                  content_dir=content, site_dir=site)
            self.assertEqual(scheduled['status'], 'created')
            self.assertFalse(scheduled['manual'])
            self.assertEqual(scheduled['slot_key'], '2026-12-26:morning')
            self.assertEqual(scheduled['slug'], 'how-to-learn-faster')

        with tempfile.TemporaryDirectory() as td2:
            tmp2 = Path(td2)
            content2 = tmp2 / 'content'
            site2 = temp_site(tmp2)
            open_calls = []
            open_research = []

            def open_llm(prompt: str) -> str:
                open_calls.append(prompt)
                if 'Plan ONE new Zivo Blog guide' in prompt:
                    self.assertIn('education technology', prompt.lower())
                    return json.dumps({'topic': 'How Edtech Tools Support Retrieval Practice',
                                       'angle': 'A practical edtech evidence guide.', 'why_now': 'Timely.',
                                       'category': 'edtech', 'keywords': ['edtech', 'retrieval practice'],
                                       'queries': [], 'source_urls': ['https://example.edu/study-guide']})
                return json.dumps(fake_article(slug='how-edtech-tools-support-retrieval-practice',
                                               title='How Edtech Tools Support Retrieval Practice',
                                               category='edtech'))

            def open_research_fn(queries):
                open_research.append(list(queries))
                return fake_research(' '.join(queries))

            opened = blog_agent.run_blog_agent(
                now='2026-12-26T09:00:00+05:30', open_discovery=True, publish=True, content_dir=content2,
                site_dir=site2, llm=open_llm, research_fn=open_research_fn)
            self.assertEqual(opened['status'], 'created')
            self.assertTrue(opened['manual'])
            self.assertEqual(opened['idea'], 'open-discovery')
            self.assertIn(':open:', opened['slot_key'])
            self.assertEqual(opened['category'], 'edtech')
            self.assertEqual(open_research[0], blog_agent.OPEN_DISCOVERY_QUERIES[:4])
            opened_post = json.loads((content2 / 'posts' / 'how-edtech-tools-support-retrieval-practice.json').read_text(encoding='utf-8'))
            self.assertEqual(opened_post['agent']['idea'], 'open-discovery')
            self.assertEqual(opened_post['category'], 'edtech')

    def test_guess_topic_category_helpers_and_edtech_backlog(self):
        self.assertEqual(blog_agent.guess_topic_category('How teachers use AI lesson planning'), 'edtech')
        self.assertEqual(blog_agent.guess_topic_category('Best revision plan for final exams'), 'exam-prep')
        self.assertEqual(blog_agent.guess_topic_category('ChatGPT prompts for difficult topics'), 'ai-learning')
        self.assertEqual(blog_agent.guess_topic_category('How to use the Zivo review queue'), 'zivo-guides')
        self.assertEqual(blog_agent.guess_topic_category('A plain guide to active recall'), 'learning-science')
        edtech = [i for i in blog_agent.EDITORIAL_BACKLOG if i['category'] == 'edtech']
        self.assertGreaterEqual(len(edtech), 20)
        self.assertIn('what-is-an-ai-tutor', {i['slug'] for i in edtech})

    def test_cli_topic_mock_draft(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            content = tmp / 'content'
            site = temp_site(tmp)
            proc = subprocess.run(
                [sys.executable, str(ROOT / 'blog_agent.py'), '--topic',
                 'How teachers can use AI lesson planning tools', '--mock', '--draft',
                 '--content-dir', str(content), '--site-dir', str(site)],
                capture_output=True, text=True, timeout=30)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            drafts = list((content / 'drafts').glob('*.json'))
            self.assertEqual(len(drafts), 1)
            draft = json.loads(drafts[0].read_text(encoding='utf-8'))
            self.assertEqual(draft['title'], 'How teachers can use AI lesson planning tools')
            self.assertEqual(draft['category'], 'edtech')
            self.assertTrue(draft['agent']['idea'].startswith('topic:'))


    def _fake_image_fetcher(self):
        calls = []
        used_hashes = set()

        def fetcher(**kwargs):
            calls.append(dict(kwargs))
            prefix = str(kwargs.get('prefix') or 'hero')
            data = b'\xff\xd8\xff\xe0' + (b'h' if prefix == 'hero' else b'i') * 2400
            digest = hashlib.sha256(data).hexdigest()
            if digest in (kwargs.get('used_hashes') or set()):
                return None
            return {
                'buffer': data, 'filename': '%s-free.jpg' % prefix, 'mime': 'image/jpeg',
                'alt': kwargs.get('alt') or '', 'caption': kwargs.get('caption') or '',
                'credit': 'Tester / Openverse', 'source_url': 'https://images.example.org/%s-free' % prefix,
                'license': 'CC0 1.0', 'content_hash': digest, 'provider': 'openverse',
                'width': 1600, 'height': 1000,
            }

        return fetcher, calls

    def test_pipeline_image_fetch_saves_files_and_renders(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            content = tmp / 'content'
            site = temp_site(tmp)
            fetcher, calls = self._fake_image_fetcher()

            def llm(prompt: str) -> str:
                if 'Plan ONE new Zivo Blog guide' in prompt:
                    return json.dumps({'topic': 'A photo guide for learners', 'angle': 'A useful study angle.',
                                       'why_now': 'Useful now.', 'category': 'study-systems', 'keywords': ['study'],
                                       'queries': [], 'source_urls': ['https://example.edu/study-guide']})
                return json.dumps(fake_article(
                    slug='photo-guide', title='Photo Guide for Learners',
                    hero_image_query='student writing notes at a desk',
                    inline_image_query='open book and notebook on a desk',
                    inline_image_caption='A desk with an open book and notebook.'))

            result = blog_agent.run_blog_agent(
                now='2026-12-26T09:00:00+05:30', publish=True, content_dir=content, site_dir=site,
                llm=llm, research_fn=lambda qs: fake_research(' '.join(qs)), image_fetcher=fetcher)
            self.assertEqual(result['images'], 2)
            self.assertEqual(result['image_warnings'], [])
            self.assertEqual([c['prefix'] for c in calls], ['hero', 'inline'])
            self.assertIn('student writing notes at a desk', calls[0]['queries'][0])
            self.assertIn('open book and notebook on a desk', calls[1]['queries'][0])
            post = json.loads((content / 'posts' / 'photo-guide.json').read_text(encoding='utf-8'))
            self.assertEqual(post['hero_image']['file'], 'hero-free.jpg')
            self.assertEqual(post['inline_image']['file'], 'inline-free.jpg')
            self.assertEqual(post['hero_image']['source_url'], 'https://images.example.org/hero-free')
            self.assertEqual(post['inline_image']['license'], 'CC0 1.0')
            self.assertTrue((site / 'blog' / 'photo-guide' / 'hero-free.jpg').is_file())
            self.assertTrue((site / 'blog' / 'photo-guide' / 'inline-free.jpg').is_file())
            self.assertTrue((site / 'blog' / 'photo-guide' / 'cover.svg').is_file())
            page = (site / 'blog' / 'photo-guide' / 'index.html').read_text(encoding='utf-8')
            self.assertIn('<figure class="blog-cover blog-cover-photo">', page)
            self.assertIn('src="hero-free.jpg"', page)
            self.assertIn('src="inline-free.jpg"', page)
            self.assertIn('class="blog-figure"', page)
            self.assertIn('<figcaption>A desk with an open book and notebook.</figcaption>', page)
            index = (site / 'blog' / 'index.html').read_text(encoding='utf-8')
            self.assertIn('src="photo-guide/hero-free.jpg"', index)
            manifest = json.loads((site / 'blog' / 'posts.json').read_text(encoding='utf-8'))
            self.assertEqual(manifest['posts'][0]['hero_image']['file'], 'hero-free.jpg')

    def test_image_fetch_fallback_env_disable_and_backfill(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            content = tmp / 'content'
            site = temp_site(tmp)
            fetcher, calls = self._fake_image_fetcher()

            def llm(prompt: str) -> str:
                if 'Plan ONE new Zivo Blog guide' in prompt:
                    return json.dumps({'topic': 'Fallback image guide', 'angle': 'Useful study angle here.',
                                       'why_now': 'Useful now.', 'category': 'study-systems', 'keywords': ['study'],
                                       'queries': [], 'source_urls': ['https://example.edu/study-guide']})
                return json.dumps(fake_article(slug='fallback-guide', title='Fallback Image Guide for Learners'))

            def none_fetcher(**kwargs):
                return None

            result = blog_agent.run_blog_agent(
                now='2026-12-26T09:00:00+05:30', publish=True, content_dir=content, site_dir=site,
                llm=llm, research_fn=lambda qs: fake_research(' '.join(qs)), image_fetcher=none_fetcher)
            self.assertEqual(result['images'], 0)
            page = (site / 'blog' / 'fallback-guide' / 'index.html').read_text(encoding='utf-8')
            self.assertIn('src="cover.svg"', page)
            self.assertIn('class="blog-cover"', page)
            self.assertNotIn('blog-cover-photo', page)
            # Disabled by env even when a fetcher is supplied.
            disabled = blog_agent.run_blog_agent(
                now='2026-12-26T19:00:00+05:30', publish=True, content_dir=content, site_dir=site,
                llm=llm, research_fn=lambda qs: fake_research(' '.join(qs)), image_fetcher=fetcher,
                env={'ZIVO_BLOG_IMAGES': '0'})
            self.assertEqual(disabled['images'], 0)
            self.assertEqual(calls, [])

        with tempfile.TemporaryDirectory() as td2:
            tmp2 = Path(td2)
            content2 = tmp2 / 'content'
            site2 = temp_site(tmp2)
            blog_site.save_post_json(fake_post(slug='backfill-guide', title='Backfill Image Guide for Learners'),
                                     content2 / 'posts')
            fetcher2, calls2 = self._fake_image_fetcher()
            summary = blog_agent.backfill_images(content_dir=content2, site_dir=site2, image_fetcher=fetcher2)
            self.assertEqual(summary['checked'], 1)
            self.assertEqual(summary['updated'], ['backfill-guide'])
            self.assertEqual(summary['warnings'], {})
            self.assertEqual([c['prefix'] for c in calls2], ['hero', 'inline'])
            saved = json.loads((content2 / 'posts' / 'backfill-guide.json').read_text(encoding='utf-8'))
            self.assertEqual(saved['hero_image']['file'], 'hero-free.jpg')
            self.assertTrue((site2 / 'blog' / 'backfill-guide' / 'hero-free.jpg').is_file())
            page = (site2 / 'blog' / 'backfill-guide' / 'index.html').read_text(encoding='utf-8')
            self.assertIn('src="hero-free.jpg"', page)
            # Nothing left to backfill after both images exist.
            again = blog_agent.backfill_images(content_dir=content2, site_dir=site2, image_fetcher=fetcher2)
            self.assertEqual(again['checked'], 0)
            self.assertEqual(again['updated'], [])

    def test_draft_images_move_on_publish(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            content = tmp / 'content'
            site = temp_site(tmp)
            fetcher, calls = self._fake_image_fetcher()

            def llm(prompt: str) -> str:
                if 'Plan ONE new Zivo Blog guide' in prompt:
                    return json.dumps({'topic': 'Draft image guide', 'angle': 'A useful study angle.',
                                       'why_now': 'Useful now.', 'category': 'study-systems', 'keywords': ['study'],
                                       'queries': [], 'source_urls': ['https://example.edu/study-guide']})
                return json.dumps(fake_article(slug='draft-photo-guide', title='Draft Photo Guide for Learners'))

            result = blog_agent.run_blog_agent(
                now='2026-12-26T09:00:00+05:30', publish=False, content_dir=content, site_dir=site,
                llm=llm, research_fn=lambda qs: fake_research(' '.join(qs)), image_fetcher=fetcher)
            self.assertEqual(result['images'], 2)
            self.assertTrue((content / 'drafts' / 'draft-photo-guide' / 'hero-free.jpg').is_file())
            self.assertTrue((content / 'drafts' / 'draft-photo-guide' / 'inline-free.jpg').is_file())
            self.assertFalse((site / 'blog' / 'draft-photo-guide').exists())
            published = blog_agent.publish_draft('draft-photo-guide', content, site)
            self.assertEqual(published['hero_image']['file'], 'hero-free.jpg')
            self.assertTrue((site / 'blog' / 'draft-photo-guide' / 'hero-free.jpg').is_file())
            self.assertTrue((site / 'blog' / 'draft-photo-guide' / 'inline-free.jpg').is_file())
            self.assertFalse((content / 'drafts' / 'draft-photo-guide').exists())
            page = (site / 'blog' / 'draft-photo-guide' / 'index.html').read_text(encoding='utf-8')
            self.assertIn('src="hero-free.jpg"', page)
            self.assertIn('src="inline-free.jpg"', page)

    def test_used_image_refs_reads_metadata(self):
        with tempfile.TemporaryDirectory() as td:
            content = Path(td) / 'content'
            post = fake_post(slug='refs-guide', title='Refs Guide for Learners',
                             hero_image={'file': 'hero.jpg', 'alt': 'alt', 'source_url': 'https://images.example.org/a',
                                         'content_hash': 'a' * 64})
            blog_site.save_post_json(post, content / 'posts')
            urls, hashes = blog_agent._used_image_refs(content)
            self.assertIn('https://images.example.org/a', urls)
            self.assertIn('a' * 64, hashes)


class BlogSeedContentTests(unittest.TestCase):
    def test_seed_library_is_valid_unique_and_complete(self):
        posts = blog_site.load_posts(POSTS)
        self.assertGreaterEqual(len(posts), 16)
        slugs = [p['slug'] for p in posts]
        titles = [p['title'] for p in posts]
        seo_titles = [p['seo_title'] for p in posts]
        seo_descs = [p['seo_description'] for p in posts]
        self.assertEqual(len(slugs), len(set(slugs)))
        self.assertEqual(len(titles), len(set(titles)))
        self.assertEqual(len(seo_titles), len(set(seo_titles)))
        self.assertEqual(len(seo_descs), len(set(seo_descs)))
        categories = {p['category'] for p in posts}
        self.assertEqual(categories, {c['slug'] for c in blog_site.CATEGORIES})
        banned = ('delve', 'tapestry', 'game-changer', 'game changer', 'in today\'s fast-paced',
                  'let\'s dive in', 'unlock your potential', 'as an ai', 'in this article, we will')
        for post in posts:
            body = json.dumps(post, ensure_ascii=False).lower()
            for phrase in banned:
                self.assertNotIn(phrase, body, (post['slug'], phrase))
            text = ' '.join(filter(None, [
                post['title'], post['excerpt'], post['quick_answer'],
                ' '.join(post['key_takeaways']),
                json.dumps(post['blocks'], ensure_ascii=False),
                json.dumps(post['sources'], ensure_ascii=False),
            ]))
            for code in (0x2012, 0x2013, 0x2014, 0x2015):
                self.assertNotIn(chr(code), text, post['slug'])
            self.assertGreaterEqual(post['word_count'], 1000, post['slug'])
            self.assertGreaterEqual(len(post['blocks']), 10)
            self.assertTrue(any(b['type'] == 'faq' for b in post['blocks']), post['slug'])
            generated = bool((post.get('agent') or {}).get('generated'))
            if not generated:
                self.assertTrue(post['sources'], post['slug'])
            for src in post['sources']:
                self.assertTrue(src['url'].startswith('https://'), (post['slug'], src['url']))
                self.assertTrue(blog_agent._is_trusted_source(src['url']), (post['slug'], src['url']))

    def test_rendered_site_matches_content_manifest_and_links_resolve(self):
        posts = blog_site.load_posts(POSTS)
        manifest = json.loads((SITE / 'blog' / 'posts.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['count'], len(posts))
        self.assertEqual([p['slug'] for p in manifest['posts']], [p['slug'] for p in posts])
        for post in posts:
            post_dir = SITE / 'blog' / post['slug']
            self.assertTrue((post_dir / 'index.html').is_file(), post['slug'])
            self.assertTrue((post_dir / 'cover.svg').is_file(), post['slug'])
            page = (post_dir / 'index.html').read_text(encoding='utf-8')
            self.assertIn('<link rel="canonical" href="{{SITE_BASE}}/blog/%s/">' % post['slug'], page)
            self.assertIn('class="answer blog-answer"', page)
            self.assertIn('class="blog-prose"', page)
            self.assertEqual(page.count('<h1'), 1, post['slug'])
            self.assertEqual(page.count('class="blog-faq"'), 1, post['slug'])
            h2_texts = [re.sub(r'<[^>]+>', '', t).strip() for t in re.findall(r'<h2\b[^>]*>(.*?)</h2>', page, re.S)]
            self.assertEqual(len(h2_texts), len(set(h2_texts)), post['slug'])
            ids = re.findall(r'\bid="([^"]+)"', page)
            self.assertEqual(len(ids), len(set(ids)), post['slug'])
            # All relative href/src references in each article exist in site/.
            for ref in re.findall(r'(?:href|src)="([^"]+)"', page):
                if ref.startswith(('http://', 'https://', '#', 'mailto:', '{{')):
                    continue
                clean = ref.split('#', 1)[0].split('?', 1)[0]
                if not clean:
                    continue
                target = (post_dir / clean).resolve()
                if clean.endswith('/'):
                    ok = target.is_dir() and (target / 'index.html').is_file()
                else:
                    ok = target.is_file()
                self.assertTrue(ok, (post['slug'], ref))
        index = (SITE / 'blog' / 'index.html').read_text(encoding='utf-8')
        for post in posts:
            self.assertIn('href="%s/"' % post['slug'], index)
            hero = post.get('hero_image') if isinstance(post.get('hero_image'), dict) else None
            expected_card_img = hero['file'] if hero and hero.get('file') else 'cover.svg'
            self.assertIn('src="%s/%s"' % (post['slug'], expected_card_img), index)
            if hero and hero.get('file'):
                self.assertTrue((SITE / 'blog' / post['slug'] / hero['file']).is_file(), (post['slug'], hero['file']))
        # internal links from the index resolve too
        for ref in re.findall(r'(?:href|src)="([^"]+)"', index):
            if ref.startswith(('http://', 'https://', '#', 'mailto:', '{{')):
                continue
            clean = ref.split('#', 1)[0].split('?', 1)[0]
            if not clean:
                continue
            target = (SITE / 'blog' / clean).resolve()
            ok = (target.is_dir() and (target / 'index.html').is_file()) if clean.endswith('/') else target.is_file()
            self.assertTrue(ok, ref)
        for cat in manifest['categories']:
            if not cat.get('post_count'):
                continue
            cat_dir = SITE / 'blog' / 'category' / cat['slug']
            self.assertTrue((cat_dir / 'index.html').is_file(), cat['slug'])
            page = (cat_dir / 'index.html').read_text(encoding='utf-8')
            self.assertIn('<link rel="canonical" href="{{SITE_BASE}}/blog/category/%s/">' % cat['slug'], page)
            self.assertIn('<meta name="description" content="', page)
            cat_desc = re.search(r'<meta name="description" content="([^"]*)"', page).group(1)
            self.assertTrue(60 <= len(cat_desc) <= 170, (cat['slug'], len(cat_desc)))
            self.assertNotIn('Guides Guides', page)
            self.assertEqual(page.count('<h1'), 1, cat['slug'])
            data = json.loads(re.findall(r'<script type="application/ld\+json">(.*?)</script>', page, re.S)[0])
            types = [n['@type'] for n in data['@graph']]
            for expected_type in ('Organization', 'WebSite', 'Blog', 'CollectionPage', 'BreadcrumbList', 'ItemList'):
                self.assertIn(expected_type, types)
            item_list = [n for n in data['@graph'] if n['@type'] == 'ItemList'][0]
            self.assertEqual(item_list['numberOfItems'], cat['post_count'])
            for ref in re.findall(r'(?:href|src)="([^"]+)"', page):
                if ref.startswith(('http://', 'https://', '#', 'mailto:', '{{')):
                    continue
                clean = ref.split('#', 1)[0].split('?', 1)[0]
                if not clean:
                    continue
                target = (cat_dir / clean).resolve()
                ok = (target.is_dir() and (target / 'index.html').is_file()) if clean.endswith('/') else target.is_file()
                self.assertTrue(ok, (cat['slug'], ref))
        sitemap = (SITE / 'sitemap.xml').read_text(encoding='utf-8')
        self.assertIn('<image:loc>{{SITE_BASE}}/blog/', sitemap)
        self.assertIn('{{SITE_BASE}}/blog/category/zivo-guides/', sitemap)

    def test_static_site_build_includes_blog_and_llms_full(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / 'dist'
            proc = subprocess.run(
                [sys.executable, str(ROOT / 'scripts' / 'build_site.py'), '--base-url', 'https://zivo.test',
                 '--out', str(out)], cwd=str(ROOT), capture_output=True, text=True, timeout=90,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            self.assertTrue((out / 'blog' / 'index.html').is_file())
            self.assertTrue((out / 'blog' / 'how-to-learn-faster' / 'index.html').is_file())
            category_page = (out / 'blog' / 'category' / 'learning-science' / 'index.html').read_text(encoding='utf-8')
            self.assertNotIn('{{SITE_BASE}}', category_page)
            self.assertNotIn('{{APP_BASE}}', category_page)
            self.assertIn('https://zivo.test/blog/category/learning-science/', category_page)
            page = (out / 'blog' / 'how-to-learn-faster' / 'index.html').read_text(encoding='utf-8')
            self.assertNotIn('{{SITE_BASE}}', page)
            self.assertNotIn('{{APP_BASE}}', page)
            self.assertIn('https://zivo.test/blog/how-to-learn-faster/', page)
            llms_full = (out / 'llms-full.txt').read_text(encoding='utf-8')
            self.assertIn('How to Learn Faster', llms_full)
            self.assertIn('The Zivo Blog', llms_full)
            self.assertIn('Learn faster.', llms_full)
            self.assertIn('Canonical URL: https://zivo.test/blog/how-to-learn-faster/', llms_full)
            self.assertNotIn('{{SITE_BASE}}', llms_full)
            self.assertNotIn('On this page', llms_full)

    def test_tutor_harness_blog_prompt_and_runner_wiring(self):
        prompt = (ROOT / 'harness' / 'prompts' / 'blog_system.md').read_text(encoding='utf-8')
        self.assertIn('single valid JSON object', prompt)
        self.assertIn('Never fabricate', prompt)
        self.assertIn('em dashes or en dashes', prompt)
        self.assertIn('zivo.fyi', prompt)
        self.assertIn('SEO AND GEO', prompt)
        self.assertIn('AI answer engine', prompt)
        self.assertIn('HowTo', prompt)
        self.assertTrue(hasattr(tutor_harness, 'run_blog_writer'))
        self.assertTrue(hasattr(tutor_harness, 'pi_blog_available'))
        self.assertTrue(hasattr(tutor_harness, 'set_blog_system_prompt'))
        self.assertTrue(str(tutor_harness.BLOG_SYSTEM_FILE).endswith('blog_system.md'))
        for code in (0x2012, 0x2013, 0x2014, 0x2015):
            self.assertNotIn(chr(code), prompt)

    def test_editorial_prompt_contract_has_no_long_dashes(self):
        files = [ROOT / 'harness' / 'prompts' / 'blog_system.md', ROOT / 'blog_agent.py', ROOT / 'blog_site.py']
        for path in files:
            text = path.read_text(encoding='utf-8')
            for code in (0x2012, 0x2013, 0x2014, 0x2015):
                self.assertNotIn(chr(code), text, (path.name, hex(code)))


class _QuietHandler(tutor_app.H):
    def log_message(self, fmt, *args):
        return


class BlogHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = tutor_app.ThreadingHTTPServer(('127.0.0.1', 0), _QuietHandler)
        cls.server.daemon_threads = True
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=3)

    def _get(self, path):
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        conn.request('GET', path, headers={'Connection': 'close'})
        resp = conn.getresponse()
        body = resp.read()
        out = (resp.status, dict(resp.getheaders()), body)
        conn.close()
        return out

    def test_blog_routes_serve_pages_and_assets_with_resolved_tokens(self):
        manifest = json.loads((SITE / 'blog' / 'posts.json').read_text(encoding='utf-8'))
        first = manifest['posts'][0]['slug']
        base = 'http://127.0.0.1:%d' % self.port
        site_base = base + '/site'
        status, hdrs, body = self._get('/site/blog/')
        self.assertEqual(status, 200)
        self.assertIn('text/html', hdrs.get('Content-Type', ''))
        text = body.decode('utf-8')
        self.assertIn('<title>Zivo Blog', text)
        self.assertNotIn('{{SITE_BASE}}', text)
        self.assertNotIn('{{APP_BASE}}', text)
        self.assertIn('<link rel="canonical" href="%s/blog/">' % site_base, text)
        self.assertIn('href="%s/?q=' % base, text)
        status, hdrs, body = self._get('/site/blog/%s/' % first)
        self.assertEqual(status, 200)
        text = body.decode('utf-8')
        self.assertIn('<link rel="canonical" href="%s/blog/%s/">' % (site_base, first), text)
        hero = manifest['posts'][0].get('hero_image') or {}
        og_file = hero.get('file') if hero.get('file') else 'cover.svg'
        self.assertIn('<meta property="og:image" content="%s/blog/%s/%s">' % (site_base, first, og_file), text)
        self.assertIn('application/ld+json', text)
        self.assertNotIn('{{SITE_BASE}}', text)
        self.assertNotIn('{{APP_BASE}}', text)
        category = next(c for c in manifest['categories'] if c.get('post_count'))
        status, hdrs, body = self._get('/site/blog/category/%s/' % category['slug'])
        self.assertEqual(status, 200)
        text = body.decode('utf-8')
        self.assertIn('<link rel="canonical" href="%s/blog/category/%s/">' % (site_base, category['slug']), text)
        self.assertIn('CollectionPage', text)
        self.assertNotIn('{{SITE_BASE}}', text)
        self.assertNotIn('{{APP_BASE}}', text)
        if hero.get('file'):
            status, hdrs, body = self._get('/site/blog/%s/%s' % (first, hero['file']))
            self.assertEqual(status, 200)
            self.assertIn('image/', hdrs.get('Content-Type', ''))
            self.assertGreater(len(body), 1000)
        for path, ctype in (
            ('/site/blog/feed.xml', 'xml'),
            ('/site/blog/posts.json', 'json'),
            ('/site/assets/blog.css', 'css'),
            ('/site/blog/%s/cover.svg' % first, 'svg'),
        ):
            status, hdrs, body = self._get(path)
            self.assertEqual(status, 200, path)
            self.assertIn(ctype, hdrs.get('Content-Type', ''), path)
            self.assertNotIn(b'{{SITE_BASE}}', body, path)
        status, hdrs, body = self._get('/site/blog/%s/cover.svg' % first)
        self.assertTrue(body.lstrip().startswith(b'<svg'), first)
        status, _, _ = self._get('/site/blog/does-not-exist/')
        self.assertEqual(status, 404)
        status, hdrs, _ = self._get('/site/blog')
        self.assertEqual(status, 301)
        self.assertEqual(hdrs.get('Location'), '/site/blog/')


if __name__ == '__main__':
    unittest.main(verbosity=2)
