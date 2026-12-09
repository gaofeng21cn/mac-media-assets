"""Tests for Phase A `papercut_theatre` architecture, style isolation, verify gates, and packer."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from query_assets import all_catalog_rows, available, effective_row, load_curation, query, seq
import pack_papercut_asset as packer


class PapercutCatalogArchitectureTests(unittest.TestCase):
    def test_pack_pair_and_chinese_system_queries(self):
        coverage = json.loads((ROOT / 'collections/papercut-coverage.json').read_text(encoding='utf-8'))['summary']
        self.assertEqual(coverage['total_slots'], 160)
        self.assertEqual(coverage['covered_slots'], 160)
        self.assertEqual(coverage['pending_slots'], 0)
        self.assertEqual(coverage['active_papercut_assets'], 218)
        core = query(ROOT, pack='papercut')
        self.assertEqual(len(core), coverage['active_papercut_assets'])
        studio = query(ROOT, pack='papercut-studio')
        self.assertTrue(any('shared_audio' in r['discovery']['style'] for r in studio))
        self.assertEqual(query(ROOT, pack='unknown-pack'), [])
        pair = query(ROOT, pair_group='artery_plaque_pair')
        self.assertEqual([r['discovery']['state_role'] for r in pair], ['normal', 'pathology'])
        chinese = query(ROOT, system='高血压')
        english = query(ROOT, system='cardiovascular')
        self.assertTrue({r['id'] for r in chinese} <= {r['id'] for r in english})
        specialty = query(ROOT, pack='specialty:高血压')
        self.assertTrue(specialty)
        self.assertTrue(all('papercut_theatre' in r['discovery']['style'] for r in specialty))
        cli_pair = subprocess.run(
            [sys.executable, str(ROOT / 'tools/query_assets.py'), '--pair-group', 'artery_plaque_pair', '--json'],
            capture_output=True, text=True, check=True,
        )
        self.assertEqual([r['discovery']['state_role'] for r in json.loads(cli_pair.stdout)], ['normal', 'pathology'])
        cli_system = subprocess.run(
            [sys.executable, str(ROOT / 'tools/query_assets.py'), '--system', '高血压', '--json'],
            capture_output=True, text=True, check=True,
        )
        self.assertTrue(json.loads(cli_system.stdout))

    def test_new_papercut_profile_contains_only_papercut_payloads(self):
        from materialize_package import package_paths
        result = subprocess.run(
            [sys.executable, str(ROOT / 'tools/materialize_package.py'), '--help'],
            capture_output=True, text=True, check=True,
        )
        self.assertIn('papercut-studio', result.stdout)
        spec = json.loads((ROOT / 'collections/packs.json').read_text(encoding='utf-8'))
        self.assertIn('specialty:<medical_system_id>', spec['dynamic_rules'])
        bundled = set(json.loads((ROOT / 'catalog/media-storage.json').read_text(encoding='utf-8'))['bundled_source_ids'])
        paths = package_paths(ROOT, 'papercut')
        rows = all_catalog_rows(ROOT)
        bundled_payloads = {part['path'] for row in rows if row['source_id'] in bundled for part in row['payload']}
        self.assertTrue(bundled_payloads.issubset(set(paths)))
        self.assertFalse(any('/paper_collage/' in path for path in paths))

    def test_all_current_puppet_rigs_have_mouth_visemes(self):
        names = [
            'puppet_adult_woman_papercut_v1', 'puppet_adult_man_papercut_v1',
            'puppet_elder_papercut_v1', 'puppet_child_papercut_v1',
            'puppet_pregnant_woman_papercut_v1', 'puppet_clinician_generic_papercut_v1',
            'puppet_toddler_papercut_v1', 'puppet_teen_student_papercut_v1',
            'puppet_elder_mobility_aid_papercut_v1', 'puppet_postpartum_mother_papercut_v1',
        ]
        from media_store import fetch as fetch_media, locate
        puppet_rows = [query(ROOT, asset_id=name)[0] for name in names]
        with tempfile.TemporaryDirectory() as cache:
            fetch_media(ROOT, puppet_rows, cache)
            for name in names:
                row = query(ROOT, asset_id=name)[0]
                rig_part = next(p for p in row['payload'] if p['path'].endswith('/rig.json'))
                rig_path = locate(ROOT, rig_part, cache)
                self.assertIsNotNone(rig_path)
                rig = json.loads(rig_path.read_text(encoding='utf-8'))
                self.assertEqual(set(rig['mouthVisemes']), {'closed', 'softOpen', 'midOpen'})
                self.assertEqual(rig['parts']['head_talk_soft']['pivotX'], rig['parts']['head_neutral']['pivotX'])
                self.assertEqual(rig['parts']['head_talk_soft']['pivotY'], rig['parts']['head_neutral']['pivotY'])

    def test_all_available_assets_map_to_standard_taxonomy_categories_and_explicit_styles(self):
        taxonomy = json.loads((ROOT / "collections/taxonomy.json").read_text(encoding="utf-8"))
        valid_categories = {c["id"] for c in taxonomy["categories"]}
        self.assertEqual(len(valid_categories), 17)
        self.assertEqual(len(query(ROOT, category='mechanism', style='papercut_theatre')), 16)
        self.assertCountEqual(
            [row['source_id'] for row in query(ROOT, category='triage_maps')],
            [
                'abdomen_five_zone_triage_map_papercut_v1',
                'acute_abdomen_three_donts_shield_papercut_v1',
                'chronic_cough_four_causes_triage_map_papercut_v1',
                'emergency_phone_card_papercut_v1',
                'gestation_week_20_30_tape_papercut_v1',
                'psa_pretest_avoidance_shield_papercut_v1',
                'carotid_stenosis_50_70_triage_map_papercut_v1',
                'palpitation_four_triggers_triage_map_papercut_v1',
                'rehab_three_step_staircase_papercut_v1',
            ],
        )
        self.assertEqual(len(taxonomy["medical_systems"]), 14)

        discovery = json.loads((ROOT / "collections/discovery.json").read_text(encoding="utf-8"))["assets"]
        for sid, meta in discovery.items():
            self.assertIn(meta.get("category"), valid_categories, f"discovery invalid category for {sid}")
            styles = seq(meta.get("style"))
            self.assertTrue(styles, f"discovery missing style for {sid}")
            self.assertFalse(
                "papercut_theatre" in styles and "paper_collage" in styles,
                f"mixed styles on {sid}",
            )

        curation = load_curation(ROOT)
        avail_rows = [effective_row(r, curation) for r in all_catalog_rows(ROOT) if available(effective_row(r, curation))]
        self.assertGreater(len(avail_rows), 300)
        for row in avail_rows:
            d = row.get("discovery") or {}
            self.assertIn(d.get("category"), valid_categories, f"row invalid category for {row['id']}")
            styles = seq(d.get("style"))
            self.assertTrue(styles, f"row missing style for {row['id']}")
            self.assertFalse("papercut_theatre" in styles and "paper_collage" in styles)

    def test_cli_style_queries_are_strictly_disjoint(self):
        p_res = subprocess.run(
            [sys.executable, str(ROOT / "tools/query_assets.py"), "--style", "papercut_theatre", "--json"],
            capture_output=True,
            text=True,
            check=True,
        )
        c_res = subprocess.run(
            [sys.executable, str(ROOT / "tools/query_assets.py"), "--style", "paper_collage", "--json"],
            capture_output=True,
            text=True,
            check=True,
        )
        p_ids = {r["id"] for r in json.loads(p_res.stdout)}
        c_ids = {r["id"] for r in json.loads(c_res.stdout)}
        self.assertTrue(p_ids)
        self.assertTrue(c_ids)
        self.assertEqual(p_ids & c_ids, set())

    def test_preview_engine_catalog_mjs_filters_styles_cleanly(self):
        script = """
        import { STYLE_OPTIONS, PACK_OPTIONS, filterRowsByStyle, matchesSystem, matchesPack } from './tools/preview-engine/catalog.mjs';
        const sample = [
          { id: 'paper:a@1', source_id: 'a', kind: 'transparent_subject', discovery: { style: ['papercut_theatre'], pack_tier: 'papercut-core', medical_systems: ['cardiovascular'] } },
          { id: 'paper:b@1', source_id: 'b', kind: 'image', discovery: { style: ['paper_collage'] } },
          { id: 'paper:c@1', source_id: 'c', kind: 'audio', discovery: { style: ['shared_audio'] } },
        ];
        const out = {
          options: STYLE_OPTIONS.map(o => o.value),
          packs: PACK_OPTIONS.map(o => o.value),
          papercut: filterRowsByStyle(sample, 'papercut_theatre').map(r => r.source_id),
          collage: filterRowsByStyle(sample, 'paper_collage').map(r => r.source_id),
          all: filterRowsByStyle(sample, 'all').map(r => r.source_id),
          system: matchesSystem(sample[0], 'cardiovascular'),
          pack: matchesPack(sample[0], 'papercut-core'),
        };
        console.log(JSON.stringify(out));
        """
        res = subprocess.run(["node", "--input-type=module", "-e", script], cwd=ROOT, capture_output=True, text=True, check=True)
        parsed = json.loads(res.stdout)
        self.assertEqual(parsed["options"], ["all", "papercut_theatre", "paper_collage"])
        self.assertEqual(parsed["packs"], ["all", "papercut-core", "papercut", "legacy-collage"])
        self.assertEqual(parsed["papercut"], ["a"])
        self.assertEqual(parsed["collage"], ["b"])
        self.assertEqual(parsed["all"], ["a", "b", "c"])
        self.assertTrue(parsed["system"])
        self.assertTrue(parsed["pack"])


class PapercutPackAndVerifyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.repo = self.base / "repo"
        self.repo.mkdir()
        self.env = patch.dict(os.environ, {"MAC_MEDIA_STATE": str(self.base / "state")})
        self.env.start()
        self.addCleanup(self.env.stop)

        # Minimal valid opl.package.v2 repo fixture
        for folder in ("catalog", "collections", "contracts", "records", "payloads"):
            (self.repo / folder).mkdir()
        shutil.copy2(ROOT / "opl-package.json", self.repo / "opl-package.json")
        shutil.copy2(ROOT / "opl-package.json", self.repo / "contracts/opl_capability_package_manifest.json")
        for name in ("plugin.json", ".codex-plugin/plugin.json", ".agents/plugins/marketplace.json"):
            dst = self.repo / name
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text("{}\n", encoding="utf-8")
        shutil.copy2(ROOT / "collections/taxonomy.json", self.repo / "collections/taxonomy.json")
        (self.repo / "collections/series.json").write_text('{"series": {}, "aliases": {}}\n', encoding="utf-8")
        (self.repo / "collections/curation.json").write_text('{"schema": "v1", "assets": {}}\n', encoding="utf-8")
        (self.repo / "collections/discovery.json").write_text('{"schema": "mac_asset_discovery/v1", "assets": {}}\n', encoding="utf-8")
        (self.repo / "collections/character-scale.json").write_text('{"assets": {}}\n', encoding="utf-8")
        (self.repo / "catalog/assets.jsonl").write_text("", encoding="utf-8")
        (self.repo / "catalog/media-storage.json").write_text(
            json.dumps({"profile": "catalog", "bundled_source_ids": []}, indent=2) + "\n",
            encoding="utf-8",
        )
        cov = {
            "schema": "mac_papercut_coverage/v1",
            "style_contract": {"style_id": "papercut_theatre"},
            "slot_matrix": {
                "care_props": {
                    "slots": [
                        {
                            "id": "demo_prop",
                            "target_source_ids": ["demo_box_papercut_v1"],
                            "status": "planned",
                            "current_source_ids": [],
                            "current_asset_ids": [],
                        }
                    ]
                }
            },
            "summary": {"total_slots": 1, "covered_slots": 0, "pending_slots": 1},
        }
        (self.repo / "collections/papercut-coverage.json").write_text(json.dumps(cov, indent=2) + "\n", encoding="utf-8")

    def _make_magenta_cardstock(self, path: Path, color=(24, 85, 73)) -> Path:
        im = Image.new("RGBA", (320, 320), (255, 0, 255, 255))
        d = ImageDraw.Draw(im)
        d.rounded_rectangle([70, 60, 250, 260], radius=22, fill=(*color, 255), outline=(252, 247, 234, 255), width=6)
        im.save(path)
        return path

    def test_pack_reviewed_cutout_preserves_canvas_and_rgba(self):
        source = self.base / "reviewed.png"
        original = Image.new("RGBA", (128, 96), (12, 34, 56, 0))
        original.paste((24, 85, 73, 255), (17, 9, 108, 74))
        original.save(source)

        packed = packer.register_packed_asset(
            self.repo,
            {
                "id": "demo_box_papercut_v1",
                "title": "测试松绿药盒",
                "source": source.name,
                "source_is_clean": True,
                "trim_px": 0,
                "pad": 0,
                "target_max_side": None,
                "discovery": {"category": "care", "display_title": "测试松绿药盒"},
            },
            self.base,
        )

        record = json.loads((self.repo / packed["record"]).read_text(encoding="utf-8"))
        self.assertEqual(record["content_bounds"], [17, 9, 108, 74])
        payload = self.repo / "payloads/paper-theatre/demo_box_papercut_v1" / packed["revision"] / record["entry"]
        with Image.open(payload) as output:
            self.assertEqual(output.size, original.size)
            self.assertEqual(output.convert("RGBA").tobytes(), original.tobytes())

    def test_papercut_profile_export_contains_the_registered_runtime_payload(self):
        from materialize_package import export

        raw_dir = self.base / 'export-raw'
        raw_dir.mkdir()
        source = self._make_magenta_cardstock(raw_dir / 'export.png')
        packer.register_packed_asset(
            self.repo,
            {
                'id': 'demo_box_papercut_v1',
                'title': '测试松绿药盒',
                'mode': 'single',
                'kind': 'transparent_subject',
                'medical': False,
                'source': str(source),
                'medical_systems': ['primary_nutrition'],
                'discovery': {'category': 'care', 'display_title': '测试松绿药盒'},
            },
            raw_dir,
        )
        package = json.loads((self.repo / 'opl-package.json').read_text(encoding='utf-8'))
        icon = package['identity']['icon']
        icon_path = self.repo / icon
        icon_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / icon, icon_path)

        destination = self.base / 'papercut-export'
        export(self.repo, destination, profile='papercut')
        storage = json.loads((destination / 'catalog/media-storage.json').read_text(encoding='utf-8'))
        self.assertEqual(storage['profile'], 'papercut')
        exported_rows = [json.loads(line) for line in (destination / 'catalog/assets.jsonl').read_text().splitlines() if line.strip()]
        demo = next(row for row in exported_rows if row['source_id'] == 'demo_box_papercut_v1')
        for item in demo['payload']:
            self.assertEqual((destination / item['path']).is_file(), item['role'] != 'sample')
        payloads = [path for path in (destination / 'payloads').rglob('*') if path.is_file()]
        self.assertTrue(payloads)
        self.assertFalse(any('paper-collage' in str(path) for path in payloads))

    def test_pack_single_bundle_and_rig_pass_strict_verify_catalog(self):
        raw_dir = self.base / "raw"
        raw_dir.mkdir()
        box_png = self._make_magenta_cardstock(raw_dir / "box.png", (24, 85, 73))
        cap_png = self._make_magenta_cardstock(raw_dir / "cap.png", (200, 81, 60))

        # 1. Reject private author IDs
        with self.assertRaisesRegex(ValueError, "公私隔离红线"):
            packer.register_packed_asset(
                self.repo,
                {"id": "dr_mie_papercut_v1", "title": "禁止", "source": str(box_png), "discovery": {"category": "characters"}},
                raw_dir,
            )

        # 2. Pack single prop + 2-part bundle
        res_single = packer.register_packed_asset(
            self.repo,
            {
                "id": "demo_box_papercut_v1",
                "title": "测试松绿药盒",
                "mode": "single",
                "kind": "transparent_subject",
                "medical": False,
                "source": str(box_png),
                "medical_systems": ["primary_nutrition"],
                "discovery": {"category": "care", "display_title": "测试松绿药盒"},
            },
            raw_dir,
        )
        self.assertEqual(res_single["coverage_summary"]["covered_slots"], 1)

        packer.register_packed_asset(
            self.repo,
            {
                "id": "demo_bottle_papercut_v1",
                "title": "测试分体药瓶",
                "mode": "bundle",
                "kind": "transparent_subject",
                "medical": False,
                "nominal_height_cm": 12.0,
                "parts": [
                    {"part_id": "bottle_body", "label": "瓶身", "source": str(box_png), "medical": False},
                    {"part_id": "bottle_cap", "label": "瓶盖", "source": str(cap_png), "medical": False},
                ],
                "discovery": {"category": "care", "display_title": "测试分体药瓶"},
                "medical_systems": ["primary_nutrition"],
            },
            raw_dir,
        )

        # 3. Pack 2.5-head puppet rig
        atlas_im = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
        d = ImageDraw.Draw(atlas_im)
        part_boxes = {
            "head_neutral": (16, 16, 120, 120),
            "head_blink": (150, 16, 120, 120),
            "head_focus": (284, 16, 120, 120),
            "head_warm": (16, 150, 120, 120),
            "torso": (150, 150, 100, 110),
            "lower_body": (270, 150, 96, 100),
            "arm_far_arm": (380, 150, 48, 100),
            "arm_near_upper": (16, 290, 48, 70),
            "arm_near_forearm_rest": (80, 290, 56, 70),
            "arm_near_forearm_open": (150, 290, 64, 70),
        }
        parts_spec = {}
        for pname, (x, y, w, h) in part_boxes.items():
            d.rounded_rectangle([x + 4, y + 4, x + w - 4, y + h - 4], radius=12, fill=(44, 122, 107, 255))
            parts_spec[pname] = {"x": x, "y": y, "w": w, "h": h, "pivotX": 0.5, "pivotY": 0.85 if "head" in pname else 0.2}
        atlas_png = raw_dir / "atlas.png"
        atlas_im.save(atlas_png)
        rig_json = raw_dir / "rig.json"
        rig_spec = {
            "version": 1,
            "actorId": "puppet_demo_papercut_v1",
            "imageId": "puppet_demo_papercut_v1",
            "logicalWidth": 260,
            "logicalHeight": 300,
            "origin": [130, 290],
            "sourceFacesRight": False,
            "contentBounds": [40, 10, 220, 290],
            "parts": parts_spec,
            "joints": {
                "lowerBody": {"x": 130, "y": 290, "restRot": 0.0},
                "torso": {"x": 130, "y": 210, "restRot": 0.0},
                "head": {"x": 130, "y": 125, "restRot": 0.0},
                "armFarUpper": {"x": 100, "y": 140, "restRot": 0.08},
                "armNearUpper": {"x": 162, "y": 140, "restRot": -0.08},
                "armNearForearm": {"x": 168, "y": 182, "restRot": -0.05},
            },
            "expressions": {
                "neutral": "head_neutral",
                "blink": "head_blink",
                "focus": "head_focus",
                "warm": "head_warm",
            },
            "forearmNearVariants": {
                "rest": "arm_near_forearm_rest",
                "open_palm": "arm_near_forearm_open",
                "point_card": "arm_near_forearm_open",
                "remind": "arm_near_forearm_open",
            },
            "mouthVisemes": {"closed": "head_neutral", "softOpen": "head_talk_soft", "midOpen": "head_talk_open"},
        }
        for name in ("head_talk_soft", "head_talk_open"):
            parts_spec[name] = dict(parts_spec["head_neutral"])
        rig_json.write_text(json.dumps(rig_spec, indent=2) + "\n", encoding="utf-8")
        packer.register_packed_asset(
            self.repo,
            {
                "id": "puppet_demo_papercut_v1",
                "title": "测试 2.5 头身纸偶",
                "mode": "puppet_rig",
                "kind": "transparent_subject",
                "atlas_png": str(atlas_png),
                "rig_json": str(rig_json),
                "nominal_height_cm": 165.0,
                "head_height_ratio": 0.418,
                "discovery": {"category": "characters", "display_title": "测试 2.5 头身纸偶"},
                "medical_systems": ["primary_nutrition"],
            },
            raw_dir,
        )

        # Verify catalog passes cleanly
        verify = subprocess.run(
            [sys.executable, str(ROOT / "tools/verify_catalog.py"), "--root", str(self.repo), "--metadata-only"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(verify.returncode, 0, verify.stdout + verify.stderr)
        self.assertEqual(json.loads(verify.stdout)["errors"], [])

        # Tamper with bundle medical flag -> verify_catalog must catch it
        bundle_row = next(r for r in all_catalog_rows(self.repo) if r["source_id"] == "demo_bottle_papercut_v1")
        rec_path = self.repo / bundle_row["portable_record"]
        rec = json.loads(rec_path.read_text(encoding="utf-8"))
        del rec["asset_bundle"][0]["medical"]
        rec_path.write_text(json.dumps(rec, indent=2) + "\n", encoding="utf-8")
        verify_bad = subprocess.run(
            [sys.executable, str(ROOT / "tools/verify_catalog.py"), "--root", str(self.repo), "--metadata-only"],
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(verify_bad.returncode, 0)
        errs = json.loads(verify_bad.stdout)["errors"]
        self.assertTrue(any("papercut_bundle_missing_medical_flag" in e for e in errs), errs)


if __name__ == "__main__":
    unittest.main()
