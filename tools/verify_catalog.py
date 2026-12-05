#!/usr/bin/env python3
"""Verify the external medical-video asset catalog without changing it."""
from __future__ import annotations
import argparse, hashlib, json
from pathlib import Path
from apply_character_anchors import canonical_revision
from query_assets import load_curation, effective_row, available


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    ap.add_argument('--metadata-only', action='store_true', help='校验轻量安装的登记与已缓存字节；未获取媒体保留缺项计数')
    args = ap.parse_args()
    root = args.root.resolve()
    package = json.loads((root / "opl-package.json").read_text(encoding="utf-8"))
    handler = package.get("provides", {}).get("contribution_handler", {})
    views = package.get("ui", {}).get("declarative", {}).get("views", [])
    package_errors = []
    if not isinstance(views, list):
        views = []
    if (
        package.get("schema_version") != "opl.package.v2"
        or package.get("identity", {}).get("id") != "mac-media-assets"
        or not package.get("identity", {}).get("version")
        or handler != {"kind": "cli", "argv": ["python3", "tools/query_assets.py", "--app-review"],
                       "transport": "stdin_json_stdout_json"}
        or len(views) != 1
        or views[0].get("id") != "mac-media-assets.review"
        or views[0].get("view_type") != "list_detail"
        or views[0].get("slot") != "settings.section"
        or views[0].get("data_ref") != "mac.media.v1#review"
    ):
        package_errors.append("v2_contribution_not_package_bound")
    owner_manifest = root / "contracts/opl_capability_package_manifest.json"
    if owner_manifest.is_file():
        owner_pkg = json.loads(owner_manifest.read_text(encoding="utf-8"))
        if (
            owner_pkg.get("identity", {}).get("id") != "mac-media-assets"
            or owner_pkg.get("identity", {}).get("version") != package.get("identity", {}).get("version")
        ):
            package_errors.append("v2_owner_manifest_mismatch")
    if (root / "app-contribution-adapter.json").exists():
        package_errors.append("deprecated_contribution_adapter_present")
    catalog = root / "catalog/assets.jsonl"
    collections = root / "collections/series.json"
    rows = [json.loads(line) for line in catalog.read_text(encoding="utf-8").splitlines() if line.strip()]
    known = json.loads(collections.read_text(encoding="utf-8"))
    series_ids = set(known.get("series", {})) | set(known.get("aliases", {}))
    errors: list[str] = package_errors
    drifted_files: list[str] = []
    ids: set[str] = set()
    source_revisions: dict[str, set[str]] = {}
    payloads = 0
    remote_payloads = 0
    from media_store import storage, source_url
    storage_spec = storage(root)
    historical_invalid_revisions = 0
    curation = load_curation(root)
    for row in rows:
        rid = row.get("id")
        if row != effective_row(row, curation):
            errors.append(f"stale_curation_projection:{rid}")
        evidence = row.get('curation', {}).get('evidence_ref')
        if evidence and not (root / evidence.split('#')[0]).is_file():
            errors.append(f"missing_curation_evidence:{rid}")
        if row.get("kind") == "brand" or (row.get("reuse_scope") or {}).get("kind") == "author":
            errors.append(f"private_author_asset:{rid}")
        if not rid or rid in ids:
            errors.append(f"duplicate_or_missing_id:{rid}")
        ids.add(rid)
        if row.get('source_id') and row.get('revision'):
            source_revisions.setdefault(row['source_id'], set()).add(row['revision'])
        if row.get('portable_record'):
            record_path = (root / row['portable_record']).resolve()
            if not record_path.is_relative_to(root) or not record_path.is_file():
                errors.append(f"missing_or_outside_record:{rid}")
            else:
                record = json.loads(record_path.read_text())
                if record.get('id') != row.get('source_id') or record.get('revision') != row.get('revision'):
                    errors.append(f"record_identity:{rid}")
                if digest(record_path) != row.get('portable_record_sha256'):
                    drifted_files.append(f"record_sha256:{rid}")
                if canonical_revision(record) != row.get('revision'):
                    if row.get('curation', {}).get('status') == 'superseded':
                        historical_invalid_revisions += 1
                    else:
                        errors.append(f"record_revision:{rid}")
                for original in record.get('files', []):
                    suffix = '/' + row['source_id'] + '/' + row['revision'] + '/' + original['path']
                    mapped = [item for item in row.get('payload', []) if item['path'].endswith(suffix)]
                    if len(mapped) != 1 or mapped[0]['sha256'] != original['sha256'] or mapped[0]['bytes'] != original['bytes']:
                        errors.append(f"record_payload_mapping:{rid}:{original['path']}")
                paths = {item['path'] for item in record.get('files', [])}
                for part in record.get('asset_bundle', []):
                    if part.get('path') not in paths:
                        errors.append(f"missing_bundle_part:{rid}:{part.get('asset_id')}")
        for item in row.get("payload", []):
            payloads += 1
            path = (root / item.get("path", "")).resolve()
            if not path.is_relative_to(root):
                errors.append(f"payload_outside_root:{rid}")
                continue
            if item.get('storage') == 'object':
                from media_store import locate
                resolved = locate(root,item)
                if resolved is not None:
                    path = resolved
            if not path.is_file():
                if args.metadata_only and row['source_id'] not in storage_spec.get('bundled_source_ids', []):
                    try:
                        if item.get('storage') == 'object' and not storage_spec.get('object_source'):
                            remote_payloads += 1
                            continue
                        source_url(storage_spec, item)
                        remote_payloads += 1
                    except (ValueError, KeyError):
                        errors.append(f"missing_without_pinned_source:{item.get('path')}")
                else:
                    errors.append(f"missing:{item.get('path')}")
                continue
            actual = digest(path)
            if actual != item.get("sha256"):
                drifted_files.append(f"sha256:{item.get('path')}")
            if path.stat().st_size != item.get("bytes"):
                drifted_files.append(f"bytes:{item.get('path')}")
        for sid in row.get("series_ids", []):
            if sid not in series_ids:
                errors.append(f"unknown_series:{sid}:{rid}")
    records_dir = root / "records"
    if records_dir.is_dir():
        for rec_file in sorted(records_dir.rglob("*")):
            if rec_file.is_file() and rec_file.name != "record.json":
                errors.append(f"orphan_record_file:{rec_file.relative_to(root)}")
    anchors_path = root / "collections/character-anchors.json"
    coverage_path = root / "collections/character-coverage.json"
    scale_path = root / "collections/character-scale.json"
    if scale_path.is_file():
        scale = json.loads(scale_path.read_text(encoding="utf-8"))
        scale_assets = scale.get("assets") or {}
        for identifier, value in scale_assets.items():
            if not isinstance(value.get("nominal_height_cm"), (int, float)) or value["nominal_height_cm"] <= 0:
                errors.append(f"character_scale_invalid:{identifier}")
            row = next((item for item in rows if item['id'] == identifier), None)
            if not row or value.get('source_asset_id') != identifier:
                errors.append(f"character_scale_identity:{identifier}")
            elif value.get('source_sha256') not in {part['sha256'] for part in row['payload']}:
                errors.append(f"character_scale_payload:{identifier}")
    if anchors_path.is_file():
        anchors = json.loads(anchors_path.read_text(encoding="utf-8")).get("assets", {})
        for source_id, registration in anchors.items():
            matches = []
            for row in rows:
                if row.get("source_id") != source_id:
                    continue
                record_path = root / row.get("portable_record", "")
                if not record_path.is_file():
                    continue
                record = json.loads(record_path.read_text(encoding="utf-8"))
                recorded = record.get("registration") or (record.get("asset") or {}).get("registration") or {}
                if recorded == registration and canonical_revision(record) == row.get("revision"):
                    matches.append(row)
            if len(matches) != 1:
                errors.append(f"character_anchor_revision:{source_id}:{len(matches)}")
    if coverage_path.is_file():
        coverage = json.loads(coverage_path.read_text(encoding="utf-8"))
        for role_id, role in (coverage.get("roles") or {}).items():
            for pose, asset_id in (role.get("current_assets") or {}).items():
                if asset_id and asset_id not in ids:
                    errors.append(f"character_coverage_asset:{role_id}:{pose}:{asset_id}")
                elif asset_id:
                    row = next(row for row in rows if row["id"] == asset_id)
                    if row.get('curation', {}).get('status') in {'superseded', 'needs_rebuild'}:
                        errors.append(f"character_coverage_withdrawn:{role_id}:{pose}:{asset_id}")
                    wanted = anchors.get(row.get('source_id')) if anchors_path.is_file() else None
                    record = json.loads((root / row['portable_record']).read_text(encoding='utf-8'))
                    recorded = record.get('registration') or (record.get('asset') or {}).get('registration') or {}
                    if wanted and recorded != wanted:
                        errors.append(f"character_coverage_stale_anchors:{role_id}:{pose}:{asset_id}")
    # Optional collections guard resource identity, not creative field completion.
    medical_coverage = root / 'collections/medical-coverage.json'
    if medical_coverage.is_file():
        current_sources = {row['source_id'] for row in rows if available(effective_row(row, curation))}
        for scenario in json.loads(medical_coverage.read_text()).get('scenarios', []):
            for source_id in scenario.get('existing_source_ids', []):
                if source_id not in current_sources:
                    errors.append(f"medical_coverage_source:{scenario['id']}:{source_id}")
    for filename, field in [('assemblies.json', 'assemblies'), ('event-kits.json', 'kits')]:
        source = root / 'collections' / filename
        if not source.is_file():
            continue
        for collection in json.loads(source.read_text()).get(field, []):
            for part in collection.get('parts', []):
                if part.get('asset_id') not in ids:
                    errors.append(f"collection_resource:{filename}:{part.get('asset_id')}")
                else:
                    member = next(row for row in rows if row['id'] == part['asset_id'])
                    if not available(effective_row(member, curation)):
                        errors.append(f"collection_withdrawn:{filename}:{collection['id']}:{member['id']}")
                    if part.get('revision') != member['revision'] or part.get('source_id') != member['source_id']:
                        errors.append(f"collection_identity:{filename}:{collection['id']}:{member['id']}")
            preview = collection.get('preview_asset_id')
            if preview and preview not in {part.get('asset_id') for part in collection.get('parts', [])}:
                errors.append(f"collection_preview_not_member:{filename}:{collection['id']}")
    result = {
        "schema": "medical_video_asset_verify/v1",
        "status": "passed" if not errors else "diagnostic",
        "assets": len(rows), "asset_identities": len(source_revisions),
        "registered_versions": len(rows), "reference_versions": 0, "payload_files": payloads,
        'remote_payloads_not_verified': remote_payloads,
        'verification_scope': 'metadata_and_local_payloads' if args.metadata_only else 'all_payloads',
        "historical_invalid_revisions_excluded": historical_invalid_revisions,
        "errors": errors,
        "drifted_files": drifted_files,
        "note": "仅证明登记、载荷和哈希一致；不证明艺术、连续动作、听感、医学或发布质量",
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if not errors else 2


if __name__ == "__main__":
    raise SystemExit(main())
