import json, os, sys
from datetime import datetime, timedelta
sys.path.insert(0, os.getcwd())
os.environ.setdefault('ZIVO_DATABASE_URL', os.environ.get('ZIVO_DATABASE_URL') or 'postgresql:///zivo_tutor_test')
import history_db as h
h.init_db(force=False)

TABLES = [
    "chat_sessions", "documents", "document_collections", "goal_spaces", "quiz_packs",
    "question_bank", "exam_sessions", "study_plan_items", "lms_feeds", "calendar_feed",
    "app_settings", "review_sync_state", "writing_reviews", "learner_profile", "learner_memories",
    "vocabulary_entries", "dictation_vocab", "session_recaps", "daily_tasks", "daily_state",
    "focus_sessions", "weekly_reviews", "webhook_endpoints", "answer_cache",
]
with h._connect() as conn:
    conn.execute("TRUNCATE TABLE " + ", ".join(TABLES) + " RESTART IDENTITY CASCADE")

h.update_learner_profile({"name": "Asha", "location": "Pune", "onboarded": True})
goal = h.create_goal_space("Biology final", "Cells, genetics and ecology", "2027-01-15")
plan = h.add_plan_item("Review cell cycle", topic="Cells", kind="session", duration_min=25, starts_at="2027-01-05T18:00:00")

quiz = {
    "question": "Why does ice float on water?",
    "options": ["Ice is warmer than liquid water", "Ice is less dense than liquid water", "Ice has trapped air", "Ice is salty"],
    "answer": 1,
    "explanation": "Water expands when it freezes into an open lattice, so ice is less dense.",
}
r1 = h.save_turn('qa-habits-chat', 'Why does ice float on water?', 'Ice floats because solid water is less dense than liquid water.', quiz=quiz)

# Nine evening sessions across past days so the rhythm suggestion is reliable at 21:00.
when = datetime.now().astimezone().replace(hour=21, minute=15, second=0, microsecond=0)
for i in range(1, 10):
    sid = 'qa-rhythm-%d' % i
    h.save_turn(sid, 'Evening study check %d' % i, 'A calm evening study session %d.' % i)
    ts = when - timedelta(days=i)
    with h._connect() as conn:
        conn.execute("UPDATE chat_sessions SET created_at = %s, updated_at = %s WHERE id = %s", (ts, ts, sid))
        conn.execute("UPDATE messages SET created_at = %s WHERE session_id = %s", (ts, sid))

learned = h.learn_dictation_corrections('I use pie torch for tensors', 'I use PyTorch for tensors')

print(json.dumps({
    "goal": goal["id"],
    "plan": plan["id"],
    "assistant": r1["assistant_message_id"],
    "dict_vocab": learned[0]["id"] if learned else None,
}))
