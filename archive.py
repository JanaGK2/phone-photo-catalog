"""Move tagged photos into the phone's Archive folder over adb, verifying before anything is deleted.

Commands (all are dry runs unless --go is given):

  stage      Write tags into COPIES of the photos, in <data>/staging/<folder>/<file>
             (description + keywords in XMP, IPTC and EXIF; file dates kept). The Mac photo
             folder stays untouched. Needs no phone.
  push       In batches: push staged copies to the phone's Archive folder, verify every copy
             on the phone by md5, and with --delete remove the phone original - but only when
             the phone original is byte-identical to the Mac original.
  private    With --delete: remove from the phone the photos listed in
             <data>/private_manifest.csv, after checking each one against its copy in the
             private folder on the Mac.

Examples:
  python archive.py stage --go
  python archive.py push --batch 50                       # dry run
  python archive.py push --batch 50 --limit 50 --go --delete
  python archive.py push --batch 1000 --go --delete
  python archive.py private --go --delete

Photos flagged for review are skipped unless --include-flagged. Photos in the private
manifest and photos without tags are always skipped. Everything is logged to
<data>/archive_log.csv, and already archived photos are skipped on the next run.

Settings (environment variables):
  PHOTO_TAGGER_DATA        data folder with results.csv (default ~/photo-tagging)
  PHOTO_TAGGER_PHONE_DIRS  Mac folder name -> phone folder, default
                           "Camera=DCIM/Camera,Screenshots=Pictures/Screenshots"
  PHOTO_TAGGER_ARCHIVE     phone Archive folder (default Pictures/Archive)
"""
import argparse, csv, hashlib, os, subprocess, sys, tempfile, time
from pathlib import Path

DATA = Path(os.environ.get("PHOTO_TAGGER_DATA", Path.home() / "photo-tagging")).expanduser()
PHONE_DIRS = dict(kv.split("=", 1) for kv in os.environ.get(
    "PHOTO_TAGGER_PHONE_DIRS", "Camera=DCIM/Camera,Screenshots=Pictures/Screenshots").split(","))
ARCHIVE = "/sdcard/" + os.environ.get("PHOTO_TAGGER_ARCHIVE", "Pictures/Archive").strip("/")
STAGING = DATA / "staging"
LOG = DATA / "archive_log.csv"
LOG_FIELDS = ["time", "path", "phone_path", "status", "note"]


# ---------- helpers ----------
def adb(*args, check=True):
    r = subprocess.run(["adb", *args], capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError(f"adb {' '.join(args[:3])}...: {r.stderr.strip() or r.stdout.strip()}")
    return r.stdout


def md5(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def phone_md5s(paths):
    """md5 of many phone files in one adb call -> {path: md5}; missing files are absent."""
    if not paths:
        return {}
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as t:
        t.write("\n".join(paths) + "\n")
    adb("push", t.name, "/data/local/tmp/pc_list.txt")
    os.unlink(t.name)
    out = adb("shell", "while IFS= read -r f; do [ -f \"$f\" ] && md5sum \"$f\"; done "
                       "< /data/local/tmp/pc_list.txt", check=False)
    res = {}
    for line in out.splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2:
            res[parts[1].strip()] = parts[0]
    return res


def phone_rm(paths):
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as t:
        t.write("\n".join(paths) + "\n")
    adb("push", t.name, "/data/local/tmp/pc_rm.txt")
    os.unlink(t.name)
    adb("shell", "while IFS= read -r f; do rm -- \"$f\"; done < /data/local/tmp/pc_rm.txt")


def rescan():
    """Let the phone's media index pick up new and removed files (apps like Aves read this index).
    Note: per-file MEDIA_SCANNER_SCAN_FILE broadcasts leave rows stuck as 'pending' on recent Android."""
    adb("shell", "content call --uri content://media --method scan_volume --arg external_primary")


def require_phone():
    if "\tdevice" not in adb("devices", check=False):
        sys.exit("No authorised phone found. Turn on USB debugging, connect, and tap Allow.")


def flagged(row):
    return row.get("model_sensitive") == "True" or row.get("sensitive_visual") in ("check", "likely")


def private_set():
    m = DATA / "private_manifest.csv"
    return {r["original_path"] for r in csv.DictReader(open(m))} if m.exists() else set()


def done_set():
    if not LOG.exists():
        return set()
    return {r["path"] for r in csv.DictReader(open(LOG)) if r["status"] in ("archived", "archived+deleted")}


def eligible(a):
    private, done = private_set(), done_set()
    return [r for r in csv.DictReader(open(DATA / "results.csv"))
            if not r.get("error") and r["path"] not in private and r["path"] not in done
            and Path(r["path"]).parent.name in PHONE_DIRS
            and (a.include_flagged or not flagged(r))]


def staged_path(src):
    return STAGING / src.parent.name / src.name


class Log:
    def __init__(self):
        new = not LOG.exists()
        self.f = open(LOG, "a", newline="")
        self.w = csv.DictWriter(self.f, fieldnames=LOG_FIELDS)
        if new:
            self.w.writeheader()

    def write(self, path, phone_path, status, note=""):
        self.w.writerow({"time": time.strftime("%Y-%m-%d %H:%M:%S"), "path": path,
                         "phone_path": phone_path, "status": status, "note": note})
        self.f.flush()


# ---------- stage ----------
def cmd_stage(a):
    rows = eligible(a)[: a.limit or None]
    todo = [r for r in rows if not staged_path(Path(r["path"])).exists()]
    print(f"{len(rows)} eligible, {len(todo)} still to stage")
    if not a.go or not todo:
        return
    et = subprocess.Popen(["exiftool", "-stay_open", "True", "-@", "-"], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    t0 = time.time()
    for i, r in enumerate(todo, 1):
        src = Path(r["path"]); dst = staged_path(src)
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(dst.name + ".part")
        subprocess.run(["cp", "-p", str(src), str(tmp)], check=True)
        kws = [k.strip() for k in r["keywords"].split(";") if k.strip()] + [r["category"], r.get("setting", "")]
        kws = [k for k in dict.fromkeys(kws) if k and k != "unknown"]
        desc = r["description"].replace("\n", " ")
        args = ["-P", "-overwrite_original", "-codedcharacterset=utf8", "-charset", "iptc=utf8",
                f"-XMP-dc:Description={desc}", f"-IPTC:Caption-Abstract={desc}",
                f"-EXIF:ImageDescription={desc}"]
        args += [f"-XMP-dc:Subject={k}" for k in kws] + [f"-IPTC:Keywords={k}" for k in kws]
        args += [str(tmp), "-execute"]
        et.stdin.write("\n".join(args) + "\n")
        while True:
            line = et.stdout.readline()
            if line.strip() == "{ready}":
                break
        tmp.rename(dst)
        if i % 500 == 0:
            rate = i / (time.time() - t0)
            print(f"{i}/{len(todo)} staged, {rate:.1f}/s, ~{(len(todo)-i)/rate/60:.0f} min left", flush=True)
    et.stdin.write("-stay_open\nFalse\n"); et.stdin.flush(); et.wait()
    print(f"staged {len(todo)} in {(time.time()-t0)/60:.1f} min")


# ---------- push ----------
def cmd_push(a):
    rows = eligible(a)[: a.limit or None]
    missing = [r for r in rows if not staged_path(Path(r["path"])).exists()]
    if missing:
        sys.exit(f"{len(missing)} photos are not staged yet. Run: python archive.py stage --go")
    print(f"{len(rows)} photos to archive in batches of {a.batch}"
          f"{' (originals deleted after verification)' if a.delete else ' (originals kept)'}")
    if not a.go:
        for r in rows[:5]:
            src = Path(r["path"])
            print(f"  [dry run] {staged_path(src)} -> {ARCHIVE}/{src.name}; "
                  f"original /sdcard/{PHONE_DIRS[src.parent.name]}/{src.name}")
        return
    require_phone()
    adb("shell", f"mkdir -p '{ARCHIVE}'")
    log = Log()
    totals = {}
    for b in range(0, len(rows), a.batch):
        batch = rows[b:b + a.batch]
        srcs = [Path(r["path"]) for r in batch]
        orig = {str(s): f"/sdcard/{PHONE_DIRS[s.parent.name]}/{s.name}" for s in srcs}
        dst = {str(s): f"{ARCHIVE}/{s.name}" for s in srcs}
        phone_orig = phone_md5s(list(orig.values()))
        ok_src = [s for s in srcs if phone_orig.get(orig[str(s)]) == md5(s)]
        for s in set(srcs) - set(ok_src):
            log.write(str(s), orig[str(s)], "skipped", "phone original missing or different from Mac copy")
        if ok_src:
            adb("push", "-a", *[str(staged_path(s)) for s in ok_src], ARCHIVE + "/")
        phone_dst = phone_md5s([dst[str(s)] for s in ok_src])
        verified = [s for s in ok_src if phone_dst.get(dst[str(s)]) == md5(staged_path(s))]
        for s in set(ok_src) - set(verified):
            log.write(str(s), orig[str(s)], "failed", "Archive copy did not verify; original kept")
        if a.delete and verified:
            phone_rm([orig[str(s)] for s in verified])
            still = phone_md5s([orig[str(s)] for s in verified])
            for s in verified:
                st = "archived" if orig[str(s)] in still else "archived+deleted"
                log.write(str(s), orig[str(s)], st, "delete failed" if st == "archived" else "")
        else:
            for s in verified:
                log.write(str(s), orig[str(s)], "archived")
        for s in verified:
            staged_path(s).unlink()
        n = {"verified": len(verified), "skipped": len(srcs) - len(ok_src), "failed": len(ok_src) - len(verified)}
        for k, v in n.items():
            totals[k] = totals.get(k, 0) + v
        print(f"batch {b // a.batch + 1}: {n}  (total so far {totals})", flush=True)
    rescan()
    print("Done:", totals)


# ---------- private ----------
def cmd_private(a):
    m = DATA / "private_manifest.csv"
    if not m.exists():
        sys.exit("No private_manifest.csv in the data folder.")
    rows = [r for r in csv.DictReader(open(m)) if Path(r["original_path"]).parent.name in PHONE_DIRS]
    print(f"{len(rows)} private photos to remove from the phone"
          f"{'' if a.delete else ' (add --delete to actually remove them)'}")
    if not a.go:
        for r in rows[:5]:
            p = Path(r["original_path"])
            print(f"  [dry run] check /sdcard/{PHONE_DIRS[p.parent.name]}/{p.name} against {r['new_path']}, then delete")
        return
    require_phone()
    log = Log()
    phone = {r["original_path"]: f"/sdcard/{PHONE_DIRS[Path(r['original_path']).parent.name]}/{Path(r['original_path']).name}" for r in rows}
    sums = phone_md5s(list(phone.values()))
    ok = [r for r in rows if Path(r["new_path"]).exists() and sums.get(phone[r["original_path"]]) == md5(r["new_path"])]
    print(f"{len(ok)} match their Mac copy; {len(rows) - len(ok)} not on the phone or different (left alone)")
    for r in rows:
        if r not in ok:
            log.write(r["original_path"], phone[r["original_path"]], "private-skipped", "not on phone or different")
    if a.delete and ok:
        phone_rm([phone[r["original_path"]] for r in ok])
        still = phone_md5s([phone[r["original_path"]] for r in ok])
        for r in ok:
            gone = phone[r["original_path"]] not in still
            log.write(r["original_path"], phone[r["original_path"]], "private-deleted" if gone else "private-delete-failed")
        rescan()
        print(f"removed {sum(phone[r['original_path']] not in still for r in ok)} from the phone")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["stage", "push", "private"])
    ap.add_argument("--go", action="store_true", help="really do it (default: dry run)")
    ap.add_argument("--delete", action="store_true", help="remove phone originals after verification")
    ap.add_argument("--batch", type=int, default=500, help="photos per batch for push (default 500)")
    ap.add_argument("--limit", type=int, default=0, help="only the first N eligible photos")
    ap.add_argument("--include-flagged", action="store_true", help="also archive photos flagged for review")
    a = ap.parse_args()
    {"stage": cmd_stage, "push": cmd_push, "private": cmd_private}[a.command](a)


if __name__ == "__main__":
    main()
