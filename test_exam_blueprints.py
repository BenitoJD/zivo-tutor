#!/usr/bin/env python3
"""Tests for the per-exam researched MCQ blueprint catalog and profile wiring."""
from __future__ import annotations

import os
import unittest

os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")

import catalog_supply
import exam_blueprints
import exam_directory
import exam_profiles
import mcq_formats


class ExamBlueprintCatalogTests(unittest.TestCase):
    def test_every_curated_exam_has_a_researched_blueprint(self):
        curated = exam_directory.CURATED_EXAMS
        slugs = [e["slug"] for e in curated]
        self.assertGreaterEqual(len(slugs), 120)
        self.assertEqual(exam_blueprints.missing_slugs(slugs), [])
        self.assertEqual(exam_blueprints.unknown_slugs(slugs), [])
        catalog = {bp["exam_slug"]: bp for bp in exam_blueprints.catalog()}
        self.assertEqual(len(catalog), len(set(slugs)))
        for exam in curated:
            slug = exam["slug"]
            bp = catalog[slug]
            profile = exam_profiles.load_profile(bp["profile_id"])
            self.assertNotEqual(bp["profile_id"], "custom", slug)
            self.assertEqual(exam["profile_id"], bp["profile_id"], slug)
            self.assertTrue(profile["id"], slug)
            self.assertIn(profile["options_count"], (2, 3, 4, 5), slug)
            self.assertTrue(bp.get("notes"), slug)
            self.assertTrue(bp.get("directives"), slug)
            merged = exam_directory.blueprint_for_slug(None, slug)
            self.assertIsNotNone(merged, slug)
            self.assertEqual(merged["profile_id"], bp["profile_id"], slug)
            self.assertTrue(merged["paper"], slug)
            self.assertTrue(merged["question_styles"], slug)
            self.assertTrue(merged["formats"], slug)

    def test_all_profile_format_mixes_are_valid_and_supported(self):
        profiles = exam_profiles.catalog()
        self.assertGreaterEqual(len(profiles), 60)
        for prof in profiles:
            total = sum(prof["formats"].values())
            self.assertAlmostEqual(total, 1.0, places=3, msg=prof["id"])
            for fid, share in prof["formats"].items():
                self.assertGreater(share, 0, prof["id"])
                spec = mcq_formats.get_format(fid)
                self.assertIsNotNone(spec, (prof["id"], fid))
                if spec.option_count_required is not None:
                    self.assertEqual(prof["options_count"], spec.option_count_required, prof["id"])
            for fid in prof.get("paper", {}).get("question_types", []):
                self.assertTrue(fid, prof["id"])

    def test_key_exam_profile_mapping_matches_research(self):
        expected = {
            "upsc-cse-prelims": "upsc-cse-prelims",
            "upsc-csat": "upsc-csat",
            "tnpsc": "tnpsc-prelims",
            "uppsc": "psc-general",
            "bpsc": "psc-general",
            "ssc-cgl": "ssc-cgl-chsl-tier1",
            "ssc-mts": "ssc-mts-gd",
            "ssc-je": "ssc-je",
            "banking-po": "banking-po-prelims",
            "ibps-clerk": "banking-clerk-prelims",
            "ibps-so": "banking-specialist",
            "rbi-grade-b": "rbi-grade-b",
            "nabard-grade-a": "nabard-grade-a",
            "rrb-ntpc": "rrb-ntpc",
            "rrb-alp": "rrb-technical",
            "upsc-nda": "defence-cds-nda",
            "afcat": "afcat",
            "capf-ac": "capf-ac",
            "agniveer": "defence-entry",
            "ugc-net": "ugc-net",
            "csir-net": "csir-net",
            "kvs-prt-tgt": "kvs-prt-tgt",
            "dsssb": "dsssb",
            "jee-main": "jee-main",
            "jee-advanced": "jee-advanced",
            "bitsat": "bitsat",
            "wbjee": "wbjee",
            "mht-cet": "state-engineering",
            "neet-ug": "neet-ug",
            "neet-pg": "neet-pg",
            "ini-cet": "ini-cet",
            "aiims-nursing": "nursing-entrance",
            "gate": "gate",
            "cuet-ug": "cuet-ug",
            "cuet-pg": "cuet-pg",
            "cat": "cat",
            "xat": "xat",
            "mat": "mat",
            "cmat": "cmat",
            "nmat": "nmat",
            "snap": "snap",
            "clat": "clat",
            "ailet": "ailet",
            "uceed": "uceed",
            "nata": "nata",
            "nift": "nift",
            "nid": "nid-dat",
            "nchm-jee": "nchm-jee",
            "cbse-class-10": "school-9-10",
            "icse-class-10": "icse-class-10",
            "isc-class-12": "isc-class-12",
            "west-bengal-board": "school-board-semester",
            "mp-board": "school-board-mixed",
            "up-board": "school-board-direct",
            "ca-foundation": "ca-foundation",
            "cs-executive": "cs-executive",
            "cma-foundation": "cma-foundation",
            "up-police": "police-constable",
        }
        for slug, profile_id in expected.items():
            bp = exam_blueprints.load_blueprint(slug)
            self.assertEqual(bp["profile_id"], profile_id, slug)

    def test_blueprint_overrides_merge_into_catalog_profile(self):
        topic = {"id": 1, "slug": "indian-polity", "title": "Indian Polity", "subject_id": 1}
        bpsc = catalog_supply._catalog_profile(topic, profile_id="psc-general", exam_slug="bpsc")
        self.assertEqual(bpsc["options_count"], 5)
        self.assertTrue(any("Bihar" in d for d in bpsc["directives"]))
        self.assertIn("150", str(bpsc.get("paper") or {}))
        uppsc = catalog_supply._catalog_profile(topic, profile_id="psc-general", exam_slug="uppsc")
        self.assertEqual(uppsc["options_count"], 4)
        self.assertTrue(any("Uttar Pradesh" in d for d in uppsc["directives"]))
        tnpsc = catalog_supply._catalog_profile(topic, profile_id="tnpsc-prelims", exam_slug="tnpsc")
        self.assertEqual(tnpsc["options_count"], 5)
        self.assertTrue(any("Tamil Nadu" in d for d in tnpsc["directives"]))
        neet = catalog_supply._catalog_profile(topic, profile_id="neet-ug", exam_slug="neet-ug")
        self.assertEqual(neet["formats"], exam_profiles.load_profile("neet-ug")["formats"])
        self.assertIn("paper", neet)

    def test_blueprint_overrides_are_used_in_generated_prompt(self):
        import mcq_studio

        topic = {"id": 1, "slug": "indian-polity", "title": "Indian Polity", "subject_id": 1}
        profile = catalog_supply._catalog_profile(topic, profile_id="psc-general", exam_slug="bpsc")
        chunk = {"chunk_id": "c1", "text": "Bihar was a major centre of the Indian independence movement. " * 6, "kind": "prose"}
        prompt = mcq_studio.build_chunk_prompt(chunk, profile, 1)
        self.assertIn("OPTION COUNT: exactly 5 options", prompt)
        self.assertIn("PAPER PATTERN:", prompt)
        self.assertIn("Bihar", prompt)


if __name__ == "__main__":
    unittest.main(verbosity=2)
