"""Optional: group faces locally and tag the people you name.

Runs on the staged copies (see `archive.py stage`), before they go to the phone.
Everything stays on the Mac, in <data>/faces (face crops, embeddings, groups).

  python faces.py detect          find faces + face embeddings (resumable)
  python faces.py cluster [EPS]   group faces into people (default EPS 0.9)
  python faces.py page            build <data>/faces_naming.html: name the groups you care
                                  about, cross out wrong faces, then "Save names"
                                  (downloads face_names.json)
  python faces.py apply NAMES.json [--go]
                                  write the names into the staged copies as keywords
                                  (XMP dc:subject, IPTC Keywords, XMP PersonInImage)

Uses InsightFace with its "buffalo_l" model (downloaded on first use). That model is
licensed for non-commercial research use only.
"""
import csv, json, os, random, subprocess, sys, time
from collections import Counter, defaultdict
from pathlib import Path
import numpy as np
from PIL import Image, ImageOps

DATA = Path(os.environ.get("PHOTO_TAGGER_DATA", Path.home() / "photo-tagging")).expanduser()
STAGING, OUT = DATA / "staging", DATA / "faces"
CROPS = OUT / "crops"


def detect():
    from insightface.app import FaceAnalysis
    CROPS.mkdir(parents=True, exist_ok=True)
    os.chmod(OUT, 0o700)
    app = FaceAnalysis(name="buffalo_l", allowed_modules=["detection", "recognition"],
                       providers=["CoreMLExecutionProvider", "CPUExecutionProvider"])
    app.prepare(ctx_id=0, det_size=(640, 640))
    files = sorted(p for p in STAGING.rglob("*") if p.suffix.lower() in (".jpg", ".jpeg", ".png"))
    meta_f, done_f = OUT / "faces.csv", OUT / "done.txt"
    rows, embs, done = [], [], set()
    if meta_f.exists():
        rows = list(csv.DictReader(open(meta_f)))
        embs = list(np.load(OUT / "emb.npy")) if rows else []
        done = set(done_f.read_text().split("\n"))
    todo = [f for f in files if str(f) not in done]
    print(f"{len(files)} photos, {len(todo)} to do", flush=True)
    t0, donef = time.time(), open(done_f, "a")
    for i, f in enumerate(todo, 1):
        try:
            im = ImageOps.exif_transpose(Image.open(f)).convert("RGB")
            im.thumbnail((1280, 1280))
            for fc in app.get(np.asarray(im)[:, :, ::-1].copy()):
                x1, y1, x2, y2 = fc.bbox
                w, h = x2 - x1, y2 - y1
                if fc.det_score < 0.6 or min(w, h) < 36:
                    continue
                fid = len(rows)
                box = (max(0, x1 - .25 * w), max(0, y1 - .25 * h), min(im.width, x2 + .25 * w), min(im.height, y2 + .25 * h))
                im.crop(box).resize((112, 112)).save(CROPS / f"{fid}.jpg", quality=85)
                rows.append({"id": fid, "path": str(f), "score": round(float(fc.det_score), 3), "size": int(min(w, h))})
                embs.append(fc.normed_embedding.astype(np.float32))
        except Exception as e:
            print("error", f.name, e, flush=True)
        donef.write(str(f) + "\n")
        if i % 250 == 0 or i == len(todo):
            donef.flush()
            with open(meta_f, "w", newline="") as m:
                w = csv.DictWriter(m, fieldnames=["id", "path", "score", "size"]); w.writeheader(); w.writerows(rows)
            np.save(OUT / "emb.npy", np.array(embs, dtype=np.float32).reshape(-1, 512))
            r = i / (time.time() - t0)
            print(f"{i}/{len(todo)} photos, {len(rows)} faces, ~{(len(todo) - i) / r / 60:.0f} min left", flush=True)


def cluster(eps=0.9, min_samples=4, outlier=0.45):
    from sklearn.cluster import DBSCAN
    rows = list(csv.DictReader(open(OUT / "faces.csv")))
    X = np.load(OUT / "emb.npy")[: len(rows)]
    keep = np.array([float(r["score"]) >= 0.7 and int(r["size"]) >= 48 for r in rows])
    lab = np.full(len(rows), -1)
    lab[keep] = DBSCAN(eps=eps, min_samples=min_samples).fit_predict(X[keep])
    for k in set(lab) - {-1}:  # drop faces far from their group's centre (chaining)
        idx = np.where(lab == k)[0]
        m = X[idx].mean(0); m /= np.linalg.norm(m)
        lab[idx[X[idx] @ m < outlier]] = -1
    ids, counts = np.unique(lab[lab >= 0], return_counts=True)
    order = {old: new for new, old in enumerate(ids[np.argsort(-counts)])}
    with open(OUT / "clusters.csv", "w", newline="") as f:
        w = csv.writer(f); w.writerow(["face_id", "cluster", "path"])
        for r, l in zip(rows, lab):
            w.writerow([r["id"], order.get(l, -1), r["path"]])
    print(f"{len(rows)} faces, {len(ids)} groups, biggest {sorted(counts, reverse=True)[:10]}")


PAGE = """<!DOCTYPE html><html lang="en"><meta charset="utf-8"><title>Name the people</title>
<style>
:root{--bg:#fff;--fg:#1a1a1a;--mut:#666;--line:#ddd;--card:#f7f7f7;--acc:#257de0}
@media(prefers-color-scheme:dark){:root{--bg:#1b1b1b;--fg:#eee;--mut:#aaa;--line:#3a3a3a;--card:#252525;--acc:#338ced}}
body{font:15px/1.4 system-ui;margin:0;background:var(--bg);color:var(--fg)}
header{position:sticky;top:0;z-index:2;background:var(--bg);border-bottom:1px solid var(--line);padding:12px 20px;display:flex;gap:16px;align-items:center;flex-wrap:wrap}
header p{margin:0;color:var(--mut);font-size:13px;flex:1;min-width:300px}
button{font:inherit;padding:8px 14px;border-radius:8px;border:0;background:var(--acc);color:#fff;cursor:pointer}
main{padding:12px 20px 60px;max-width:1300px}
.grp{border:1px solid var(--line);border-radius:12px;padding:12px;margin:12px 0;background:var(--card)}
.grp.named{border-color:var(--acc)}.top{display:flex;gap:12px;align-items:center;flex-wrap:wrap;margin-bottom:8px}
.top span,label{color:var(--mut);font-size:13px}
input[type=text]{font:inherit;padding:6px 10px;border-radius:8px;border:1px solid var(--line);background:var(--bg);color:var(--fg);width:240px}
.faces{display:flex;flex-wrap:wrap;gap:6px}.faces img{width:84px;height:84px;border-radius:8px;cursor:pointer;border:3px solid transparent}
.faces img.out{opacity:.3;border-color:#d0453a}
</style>
<header><strong>Name the people</strong><p>One box per person as grouped, biggest first. Name only the people you care about.
Same name on two boxes = same person. Click a face that doesn't belong to cross it out. Tick "mixed" if a box is several people.
Everything stays on this computer. <span id="cnt"></span></p><button id="save">Save names</button></header>
<main id="m"></main>
<script>
const DATA=__DATA__,K='face-names',st=JSON.parse(localStorage.getItem(K)||'{}'),m=document.getElementById('m');
function persist(){localStorage.setItem(K,JSON.stringify(st));document.getElementById('cnt').textContent='· '+Object.values(st).filter(s=>s.name).length+' named';
 document.querySelectorAll('.grp').forEach(e=>e.classList.toggle('named',!!(st[e.dataset.g]||{}).name))}
DATA.forEach((d,i)=>{const s=st[d.g]=st[d.g]||{name:'',out:[],mixed:false};const g=document.createElement('section');g.className='grp';g.dataset.g=d.g;
 g.innerHTML=`<div class=top><b>Person ${i+1}</b><input type=text placeholder="name (optional)"><span>${d.photos} photos</span><label><input type=checkbox> mixed</label></div><div class=faces></div>`;
 const t=g.querySelector('input[type=text]');t.value=s.name;t.oninput=e=>{s.name=e.target.value.trim();persist()};
 const c=g.querySelector('input[type=checkbox]');c.checked=s.mixed;c.onchange=e=>{s.mixed=e.target.checked;persist()};
 d.faces.forEach(id=>{const im=document.createElement('img');im.loading='lazy';im.src='faces/crops/'+id+'.jpg';if(s.out.includes(id))im.classList.add('out');
  im.onclick=()=>{const o=s.out.indexOf(id);o<0?s.out.push(id):s.out.splice(o,1);im.classList.toggle('out');persist()};g.querySelector('.faces').append(im)});
 m.append(g)});persist();
document.getElementById('save').onclick=()=>{const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([JSON.stringify(st,null,1)],{type:'application/json'}));a.download='face_names.json';a.click()};
</script></html>"""


def page(top=60, show=14):
    rows = list(csv.DictReader(open(OUT / "clusters.csv")))
    X = np.load(OUT / "emb.npy")
    groups = defaultdict(list)
    for r in rows:
        if int(r["cluster"]) >= 0:
            groups[int(r["cluster"])].append(int(r["face_id"]))
    random.seed(1)
    data = []
    for k in sorted(groups, key=lambda k: -len(groups[k]))[:top]:
        ids = groups[k]
        v = X[ids]; m = v.mean(0); m /= np.linalg.norm(m)
        order = [ids[i] for i in np.argsort(-(v @ m))]
        # most typical faces, a random spread, and the two least typical last
        mid = sorted(random.sample(order[4:], min(show - 6, max(0, len(order) - 6))), key=order.index)
        pick = list(dict.fromkeys(order[:4] + mid + order[-2:]))[:show]
        data.append({"g": k, "photos": len({rows[i]["path"] for i in ids}), "faces": pick})
    out = DATA / "faces_naming.html"
    out.write_text(PAGE.replace("__DATA__", json.dumps(data)))
    print(f"{len(data)} groups -> {out}")


def apply(names_file, go=False, attach=0.6):
    """Map named groups to photos; ungrouped faces join a named person only if clearly close."""
    st = json.load(open(names_file))
    named = {int(k): v["name"].strip() for k, v in st.items() if v.get("name") and not v.get("mixed")}
    out = {i for v in st.values() for i in v.get("out", [])}
    rows = list(csv.DictReader(open(OUT / "clusters.csv")))
    X = np.load(OUT / "emb.npy")
    c = np.array([int(r["cluster"]) for r in rows])
    names = sorted(set(named.values()))
    cent = []
    for n in names:
        idx = np.where(np.isin(c, [k for k, v in named.items() if v == n]))[0]
        m = X[idx].mean(0); cent.append(m / np.linalg.norm(m))
    cent = np.array(cent)
    photo = defaultdict(set)
    for i, r in enumerate(rows):
        if i in out:
            continue
        if c[i] in named:
            photo[r["path"]].add(named[c[i]])
        elif c[i] == -1 and len(names):
            s = cent @ X[i]; j = s.argmax(); second = np.sort(s)[-2] if len(s) > 1 else 0
            if s[j] >= attach and second < 0.4:
                photo[r["path"]].add(names[j])
    per = Counter(n for s in photo.values() for n in s)
    print(f"{len(names)} people in {len(photo)} photos:", dict(per.most_common()))
    if not go:
        print("dry run; add --go to write the names into the staged copies")
        return
    args = []
    for p, ns in photo.items():
        args += ["-P", "-overwrite_original", "-charset", "iptc=utf8"]
        for n in sorted(ns):
            args += [f"-XMP-dc:Subject+={n}", f"-IPTC:Keywords+={n}", f"-XMP-iptcExt:PersonInImage+={n}"]
        args += [p, "-execute"]
    argf = OUT / "write_people.args"
    argf.write_text("\n".join(args) + "\n")
    subprocess.run(["exiftool", "-q", "-@", str(argf)], check=True)
    print("names written")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "detect":
        detect()
    elif cmd == "cluster":
        cluster(float(sys.argv[2]) if len(sys.argv) > 2 else 0.9)
    elif cmd == "page":
        page()
    elif cmd == "apply":
        apply(sys.argv[2], "--go" in sys.argv)
    else:
        sys.exit(__doc__)
