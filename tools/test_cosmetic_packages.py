"""Owner batch publishing and actual downloaded model/game resource contracts."""
import base64
import copy
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageChops

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
import _sandbox_home
_sandbox_home.isolate()
from cubeon import cosmetic_packages as packages, cosmetics, cosmetics_store, packformat

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("publisher", ROOT / "worker/manage-cosmetics.py")
publisher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(publisher)


class Packages(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.folder = self.root / "cosmetics"
        publisher.setup(self.folder)
        self.storage = self.root / "downloads"
        patcher = patch.object(packages, "DIRECTORY", self.storage)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(cosmetics.invalidate_cache)
        cosmetics.invalidate_cache()

    def model(self, kind="pet", item_id="my-pet"):
        source = self.folder / "examples" / (kind + ".json")
        value = json.loads(source.read_text())
        value["id"] = item_id
        source.write_text(json.dumps(value))
        values = publisher.prepare_model(source, kind)
        data = base64.b64decode(values[4])
        metadata = dict(id=values[0], name=values[1], description=values[2], mime_type=values[3],
                        byte_size=values[5], sha256=values[6], preview_png=values[7], kind=kind)
        return data, metadata

    def test_batch_validates_all_and_detects_id_collisions(self):
        self.assertEqual(len(publisher.prepare_folder(self.folder)), 1)
        shutil.copyfile(self.folder / "examples/pet.json", self.folder / "pets/new-pet.json")
        shutil.copyfile(self.folder / "examples/wing.json", self.folder / "wings/new-wing.json")
        values = publisher.prepare_folder(self.folder)
        self.assertEqual(len(values), 3)
        self.assertEqual([v[8] for v in values[1:]], ["pet", "wing"])
        duplicate = self.folder / "wings/duplicate.json"
        duplicate.write_text((self.folder / "wings/new-wing.json").read_text())
        with self.assertRaisesRegex(ValueError, "same id"):
            publisher.prepare_folder(self.folder)

    def test_dry_run_never_reads_credentials_or_contacts_neon(self):
        with patch.object(sys, "argv", ["publisher", "sync", "--folder", str(self.folder), "--dry-run"]), \
                patch.object(publisher, "connection_from_env", side_effect=AssertionError("credentials read")), \
                patch.object(publisher, "query", side_effect=AssertionError("network access")):
            publisher.main()
        (self.folder / "capes/broken.gif").write_bytes(b"invalid")
        with patch.object(sys, "argv", ["publisher", "sync", "--folder", str(self.folder)]), \
                patch.object(publisher, "query", side_effect=AssertionError("partial upload")), self.assertRaises(SystemExit):
            publisher.main()

    def test_unchanged_upsert_keeps_timestamp_and_published_entry(self):
        values = publisher.prepare_folder(self.folder)[0]
        with patch.object(publisher, "query", return_value=[]) as query:
            self.assertEqual(publisher.publish("secret", values), [])
        sql, params = query.call_args.args[1:]
        self.assertIn("IS DISTINCT FROM", sql)
        self.assertIn("cubeon_cosmetics.published", sql)
        self.assertEqual(params[-1], "cape")

    def test_actual_pet_and_wing_download_preview_and_game_sync(self):
        cfg = {"last_version": "1.21.1"}
        game = self.root / "game"
        game.mkdir()
        (game / "options.txt").write_text('resourcePacks:["vanilla","file/player-pack.zip"]\nfov:0.7\n')
        for kind, slot in (("pet", "shoulder"), ("wing", "back")):
            payload, metadata = self.model(kind, "my-" + kind)
            with patch.object(cosmetics_store, "_bytes", return_value=payload) as fetch:
                saved = cosmetics_store.download(metadata)
                self.assertEqual(cosmetics_store.download(metadata), saved)
                self.assertEqual(fetch.call_count, 1)
            self.assertEqual(packages.cached_thumbnail(saved["id"]), base64.b64decode(metadata["preview_png"]))
            self.assertEqual(saved["slot"], slot)
            self.assertIsNotNone(cosmetics.get(saved["id"]))
            thumbnail = cosmetics.render_thumbnail(saved)
            self.assertIsNotNone(thumbnail.getbbox())
            cfg["active_" + slot + "_item"] = saved["id"]
        cosmetics.sync_to_game(cfg, str(game), strict=True)
        selection = json.loads((game / "config/cubeon-cosmetics.json").read_text())
        models = json.loads((game / "config/cubeon-store.json").read_text())
        self.assertEqual({item["id"] for item in models["items"]}, {selection["back"], selection["shoulder"]})
        for item in models["items"]:
            self.assertTrue((game / "resourcepacks/cubeon-store/assets/cubeon-client/textures/cosmetics" / item["texture"]).is_file())
        options = (game / "options.txt").read_text()
        self.assertIn('file/player-pack.zip', options)
        self.assertIn('fov:0.7', options)
        self.assertEqual(options.count('file/cubeon-store'), 1)
        cosmetics.sync_to_game(cfg, str(game), strict=True)
        self.assertEqual((game / "options.txt").read_text(), options)

    def test_running_instances_switch_preloaded_models_and_defer_later_downloads(self):
        payload, listing = self.model("wing", "first-live-wing")
        first = packages.install(payload, listing)
        second = packages.install(payload, dict(listing, id="second-live-wing"))
        cfg = {"active_back_item": "back_ember_wings", "manage_skin_mod": False}
        games = self.root / "live-one", self.root / "live-two"
        for game in games:
            cosmetics.sync_to_game(cfg, str(game), strict=True, mc_version="1.21.1", preload=True)
            library = json.loads((game / "config/cubeon-store.json").read_bytes())
            self.assertEqual({item["id"] for item in library["items"]}, {first["id"], second["id"]})
        selections = [Path(cosmetics.game_config_path(str(game))) for game in games]
        files = [game / name for game in games for name in ("config/cubeon-store.json", "options.txt")]
        startup = [path.read_bytes() for path in files]
        with patch.object(cosmetics, "save_config"):
            live = tuple(map(str, games))
            for item in (first, second):
                self.assertFalse(cosmetics.set_active(cfg, "back", item["id"], live_game_dirs=live))
                self.assertTrue(all(json.loads(path.read_bytes())["back"] == item["id"] for path in selections))
            late = packages.install(payload, dict(listing, id="later-live-wing"))
            self.assertTrue(cosmetics.set_active(cfg, "back", late["id"], live_game_dirs=live))
            self.assertEqual(cfg["active_back_item"], late["id"])
            self.assertTrue(all(json.loads(path.read_bytes())["back"] == second["id"] for path in selections))
            self.assertEqual([path.read_bytes() for path in files], startup)
            cosmetics.delete_downloaded(cfg, second["id"], live_game_dirs=live)
            self.assertTrue(all(json.loads(path.read_bytes())["back"] is None for path in selections))
            cosmetics.sync_to_game(cfg, str(games[0]), strict=True, mc_version="1.21.1", preload=True)
            self.assertEqual(json.loads(selections[0].read_bytes())["back"], late["id"])

    def test_static_archive_wing_uses_the_native_mirror_rig_on_read(self):
        payload, listing = self.model("wing", "cubeon-pack-butterfly-wings")
        model = packages.read(payload)
        box = dict(model["item"]["boxes"][0], origin=[2, 0, 3], motion="none", mirror=False)
        width = box["size"][0]
        reflected = dict(box, origin=[-2 - width, 0, 3])
        model["item"]["boxes"] = [box, reflected]
        payload = packages.encode(model)
        item = packages.install(payload, dict(listing, sha256=hashlib.sha256(payload).hexdigest()))
        self.assertEqual(len(item["boxes"]), 1)
        self.assertEqual(item["boxes"][0]["motion"], "wing")
        self.assertTrue(item["boxes"][0]["mirror"])
        manifest = json.loads((self.storage / item["id"] / "item.json").read_bytes())
        self.assertEqual(manifest["boxes"], [box, reflected])

    def test_legacy_pet_details_follow_their_parent_without_mutating_the_revision(self):
        root, neck = [-7, -.5, 0], [-7, -2, 0]
        item = dict(id="cubeon-rose-petal-axolotl", slot="shoulder", boxes=[
            dict(origin=[-8, -3, 0], size=[2, 3, 2], motion="hover_body", pivot=root),
            dict(origin=[-9, -4, -2], size=[4, 2, 2], motion="hover_head", pivot=neck),
            dict(origin=[-10, -3, -1], size=[1, .25, .25], motion="float", pivot=[-9, -3, 0]),
        ])
        original = copy.deepcopy(item)
        aligned = packages.normalize_pet_attachment(item)
        self.assertEqual(item, original)
        self.assertEqual([b["motion"] for b in aligned["boxes"]], ["body", "head", "head"])
        self.assertEqual(aligned["boxes"][1]["pivot"], aligned["boxes"][2]["pivot"])
        self.assertIs(packages.normalize_pet_attachment(aligned), aligned)
        other = dict(item, id="someone-elses-axolotl")
        self.assertIs(packages.normalize_pet_attachment(other), other)
        payload, listing = self.model("pet", "cubeon-rose-petal-axolotl")
        saved = packages.install(payload, listing)
        self.assertEqual(saved["pet_rig"], 2)
        self.assertEqual(saved["store_sha256"], listing["sha256"])

    def test_collection_pet_scaling_preserves_the_exact_uv_rectangles(self):
        for source, factor in (("cubeon-jade-cloud-dragon", .25), ("cubeon-lantern-pilot", .5)):
            item = dict(id=source, slot="shoulder", boxes=[
                dict(origin=[-10, -8, -3], size=[4, 3, 2], px=8, uv=[12, 20],
                     motion="hover_body", pivot=[-8, -2, 0]),
                dict(origin=[-10, -10, -3], size=[4, 2, 2], px=8, uv=[12, 64],
                     motion="hover_head", pivot=[-8, -8, -1]),
            ])
            aligned = packages.normalize_pet_attachment(item)
            for before, after in zip(item["boxes"], aligned["boxes"]):
                self.assertEqual(cosmetics.face_rects(before), cosmetics.face_rects(after))
                self.assertEqual(after["size"], [size * factor for size in before["size"]])

    def test_launch_sync_survives_invalid_legacy_options_with_a_downloaded_item(self):
        payload, metadata = self.model("wing")
        wing = packages.install(payload, metadata)
        game = self.root / "game"
        game.mkdir()
        options = game / "options.txt"
        broken_options = 'resourcePacks:["file/player-pack.zip"\nfov:0.7\n'
        options.write_text(broken_options)
        selection = Path(cosmetics.game_config_path(str(game)))
        selection.parent.mkdir()
        selection.write_bytes(b"\xff")
        cfg = dict(last_version="1.21.1", active_back_item=wing["id"],
                   active_shoulder_item="shoulder_ember_fox")
        with self.assertRaises(ValueError):
            cosmetics.sync_to_game(cfg, str(game), strict=True)
        self.assertEqual(selection.read_bytes(), b"\xff")
        with self.assertLogs(cosmetics.__name__, level="WARNING"):
            cosmetics.sync_to_game(cfg, str(game))
        applied = json.loads(selection.read_bytes())
        self.assertEqual(applied["shoulder"], "shoulder_ember_fox")
        self.assertIsNone(applied["back"])
        self.assertEqual(cfg["active_back_item"], wing["id"])
        self.assertEqual(options.read_text(), broken_options)
        self.assertFalse((game / "resourcepacks/cubeon-store").exists())
        self.assertFalse((game / "config/cubeon-store.json").exists())

        options.write_text('resourcePacks:["file/player-pack.zip"]\nfov:0.7\n')
        cosmetics.sync_to_game(cfg, str(game))
        self.assertEqual(json.loads(selection.read_bytes())["back"], wing["id"])
        self.assertIn("file/cubeon-store", options.read_text())

    def test_owner_preview_pitch_changes_only_the_thumbnail(self):
        recipe = self.folder / "auras/butterfly.json"
        metadata = dict(id="test-pitch-aura", name="Butterfly Aura", based_on="aura_butterfly")
        recipe.write_text(json.dumps(metadata))
        default = publisher.prepare_model(recipe, "aura")
        recipe.write_text(json.dumps(dict(metadata, preview_pitch=44)))
        custom = publisher.prepare_model(recipe, "aura")
        self.assertEqual(default[:7], custom[:7])
        self.assertNotEqual(default[7], custom[7])
        recipe.write_text(json.dumps(dict(metadata, preview_pitch=90)))
        with self.assertRaisesRegex(ValueError, "Preview pitch"):
            publisher.prepare_model(recipe, "aura")

    def test_head_gather_survives_an_aura_package(self):
        recipe = self.folder / "auras/math.json"
        recipe.write_text(json.dumps(dict(id="test-math-aura", name="Math Aura", based_on="aura_math")))
        prepared = publisher.prepare_model(recipe, "aura")
        package = packages.read(base64.b64decode(prepared[4]))
        self.assertIs(package["item"]["head_gather"], True)
        self.assertEqual(package["item"]["boxes"], cosmetics.get("aura_math")["boxes"])
        package["item"]["orbital_burst"] = False
        with self.assertRaisesRegex(ValueError, "Head gathering requires an aura"):
            packages.validate(package)

    def test_celestial_models_preserve_smooth_light_outside_the_base_atlas(self):
        from gen_store_collection import generate
        generate(self.folder, celestial_only=True)
        for key, kind, directory in (("seraph-halo", "head", "head"),
                                     ("morningstar-halo", "head", "head"),
                                     ("seraph-wings", "wing", "wings")):
            with self.subTest(key=key):
                values = publisher.prepare_model(self.folder / directory / "collection" / (key + ".json"), kind)
                package = packages.read(base64.b64decode(values[4]))
                item = package["item"]
                self.assertIs(item["soft_glow"], True)
                textures = packages.validate(package)
                with Image.open(io.BytesIO(textures[item["texture"]])) as art:
                    with Image.open(io.BytesIO(textures[item["emissive_texture"]])) as glow:
                        self.assertEqual(art.size, glow.size)
                        outside = ImageChops.subtract(glow.getchannel("A"), art.getchannel("A"))
                        self.assertGreater(sum(n > 0 for n in outside.histogram()[26:255]), 24)
                item.pop("emissive_texture")
                with self.assertRaisesRegex(ValueError, "Soft glow requires an emissive atlas"):
                    packages.validate(package)

    def test_butterfly_aura_reuses_bundled_art_and_roundtrips_to_aura_slot(self):
        recipe = self.folder / 'auras/butterfly.json'
        recipe.write_text(json.dumps(dict(id='test-butterfly-aura', name='Butterfly Aura', based_on='aura_butterfly')))
        values = publisher.prepare_model(recipe, 'aura')
        package = packages.read(base64.b64decode(values[4]))
        original = cosmetics.get('aura_butterfly')
        self.assertEqual(package['item']['boxes'], original['boxes'])
        textures = packages.validate(package)
        self.assertEqual(textures['texture.png'], Path(cosmetics.texture_path(original)).read_bytes())
        self.assertEqual(textures['glow.png'], (Path(cosmetics.texture_path(original)).parent / original['emissive_texture']).read_bytes())
        metadata = dict(id=values[0], name=values[1], description=values[2], mime_type=values[3],
                        byte_size=values[5], sha256=values[6], preview_png=values[7], kind='aura')
        with patch.object(cosmetics_store, '_bytes', return_value=base64.b64decode(values[4])):
            saved = cosmetics_store.download(metadata)
        self.assertEqual(saved['slot'], 'aura')
        self.assertTrue(any(item['id'] == saved['id'] for item in cosmetics.items('aura')))
        self.assertTrue(any(v[-1] == 'aura' for v in publisher.prepare_folder(self.folder) if len(v) == 9))
        game = self.root / 'aura-game'
        game.mkdir()
        cfg = dict(last_version='26.3', active_aura_item=saved['id'])
        cosmetics.sync_to_game(cfg, str(game), strict=True)
        selection = json.loads((game / 'config/cubeon-cosmetics.json').read_text())
        models = json.loads((game / 'config/cubeon-store.json').read_text())['items']
        self.assertEqual(selection['aura'], saved['id'])
        self.assertEqual(models[0]['slot'], 'aura')
        self.assertEqual(models[0]['boxes'], original['boxes'])
        for key in ('texture', 'emissive_texture'):
            self.assertTrue((game / 'resourcepacks/cubeon-store/assets/cubeon-client/textures/cosmetics' / models[0][key]).is_file())

        cfg['manage_skin_mod'] = False
        cfg['active_head_item'] = 'head_horns'
        with patch.object(cosmetics, 'save_config') as save:
            cosmetics.set_active(cfg, 'aura', None, game_dir=str(game), strict=True)
            save.assert_called_once_with(cfg)
        selection = json.loads((game / 'config/cubeon-cosmetics.json').read_text())
        self.assertIsNone(selection['aura'])
        self.assertEqual(selection['head'], 'head_horns')
        self.assertIsNotNone(packages.installed(metadata))

    def test_revisions_preserve_equipped_models_and_bundled_assets(self):
        payload, metadata = self.model()
        original = packages.install(payload, metadata)
        package = packages.read(payload)
        package["item"]["blurb"] = "Updated"
        revised = packages.encode(package)
        second = packages.install(revised, {**metadata, "sha256": hashlib.sha256(revised).hexdigest()})
        self.assertNotEqual(original["id"], second["id"])
        self.assertIsNotNone(cosmetics.get(original["id"]))
        self.assertIsNotNone(cosmetics.get("shoulder_ember_fox"))
        self.assertEqual(len(packages.installed_items()), 2)
        with patch.object(packages, "installed_items", side_effect=AssertionError("scanned every revision")):
            self.assertEqual(packages.installed(metadata)["id"], original["id"])
            self.assertIsNone(packages.installed({**metadata, "sha256": "0" * 64}))
        with patch.object(packages, "normalize_wing_attachment", side_effect=AssertionError("prepared model during ownership check")):
            self.assertTrue(packages.has_installed(metadata))
            self.assertFalse(packages.has_installed({**metadata, "sha256": "0" * 64}))

    def test_delete_download_clears_equipped_slot_and_allows_redownload(self):
        payload, metadata = self.model("wing")
        wing = packages.install(payload, metadata)
        pet_payload, pet_metadata = self.model("pet")
        pet = packages.install(pet_payload, pet_metadata)
        game = self.root / "game"
        game.mkdir()
        (game / "options.txt").write_text('resourcePacks:["file/player-pack.zip"]\nfov:0.7\n')
        cfg = dict(last_version="1.21.11", active_back_item=wing["id"], active_shoulder_item=pet["id"],
                   active_skin="personal.png", active_cape="personal-cape.png")
        with patch.object(cosmetics, "active_game_dir", return_value=str(game)), \
                patch.object(cosmetics, "save_config"), patch.object(cosmetics, "set_active", wraps=cosmetics.set_active):
            cosmetics.sync_to_game(cfg, strict=True)
            with patch.object(packages, "installed_items", side_effect=AssertionError("equip reread every model")):
                cosmetics.sync_to_game(cfg, strict=True)
            cosmetics.delete_downloaded(cfg, wing["id"])
        self.assertIsNone(cfg["active_back_item"])
        self.assertEqual(cfg["active_shoulder_item"], pet["id"])
        self.assertEqual((cfg["active_skin"], cfg["active_cape"]), ("personal.png", "personal-cape.png"))
        self.assertFalse((self.storage / wing["id"]).exists())
        self.assertIsNone(packages.installed(metadata))
        textures = game / "resourcepacks/cubeon-store/assets/cubeon-client/textures/cosmetics"
        self.assertFalse((textures / (wing["id"] + ".png")).exists())
        self.assertTrue((textures / (pet["id"] + ".png")).exists())
        models = json.loads((game / "config/cubeon-store.json").read_text())["items"]
        self.assertEqual([item["id"] for item in models], [pet["id"]])
        self.assertIn("file/player-pack.zip", (game / "options.txt").read_text())
        with self.assertRaises(ValueError):
            cosmetics.delete_downloaded(cfg, "back_ember_wings")
        with self.assertRaises(ValueError):
            packages.remove("../private")
        self.assertEqual(packages.install(payload, metadata)["id"], wing["id"])
        with patch.object(cosmetics, "active_game_dir", return_value=str(game)), patch.object(cosmetics, "save_config"):
            cosmetics.delete_downloaded(cfg, pet["id"])
        self.assertEqual(json.loads((game / "config/cubeon-store.json").read_text())["items"], [])
        self.assertNotIn("file/cubeon-store", (game / "options.txt").read_text())

    def test_legacy_wing_attachment_reuses_giant_hinge_without_rewriting_source(self):
        item = dict(slot="back", wing_flare=True, separate_feathers=True,
                    feathers=[dict(start=[3, .5], end=[20, 18], curl=2, width=2)],
                    boxes=[dict(origin=[3, .5, 4.75], size=[1, 1, .5], pivot=[1, 3, 2.5],
                                motion="wing", mirror=True, feather=0)])
        original = copy.deepcopy(item)
        aligned = packages.normalize_wing_attachment(item)
        self.assertEqual(item, original)
        self.assertEqual(aligned["boxes"][0]["pivot"], [2, 2, 2.25])
        self.assertEqual(aligned["boxes"][0]["origin"], [3, 2, 2.125])
        self.assertEqual(aligned["feathers"][0]["start"], [3, 2])
        self.assertAlmostEqual(aligned["boxes"][0]["origin"][2] + aligned["feathers"][0]["curl"], 6.75)
        self.assertIs(packages.normalize_wing_attachment(aligned), aligned)
        other = copy.deepcopy(item)
        other["boxes"][0]["pivot"] = [4, 5, 6]
        self.assertIs(packages.normalize_wing_attachment(other), other)

    def test_json_only_fabric_profile_uses_parent_jar_and_reenables_pack(self):
        runtime = self.root / "runtime"
        loader = "fabric-loader-0.20.1-1.21.11"
        folder = runtime / "versions" / loader
        folder.mkdir(parents=True)
        (folder / (loader + ".json")).write_text(json.dumps({"inheritsFrom": "1.21.11"}))
        (folder / (loader + ".jar.part")).write_bytes(b"unfinished")
        parent = runtime / "versions/1.21.11"
        parent.mkdir()
        import zipfile
        with zipfile.ZipFile(parent / "1.21.11.jar", "w") as jar:
            # Deliberately differs from the table: actual JAR metadata wins.
            jar.writestr("version.json", json.dumps({"pack_version": {"resource_major": 76}}))
        payload, metadata = self.model("wing")
        saved = packages.install(payload, metadata)
        game = self.root / "game"
        game.mkdir()
        (game / "options.txt").write_text('resourcePacks:["file/player-pack.zip"]\nfov:0.7\n')
        cfg = {"last_version": loader, "active_back_item": saved["id"]}
        self.addCleanup(packformat._format_cache.clear)
        self.addCleanup(packformat._jar_format_cache.clear)
        packformat._format_cache.clear()
        packformat._jar_format_cache.clear()
        with patch.object(packformat, "MINECRAFT_DIR", str(runtime)):
            self.assertEqual(packformat.resource_format_for(loader), 76)
            cosmetics.sync_to_game(cfg, str(game), strict=True)
            meta = json.loads((game / "resourcepacks/cubeon-store/pack.mcmeta").read_text())["pack"]
            self.assertEqual(meta["pack_format"], 76)
            self.assertNotIn("supported_formats", meta)
            self.assertEqual((meta["min_format"], meta["max_format"]), (76, 76))
            self.assertIn('file/player-pack.zip', (game / "options.txt").read_text())
            self.assertEqual((game / "options.txt").read_text().count('file/cubeon-store'), 1)
            # Launch passes its captured target even if the UI selected another version.
            cosmetics.sync_to_game({**cfg, "last_version": "1.20.1"}, str(game), strict=True,
                                    mc_version="1.21.11", version_id=loader)
            self.assertEqual(json.loads((game / "resourcepacks/cubeon-store/pack.mcmeta").read_text())["pack"]["pack_format"], 76)

    def test_format_inheritance_is_bounded_and_retries_missing_parent(self):
        runtime = self.root / "runtime"
        for name, parent in (("a", "b"), ("b", "a"), ("bad", "../private"), ("late", "26w99probe")):
            folder = runtime / "versions" / name
            folder.mkdir(parents=True)
            (folder / (name + ".json")).write_text(json.dumps({"inheritsFrom": parent}))
        self.addCleanup(packformat._format_cache.clear)
        self.addCleanup(packformat._jar_format_cache.clear)
        packformat._format_cache.clear()
        packformat._jar_format_cache.clear()
        with patch.object(packformat, "MINECRAFT_DIR", str(runtime)):
            for name in ("a", "bad", "late"):
                self.assertIsNone(packformat.resource_format_for(name))
            parent = runtime / "versions/26w99probe"
            parent.mkdir()
            import zipfile
            with zipfile.ZipFile(parent / "26w99probe.jar", "w") as jar:
                jar.writestr("version.json", json.dumps({"pack_version": {"resource": 88}}))
            self.assertEqual(packformat.resource_format_for("late"), 88)

    def test_headwear_and_footwear_download_and_sync_independently(self):
        from gen_store_collection import headwear, footwear
        from gen_cosmetics import render_item
        cfg = {"last_version": "1.21.11"}
        for kind, item in (("head", headwear()[0]), ("feet", footwear()[0])):
            image, boxes = render_item(item)
            directory = self.folder / kind
            image.save(directory / 'model.png')
            model = dict(slot=kind, texture='model.png', tex_w=image.width, tex_h=image.height,
                         boxes=boxes, wing_flare=False)
            if kind == 'head':
                image.save(directory / 'glow.png')
                model['emissive_texture'] = 'glow.png'
            path = directory / 'original.json'
            path.write_text(json.dumps(dict(id='my-' + kind, name=item['name'], model=model)))
            values = publisher.prepare_model(path, kind)
            metadata = dict(zip(('id','name','description','mime_type','file','byte_size','sha256','preview_png','kind'), values))
            payload = base64.b64decode(metadata.pop('file'))
            with patch.object(cosmetics_store, '_bytes', return_value=payload):
                saved = cosmetics_store.download(metadata)
            cfg['active_' + kind + '_item'] = saved['id']
            if kind == 'feet':
                self.assertEqual({b['motion'] for b in saved['boxes']}, {'left_leg','right_leg'})
                bad = packages.read(payload)
                bad['item']['boxes'][0]['motion'] = 'none'
                with self.assertRaises(ValueError):
                    packages.encode(bad)
        game = self.root / 'game'
        cosmetics.sync_to_game(cfg, str(game), strict=True)
        external = json.loads((game / 'config/cubeon-store.json').read_text())
        self.assertEqual({model['slot'] for model in external['items']}, {'head','feet'})
        head = next(model for model in external['items'] if model['slot'] == 'head')
        self.assertTrue(head['emissive_texture'].endswith('_glow.png'))
        self.assertTrue((game / 'resourcepacks/cubeon-store/assets/cubeon-client/textures/cosmetics' / head['emissive_texture']).is_file())
        selection = json.loads((game / 'config/cubeon-cosmetics.json').read_text())
        self.assertEqual(selection['head'], cfg['active_head_item'])
        self.assertEqual(selection['feet'], cfg['active_feet_item'])

    def test_bad_models_and_textures_never_install(self):
        payload, metadata = self.model()
        source = packages.read(payload)
        for mutation in (lambda p: p["item"].update(slot="back"),
                         lambda p: p["item"]["boxes"][0].update(origin=[float('nan'), 0, 0]),
                         lambda p: p["item"].update(boxes=p["item"]["boxes"] * 3000),
                         lambda p: p["textures"].update({"../escape.png": "AAAA"}),
                         lambda p: p["item"]["boxes"][0].update(uv=[2048, 2048])):
            changed = copy.deepcopy(source)
            mutation(changed)
            with self.assertRaises(ValueError):
                packages.read(json.dumps(changed).encode())
        self.assertFalse(self.storage.exists())

    @unittest.skipUnless(shutil.which("javac") and shutil.which("java"), "JDK needed")
    def test_real_java_catalog_merges_only_safe_store_entries(self):
        payload, metadata = self.model()
        saved = packages.install(payload, metadata)
        cfg = {"last_version": "1.20.1", "active_shoulder_item": saved["id"]}
        game = self.root / "game"
        packages.sync_game(cfg, game)
        external = game / "config/cubeon-store.json"
        body = json.loads(external.read_text())
        unsafe = copy.deepcopy(body["items"][0])
        unsafe.update(id="shoulder_ember_fox", texture="../../private.png")
        body["items"].append(unsafe)
        external.write_text(json.dumps(body))
        java = self.root / "Check.java"
        java.write_text('''import com.cubeon.client.cosmetics.CosmeticCatalog;
import java.nio.file.Path;
public class Check { public static void main(String[] args) {
  CosmeticCatalog.bindExternal(Path.of(args[0]));
  var catalog = CosmeticCatalog.get();
  if(catalog.get(args[1]) == null) throw new AssertionError("Downloaded model missing");
  if(catalog.get("shoulder_ember_fox").texture.contains("..")) throw new AssertionError("Bundled replacement");
  CosmeticCatalog.bindExternal(Path.of(args[0]+"-missing"));
  if(CosmeticCatalog.get().get("shoulder_ember_fox") == null) throw new AssertionError("Broken external data removed bundled items");
}}''')
        sources = [ROOT / "mod/src/main/java/com/cubeon/client/Json.java",
                   ROOT / "mod/src/main/java/com/cubeon/client/cosmetics/CosmeticCatalog.java", java]
        result = subprocess.run(["javac", "--release", "17", "-d", str(self.root), *map(str, sources)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        classpath = os.pathsep.join([str(self.root), str(ROOT / "mod/src/main/resources")])
        result = subprocess.run(["java", "-cp", classpath, "Check", str(external), saved["id"]], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
