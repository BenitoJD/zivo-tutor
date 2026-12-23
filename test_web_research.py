#!/usr/bin/env python3
"""Unit tests for web_research.py: keyless search ensemble, safe page fetching,
content extraction, evidence-brief curation and the JSON CLI contract.

No live network is used here: every HTTP call is mocked so the suite is fast and
deterministic. Live end-to-end behaviour is covered by the Pi smoke tests and QA.
"""
import base64
import datetime
import json
import os
import socket
import subprocess
import sys
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

import requests

import web_research as wr

ROOT = Path(__file__).resolve().parent
PYTHON = sys.executable
YEAR = str(datetime.date.today().year)


class FakeResponse:
    def __init__(self, status_code=200, content=b'', headers=None, json_data=None, chunks=None, text=None):
        self.status_code = status_code
        if isinstance(content, str):
            content = content.encode('utf-8')
        self.content = content
        if text is None:
            text = content.decode('utf-8', 'replace')
        self.text = text
        self.headers = requests.structures.CaseInsensitiveDict(headers or {})
        self._json = json_data
        self._chunks = chunks
        self.closed = False

    def json(self):
        if self._json is not None:
            return self._json
        return json.loads(self.text)

    def iter_content(self, chunk_size=65536):
        if self._chunks is not None:
            for chunk in self._chunks:
                yield chunk
        else:
            for i in range(0, len(self.content), chunk_size):
                yield self.content[i:i + chunk_size]

    def close(self):
        self.closed = True


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if not self.responses:
            raise RuntimeError('no fake response left for ' + url)
        nxt = self.responses.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        if callable(nxt):
            return nxt(url, kwargs)
        return nxt


PUBLIC_IPS = {
    'example.com': '93.184.216.34',
    'www.example.com': '93.184.216.34',
    'docs.example.org': '93.184.216.34',
    'python.org': '151.101.0.223',
    '127.0.0.1': '127.0.0.1',
    'localhost': '127.0.0.1',
    'private.example': '10.1.2.3',
    'linklocal.example': '169.254.10.2',
    'v6local.example': '::1',
    'bad.example': 'not-an-ip',
    'zero.example': '0.0.0.0',
    'multicast.example': '224.0.0.1',
    'shared.example': '100.64.0.9',
}


def fake_getaddrinfo(host, port, *args, **kwargs):
    if host not in PUBLIC_IPS:
        raise socket.gaierror('no such host')
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', (PUBLIC_IPS[host], port or 443))]


def fake_get(url_for):
    """Build a requests.get replacement from a callable (url, params) -> FakeResponse."""
    calls = []

    def _get(url, **kwargs):
        params = kwargs.get('params') or {}
        calls.append((url, params, kwargs))
        return url_for(url, params)

    _get.calls = calls
    return _get


class TextAndUrlTests(unittest.TestCase):
    def test_clean_text_unescapes_collapses_and_fixes_dashes(self):
        em = chr(0x2014)
        en = chr(0x2013)
        raw = '  Ice ' + em + ' floats\n\n\n  because ' + en + ' density\t\tis low  &amp; stable  '
        out = wr.clean_text(raw)
        self.assertNotIn(em, out)
        self.assertNotIn(en, out)
        self.assertIn('Ice - floats', out)
        self.assertIn('because - density is low & stable', out)
        self.assertEqual(out.count('\n\n\n'), 0)
        self.assertEqual(wr.clean_text(None), '')

    def test_strip_tags_removes_markup_and_keeps_words(self):
        self.assertEqual(wr.strip_tags('<b>Why</b> ice <i>floats</i> &amp; melts'), 'Why ice floats & melts')
        self.assertEqual(wr.strip_tags(None), '')

    def test_clean_result_url_drops_tracking_and_rejects_noise(self):
        url = wr._clean_result_url('https://www.example.org/a/b?utm_source=bing&id=7&gclid=xyz&ref_url=foo#part')
        self.assertEqual(url, 'https://www.example.org/a/b?id=7#part')
        self.assertEqual(wr._clean_result_url('https://www.bing.com/search?q=x'), '')
        self.assertEqual(wr._clean_result_url('https://support.microsoft.com/help'), '')
        self.assertEqual(wr._clean_result_url('//example.com/x'), '')
        self.assertEqual(wr._clean_result_url('javascript:alert(1)'), '')
        self.assertEqual(wr._clean_result_url('ftp://example.com/file'), '')
        self.assertEqual(wr._clean_result_url(''), '')
        self.assertEqual(wr._clean_result_url('https://example.com'), 'https://example.com/')

    def test_clean_result_url_unescapes_html_entities(self):
        self.assertEqual(wr._clean_result_url('https://example.com/a?x=1&amp;y=2'), 'https://example.com/a?x=1&y=2')

    def test_dedupe_key_ignores_www_trailing_slash_and_fragment_but_keeps_query(self):
        self.assertEqual(wr._dedupe_key('https://www.example.com/x/?q=1#f'), wr._dedupe_key('http://example.com/x?q=1'))
        self.assertNotEqual(wr._dedupe_key('https://example.com/x?q=1'), wr._dedupe_key('https://example.com/x?q=2'))
        self.assertNotEqual(wr._dedupe_key('https://example.com/x'), wr._dedupe_key('https://example.com/y'))
        self.assertEqual(wr._site_of('https://www.bbc.co.uk/news'), 'bbc.co.uk')
        self.assertEqual(wr._site_of('not a url'), '')

    def test_unwrap_bing_ck_link(self):
        target = 'https://example.org/article?utm_source=bing'
        token = 'a1' + base64.urlsafe_b64encode(target.encode()).decode().rstrip('=')
        href = 'https://www.bing.com/ck/a?!&amp;&amp;p=abc&amp;u=' + token + '&amp;ntb=1'
        self.assertEqual(wr._unwrap_bing_link(href), target)
        self.assertEqual(wr._unwrap_bing_link('https://example.org/direct'), 'https://example.org/direct')


class SearchEndpointTests(unittest.TestCase):
    def test_bing_rss_parses_items_and_cleans_fields(self):
        xml = (
            '<?xml version="1.0" encoding="utf-8"?><rss><channel><title>Bing</title>'
            '<item><title>Why <b>ice</b> floats</title>'
            '<link>https://www.example.com/ice?utm_source=bing&amp;id=4</link>'
            '<description>Density explains <b>ice</b> &amp; water.</description></item>'
            '<item><title></title><link>https://example.com/no-title</link></item>'
            '<item><title>Bad link</title><link>https://www.bing.com/redirect</link></item>'
            '</channel></rss>'
        )
        fake = fake_get(lambda url, params: FakeResponse(200, xml, {'Content-Type': 'text/xml'}))
        with mock.patch.object(wr.requests, 'get', fake):
            out = wr._bing_rss('why ice floats', count=5, cc='in')
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]['title'], 'Why ice floats')
        self.assertEqual(out[0]['url'], 'https://www.example.com/ice?id=4')
        self.assertEqual(out[0]['snippet'], 'Density explains ice & water.')
        self.assertEqual(out[0]['source'], 'bing')
        self.assertEqual(fake.calls[0][1]['format'], 'rss')
        self.assertEqual(fake.calls[0][1]['cc'], 'in')

    def test_bing_rss_raises_on_http_error(self):
        with mock.patch.object(wr.requests, 'get', return_value=FakeResponse(503, b'')):
            with self.assertRaises(RuntimeError):
                wr._bing_rss('anything')

    def test_bing_html_parses_algo_blocks_and_unwraps_links(self):
        target = 'https://example.org/article?utm_source=bing'
        token = 'a1' + base64.urlsafe_b64encode(target.encode()).decode().rstrip('=')
        html_doc = (
            '<html><body><ol>'
            '<li class="b_algo"><h2><a href="https://www.bing.com/ck/a?u=' + token + '&amp;ntb=1">Example <strong>Title</strong></a></h2>'
            '<div><p>Great <em>snippet</em> here.</p></div></li>'
            '<li class="b_algo"><h2><a href="https://docs.example.org/guide">Direct Guide</a></h2><p>Second snippet.</p></li>'
            '<li class="b_algo"><h2><a href="https://www.bing.com/internal">Bing internal</a></h2></li>'
            '</ol></body></html>'
        )
        fake = fake_get(lambda url, params: FakeResponse(200, html_doc))
        with mock.patch.object(wr.requests, 'get', fake):
            out = wr._bing_html('example query', cc='us')
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0]['title'], 'Example Title')
        self.assertEqual(out[0]['url'], 'https://example.org/article')
        self.assertEqual(out[0]['snippet'], 'Great snippet here.')
        self.assertEqual(out[1]['url'], 'https://docs.example.org/guide')
        self.assertEqual(fake.calls[0][1]['form'], 'QBLH')

    def test_wikipedia_search_builds_clean_urls(self):
        data = {'query': {'search': [
            {'title': 'Ice', 'snippet': 'Ice is <span class="searchmatch">water</span> frozen solid.'},
            {'title': 'Density (disambiguation)', 'snippet': 'Density may refer to'},
            {'title': '', 'snippet': 'ignored'},
        ]}}
        fake = fake_get(lambda url, params: FakeResponse(200, json_data=data))
        with mock.patch.object(wr.requests, 'get', fake):
            out = wr._wikipedia_search('why ice floats', count=4)
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0]['url'], 'https://en.wikipedia.org/wiki/Ice')
        self.assertEqual(out[0]['snippet'], 'Ice is water frozen solid.')
        self.assertEqual(out[0]['title'], 'Ice - Wikipedia')
        self.assertEqual(out[1]['url'], 'https://en.wikipedia.org/wiki/Density_(disambiguation)')
        self.assertEqual(out[0]['source'], 'wikipedia')
        self.assertIn('ZivoTutor', fake.calls[0][2]['headers']['User-Agent'])

    def test_wikipedia_search_raises_on_http_error(self):
        with mock.patch.object(wr.requests, 'get', return_value=FakeResponse(429, b'')):
            with self.assertRaises(RuntimeError):
                wr._wikipedia_search('x')

    def _searx_html(self, items):
        blocks = []
        for title, url, snippet in items:
            blocks.append(
                '<article class="result result-default"><h3><a class="result__a url_header" href="%s">%s</a></h3>'
                '<p class="result__snippet content">%s</p></article>' % (url, title, snippet)
            )
        return '<html><body><div id="results">' + ''.join(blocks) + '</div></body></html>'

    def test_searx_search_parses_results(self):
        html_doc = self._searx_html([
            ('Python <b>latest</b> version', 'https://python.org/downloads/?utm_source=searx', 'Official downloads page'),
            ('Status of Python versions', 'https://docs.example.org/status', 'Supported releases'),
        ])
        fake = fake_get(lambda url, params: FakeResponse(200, html_doc))
        with mock.patch.object(wr.requests, 'get', fake):
            out = wr._searx_search('python latest version', base_url='https://searx.example', count=5)
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0]['title'], 'Python latest version')
        self.assertEqual(out[0]['url'], 'https://python.org/downloads/')
        self.assertEqual(out[0]['snippet'], 'Official downloads page')
        self.assertEqual(out[0]['source'], 'searx')
        self.assertEqual(fake.calls[0][0], 'https://searx.example/search')

    def test_searx_search_falls_back_across_bases_and_raises_when_all_fail(self):
        html_doc = self._searx_html([('Result', 'https://example.com/a', 'Snip')])
        calls = []

        def responder(url, params):
            calls.append(url)
            if 'first.example' in url:
                return FakeResponse(502, b'')
            if 'second.example' in url:
                return FakeResponse(200, '<html><body>no results markup</body></html>')
            return FakeResponse(200, html_doc)

        with mock.patch.dict(os.environ, {'ZIVO_SEARX_BASES': 'https://first.example, https://second.example, https://third.example'}), \
             mock.patch.object(wr.requests, 'get', fake_get(responder)):
            out = wr._searx_search('query', count=3)
        self.assertEqual(len(out), 1)
        self.assertEqual(len(calls), 3)
        failed = []
        with mock.patch.object(wr.requests, 'get', fake_get(lambda url, params: (failed.append(url) or FakeResponse(500, b'')))):
            with self.assertRaises(RuntimeError):
                wr._searx_search('query', base_url='https://only.example')
        self.assertEqual(len(failed), 1)


class QueryPlanningTests(unittest.TestCase):
    def test_stable_query_is_unchanged(self):
        variants, bing_q = wr._prepare_queries('why does ice float on water')
        self.assertEqual(variants, ['why does ice float on water'])
        self.assertEqual(bing_q, 'why does ice float on water')

    def test_temporal_query_gets_current_year_and_cleaned_bing_variant(self):
        variants, bing_q = wr._prepare_queries('latest Node.js LTS version')
        self.assertEqual(variants[0], 'latest Node.js LTS version ' + YEAR)
        self.assertEqual(variants[1], 'Node.js LTS version ' + YEAR)
        self.assertEqual(bing_q, 'Node.js LTS version ' + YEAR)

    def test_temporal_query_with_explicit_year_not_duplicated(self):
        variants, bing_q = wr._prepare_queries('latest Node.js LTS version 2025')
        self.assertEqual(variants[0], 'latest Node.js LTS version 2025')
        self.assertEqual(variants[1], 'Node.js LTS version 2025')
        self.assertEqual(bing_q, 'Node.js LTS version 2025')
        self.assertEqual(bing_q.count('2025'), 1)

    def test_other_temporal_words_are_handled(self):
        _, bing_q = wr._prepare_queries('current prime minister of UK')
        self.assertEqual(bing_q, 'prime minister of UK ' + YEAR)
        variants, bing_q = wr._prepare_queries('latest iPhone release')
        self.assertIn('iPhone release', bing_q)
        self.assertTrue(bing_q.endswith(YEAR))
        self.assertEqual(len(variants), 2)
        _, only = wr._prepare_queries('latest')
        self.assertEqual(only, 'latest ' + YEAR)

    def test_coverage_ignores_temporal_words_and_uses_stems(self):
        terms = wr._query_for_coverage('latest ice floats')
        self.assertEqual(terms, ['ice', 'float'])
        self.assertEqual(wr._coverage(terms, {'title': 'Why ice floats', 'snippet': ''}), 1.0)
        self.assertEqual(wr._coverage(terms, {'title': 'Weather', 'snippet': 'rain'}), 0.0)
        self.assertEqual(wr._coverage([], {'title': 'x'}), 0.0)
        dated = wr._query_for_coverage('latest Node.js LTS version December 2026')
        self.assertEqual(dated, ['node', 'js', 'lts', 'version'])

    def test_coverage_weights_titles_above_snippets(self):
        terms = ['node', 'lts', 'version']
        title_strong = {'title': 'Node.js LTS release notes', 'snippet': 'version history'}
        snippet_only = {'title': 'Quickstart guide', 'snippet': 'node lts version install'}
        s_title = wr._coverage(terms, title_strong)
        s_snip = wr._coverage(terms, snippet_only)
        self.assertAlmostEqual(s_title, 0.55 * (2.0 / 3.0) + 0.45 * (1.0 / 3.0), places=6)
        self.assertAlmostEqual(s_snip, 0.45, places=6)
        self.assertGreater(s_title, s_snip)
        # With the same number of hits, a term in the title counts more than one in the snippet.
        a = wr._coverage(terms, {'title': 'Node LTS', 'snippet': 'version'})
        b = wr._coverage(terms, {'title': 'Guide', 'snippet': 'node lts'})
        self.assertGreater(a, b)
        self.assertEqual(wr._coverage(['ice'], {'title': '', 'snippet': 'ice floats'}), 1.0)

    def test_recency_bonus_only_for_temporal_queries(self):
        y = datetime.date.today().year

        def item(text, url='https://example.com/a'):
            return {'url': url, 'title': text}

        self.assertEqual(wr._recency_bonus(False, item('News %d' % y)), 0.0)
        self.assertEqual(wr._recency_bonus(True, item('undated page')), 0.0)
        self.assertEqual(wr._recency_bonus(True, item('%d launch' % y)), 0.6)
        self.assertEqual(wr._recency_bonus(True, item('News %d' % (y - 1))), 0.3)
        self.assertEqual(wr._recency_bonus(True, item('', 'https://example.com/%d/09/x' % y)), 0.6)
        self.assertLess(wr._recency_bonus(True, item('Old story', 'https://example.com/2012/05/x')), -0.5)
        self.assertGreaterEqual(wr._recency_bonus(True, item('Ancient page', 'https://example.com/1999/x')), -1.2)

    def test_generic_news_portal_detection(self):
        cnn_root = {'url': 'https://www.cnn.com/', 'title': 'Breaking News, Latest News and Videos | CNN'}
        cnn_world = {'url': 'https://www.bbc.com/news/world', 'title': 'World | Latest News & Updates | BBC News'}
        cnn_article = {'url': 'https://www.cnn.com/2026/12/17/tech/openai-launch/index.html',
                       'title': 'Breaking news: OpenAI launches a new model'}
        google_news_topic = {'url': 'https://news.google.com/topics/CAAqJggKIiBD', 'title': 'Google News - OpenAI'}
        self.assertTrue(wr._is_generic_news_portal(['openai', 'news'], cnn_root))
        self.assertTrue(wr._is_generic_news_portal(['openai', 'launch'], cnn_world))
        self.assertTrue(wr._is_generic_news_portal(['openai'], google_news_topic))
        self.assertFalse(wr._is_generic_news_portal(['openai', 'launch'], cnn_article))
        self.assertFalse(wr._is_generic_news_portal(['news'], cnn_root))
        self.assertFalse(wr._is_generic_news_portal(['ice', 'floats'], {'url': 'https://www.bbc.co.uk/news/science/ice', 'title': 'Why ice floats'}))


class EnsembleTests(unittest.TestCase):
    def _run(self, query, searx=None, bing_in=None, bing_us=None, bing_html=None, wiki=None, count=10):
        state = {'wiki': 0, 'bing_html': 0, 'bing': []}

        def f_searx(q, count=10, base_url=None):
            if isinstance(searx, Exception):
                raise searx
            return searx if searx is not None else []

        def f_bing(q, count=10, cc='in'):
            state['bing'].append((q, cc))
            val = bing_in if cc == 'in' else bing_us
            if isinstance(val, Exception):
                raise val
            return val if val is not None else []

        def f_html(q, count=10, cc='in'):
            state['bing_html'] += 1
            return bing_html if bing_html is not None else []

        def f_wiki(q, count=6):
            state['wiki'] += 1
            if isinstance(wiki, Exception):
                raise wiki
            return wiki if wiki is not None else []

        with mock.patch.object(wr, '_searx_search', side_effect=f_searx), \
             mock.patch.object(wr, '_bing_rss', side_effect=f_bing), \
             mock.patch.object(wr, '_bing_html', side_effect=f_html), \
             mock.patch.object(wr, '_wikipedia_search', side_effect=f_wiki):
            out, engine, errs = wr.search_web(query, count=count)
        return out, engine, errs, state

    def test_empty_query_returns_nothing(self):
        self.assertEqual(wr.search_web('   '), ([], 'none', ['empty query']))

    def test_ensemble_dedupes_scores_and_filters_noise(self):
        def hit(title, url, snippet=''):
            return {'title': title, 'url': url, 'snippet': snippet, 'source': 'x'}

        shared = hit('Why does ice float on water?', 'https://www.example.com/ice', 'Density of ice and water')
        searx = [
            shared,
            hit('Why does ice float? - WorldAtlas', 'https://www.example.org/float', 'Ice is less dense than water'),
            hit('Breaking News, Latest News and Videos | CNN', 'https://www.cnn.com/', 'Top stories'),
        ]
        bing_in = [
            hit('Why does ice float on water?', 'https://example.com/ice', 'Density explains floating ice'),
            hit('Science notes on ice density', 'https://docs.example.org/ice-density', 'Ice floats on liquid water'),
            hit('Ice floats explained by BBC', 'https://news.bbc.co.uk/ice', 'Why ice floats'),
            hit('Duplicate path one', 'https://docs.example.org/ice-density', 'dup'),
        ]
        bing_us = [
            hit('Why does ice float? - WorldAtlas', 'https://www.example.org/float', 'Ice floats because it is less dense'),
            hit('Unrelated cooking recipe', 'https://recipes.example.net/cake', 'Bake a cake'),
        ]
        out, engine, errs, state = self._run('why does ice float on water', searx=searx, bing_in=bing_in, bing_us=bing_us)
        urls = [r['url'] for r in out]
        self.assertEqual(len(urls), len(set(urls)))
        self.assertNotIn('https://www.cnn.com/', urls)
        self.assertNotIn('https://recipes.example.net/cake', urls)
        self.assertEqual(out[0]['url'], 'https://www.example.com/ice')
        self.assertAlmostEqual(out[0]['coverage'], 0.55 + 0.45 * (2.0 / 3.0), places=2)
        self.assertIn('searx', out[0]['source'])
        self.assertIn('bing', out[0]['source'])
        self.assertIn('bing', engine)
        self.assertIn('searx', engine)
        self.assertNotIn('wikipedia', engine)
        self.assertEqual(state['wiki'], 0)
        self.assertEqual(state['bing_html'], 0)
        for item in out:
            self.assertGreaterEqual(item['coverage'], 0.3)
            self.assertNotIn('cnn.com', item['url'])
            self.assertNotIn('recipes.example.net', item['url'])

    def test_per_domain_cap_and_wikipedia_cap(self):
        def hit(title, url, snippet='why ice floats density'):
            return {'title': title, 'url': url, 'snippet': snippet, 'source': 'x'}

        searx = [hit('Ice one', 'https://docs.example.org/a'), hit('Ice two', 'https://docs.example.org/b'),
                 hit('Ice three', 'https://docs.example.org/c'), hit('Ice four', 'https://docs.example.org/d')]
        out, _, _, _ = self._run('why ice floats density', searx=searx)
        self.assertEqual([r['url'] for r in out], ['https://docs.example.org/a', 'https://docs.example.org/b'])

        wiki = [hit('Ice %d - Wikipedia' % i, 'https://en.wikipedia.org/wiki/Ice_%d' % i) for i in range(4)]
        out_w, engine_w, _, state = self._run('why ice floats density', searx=searx[:1], bing_in=[hit('Ice b', 'https://www.example.com/b')], wiki=wiki)
        wiki_urls = [r['url'] for r in out_w if 'en.wikipedia.org' in r['url']]
        self.assertGreaterEqual(state['wiki'], 1)
        self.assertLessEqual(len(wiki_urls), 2)
        self.assertIn('wikipedia', engine_w)

    def test_bing_html_fallback_when_metasearch_and_rss_fail(self):
        html_hits = [
            {'title': 'Why ice floats explained', 'url': 'https://www.example.com/a', 'snippet': 'ice floats density', 'source': 'bing'},
            {'title': 'Ice floats science', 'url': 'https://www.example.org/b', 'snippet': 'ice floats water', 'source': 'bing'},
            {'title': 'Floating ice notes', 'url': 'https://docs.example.org/c', 'snippet': 'ice floats', 'source': 'bing'},
        ]
        out, engine, errs, state = self._run(
            'why ice floats', searx=RuntimeError('searx down'), bing_in=RuntimeError('rss down'), bing_us=[],
            bing_html=html_hits, wiki=RuntimeError('wiki down'),
        )
        self.assertEqual(state['bing_html'], 1)
        self.assertEqual(len(out), 3)
        self.assertIn('bing', engine)
        self.assertNotIn('searx', engine)
        self.assertTrue(any('searx' in e or 'rss' in e for e in errs))

    def test_wikipedia_fallback_when_few_results(self):
        one = {'title': 'Ice floats experiment', 'url': 'https://www.example.com/ice', 'snippet': 'ice floats density', 'source': 'bing'}
        wiki = [
            {'title': 'Ice - Wikipedia', 'url': 'https://en.wikipedia.org/wiki/Ice', 'snippet': 'Ice floats on water because density', 'source': 'wikipedia'},
            {'title': 'Density - Wikipedia', 'url': 'https://en.wikipedia.org/wiki/Density', 'snippet': 'density and floating objects', 'source': 'wikipedia'},
        ]
        out, engine, errs, state = self._run('why ice floats density', searx=RuntimeError('down'), bing_in=[one], bing_us=RuntimeError('down'), wiki=wiki)
        self.assertEqual(state['wiki'], 1)
        self.assertGreaterEqual(len(out), 2)
        self.assertIn('wikipedia', engine)
        self.assertEqual(engine.count('wikipedia'), 1)

    def test_no_results_reports_error(self):
        out, engine, errs, state = self._run('obscure query xyzzy', searx=RuntimeError('down'), bing_in=RuntimeError('down'),
                                             bing_us=RuntimeError('down'), wiki=RuntimeError('down'))
        self.assertEqual(out, [])
        self.assertEqual(engine, 'none')
        self.assertTrue(any('all candidates filtered' in e for e in errs))

    def test_temporal_query_passes_cleaned_variants_to_engines(self):
        seen = {'searx': [], 'bing': []}

        def f_searx(q, count=10, base_url=None):
            seen['searx'].append(q)
            return []

        def f_bing(q, count=10, cc='in'):
            seen['bing'].append((cc, q))
            return []

        with mock.patch.object(wr, '_searx_search', side_effect=f_searx), \
             mock.patch.object(wr, '_bing_rss', side_effect=f_bing), \
             mock.patch.object(wr, '_bing_html', side_effect=lambda *a, **k: []), \
             mock.patch.object(wr, '_wikipedia_search', side_effect=lambda *a, **k: []):
            wr.search_web('latest Node.js LTS version', count=5)
        self.assertIn('latest Node.js LTS version ' + YEAR, seen['searx'])
        self.assertIn('Node.js LTS version ' + YEAR, seen['searx'])
        self.assertEqual(len(seen['bing']), 3)
        self.assertIn(('in', 'Node.js LTS version ' + YEAR), seen['bing'])
        self.assertIn(('us', 'Node.js LTS version ' + YEAR), seen['bing'])
        self.assertIn(('in', 'latest Node.js LTS version ' + YEAR), seen['bing'])


class UrlSafetyTests(unittest.TestCase):
    def test_public_url_allowed(self):
        with mock.patch.object(wr.socket, 'getaddrinfo', side_effect=fake_getaddrinfo):
            self.assertEqual(wr.validate_public_url('https://example.com/page'), 'https://example.com/page')
            self.assertEqual(wr.validate_public_url('http://example.com:80/page'), 'http://example.com:80/page')
            self.assertEqual(wr.validate_public_url('https://example.com:443/page'), 'https://example.com:443/page')

    def test_unsafe_schemes_hosts_ports_and_credentials_blocked(self):
        cases = [
            'file:///etc/passwd', 'ftp://example.com/x', 'gopher://example.com', 'javascript:alert(1)',
            'http://localhost/admin', 'http://sub.localhost/x', 'http://printer.local/status', 'http://service.internal/x',
            'http://127.0.0.1/', 'http://user:pass@example.com/', 'https://example.com:8443/x',
            'http://private.example/', 'http://linklocal.example/', 'http://v6local.example/', 'http://zero.example/',
            'http://multicast.example/', 'http://shared.example/', 'http://bad.example/', 'http://unknown.example/',
            '', 'not a url', 'http:///missing-host',
        ]
        with mock.patch.object(wr.socket, 'getaddrinfo', side_effect=fake_getaddrinfo):
            for url in cases:
                with self.subTest(url=url):
                    with self.assertRaises(wr.UnsafeUrl):
                        wr.validate_public_url(url)

    def test_mixed_public_and_private_dns_answers_are_blocked(self):
        def mixed(host, port, *a, **k):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', port or 443)),
                    (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('10.0.0.7', port or 443))]

        with mock.patch.object(wr.socket, 'getaddrinfo', side_effect=mixed):
            with self.assertRaises(wr.UnsafeUrl):
                wr.validate_public_url('https://example.com/')


ARTICLE_HTML = '''<!DOCTYPE html><html><head><title>Why does ice float on water?</title>
<meta name="description" content="A short explanation of ice density."></head>
<body><nav><a href="/">Home</a><a href="/about">About</a></nav>
<article><h1>Why does ice float on water?</h1>
<p>Ice floats on liquid water because water expands when it freezes. Hydrogen bonds lock water molecules into an open hexagonal lattice, which takes up more space than liquid water.</p>
<p>Because the same mass occupies a larger volume, solid ice has a lower density than liquid water, about 0.917 grams per cubic centimeter compared with 1.0 for liquid water at four degrees Celsius.</p>
<p>Archimedes principle then explains the rest: an object floats when it displaces a mass of fluid equal to its own mass, so most of an iceberg stays below the surface.</p>
</article><footer>Copyright example</footer><script>var secret = "do not include";</script></body></html>'''


class ExtractionTests(unittest.TestCase):
    def test_extract_html_uses_trafilatura_metadata(self):
        payload = {'title': 'Extracted Title', 'date': '2026-01-02', 'sitename': 'Example Site',
                   'text': 'Main extracted body about ice density and floating.'}
        with mock.patch('trafilatura.extract', return_value=json.dumps(payload)) as ex:
            res = wr._extract_html(b'<html></html>', 'text/html; charset=utf-8', 'https://example.com/x', 'Fallback')
        self.assertEqual(ex.call_args.kwargs.get('output_format'), 'json')
        self.assertEqual(res['title'], 'Extracted Title')
        self.assertEqual(res['published'], '2026-01-02')
        self.assertEqual(res['sitename'], 'Example Site')
        self.assertIn('Main extracted body', res['text'])

    def test_extract_html_falls_back_to_plain_parser(self):
        with mock.patch('trafilatura.extract', return_value=None):
            res = wr._extract_html(ARTICLE_HTML.encode('utf-8'), 'text/html', 'https://example.com/ice', 'Search title')
        self.assertEqual(res['title'], 'Why does ice float on water?')
        self.assertIn('open hexagonal lattice', res['text'])
        self.assertIn('Archimedes principle', res['text'])
        self.assertNotIn('do not include', res['text'])
        self.assertNotIn('Home', res['text'])

    def test_extract_html_real_trafilatura_on_article(self):
        res = wr._extract_html(ARTICLE_HTML.encode('utf-8'), 'text/html', 'https://example.com/ice', 'Search title')
        self.assertIn('open hexagonal lattice', res['text'])
        self.assertGreater(len(res['text']), 200)
        self.assertNotIn('do not include', res['text'])
        self.assertNotIn(chr(0x2014), res['text'])

    def test_extract_html_handles_tiny_or_broken_pages(self):
        with mock.patch('trafilatura.extract', return_value=None):
            res = wr._extract_html(b'<html><head><title>Tiny</title></head><body><p>Too little.</p></body></html>', 'text/html', 'https://example.com/tiny', 'Fallback')
        self.assertEqual(res['title'], 'Tiny')
        self.assertIn('Too little.', res['text'])
        res2 = wr._extract_html(b'', '', 'https://example.com/none', 'Fallback Title')
        self.assertEqual(res2['title'], 'Fallback Title')
        self.assertEqual(res2['text'], '')

    def test_extract_bytes_dispatches_by_content_type(self):
        html_res = wr._extract_bytes(ARTICLE_HTML.encode('utf-8'), 'text/html; charset=utf-8', 'https://example.com/ice')
        self.assertEqual(html_res['format'], 'html')
        self.assertIn('open hexagonal lattice', html_res['text'])

        plain = wr._extract_bytes(b'Line one title\nSecond line of text.', 'text/plain', 'https://example.com/notes.txt')
        self.assertEqual(plain['format'], 'text')
        self.assertEqual(plain['title'], 'Line one title')
        self.assertIn('Second line', plain['text'])

        pdf = {'ok': True, 'text': 'PDF body about floating ice.', 'title': 'Ice PDF'}
        with mock.patch('file_ingest.extract_text', return_value=pdf) as ex:
            res = wr._extract_bytes(b'%PDF-1.4 fake', 'application/pdf', 'https://example.com/report.pdf')
        self.assertEqual(res['format'], 'pdf')
        self.assertEqual(res['title'], 'Ice PDF')
        self.assertEqual(res['text'], 'PDF body about floating ice.')
        self.assertEqual(ex.call_args[0][0], 'report.pdf')

        pdf_fail = {'ok': False, 'error': 'encrypted'}
        with mock.patch('file_ingest.extract_text', return_value=pdf_fail):
            res_fail = wr._extract_bytes(b'%PDF', 'application/pdf', 'https://example.com/x.pdf')
        self.assertEqual(res_fail['text'], '')
        self.assertEqual(res_fail['error'], 'encrypted')

        docx = {'ok': True, 'text': 'DOCX text about density.', 'title': 'Doc'}
        with mock.patch('file_ingest.extract_text', return_value=docx):
            res_docx = wr._extract_bytes(b'PK fake', 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
                                         'https://example.com/a.docx')
        self.assertEqual(res_docx['format'], 'docx')
        self.assertEqual(res_docx['text'], 'DOCX text about density.')

        binary = wr._extract_bytes(b'\x89PNG\r\n', 'image/png', 'https://example.com/pic.png')
        self.assertEqual(binary['text'], '')
        self.assertIn('unsupported content type', binary['error'])

    def test_page_excerpt_keeps_short_text_and_ranks_long_text(self):
        self.assertEqual(wr._page_excerpt('ice', 'short text', 500), ('short text', False))
        long_text = '\n\n'.join(['Paragraph %d about routine office matters and schedules. ' % i * 12 for i in range(1, 30)])
        long_text += '\n\nThe glacier terminus calves icebergs that float south because ice density is lower than seawater density.'
        excerpt, was_excerpted = wr._page_excerpt('why do icebergs float in seawater density', long_text, 1200)
        self.assertTrue(was_excerpted)
        self.assertLessEqual(len(excerpt), 1200)
        self.assertIn('icebergs', excerpt)


class FetchUrlTests(unittest.TestCase):
    def _fetch(self, url, responses, **kwargs):
        sess = FakeSession(responses)
        with mock.patch.object(wr.socket, 'getaddrinfo', side_effect=fake_getaddrinfo):
            res = wr.fetch_url(url, query='ice floats', session=sess, **kwargs)
        return res, sess

    def test_fetches_and_extracts_html_page(self):
        resp = FakeResponse(200, ARTICLE_HTML, {'Content-Type': 'text/html; charset=utf-8'})
        res, sess = self._fetch('https://example.com/ice', [resp])
        self.assertTrue(res['ok'], res)
        self.assertEqual(res['final_url'], 'https://example.com/ice')
        self.assertEqual(res['url'], 'https://example.com/ice')
        self.assertEqual(res['format'], 'html')
        self.assertIn('open hexagonal lattice', res['text'])
        self.assertEqual(res['site'], 'example.com')
        self.assertGreater(res['chars'], 200)
        self.assertTrue(resp.closed)
        self.assertFalse(sess.calls[0][1]['allow_redirects'])

    def test_follows_safe_redirect_and_returns_final_url(self):
        r1 = FakeResponse(301, b'', {'Location': 'https://docs.example.org/final-article'})
        r2 = FakeResponse(200, ARTICLE_HTML, {'Content-Type': 'text/html'})
        res, sess = self._fetch('https://example.com/start', [r1, r2])
        self.assertTrue(res['ok'], res)
        self.assertEqual(res['url'], 'https://example.com/start')
        self.assertEqual(res['final_url'], 'https://docs.example.org/final-article')
        self.assertEqual(res['site'], 'docs.example.org')
        self.assertEqual(len(sess.calls), 2)
        self.assertTrue(r1.closed)

    def test_redirect_to_private_address_is_blocked(self):
        cases = ['http://127.0.0.1/secret', 'http://localhost/admin', 'http://10.0.0.5/', 'file:///etc/passwd']
        for target in cases:
            with self.subTest(target=target):
                r1 = FakeResponse(302, b'', {'Location': target})
                res, sess = self._fetch('https://example.com/start', [r1])
                self.assertFalse(res['ok'])
                self.assertIn('unsafe URL', res['error'])
                self.assertEqual(len(sess.calls), 1)

    def test_too_many_redirects_fails_closed(self):
        responses = [FakeResponse(302, b'', {'Location': 'https://example.com/hop%d' % i}) for i in range(8)]
        res, sess = self._fetch('https://example.com/start', responses)
        self.assertFalse(res['ok'])
        self.assertEqual(res['error'], 'too many redirects')
        self.assertEqual(len(sess.calls), wr.MAX_REDIRECTS + 1)

    def test_http_errors_and_bad_urls_return_errors(self):
        res, _ = self._fetch('https://example.com/missing', [FakeResponse(404, b'nope', {'Content-Type': 'text/html'})])
        self.assertFalse(res['ok'])
        self.assertEqual(res['error'], 'HTTP 404')
        res2, sess2 = self._fetch('http://127.0.0.1/', [])
        self.assertFalse(res2['ok'])
        self.assertIn('unsafe URL', res2['error'])
        self.assertEqual(sess2.calls, [])

    def test_unsupported_content_type_and_network_errors(self):
        res, _ = self._fetch('https://example.com/image.png', [FakeResponse(200, b'\x89PNG', {'Content-Type': 'image/png'})])
        self.assertFalse(res['ok'])
        self.assertIn('unsupported content type', res['error'])
        res2, _ = self._fetch('https://example.com/timeout', [requests.Timeout('slow')])
        self.assertFalse(res2['ok'])
        self.assertEqual(res2['error'], 'timed out')
        res3, _ = self._fetch('https://example.com/down', [requests.ConnectionError('remote closed')])
        self.assertFalse(res3['ok'])
        self.assertIn('remote closed', res3['error'])

    def test_size_cap_and_little_text_handling(self):
        chunks = [b'<html><body><article><p>' + (b'Ice floats because density is lower. ' * 40) + b'</p></article></body></html>', b'x' * 5000]
        resp = FakeResponse(200, headers={'Content-Type': 'text/html'}, chunks=chunks)
        res, _ = self._fetch('https://example.com/big', [resp], max_bytes=1500)
        self.assertTrue(res['ok'], res)
        self.assertLessEqual(len(res['text']), 180000)
        tiny = FakeResponse(200, b'<html><body><p>Hi</p></body></html>', {'Content-Type': 'text/html'})
        res_tiny, _ = self._fetch('https://example.com/tiny', [tiny])
        self.assertFalse(res_tiny['ok'])
        self.assertIn('too little readable text', res_tiny['error'])


class ResearchTests(unittest.TestCase):
    def _run(self, query='', urls=None, results=None, engine='bing+searx', errors=None, pages=None, **kwargs):
        pages = pages or {}
        fetched_calls = []

        def fake_fetch(url, query='', **kw):
            fetched_calls.append(url)
            page = pages.get(url)
            if isinstance(page, Exception):
                raise page
            if page is not None:
                return dict(page)
            return {'ok': False, 'url': url, 'error': 'HTTP 403'}

        with mock.patch.object(wr, 'search_web', return_value=(results or [], engine, errors or [])) as sw, \
             mock.patch.object(wr, 'fetch_url', side_effect=fake_fetch), \
             mock.patch.object(wr, 'TODAY', return_value='2026-12-17'):
            out = wr.research(query=query, urls=urls, **kwargs)
        out['_search_web'] = sw
        out['_fetched'] = fetched_calls
        return out

    def _hit(self, title, url, snippet=''):
        return {'title': title, 'url': url, 'snippet': snippet, 'source': 'bing+searx'}

    def _page(self, url, title='Page title', text=None, chars=None):
        if text is None:
            text = ('Ice floats because water expands when it freezes and forms an open lattice. ' * 6).strip()
        return {'ok': True, 'url': url, 'final_url': url, 'title': title, 'site': wr._site_of(url),
                'published': '2026-01-01', 'format': 'html', 'text': text, 'chars': chars or len(text), 'elapsed': 0.2}

    def test_search_reads_pages_and_builds_cited_brief(self):
        results = [self._hit('Ice floats explained', 'https://www.example.com/ice', 'Density explains why ice floats'),
                   self._hit('Live Science ice', 'https://www.example.org/ice', 'Ice is less dense than water')]
        pages = {'https://www.example.com/ice': self._page('https://www.example.com/ice', 'Why ice floats'),
                 'https://www.example.org/ice': self._page('https://www.example.org/ice', 'Ice density facts')}
        out = self._run(query='why does ice float on water', results=results, pages=pages, max_pages=2)
        self.assertTrue(out['ok'])
        self.assertEqual(out['pages_read'], 2)
        self.assertEqual([s['n'] for s in out['sources']], [1, 2])
        self.assertEqual(out['sources'][0]['url'], 'https://www.example.com/ice')
        self.assertEqual(out['sources'][0]['title'], 'Why ice floats')
        self.assertTrue(out['sources'][0]['fetched'])
        self.assertFalse(out['sources'][0]['excerpted'])
        self.assertIn('Web research for: "why does ice float on water"', out['context'])
        self.assertIn('Read 2 web pages.', out['context'])
        self.assertIn('[Source 1] Why ice floats', out['context'])
        self.assertIn('URL: https://www.example.com/ice', out['context'])
        self.assertIn('Today: 2026-12-17', out['context'])
        self.assertIn('never invent facts or URLs', out['context'])
        self.assertEqual(out['engine'], 'bing+searx')
        self.assertEqual(out['_search_web'].call_args[0][0], 'why does ice float on water')

    def test_skips_failed_pages_and_fetches_spares(self):
        results = [self._hit('Result %d' % i, 'https://site%d.example.com/p' % i) for i in range(1, 9)]
        pages = {'https://site3.example.com/p': self._page('https://site3.example.com/p', 'Third works'),
                 'https://site5.example.com/p': self._page('https://site5.example.com/p', 'Fifth works'),
                 'https://site6.example.com/p': self._page('https://site6.example.com/p', 'Sixth works')}
        out = self._run(query='ice floats density', results=results, pages=pages, max_pages=2)
        self.assertTrue(out['ok'])
        self.assertEqual(out['pages_read'], 2)
        self.assertEqual([s['url'] for s in out['sources']], ['https://site3.example.com/p', 'https://site5.example.com/p'])
        self.assertLessEqual(len(out['_fetched']), 2 + wr.CANDIDATE_EXTRA)
        self.assertTrue(out['errors'])
        self.assertTrue(any('HTTP 403' in e for e in out['errors']))

    def test_snippets_only_when_every_page_fails(self):
        results = [self._hit('Blocked one', 'https://www.example.com/a', 'Snippet about ice floating density'),
                   self._hit('', 'https://www.example.org/b', 'Another snippet about floating ice'),
                   {'title': '', 'url': 'https://docs.example.org/c', 'snippet': '', 'source': 'bing'}]
        out = self._run(query='why ice floats', results=results, pages={}, max_pages=3)
        self.assertTrue(out['ok'])
        self.assertTrue(out.get('snippets_only'))
        self.assertEqual(out['pages_read'], 0)
        self.assertEqual([s['n'] for s in out['sources']], [1, 2])
        self.assertFalse(out['sources'][0]['fetched'])
        self.assertIn('Pages read: 0', out['context'])
        self.assertIn('Search snippet: Snippet about ice floating', out['context'])
        self.assertIn('[Source 2]', out['context'])
        self.assertNotIn('[Source 3]', out['context'])

    def test_no_results_returns_error(self):
        out = self._run(query='xyzzy nothing', results=[], engine='none', errors=['searx: down'])
        self.assertFalse(out['ok'])
        self.assertIn('No web results found', out['error'])
        self.assertIn('searx: down', out['error'])
        self.assertEqual(out['sources'], [])
        self.assertEqual(out['context'], '')

    def test_direct_urls_only_skip_search(self):
        page = self._page('https://docs.example.org/guide', 'Guide title', text='Density and buoyancy explained in this guide. ' * 8)
        out = self._run(query='', urls=['https://docs.example.org/guide?utm_source=newsletter', 'ftp://bad'], results=[], pages={'https://docs.example.org/guide': page}, max_pages=3)
        self.assertTrue(out['ok'])
        out['_search_web'].assert_not_called()
        self.assertEqual(out['engine'], 'direct')
        self.assertEqual(out['pages_read'], 1)
        self.assertEqual(out['sources'][0]['url'], 'https://docs.example.org/guide')
        self.assertIn('Web research for: "(direct URLs)"', out['context'])

    def test_direct_urls_and_query_merge_and_dedupe(self):
        page = lambda u: self._page(u, 'Title ' + u[-5:], text='Ice floats on water because density is lower. ' * 8)
        results = [self._hit('Duplicate direct', 'https://www.docs.example.org/guide', 'ice floats'),
                   self._hit('Search only', 'https://www.example.com/search-hit', 'ice floats density'),
                   self._hit('Second same domain', 'https://www.example.com/second', 'ice floats density'),
                   self._hit('Third same domain', 'https://www.example.com/third', 'ice floats density')]
        pages = {'https://docs.example.org/guide': page('https://docs.example.org/guide'),
                 'https://www.example.com/search-hit': page('https://www.example.com/search-hit'),
                 'https://www.example.com/second': page('https://www.example.com/second')}
        out = self._run(query='why ice floats', urls=['https://docs.example.org/guide'], results=results, pages=pages, max_pages=6)
        self.assertTrue(out['ok'])
        self.assertEqual(out['_fetched'][0], 'https://docs.example.org/guide')
        self.assertEqual(out['_fetched'].count('https://docs.example.org/guide'), 1)
        self.assertNotIn('https://www.example.com/third', out['_fetched'])
        self.assertEqual(out['pages_read'], 3)

    def test_budget_is_respected_and_header_matches_sources(self):
        results = [self._hit('Long page %d' % i, 'https://site%d.example.com/p' % i) for i in range(1, 5)]
        long_text = '\n\n'.join(['Paragraph %d covers glaciers, sea ice and ocean density in detail. ' % i * 20 for i in range(1, 30)])
        pages = {r['url']: self._page(r['url'], 'Long page', text=long_text) for r in results}
        out = self._run(query='glaciers sea ice density', results=results, pages=pages, max_pages=4, total_chars=5000)
        self.assertTrue(out['ok'])
        self.assertLessEqual(len(out['context']), 5000)
        self.assertEqual(out['pages_read'], len(out['sources']))
        self.assertIn('Read %d web page' % len(out['sources']), out['context'])
        self.assertTrue(any(s['excerpted'] for s in out['sources']))
        self.assertIn('[Excerpt 1 of', out['context'])
        self.assertIn('glaciers', out['context'])

    def test_max_pages_and_total_chars_are_clamped(self):
        results = [self._hit('Page %d' % i, 'https://site%d.example.com/p' % i) for i in range(1, 12)]
        pages = {r['url']: self._page(r['url'], 'Page') for r in results[:1]}
        out = self._run(query='ice floats', results=results, pages=pages, max_pages=99, total_chars=10)
        self.assertTrue(out['ok'])
        self.assertLessEqual(len(out['_fetched']), 8 + wr.CANDIDATE_EXTRA)
        self.assertEqual(out['pages_read'], 1)
        self.assertGreaterEqual(len(out['context']), 300)
        self.assertLessEqual(len(out['context']), 4300)


class CliTests(unittest.TestCase):
    def _cli(self, payload, argv_style=False, stdin_text=None):
        raw = payload if isinstance(payload, str) else json.dumps(payload)
        import contextlib
        import io
        buf = io.StringIO()
        argv = ['web_research.py', raw] if argv_style else ['web_research.py']
        fake_stdin = io.StringIO(raw if stdin_text is None else stdin_text)
        with mock.patch.object(sys, 'argv', argv), mock.patch.object(sys, 'stdin', fake_stdin), contextlib.redirect_stdout(buf):
            rc = wr._cli()
        self.assertEqual(rc, 0)
        return json.loads(buf.getvalue().strip().splitlines()[-1])

    def test_cli_returns_research_json(self):
        fake_out = {'ok': True, 'query': 'ice floats', 'engine': 'bing+searx', 'queries': ['ice floats'],
                    'sources': [{'n': 1, 'title': 'Ice', 'url': 'https://example.com/ice', 'site': 'example.com'}],
                    'context': 'Web research for: "ice floats"', 'pages_read': 1, 'elapsed': 0.1}
        with mock.patch.object(wr, 'research', return_value=fake_out) as rs:
            out = self._cli({'action': 'research', 'query': 'ice floats', 'urls': ['https://example.com/ice'], 'max_pages': 3})
        self.assertTrue(out['ok'])
        self.assertEqual(out['sources'][0]['url'], 'https://example.com/ice')
        kwargs = rs.call_args.kwargs
        self.assertEqual(kwargs['query'], 'ice floats')
        self.assertEqual(kwargs['urls'], ['https://example.com/ice'])
        self.assertEqual(kwargs['max_pages'], 3)

    def test_cli_accepts_argv_json_and_reports_errors(self):
        fake_out = {'ok': True, 'query': 'q', 'engine': 'direct', 'sources': [], 'context': '', 'pages_read': 0}
        with mock.patch.object(wr, 'research', return_value=fake_out):
            out = self._cli({'query': 'q'}, argv_style=True)
        self.assertTrue(out['ok'])
        bad = self._cli('{not json')
        self.assertFalse(bad['ok'])
        self.assertEqual(bad['sources'], [])
        unknown = self._cli({'action': 'delete_everything'})
        self.assertFalse(unknown['ok'])
        self.assertIn('unknown action', unknown['error'])
        r = subprocess.run([PYTHON, str(ROOT / 'web_research.py'), '{not json'], capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 0)
        self.assertFalse(json.loads(r.stdout)['ok'])

    def test_cli_uses_stdin_by_default(self):
        fake_out = {'ok': True, 'query': '', 'sources': [], 'context': ''}
        with mock.patch.object(wr, 'research', return_value=fake_out) as rs:
            out = self._cli({'query': '', 'urls': ['https://example.com/a']})
        self.assertTrue(out['ok'])
        self.assertEqual(rs.call_args.kwargs['urls'], ['https://example.com/a'])


class NoMcpGuardTests(unittest.TestCase):
    def test_module_needs_no_api_key_or_mcp(self):
        src = (ROOT / 'web_research.py').read_text(encoding='utf-8').lower()
        import_lines = '\n'.join(line.strip() for line in src.splitlines() if line.strip().startswith(('import ', 'from ')))
        for banned in ('mcp', 'openai', 'anthropic', 'serpapi', 'tavily', 'exa', 'google', 'brave'):
            self.assertNotIn(banned, import_lines, banned)
        for banned in ('serpapi', 'brave_search', 'googleapis.com/customsearch', 'api_key', 'tavily', 'exa_py', 'bing_api', 'anthropic', 'openai'):
            self.assertNotIn(banned, src, banned)
        self.assertIn('bing.com/search', src)
        self.assertIn('en.wikipedia.org/w/api.php', src)
        self.assertIn('trafilatura', src)


if __name__ == '__main__':
    unittest.main(verbosity=2)
