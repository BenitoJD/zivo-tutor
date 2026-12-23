import hashlib, json, os, sys
sys.path.insert(0, os.getcwd())
os.environ['ZIVO_DATABASE_URL'] = 'postgresql:///zivo_tutor_test'
import history_db as h
h.init_db(force=False)

TABLES = ["chat_sessions", "documents", "document_collections", "goal_spaces", "quiz_packs",
          "question_bank", "exam_sessions", "study_plan_items", "lms_feeds", "calendar_feed",
          "app_settings", "review_sync_state", "writing_reviews", "learner_profile", "learner_memories"]
with h._connect() as conn:
    conn.execute("TRUNCATE TABLE " + ", ".join(TABLES) + " RESTART IDENTITY CASCADE")

def sha(t): return hashlib.sha256(t.encode('utf-8')).hexdigest()

# --- Collections -------------------------------------------------------------
bio = h.create_document_collection("Biology")
phys = h.create_document_collection("Physics")

# --- Documents ---------------------------------------------------------------
csv_text = "name,score\nAda,10\nLinus,9\nAda,12\n"
csv_meta = {"format": "csv", "rows": 3, "columns": 2, "profile": {"rows_total": 3, "columns": [
    {"name": "name", "type": "text", "missing": 0, "unique": 2, "examples": ["Ada", "Linus"]},
    {"name": "score", "type": "integer", "missing": 0, "unique": 3, "min": 9, "max": 12, "mean": 10.33}]}}
csv_doc = h.save_document("btn-scores.csv", "csv", csv_text, sha256=sha(csv_text), meta=csv_meta)["document"]
h.set_document_pinned(csv_doc["id"], True)
h.set_document_collection(csv_doc["id"], bio["id"])

notes = "Photosynthesis converts sunlight, water and carbon dioxide into glucose and oxygen inside chloroplasts."
notes_meta = {"format": "png", "ocr_confidence": 62.0, "pages": 1}
notes_doc = h.save_document("btn-notes.png", "png", notes, sha256=sha(notes), meta=notes_meta)["document"]
h.set_document_collection(notes_doc["id"], bio["id"])

xss_text = "<script>window.__xss=1</script> Density is mass per unit volume. <img src=x onerror=\"window.__xss=2\">"
xss_name = 'xss <img src=x onerror="window.__xss=3">.txt'
xss_doc = h.save_document(xss_name, "txt", xss_text, sha256=sha(xss_text), meta={"format": "txt"})["document"]

physics_text = "Newton's second law: force equals mass times acceleration."
phys_doc = h.save_document("btn-physics.txt", "txt", physics_text, sha256=sha(physics_text), meta={"format": "txt"})["document"]

# --- Profile + goal ----------------------------------------------------------
h.update_learner_profile({"name": "Asha", "location": "Pune"})
goal = h.create_goal_space("Biology final", "Cells, genetics and ecology", "2027-01-15")

# --- Sessions ----------------------------------------------------------------
quiz = {"question": "Why does ice float on water?", "options": ["Ice is warmer", "Ice is less dense than liquid water", "Ice has trapped air", "Ice is salty"], "answer": 1, "explanation": "Water expands when it freezes into an open lattice, so ice is less dense."}
cloze = {"type": "cloze", "title": "Density blanks", "items": [{"text": "Density equals {{mass|the mass}} divided by {{volume|the volume}}."}], "explanation": "Mass over volume."}
short = {"type": "shortanswer", "title": "Water density", "prompt": "What is the density of water in kg/m3?", "accepted": ["1000"], "numeric": {"value": 1000, "tolerance": 1}, "explanation": "About 1000 kg/m3.", "hint": "One litre has a mass of one kilogram."}
worked = {"type": "worked", "title": "Block density", "problem": "A 2 kg block has volume 0.004 m3. Find its density.", "steps": [
    {"title": "Formula", "detail": "Density is mass over volume.", "expr": "rho = m / V"},
    {"title": "Substitute", "detail": "Use kg and m3.", "expr": "rho = 2 / 0.004 = 500"},
    {"title": "State", "detail": "Include the unit.", "expr": "rho = 500 kg/m3"}],
    "answer": {"value": 500, "tolerance": 0.5, "unit": "kg/m3"}, "hints": ["Mass divided by volume.", "Unit is kg/m3."], "explanation": "The density is 500 kg/m3."}
r1 = h.save_turn("btn-1", "Explain density with the ice example.", "Density compares mass to volume. Ice floats because $\\rho_{ice} < \\rho_{water}$.", quiz=quiz, blocks=[cloze, short, worked], sources=[{"n": 1, "title": "Density guide", "url": "https://example.org/density", "site": "example.org"}])
h.save_quiz_hint(message_id=r1["assistant_message_id"], rung=1, hint="Think about why solid water takes up more space than liquid water.")

fc = {"type": "flashcards", "title": "Water cards", "cards": [{"front": "Why does ice float?", "back": "It is less dense than liquid water."}, {"front": "What is density?", "back": "Mass per unit volume."}]}
r2 = h.save_turn("btn-2", "Give me two flashcards about water.", "Here are two cards about water and density.", blocks=[fc])
r3 = h.save_turn("btn-3", "Study habits check-in.", "Short focused sessions with active recall beat long passive rereading. Try a 25 minute block, then quiz yourself.")
short_a = {"type": "shortanswer", "title": "First short", "prompt": "What is 2 + 2?", "accepted": ["4"], "explanation": "Four."}
short_b = {"type": "shortanswer", "title": "Second short", "prompt": "What is 3 + 3?", "accepted": ["6"], "explanation": "Six."}
r4 = h.save_turn("btn-4", "Two short checks in one reply.", "Try both checks below.", blocks=[short_a, short_b])

# --- Pack, bank, LMS feed ----------------------------------------------------
pack = h.create_quiz_pack("Seeded cells pack", "Cells", "btn-notes.png", [
    {"question": "Which organelle makes ATP?", "options": ["Nucleus", "Mitochondria", "Ribosome", "Golgi"], "answer": 1, "explanation": "Mitochondria produce most ATP."},
    {"question": "Where is DNA stored in a eukaryote?", "options": ["Cytoplasm", "Nucleus", "Membrane", "Vacuole"], "answer": 1, "explanation": "Most DNA sits in the nucleus."},
])
feed = h.add_lms_feed("Canvas Biology", "https://example.edu/feeds/class.ics?token=DEMOSECRET")
h.refresh_lms_feed(feed["id"], [{"uid": "ev-1", "summary": "Essay deadline", "start": "2026-12-20T09:00:00Z", "end": "2026-12-20T10:00:00Z", "all_day": False, "description": "Submit on Canvas", "location": "Room 4"}], etag='W/"seed"', status="ok")

print(json.dumps({"doc1": csv_doc["id"], "doc2": notes_doc["id"], "doc3": xss_doc["id"], "doc4": phys_doc["id"],
                  "bio": bio["id"], "phys": phys["id"], "goal": goal["id"], "assistant": r1["assistant_message_id"],
                  "flash_msg": r2["assistant_message_id"], "plain_msg": r3["assistant_message_id"], "two_blocks_msg": r4["assistant_message_id"],
                  "pack": pack["pack_id"], "feed": feed["id"]}))
