"""Move tagged photos into the phone's Archive folder over adb, verifying before deleting.

For each photo in results.csv (in the data folder):
  1. check the phone's original is byte-identical to the Mac copy (md5),
  2. make a tagged copy in <data>/staging with ExifTool (description + keywords in
     XMP/IPTC/EXIF, original dates kept),
  3. push it to the phone's Archive folder and verify its md5 there,
  4. only with --delete: remove the original from the phone's Camera/Screenshots folder.

It is a dry run unless you pass --go. Photos flagged for review are skipped unless
--include-flagged is given. Photos listed in <data>/private_manifest.csv (moved to a
private folder) are always skipped. Every action is logged to <data>/archive_log.csv.

Usage:
  python archive.py --limit 5                # dry run: show what would happen
  python archive.py --limit 5 --go           # copy tagged versions to Archive, keep originals
  python archive.py --limit 500 --go --delete

Settings (environment variables):
  PHOTO_TAGGER_DATA        data folder with results.csv (default ~/photo-tagging)
  PHOTO_TAGGER_PHONE_DIRS  Mac folder name -> phone folder, default
                           "Camera=DCIM/Camera,Screenshots=Pictures/Screenshots"
  PHOTO_TAGGER_ARCHIVE     phone Archive folder (default Pictures/Archive)
"""
import argparse, csv, hashlib, os, shutil, subprocess, sys, time
from pathlib import Path

DATA = Path(os.environ.get("PHOTO_TAGGER_DATA", Path.home() / "photo-tagging")).expanduser()
PHONE_DIRS = dict(kv.split("=", 1) for kv in os.environ.get(
    "PHOTO_TAGGER_PHONE_DIRS", "Camera=DCIM/Camera,Screenshots=Pictures/Screenshots").split(","))
ARCHIVE = "/sdcard/" + os.environ.get("PHOTO_TAGGER_ARCHIVE", "Pictures/Archive").strip("/")


def adb(*args, check=True):
    r = subprocess.run(["adb", *args], capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError(f"adb {' '.join(args)}: {r.stderr.strip() or r.stdout.strip()}")
    return r.stdout


def phone_md5(path):
    out = adb("shell", f"md5sum '{path}' 2>/dev/null", check=False).split()
    return out[0] if out else None


def md5(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def flagged(row):
    return row.get("model_sensitive") == "True" or row.get("sensitive_visual") in ("check", "likely")


def write_tags(src, dst, row):
    shutil.copy2(src, dst)
    kws = [k.strip() for k in row["keywords"].split(";") if k.strip()]
    kws += [row["category"], row.get("setting", "")]
    kws = [k for k in dict.fromkeys(kws) if k]
    desc = row["description"]
    args = ["exiftool", "-q", "-P", "-overwrite_original", "-codedcharacterset=utf8",
            f"-XMP-dc:Description={desc}", f"-IPTC:Caption-Abstract={desc}",
            f"-EXIF:ImageDescription={desc}"]
    args += [f"-XMP-dc:Subject={k}" for k in kws] + [f"-IPTC:Keywords={k}" for k in kws]
    subprocess.run(args + [str(dst)], check=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--limit", type=int, default=5, help="photos per batch (default 5)")
    ap.add_argument("--go", action="store_true", help="really copy (default: dry run)")
    ap.add_argument("--delete", action="store_true", help="remove phone originals after verification")
    ap.add_argument("--include-flagged", action="store_true", help="also move photos flagged for review")
    a = ap.parse_args()

    log_path = DATA / "archive_log.csv"
    done = set()
    if log_path.exists():
        done = {r["path"] for r in csv.DictReader(open(log_path)) if r["status"] in ("archived", "archived+deleted")}
    manifest = DATA / "private_manifest.csv"
    private = {r["original_path"] for r in csv.DictReader(open(manifest))} if manifest.exists() else set()
    rows = [r for r in csv.DictReader(open(DATA / "results.csv"))
            if not r.get("error") and r["path"] not in done and r["path"] not in private
            and Path(r["path"]).parent.name in PHONE_DIRS
            and (a.include_flagged or not flagged(r))]
    rows = rows[:a.limit]
    if not rows:
        print("Nothing to do."); return

    if a.go:
        if "\tdevice" not in adb("devices"):
            sys.exit("No authorised phone found. Turn on USB debugging, connect, tap Allow.")
        adb("shell", f"mkdir -p '{ARCHIVE}'")
    staging = DATA / "staging"; staging.mkdir(exist_ok=True)
    new_log = not log_path.exists()
    with open(log_path, "a", newline="") as lf:
        log = csv.DictWriter(lf, fieldnames=["time", "path", "phone_path", "status", "note"])
        if new_log:
            log.writeheader()
        counts = {}
        for r in rows:
            src = Path(r["path"])
            phone_src = f"/sdcard/{PHONE_DIRS[src.parent.name]}/{src.name}"
            phone_dst = f"{ARCHIVE}/{src.name}"
            if not a.go:
                print(f"[dry run] {phone_src} -> {phone_dst}{'  (then delete original)' if a.delete else ''}")
                continue
            status, note = "skipped", ""
            try:
                if phone_md5(phone_src) != md5(src):
                    note = "phone original missing or different from Mac copy"
                else:
                    staged = staging / src.name
                    write_tags(src, staged, r)
                    adb("push", "-a", str(staged), phone_dst)
                    if phone_md5(phone_dst) != md5(staged):
                        status, note = "failed", "Archive copy did not verify; original kept"
                    else:
                        status = "archived"
                        if a.delete:
                            adb("shell", f"rm '{phone_src}'")
                            status = "archived+deleted"
                        staged.unlink()
            except Exception as e:
                status, note = "failed", str(e)[:200]
            counts[status] = counts.get(status, 0) + 1
            log.writerow({"time": time.strftime("%Y-%m-%d %H:%M:%S"), "path": str(src),
                          "phone_path": phone_src, "status": status, "note": note})
            lf.flush()
            print(f"{status:17} {src.name} {note}")
        if a.go:
            print("Summary:", counts)


if __name__ == "__main__":
    main()
