#!/usr/bin/env python3
"""Tests for the deterministic MCQ uniqueness engine."""
from __future__ import annotations

import os
import unittest
from unittest import mock

import mcq_uniqueness as mu

QUOTE_LIGHT = (
    "The light-dependent reactions occur on the thylakoid membranes and split water "
    "molecules, releasing oxygen gas as a byproduct."
)
QUOTE_CALVIN = (
    "The Calvin cycle uses carbon dioxide to build glucose in the stroma of the chloroplast."
)


def _item(question, options, answer=0, *, quote=QUOTE_LIGHT, fmt="single_best",
          cognitive="conceptual", source_ref=None, provenance=None, point_ids=None):
    out = {
        "question": question,
        "options": options,
        "answer": answer,
        "source_quote": quote,
        "question_format": fmt,
        "cognitive_level": cognitive,
    }
    if source_ref is not None:
        out["source_ref"] = source_ref
    if provenance is not None:
        out["provenance"] = provenance
    if point_ids is not None:
        out["_coverage_point_ids"] = point_ids
    return out


class UniquenessDnaTests(unittest.TestCase):
    def test_dna_is_deterministic_and_has_all_dimensions(self):
        item = _item(
            "Where do the light-dependent reactions of photosynthesis take place?",
            ["Stroma", "Thylakoid membranes", "Cytoplasm", "Mitochondrial matrix"], answer=1,
        )
        dna = mu.build_dna(item)
        dna2 = mu.build_dna(item)
        self.assertEqual(dna["question_key"], dna2["question_key"])
        self.assertEqual(dna["fact_key"], dna2["fact_key"])
        self.assertEqual(dna["perspective_key"], "single_best:location")
        self.assertEqual(dna["intent"], "location")
        self.assertEqual(dna["answer_norm"], "thylakoid membranes")
        self.assertTrue(dna["fact_tokens"])
        self.assertTrue(dna["question_grams"])
        again = mu.dna_from_json(mu.dna_to_json(dna))
        self.assertEqual(again["question_tokens"], dna["question_tokens"])
        self.assertEqual(again["fact_tokens"], dna["fact_tokens"])

    def test_intents_distinguish_location_cause_function_and_exception(self):
        self.assertEqual(mu.question_intent("Where do the reactions take place?"), "location")
        self.assertEqual(mu.question_intent("Why do the reactions occur on the membranes?"), "cause")
        self.assertEqual(mu.question_intent("What is the primary function of chlorophyll?"), "function")
        self.assertEqual(mu.question_intent("Which of the following is NOT a pigment?"), "exception")
        self.assertEqual(mu.question_intent("How many molecules are released?"), "calculation")
        self.assertEqual(mu.question_intent("Assertion (A): ... Reason (R): ...", "assertion_reason"),
                         "assertion_reason")


class UniquenessGateTests(unittest.TestCase):
    def setUp(self):
        self.base = _item(
            "Where do the light-dependent reactions of photosynthesis take place?",
            ["Stroma", "Thylakoid membranes", "Cytoplasm", "Mitochondrial matrix"], answer=1,
        )

    def test_exact_duplicate_even_with_reordered_options_is_rejected(self):
        twin = _item(
            "  Where do the light dependent reactions of photosynthesis take place? ",
            ["Thylakoid membranes", "Stroma", "Cytoplasm", "Mitochondrial matrix"], answer=0,
        )
        res = mu.filter_candidates([twin], existing_items=[self.base])
        self.assertEqual(res["accepted"], [])
        self.assertEqual(res["rejected"][0]["primary_reason"], "exact_duplicate")

    def test_paraphrase_is_rejected(self):
        for q in (
            "In which part of the chloroplast do the light-dependent reactions take place?",
            "Where do the light-dependent reactions of photosynthesis happen?",
            "Where do light dependent reactions of photosynthesis occur?",
        ):
            cand = _item(q, ["Thylakoid membranes", "Stroma", "Cytoplasm", "Mitochondrial matrix"], answer=0)
            res = mu.filter_candidates([cand], existing_items=[self.base])
            self.assertEqual(res["accepted"], [], q)
            self.assertIn(
                res["rejected"][0]["primary_reason"],
                ("duplicate_options", "near_duplicate_question", "same_fact_same_perspective",
                 "same_answer_focus"), q,
            )

    def test_same_fact_same_perspective_different_wording_is_rejected(self):
        cand = _item(
            "On which membrane do the light reactions happen that split water?",
            ["Outer membrane", "Thylakoid membrane", "Stroma", "Cell wall"], answer=1,
        )
        res = mu.filter_candidates([cand], existing_items=[self.base])
        self.assertEqual(res["accepted"], [])
        self.assertEqual(res["rejected"][0]["primary_reason"], "same_fact_same_perspective")
        self.assertIn("same_fact_same_perspective", res["rejected"][0]["reasons"])

    def test_same_fact_different_perspective_is_allowed_as_variant(self):
        assertion = _item(
            "Assertion (A): The light-dependent reactions occur on the thylakoid membranes. "
            "Reason (R): These reactions split water and release oxygen.",
            [
                "Both A and R are true and R is the correct explanation of A",
                "Both A and R are true but R is not the correct explanation of A",
                "A is true but R is false",
                "A is false but R is true",
            ], answer=0, fmt="assertion_reason",
            source_ref={"coverage_point_ids": [7], "coverage_point_key": "p-light"},
        )
        base = dict(self.base, source_ref={"coverage_point_ids": [7], "coverage_point_key": "p-light"})
        res = mu.filter_candidates([assertion], existing_items=[base])
        self.assertEqual(len(res["accepted"]), 1, res["rejected"])
        self.assertEqual(res["accepted"][0]["uniqueness"]["relation"], "perspective_variant")
        self.assertEqual(res["report"]["perspective_variants"], 1)

        why = _item(
            "Why do the light-dependent reactions need to be on the thylakoid membranes?",
            ["They contain chlorophyll and electron carriers", "They contain DNA only",
             "They have no membrane proteins", "They store glucose"],
            answer=0,
            source_ref={"coverage_point_ids": [7], "coverage_point_key": "p-light"},
        )
        res2 = mu.filter_candidates([why], existing_items=[base])
        self.assertEqual(len(res2["accepted"]), 1, res2["rejected"])
        self.assertEqual(res2["accepted"][0]["uniqueness"]["relation"], "perspective_variant")

    def test_point_id_identity_blocks_same_perspective_and_allows_new_format(self):
        base = dict(self.base, source_ref={"coverage_point_ids": [11], "coverage_point_key": "p-x"})
        same_angle = _item(
            "State the site of the light-dependent reactions.",
            ["Thylakoid membrane", "Stroma", "Cytoplasm", "Matrix"], answer=0,
            source_ref={"coverage_point_ids": [11], "coverage_point_key": "p-x"},
        )
        res = mu.filter_candidates([same_angle], existing_items=[base])
        self.assertEqual(res["accepted"], [])
        self.assertIn("same_fact_same_perspective", res["rejected"][0]["reasons"])

        statement = _item(
            "Consider the statements about the thylakoid membranes. Select the correct option.",
            ["Only one is true", "Only two are true", "All are true", "None is true"], answer=0,
            fmt="statement_based",
            source_ref={"coverage_point_ids": [11], "coverage_point_key": "p-x"},
        )
        res2 = mu.filter_candidates([statement], existing_items=[base])
        self.assertEqual(len(res2["accepted"]), 1, res2["rejected"])
        self.assertEqual(res2["accepted"][0]["uniqueness"]["relation"], "perspective_variant")

    def test_fixed_option_formats_do_not_collide_on_shared_option_texts(self):
        first = _item(
            "Assertion (A): The light-dependent reactions occur on the thylakoid membranes. "
            "Reason (R): They split water and release oxygen.",
            ["Both A and R are true and R is the correct explanation of A",
             "Both A and R are true but R is not the correct explanation of A",
             "A is true but R is false", "A is false but R is true"],
            answer=0, fmt="assertion_reason", quote=QUOTE_LIGHT,
        )
        second = _item(
            "Assertion (A): The Calvin cycle uses carbon dioxide to build glucose. "
            "Reason (R): The cycle takes place in the stroma of the chloroplast.",
            ["Both A and R are true and R is the correct explanation of A",
             "Both A and R are true but R is not the correct explanation of A",
             "A is true but R is false", "A is false but R is true"],
            answer=0, fmt="assertion_reason", quote=QUOTE_CALVIN,
        )
        res = mu.filter_candidates([second], existing_items=[first])
        self.assertEqual(len(res["accepted"]), 1, res["rejected"])

        st1 = _item(
            "Consider the statements about the light reactions: 1. They occur on thylakoid membranes. "
            "2. They split water. Select the correct option.",
            ["1 only", "2 only", "Both 1 and 2", "Neither 1 nor 2"], answer=2,
            fmt="statement_based", quote=QUOTE_LIGHT,
        )
        st2 = _item(
            "Consider the statements about the Calvin cycle: 1. It uses carbon dioxide. "
            "2. It builds glucose in the stroma. Select the correct option.",
            ["1 only", "2 only", "Both 1 and 2", "Neither 1 nor 2"], answer=2,
            fmt="statement_based", quote=QUOTE_CALVIN,
        )
        res2 = mu.filter_candidates([st2], existing_items=[st1])
        self.assertEqual(len(res2["accepted"]), 1, res2["rejected"])

    def test_distinct_facts_in_same_quote_are_allowed(self):
        water = _item(
            "What is split during the light-dependent reactions?",
            ["Carbon dioxide", "Water", "Glucose", "Oxygen"], answer=1,
        )
        products = _item(
            "Which gas is released as a byproduct of the light-dependent reactions?",
            ["Nitrogen", "Oxygen", "Helium", "Methane"], answer=1,
        )
        res = mu.filter_candidates([water], existing_items=[self.base])
        self.assertEqual(len(res["accepted"]), 1, res["rejected"])
        res2 = mu.filter_candidates([products], existing_items=[self.base, water])
        self.assertEqual(len(res2["accepted"]), 1, res2["rejected"])

    def test_template_questions_with_different_entities_and_answers_are_allowed(self):
        pairs = [
            ("What is the capital of France?", "What is the capital of Japan?",
             ["Paris", "Tokyo", "Rome", "Berlin"], ["Paris", "Tokyo", "Rome", "Berlin"], 0, 1),
            ("In the passage's vocabulary guidance, what does the prefix 'mal' mean?",
             "In the vocabulary guidance, what does the prefix anti mean?",
             ["bad", "against", "before", "after"], ["bad", "against", "before", "after"], 0, 1),
            ("Find the next number in the series: 2, 6, 12, 20, 30, ?",
             "Find the next number in the series: 3, 6, 12, 24, ?",
             ["42", "40", "38", "36"], ["48", "40", "44", "36"], 0, 0),
        ]
        for q1, q2, o1, o2, a1, a2 in pairs:
            first = _item(q1, o1, answer=a1, quote="")
            second = _item(q2, o2, answer=a2, quote="")
            res = mu.filter_candidates([second], existing_items=[first])
            self.assertEqual(len(res["accepted"]), 1, (q1, q2, res["rejected"]))

    def test_generic_instruction_stems_with_different_options_are_distinct(self):
        stem = ("Sentences of a paragraph are given below in jumbled order. Arrange the "
                "sentences in the correct order to form a meaningful and coherent paragraph.")
        first = _item(stem, [
            "As cost of raw materials cannot be reduced, exporters try to cut labour costs.",
            "Large MNCs in the garment industry in Europe order from Indian exporters.",
            "These large MNCs look for the cheapest goods in order to maximise profits.",
            "They therefore place orders with Indian exporters who can deliver cheaply.",
        ], answer=0, quote="")
        second = _item(stem, [
            "It consists of a terracotta army of about 8000 life-sized men and horses.",
            "Each of the horses and men is individually sculpted from terracotta clay.",
            "Shi Huangdi was the founder of the Qin Dynasty and first ruler of China.",
            "The army was buried with the emperor to protect him in the afterlife.",
        ], answer=0, quote="")
        res = mu.filter_candidates([second], existing_items=[first])
        self.assertEqual(len(res["accepted"]), 1, res["rejected"])
        audit = mu.audit_items([first, second])
        self.assertEqual(audit["duplicate_pairs"], 0, audit["findings"])
        # Same generic stem and same options is still a duplicate.
        third = _item(stem, list(reversed(first["options"])), answer=3, quote="")
        res2 = mu.filter_candidates([third], existing_items=[first])
        self.assertEqual(res2["accepted"], [])
        self.assertEqual(res2["rejected"][0]["primary_reason"], "exact_duplicate")

    def test_different_topic_fact_is_allowed(self):
        calvin = _item(
            "Where does the Calvin cycle build glucose?",
            ["Stroma", "Thylakoid membranes", "Cytoplasm", "Mitochondrial matrix"], answer=0,
            quote=QUOTE_CALVIN,
        )
        res = mu.filter_candidates([calvin], existing_items=[self.base])
        self.assertEqual(len(res["accepted"]), 1, res["rejected"])

    def test_same_options_asked_differently_is_rejected(self):
        cand = _item(
            "In photosynthesis, which structure hosts the light reactions?",
            ["Thylakoid membranes", "Stroma", "Cytoplasm", "Mitochondrial matrix"], answer=0,
        )
        res = mu.filter_candidates([cand], existing_items=[self.base])
        self.assertEqual(res["accepted"], [])
        reasons = res["rejected"][0]["reasons"]
        self.assertTrue(any(r in reasons for r in ("duplicate_options", "near_duplicate_question")), reasons)

    def test_same_answer_and_focus_across_topics_is_rejected(self):
        # Same answered fact reworded but grounded with a different quote.
        prior = _item(
            "Which pigment absorbs light energy in the chloroplast?",
            ["Chlorophyll", "Hemoglobin", "Melanin", "Carotene"], answer=0,
            quote="Chlorophyll is the green pigment that absorbs light energy inside chloroplasts.",
        )
        cand = _item(
            "In chloroplasts, which green pigment takes in light energy?",
            ["Chlorophyll", "Keratin", "Insulin", "Collagen"], answer=0,
            quote="Inside chloroplasts, chlorophyll takes in light energy as a green pigment.",
        )
        res = mu.filter_candidates([cand], existing_items=[prior])
        self.assertEqual(res["accepted"], [])
        self.assertTrue(
            any(r in res["rejected"][0]["reasons"]
                for r in ("same_answer_focus", "near_duplicate_question", "same_fact_same_perspective")),
            res["rejected"][0],
        )

    def test_fact_angle_limit_rejects_extra_perspectives(self):
        base = dict(self.base, source_ref={"coverage_point_ids": [21]})
        items = [base]
        variants = [
            _item("Why do light reactions happen on thylakoid membranes?",
                  ["Chlorophyll and carriers sit there", "They store water", "They make glucose", "They lack proteins"],
                  answer=0, source_ref={"coverage_point_ids": [21]}),
            _item("What happens on the thylakoid membranes during light reactions?",
                  ["Water splits and oxygen is released", "Glucose is stored", "Carbon dioxide is fixed",
                   "DNA is copied"], answer=0, source_ref={"coverage_point_ids": [21]},
                  fmt="case_passage"),
        ]
        items.extend(variants)
        # Base is single_best:location, variants are single_best:cause and case_passage.
        # The case_passage item has the same fact but a distinct format.
        extra = _item(
            "Assertion (A): Light reactions happen on the thylakoid membranes. Reason (R): Water is split there.",
            ["Both true and R explains A", "Both true but R does not explain A", "A true R false", "A false R true"],
            answer=0, fmt="assertion_reason", source_ref={"coverage_point_ids": [21]},
        )
        res = mu.filter_candidates([extra], existing_dna=[mu.build_dna(x) for x in items],
                                   config={"max_per_fact": 3})
        self.assertEqual(res["accepted"], [])
        self.assertEqual(res["rejected"][0]["primary_reason"], "fact_angle_limit")

        res_more = mu.filter_candidates([extra], existing_dna=[mu.build_dna(x) for x in items],
                                        config={"max_per_fact": 5})
        self.assertEqual(len(res_more["accepted"]), 1, res_more["rejected"])

    def test_filter_candidates_dedupes_inside_batch_and_annotates(self):
        batch = [
            self.base,
            _item("Where do the light-dependent reactions of photosynthesis take place?",
                  ["Stroma", "Thylakoid membranes", "Cytoplasm", "Mitochondrial matrix"], answer=1),
            _item("Where does the Calvin cycle build glucose?",
                  ["Stroma", "Thylakoid membranes", "Cytoplasm", "Mitochondrial matrix"], answer=0,
                  quote=QUOTE_CALVIN),
        ]
        res = mu.filter_candidates(batch, existing_items=[])
        self.assertEqual(len(res["accepted"]), 2, res["rejected"])
        self.assertEqual(res["rejected"][0]["primary_reason"], "exact_duplicate")
        self.assertEqual(res["report"]["checked"], 3)
        self.assertEqual(res["report"]["rejected"], 1)
        self.assertTrue(all("uniqueness" in item for item in res["accepted"]))

    def test_audit_finds_duplicates_and_counts_facts(self):
        items = [
            {"id": 1, "question": self.base["question"], "options": self.base["options"],
             "answer": 1, "source_quote": QUOTE_LIGHT},
            {"id": 2, "question": "Where do the light-dependent reactions of photosynthesis happen?",
             "options": ["Stroma", "Thylakoid membranes", "Cytoplasm", "Mitochondrial matrix"],
             "answer": 1, "source_quote": QUOTE_LIGHT},
            {"id": 3, "question": "Where does the Calvin cycle build glucose?",
             "options": ["Stroma", "Thylakoid membranes", "Cytoplasm", "Mitochondrial matrix"],
             "answer": 0, "source_quote": QUOTE_CALVIN},
        ]
        audit = mu.audit_items(items)
        self.assertEqual(audit["items"], 3)
        self.assertGreaterEqual(audit["duplicate_pairs"], 1)
        self.assertEqual(audit["unique_questions"], 3)
        self.assertGreaterEqual(audit["unique_facts"], 2)

    def test_config_from_env_clamps_max_per_fact(self):
        with mock.patch.dict(os.environ, {"ZIVO_MCQ_UNIQUE_MAX_PER_FACT": "5"}):
            self.assertEqual(mu.config_from_env()["max_per_fact"], 5)
        with mock.patch.dict(os.environ, {"ZIVO_MCQ_UNIQUE_MAX_PER_FACT": "99"}):
            self.assertEqual(mu.config_from_env()["max_per_fact"], 8)
        with mock.patch.dict(os.environ, {"ZIVO_MCQ_UNIQUE_MAX_PER_FACT": "bad"}):
            self.assertEqual(mu.config_from_env()["max_per_fact"], mu.DEFAULT_MAX_PER_FACT)


if __name__ == "__main__":
    unittest.main(verbosity=2)
