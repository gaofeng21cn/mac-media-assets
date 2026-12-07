#!/usr/bin/env python3
"""Register imagegen cutouts with measured bounds, source receipt and review boundary.

This is a curation helper, not creative approval. It refuses a file whose alpha
is unusable so a glow or opaque-background render cannot quietly enter the
reusable inventory.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def measure(path: Path) -> dict:
    try:
        from PIL import Image
    except ImportError as error:
        raise SystemExit("Pillow is required to measure alpha: %s" % error)
    rgba = Image.open(path).convert("RGBA")
    alpha = rgba.getchannel("A")
    width, height = rgba.size
    pixels = alpha.load()
    corners = [pixels[0, 0], pixels[width - 1, 0], pixels[0, height - 1], pixels[width - 1, height - 1]]
    histogram = alpha.histogram()
    transparent = histogram[0]
    stray_1_10 = sum(histogram[1:11])
    opaque = sum(histogram[250:])
    translucent = sum(histogram[25:250])
    box = alpha.point(lambda value: 255 if value >= 25 else 0).getbbox()
    return {
        "width": width,
        "height": height,
        "image_size": [width, height],
        "corners": corners,
        "bbox": list(box) if box else None,
        "visible_bbox_alpha_ge_25": list(box) if box else None,
        "transparent_ratio": round(transparent / max(1, width * height), 4),
        "opaque_ratio": round(opaque / max(1, width * height), 4),
        "translucent_ratio": round(translucent / max(1, width * height), 4),
        "stray_1_10": stray_1_10,
        # A cutout that is fully opaque in the corners has a baked background
        # and cannot be treated as a movable paper layer.
        "is_cutout": all(value < 24 for value in corners) and transparent > 0,
        # A large translucent skirt around the subject is the halo defect that
        # previously made cached paper pieces unusable on coloured grounds.
        "halo_suspected": translucent / max(1, width * height) > 0.06,
    }


def _render_three_bg_bytes(source: Path) -> bytes:
    from PIL import Image

    rgba = Image.open(source).convert("RGBA")
    bgs = [(252, 247, 234), (30, 45, 41), (214, 226, 218)]
    col_w, row_h = 320, 320
    sc = min((col_w - 32) / max(1, rgba.width), (row_h - 32) / max(1, rgba.height))
    tw, th = max(1, int(round(rgba.width * sc))), max(1, int(round(rgba.height * sc)))
    thumb = rgba.resize((tw, th), Image.Resampling.LANCZOS)
    sheet = Image.new("RGB", (col_w * 3, row_h), (252, 247, 234))
    for idx, bg in enumerate(bgs):
        panel = Image.new("RGBA", (col_w, row_h), (*bg, 255))
        panel.alpha_composite(thumb, ((col_w - tw) // 2, (row_h - th) // 2))
        sheet.paste(panel.convert("RGB"), (idx * col_w, 0))
    buf = io.BytesIO()
    sheet.save(buf, format="JPEG", quality=84, optimize=True)
    return buf.getvalue()


def ingest(root: Path, spec: Path, cache=None) -> dict:
    value = json.loads(spec.read_text(encoding="utf-8"))
    items = value.get("assets", [value])
    results, rejected = [], []
    for item in items:
        source = Path(item["source"]).expanduser()
        source = (source if source.is_absolute() else spec.parent / source).resolve()
        identifier = item["id"]
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]*', identifier):
            rejected.append({"id": identifier, "reason": "invalid asset id"})
            continue
        if not source.is_file():
            rejected.append({"id": identifier, "reason": "missing source %s" % source})
            continue
        measurement = measure(source)
        if not measurement['bbox']:
            rejected.append({"id": identifier, "reason": "no visible content", "measurement": measurement})
            continue
        kind = item.get("kind", "transparent_subject")
        discovery = dict(item.get("discovery") or {})
        style_list = discovery.get("style")
        if isinstance(style_list, str):
            style_list = [style_list]
        is_papercut = bool(style_list and "papercut_theatre" in style_list) or item.get("style") == "papercut_theatre"
        if is_papercut:
            discovery["style"] = ["papercut_theatre"]
            if not discovery.get("category"):
                rejected.append({"id": identifier, "reason": "papercut_theatre requires explicit discovery.category"})
                continue
        if (kind in {"transparent_subject", "medical_cutout"} or is_papercut) and not measurement["is_cutout"]:
            rejected.append({"id": identifier, "reason": "corners are opaque; baked background cannot be a movable layer", "measurement": measurement})
            continue
        if measurement["halo_suspected"] and item.get("allow_halo") is not True:
            rejected.append({"id": identifier, "reason": "translucent halo above threshold", "measurement": measurement})
            continue
        if is_papercut and item.get("asset_bundle"):
            bundle = item["asset_bundle"]
            if not all(isinstance(part.get("medical"), bool) for part in bundle):
                rejected.append({"id": identifier, "reason": "papercut asset_bundle parts require explicit boolean medical flag"})
                continue
            hs = item.get("human_scale")
            if not isinstance(hs, dict) or (hs.get("calibration") or {}).get("status") != "calibrated":
                rejected.append({"id": identifier, "reason": "papercut asset_bundle requires calibrated human_scale"})
                continue
        registered_at = item.get("registered_at") or datetime.fromtimestamp(
            source.stat().st_mtime, timezone.utc
        ).isoformat()
        receipt_value = {
            "tool": item.get("tool", "built_in_imagegen"),
            "prompt": item.get("prompt", ""),
            "source_path": str(source),
            "measured": measurement,
            "registered_at": registered_at,
        }
        receipt_text = json.dumps(receipt_value, ensure_ascii=False, indent=2) + "\n"
        descriptors = [
            {
                "path": "files/payload.png",
                "role": "payload",
                "sha256": sha(source),
                "bytes": source.stat().st_size,
            },
            {
                "path": "evidence/generation-receipt.json",
                "role": "evidence",
                "sha256": hashlib.sha256(receipt_text.encode("utf-8")).hexdigest(),
                "bytes": len(receipt_text.encode("utf-8")),
            },
        ]
        three_bg_bytes = None
        if is_papercut:
            three_bg_bytes = _render_three_bg_bytes(source)
            descriptors.append({
                "path": "samples/three-backgrounds.jpg",
                "role": "sample",
                "sha256": hashlib.sha256(three_bg_bytes).hexdigest(),
                "bytes": len(three_bg_bytes),
            })
        is_med = bool(item.get("medical", kind == "medical_cutout" or discovery.get("category") in {"anatomy", "pathology", "physiology"}))
        metadata = {
            "id": identifier,
            "title": item["title"],
            "kind": kind,
            "tags": item.get("tags", []),
            "discovery": discovery,
            "entry": "files/payload.png",
            "reuse_scope": {"kind": item.get("reuse_scope", "general")},
            "status": "pending_review",
            "usage_notes": item.get("usage_notes", ""),
            "source": {"kind": "imagegen", "generation": item.get("tool", "built_in_imagegen"),
                       "plan_id": identifier, "prompt": item.get("prompt", "")},
            "content_bounds": measurement["bbox"],
            "content_bounds_format": "pixel_xyxy_right_bottom_exclusive",
            **({"registration": item["registration"]} if item.get("registration") else {}),
            **({"asset": {"asset_id": identifier, "path": "files/payload.png", "medical": is_med, "requires_alpha": True}} if is_papercut else {}),
            **({"asset_bundle": item["asset_bundle"]} if item.get("asset_bundle") else {}),
            **({"human_scale": item["human_scale"]} if item.get("human_scale") else {}),
            "alpha_measurement": measurement,
            "quality_debt": item.get("quality_debt", ["static_candidate_only", "continuous_motion_pending"]),
            "medical_review": item.get("medical_review", {"status": "pending"} if is_med else ("pending" if item.get("category") == "anatomy" else "not_applicable")),
            "review": {
                "static_alpha": "checked_on_light_dark_color_composites" if is_papercut else "measured_on_ingest",
                "full_motion": "pending",
                **({"current_shot": "pending"} if is_papercut else {}),
            },
        }
        body = {**metadata, "files": descriptors}
        revision = hashlib.sha256(
            json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()[:20]
        record_dir = root / "entries" / identifier / revision
        payload = record_dir / "files" / "payload.png"
        payload.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, payload)
        receipt = record_dir / "evidence" / "generation-receipt.json"
        receipt.parent.mkdir(parents=True, exist_ok=True)
        receipt.write_text(receipt_text, encoding="utf-8")
        if three_bg_bytes is not None:
            sample_file = record_dir / "samples" / "three-backgrounds.jpg"
            sample_file.parent.mkdir(parents=True, exist_ok=True)
            sample_file.write_bytes(three_bg_bytes)
        record = {"schema": "animation_element/v1", **body, "revision": revision}
        record_path = record_dir / "record.json"
        record_path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        catalog_path = root / "catalog.json"
        catalog = json.loads(catalog_path.read_text(encoding="utf-8")) if catalog_path.exists() else {"schema": "animation_element_library/v1", "items": []}
        relative = str(record_path.relative_to(root))
        if not any(row.get("record") == relative for row in catalog["items"]):
            catalog["items"].append({"id": identifier, "revision": revision, "record": relative})
            catalog_path.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        from optimize_media import prepare_asset
        row = {'id': 'paper:' + identifier + '@' + revision, 'source_id': identifier,
               'revision': revision, 'kind': metadata['kind'], 'discovery': metadata['discovery'],
               'portable_record': relative, 'portable_record_sha256': sha(record_path),
               'payload': [{**part, 'path': str(record_dir.relative_to(root) / part['path'])}
                           for part in descriptors]}
        try:
            prepared = prepare_asset(root, row, cache)
            delivery = {"status": "prepared", "asset_id": prepared['row']['id'], "source_preserved": True}
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            delivery = {"status": "diagnostic", "reason": str(error), "source_preserved": True}
        results.append({"id": identifier, "revision": revision, "record": relative,
                        "bounds": measurement["bbox"], "is_cutout": measurement["is_cutout"],
                        "delivery": delivery})
    from repository_media import notify_library, reconcile
    ingestion = notify_library(root, [item['record'] for item in results], cache)
    if (root/'.git').exists():
        ingestion.append(reconcile(root,cache=cache))
    return {"schema": "mac_generated_ingest/v1", "registered": results, "rejected": rejected,
            "repository_ingestion": ingestion}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--spec", type=Path, required=True, help="JSON describing generated cutouts")
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--cache", type=Path)
    args = parser.parse_args()
    print(json.dumps(ingest(args.root.resolve(), args.spec.resolve(), args.cache), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
