"""Build a local-only review page (thumbnails load from the original files)."""
import csv, html, os, sys, urllib.parse
from collections import Counter
from pathlib import Path

DATA = Path(os.environ.get("PHOTO_TAGGER_DATA", Path.home() / "photo-tagging")).expanduser()
src = DATA / (sys.argv[1] if len(sys.argv) > 1 else "pilot_results.csv")
out = DATA / (sys.argv[2] if len(sys.argv) > 2 else "pilot_review.html")
rows = list(csv.DictReader(open(src)))

def visual(x):
    return x.get("sensitive_visual") or "none"

def flagged(x):
    return x.get("model_sensitive") == "True" or visual(x) in ("check", "likely", "True")

rows.sort(key=lambda x: (not flagged(x), x["category"]))
counts = Counter(x["category"] or "ERROR" for x in rows)
cards = []
for x in rows:
    flags = []
    if x.get("model_sensitive") == "True": flags.append("SENSITIVE")
    if visual(x) in ("check", "likely", "True"): flags.append("REVIEW:" + visual(x).upper())
    e = html.escape
    cards.append(
        f'<div class="c{" s" if flags else ""}"><img loading="lazy" src="file://{urllib.parse.quote(x["path"])}">'
        f'<b>{e(x["category"] or "ERROR")}</b> <i>{e(x.get("setting", ""))}</i> <span class=f>{" ".join(flags)}</span><br>'
        f'<small>{e(x["date"][:10])} · {e(x["path"].split("/")[-2])}</small><p>{e(x["description"])}</p>'
        f'<small>{e(x["keywords"])}</small><br><small>Text: {e(x["visible_text"][:150])}</small></div>')
summary = " · ".join(f"{k} {v}" for k, v in counts.most_common())
open(out, "w").write(
    "<!DOCTYPE html><meta charset=utf-8><title>Pilot review</title><style>"
    "body{font:13px system-ui;margin:16px}#g{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:12px}"
    ".c{border:1px solid #ccc;border-radius:8px;padding:8px}.s{border:2px solid #d33}.f{color:#d33;font-weight:600}"
    "img{width:100%;height:200px;object-fit:contain;background:#eee}p{margin:4px 0}</style>"
    f"<h2>Pilot review: {len(rows)} photos (flagged first, red border)</h2><p>{e(summary)}</p><div id=g>"
    + "".join(cards) + "</div>")
print("wrote", out)
