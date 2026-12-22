# Phone photo catalog

Make the photos on an Android phone searchable by what is in them. A vision model runs
entirely on a Mac, so no photo is uploaded anywhere. A gallery app on the phone then
searches the tags offline.

The starting point was about 30,000 photos named like `IMG20200101120000.jpg`, with no
descriptions, keywords or locations. The phone's gallery app couldn't search them by content.

## How it works

```
Phone (DCIM/Camera, Screenshots)
   │  1. copy to the Mac (OpenMTP)
   ▼
Mac photo folder                           (read-only from here on)
   │  2. tag every photo locally: Ollama + Gemma, plus a sensitive-content detector
   ▼
<data>/results.csv                         (description, category, setting, keywords, flags)
   │  3. review flagged items; write tags into copies with ExifTool
   ▼
Phone: Pictures/Archive  ──►  searched with Aves (offline)
```

- New photos stay in the phone's Camera folder and keep backing up to Google Photos as usual.
- Every so often, the new photos are tagged and moved to `Pictures/Archive`.
- Google Photos doesn't back up the Archive folder, because the originals are already in the cloud.
  This keeps the cloud free of duplicates.

## What each photo gets

| Field | Meaning |
|---|---|
| `description` | One sentence about what is clearly visible |
| `category` | selfie/outfit, person, selfie-couple, people-group, conference/event-talk, food, clothes-accessories, travel/landscape, bill/invoice/receipt, loyalty-card/barcode, sensitive-document, handwritten-note/drawing, skin/wound/medical, screenshot-other, other |
| `setting` | travel, home, restaurant/cafe, office/work, event, outdoors/nature, city/street, vehicle/airplane, shop, screen, unknown |
| `keywords` | 5–10 search words |
| `visible_text` | Short summary of readable text. It's redacted for sensitive documents |
| `model_sensitive`, `sensitive_visual` | Flags that put a photo on a **review list**. Nothing is moved automatically |

What counts as sensitive is your own definition, kept in `local_rules.py`. Git ignores that file.
Start from `local_rules_example.py`. Flagged photos are reviewed by hand and can go to a private folder.

## Steps we took

1. **Copying the photos to the Mac** with [OpenMTP](https://openmtp.ganeshrvel.com/), over USB.
   - If OpenMTP doesn't detect the phone, quit Preview, Image Capture and Android File Transfer.
     They can grab the USB connection first.
   - On the phone, choose the "File transfer" USB mode.
   - We copied about 17,500 images, around 115 GB. Large chat-app folders were left out on purpose.
2. **Inspection.** The files had a date taken, but no description, keywords or GPS.
3. **Pilot.** We tagged a stratified sample of 150 photos: about 100 from Camera, spread
   across the years, and 50 Screenshots. The results went into an HTML review page
   (`review_page.py`). We also compared two local models:
   - `gemma4:12b`: about 3–5 s per photo, chosen
   - `qwen3.5:9b`: about 6 s per photo, similar quality
4. **Feedback round.** We changed a few rules:
   - People are now the subject even on trips, with a separate `setting` field for the place.
   - We added the categories selfie-couple, conference/event-talk and clothes-accessories.
   - Screenshots now get their content category, like a receipt or a bag, instead of a generic one.
   - The model is told not to guess details it can't see.
   - Sensitive images now have three levels (none/check/likely), because the detector alone
     gave false positives on non-human images.
5. **Full run.** We tagged about 17,500 photos in the background with `start.sh`:
   - `caffeinate` keeps the Mac awake.
   - A live `progress.html` shows done/total, speed, ETA and category counts, refreshing every minute.
   - The run can resume after stopping.
6. **Memory leak fix.** The Ollama MLX runner kept about 0.7 GB of memory per image, and
   after a few hundred photos the Mac ran out of memory. `tagger.py` now has a watchdog: it
   unloads the model when it passes 20 GB, and the next request reloads it fresh.
7. **5-photo safety test on the phone** (`archive.py`):
   - Copy 5 tagged copies to `Pictures/Archive`.
   - Check that every phone original matches the Mac copy, and every Archive copy matches the tagged file (md5).
   - Only then remove the 5 originals from `DCIM/Camera`.
   - Check that the Google Photos cloud copies stayed, that nothing was uploaded twice, and that
     backup for the Archive folder is off.
   - Check that Aves finds the photos by their keywords.
8. **Private review.** A local page listed every flagged photo with tick boxes. The ticked ones
   were moved to a private folder on the Mac (with a manifest of what moved where), and moved to
   the Google Photos Locked Folder by hand. `archive.py` always skips photos in that manifest.
9. **Staging.** `archive.py stage` writes the tags into copies of every photo (XMP, IPTC and EXIF;
   file dates kept). The Mac photo folder stays untouched as a backup.
10. **People (optional).** `faces.py` finds faces in the staged copies with InsightFace, groups them
    and builds a naming page. Only the people you name get a keyword (and the XMP "person in image"
    field). All of it runs on the Mac.
11. **Migration.** `archive.py push` works in batches of 500: check each phone original against the
    Mac copy, push the tagged copies, verify each one by md5, and only then delete the originals.
    Photos whose phone version differs (edited on the phone) are skipped and logged.
    `archive.py private` then removes the private photos from the phone after checking each one
    against its private copy.
12. **Media index lesson.** Per-file `MEDIA_SCANNER_SCAN_FILE` broadcasts left the new files
    marked as "pending" in Android's media index, so gallery apps didn't show them.
    A full `scan_volume` call fixes that, and the scripts now use it.

## Hardware notes

- Tested on a MacBook Pro with Apple M3 Max and 64 GB of RAM:
  - Speed was 3–10 s per photo, roughly 450–700 photos an hour. Other GPU users, like
    macOS photo analysis or a browser, slow it down.
  - Ollama memory cycles between about 9 and 20 GB with the watchdog.
- The phone was a OnePlus 13 on OxygenOS 16 with 512 GB of storage.

## Setup (macOS, Apple Silicon)

```sh
brew install exiftool android-platform-tools
# Install Ollama from https://ollama.com, then:
ollama pull gemma4:12b

git clone https://github.com/JanaGK2/phone-photo-catalog.git && cd phone-photo-catalog
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp local_rules_example.py local_rules.py   # then describe what is sensitive for you
```

Environment variables:
- `PHOTO_TAGGER_PHOTOS`: the photo folder. Default `~/Pictures/Phone Pictures`.
- `PHOTO_TAGGER_DATA`: lists, results, logs and progress page. Default `~/photo-tagging`, kept outside the repo.
- `PHOTO_TAGGER_MODEL`: the model to use. Default `gemma4:12b`.
- `PHOTO_TAGGER_PHONE_DIRS`: maps Mac folders to phone folders. Default `Camera=DCIM/Camera,Screenshots=Pictures/Screenshots`.
- `PHOTO_TAGGER_ARCHIVE`: the phone's Archive folder. Default `Pictures/Archive`.

## Usage

```sh
# Pilot on 150 photos, then a review page
.venv/bin/python tagger.py sample
.venv/bin/python tagger.py run gemma4:12b pilot_results.csv
.venv/bin/python review_page.py pilot_results.csv pilot_review.html

# Full run in the background (resumable)
./start.sh     # then open <data>/progress.html
./stop.sh

# Write tags into copies (no phone needed)
.venv/bin/python archive.py stage --go

# Optional: name the people
.venv/bin/python faces.py detect && .venv/bin/python faces.py cluster && .venv/bin/python faces.py page
.venv/bin/python faces.py apply ~/Downloads/face_names.json --go

# Move to the phone's Archive: dry run, a test batch, then the rest
.venv/bin/python archive.py push
.venv/bin/python archive.py push --batch 50 --limit 50 --go --delete
.venv/bin/python archive.py push --batch 500 --go --delete
.venv/bin/python archive.py private --go --delete
```

In Aves, keywords and names are **tags**: type a word in search and pick it from the tags
suggestions. A plain text search (pressing Enter) only matches file names.

## Repeating it for new photos

1. Copy the new photos from the phone's Camera and Screenshots folders to the Mac.
2. Run `tagger.py list` and `./start.sh`. Photos that already have results are skipped.
3. Review anything flagged with `review_page.py`.
4. On the phone, turn on USB debugging just for this session:
   - Tap Build number 7 times.
   - Developer options → USB debugging.
5. Run `archive.py stage`, optionally `faces.py`, then `archive.py push` in batches.
   - Always remove originals with this script or a file manager.
   - Never remove them inside the Google Photos app, which also deletes the cloud copy.
6. On the phone, revoke the USB debugging authorisations and switch Developer options off.

Make sure Google Photos doesn't back up the Archive folder:
Google Photos → Settings → Backup → Back up device folders.

## Privacy

- Everything runs locally, and no photo leaves the Mac or the phone.
- The repository holds code and docs only:
  - Photos, file lists, results, logs and generated pages live in the data folder, outside the repo.
  - `.gitignore` blocks images, CSV, HTML, logs and lists as an extra safety net.
- Faces are only named if you run the optional `faces.py` step and type names yourself.
  Face crops, embeddings and names stay in the data folder and are never committed.

## Credits

| Tool | Used for | License |
|---|---|---|
| [OpenMTP](https://github.com/ganeshrvel/openmtp) by Ganesh Rathinavel | Copying photos from Android to the Mac | MIT |
| [Aves](https://github.com/deckerst/aves) by Thibault Deckers | Android gallery that browses and searches the XMP tags | BSD-3-Clause |
| [Ollama](https://github.com/ollama/ollama) | Running the vision model locally | MIT |
| [Gemma](https://ai.google.dev/gemma) by Google DeepMind (`gemma4:12b`) | Describing and categorising photos | Apache-2.0 |
| [Qwen](https://github.com/QwenLM) (`qwen3.5:9b`) | Compared in the pilot | Apache-2.0 |
| [NudeNet](https://github.com/notAI-tech/NudeNet) by notAI.tech | Local sensitive-content detector | AGPL-3.0 |
| [ExifTool](https://exiftool.org) by Phil Harvey | Reading dates and writing XMP/IPTC tags | Perl Artistic License or GPL |
| [Android SDK Platform-Tools](https://developer.android.com/tools/releases/platform-tools) (`adb`) by Google | Copying and verifying files on the phone | Android SDK terms (source code Apache-2.0) |
| [InsightFace](https://github.com/deepinsight/insightface) (`buffalo_l` model) | Optional local face detection and grouping | Code MIT; the pretrained models are for non-commercial research use only |
| [ONNX Runtime](https://onnxruntime.ai) | Running the face model | MIT |
| [scikit-learn](https://scikit-learn.org) | Grouping faces (DBSCAN) | BSD-3-Clause |
| [NumPy](https://numpy.org) | Face embeddings | BSD-3-Clause |
| [Pillow](https://python-pillow.org) | Resizing images | MIT-CMU |
| [Requests](https://requests.readthedocs.io) | Talking to the Ollama API | Apache-2.0 |
| [Python](https://www.python.org) | Scripts | PSF License |
| [Homebrew](https://brew.sh) | Installing the tools | BSD-2-Clause |

NudeNet is AGPL-3.0. This repository only lists it as a dependency and doesn't include its code.

## Contributions

This repository is shared for viewing and download only. It does not accept contributions,
issues or pull requests. Feel free to fork it and adapt it for your own use under the license below.

## License

MIT. See [LICENSE](LICENSE).
