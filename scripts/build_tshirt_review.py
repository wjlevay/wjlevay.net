#!/usr/bin/env python3
"""Build a review/import staging set for photographed collection objects (T-shirts).

Reads a manifest that groups source photos into items and views, then for each view:
  * applies EXIF orientation plus any manual rotation and crop
  * picks the sharpest frame when several near-duplicate candidates are listed
  * applies a capped white-point (white balance) correction and a gentle levels stretch
  * saves a renamed JPEG to processed/<slug>_<role>.jpg

and writes:
  review/<slug>-review.csv   importer columns plus helper columns (source files, notes, status)
  review/<slug>-import.csv   importer columns only, new items only (existing items excluded)
  review/<slug>-source-index.tsv  source number -> filename map used by the manifest
  review/contact-sheet-*.jpg  processed images for visual QA

Usage:
  python3 scripts/build_tshirt_review.py \
    --source "/mnt/c/Users/<you>/Dropbox/Digital Collections/T-Shirt Archive" \
    --staging staging/dropbox-review/t-shirts \
    --manifest staging/dropbox-review/t-shirts/review/t-shirts-manifest.json

Import afterwards with:
  wp wj import-items <staging>/review/t-shirts-import.csv --images-base=<staging>
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

IMPORT_HEADERS = [
    "title", "content", "excerpt", "collection", "artists", "production", "venue", "location", "subjects",
    "item_identifier", "item_sort_date", "item_year", "item_date_display", "item_publisher",
    "item_condition", "item_materials", "item_dimensions", "item_rights", "item_source",
    "item_inscription", "item_event_link", "item_dropbox_path", "featured_image", "gallery_images",
]
REVIEW_EXTRA = ["status", "source_files", "processing", "review_notes", "review_status"]
MAX_EDGE = 3000
JPEG_QUALITY = 92
GAIN_LIMIT = (0.82, 1.22)
ROLE_ORDER = {"front": 0, "worn": 0, "back": 1, "detail": 2, "tag": 3, "alternate": 4}


def sharpness(im: Image.Image) -> float:
    g = im.convert("L")
    g.thumbnail((1200, 1200))
    a = np.asarray(g.filter(ImageFilter.FIND_EDGES), dtype=np.float32)
    return float(a.var())


def white_balance(im: Image.Image) -> tuple[Image.Image, str]:
    """Neutralise the colour cast estimated from bright, low-chroma pixels."""
    a = np.asarray(im, dtype=np.float32)
    small = np.asarray(im.resize((max(1, im.width // 8), max(1, im.height // 8))), dtype=np.float32)
    px = small.reshape(-1, 3)
    lum = px.mean(axis=1)
    chroma = (px.max(axis=1) - px.min(axis=1)) / np.maximum(lum, 1)
    lo, hi = np.percentile(lum, [88, 99.5])
    mask = (lum >= lo) & (lum <= min(hi, 252)) & (lum > 120) & (chroma < 0.22)
    if mask.sum() < 0.01 * len(px):
        return im, "wb:skipped(no-neutral-reference)"
    ref = px[mask].mean(axis=0)
    gains = np.clip(ref.mean() / ref, *GAIN_LIMIT)
    if np.abs(gains - 1).max() < 0.015:
        return im, "wb:none-needed"
    out = np.clip(a * gains, 0, 255).astype(np.uint8)
    return Image.fromarray(out), "wb:gains=" + ",".join(f"{g:.3f}" for g in gains)


def white_balance_manual(im: Image.Image, ref_box: list[float] | None, gains: list[float] | None) -> tuple[Image.Image, str]:
    """White balance from a known-neutral patch (fractions of the rotated image) or explicit RGB gains."""
    if gains is None and ref_box == "bright":
        # backdrop known to be white: use the brightest unclipped pixels regardless of their tint
        px = np.asarray(im.resize((max(1, im.width // 8), max(1, im.height // 8))), dtype=np.float32).reshape(-1, 3)
        px = px[px.max(axis=1) < 250]
        lum = px.mean(axis=1)
        ref = px[lum >= np.percentile(lum, 98)].mean(axis=0)
        gains = list(np.clip(ref.mean() / ref, 0.6, 1.6))
    if gains is None:
        w, h = im.size
        patch = np.asarray(im.crop((int(ref_box[0] * w), int(ref_box[1] * h), int(ref_box[2] * w), int(ref_box[3] * h))),
                           dtype=np.float32).reshape(-1, 3)
        # keep the bright fabric of the reference (e.g. a white neck label), not its printed ink or clipped highlights
        patch = patch[(patch.max(axis=1) < 250) & (patch.mean(axis=1) > 140)]
        if len(patch) == 0:
            return im, "wb:ref-patch-clipped"
        ref = patch.mean(axis=0)
        gains = list(np.clip(ref.mean() / ref, 0.6, 1.6))
    out = np.clip(np.asarray(im, dtype=np.float32) * np.array(gains, dtype=np.float32), 0, 255).astype(np.uint8)
    return Image.fromarray(out), "wb:manual-gains=" + ",".join(f"{g:.3f}" for g in gains)


def fabric_color(im: Image.Image, box: tuple[float, float, float, float] = (0, 0, 1, 1)) -> np.ndarray:
    """Dominant colour (mean of the most populated coarse RGB bin) inside box: the garment's ground colour."""
    w, h = im.size
    region = im.crop((int(box[0] * w), int(box[1] * h), int(box[2] * w), int(box[3] * h)))
    region.thumbnail((300, 300))
    px = np.asarray(region.filter(ImageFilter.BoxBlur(2)), dtype=np.float32).reshape(-1, 3)
    bins = (px // 16).astype(np.int32)
    keys = bins[:, 0] * 256 + bins[:, 1] * 16 + bins[:, 2]
    mode = np.bincount(keys).argmax()
    return px[keys == mode].mean(axis=0)


# body of a flat-laid shirt: below the collar, inside the sleeves
FRONT_FABRIC_BOX = (0.25, 0.3, 0.75, 0.9)


def match_to_reference(im: Image.Image, ref_fabric: np.ndarray) -> tuple[Image.Image, str]:
    """Scale channels so the detail shot's fabric colour matches the processed full-shirt shot."""
    cur = fabric_color(im)
    if cur.mean() < 40 or ref_fabric.mean() < 40:
        return im, "match:skipped(dark-fabric)"
    a = np.asarray(im, dtype=np.float32)
    # highlight anchor: the bright print/ink should stay white rather than take on the fabric correction
    highlights = np.percentile(a.reshape(-1, 3), 99.5, axis=0)
    out = np.empty_like(a)
    curves = []
    for c in range(3):
        fd, ff, wd = float(cur[c]), float(ref_fabric[c]), float(highlights[c])
        if wd - fd >= 25:
            # piecewise-linear tone curve: 0->0, detail fabric->front fabric, detail highlight->255
            out[..., c] = np.interp(a[..., c], [0, fd, wd, 255], [0, ff, 255, 255])
            curves.append(f"{fd:.0f}>{ff:.0f}")
        else:
            # light fabric with no brighter print: a plain gain is enough
            out[..., c] = a[..., c] * np.clip(ff / max(fd, 1), 0.5, 2.0)
            curves.append(f"x{ff / max(fd, 1):.2f}")
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8)), "match-front:" + ",".join(curves)


def levels(im: Image.Image, white_pct: float | None = None, black_point: float | None = None,
           gamma: float | None = None) -> tuple[Image.Image, str]:
    """Gentle luminance-based levels stretch applied equally to all channels (no hue shift).

    white_pct: optional luminance percentile to map to white (e.g. 97 when a white backdrop should read as white).
    black_point: optional fixed black point (e.g. 0 so an underexposed dark shirt is not crushed to black).
    gamma: optional midtone/shadow lift (>1 brightens dark fabric) applied after the stretch.
    """
    a = np.asarray(im, dtype=np.float32)
    lum = a.mean(axis=2)
    black, white = np.percentile(lum, [0.3, white_pct or 99.7])
    black = min(black, 18.0) if black_point is None else float(black_point)
    white = max(white, 120.0) if white_pct else max(white, 215.0)
    if black < 2 and white > 250 and not gamma:
        return im, "levels:none"
    out = np.clip((a - black) * (255.0 / (white - black)), 0, 255)
    label = f"levels:{black:.0f}-{white:.0f}"
    if gamma:
        # lift luminance only and scale RGB by the same factor, so dark fabric keeps its hue and saturation
        lum_in = np.maximum(out.mean(axis=2, keepdims=True), 0.5)
        lum_out = 255.0 * (lum_in / 255.0) ** (1.0 / gamma)
        out = np.clip(out * (lum_out / lum_in), 0, 255)
        label += f",gamma:{gamma}"
    return Image.fromarray(out.astype(np.uint8)), label


def load(path: Path, rot: int, crop: list[float] | None) -> Image.Image:
    im = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
    if rot:
        im = im.rotate(rot, expand=True)
    if crop:
        w, h = im.size
        im = im.crop((int(crop[0] * w), int(crop[1] * h), int(crop[2] * w), int(crop[3] * h)))
    return im


def slug_to_identifier(collection_slug: str, slug: str) -> str:
    return f"{collection_slug}-{slug}"


def date_fields(item: dict) -> tuple[str, str, str]:
    raw = str(item.get("date", "")).strip()
    if not raw:
        return "", "", item.get("date_display", "")
    if re.fullmatch(r"\d{4}", raw):
        return f"{raw}-01-01", raw, item.get("date_display", raw)
    return raw, raw[:4], item.get("date_display", raw)


def contact_sheets(rows: list[tuple[str, Path]], out_dir: Path, prefix: str) -> list[Path]:
    cols, tile, per = 5, 340, 25
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 13)
    except OSError:
        font = ImageFont.load_default()
    paths = []
    for s in range(0, len(rows), per):
        chunk = rows[s:s + per]
        nrows = (len(chunk) + cols - 1) // cols
        sheet = Image.new("RGB", (cols * tile, nrows * (tile + 20)), "white")
        d = ImageDraw.Draw(sheet)
        for i, (label, p) in enumerate(chunk):
            im = Image.open(p)
            im.thumbnail((tile - 6, tile - 6))
            x, y = (i % cols) * tile, (i // cols) * (tile + 20)
            sheet.paste(im, (x + (tile - im.width) // 2, y + 20 + (tile - im.height) // 2))
            d.text((x + 3, y + 3), label[:44], fill="black", font=font)
        p = out_dir / f"{prefix}-{s // per + 1:02d}.jpg"
        sheet.save(p, quality=80)
        paths.append(p)
    return paths


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", required=True, help="Folder of source photos")
    ap.add_argument("--staging", required=True, help="Staging folder (processed/ and review/ are written here)")
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--collection", default="T-Shirts")
    ap.add_argument("--collection-slug", default="t-shirts")
    ap.add_argument("--dropbox-prefix", default="Digital Collections/T-Shirt Archive")
    ap.add_argument("--only", help="Comma-separated slugs to (re)process")
    args = ap.parse_args()

    source = Path(args.source)
    staging = Path(args.staging)
    processed = staging / "processed"
    review = staging / "review"
    processed.mkdir(parents=True, exist_ok=True)
    review.mkdir(parents=True, exist_ok=True)

    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    only = set(args.only.split(",")) if args.only else None
    # Source numbers in the manifest index this list. Once the originals are deleted, the manifest's frozen
    # "sources" list keeps the numbering (and the provenance in source_files) intact; only CSV regeneration
    # (--only __csv_only__) still works then, since there is nothing left to reprocess.
    files = manifest.get("sources") or sorted(
        f for f in os.listdir(source) if f.lower().endswith((".jpg", ".jpeg", ".png")))
    if only != {"__csv_only__"}:
        missing = [f for n, f in enumerate(files, 1) if not (source / f).exists()]
        if missing and (only is None or any(s in only for s in (i["slug"] for i in manifest["items"]))):
            sys.exit(f"Originals missing from {source} ({len(missing)} files); only --only __csv_only__ can run.")
    with open(review / f"{args.collection_slug}-source-index.tsv", "w", encoding="utf-8") as fh:
        for n, f in enumerate(files, 1):
            fh.write(f"{n}\t{f}\n")

    used: set[int] = set()
    review_rows, import_rows, sheet_rows, proc_log = [], [], [], []

    for item in manifest["items"]:
        slug = item["slug"]
        role_counts: dict[str, int] = {}
        outputs: list[tuple[str, str]] = []
        sources, processing = [], []
        front_fabric = None
        for view in item["views"]:
            role, src, rot = view[0], view[1], view[2]
            opts = view[3] if len(view) > 3 else {}
            cands = src if isinstance(src, list) else [src]
            used.update(cands)
            role_counts[role] = role_counts.get(role, 0) + 1
            suffix = role if role_counts[role] == 1 else f"{role}-{role_counts[role]}"
            out_name = f"{slug}_{suffix}.jpg"
            out_path = processed / out_name
            chosen = cands[0]
            if only is None or slug in only:
                if len(cands) > 1:
                    scored = [(sharpness(load(source / files[c - 1], rot, opts.get("crop"))), c) for c in cands]
                    chosen = max(scored)[1]
                steps = []
                matched = False
                if role in ("detail", "alternate") and opts.get("match", True) and front_fabric is not None:
                    raw = load(source / files[chosen - 1], rot, opts.get("crop"))
                    im, s = match_to_reference(raw, front_fabric)
                    matched = not s.startswith("match:skipped")
                    steps.append(s)
                if matched:
                    pass
                elif opts.get("wb_ref") or opts.get("wb_gains"):
                    # measure on the uncropped, rotated frame so the reference box can sit outside the crop
                    im = load(source / files[chosen - 1], rot, None)
                    im, s = white_balance_manual(im, opts.get("wb_ref"), opts.get("wb_gains"))
                    steps.append(s)
                    if opts.get("crop"):
                        c, (w, h) = opts["crop"], im.size
                        im = im.crop((int(c[0] * w), int(c[1] * h), int(c[2] * w), int(c[3] * h)))
                elif opts.get("wb", True):
                    im = load(source / files[chosen - 1], rot, opts.get("crop"))
                    im, s = white_balance(im)
                    steps.append(s)
                else:
                    im = load(source / files[chosen - 1], rot, opts.get("crop"))
                    steps.append("wb:off")
                if opts.get("levels", True) and not matched:
                    im, s = levels(im, opts.get("white_pct"), opts.get("black_point"), opts.get("gamma"))
                    steps.append(s)
                if role in ("front", "worn") and front_fabric is None:
                    front_fabric = fabric_color(im, FRONT_FABRIC_BOX if role == "front" else (0, 0, 1, 1))
                if rot:
                    steps.append(f"rotate:{rot}")
                if max(im.size) > MAX_EDGE:
                    im.thumbnail((MAX_EDGE, MAX_EDGE), Image.LANCZOS)
                im.save(out_path, quality=JPEG_QUALITY, optimize=True, progressive=True)
                if len(cands) > 1:
                    steps.append("picked-sharpest-of:" + "/".join(files[c - 1] for c in cands))
                proc_log.append((out_name, files[chosen - 1], ";".join(steps)))
                processing.append(f"{suffix}: {';'.join(steps)}")
            sources.append(f"{suffix}={files[chosen - 1]}")
            outputs.append((role, f"processed/{out_name}"))
            sheet_rows.append((f"{slug}_{suffix}", out_path))

        outputs.sort(key=lambda o: ROLE_ORDER.get(o[0], 9))
        featured = outputs[0][1]
        gallery = "|".join(o[1] for o in outputs[1:])
        sort_date, year, display = date_fields(item)
        status = item.get("status", "new")
        row = {
            "title": item["title"],
            "content": item.get("content", ""),
            "excerpt": "",
            "collection": args.collection,
            "artists": item.get("artists", ""),
            "production": item.get("production", ""),
            "venue": item.get("venue", ""),
            "location": item.get("location", ""),
            "subjects": item.get("subjects", ""),
            "item_identifier": slug_to_identifier(args.collection_slug, slug),
            "item_sort_date": sort_date,
            "item_year": year,
            "item_date_display": display,
            "item_publisher": item.get("publisher", ""),
            "item_condition": item.get("condition", ""),
            "item_materials": item.get("materials", ""),
            "item_dimensions": item.get("dimensions", ""),
            "item_rights": "",
            "item_source": "Dropbox: " + args.dropbox_prefix,
            "item_inscription": item.get("inscription", ""),
            "item_event_link": "",
            # the processed files are the archive copies now; the original filename stays in source_files
            "item_dropbox_path": f"{args.dropbox_prefix}/{Path(featured).name}",
            "featured_image": featured,
            "gallery_images": gallery,
        }
        review_rows.append({**row, "status": status, "source_files": "; ".join(sources),
                            "processing": " | ".join(processing), "review_notes": item.get("notes", ""),
                            "review_status": ""})
        if status == "new":
            import_rows.append(row)

    unused = [f"{n}:{files[n - 1]}" for n in range(1, len(files) + 1) if n not in used]
    if unused:
        print("WARNING unused source files:", ", ".join(unused))

    def write_csv(path: Path, headers: list[str], rows: list[dict]) -> None:
        with open(path, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=headers)
            w.writeheader()
            w.writerows(rows)

    cs = args.collection_slug
    write_csv(review / f"{cs}-review.csv", IMPORT_HEADERS + REVIEW_EXTRA, review_rows)
    write_csv(review / f"{cs}-import.csv", IMPORT_HEADERS, import_rows)
    if only is None:
        with open(review / f"{cs}-processing-log.tsv", "w", encoding="utf-8") as fh:
            fh.write("output\tsource\tsteps\n")
            for r in proc_log:
                fh.write("\t".join(r) + "\n")
        sheets = contact_sheets(sheet_rows, review, f"{cs}-contact-sheet")
        print(f"contact sheets: {len(sheets)}")
    print(f"items: {len(review_rows)} (import: {len(import_rows)}), images: {len(sheet_rows)}, sources used: {len(used)}/{len(files)}")


if __name__ == "__main__":
    main()
