#!/usr/bin/env python3
"""Static tests for live orb profile avatars in the workspace."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent


class OrbAvatarTests(unittest.TestCase):
    def setUp(self):
        self.html = (ROOT / 'web' / 'index.html').read_text(encoding='utf-8')

    def test_signed_in_avatars_use_registered_orb_canvas(self):
        for needle in (
            'function makeOrbAvatar(tag, cls, initial)',
            "canvas.className = 'orb-canvas orb-avatar-canvas'",
            "wsNode('span', 'orb-avatar-initial', initial)",
            "const av = makeOrbAvatar('span', 'sidebar-account-avatar', initial);",
            "const av = makeOrbAvatar('div', 'acct-avatar', initial);",
            'let orbCanvases = Array.from(document.querySelectorAll(\'.orb-canvas\'))',
            'function refreshOrbCanvases()',
            'refreshOrbCanvases();',
        ):
            self.assertIn(needle, self.html, needle)
        self.assertNotIn("const orbCanvases = Array.from", self.html)

    def test_guest_and_local_avatars_stay_neutral(self):
        self.assertIn("wsNode('span', 'sidebar-account-avatar', 'G')", self.html)
        self.assertIn("wsNode('div', 'acct-avatar', 'G')", self.html)
        self.assertIn("wsNode('div', 'acct-avatar', 'Z')", self.html)
        self.assertNotIn("makeOrbAvatar('div', 'acct-avatar', 'G')", self.html)
        self.assertNotIn("makeOrbAvatar('span', 'sidebar-account-avatar', 'G')", self.html)

    def test_orb_avatar_styles_for_light_dark_and_mobile(self):
        for needle in (
            '.sidebar-account-avatar.is-orb-avatar,.acct-avatar.is-orb-avatar',
            '.orb-avatar-canvas',
            '.orb-avatar-initial',
            'html[data-theme="dark"] .orb-avatar-canvas',
            'html[data-theme="dark"] .sidebar-account-avatar.is-orb-avatar .orb-avatar-initial',
            '.sidebar-account-avatar.is-orb-avatar{width:30px!important;height:30px!important;flex:0 0 30px!important}',
            '.acct-avatar.is-orb-avatar{width:48px!important;height:48px!important;flex:0 0 48px!important}',
            'color:#ffffff!important',
            'color:#0f1b49!important',
        ):
            self.assertIn(needle, self.html, needle)


if __name__ == '__main__':
    unittest.main(verbosity=2)
