#!/usr/bin/env python3
"""Static tests for flat account avatars in the workspace."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent


class FlatAvatarTests(unittest.TestCase):
    def setUp(self):
        self.html = (ROOT / 'web' / 'index.html').read_text(encoding='utf-8')

    def test_signed_in_avatars_use_flat_initial_badges(self):
        for needle in (
            'function makeFlatAvatar(tag, cls, initial)',
            "cls + ' is-flat-avatar'",
            "const av = makeFlatAvatar('span', 'sidebar-account-avatar', initial);",
            "const av = makeFlatAvatar('div', 'acct-avatar', initial);",
        ):
            self.assertIn(needle, self.html, needle)
        for old in ('makeOrbAvatar', 'is-orb-avatar', 'orb-avatar-canvas', 'orb-avatar-initial'):
            self.assertNotIn(old, self.html, old)

    def test_guest_and_local_avatars_stay_neutral(self):
        self.assertIn("wsNode('span', 'sidebar-account-avatar', 'G')", self.html)
        self.assertIn("wsNode('div', 'acct-avatar', 'G')", self.html)
        self.assertIn("wsNode('div', 'acct-avatar', 'Z')", self.html)
        self.assertNotIn("makeFlatAvatar('div', 'acct-avatar', 'G')", self.html)
        self.assertNotIn("makeFlatAvatar('span', 'sidebar-account-avatar', 'G')", self.html)

    def test_flat_avatar_styles_for_light_dark_and_mobile(self):
        for needle in (
            '.sidebar-account-avatar.is-flat-avatar,.acct-avatar.is-flat-avatar',
            'background:var(--ink)!important;background-image:none!important;color:var(--bg)!important;',
            'html[data-theme="dark"] .sidebar-account-avatar.is-flat-avatar',
            'html[data-theme="dark"] .acct-avatar.is-flat-avatar',
            '.sidebar-account-avatar.is-flat-avatar{width:30px!important;height:30px!important;flex:0 0 30px!important;font-size:13px!important}',
            '.acct-avatar.is-flat-avatar{width:48px!important;height:48px!important;flex:0 0 48px!important;font-size:20px!important}',
            'box-shadow:none!important;text-shadow:none!important;filter:none!important;',
            'color:#171717!important',
        ):
            self.assertIn(needle, self.html, needle)


if __name__ == '__main__':
    unittest.main(verbosity=2)
