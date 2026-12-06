#!/usr/bin/env python3
"""Apply market/sampled_final/review.jsonl verdicts to all_enriched.jsonl."""
import json
from pathlib import Path

BASE = Path(__file__).resolve().parents[2] / "market" / "sampled_final"
reviews = {(r["source"], r["source_id"]): r for r in map(json.loads, open(BASE / "review.jsonl"))}
kept = []
for line in open(BASE / "all_enriched.jsonl"):
    r = json.loads(line)
    v = reviews.get((r.get("source"), r.get("source_id")))
    if v and v["verdict"] == "drop":
        continue
    if v:
        r["needs_review"], r["reviewed"] = False, True
        if v["verdict"] == "fix":
            d = v["new_direction"]
            r["primary_direction"] = d
            r["directions"] = [d] + [x for x in r.get("directions", []) if x != d]
    kept.append(r)
with open(BASE / "all_reviewed.jsonl", "w") as f:
    for r in kept:
        f.write(json.dumps(r, ensure_ascii=False) + "\n")
print(f"wrote all_reviewed.jsonl: {len(kept)}")
