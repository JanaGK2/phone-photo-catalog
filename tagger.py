"""Tag phone photos locally with a vision model (Ollama) and a sensitive-content detector (NudeNet).

Read-only towards the photos: it never writes to, moves or deletes them. Results go to a CSV
in the data folder. See README.md for the full workflow.

Usage:
  python tagger.py sample                 # pick a stratified pilot sample (sample.txt)
  python tagger.py run MODEL OUT.csv [N]  # tag the first N photos of sample.txt
  python tagger.py list                   # list every image under the photo folder (all.txt)
  python tagger.py full MODEL             # tag everything in all.txt -> results.csv (resumable)

Settings (environment variables):
  PHOTO_TAGGER_PHOTOS  folder with the copied phone photos (default ~/Pictures/Phone Pictures)
  PHOTO_TAGGER_DATA    folder for lists, results, logs and progress page (default ~/photo-tagging)
"""
import base64, csv, io, json, os, random, re, subprocess, sys, time
from collections import defaultdict
from pathlib import Path

import requests
from PIL import Image, ImageOps

ROOT = Path(os.environ.get("PHOTO_TAGGER_PHOTOS", Path.home() / "Pictures" / "Phone Pictures")).expanduser()
HERE = Path(os.environ.get("PHOTO_TAGGER_DATA", Path.home() / "photo-tagging")).expanduser()
HERE.mkdir(parents=True, exist_ok=True)
OLLAMA = "http://localhost:11434/api/chat"
IMG_EXT = {".jpg", ".jpeg", ".png", ".webp", ".heic"}

# What counts as sensitive is kept in a local, untracked file (local_rules.py).
# local_rules_example.py shows the format with generic wording.
try:
    import local_rules as RULES
except ImportError:
    import local_rules_example as RULES

CATEGORIES = [
    "selfie/outfit", "person", "selfie-couple", "people-group", "conference/event-talk", "food",
    "clothes-accessories", "travel/landscape", "bill/invoice/receipt", "loyalty-card/barcode",
    "sensitive-document", "handwritten-note/drawing", "skin/wound/medical",
    "screenshot-other", "other",
]
SETTINGS = ["travel", "home", "restaurant/cafe", "office/work", "event", "outdoors/nature",
            "city/street", "vehicle/airplane", "shop", "screen", "unknown"]
PEOPLE_CATS = {"selfie/outfit", "person", "selfie-couple", "people-group", "skin/wound/medical"}
SCHEMA = {
    "type": "object",
    "properties": {
        "description": {"type": "string"},
        "category": {"type": "string", "enum": CATEGORIES},
        "setting": {"type": "string", "enum": SETTINGS},
        "keywords": {"type": "array", "items": {"type": "string"}},
        "visible_text": {"type": "string"},
        "is_sensitive": {"type": "boolean"},
        "sensitive_visual": {"type": "string", "enum": ["none", "partial", "full"]},
    },
    "required": ["description", "category", "setting", "keywords", "visible_text",
                 "is_sensitive", "sensitive_visual"],
}
PROMPT = (
    "You catalogue personal photos for search. Look at the image and reply with JSON only:\n"
    "- description: one short sentence of what is clearly visible. Do not guess specifics you "
    "cannot see (e.g. say 'a car', not a specific brand or model, unless it is clearly visible).\n"
    "- category: exactly one of these:\n"
    "  selfie/outfit = one person as main subject in a selfie, mirror shot or full-body outfit photo;\n"
    "  person = one person as main subject, not a selfie;\n"
    "  selfie-couple = exactly two people posing together or in a selfie;\n"
    "  people-group = three or more people;\n"
    "  travel/landscape = scenery, sights or places with NO person as main subject;\n"
    "  conference/event-talk = conferences, presentations, stages, slides, speakers, audiences, "
    "trade fairs, seminars or meetings; use this even when people are visible;\n"
    "  clothes-accessories = clothing, shoes, handbags, jewellery, watches, sunglasses or other "
    "accessories shown without a person as main subject (also product photos and shop screenshots);\n"
    f"  sensitive-document = {RULES.SENSITIVE_DOCUMENT};\n"
    "  food; bill/invoice/receipt; loyalty-card/barcode; handwritten-note/drawing; "
    "skin/wound/medical; screenshot-other (a phone screenshot that fits no other category; if a "
    "screenshot shows e.g. a bag, food, a receipt or a person, use that category instead); other.\n"
    "  If a person is the main subject, ALWAYS use a person category even on a trip.\n"
    f"- setting: one of {SETTINGS}.\n"
    "- keywords: 5-10 lowercase search keywords (objects, place type, activity, colours, text topics).\n"
    "- visible_text: a short summary of any readable text. For sensitive documents write exactly "
    "\"[redacted]\" and never copy names, numbers or codes.\n"
    f"- is_sensitive: true if {RULES.IS_SENSITIVE}; else false.\n"
    f"- sensitive_visual: {RULES.SENSITIVE_VISUAL}"
)
# Labels of the local detector (NudeNet) that put a photo on the review list.
DETECTOR_CLASSES = set(RULES.DETECTOR_CLASSES)

def visual_level(det_max, model_level, category):
    """none / check / likely. Nothing is moved automatically; check and likely go to review."""
    if model_level == "full" or (det_max >= 0.75 and category in PEOPLE_CATS):
        return "likely"
    if model_level == "partial" or det_max >= 0.75 or (det_max >= 0.6 and category in PEOPLE_CATS):
        return "check"
    return "none"

def year_of(name):
    m = re.search(r"(20\d\d)[-_]?(\d\d)[-_]?(\d\d)", name)
    return m.group(1) if m else "unknown"

def date_from_name(name):
    m = re.search(r"(20\d\d)[-_]?(\d\d)[-_]?(\d\d)[-_]?(\d\d)[-_]?(\d\d)[-_]?(\d\d)", name)
    if m:
        y, mo, d, h, mi, s = m.groups()
        return f"{y}-{mo}-{d} {h}:{mi}:{s}"
    return ""

def make_sample():
    rnd = random.Random(20261220)
    cam = [p for p in (ROOT / "Camera").iterdir() if p.suffix.lower() in IMG_EXT]
    shots = [p for p in (ROOT / "Screenshots").iterdir() if p.suffix.lower() in IMG_EXT]
    by_year = defaultdict(list)
    for p in cam:
        by_year[year_of(p.name)].append(p)
    # proportional allocation, at least 3 per year
    total = len(cam)
    alloc = {y: max(3, round(100 * len(v) / total)) for y, v in by_year.items()}
    while sum(alloc.values()) > 100:
        y = max(alloc, key=alloc.get); alloc[y] -= 1
    while sum(alloc.values()) < 100:
        y = max(by_year, key=lambda k: len(by_year[k]) / alloc[k]); alloc[y] += 1
    picked = []
    for y, n in sorted(alloc.items()):
        picked += rnd.sample(by_year[y], min(n, len(by_year[y])))
    rest = [p for p in cam if p not in set(picked)]
    picked += rnd.sample(rest, 100 - len(picked))
    picked += rnd.sample(shots, 50)
    (HERE / "sample.txt").write_text("\n".join(str(p) for p in picked) + "\n")
    print("Camera per year:", dict(sorted(alloc.items())), "| Screenshots: 50")

def exif_dates(paths):
    out = subprocess.run(
        ["exiftool", "-j", "-q", "-DateTimeOriginal", "-CreateDate", *map(str, paths)],
        capture_output=True, text=True).stdout
    res = {}
    for r in json.loads(out or "[]"):
        d = r.get("DateTimeOriginal") or r.get("CreateDate") or ""
        res[r["SourceFile"]] = d.replace(":", "-", 2) if d else ""
    return res

def downscale(path):
    im = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
    im.thumbnail((1024, 1024))
    buf = io.BytesIO(); im.save(buf, "JPEG", quality=85)
    return buf.getvalue()

def ask_model(model, jpg):
    r = requests.post(OLLAMA, timeout=90, json={
        "model": model, "stream": False, "think": False, "format": SCHEMA,
        "options": {"temperature": 0, "num_predict": 400, "num_ctx": 4096},
        "messages": [{"role": "user", "content": PROMPT,
                      "images": [base64.b64encode(jpg).decode()]}],
    })
    r.raise_for_status()
    return json.loads(r.json()["message"]["content"])

def make_all():
    paths = sorted(str(p) for p in ROOT.rglob("*")
                   if p.is_file() and p.suffix.lower() in IMG_EXT and not p.name.startswith("."))
    (HERE / "all.txt").write_text("\n".join(paths) + "\n")
    print(len(paths), "images")

def write_progress(done_rows, total, started, done_this_run, out_csv):
    import datetime as dt
    from collections import Counter
    n = len(done_rows); errs = sum(1 for r in done_rows if r.get("error"))
    elapsed = time.time() - started
    rate = done_this_run / elapsed * 3600 if elapsed > 60 and done_this_run else 0
    eta = (dt.datetime.now() + dt.timedelta(hours=(total - n) / rate)).strftime("%a %H:%M") if rate else "calculating…"
    pct = 100 * n / total if total else 0
    cats = Counter(r.get("category") or "error" for r in done_rows).most_common()
    sens = sum(1 for r in done_rows if r.get("model_sensitive") in (True, "True"))
    vis = sum(1 for r in done_rows if r.get("sensitive_visual") in ("check", "likely"))
    rows = "".join(f"<tr><td>{k}</td><td>{v}</td></tr>" for k, v in cats)
    finished = n >= total
    (HERE / "progress.html").write_text(
        "<!DOCTYPE html><meta charset=utf-8>" + ("" if finished else "<meta http-equiv=refresh content=60>") +
        "<title>Photo tagging progress</title><style>body{font:15px system-ui;margin:24px;max-width:640px}"
        ".bar{background:#eee;border-radius:6px;height:22px}.bar div{background:#2a7;height:22px;border-radius:6px}"
        "td{padding:2px 12px 2px 0}</style>"
        f"<h2>Photo tagging {'— FINISHED' if finished else 'in progress'}</h2>"
        f"<div class=bar><div style='width:{pct:.1f}%'></div></div>"
        f"<p><b>{n:,} / {total:,}</b> photos ({pct:.1f}%)<br>Speed: {rate:,.0f} photos/hour<br>"
        f"Estimated finish: {eta} (Mac local time)<br>Errors: {errs}<br>"
        f"Flagged for your review so far: {sens} sensitive documents, {vis} sensitive images<br>"
        f"Last update: {dt.datetime.now().strftime('%a %H:%M:%S')}</p>"
        f"<h3>Categories so far</h3><table>{rows}</table>"
        "<p><small>Reads photos only; nothing is moved or changed. Page refreshes every minute.</small></p>")

MAX_MODEL_BYTES = 24e9  # gemma4 starts ~31 GB incl. cache; Ollama/MLX memory creeps up over time

def model_size(model):
    try:
        for m in requests.get("http://localhost:11434/api/ps", timeout=10).json().get("models", []):
            if m["name"] == model:
                return m.get("size", 0)
    except Exception:
        pass
    return 0

def watchdog(model, limit=MAX_MODEL_BYTES):
    """Unload the model when Ollama's memory has grown; the next request reloads it fresh."""
    size = model_size(model)
    if size > limit:
        requests.post("http://localhost:11434/api/generate",
                      json={"model": model, "keep_alive": 0}, timeout=60)
        print(f"WATCHDOG: model was {size/1e9:.0f} GB, unloaded to free memory", flush=True)

def run(model, out_csv, limit=None, listfile="sample.txt"):
    from nudenet import NudeDetector
    det = NudeDetector()
    paths = [l for l in (HERE / listfile).read_text().splitlines() if l][:limit]
    dates = {}
    for k in range(0, len(paths), 500):
        dates.update(exif_dates(paths[k:k + 500]))
    tmp = HERE / "tmp"; tmp.mkdir(exist_ok=True)
    fields = ["path", "folder", "date", "category", "setting", "keywords", "description",
              "visible_text", "model_sensitive", "model_visual", "detector_max", "sensitive_visual", "detector_labels",
              "model_seconds", "detector_seconds", "total_seconds", "error"]
    out = HERE / out_csv
    done = set()
    if out.exists():
        done = {r["path"] for r in csv.DictReader(open(out)) if not r["error"]}
        keep = [r for r in csv.DictReader(open(out)) if not r["error"]]
    all_rows = list(keep) if done else []
    started, n_run = time.time(), 0
    with open(out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields); w.writeheader()
        for r in all_rows:
            w.writerow(r)
        for i, p in enumerate(paths, 1):
            if p in done:
                continue
            row = {"path": p, "folder": Path(p).parent.name,
                   "date": dates.get(p) or date_from_name(Path(p).name)}
            t0 = time.time()
            try:
                jpg = downscale(p)
                t1 = time.time()
                try:
                    j = ask_model(model, jpg)
                except Exception:
                    j = ask_model(model, jpg)  # one retry
                t2 = time.time()
                tp = tmp / "n.jpg"; tp.write_bytes(jpg)
                hits = [d for d in det.detect(str(tp))
                        if d["class"] in DETECTOR_CLASSES and d["score"] >= 0.6]
                nn_max = max([h["score"] for h in hits], default=0.0)
                tp.unlink()
                t3 = time.time()
                row.update(category=j.get("category", ""),
                           setting=j.get("setting", ""),
                           model_visual=j.get("sensitive_visual", ""),
                           detector_max=round(nn_max, 3),
                           keywords="; ".join(j.get("keywords", [])),
                           description=j.get("description", ""),
                           visible_text=j.get("visible_text", ""),
                           model_sensitive=bool(j.get("is_sensitive")),
                           sensitive_visual=visual_level(nn_max, j.get("sensitive_visual"), j.get("category")),
                           detector_labels="; ".join(sorted({h["class"] for h in hits})),
                           model_seconds=round(t2 - t1, 2),
                           detector_seconds=round(t3 - t2, 2))
            except Exception as e:
                row["error"] = repr(e)[:200]
            row["total_seconds"] = round(time.time() - t0, 2)
            w.writerow(row); f.flush()
            all_rows.append(row); n_run += 1
            if n_run % 5 == 0:
                watchdog(model, 20e9)
            if n_run % 10 == 0 or i == len(paths):
                write_progress(all_rows, len(paths), started, n_run, out_csv)
            print(f"{i}/{len(paths)} {row['total_seconds']}s {row.get('category','')} {row.get('error','')}", flush=True)
        write_progress(all_rows, len(paths), started, max(n_run, 1), out_csv)

if __name__ == "__main__":
    if sys.argv[1] == "sample":
        make_sample()
    elif sys.argv[1] == "list":
        make_all()
    elif sys.argv[1] == "full":
        run(sys.argv[2], "results.csv", None, "all.txt")
    else:
        run(sys.argv[2], sys.argv[3], int(sys.argv[4]) if len(sys.argv) > 4 else None)
