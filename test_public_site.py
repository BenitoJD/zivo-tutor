#!/usr/bin/env python3
"""SEO + GEO tests for the Zivo public site and app head.

Checks the static source pages (titles, descriptions, canonicals, H1s, structured data,
internal links, assets, sitemap/robots/llms files), the static build script, and the live
HTTP routes served by tutor_app.py (token replacement, redirects, 404s, traversal guard,
env-driven canonical URLs).
"""
import http.client
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.parse
from html.parser import HTMLParser
from pathlib import Path
from unittest import mock

import mcq_public
import mcq_site
import tutor_app

ROOT = Path(__file__).resolve().parent
SITE = ROOT / 'site'
PAGES = {
    'index.html': '/',
    'how-it-works/index.html': '/how-it-works/',
    'compare/index.html': '/compare/',
    'pricing/index.html': '/pricing/',
    'faq/index.html': '/faq/',
    'privacy/index.html': '/privacy/',
    'terms/index.html': '/terms/',
    'about/index.html': '/about/',
    'contact/index.html': '/contact/',
}
EXPLAIN_PROMPT = 'Why is the sky blue?'
QUIZ_PROMPT = 'Quiz me on one topic I am studying'
EXPLAIN_PATH = '/?q=' + EXPLAIN_PROMPT.replace(' ', '%20')
QUIZ_PATH = '/?q=' + QUIZ_PROMPT.replace(' ', '%20')
HELP_PATH = '/?page=help'
ALLOWED_APP_PATHS = (EXPLAIN_PATH, QUIZ_PATH, HELP_PATH, '/mcq/', '/notes/', '/audiobooks/', '/file-share/', '/tools/')


class _PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.html_lang = ''
        self.title = ''
        self._in_title = False
        self._in_jsonld = False
        self._jsonld_buf = []
        self.jsonld = []
        self.meta = {}
        self.links = []
        self.anchors = []
        self.ids = []
        self.h1 = 0
        self.h1_text = []
        self._in_h1 = False
        self._h1_buf = []
        self.text_parts = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'html':
            self.html_lang = a.get('lang', '')
        if a.get('id'):
            self.ids.append(a['id'])
        if tag == 'title':
            self._in_title = True
        elif tag == 'meta':
            key = a.get('name') or a.get('property') or a.get('http-equiv')
            if key:
                self.meta.setdefault(key, []).append(a.get('content', ''))
        elif tag == 'link':
            self.links.append(a)
        elif tag == 'a' and 'href' in a:
            self.anchors.append(a['href'])
        elif tag == 'script':
            if str(a.get('type', '')).lower() == 'application/ld+json':
                self._in_jsonld = True
                self._jsonld_buf = []
            else:
                self._skip += 1
        elif tag in ('style', 'noscript'):
            self._skip += 1
        elif tag == 'h1':
            self.h1 += 1
            self._in_h1 = True
            self._h1_buf = []

    def handle_endtag(self, tag):
        if tag == 'title':
            self._in_title = False
        elif tag == 'script':
            if self._in_jsonld:
                self.jsonld.append(''.join(self._jsonld_buf).strip())
                self._in_jsonld = False
            else:
                self._skip = max(0, self._skip - 1)
        elif tag in ('style', 'noscript'):
            self._skip = max(0, self._skip - 1)
        elif tag == 'h1':
            self._in_h1 = False
            self.h1_text.append(re.sub(r'\s+', ' ', ''.join(self._h1_buf)).strip())

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        if self._in_jsonld:
            self._jsonld_buf.append(data)
        if self._in_h1:
            self._h1_buf.append(data)
        if not self._skip:
            self.text_parts.append(data)

    @property
    def text(self):
        return re.sub(r'\s+', ' ', ' '.join(self.text_parts)).strip()


def _parse(path):
    p = _PageParser()
    p.feed(Path(path).read_text(encoding='utf-8'))
    return p


def _graph(page):
    blocks = []
    for raw in page.jsonld:
        data = json.loads(raw)
        blocks.append(data)
    return blocks


def _types(blocks):
    out = []
    for b in blocks:
        graph = b.get('@graph') if isinstance(b, dict) else None
        if isinstance(graph, list):
            nodes = [n for n in graph if isinstance(n, dict)]
        elif isinstance(b, dict):
            nodes = [b]
        else:
            nodes = []
        for n in nodes:
            t = n.get('@type')
            if isinstance(t, list):
                out.extend(str(x) for x in t)
            elif t is not None:
                out.append(str(t))
    return out


def _nodes(blocks):
    out = []
    for b in blocks:
        graph = b.get('@graph') if isinstance(b, dict) else None
        if isinstance(graph, list):
            out.extend(n for n in graph if isinstance(n, dict))
        elif isinstance(b, dict):
            out.append(b)
    return out


def _node_for(nodes, ty):
    for n in nodes:
        t = n.get('@type')
        if t == ty or (isinstance(t, list) and ty in t):
            return n
    return None


def png_size_file(path):
    data = Path(path).read_bytes()[:24]
    if data[:8] != b'\x89PNG\r\n\x1a\n':
        raise AssertionError('not a PNG: %s' % path)
    return struct.unpack('>II', data[16:24])


class PublicSiteSourceTests(unittest.TestCase):
    def test_pages_have_unique_metadata_canonical_h1_and_structured_data(self):
        titles, descs = set(), set()
        for rel, route in PAGES.items():
            page = _parse(SITE / rel)
            self.assertEqual(page.html_lang, 'en', rel)
            self.assertTrue(page.title.strip(), rel)
            self.assertLessEqual(len(page.title.strip()), 70, (rel, len(page.title.strip())))
            self.assertNotIn(page.title, titles, rel)
            titles.add(page.title)
            desc = (page.meta.get('description') or [''])[0]
            self.assertTrue(20 <= len(desc) <= 180, (rel, len(desc)))
            self.assertNotIn(desc, descs, rel)
            descs.add(desc)
            self.assertIn('index,follow', (page.meta.get('robots') or [''])[0], rel)
            self.assertEqual(page.h1, 1, rel)
            self.assertTrue(page.h1_text and len(page.h1_text[0]) > 6, rel)
            self.assertIn('width=device-width', (page.meta.get('viewport') or [''])[0], rel)
            # canonical + OG/Twitter
            can = [l.get('href') for l in page.links if l.get('rel') == 'canonical']
            self.assertEqual(can, ['{{SITE_BASE}}' + route], rel)
            self.assertEqual((page.meta.get('og:url') or [''])[0], '{{SITE_BASE}}' + route, rel)
            self.assertEqual((page.meta.get('og:image') or [''])[0], '{{SITE_BASE}}/assets/og-image.png', rel)
            self.assertEqual((page.meta.get('og:type') or [''])[0], 'website', rel)
            self.assertTrue((page.meta.get('og:title') or [''])[0], rel)
            self.assertTrue((page.meta.get('og:description') or [''])[0], rel)
            self.assertEqual((page.meta.get('twitter:card') or [''])[0], 'summary_large_image', rel)
            self.assertTrue((page.meta.get('twitter:image') or [''])[0], rel)
            self.assertTrue((page.meta.get('twitter:image:alt') or [''])[0], rel)
            self.assertEqual((page.meta.get('og:locale') or [''])[0], 'en_US', rel)
            self.assertTrue((page.meta.get('author') or [''])[0], rel)
            # icons + stylesheet + machine-readable alternates
            hrefs = [l.get('href') for l in page.links]
            alt_types = {(l.get('rel'), l.get('type')) for l in page.links}
            self.assertIn(('alternate', 'application/rss+xml'), alt_types, rel)
            self.assertIn(('alternate', 'text/plain'), alt_types, rel)
            expected_css = 'assets/landing.css' if rel == 'index.html' else 'assets/site.css'
            self.assertTrue(any(h and h.endswith(expected_css) for h in hrefs), rel)
            self.assertTrue(any(h and h.endswith('assets/favicon.svg') for h in hrefs), rel)
            self.assertTrue(any(h and h.endswith('assets/apple-touch-icon.png') for h in hrefs), rel)
            # JSON-LD must parse and carry WebPage / BreadcrumbList as appropriate
            blocks = _graph(page)
            self.assertTrue(blocks, rel)
            for b in blocks:
                self.assertEqual(b.get('@context'), 'https://schema.org', rel)
            types = _types(blocks)
            if rel == 'about/index.html':
                self.assertIn('AboutPage', types, rel)
            elif rel == 'contact/index.html':
                self.assertIn('ContactPage', types, rel)
            else:
                self.assertIn('WebPage', types, rel)
            self.assertIn('Organization', types, rel)
            self.assertIn('Person', types, rel)
            self.assertIn('WebSite', types, rel)
            self.assertIn('WebApplication', types, rel)
            self.assertIn('SoftwareApplication', types, rel)
            if rel != 'index.html':
                self.assertIn('BreadcrumbList', types, rel)
            graph_nodes = [n for b in blocks for n in b.get('@graph', [])]
            if rel != 'index.html':
                self.assertIn('{{SITE_BASE}}' + route + '#breadcrumb', {n.get('@id') for n in graph_nodes})
            entity_ids = {'{{APP_BASE}}/#organization', '{{APP_BASE}}/#author',
                          '{{APP_BASE}}/#website', '{{APP_BASE}}/#app'}
            for node in graph_nodes:
                ntype = node.get('@type')
                if ntype in ('Organization', 'WebSite') or \
                        isinstance(ntype, list) and 'WebApplication' in ntype:
                    self.assertIn(node.get('@id'), entity_ids, (rel, node.get('@id')))
                    self.assertEqual(node.get('url'), '{{APP_BASE}}/', (rel, node.get('url')))
                elif ntype == 'Person':
                    self.assertIn(node.get('@id'), entity_ids, (rel, node.get('@id')))
                for key in ('url', 'item', '@id'):
                    val = node.get(key)
                    if isinstance(val, str) and val.startswith('{{SITE_BASE}}'):
                        ok = (val == '{{SITE_BASE}}/' or val == '{{SITE_BASE}}' + route
                              or val.startswith('{{SITE_BASE}}' + route + '#'))
                        self.assertTrue(ok, (rel, key, val))
            # Entity graph IDs anchor to the app origin, never duplicated under /site/.
            raw = (SITE / rel).read_text(encoding='utf-8')
            for stale in ('{{SITE_BASE}}/#organization', '{{SITE_BASE}}/#website',
                          '{{SITE_BASE}}/#author', '{{SITE_BASE}}/#software'):
                self.assertNotIn(stale, raw, (rel, stale))
            self.assertIn('{{SITE_BASE}}/', raw, rel)
            self.assertIn('{{APP_BASE}}/?', raw, rel)
            self.assertNotIn('self-hosting', raw.lower(), rel)

    def test_page_specific_structured_data_and_entities(self):
        home = _parse(SITE / 'index.html')
        ht = _graph(home)
        nodes = [n for b in ht for n in b.get('@graph', [])]
        app = _node_for(nodes, 'WebApplication')
        self.assertIn('SoftwareApplication', app['@type'])
        self.assertEqual(app['@id'], '{{APP_BASE}}/#app')
        self.assertEqual(app['name'], 'Zivo')
        self.assertEqual(app['applicationCategory'], 'EducationalApplication')
        self.assertEqual(app['operatingSystem'], 'Modern web browser')
        self.assertTrue(app['isAccessibleForFree'])
        website = _node_for(nodes, 'WebSite')
        self.assertEqual(website['@id'], '{{APP_BASE}}/#website')
        self.assertEqual(website['name'], 'Zivo')
        self.assertEqual(website['publisher']['@id'], '{{APP_BASE}}/#organization')
        self.assertEqual(app['author']['@id'], '{{APP_BASE}}/#organization')
        self.assertIn('offers', app)
        org = _node_for(nodes, 'Organization')
        self.assertEqual(org['@id'], '{{APP_BASE}}/#organization')
        self.assertEqual(org['url'], '{{APP_BASE}}/')
        self.assertEqual(org['name'], 'Zivo')
        self.assertEqual(org['sameAs'], ['https://github.com/BenitoJD/zivo-tutor'])
        self.assertEqual(org['logo']['url'], '{{APP_BASE}}/logo-512.png')
        self.assertEqual((org['logo']['width'], org['logo']['height']), (512, 512))
        self.assertEqual(org['contactPoint']['url'], 'https://github.com/BenitoJD/zivo-tutor/issues')
        self.assertEqual(org['founder']['@id'], '{{APP_BASE}}/#author')
        how = _parse(SITE / 'how-it-works/index.html')
        how_types = _types(_graph(how))
        self.assertIn('HowTo', how_types)
        howto = [n for b in _graph(how) for n in b.get('@graph', []) if n.get('@type') == 'HowTo'][0]
        self.assertEqual(len(howto['step']), 5)
        self.assertEqual([s['position'] for s in howto['step']], [1, 2, 3, 4, 5])
        for s in howto['step']:
            self.assertTrue(s['name'] and len(s['text']) > 40)
        self.assertIn('BreadcrumbList', _types(_graph(_parse(SITE / 'compare/index.html'))))
        self.assertIn('BreadcrumbList', _types(_graph(_parse(SITE / 'privacy/index.html'))))

    def test_entity_graph_is_consistent_across_public_pages_and_app(self):
        site_nodes = []
        for rel in PAGES:
            nodes = _nodes(_graph(_parse(SITE / rel)))
            org = _node_for(nodes, 'Organization')
            person = _node_for(nodes, 'Person')
            site = _node_for(nodes, 'WebSite')
            app = _node_for(nodes, 'WebApplication')
            self.assertEqual(org['@id'], '{{APP_BASE}}/#organization', rel)
            self.assertEqual(person['@id'], '{{APP_BASE}}/#author', rel)
            self.assertEqual(site['@id'], '{{APP_BASE}}/#website', rel)
            self.assertEqual(app['@id'], '{{APP_BASE}}/#app', rel)
            site_nodes.append((org, person, site, app))
        for org, person, site, app in site_nodes[1:]:
            self.assertEqual(org, site_nodes[0][0])
            self.assertEqual(person, site_nodes[0][1])
            self.assertEqual(site, site_nodes[0][2])
            self.assertEqual(app, site_nodes[0][3])
        app_head = _parse(ROOT / 'web' / 'index.html')
        app_nodes = _nodes(_graph(app_head))
        self.assertEqual(_node_for(app_nodes, 'Organization'), site_nodes[0][0])
        self.assertEqual(_node_for(app_nodes, 'Person'), site_nodes[0][1])
        self.assertEqual(_node_for(app_nodes, 'WebSite'), site_nodes[0][2])
        self.assertEqual(_node_for(app_nodes, 'WebApplication'), site_nodes[0][3])
        # Blog pages reuse the same identity nodes (same @id/url/logo/founder).
        blog_nodes = _nodes(_graph(_parse(SITE / 'blog' / 'how-to-learn-faster' / 'index.html')))
        self.assertEqual(_node_for(blog_nodes, 'Organization'), site_nodes[0][0])
        self.assertEqual(_node_for(blog_nodes, 'Person'), site_nodes[0][1])
        self.assertEqual(_node_for(blog_nodes, 'WebSite'), site_nodes[0][2])
        self.assertEqual(_node_for(blog_nodes, 'WebApplication'), site_nodes[0][3])
        for raw in (ROOT / 'web' / 'index.html').read_text(encoding='utf-8'), \
                (SITE / 'blog' / 'how-to-learn-faster' / 'index.html').read_text(encoding='utf-8'):
            self.assertNotIn('{{SITE_BASE}}/#organization', raw)
            self.assertNotIn('{{SITE_BASE}}/#website', raw)
            self.assertNotIn('{{SITE_BASE}}/#author', raw)
        self.assertEqual(png_size_file(SITE / 'assets' / 'logo-512.png'), (512, 512))

    def test_faq_schema_matches_visible_content(self):
        page = _parse(SITE / 'faq/index.html')
        faq = [n for b in _graph(page) for n in b.get('@graph', []) if n.get('@type') == 'FAQPage']
        self.assertEqual(len(faq), 1)
        qs = faq[0]['mainEntity']
        self.assertGreaterEqual(len(qs), 18)
        visible = page.text
        for q in qs:
            self.assertEqual(q['@type'], 'Question')
            self.assertEqual(q['acceptedAnswer']['@type'], 'Answer')
            self.assertIn(q['name'], visible)
            ans = re.sub(r'<[^>]+>', '', q['acceptedAnswer']['text'])
            self.assertGreaterEqual(len(ans), 70, q['name'])
            self.assertIn(ans[:45], visible, q['name'])
        self.assertIn('FAQPage', _types(_graph(page)))
        # The landing page's visible FAQ section is also marked up with matching Q&As.
        home = _parse(SITE / 'index.html')
        home_nodes = _nodes(_graph(home))
        home_faq = _node_for(home_nodes, 'FAQPage')
        self.assertIsNotNone(home_faq)
        self.assertEqual(home_faq['@id'], '{{SITE_BASE}}/#faq')
        self.assertEqual(len(home_faq['mainEntity']), 10)
        home_visible = re.sub(r'\s+', ' ', home.text)
        for q in home_faq['mainEntity']:
            self.assertEqual(q['@type'], 'Question')
            self.assertIn(q['name'], home_visible)
            ans = q['acceptedAnswer']['text']
            self.assertGreaterEqual(len(ans), 50, q['name'])
            self.assertIn(ans[:45], home_visible, q['name'])
        home_page = _node_for(home_nodes, 'WebPage')
        self.assertEqual(home_page['mainEntity'] if 'mainEntity' in home_page else home_page['hasPart'],
                         {'@id': '{{SITE_BASE}}/#faq'})
        self.assertIn('.zv-faq-a', home_page['speakable']['cssSelector'])

    def test_mcq_explainer_pages_have_urls_answers_schema_and_links(self):
        catalog = mcq_public.public_catalog()
        self.assertGreaterEqual(len(catalog['items']), 39)
        self.assertEqual(len(catalog['live_topics']), 13)
        titles, descs = set(), set()
        for item in catalog['items']:
            slug = item['slug']
            page_path = SITE / 'mcq' / slug / 'index.html'
            self.assertTrue(page_path.is_file(), slug)
            self.assertTrue((page_path.parent / 'cover.svg').is_file(), slug)
            raw = page_path.read_text(encoding='utf-8')
            self.assertIn('<svg', (page_path.parent / 'cover.svg').read_text(encoding='utf-8'), slug)
            self.assertNotIn('{{SITE_BASE}}/site/', raw, slug)
            self.assertIn('class="mcq-quiz-card"', raw, slug)
            self.assertIn('data-answer="%d"' % int(item['answer']), raw, slug)
            self.assertIn('assets/mcq.js', raw, slug)
            page = _parse(page_path)
            self.assertEqual(page.html_lang, 'en', slug)
            title = page.title.strip()
            desc = (page.meta.get('description') or [''])[0]
            self.assertNotIn(title, titles, slug)
            titles.add(title)
            self.assertNotIn(desc, descs, slug)
            descs.add(desc)
            self.assertTrue(20 <= len(desc) <= 180, (slug, len(desc)))
            self.assertTrue(desc.startswith('Answer: '), (slug, desc[:40]))
            canon = [l.get('href') for l in page.links if l.get('rel') == 'canonical']
            self.assertEqual(canon, ['{{SITE_BASE}}/mcq/%s/' % slug], slug)
            self.assertEqual((page.meta.get('og:type') or [''])[0], 'article', slug)
            self.assertEqual((page.meta.get('og:image') or [''])[0], '{{SITE_BASE}}/mcq/%s/cover.svg' % slug, slug)
            self.assertEqual(page.h1, 1, slug)
            self.assertEqual(page.h1_text[0], item['stem'], slug)
            blocks = _graph(page)
            nodes = _nodes(blocks)
            types = _types(blocks)
            for expected in ('Organization', 'Person', 'WebSite', 'WebApplication', 'WebPage',
                             'BreadcrumbList', 'BlogPosting', 'Quiz'):
                self.assertIn(expected, types, (slug, expected))
            posting = _node_for(nodes, 'BlogPosting')
            quiz = _node_for(nodes, 'Quiz')
            webpage = _node_for(nodes, 'WebPage')
            self.assertEqual(posting['@id'], '{{SITE_BASE}}/mcq/%s/#article' % slug)
            self.assertEqual(posting['mainEntityOfPage']['@id'], webpage['@id'])
            self.assertEqual(webpage['@id'], '{{SITE_BASE}}/mcq/%s/#webpage' % slug)
            self.assertTrue(posting['isAccessibleForFree'], slug)
            self.assertGreater(posting['wordCount'], 20, slug)
            self.assertEqual(quiz['educationalLevel'], item.get('difficulty') or 'medium', slug)
            self.assertEqual(len(quiz['hasPart']), 1, slug)
            question = quiz['hasPart'][0]
            self.assertEqual(question['@type'], 'Question', slug)
            self.assertEqual(question['name'], item['stem'], slug)
            answer_opt = item['options'][int(item['answer'])]
            self.assertIn(str(answer_opt).split('\n')[0][:24], question['acceptedAnswer']['text'], slug)
            self.assertEqual(len(question['suggestedAnswer']), 3, slug)
            breadcrumb = _node_for(nodes, 'BreadcrumbList')
            self.assertEqual(len(breadcrumb['itemListElement']), 4, slug)
            self.assertEqual(breadcrumb['itemListElement'][1]['item'], '{{SITE_BASE}}/mcq/', slug)
            self.assertEqual(breadcrumb['itemListElement'][2]['item'], '{{SITE_BASE}}/mcq/topic/%s/' % item['topic_slug'], slug)
            self.assertEqual(breadcrumb['itemListElement'][3]['item'], '{{SITE_BASE}}/mcq/%s/' % slug, slug)
            self.assertIn('../topic/%s/' % item['topic_slug'], page.anchors, slug)
            self.assertIn('../', page.anchors, slug)
            self.assertIn('../../blog/', page.anchors, slug)
            self.assertTrue(any('{{APP_BASE}}/?page=prepare' in a or a.startswith('{{APP_BASE}}/?') for a in page.anchors), slug)
        # Hub page: canonical, CollectionPage JSON-LD and links to every topic and question.
        hub_path = SITE / 'mcq' / 'index.html'
        hub = _parse(hub_path)
        hub_raw = hub_path.read_text(encoding='utf-8')
        self.assertGreaterEqual(mcq_public.catalog_stats(catalog)['subjects'], 8)
        self.assertIn('%d subjects' % mcq_public.catalog_stats(catalog)['subjects'], hub.text)
        self.assertNotIn('and 0 subjects', hub.text)
        self.assertEqual([l.get('href') for l in hub.links if l.get('rel') == 'canonical'],
                         ['{{SITE_BASE}}/mcq/'])
        self.assertIn('CollectionPage', _types(_graph(hub)))
        hub_nodes = _nodes(_graph(hub))
        hub_list = _node_for(hub_nodes, 'ItemList')
        self.assertEqual(hub_list['numberOfItems'], len(catalog['items']))
        for item in catalog['items']:
            self.assertIn('./%s/' % item['slug'], hub.anchors, item['slug'])
        for topic in catalog['live_topics']:
            self.assertIn('./topic/%s/' % topic['slug'], hub.anchors, topic['slug'])
        self.assertTrue(any('{{APP_BASE}}/?page=prepare' in a for a in hub.anchors))
        self.assertIn('../blog/', hub.anchors)
        self.assertNotIn('{{SITE_BASE}}/site/', hub_raw)
        # Topic hubs.
        for topic in catalog['live_topics']:
            tpath = SITE / 'mcq' / 'topic' / topic['slug'] / 'index.html'
            self.assertTrue(tpath.is_file(), topic['slug'])
            raw = tpath.read_text(encoding='utf-8')
            page = _parse(tpath)
            self.assertEqual([l.get('href') for l in page.links if l.get('rel') == 'canonical'],
                             ['{{SITE_BASE}}/mcq/topic/%s/' % topic['slug']], topic['slug'])
            self.assertIn('CollectionPage', _types(_graph(page)), topic['slug'])
            tnodes = _nodes(_graph(page))
            tlist = _node_for(tnodes, 'ItemList')
            self.assertEqual(tlist['numberOfItems'], len(topic['questions']), topic['slug'])
            self.assertEqual(page.h1, 1, topic['slug'])
            self.assertIn(topic['title'], page.h1_text[0], topic['slug'])
            for q in topic['questions']:
                self.assertIn('../../%s/' % q['slug'], page.anchors, (topic['slug'], q['slug']))
            self.assertIn('../../', page.anchors, topic['slug'])
        # Public explainer URLs resolve for the in-app question payload helper.
        first = catalog['items'][0]
        self.assertEqual(
            mcq_public.public_url_for_item(first['stem'], first['options']),
            '/site/mcq/%s/' % first['slug'])
        self.assertEqual(mcq_public.slug_for_item('Unknown generated question?', ['a', 'b', 'c', 'd']), '')
        fallback = mcq_public.fallback_slug('Unknown generated question?', ['a', 'b', 'c', 'd'])
        self.assertEqual(mcq_public.public_url_for_item('Unknown generated question?', ['a', 'b', 'c', 'd']),
                         '/site/mcq/%s/' % fallback)

    def test_new_pages_have_structured_data_and_expected_content(self):
        expectations = {
            'pricing/index.html': ('Pricing', 'WebPage', ['150 per day', '1,500 per day', '60,000 characters per day', '300 calls per day', '20 per day', 'No hidden charge']),
            'terms/index.html': ('Terms', 'WebPage', ['Early access, provided as-is', 'Not for high-stakes decisions', 'You keep ownership', 'Last updated: 21 December 2026']),
            'about/index.html': ('About', 'AboutPage', ['Seventeen focused workspace pages', 'Voice-first, not voice-added', 'Your documents come first', 'Pi is the only LLM runtime']),
            'contact/index.html': ('Contact', 'ContactPage', ['Open GitHub issues', 'Never paste API keys', 'best-effort basis']),
        }
        for rel, (crumb, page_type, needles) in expectations.items():
            page = _parse(SITE / rel)
            types = _types(_graph(page))
            self.assertIn(page_type, types, rel)
            self.assertIn('BreadcrumbList', types, rel)
            blocks = _graph(page)
            crumbs = [n for b in blocks for n in b.get('@graph', []) if n.get('@type') == 'BreadcrumbList'][0]['itemListElement']
            self.assertEqual(crumbs[-1]['name'], crumb, rel)
            self.assertEqual(crumbs[-1]['item'], '{{SITE_BASE}}' + PAGES[rel], rel)
            visible = re.sub(r'\s+', ' ', page.text)
            for needle in needles:
                self.assertIn(needle, visible, (rel, needle))
            # primary nav and footer link to the expanded public pages
            for link in ('../pricing/', '../about/', '../privacy/', '../contact/', '../terms/'):
                self.assertIn(link, page.anchors, (rel, link))
            self.assertNotIn('../self-hosting/', page.anchors, rel)

    def test_internal_links_and_assets_resolve(self):
        for rel in PAGES:
            page_path = SITE / rel
            page = _parse(page_path)
            refs = [a for a in page.anchors] + [l.get('href') for l in page.links if l.get('href') and l.get('rel') not in ('canonical',)] + [l.get('href') for l in page.links if l.get('href') and l.get('rel') == 'canonical']
            # src/href on non-anchor tags: collect via regex for assets (img/script/source)
            raw = page_path.read_text(encoding='utf-8')
            refs += re.findall(r'(?:src|href)="([^"]+)"', raw)
            for ref in refs:
                if not ref or ref.startswith(('#', 'http://', 'https://', 'mailto:', '{{')):
                    continue
                clean = ref.split('#', 1)[0].split('?', 1)[0]
                target = (page_path.parent / clean).resolve()
                if clean.endswith('/'):
                    ok = target.is_dir() and (target / 'index.html').exists()
                else:
                    ok = target.exists() or (target.is_dir() and (target / 'index.html').exists())
                self.assertTrue(ok, (rel, ref))
                if clean.endswith('.html') or clean.endswith('/') or clean == '':
                    continue
        # all anchor hrefs in pages are either relative existing targets or external http(s)
        for rel in PAGES:
            page_path = SITE / rel
            for href in _parse(page_path).anchors:
                if href.startswith(('http://', 'https://', '#', 'mailto:', '{{')):
                    continue
                target = (page_path.parent / href.split('#', 1)[0].split('?', 1)[0]).resolve()
                if str(SITE) in str(target):
                    self.assertTrue(target.exists() or (target.is_dir() and (target / 'index.html').exists()), (rel, href))

    def test_hosted_app_cta_links_carry_study_intent(self):
        pages = dict(PAGES)
        pages['404.html'] = '/404'
        for rel in pages:
            raw = (SITE / rel).read_text(encoding='utf-8')
            page = _parse(SITE / rel)
            raw_links = re.sub(r'<script type="application/ld\+json">.*?</script>', '', raw, flags=re.S)
            app_refs = re.findall(r'\{\{APP_BASE\}\}([^"\'\s<>]*)', raw_links)
            self.assertTrue(app_refs, rel)
            for suffix in app_refs:
                self.assertIn(suffix, ALLOWED_APP_PATHS, (rel, suffix))
                self.assertNotIn(' ', suffix, (rel, suffix))
                parsed = urllib.parse.urlsplit(suffix)
                qs = urllib.parse.parse_qs(parsed.query, strict_parsing=True) if parsed.query else {}
                if parsed.query:
                    self.assertEqual(len(qs), 1, (rel, suffix))
                if 'q' in qs:
                    self.assertEqual(len(qs['q']), 1, (rel, suffix))
                    self.assertTrue(0 < len(qs['q'][0]) <= 500, (rel, suffix))
                if 'page' in qs:
                    self.assertEqual(qs['page'], ['help'], (rel, suffix))
            # No hosted-origin anchor points at a bare origin; only FAQ inline citations stay literal.
            for href in page.anchors:
                if href.startswith('https://zivo.fyi'):
                    self.assertEqual((rel, href), ('faq/index.html', 'https://zivo.fyi'))
            # Navigation CTA and corner orb both carry page intent.
            expected_nav = '{{APP_BASE}}' + (QUIZ_PATH if rel == 'how-it-works/index.html' else EXPLAIN_PATH)
            self.assertEqual(re.findall(r'<a class="nav-cta" href="([^"]+)"', raw), [expected_nav], rel)
            corners = re.findall(r'<a class="corner-orb" href="([^"]+)"', raw)
            if rel == 'index.html':
                self.assertEqual(corners, [], rel)
            else:
                self.assertEqual(corners, [expected_nav], rel)
        home = (SITE / 'index.html').read_text(encoding='utf-8')
        explain_href = '{{APP_BASE}}' + EXPLAIN_PATH
        quiz_href = '{{APP_BASE}}' + QUIZ_PATH
        # Nav CTA, hero primary, sample CTA, pricing primary and final CTA.
        self.assertEqual(home.count('href="%s"' % explain_href), 5)
        self.assertNotIn('self-hosting', home.lower())
        self.assertEqual((SITE / 'pricing/index.html').read_text(encoding='utf-8').count('href="%s"' % explain_href), 4)
        self.assertEqual((SITE / 'about/index.html').read_text(encoding='utf-8').count('href="%s"' % explain_href), 3)
        self.assertEqual((SITE / 'how-it-works/index.html').read_text(encoding='utf-8').count('href="%s"' % quiz_href), 2)
        self.assertIn('href="{{APP_BASE}}%s"' % HELP_PATH,
                      (SITE / 'contact/index.html').read_text(encoding='utf-8'))
        self.assertEqual(_parse(SITE / 'faq/index.html').anchors.count('https://zivo.fyi'), 3)

    def test_public_site_loads_no_adsense_scripts(self):
        pages = dict(PAGES)
        pages['404.html'] = '/404'
        for rel in pages:
            raw = (SITE / rel).read_text(encoding='utf-8')
            self.assertNotIn('googlesyndication.com', raw, rel)
            self.assertNotIn('adsbygoogle', raw, rel)
        privacy = (SITE / 'privacy/index.html').read_text(encoding='utf-8')
        self.assertIn('do not load ad scripts or tracking scripts', privacy)
        for rel in list(PAGES) + ['404.html', 'llms.txt', 'llms-full.txt']:
            text = (SITE / rel).read_text(encoding='utf-8')
            self.assertNotIn('Google AdSense', text, rel)
            self.assertNotIn('AdSense script', text, rel)
        full = (SITE / 'llms-full.txt').read_text(encoding='utf-8')
        self.assertNotIn('adsbygoogle', full)

    def test_landing_page_dark_palette_and_learn_cards(self):
        css = (SITE / 'assets' / 'landing.css').read_text(encoding='utf-8')
        self.assertIn('@media (prefers-color-scheme:dark)', css)
        dark = css.split('@media (prefers-color-scheme:dark)', 1)[1]
        for token in ('--bg: #111310', '--bg-alt: #171a15', '--surface: #1a1d18', '--ink: #f2f1ea', '--muted: #a6a79d', '--granite: #151713'):
            self.assertIn(token, dark)
        for token in ('--bg: #f6f5f0', '--granite: #172317', '--clay: #9e4422'):
            self.assertIn(token, css)
        self.assertIn('.zv-tile:hover', css)
        self.assertNotIn('#1944bd', css)
        home = (SITE / 'index.html').read_text(encoding='utf-8')
        # Simplified landing: hero, sample lesson, pricing, FAQ and final CTA only.
        self.assertEqual(home.count('class="zv-learn-top"'), 0)
        self.assertEqual(home.count('class="zv-learn-num"'), 0)
        self.assertNotIn('class="zv-hero-console"', home)
        self.assertNotIn('class="zv-components-panel"', home)
        self.assertNotIn('id="modes"', home)
        self.assertNotIn('id="compare-preview"', home)
        self.assertIn('class="zv-hero-orb"', home)
        self.assertNotIn('zv-float', home)
        self.assertIn('class="zv-brand-tag">Learn anything, out loud.</span>', home)
        self.assertIn('class="zv-mob-tagline">Learn anything, out loud.</p>', home)
        for rel in PAGES:
            if rel == 'index.html':
                continue
            raw = (SITE / rel).read_text(encoding='utf-8')
            self.assertIn('class="brand-tag"', raw, rel)
            self.assertIn('Learn anything, out loud.', raw, rel)
        self.assertIn('class="brand-tag"', (SITE / '404.html').read_text(encoding='utf-8'))

    def test_landing_sample_diagram_matches_particles_and_chips_are_interactive(self):
        home = (SITE / 'index.html').read_text(encoding='utf-8')
        self.assertIn('viewBox="0 0 440 148"', home)
        self.assertIn('aria-labelledby="zvDTitle zvDDesc"', home)
        self.assertIn('the same 14 parts', home)
        liquid = re.search(r'<g class="zv-d-dots zv-d-dots-liquid">(.*?)</g>', home, re.S)
        ice = re.search(r'<g class="zv-d-dots zv-d-dots-ice">(.*?)</g>', home, re.S)
        self.assertIsNotNone(liquid)
        self.assertIsNotNone(ice)
        self.assertEqual(liquid.group(1).count('<circle'), 14)
        self.assertEqual(ice.group(1).count('<circle'), 14)
        self.assertIn('class="zv-d-bond"', home)
        self.assertIn('FREEZES', home)
        self.assertIn('tightly packed', home)
        self.assertIn('open pattern, more room', home)
        self.assertEqual(home.count('class="zv-chip"'), 4)
        for name in ('simple', 'example', 'quiz', 'cards'):
            self.assertIn('data-zv-chip="' + name + '"', home)
        self.assertNotIn('<span>Keep it simple</span>', home)
        css = (SITE / 'assets' / 'landing.css').read_text(encoding='utf-8')
        self.assertIn('.zv-chip[aria-pressed="true"]', css)
        self.assertIn('.zv-d-bond', css)
        self.assertNotIn('stroke-dasharray:4 4', css)
        self.assertIn('.zv-quiz.is-spotlight,.zv-flip.is-spotlight', css)
        js = (SITE / 'assets' / 'landing.js').read_text(encoding='utf-8')
        for phrase in ('data-zv-chip', 'setView', 'In plain words', 'Everyday example', 'crowded room', 'is-spotlight'):
            self.assertIn(phrase, js)

    def test_robots_sitemap_llms_and_assets(self):
        robots = (SITE / 'robots.txt').read_text(encoding='utf-8')
        self.assertIn('User-agent: *', robots)
        self.assertIn('Allow: /', robots)
        for bot in ('Googlebot', 'Bingbot', 'GPTBot', 'OAI-SearchBot', 'ChatGPT-User', 'ClaudeBot',
                    'Claude-SearchBot', 'Claude-User', 'PerplexityBot', 'Perplexity-User',
                    'Google-Extended', 'Applebot', 'Applebot-Extended', 'CCBot', 'Amazonbot',
                    'Meta-ExternalAgent', 'MistralAI-User', 'DuckDuckBot', 'DuckAssistBot',
                    'cohere-ai', 'Google-CloudVertexBot', 'anthropic-ai', 'YandexBot'):
            self.assertIn('User-agent: ' + bot, robots)
        self.assertIn('Content-Signal: search=yes, ai-input=yes, ai-train=yes', robots)
        self.assertIn('Disallow: /api/', robots)
        self.assertIn('Disallow: /auth/', robots)
        self.assertIn('Disallow: /login', robots)
        self.assertIn('Disallow: /share/', robots)
        self.assertIn('Disallow: /calendar.ics', robots)
        self.assertIn('Disallow: /vendor/neutts/models/', robots)
        self.assertNotIn('Disallow: /file-share/', robots)
        # Every explicitly named crawler group carries the crawl-hygiene rules too.
        for bot in ('Googlebot', 'Bingbot', 'GPTBot', 'OAI-SearchBot', 'ClaudeBot', 'PerplexityBot'):
            block = robots.split('User-agent: ' + bot + '\n', 1)[1].split('\nUser-agent:', 1)[0]
            self.assertIn('Allow: /', block, bot)
            self.assertIn('Disallow: /api/', block, bot)
            self.assertIn('Disallow: /vendor/neutts/models/', block, bot)
        self.assertIn('Sitemap: {{SITE_BASE}}/sitemap.xml', robots)
        sitemap = (SITE / 'sitemap.xml').read_text(encoding='utf-8')
        locs = re.findall(r'<loc>([^<]+)</loc>', sitemap)
        manifest = json.loads((SITE / 'blog' / 'posts.json').read_text(encoding='utf-8'))
        category_locs = ['{{SITE_BASE}}' + cat['path'] for cat in manifest['categories'] if cat.get('post_count')]
        blog_locs = ['{{SITE_BASE}}/blog/'] + category_locs + ['{{SITE_BASE}}' + post['path'] for post in manifest['posts']]
        mcq_locs = ['{{SITE_BASE}}' + path for path in mcq_site.public_paths()]
        self.assertEqual(
            locs,
            ['{{SITE_BASE}}' + route for route in PAGES.values()]
            + ['{{APP_BASE}}/file-share/', '{{APP_BASE}}/tools/'] + blog_locs + mcq_locs,
        )
        self.assertIn('Disallow: /admin', robots)
        self.assertIn('xmlns:image="http://www.google.com/schemas/sitemap-image/1.1"', sitemap)
        self.assertIn('<image:loc>{{SITE_BASE}}/blog/', sitemap)
        self.assertIn('<image:loc>{{SITE_BASE}}/mcq/article-14-equality-before-law/cover.svg</image:loc>', sitemap)
        self.assertGreaterEqual(len(re.findall(r'<lastmod>2026-12-30</lastmod>', sitemap)), 9)
        self.assertNotIn('self-hosting', sitemap)
        llms = (SITE / 'llms.txt').read_text(encoding='utf-8')
        self.assertTrue(llms.startswith('# Zivo\n'))
        self.assertIn('> Zivo is a voice-first AI tutor hosted at zivo.fyi', llms)
        for route in PAGES.values():
            self.assertIn('{{SITE_BASE}}' + route, llms)
        self.assertIn('## Blog', llms)
        for cat in manifest['categories']:
            if cat.get('post_count'):
                self.assertIn('{{SITE_BASE}}' + cat['path'], llms)
        for post in manifest['posts'][:5]:
            self.assertIn('{{SITE_BASE}}' + post['path'], llms)
        self.assertIn('Quick answer:', llms)
        self.assertIn('llms-full.txt', llms)
        self.assertIn('## Crawl and citation policy', llms)
        self.assertIn('AI answer engines', llms)
        self.assertIn('{{APP_BASE}}/#organization', llms)
        self.assertIn('{{APP_BASE}}/#app', llms)
        self.assertIn('## MCQ explainers', llms)
        self.assertIn('{{SITE_BASE}}/mcq/', llms)
        self.assertIn('{{SITE_BASE}}/mcq/topic/fundamental-rights/', llms)
        self.assertIn('{{SITE_BASE}}/mcq/article-14-equality-before-law/', llms)
        self.assertIn('{{APP_BASE}}/mcq/', llms)
        self.assertIn('Zivo MCQ practice desk', llms)
        self.assertIn('Zivo File share', llms)
        self.assertIn('{{APP_BASE}}/file-share/', llms)
        self.assertIn('Zivo Audiobooks', llms)
        self.assertIn('{{APP_BASE}}/audiobooks/', llms)
        self.assertNotIn('self-host', llms.lower())
        full = (SITE / 'llms-full.txt').read_text(encoding='utf-8')
        self.assertIn('# Zivo - full plain-text guide', full)
        for heading in ('# Learn anything. Ask out loud, or type.', '## Eight study-block formats', '## What is Zivo?', '## What runs where'):
            self.assertIn(heading, full)
        self.assertIn('Canonical URL: {{SITE_BASE}}/blog/how-to-learn-faster/', full)
        self.assertIn('Canonical URL: {{SITE_BASE}}/mcq/article-14-equality-before-law/', full)
        self.assertIn('Article 14 guarantees equality before the law', full)
        self.assertIn('Canonical URL: {{SITE_BASE}}/mcq/topic/fundamental-rights/', full)
        self.assertIn('Canonical URL: {{APP_BASE}}/file-share/', full)
        self.assertIn('Canonical URL: {{APP_BASE}}/audiobooks/', full)
        self.assertNotIn('On this page', full)
        self.assertNotIn('Try it in Zivo', full)
        self.assertNotIn('<script', full)
        self.assertNotIn('<style', full)
        self.assertNotIn('self-host', full.lower())
        self.assertNotIn('docker', full.lower())
        # PNG dimensions (stdlib header parse)
        png_size = png_size_file
        self.assertEqual(png_size(SITE / 'assets' / 'og-image.png'), (1200, 630))
        self.assertEqual(png_size(SITE / 'assets' / 'apple-touch-icon.png'), (180, 180))
        self.assertEqual(png_size(SITE / 'assets' / 'logo-512.png'), (512, 512))
        self.assertIn('<svg', (SITE / 'assets' / 'favicon.svg').read_text(encoding='utf-8'))
        self.assertIn('@media (prefers-color-scheme:dark)', (SITE / 'assets' / 'site.css').read_text(encoding='utf-8'))
        self.assertTrue((SITE / '404.html').exists())

    def test_build_script_produces_deployable_site(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / 'dist'
            env = {k: v for k, v in os.environ.items() if k not in ('ZIVO_APP_URL', 'ZIVO_PUBLIC_URL')}
            proc = subprocess.run(
                [sys.executable, str(ROOT / 'scripts' / 'build_site.py'), '--base-url', 'https://zivo.test', '--out', str(out)],
                cwd=str(ROOT), capture_output=True, text=True, timeout=60, env=env,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            self.assertIn('Built', proc.stdout)
            self.assertIn('App base URL: https://zivo.test', proc.stdout)
            for rel in ('index.html', 'how-it-works/index.html', 'compare/index.html', 'pricing/index.html',
                        'faq/index.html', 'privacy/index.html', 'terms/index.html',
                        'about/index.html', 'contact/index.html', 'blog/index.html', 'mcq/index.html',
                        'mcq/topic/fundamental-rights/index.html',
                        'mcq/article-14-equality-before-law/index.html',
                        'mcq/article-14-equality-before-law/cover.svg',
                        'assets/mcq.css', 'assets/mcq.js',
                        'assets/blog.css', 'assets/logo-512.png', 'logo-512.png', 'blog/posts.json', 'blog/feed.xml',
                        'robots.txt', 'sitemap.xml', 'llms.txt',
                        'llms-full.txt', 'assets/site.css', 'assets/og-image.png', '404.html'):
                self.assertTrue((out / rel).is_file(), rel)
            self.assertEqual(png_size_file(out / 'logo-512.png'), (512, 512))
            for path in out.rglob('*'):
                if path.is_file() and path.suffix.lower() in ('.html', '.txt', '.xml', '.css', '.svg'):
                    text = path.read_text(encoding='utf-8')
                    self.assertNotIn('{{SITE_BASE}}', text, str(path))
                    self.assertNotIn('{{APP_BASE}}', text, str(path))
            home = (out / 'index.html').read_text(encoding='utf-8')
            for rel in ('index.html',) + tuple(PAGES) + ('404.html',):
                self.assertNotIn('googlesyndication.com', (out / rel).read_text(encoding='utf-8'), rel)
            self.assertIn('<link rel="canonical" href="https://zivo.test/">', home)
            self.assertNotIn('https://zivo.test//', home)
            sitemap = (out / 'sitemap.xml').read_text(encoding='utf-8')
            self.assertIn('<loc>https://zivo.test/how-it-works/</loc>', sitemap)
            self.assertIn('Sitemap: https://zivo.test/sitemap.xml', (out / 'robots.txt').read_text(encoding='utf-8'))
            self.assertIn('https://zivo.test/faq/', (out / 'llms.txt').read_text(encoding='utf-8'))
            self.assertIn('https://zivo.test/pricing/', (out / 'llms.txt').read_text(encoding='utf-8'))
            self.assertNotIn('self-hosting', (out / 'llms.txt').read_text(encoding='utf-8').lower())
            self.assertFalse((out / 'self-hosting').exists())
            self.assertIn('Canonical URLs use https://zivo.test.', (out / 'llms-full.txt').read_text(encoding='utf-8'))
            self.assertIn('https://zivo.test/assets/og-image.png', home)
            self.assertIn('https://zivo.test/logo-512.png', home)
            self.assertIn('"@id": "https://zivo.test/#organization"', home)
            self.assertIn('href="https://zivo.test%s"' % EXPLAIN_PATH, home)
            self.assertNotIn('self-hosting', home.lower())
            self.assertIn('href="https://zivo.test%s"' % QUIZ_PATH,
                          (out / 'how-it-works' / 'index.html').read_text(encoding='utf-8'))
            self.assertIn('href="https://zivo.test%s"' % HELP_PATH,
                          (out / 'contact' / 'index.html').read_text(encoding='utf-8'))
            self.assertIn('href="https://zivo.test%s"' % EXPLAIN_PATH,
                          (out / '404.html').read_text(encoding='utf-8'))
            self.assertFalse((out / 'README.md').exists())
            # Build rejects malformed base URLs and output inside the source tree.
            bad = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'build_site.py'), '--base-url', 'not-a-url', '--out', str(out)],
                                 cwd=str(ROOT), capture_output=True, text=True, timeout=30, env=env)
            self.assertNotEqual(bad.returncode, 0)
            bad2 = subprocess.run([sys.executable, str(ROOT / 'scripts' / 'build_site.py'), '--base-url', 'https://zivo.test', '--out', str(SITE / 'nested')],
                                  cwd=str(ROOT), capture_output=True, text=True, timeout=30, env=env)
            self.assertNotEqual(bad2.returncode, 0)

    def test_build_script_resolves_app_base_tokens(self):
        env = {k: v for k, v in os.environ.items() if k not in ('ZIVO_APP_URL', 'ZIVO_PUBLIC_URL')}
        with tempfile.TemporaryDirectory() as td:
            # Default app base strips a trailing /site from the site base.
            derived = Path(td) / 'derived'
            proc = subprocess.run(
                [sys.executable, str(ROOT / 'scripts' / 'build_site.py'), '--base-url', 'https://zivo.test/site', '--out', str(derived)],
                cwd=str(ROOT), capture_output=True, text=True, timeout=60, env=env,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            self.assertIn('App base URL: https://zivo.test', proc.stdout)
            home = (derived / 'index.html').read_text(encoding='utf-8')
            self.assertIn('<link rel="canonical" href="https://zivo.test/site/">', home)
            self.assertIn('href="https://zivo.test%s"' % EXPLAIN_PATH, home)
            self.assertNotIn('https://zivo.test/site/?q=', home)
            # Explicit --app-base separates app origin from site origin everywhere.
            custom = Path(td) / 'custom'
            proc = subprocess.run(
                [sys.executable, str(ROOT / 'scripts' / 'build_site.py'), '--base-url', 'https://zivo.test/site',
                 '--app-base', 'https://app.zivo.test', '--out', str(custom)],
                cwd=str(ROOT), capture_output=True, text=True, timeout=60, env=env,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            self.assertIn('App base URL: https://app.zivo.test', proc.stdout)
            home = (custom / 'index.html').read_text(encoding='utf-8')
            self.assertIn('<link rel="canonical" href="https://zivo.test/site/">', home)
            self.assertIn('href="https://app.zivo.test%s"' % EXPLAIN_PATH, home)
            self.assertNotIn('https://zivo.test/?q=', home)
            self.assertIn('href="https://app.zivo.test%s"' % QUIZ_PATH,
                          (custom / 'how-it-works' / 'index.html').read_text(encoding='utf-8'))
            self.assertIn('href="https://app.zivo.test%s"' % HELP_PATH,
                          (custom / 'contact' / 'index.html').read_text(encoding='utf-8'))
            self.assertIn('href="https://app.zivo.test%s"' % EXPLAIN_PATH,
                          (custom / 'pricing' / 'index.html').read_text(encoding='utf-8'))
            for path in custom.rglob('*'):
                if path.is_file() and path.suffix.lower() in ('.html', '.txt', '.xml', '.css', '.svg'):
                    text = path.read_text(encoding='utf-8')
                    self.assertNotIn('{{APP_BASE}}', text, str(path))
                    self.assertNotIn('{{SITE_BASE}}', text, str(path))
            # ZIVO_APP_URL supplies the default app base when --app-base is omitted.
            env_app = dict(env, ZIVO_APP_URL='https://env.zivo.test/')
            from_env = Path(td) / 'from-env'
            proc = subprocess.run(
                [sys.executable, str(ROOT / 'scripts' / 'build_site.py'), '--base-url', 'https://zivo.test', '--out', str(from_env)],
                cwd=str(ROOT), capture_output=True, text=True, timeout=60, env=env_app,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            self.assertIn('href="https://env.zivo.test%s"' % EXPLAIN_PATH,
                          (from_env / 'index.html').read_text(encoding='utf-8'))
            # Unsafe app bases are rejected.
            for bad_base in ('not-a-url', 'https://user:pass@zivo.test', 'https://zivo.test/?q=x'):
                bad = subprocess.run(
                    [sys.executable, str(ROOT / 'scripts' / 'build_site.py'), '--base-url', 'https://zivo.test',
                     '--app-base', bad_base, '--out', str(Path(td) / 'bad')],
                    cwd=str(ROOT), capture_output=True, text=True, timeout=30, env=env,
                )
                self.assertNotEqual(bad.returncode, 0, bad_base)


class _QuietHandler(tutor_app.H):
    def log_message(self, fmt, *args):
        return


class PublicSiteHttpTests(unittest.TestCase):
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

    def _get(self, path, headers=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        hdrs = {'Connection': 'close'}
        if headers:
            hdrs.update(headers)
        conn.request('GET', path, headers=hdrs)
        resp = conn.getresponse()
        body = resp.read()
        out = (resp.status, dict(resp.getheaders()), body)
        conn.close()
        return out

    def _text(self, path, headers=None):
        status, hdrs, body = self._get(path, headers)
        return status, hdrs, body.decode('utf-8', errors='replace')

    def test_app_head_tokens_and_metadata(self):
        status, hdrs, text = self._text('/')
        self.assertEqual(status, 200)
        self.assertIn('text/html', hdrs.get('Content-Type', ''))
        base = 'http://127.0.0.1:%d' % self.port
        self.assertNotIn('{{APP_BASE}}', text)
        self.assertNotIn('{{SITE_BASE}}', text)
        self.assertIn('<title>Zivo - Learn anything, out loud.</title>', text)
        self.assertIn('class="brand-tagline">Learn anything, out loud.</span>', text)
        self.assertIn('class="history-tagline">Learn anything, out loud.</span>', text)
        self.assertIn('<link rel="canonical" href="%s/">' % base, text)
        self.assertIn('<meta property="og:url" content="%s/">' % base, text)
        self.assertIn('<meta property="og:image" content="%s/og-image.png">' % base, text)
        self.assertIn('<meta name="description" content="Zivo is a voice-first AI tutor workspace.', text)
        self.assertIn('<meta name="twitter:card" content="summary_large_image">', text)
        self.assertIn('"WebApplication"', text)
        self.assertIn('"SoftwareApplication"', text)
        self.assertIn('"WebSite"', text)
        self.assertIn('"Organization"', text)
        self.assertIn('"Offer"', text)
        self.assertIn('"url": "%s/"' % base, text)
        self.assertIn('"@id": "%s/#organization"' % base, text)
        self.assertIn('"@id": "%s/#website"' % base, text)
        self.assertIn('"@id": "%s/#app"' % base, text)
        self.assertIn('"url": "%s/logo-512.png"' % base, text)
        self.assertIn('rel="alternate" type="application/rss+xml" href="/site/blog/feed.xml"', text)
        self.assertIn('<noscript>', text)
        self.assertIn('href="/site/"', text)
        self.assertIn('rel="icon" href="/favicon.svg"', text)
        self.assertIn('href="/llms.txt"', text)
        self.assertIn('reviewOverlay', text)
        # Orb-only audio default: typed text starts silent, never reads a stored opt-in,
        # and audio controls stay hidden until an orb voice session begins.
        self.assertIn('<body data-page="tutor" class="voice-off"', text)
        self.assertIn('id="voiceToggleBtn" class="voice-toggle-btn" type="button" aria-label="Voice" aria-pressed="false"', text)
        self.assertNotIn("localStorage.getItem(VOICE_KEY) === 'on'", text)
        self.assertIn('localStorage.removeItem(VOICE_KEY)', text)
        self.assertIn('Type a question or tap the orb to talk.</p>', text)
        self.assertNotIn('Listen can read answers aloud', text)
        self.assertIn('Text first · tap the orb to talk', text)
        self.assertIn('body.voice-off .voice-toggle-btn', text)
        self.assertIn('body.voice-off .reply-listen', text)
        self.assertIn('body.voice-off .reply-queue', text)
        self.assertIn("const spokenTurn = voiceEnabled && voiceMode", text)
        self.assertIn('startRecording({ fromOrb: true })', text)
        status, hdrs, _ = self._get('/login.html')
        self.assertEqual(status, 302)
        self.assertEqual(hdrs.get('Location'), '/login')
        status, hdrs, _ = self._get('/login.html?next=%2Fsettings&error=not_allowed')
        self.assertEqual(status, 302)
        self.assertEqual(hdrs.get('Location'), '/login?next=%2Fsettings&error=not_allowed')
        status, hdrs, login_html = self._text('/login?next=%2Fsettings&error=not_allowed')
        self.assertEqual(status, 200)
        self.assertIn('Start learning free', login_html)
        self.assertIn('id="authError"', login_html)

    def test_removed_offline_shell_assets_are_gone(self):
        for path in ('/offline.html', '/sw.js'):
            status, hdrs, body = self._get(path)
            self.assertEqual(status, 404, path)
            self.assertNotIn(b'Zivo is offline', body, path)
        status, hdrs, manifest_text = self._text('/manifest.webmanifest')
        self.assertEqual(status, 200)
        manifest = json.loads(manifest_text)
        self.assertNotIn('share_target', manifest)
        self.assertEqual(manifest.get('start_url'), '/')
        status, hdrs, html = self._text('/')
        self.assertEqual(status, 200)
        for gone in ('offlineBanner', 'navigator.serviceWorker.register', 'offline.html',
                     'offlineGlossaryPanel', 'installOfflineFetchCache'):
            self.assertNotIn(gone, html, gone)
        status, hdrs, loader = self._text('/features/loader.js')
        self.assertEqual(status, 200)
        self.assertNotIn('offline_outbox.js', loader)
        status, hdrs, _ = self._get('/features/offline_outbox.js')
        self.assertEqual(status, 404)
        # A browser updating a legacy service worker sends Service-Worker: script
        # and receives the self-retiring worker that clears the old offline shell.
        status, hdrs, retire = self._text('/sw.js', {'Service-Worker': 'script'})
        self.assertEqual(status, 200)
        self.assertIn('caches.delete', retire)
        self.assertIn('registration.unregister', retire)
        self.assertNotIn('Zivo is offline', retire)

    def test_service_worker_update_fetches_get_self_retiring_script(self):
        status, hdrs, body = self._get('/sw.js')
        self.assertEqual(status, 404)
        self.assertNotIn(b'Zivo is offline', body)
        for headers in ({'Service-Worker': 'script'}, {'Sec-Fetch-Dest': 'serviceworker'}):
            status, hdrs, text = self._text('/sw.js', headers)
            self.assertEqual(status, 200, headers)
            self.assertIn('application/javascript', hdrs.get('Content-Type', ''))
            self.assertEqual(hdrs.get('Service-Worker-Allowed'), '/')
            self.assertIn('no-store', hdrs.get('Cache-Control', ''))
            self.assertIn('skipWaiting', text)
            self.assertIn('caches.delete', text)
            self.assertIn('registration.unregister', text)
            self.assertIn("client.navigate(client.url)", text)
            self.assertNotIn('Zivo is offline', text)
            self.assertNotIn('caches.open', text)
            self.assertNotIn('addEventListener(\'fetch\'', text)

    def test_public_site_routes_redirects_and_missing(self):
        base = 'http://127.0.0.1:%d/site' % self.port
        status, hdrs, _ = self._get('/site')
        self.assertEqual(status, 301)
        self.assertEqual(hdrs.get('Location'), '/site/')
        status, hdrs, text = self._text('/site/')
        self.assertEqual(status, 200)
        self.assertIn('text/html', hdrs.get('Content-Type', ''))
        self.assertIn('<link rel="canonical" href="%s/">' % base, text)
        self.assertIn('<meta property="og:url" content="%s/">' % base, text)
        self.assertNotIn('{{SITE_BASE}}', text)
        self.assertNotIn('{{APP_BASE}}', text)
        app_base = 'http://127.0.0.1:%d' % self.port
        self.assertIn('href="%s%s"' % (app_base, EXPLAIN_PATH), text)
        self.assertIn('"@id": "%s/#organization"' % app_base, text)
        self.assertIn('"@id": "%s/#website"' % app_base, text)
        self.assertIn('"url": "%s/logo-512.png"' % app_base, text)
        self.assertIn('assets/landing.css', text)
        self.assertNotIn('googlesyndication.com/pagead/js/adsbygoogle.js', text)
        status, hdrs, _ = self._get('/site/how-it-works')
        self.assertEqual(status, 301)
        self.assertEqual(hdrs.get('Location'), '/site/how-it-works/')
        for route in ('/how-it-works/', '/compare/', '/pricing/', '/faq/', '/privacy/', '/terms/', '/about/', '/contact/'):
            status, hdrs, text = self._text('/site' + route)
            self.assertEqual(status, 200, route)
            self.assertIn('<link rel="canonical" href="%s%s">' % (base, route), text)
            self.assertNotIn('{{SITE_BASE}}', text)
            self.assertNotIn('{{APP_BASE}}', text)
            expected_path = QUIZ_PATH if route == '/how-it-works/' else EXPLAIN_PATH
            self.assertIn('href="%s%s"' % (app_base, expected_path), text, route)
            if route == '/contact/':
                self.assertIn('href="%s%s"' % (app_base, HELP_PATH), text)
            self.assertIn('faq-grid' if route == '/faq/' else 'site-foot', text)
            self.assertNotIn('googlesyndication.com/pagead/js/adsbygoogle.js', text, route)
        # CSS + images + crawler files
        status, hdrs, css = self._text('/site/assets/site.css')
        self.assertEqual(status, 200)
        self.assertIn('text/css', hdrs.get('Content-Type', ''))
        for path in ('/site/assets/og-image.png', '/og-image.png'):
            status, hdrs, body = self._get(path)
            self.assertEqual(status, 200)
            self.assertEqual(hdrs.get('Content-Type'), 'image/png')
            self.assertEqual(body[:8], b'\x89PNG\r\n\x1a\n')
        for path in ('/site/assets/logo-512.png', '/logo-512.png'):
            status, hdrs, body = self._get(path)
            self.assertEqual(status, 200, path)
            self.assertEqual(hdrs.get('Content-Type'), 'image/png', path)
            self.assertEqual(body[:8], b'\x89PNG\r\n\x1a\n', path)
            self.assertEqual(struct.unpack('>II', body[16:24]), (512, 512), path)
        status, hdrs, body = self._get('/site/assets/favicon.svg')
        self.assertEqual((status, hdrs.get('Content-Type')), (200, 'image/svg+xml'))
        for path in ('/site/robots.txt', '/robots.txt'):
            status, hdrs, text = self._text(path)
            self.assertEqual(status, 200)
            self.assertIn('Sitemap: %s/sitemap.xml' % base, text)
            self.assertNotIn('{{SITE_BASE}}', text)
        for path in ('/site/sitemap.xml', '/sitemap.xml'):
            status, hdrs, text = self._text(path)
            self.assertEqual(status, 200)
            self.assertIn('<loc>%s/faq/</loc>' % base, text)
        for path in ('/site/llms.txt', '/llms.txt'):
            status, hdrs, text = self._text(path)
            self.assertEqual(status, 200)
            self.assertIn('text/plain', hdrs.get('Content-Type', ''))
            self.assertNotIn('{{SITE_BASE}}', text)
            self.assertIn('%s/how-it-works/' % base, text)
        for path in ('/site/llms-full.txt', '/llms-full.txt'):
            status, hdrs, text = self._text(path)
            self.assertEqual(status, 200)
            self.assertIn('text/plain', hdrs.get('Content-Type', ''))
            self.assertNotIn('{{SITE_BASE}}', text)
            self.assertIn('Canonical URLs use %s.' % base, text)
            self.assertIn('# Zivo - full plain-text guide', text)
        # 404 page and traversal rejection
        for path in ('/site/nope/', '/site/nope.html', '/site/../tutor_app.py', '/site/%2e%2e/tutor_app.py',
                     '/site/..%2ftutor_app.py', '/site/does/not/exist', '/site/missing/deep/', '/site/self-hosting/'):
            status, hdrs, body = self._get(path)
            self.assertEqual(status, 404, path)
            text = body.decode('utf-8', errors='replace')
            self.assertNotIn('ThreadingHTTPServer', text, path)
            if 'text/html' in hdrs.get('Content-Type', ''):
                self.assertIn('That page wandered', text, path)
                self.assertIn('href="%s/"' % base, text, path)
                for nav in ('how-it-works/', 'compare/', 'pricing/', 'faq/', 'about/'):
                    self.assertIn('href="%s/%s"' % (base, nav), text, path)
                    self.assertNotIn('href="%s"' % nav, text, path)
        # retired offline shell assets are gone
        for path in ('/offline.html', '/sw.js'):
            status, hdrs, body = self._get(path)
            self.assertEqual(status, 404, path)
        status, hdrs, manifest = self._text('/manifest.webmanifest')
        self.assertEqual(status, 200)
        self.assertNotIn('share_target', manifest)
        self.assertNotIn('offline', manifest.lower())
        # app API still intact
        status, hdrs, body = self._get('/api/health')
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)['review_queue'])

    def test_site_crawler_simulation_for_search_and_ai_agents(self):
        base = 'http://127.0.0.1:%d' % self.port
        status, _, robots = self._text('/robots.txt', {'User-Agent': 'OAI-SearchBot'})
        self.assertEqual(status, 200)
        self.assertIn('Allow: /', robots)
        status, _, sitemap = self._text('/sitemap.xml', {'User-Agent': 'Googlebot'})
        self.assertEqual(status, 200)
        locs = re.findall(r'<loc>([^<]+)</loc>', sitemap)
        self.assertGreaterEqual(len(locs), 9 + 22)
        self.assertTrue(all(loc.startswith(base + '/') for loc in locs), locs[:3])
        # Every search / AI answer crawler receives the same indexable public pages.
        for ua in ('Googlebot', 'Bingbot', 'GPTBot', 'OAI-SearchBot', 'ChatGPT-User',
                   'ClaudeBot', 'PerplexityBot', 'DuckDuckBot'):
            status, hdrs, page = self._text('/site/', {'User-Agent': ua})
            self.assertEqual(status, 200, ua)
            self.assertIn('text/html', hdrs.get('Content-Type', ''), ua)
            self.assertIn('<h1', page, ua)
            self.assertIn('<script type="application/ld+json">', page, ua)
            self.assertIn('rel="canonical"', page, ua)
        # Crawl every sitemap URL as an answer-engine crawler and verify canonical + machine-readable data.
        for loc in locs:
            path = urllib.parse.urlsplit(loc).path or '/'
            status, hdrs, html = self._text(path, {'User-Agent': 'OAI-SearchBot'})
            self.assertEqual(status, 200, loc)
            self.assertIn('text/html', hdrs.get('Content-Type', ''), loc)
            self.assertIn('<link rel="canonical" href="%s">' % loc, html, loc)
            self.assertIn('<h1', html, loc)
            scripts = re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
            self.assertTrue(scripts, loc)
            for raw in scripts:
                data = json.loads(raw)
                self.assertEqual(data.get('@context'), 'https://schema.org', loc)
        # Machine-readable endpoints resolve for crawlers without cookies or JS.
        for path, needle in (
            ('/llms.txt', '## For AI answer engines'),
            ('/llms-full.txt', '# Zivo - full plain-text guide'),
            ('/site/blog/feed.xml', 'Zivo Blog'),
            ('/site/blog/posts.json', 'posts'),
        ):
            status, hdrs, body = self._text(path, {'User-Agent': 'GPTBot'})
            self.assertEqual(status, 200, path)
            self.assertNotIn('Sign in with Google required', body, path)
            self.assertIn(needle, body, path)

    def test_env_driven_canonical_urls(self):
        env = {'ZIVO_PUBLIC_URL': 'https://zivo.example/', 'ZIVO_APP_URL': 'https://app.zivo.example/'}
        with mock.patch.dict(os.environ, env, clear=False):
            status, _, home = self._text('/')
            self.assertEqual(status, 200)
            self.assertIn('<link rel="canonical" href="https://app.zivo.example/">', home)
            self.assertIn('<meta property="og:image" content="https://app.zivo.example/og-image.png">', home)
            status, _, site_home = self._text('/site/')
            self.assertIn('<link rel="canonical" href="https://zivo.example/">', site_home)
            self.assertIn('<meta property="og:image" content="https://zivo.example/assets/og-image.png">', site_home)
            self.assertIn('href="https://app.zivo.example%s"' % EXPLAIN_PATH, site_home)
            self.assertIn('"@id": "https://app.zivo.example/#organization"', site_home)
            self.assertIn('"url": "https://app.zivo.example/logo-512.png"', site_home)
            self.assertIn('"@id": "https://app.zivo.example/#organization"', home)
            status, _, how = self._text('/site/how-it-works/')
            self.assertIn('href="https://app.zivo.example%s"' % QUIZ_PATH, how)
            status, _, faq = self._text('/site/faq/')
            self.assertIn('<link rel="canonical" href="https://zivo.example/faq/">', faq)
            self.assertIn('href="https://app.zivo.example%s"' % EXPLAIN_PATH, faq)
            status, _, robots = self._text('/robots.txt')
            self.assertIn('Sitemap: https://zivo.example/sitemap.xml', robots)
            status, _, llms = self._text('/llms.txt')
            self.assertIn('https://zivo.example/privacy/', llms)
            # HTTPS forwarded proto + host header when no env override
        with mock.patch.dict(os.environ, {'ZIVO_PUBLIC_URL': '', 'ZIVO_APP_URL': ''}, clear=False):
            status, _, text = self._text('/site/', headers={'X-Forwarded-Proto': 'https'})
            self.assertEqual(status, 200)
            self.assertIn('<link rel="canonical" href="https://127.0.0.1:%d/site/">' % self.port, text)
            self.assertIn('href="https://127.0.0.1:%d%s"' % (self.port, EXPLAIN_PATH), text)
            status, _, home = self._text('/', headers={'Host': 'bad host!<script>'})
            self.assertEqual(status, 200)
            self.assertNotIn('bad host', home)
            self.assertIn('http://127.0.0.1:%d/' % self.port, home)

    def test_head_meta_and_llms_link_survive_html_structure(self):
        raw = (ROOT / 'web' / 'index.html').read_text(encoding='utf-8')
        head = raw.split('</head>', 1)[0]
        self.assertEqual(head.count('<title>'), 1)
        self.assertEqual(head.count('rel="canonical"'), 1)
        self.assertEqual(head.count('application/ld+json'), 1)
        self.assertIn('{{APP_BASE}}', head)
        self.assertNotIn('{{SITE_BASE}}', head)
        # JSON-LD in the source head is valid JSON once tokens are swapped.
        block = re.search(r'<script type="application/ld\+json">(.*?)</script>', head, re.S).group(1)
        data = json.loads(block.replace('{{APP_BASE}}', 'https://app.example'))
        types = [n.get('@type') for n in data['@graph']]
        self.assertEqual(types[:3], ['Organization', 'Person', 'WebSite'])
        self.assertEqual(types[3], ['WebApplication', 'SoftwareApplication'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
