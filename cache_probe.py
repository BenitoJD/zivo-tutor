#!/usr/bin/env python3
"""Measure Zivo's Pi-only prompt caching on the live local server.

Each message is a real Pi tutor RPC turn (persistent Pi session + static Zivo
system prompt, max thinking every turn). Prints per-turn prompt/cached token
counts + hit rate from Pi's usage events, then the aggregate /api/cache_stats
(tutor + diagram roles). The first call after cache eviction is cold; follow-up
turns reuse the static prefix and growing Pi session history.
"""
import json, sys, time, urllib.request

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:8787"

def post(path, obj, timeout=300):
    req = urllib.request.Request(BASE + path, data=json.dumps(obj).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)

def get(path):
    with urllib.request.urlopen(BASE + path, timeout=30) as r:
        return json.load(r)

sid = "cache-probe-" + str(int(time.time()))
for i, q in enumerate(["hi", "What is a variable? Keep it short.", "And what is a constant? Keep it short.", "Thanks."], 1):
    t = time.time(); j = post("/api/chat", {"session_id": sid, "text": q}); c = j.get("cache") or {}
    print("turn %d  wall=%.1fs  effort=%s  prompt=%s  cached=%s  uncached=%s  hit=%s%%  reasoning=%s" % (
        i, time.time()-t, j.get("reasoning_effort"), c.get("prompt_tokens"), c.get("cached_tokens"),
        c.get("uncached_tokens"), c.get("cache_hit_rate"), c.get("reasoning_tokens")))
    if j.get("diagram_job"):
        print("  (this test turn started a background Pi diagram job; not needed for the cache measurement)")
    time.sleep(0.4)
s = get("/api/cache_stats")
print("aggregate: calls=%d prompt=%d cached=%d hit=%.1f%%" % (s.get("calls", 0), s.get("prompt_tokens", 0), s.get("cached_tokens", 0), s.get("cache_hit_rate", 0)))
