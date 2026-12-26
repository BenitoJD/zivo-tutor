#!/usr/bin/env python3
"""Tests for the free, keyless Zivo Blog image search (Openverse and Wikimedia Commons)."""
from __future__ import annotations

import hashlib
import unittest
import urllib.parse
from unittest import mock

import blog_images


def fake_safe_url(url):
    raw = str(url or '').strip()
    try:
        parts = urllib.parse.urlsplit(raw)
    except Exception:
        return ''
    if parts.scheme not in ('http', 'https') or not parts.netloc:
        return ''
    host = (parts.hostname or '').lower()
    if host in ('localhost', '127.0.0.1', '::1') or host.endswith('.local') or host.startswith('10.'):
        return ''
    return raw


class FakeResponse:
    def __init__(self, status_code=200, json_data=None, content=b'', headers=None):
        self.status_code = status_code
        self._json = json_data
        self.content = content
        self.headers = headers or {}
        self.closed = False

    def json(self):
        if self._json is None:
            raise ValueError('no JSON body')
        return self._json

    def iter_content(self, chunk_size=65536):
        data = self.content or b''
        for i in range(0, len(data), max(1, int(chunk_size))):
            yield data[i:i + chunk_size]

    def close(self):
        self.closed = True


JPEG_BYTES = b'\xff\xd8\xff\xe0' + b'z' * 2500


class BlogImageSearchTests(unittest.TestCase):
    def setUp(self):
        self.safe_patch = mock.patch.object(blog_images, 'safe_public_url', side_effect=fake_safe_url)
        self.safe_patch.start()

    def tearDown(self):
        self.safe_patch.stop()

    def test_openverse_search_filters_and_downloads_free_photo(self):
        calls = []

        def fake_get(url, **kwargs):
            calls.append((url, kwargs))
            if url == blog_images.OPENVERSE_API_URL:
                params = kwargs.get('params') or {}
                self.assertIn('cc0', params.get('license', ''))
                self.assertIn('pdm', params.get('license', ''))
                return FakeResponse(json_data={'results': [
                    {'title': 'Study desk with open notebook', 'license': 'by', 'url': 'https://images.example.org/by.jpg',
                     'width': 1600, 'height': 1000, 'filetype': 'jpg', 'provider': 'flickr'},
                    {'title': 'Study desk sticker illustration', 'license': 'cc0', 'license_version': '1.0',
                     'url': 'https://images.example.org/sticker.jpg', 'width': 1600, 'height': 1000,
                     'filetype': 'jpg', 'provider': 'flickr'},
                    {'title': 'Study desk vector', 'license': 'cc0', 'url': 'https://images.example.org/good.svg',
                     'filetype': 'svg', 'provider': 'flickr'},
                    {'title': 'Study desk local image', 'license': 'cc0',
                     'url': 'http://127.0.0.1/secret.jpg', 'width': 1600, 'height': 1000,
                     'filetype': 'jpg', 'provider': 'flickr'},
                    {'title': 'Student writing notes at a study desk', 'description': 'student notes study desk',
                     'license': 'cc0', 'license_version': '1.0', 'filetype': 'jpg', 'width': 1600, 'height': 1000,
                     'creator': 'Alex Photographer', 'provider': 'flickr',
                     'url': 'https://images.example.org/good.jpg',
                     'foreign_landing_url': 'https://www.example.org/photo/good',
                     'tags': [{'name': 'study'}, {'name': 'desk'}]},
                ]})
            if url == 'https://images.example.org/good.jpg':
                return FakeResponse(content=JPEG_BYTES, headers={'content-type': 'image/jpeg',
                                                                  'content-length': str(len(JPEG_BYTES))})
            raise AssertionError('unexpected URL: ' + url)

        with mock.patch.object(blog_images.requests, 'get', side_effect=fake_get):
            cand = blog_images.search_openverse(
                'student writing notes at a study desk', prefix='hero', alt='Student notes',
                caption='A study desk', excluded_urls=set(), excluded_hashes=set())
        self.assertIsNotNone(cand)
        self.assertEqual(cand['mime'], 'image/jpeg')
        self.assertEqual(cand['license'], 'CC0 1.0')
        self.assertEqual(cand['credit'], 'Alex Photographer / flickr')
        self.assertEqual(cand['source_url'], 'https://www.example.org/photo/good')
        self.assertEqual(cand['provider'], 'openverse')
        self.assertEqual(cand['width'], 1600)
        self.assertEqual(cand['height'], 1000)
        self.assertEqual(cand['content_hash'], hashlib.sha256(JPEG_BYTES).hexdigest())
        self.assertTrue(cand['filename'].startswith('hero-'))
        self.assertTrue(cand['filename'].endswith('.jpg'))
        self.assertEqual(cand['buffer'], JPEG_BYTES)
        self.assertEqual(cand['alt'], 'Student notes')
        self.assertEqual(cand['caption'], 'A study desk')
        self.assertGreaterEqual(len(calls), 2)

    def test_openverse_skips_used_hash_and_returns_next_photo(self):
        def fake_get(url, **kwargs):
            if url == blog_images.OPENVERSE_API_URL:
                return FakeResponse(json_data={'results': [
                    {'title': 'Study desk notes photo', 'license': 'cc0', 'license_version': '1.0',
                     'url': 'https://images.example.org/one.jpg', 'foreign_landing_url': 'https://www.example.org/one',
                     'filetype': 'jpg', 'width': 1600, 'height': 1000, 'provider': 'flickr'},
                    {'title': 'Study desk notebook photo', 'license': 'pdm', 'license_version': '1.0',
                     'url': 'https://images.example.org/two.jpg', 'foreign_landing_url': 'https://www.example.org/two',
                     'filetype': 'jpg', 'width': 1600, 'height': 1000, 'provider': 'flickr'},
                ]})
            if url.endswith('one.jpg'):
                return FakeResponse(content=JPEG_BYTES, headers={'content-type': 'image/jpeg'})
            if url.endswith('two.jpg'):
                return FakeResponse(content=JPEG_BYTES + b'2', headers={'content-type': 'image/jpeg'})
            raise AssertionError(url)

        used_hash = hashlib.sha256(JPEG_BYTES).hexdigest()
        with mock.patch.object(blog_images.requests, 'get', side_effect=fake_get):
            cand = blog_images.search_openverse('study desk notes', prefix='hero', alt='alt', caption='cap',
                                                excluded_urls=set(), excluded_hashes={used_hash})
        self.assertIsNotNone(cand)
        self.assertEqual(cand['source_url'], 'https://www.example.org/two')
        self.assertEqual(cand['license'], 'Public Domain Mark')
        self.assertNotEqual(cand['content_hash'], used_hash)

    def test_openverse_rate_limit_returns_none(self):
        with mock.patch.object(blog_images.requests, 'get', return_value=FakeResponse(status_code=429)):
            self.assertIsNone(blog_images.search_openverse('study desk', prefix='hero', alt='alt', caption='cap'))

    def test_wikimedia_search_filters_licenses_and_uses_thumbnail(self):
        requested = []

        def fake_get(url, **kwargs):
            requested.append((url, kwargs))
            if url == blog_images.WIKIMEDIA_API_URL:
                params = kwargs.get('params') or {}
                self.assertIn('filetype:bitmap', params.get('gsrsearch', ''))
                return FakeResponse(json_data={'query': {'pages': {
                    '1': {'title': 'File:Good students.jpg', 'imageinfo': [{
                        'mime': 'image/jpeg', 'width': 3000, 'height': 2000,
                        'thumburl': 'https://upload.wikimedia.org/good-1600.jpg',
                        'url': 'https://upload.wikimedia.org/good-full.jpg',
                        'descriptionurl': 'https://commons.wikimedia.org/wiki/File:Good_students.jpg',
                        'extmetadata': {
                            'LicenseShortName': {'value': 'Public domain'},
                            'Artist': {'value': '<a href="x">Jane Photographer</a>'},
                            'ImageDescription': {'value': 'Students writing notes at a study desk'},
                        },
                    }]},
                    '2': {'title': 'File:By-sa students.jpg', 'imageinfo': [{
                        'mime': 'image/jpeg', 'width': 3000, 'height': 2000,
                        'thumburl': 'https://upload.wikimedia.org/by-sa.jpg',
                        'descriptionurl': 'https://commons.wikimedia.org/wiki/File:By-sa_students.jpg',
                        'extmetadata': {'LicenseShortName': {'value': 'CC BY-SA 4.0'},
                                        'ImageDescription': {'value': 'Students study desk'}},
                    }]},
                    '3': {'title': 'File:Sticker.jpg', 'imageinfo': [{
                        'mime': 'image/png', 'width': 500, 'height': 500,
                        'thumburl': 'https://upload.wikimedia.org/sticker.png',
                        'descriptionurl': 'https://commons.wikimedia.org/wiki/File:Sticker.jpg',
                        'extmetadata': {'LicenseShortName': {'value': 'CC0'},
                                        'ImageDescription': {'value': 'Study desk sticker illustration'}},
                    }]},
                }}})
            if url == 'https://upload.wikimedia.org/good-1600.jpg':
                return FakeResponse(content=JPEG_BYTES, headers={'content-type': 'image/jpeg'})
            raise AssertionError('unexpected fetch: ' + url)

        with mock.patch.object(blog_images.requests, 'get', side_effect=fake_get):
            cand = blog_images.search_wikimedia(
                'students writing notes at study desk', prefix='inline', alt='Students', caption='Study notes')
        self.assertIsNotNone(cand)
        self.assertEqual(cand['license'], 'Public domain')
        self.assertEqual(cand['credit'], 'Jane Photographer / Wikimedia Commons')
        self.assertEqual(cand['source_url'], 'https://commons.wikimedia.org/wiki/File:Good_students.jpg')
        self.assertEqual(cand['provider'], 'wikimedia')
        self.assertEqual(cand['mime'], 'image/jpeg')
        self.assertEqual(cand['width'], 1600)
        self.assertEqual(cand['height'], 1067)
        self.assertEqual(cand['content_hash'], hashlib.sha256(JPEG_BYTES).hexdigest())
        self.assertTrue(cand['filename'].startswith('inline-'))
        self.assertTrue(any(url == 'https://upload.wikimedia.org/good-1600.jpg' for url, _ in requested))

    def test_download_validation_rejects_bad_responses_and_redirects(self):
        def get_for(resp):
            return mock.patch.object(blog_images.requests, 'get', return_value=resp)

        with get_for(FakeResponse(status_code=404)):
            self.assertIsNone(blog_images.download_validated_image('https://images.example.org/x.jpg'))
        with get_for(FakeResponse(content=b'<html>', headers={'content-type': 'text/html'})):
            self.assertIsNone(blog_images.download_validated_image('https://images.example.org/x.jpg'))
        with get_for(FakeResponse(content=JPEG_BYTES, headers={'content-type': 'image/jpeg',
                                                              'content-length': '99999999'})):
            self.assertIsNone(blog_images.download_validated_image('https://images.example.org/x.jpg'))
        with get_for(FakeResponse(content=b'tiny', headers={'content-type': 'image/jpeg'})):
            self.assertIsNone(blog_images.download_validated_image('https://images.example.org/x.jpg'))
        with get_for(FakeResponse(content=JPEG_BYTES, headers={'content-type': 'image/jpeg'})):
            self.assertIsNone(blog_images.download_validated_image('https://images.example.org/x.jpg', max_bytes=1200))
        with get_for(FakeResponse(status_code=302, headers={'location': 'http://127.0.0.1/secret.jpg'})):
            self.assertIsNone(blog_images.download_validated_image('https://images.example.org/redirect.jpg'))
        self.assertIsNone(blog_images.download_validated_image('http://localhost/x.jpg'))
        with get_for(FakeResponse(content=JPEG_BYTES, headers={'content-type': 'image/jpeg'})):
            ok = blog_images.download_validated_image('https://images.example.org/ok.jpg')
        self.assertIsNotNone(ok)
        self.assertEqual(ok['mime'], 'image/jpeg')
        self.assertEqual(ok['buffer'], JPEG_BYTES)

    def test_find_image_provider_order_and_disabled(self):
        sentinel = {'provider': 'wikimedia', 'content_hash': 'a' * 64, 'source_url': 'https://commons.example.org/1'}
        with mock.patch.object(blog_images, 'search_openverse', return_value=None) as open_mock, \
                mock.patch.object(blog_images, 'search_wikimedia', return_value=sentinel) as wiki_mock:
            found = blog_images.find_image('study desk', prefix='hero', alt='a', caption='c', env={})
        self.assertEqual(found, sentinel)
        self.assertEqual(open_mock.call_count, 1)
        self.assertEqual(wiki_mock.call_count, 1)
        with mock.patch.object(blog_images, 'search_openverse', return_value=sentinel) as open_mock, \
                mock.patch.object(blog_images, 'search_wikimedia') as wiki_mock:
            blog_images.find_image('study desk', env={'ZIVO_BLOG_IMAGE_PROVIDER': 'wikimedia'})
        open_mock.assert_not_called()
        wiki_mock.assert_called_once()
        with mock.patch.object(blog_images, 'search_openverse') as open_mock, \
                mock.patch.object(blog_images, 'search_wikimedia') as wiki_mock:
            self.assertIsNone(blog_images.find_image('study desk', env={'ZIVO_BLOG_IMAGE_PROVIDER': 'none'}))
        open_mock.assert_not_called()
        wiki_mock.assert_not_called()

    def test_find_unique_image_retries_duplicate_and_expands_queries(self):
        dup = {'provider': 'openverse', 'content_hash': 'b' * 64, 'source_url': 'https://images.example.org/dup',
               'buffer': JPEG_BYTES, 'mime': 'image/jpeg', 'filename': 'hero-dup.jpg', 'alt': 'a', 'caption': 'c'}
        fresh = {'provider': 'wikimedia', 'content_hash': 'c' * 64, 'source_url': 'https://upload.wikimedia.org/fresh',
                 'buffer': JPEG_BYTES, 'mime': 'image/jpeg', 'filename': 'hero-fresh.jpg', 'alt': 'a', 'caption': 'c'}
        calls = []

        def fake_find(query, **kwargs):
            calls.append((query, kwargs))
            if len(calls) == 1:
                return dup
            if len(calls) == 2:
                return dup
            return fresh

        used_urls = set()
        used_hashes = {'b' * 64}
        with mock.patch.object(blog_images, 'find_image', side_effect=fake_find):
            picked = blog_images.find_unique_image(
                ['Student writing notes photo', 'open book'], prefix='hero', alt='a', caption='c',
                used_urls=used_urls, used_hashes=used_hashes, attempts_per_query=3)
        self.assertEqual(picked, fresh)
        self.assertIn('c' * 64, used_hashes)
        self.assertIn('https://upload.wikimedia.org/fresh', used_urls)
        self.assertGreaterEqual(len(calls), 3)
        self.assertNotIn('photo', calls[0][0].lower())
        self.assertEqual(blog_images.build_query_variants('Student writing notes photo'),
                         ['student writing note', 'Student writing notes photo'])
        self.assertEqual(blog_images.expand_queries(['study desk', 'Study Desk', 'open book']),
                         ['study desk', 'open book'])

    def test_image_service_respects_excluded_urls_and_hashes(self):
        with mock.patch.object(blog_images, 'find_image', return_value=None) as find_mock:
            self.assertIsNone(blog_images.find_unique_image(
                ['study desk'], prefix='hero', used_urls={'https://images.example.org/good.jpg'},
                used_hashes={'a' * 64}))
        self.assertTrue(find_mock.called)
        kwargs = find_mock.call_args.kwargs
        self.assertIn('https://images.example.org/good.jpg', kwargs['excluded_urls'])
        self.assertIn('a' * 64, kwargs['excluded_hashes'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
