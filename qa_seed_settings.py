import json, runpy, io, contextlib
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    g = runpy.run_path('qa_seed_buttons.py')
seed = json.loads([l for l in buf.getvalue().split('\n') if l.strip().startswith('{')][-1])
import history_db as h
r = h.save_turn('old-chat', 'Old question about photosynthesis.', 'Old answer about chloroplasts. Light powers the Calvin cycle.')
with h._connect() as conn:
    conn.execute("UPDATE chat_sessions SET created_at = now() - interval '60 days', updated_at = now() - interval '60 days' WHERE id = 'old-chat'")
    conn.execute("UPDATE chat_sessions SET goal_space_id = %s, metadata = metadata || '{\"persona\":\"exam\"}'::jsonb WHERE id = 'btn-1'", (seed['goal'],))
print(json.dumps(seed))
