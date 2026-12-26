#!/usr/bin/env python3
"""Number memory tests: 00-99 peg table, encoding/decoding, import/export,
persistence, spaced-review seeding/grading, story weaving, routes and blocks."""
import io
import json
import os
import uuid
import unittest
from unittest import mock

os.environ.setdefault("ZIVO_DATABASE_URL", "postgresql:///zivo_tutor_test")

import feature_mnemonics
import history_db
import job_runner
import learning_blocks
import ledger_db
import mnemonic_db
import number_memory
import studio_jobs
import tenant


class FakeHandler:
    """Minimal handler stand-in for feature_mnemonics routes (JSON and downloads)."""

    def __init__(self, path="/", headers=None, body=b""):
        self.path = path
        self.headers = dict(headers or {})
        self.rfile = io.BytesIO(body)
        self.sent = None
        self.status = None
        self.response_headers = {}
        self.wfile = io.BytesIO()
        self.close_connection = False

    def _send(self, code, body, ctype="application/json", extra_headers=None):
        self.sent = (code, body)
        self.status = code
        if isinstance(body, (bytes, bytearray)):
            self.wfile = io.BytesIO(bytes(body))
        elif isinstance(body, str):
            self.wfile = io.BytesIO(body.encode())
        elif isinstance(body, (dict, list)):
            self.wfile = io.BytesIO(json.dumps(body).encode())

    def send_response(self, code):
        self.status = code

    def send_header(self, key, value):
        self.response_headers[str(key)] = str(value)

    def end_headers(self):
        pass


class PureNumberMemoryTests(unittest.TestCase):
    def test_default_table_has_all_100_slots_and_matching_initials(self):
        self.assertEqual(len(number_memory.DEFAULT_PEGS), 100)
        self.assertEqual(len(number_memory.default_pegs()), 100)
        for slot, initials, character, action in number_memory.DEFAULT_PEGS:
            self.assertEqual(slot, number_memory.normalize_slot(slot))
            self.assertEqual(initials, number_memory.initials_for_slot(slot), slot)
            self.assertTrue(character and action, slot)
        self.assertEqual(number_memory.default_pegs()["48"]["character"], "david gutta")
        self.assertEqual(number_memory.default_pegs()["00"]["initials"], "OO")
        self.assertEqual(number_memory.DIGIT_LETTERS["6"], "S")
        self.assertEqual(number_memory.DIGIT_LETTERS["7"], "H")

    def test_encode_preserves_leading_zeros_and_odd_last_digit(self):
        enc = number_memory.encode_number("007", None, 2)
        self.assertEqual(enc["number"], "007")
        self.assertEqual([c["digits"] for c in enc["chunks"]], ["00", "7"])
        self.assertEqual([p["slot"] for c in enc["chunks"] for p in c["pairs"]], ["00", "07"])
        self.assertEqual("".join(c["digits"] for c in enc["chunks"]), "007")
        self.assertIn("olive oyl", enc["story"])
        self.assertIn("oliver hardy", enc["story"])
        enc4 = number_memory.encode_number("12 34-56", None, 4)
        self.assertEqual([c["digits"] for c in enc4["chunks"]], ["1234", "56"])
        self.assertEqual(enc4["chunks"][0]["slot_digits"], "1234")
        self.assertEqual(enc4["chunks"][1]["slot_digits"], "56")
        self.assertEqual(enc4["number"], "123456")
        self.assertEqual(number_memory.normalize_chunk_size("6"), 6)
        with self.assertRaises(ValueError):
            number_memory.normalize_chunk_size(3)
        with self.assertRaises(ValueError):
            number_memory.encode_number("12ab")
        with self.assertRaises(ValueError):
            number_memory.encode_number("")

    def test_encode_with_custom_pegs_and_scenes(self):
        pegs = number_memory.default_pegs()
        pegs["48"] = {"slot": "48", "initials": "ZZ", "character": "Zed Zebra", "action": "juggling apples"}
        enc = number_memory.encode_number("48", pegs, 2)
        self.assertEqual(enc["chunks"][0]["pairs"][0]["character"], "Zed Zebra")
        self.assertIn("Zed Zebra", enc["story"])
        self.assertIn("juggling apples", enc["chunks"][0]["scene"])

    def test_decode_pegs_and_free_text(self):
        self.assertEqual(number_memory.decode_pegs(["48", "OA"], None)["digits"], "4801")
        self.assertEqual(number_memory.decode_pegs(["DG", "Orphan Annie"], None)["slots"], ["48", "01"])
        decoded = number_memory.decode_text("david gutta, Orphan Annie, ben Franklin")
        self.assertEqual(decoded["digits"], "480129")
        story = number_memory.encode_number("480129", None, 4)["story"]
        self.assertEqual(number_memory.decode_text(story)["digits"], "480129")
        with self.assertRaises(ValueError):
            number_memory.decode_text("")
        with self.assertRaises(ValueError):
            number_memory.decode_text("no known pegs here at all")

    def test_grade_mnemonic_modes(self):
        table = number_memory.default_pegs()
        forward_payload = {
            "slot": "48", "mode": "digit_to_peg",
            "character": table["48"]["character"], "action": table["48"]["action"],
            "initials": "DG",
        }
        for answer in ("david gutta", "David Gutta", "DG", "dg", "David Gutta (DG)"):
            res = number_memory.grade_mnemonic_response(forward_payload, answer)
            self.assertTrue(res["correct"], answer)
        self.assertFalse(number_memory.grade_mnemonic_response(forward_payload, "santa clause")["correct"])
        self.assertFalse(number_memory.grade_mnemonic_response(forward_payload, "4821")["correct"])
        reverse_payload = dict(forward_payload, mode="peg_to_digit", slot_digits="48")
        self.assertTrue(number_memory.grade_mnemonic_response(reverse_payload, "48")["correct"])
        self.assertTrue(number_memory.grade_mnemonic_response(reverse_payload, "4 8")["correct"])
        self.assertFalse(number_memory.grade_mnemonic_response(reverse_payload, "47")["correct"])
        scene_payload = {
            "mode": "scene_to_digits", "chunk_digits": "123", "slot_digits": "1203",
            "pairs": [
                {"slot": "12", "character": "Alex baiju", "action": "playing tennis"},
                {"slot": "03", "character": "Oggy Cockroache", "action": "skating on skate board"},
            ],
        }
        self.assertTrue(number_memory.grade_mnemonic_response(scene_payload, "123")["correct"])
        self.assertTrue(number_memory.grade_mnemonic_response(scene_payload, "12 03")["correct"])
        self.assertFalse(number_memory.grade_mnemonic_response(scene_payload, "1204")["correct"])
        with self.assertRaises(ValueError):
            number_memory.grade_mnemonic_response(forward_payload, "")

    def test_import_export_roundtrip_csv_json_xlsx(self):
        csv_text = number_memory.export_csv(None)
        parsed = number_memory.parse_import_csv(csv_text)
        self.assertEqual(parsed["count"], 100)
        self.assertEqual(parsed["pegs"]["48"]["character"], "david gutta")
        # Headerless TSV with a custom 4-digit slot format and blank initial.
        tsv = "00\tOO\tOlive Oyl\teating spinach\n48\t\tMy Hero\tjumping high\nbad\tXX\tBad row\tno\n"
        parsed2 = number_memory.parse_import_csv(tsv)
        self.assertEqual(parsed2["count"], 2)
        self.assertEqual(parsed2["pegs"]["48"]["initials"], "DG")
        self.assertEqual(parsed2["skipped"], 1)
        self.assertEqual(len(parsed2["errors"]), 1)
        json_parsed = number_memory.parse_import_json({"pegs": [{"slot": "62", "initials": "SB", "character": "Singer", "action": "singing"}]})
        self.assertEqual(json_parsed["pegs"]["62"]["character"], "Singer")
        payload = number_memory.parse_import_json([{"decimal": 7, "character": "Seven", "action": "saluting"}])
        self.assertEqual(payload["pegs"]["07"]["character"], "Seven")
        xb = number_memory.export_xlsx(None)
        self.assertTrue(xb.startswith(b"PK"))
        xp = number_memory.parse_import_bytes("pegs.xlsx", xb)
        self.assertEqual(xp["count"], 100)
        self.assertEqual(xp["pegs"]["99"]["character"], "Nazriya Nazim")
        with self.assertRaises(ValueError):
            number_memory.parse_import_bytes("bad.xlsx", b"not a zip")
        with self.assertRaises(ValueError):
            number_memory.parse_import_csv("")

    def test_weave_prompt_and_reply_parser(self):
        enc = number_memory.encode_number("4801", None, 4)
        prompt = number_memory.build_weave_prompt("4801", enc["chunks"], "Title")
        self.assertIn("PEG_PLAN", prompt)
        self.assertIn("david gutta", prompt)
        parsed = number_memory.parse_weave_reply(json.dumps({"title": "Jockey and Annie", "story": "Picture a Disk jockey spinning as Orphan Annie plays with her doll."}))
        self.assertEqual(parsed["title"], "Jockey and Annie")
        self.assertIn("Orphan Annie", parsed["story"])
        fenced = "```json\n{\"title\":\"T\",\"story\":\"This is a long enough story for the parser.\"}\n```"
        self.assertEqual(number_memory.parse_weave_reply(fenced)["title"], "T")
        with self.assertRaises(ValueError):
            number_memory.parse_weave_reply("not json")
        with self.assertRaises(ValueError):
            number_memory.parse_weave_reply(json.dumps({"title": "T", "story": "short"}))


class LearningBlockTests(unittest.TestCase):
    def test_mnemonic_block_normalizer_and_parser(self):
        block = {
            "type": "mnemonic", "title": "Remember 4801", "number": "4801",
            "chunk_size": 4, "story": "Picture david gutta (Disk jockey) with Orphan Annie (playing with doll).",
            "chunks": [{
                "digits": "4801",
                "pairs": [
                    {"slot": "48", "initials": "DG", "character": "david gutta", "action": "Disk jockey"},
                    {"slot": "01", "initials": "OA", "character": "Orphan Annie", "action": "playing with doll"},
                ],
            }],
        }
        norm, err = learning_blocks.normalize_study_block(block)
        self.assertIsNone(err)
        self.assertEqual(norm["type"], "mnemonic")
        self.assertEqual(norm["number"], "4801")
        self.assertEqual(len(norm["chunks"]), 1)
        self.assertIn("david gutta", norm["chunks"][0]["scene"])
        self.assertEqual(norm["chunks"][0]["pairs"][0]["slot"], "48")
        # Missing chunks fall back to the deterministic default peg encoding.
        bare, err2 = learning_blocks.normalize_study_block({"type": "mnemonic", "number": "4801"})
        self.assertIsNone(err2)
        self.assertEqual(bare["chunks"][0]["digits"], "4801")
        self.assertIn("david gutta", bare["story"])
        bad, bad_err = learning_blocks.normalize_study_block({"type": "mnemonic", "number": "abc"})
        self.assertIsNone(bad)
        self.assertTrue(bad_err)
        self.assertIn("mnemonic", history_db.BLOCK_TYPES)
        text = "Here is how to remember it.\n[[STUDY]]\n" + json.dumps({"blocks": [block]}) + "\n[[/STUDY]]"
        parsed, issues = learning_blocks.parse_blocks_with_issues(text)
        types = [b.get("type") for b in (parsed.get("blocks") or [])]
        self.assertIn("mnemonic", types)
        self.assertEqual(parsed.get("text"), "Here is how to remember it.")


class MnemonicDbTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema = "mnem_" + uuid.uuid4().hex[:10]
        with history_db._raw_connect("public") as conn:
            conn.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % cls.schema)
            conn.execute('CREATE SCHEMA "%s"' % cls.schema)
            conn.commit()
        tokens = tenant.activate(cls.schema, None)
        try:
            history_db._ensure_schema()
        finally:
            tenant.reset(tokens)

    @classmethod
    def tearDownClass(cls):
        try:
            with history_db._raw_connect("public") as conn:
                conn.execute('DROP SCHEMA IF EXISTS "%s" CASCADE' % cls.schema)
                conn.commit()
        except Exception:
            pass

    def setUp(self):
        self.tokens = tenant.activate(self.schema, None)
        with history_db._connect() as conn:
            with conn.transaction():
                conn.execute(
                    "TRUNCATE TABLE mnemonic_sets, mnemonic_stories, review_items, review_attempts "
                    "RESTART IDENTITY CASCADE"
                )

    def tearDown(self):
        tenant.reset(self.tokens)

    # -- route helpers --
    def _get(self, path):
        h = FakeHandler(path=path, headers={"Accept": "application/json"})
        handled = feature_mnemonics.handle_get(h, path.split("?", 1)[0])
        self.assertTrue(handled, path)
        return h

    def _post_json(self, path, body):
        h = FakeHandler(path=path, headers={"Content-Type": "application/json"})
        handled = feature_mnemonics.handle_post_json(h, path.split("?", 1)[0], body)
        self.assertTrue(handled, path)
        return h

    def _patch_json(self, path, body):
        h = FakeHandler(path=path, headers={"Content-Type": "application/json"})
        handled = feature_mnemonics.handle_patch(h, path.split("?", 1)[0], body)
        self.assertTrue(handled, path)
        return h

    def _delete(self, path):
        h = FakeHandler(path=path)
        handled = feature_mnemonics.handle_delete(h, path.split("?", 1)[0])
        self.assertTrue(handled, path)
        return h

    def _post_raw(self, path, filename, data, ctype="text/csv"):
        h = FakeHandler(path=path, headers={"Content-Type": ctype, "Content-Length": str(len(data))}, body=data)
        handled = feature_mnemonics.handle_post_raw(h, path.split("?", 1)[0])
        self.assertTrue(handled, path)
        return h

    def test_default_set_and_pegs_routes(self):
        h = self._get("/api/mnemonics")
        self.assertEqual(h.status, 200)
        body = h.sent[1]
        self.assertTrue(body["ok"])
        self.assertEqual(len(body["sets"]), 1)
        default_id = body["default_set_id"]
        self.assertTrue(body["sets"][0]["is_default"])
        self.assertIn("ai_weave_available", body["capabilities"])
        hp = self._get("/api/mnemonics/pegs?set=%s" % default_id)
        self.assertEqual(hp.status, 200)
        pegs = hp.sent[1]["pegs"]
        self.assertEqual(len(pegs), 100)
        p48 = [p for p in pegs if p["slot"] == "48"][0]
        self.assertEqual((p48["character"], p48["action"], p48["initials"]), ("david gutta", "Disk jockey", "DG"))
        # ensure_default_set is idempotent
        again = mnemonic_db.ensure_default_set()
        self.assertEqual(again["id"], default_id)
        self.assertEqual(again["peg_count"], 100)

    def test_encode_and_decode_routes(self):
        h = self._post_json("/api/mnemonics/encode", {"number": "480129", "chunk_size": 4})
        self.assertEqual(h.status, 200)
        data = h.sent[1]
        self.assertEqual(data["number"], "480129")
        self.assertEqual([c["digits"] for c in data["chunks"]], ["4801", "29"])
        self.assertEqual(data["chunks"][0]["pairs"][0]["slot"], "48")
        self.assertIn("david gutta", data["story"])
        h2 = self._post_json("/api/mnemonics/encode", {"number": "00123", "chunk_size": 2})
        self.assertEqual(h2.status, 200)
        self.assertEqual([c["digits"] for c in h2.sent[1]["chunks"]], ["00", "12", "3"])
        self.assertEqual(h2.sent[1]["chunks"][-1]["pairs"][0]["slot"], "03")
        bad = self._post_json("/api/mnemonics/encode", {"number": "12x"})
        self.assertEqual(bad.status, 400)
        hd = self._post_json("/api/mnemonics/decode", {"text": "david gutta, Orphan Annie"})
        self.assertEqual(hd.status, 200)
        self.assertEqual(hd.sent[1]["digits"], "4801")

    def test_set_crud_peg_edit_and_import_export(self):
        listing = mnemonic_db.list_sets()
        default_id = listing["default_set_id"]
        created = self._post_json("/api/mnemonics/sets", {"name": "My pegs", "copy_from": "default"})
        self.assertEqual(created.status, 200)
        new_set = created.sent[1]["set"]
        self.assertEqual(new_set["name"], "My pegs")
        self.assertEqual(new_set["peg_count"], 100)
        new_id = new_set["id"]
        # edit one peg
        edited = self._patch_json("/api/mnemonics/pegs/%s/48" % new_id, {"character": "My Jockey", "action": "spinning discs", "initials": "mj"})
        self.assertEqual(edited.status, 200)
        self.assertEqual(edited.sent[1]["peg"]["initials"], "MJ")
        pegs = mnemonic_db.get_pegs(new_id)["pegs"]
        self.assertEqual([p["character"] for p in pegs if p["slot"] == "48"][0], "My Jockey")
        # default set was not changed
        dpegs = mnemonic_db.get_pegs(default_id)["pegs"]
        self.assertEqual([p["character"] for p in dpegs if p["slot"] == "48"][0], "david gutta")
        # rename
        ren = self._patch_json("/api/mnemonics/sets/%s" % new_id, {"name": "Renamed pegs"})
        self.assertEqual(ren.status, 200)
        self.assertEqual(ren.sent[1]["set"]["name"], "Renamed pegs")
        # reset restores defaults
        rst = self._patch_json("/api/mnemonics/sets/%s" % new_id, {"reset": True})
        self.assertEqual(rst.sent[1]["pegs"][48]["character"], "david gutta")
        # CSV import upload
        csv_data = b"Decimal,Initial,Character,Action\n48,DG,Uploaded Hero,leaping tall buildings\nnot-a-slot,X,Bad,row\n"
        imp = self._post_raw("/api/mnemonics/sets/%s/import?filename=pegs.csv" % new_id, "pegs.csv", csv_data)
        self.assertEqual(imp.status, 200)
        ib = imp.sent[1]
        self.assertEqual(ib["imported"], 1)
        self.assertEqual(ib["skipped"], 1)
        self.assertEqual([p for p in ib["pegs"] if p["slot"] == "48"][0]["character"], "Uploaded Hero")
        # JSON import
        jimp = self._post_json("/api/mnemonics/sets/%s/import" % new_id, {"pegs": [{"slot": "01", "character": "Annie Up", "action": "waving"}]})
        self.assertEqual(jimp.status, 200)
        self.assertEqual([p for p in jimp.sent[1]["pegs"] if p["slot"] == "01"][0]["character"], "Annie Up")
        # exports
        hcsv = self._get("/api/mnemonics/export?set=%s&format=csv" % new_id)
        self.assertEqual(hcsv.status, 200)
        self.assertIn("text/csv", hcsv.response_headers.get("Content-Type", ""))
        self.assertIn("attachment;", hcsv.response_headers.get("Content-Disposition", ""))
        text_csv = hcsv.wfile.getvalue().decode("utf-8")
        self.assertTrue(text_csv.startswith("Decimal,Initial,Character,Action"))
        self.assertEqual(len(number_memory.parse_import_csv(text_csv)["pegs"]), 100)
        hxlsx = self._get("/api/mnemonics/export?set=%s&format=xlsx" % new_id)
        self.assertEqual(number_memory.parse_import_bytes("x.xlsx", hxlsx.wfile.getvalue())["count"], 100)
        hjson = self._get("/api/mnemonics/export?set=%s&format=json" % new_id)
        self.assertEqual(len(json.loads(hjson.wfile.getvalue().decode("utf-8"))), 100)
        bad_fmt = self._get("/api/mnemonics/export?set=%s&format=pdf" % new_id)
        self.assertEqual(bad_fmt.status, 400)
        # delete default refused, custom deleted
        refused = self._delete("/api/mnemonics/sets/%s" % default_id)
        self.assertEqual(refused.status, 400)
        removed = self._delete("/api/mnemonics/sets/%s" % new_id)
        self.assertEqual(removed.status, 200)
        self.assertEqual(len(mnemonic_db.list_sets()["sets"]), 1)

    def test_stories_crud_and_study_seeding(self):
        created = self._post_json("/api/mnemonics/stories", {"number": "480129", "chunk_size": 4, "study": True})
        self.assertEqual(created.status, 200)
        story = created.sent[1]["story"]
        self.assertEqual(story["number"], "480129")
        self.assertEqual(story["chunk_count"], 2)
        self.assertEqual(created.sent[1]["study"]["added"], 2)
        sid = story["id"]
        items = ledger_db.review_queue_ext(kind="mnemonic", mode="all", limit=20)
        self.assertEqual(len(items["items"]), 2)
        for item in items["items"]:
            self.assertEqual(item["kind"], "mnemonic")
            self.assertEqual(item["card_type"], "mnemonic")
            self.assertEqual(item["topic"], "Number memory")
            self.assertEqual(item["payload"]["mode"], "scene_to_digits")
            self.assertNotIn("chunk_digits", item["payload"])
            self.assertNotIn("slot_digits", item["payload"])
            for peg in item["payload"].get("pegs", []):
                self.assertNotIn("slot", peg)
        # practice one scene -> digits
        first = items["items"][0]
        self.assertEqual(first["prompt"], "david gutta (Disk jockey) with Orphan Annie (playing with doll)")
        attempt = ledger_db.attempt(first["id"], "4801")
        self.assertTrue(attempt["correct"])
        self.assertEqual(attempt["grade"], "good")
        wrong = ledger_db.attempt(items["items"][1]["id"], "9999")
        self.assertFalse(wrong["correct"])
        self.assertEqual(wrong["grade"], "again")
        self.assertIn("Not quite", wrong["detail"]["reason"])
        # idempotent study
        again = self._post_json("/api/mnemonics/stories/%s/study" % sid, {})
        self.assertEqual(again.sent[1]["added"], 0)
        self.assertEqual(again.sent[1]["existing"], 2)
        # list/get/patch
        hlist = self._get("/api/mnemonics/stories")
        self.assertEqual(len(hlist.sent[1]["stories"]), 1)
        hget = self._get("/api/mnemonics/stories/%s" % sid)
        self.assertEqual(hget.sent[1]["story"]["chunks"][0]["digits"], "4801")
        patched = self._patch_json("/api/mnemonics/stories/%s" % sid, {"title": "My number", "story": "Picture david gutta spinning with Orphan Annie playing with her doll."})
        self.assertEqual(patched.status, 200)
        self.assertEqual(patched.sent[1]["story"]["title"], "My number")
        # delete removes story and its review cards
        deleted = self._delete("/api/mnemonics/stories/%s" % sid)
        self.assertEqual(deleted.status, 200)
        self.assertEqual(len(mnemonic_db.list_stories()), 0)
        rest = ledger_db.review_queue_ext(kind="mnemonic", mode="all", limit=20)
        self.assertEqual(len(rest["items"]), 0)

    def test_seed_pegs_review_and_grade_forward_reverse(self):
        default_id = mnemonic_db.list_sets()["default_set_id"]
        seeded = self._post_json("/api/mnemonics/sets/%s/seed" % default_id, {"direction": "forward"})
        self.assertEqual(seeded.status, 200)
        self.assertEqual(seeded.sent[1]["added"], 100)
        self.assertEqual(seeded.sent[1]["total"], 100)
        again = self._post_json("/api/mnemonics/sets/%s/seed" % default_id, {"direction": "forward"})
        self.assertEqual(again.sent[1]["added"], 0)
        self.assertEqual(again.sent[1]["existing"], 100)
        # reverse added alongside forward
        rev = self._post_json("/api/mnemonics/sets/%s/seed" % default_id, {"direction": "reverse"})
        self.assertEqual(rev.sent[1]["added"], 100)
        # inspect queue public payloads: neither mode leaks its answer
        queue = ledger_db.review_queue_ext(kind="mnemonic", mode="all", limit=100)
        self.assertEqual(len(queue["items"]), 100)
        by_prompt = {i["prompt"]: i for i in queue["items"]}
        self.assertIn("48", by_prompt)
        self.assertEqual(by_prompt["48"]["payload"]["mode"], "digit_to_peg")
        self.assertNotIn("character", by_prompt["48"]["payload"])
        self.assertNotIn("initials", by_prompt["48"]["payload"])
        with history_db._connect() as conn:
            fwd_row = conn.execute("SELECT * FROM review_items WHERE item_key = %s", ("peg:%d:48" % default_id,)).fetchone()
            rev_row = conn.execute("SELECT * FROM review_items WHERE item_key = %s", ("pegrev:%d:48" % default_id,)).fetchone()
        reverse_public = ledger_db._item_public(rev_row)
        self.assertEqual(reverse_public["payload"]["mode"], "peg_to_digit")
        self.assertNotIn("slot", reverse_public["payload"])
        self.assertEqual(reverse_public["payload"]["character"], "david gutta")
        self.assertIn("david gutta", reverse_public["prompt"])
        # grade forward by character, initials, and wrong
        res = ledger_db.attempt(by_prompt["48"]["id"], "David Gutta")
        self.assertTrue(res["correct"])
        self.assertEqual(res["kind"], "mnemonic")
        self.assertEqual(res["grade"], "good")
        res2 = ledger_db.attempt(by_prompt["30"]["id"], "CO")
        self.assertTrue(res2["correct"])
        res3 = ledger_db.attempt(int(rev_row["id"]), "48")
        self.assertTrue(res3["correct"])
        res4 = ledger_db.attempt(int(rev_row["id"]), "49")
        self.assertFalse(res4["correct"])
        self.assertEqual(res4["grade"], "again")
        self.assertIn("48", res4["explanation"])
        # item payload in attempt response stays public-safe
        self.assertNotIn("slot", res3["item"]["payload"])
        # editing a peg then re-seeding keeps review schedule and updates prompt/payload
        state_before = ledger_db.review_queue_ext(kind="mnemonic", mode="all", limit=100)
        item48 = [i for i in state_before["items"] if i["prompt"] == "48"][0]
        mnemonic_db.update_peg(default_id, "48", {"character": "DJ Dave", "action": "spinning records"})
        reseed = mnemonic_db.seed_peg_items(default_id, "forward")
        self.assertEqual(reseed["added"], 0)
        state_after = ledger_db.review_queue_ext(kind="mnemonic", mode="all", limit=100)
        item48_after = [i for i in state_after["items"] if i["prompt"] == "48"][0]
        self.assertEqual(item48_after["id"], item48["id"])
        self.assertEqual(item48_after["reps"], item48["reps"])
        attempt_new = ledger_db.attempt(item48_after["id"], "DJ Dave")
        self.assertTrue(attempt_new["correct"])
        self.assertIn("DJ Dave", attempt_new["explanation"])

    def test_story_weave_route_and_job_handler(self):
        created = self._post_json("/api/mnemonics/stories", {"number": "4801", "chunk_size": 4})
        sid = created.sent[1]["story"]["id"]
        with mock.patch("tutor_harness.pi_mnemonic_available", return_value=False):
            h = self._post_json("/api/mnemonics/stories/%s/weave" % sid, {})
        self.assertEqual(h.status, 503)
        self.assertEqual(h.sent[1]["error_code"], "ai_unavailable")
        with mock.patch("tutor_harness.pi_mnemonic_available", return_value=True), \
             mock.patch.object(studio_jobs, "submit_mnemonic_weave_job", return_value={"id": "job_abc", "status": "pending"}):
            h2 = self._post_json("/api/mnemonics/stories/%s/weave" % sid, {})
        self.assertEqual(h2.status, 202)
        self.assertEqual(h2.sent[1]["job_id"], "job_abc")
        # handler runs Pi via app.run_mnemonic_weaver and updates the saved story
        fake_app = mock.Mock()
        fake_app.run_mnemonic_weaver.return_value = {
            "text": json.dumps({"title": "Jockey story", "story": "Picture david gutta spinning as a Disk jockey while Orphan Annie plays with doll."}),
            "seconds": 1.4,
        }
        ctx = mock.Mock(cancel_event=None, deadline_at=None, job_id="job_abc")
        with mock.patch.object(studio_jobs, "_app", return_value=fake_app):
            out = studio_jobs._handle_mnemonic_weave(self.schema, {
                "story_id": sid, "number": "4801", "title": "Old", "chunks": created.sent[1]["story"]["chunks"],
            }, ctx)
        self.assertTrue(out["ok"])
        self.assertEqual(out["story"]["title"], "Jockey story")
        self.assertEqual(out["story"]["source"], "ai")
        story = mnemonic_db.get_story(sid)
        self.assertEqual(story["source"], "ai")
        self.assertIn("Orphan Annie", story["story"])
        # bad Pi output fails the job cleanly
        fake_app.run_mnemonic_weaver.return_value = {"text": "not json"}
        with mock.patch.object(studio_jobs, "_app", return_value=fake_app):
            with self.assertRaises(RuntimeError):
                studio_jobs._handle_mnemonic_weave(self.schema, {"story_id": sid, "number": "4801", "chunks": []}, ctx)

    def test_capabilities_and_tts_free_behavior(self):
        h = self._get("/api/mnemonics/capabilities")
        self.assertEqual(h.status, 200)
        data = h.sent[1]
        self.assertEqual(data["chunk_sizes"], [2, 4, 6, 8])
        self.assertEqual(data["export_formats"], ["csv", "xlsx", "json"])
        self.assertIn("ai_weave_available", data)
        self.assertIn("tts_available", data)
        # unknown story / set -> 404
        missing = self._get("/api/mnemonics/stories/999999")
        self.assertEqual(missing.status, 404)
        missing2 = self._get("/api/mnemonics/pegs?set=999999")
        self.assertEqual(missing2.status, 404)


if __name__ == "__main__":
    unittest.main()
