"""Cross-provider discovery and installation, including the 1.21.11 report."""
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

sys.path[:0] = [os.path.dirname(__file__), str(Path(__file__).resolve().parents[1])]
import _sandbox_home
_sandbox_home.isolate()
from cubeon import local_cache, mod_catalogue as catalogue, modpacks, mods, net, thread_safe_ui

MC, LOADER = "1.21.11", "fabric"
PROJECT, FILE = "1511174", "9215662"
FILENAME = "immersive-portals-6.0.7-mc1.21.11-fabric.jar"
PAGE = "https://www.curseforge.com/minecraft/mc-mods/immersive-portal"


def jar(name="immersive_portals", mc=MC):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr(zipfile.ZipInfo("fabric.mod.json", date_time=(2026, 1, 1, 0, 0, 0)), json.dumps(dict(schemaVersion=1, id=name,
            name="Immersive Portals", version="6.0.7", depends={"minecraft": mc})))
    return stream.getvalue()


def project(pid=PROJECT):
    return dict(id=int(pid), classId=6, name="Immersive Portal", slug="immersive-portal",
                allowModDistribution=True, authors=[{"name": "Author"}],
                links={"websiteUrl": PAGE}, logo={"thumbnailUrl": "https://media.forgecdn.net/icon.png"})


def release(pid=PROJECT, fid=FILE, **changes):
    result = dict(id=int(fid), modId=int(pid), fileName=FILENAME, displayName=FILENAME,
                  fileDate="2026-10-16", releaseType=1, isAvailable=True,
                  downloadUrl=f"https://edge.forgecdn.net/files/{fid}/mod.jar",
                  gameVersions=["Fabric", MC], dependencies=[],
                  hashes=[{"algo": 1, "value": hashlib.sha1(jar()).hexdigest()}])
    result.update(changes)
    return result


class CatalogueTests(unittest.TestCase):
    def setUp(self):
        local_cache.invalidate()
        self.projects = {PROJECT: project()}
        self.files = {PROJECT: [release()]}
        self.calls = []
        self.keys = patch.object(modpacks, "curseforge_enabled", return_value=True)
        self.http = patch.object(modpacks, "_cf_request", side_effect=self.request)
        self.keys.start(); self.http.start()
        self.addCleanup(self.keys.stop); self.addCleanup(self.http.stop)

    def request(self, path, params=None, **kwargs):
        self.calls.append((path, dict(params or {})))
        if path == "/mods/search":
            return {"data": list(self.projects.values())}
        pid = path.split("/")[2]
        if path.endswith("/description"):
            return {"data": "<p>See through portals.</p>"}
        if "/files/" in path:
            return {"data": next(f for f in self.files[pid] if str(f["id"]) == path.split("/")[-1])}
        if path.endswith("/files"):
            files = self.files[pid]
            start, size = params["index"], params["pageSize"]
            return {"data": files[start:start + size], "pagination": {"totalCount": len(files)}}
        return {"data": self.projects[pid]}

    def test_reported_search_and_exact_release(self):
        with patch.object(mods.net, "get_json", return_value={"hits": []}):
            self.assertEqual(mods.search_mods("immersive portals", MC, LOADER), [])
        hits = mods.search_mods("immersive portals", MC, LOADER, source="curseforge", limit=24)
        self.assertEqual(hits[0]["project_id"], PROJECT)
        self.assertEqual(hits[0]["compatibility_target"], [MC, LOADER])
        params = self.calls[0][1]
        self.assertEqual((params["classId"], params["gameVersion"], params["modLoaderType"]), (6, MC, 4))
        self.assertEqual(params["searchFilter"], "immersive portals")
        file = mods.get_mod_download("curseforge:" + PROJECT, MC, LOADER)
        self.assertEqual((file["id"], file["filename"]), (FILE, FILENAME))
        self.assertIn("sha1", file["hashes"])
        self.assertEqual(mods.get_mod_details("curseforge:" + PROJECT)["body"], "<p>See through portals.</p>")

    def test_legacy_artwork_resolves_modrinth_id_slug_and_exact_file_hash(self):
        icon = "https://cdn.modrinth.com/example.png"
        project_id, slug = "ArtID123", "an-art-project"
        with patch.object(net, "get_json", return_value=[dict(id=project_id, slug=slug, icon_url=icon)]) as fetch:
            self.assertEqual(mods.get_mod_icons([project_id]), {project_id: icon})
            self.assertEqual(mods.get_mod_icons([slug]), {slug: icon})
            fetch.assert_called_once()
            self.assertEqual(json.loads(fetch.call_args.kwargs['params']['ids']), [project_id])
        directory = Path(mods.resolve_profile_dir(MC, LOADER))
        directory.mkdir(parents=True, exist_ok=True)
        file = directory / "renamed-local.jar.disabled"
        file.write_bytes(jar())
        [item] = [item for item in mods.list_mods(MC, LOADER, include_artwork=True) if item["filename"] == file.name]
        self.assertIsNone(item["source"])
        digest = hashlib.sha1(file.read_bytes()).hexdigest()
        with patch.object(net, "_session") as session:
            response = session.return_value.post.return_value.__enter__.return_value
            response.json.return_value = {digest: {"project_id": project_id}}
            for _ in range(2):
                self.assertEqual(mods.find_mod_icon_projects([item["icon_file"]]),
                                 {item["icon_file"]: f"modrinth:{project_id}"})
            session.return_value.post.assert_called_once()
            self.assertEqual(session.return_value.post.call_args.kwargs["json"],
                             {"algorithm": "sha1", "hashes": [digest]})

    def test_curseforge_artwork_fallback_checks_sha1_and_caches_match(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "legacy.jar"
            data = b"Cubeon\t icon\n\r bytes"
            path.write_bytes(data)
            digest = hashlib.sha1(data).hexdigest()
            fingerprint = 4034781423
            self.assertEqual(catalogue._file_fingerprint(path), fingerprint)
            file = (str(path), (1, 2, len(data), 4, 5))
            matches = [
                {"file": {"fileFingerprint": fingerprint, "modId": 100,
                          "hashes": [{"algo": 1, "value": "0" * 40}]}},
                {"file": {"fileFingerprint": fingerprint, "modId": int(PROJECT),
                          "hashes": [{"algo": 1, "value": digest}]}},
            ]
            with (
                patch.object(net, "_session") as session,
                patch.object(modpacks, "_cf_request", return_value={"data": {"exactMatches": matches}}) as cf,
            ):
                session.return_value.post.return_value.__enter__.return_value.json.return_value = {}
                for _ in range(2):
                    self.assertEqual(mods.find_mod_icon_projects([file]), {file: f"curseforge:{PROJECT}"})
                cf.assert_called_once_with("/fingerprints/432", body={"fingerprints": [fingerprint]}, timeout=(3, 7))

    def test_plugins_use_bukkit_class_and_preserve_file_hash_and_source(self):
        from cubeon import server
        self.projects[PROJECT]['classId'] = 5
        self.files[PROJECT] = [release(gameVersions=[MC])]
        hits = server.search_plugins('plugin', MC, source='curseforge')
        self.assertEqual(hits[0]['project_type'], 'plugin')
        self.assertEqual(self.calls[0][1]['classId'], 5)
        self.assertNotIn('modLoaderType', self.calls[0][1])
        chosen = server.get_plugin_download('curseforge:' + PROJECT, MC)
        self.assertEqual(chosen['file_id'], FILE)
        self.assertEqual(chosen['loaders'], ['bukkit'])
        def transfer(path, url, **kwargs):
            self.assertEqual(kwargs['expected_hash'], ('sha1', hashlib.sha1(jar()).hexdigest()))
            self.assertTrue(kwargs['url_validator'](url))
            Path(path).write_bytes(jar())
        with patch.object(net, 'download_to', side_effect=transfer):
            server.download_plugin(MC, chosen['url'], chosen['filename'], slug='plugin',
                source='curseforge', project_id=PROJECT, file_id=FILE, hashes=chosen['hashes'])
        installed = server.list_plugins(MC)[0]
        self.assertEqual((installed['source'], installed['project_id'], installed['file_id']), ('curseforge', PROJECT, FILE))
        url = 'https://www.curseforge.com/minecraft/bukkit-plugins/plugin/files/' + FILE
        self.assertEqual(catalogue.reference(url, kind='plugin')['file_id'], FILE)
        self.assertIsNone(catalogue.reference(url))

    def test_popular_plugins_request_a_full_filtered_catalogue(self):
        from cubeon import server
        with patch.object(net, 'get_json', return_value={'hits': [
                dict(project_id=str(i), title=f'Plugin {i}', author='Author') for i in range(60)]}) as request:
            hits = server.get_recommended_plugins(MC, force=True)
        self.assertEqual(len(hits), 60)
        params = request.call_args.kwargs['params']
        self.assertEqual((params['query'], params['limit'], params['index']), ('', '100', 'downloads'))
        self.assertIn(['versions:' + MC], json.loads(params['facets']))

    def test_categories_loaders_and_broad_search(self):
        for loader, number in catalogue.LOADERS.items():
            catalogue.search("word", MC, loader, ["optimization"], offset=24)
            params = self.calls[-1][1]
            self.assertEqual(params["modLoaderType"], number)
            self.assertEqual(json.loads(params["categoryIds"]), [6814])
            self.assertEqual(params["index"], 24)
        catalogue.search("word")
        self.assertNotIn("gameVersion", self.calls[-1][1])
        self.assertNotIn("modLoaderType", self.calls[-1][1])

    def test_links_and_sources_do_not_collide(self):
        for suffix in ("", "/files/" + FILE):
            hit = mods.search_mods(PAGE + suffix, MC, LOADER)[0]
            self.assertEqual(hit["source"], "curseforge")
            self.assertEqual(hit.get("file_id"), FILE if suffix else None)
        mr = dict(project_id=PROJECT, title="Same", source="modrinth")
        cf = dict(project_id=PROJECT, title="Same", source="curseforge")
        self.assertEqual(catalogue.interleave([mr, mr], [cf]), [mr, cf])
        self.assertIsNone(catalogue.reference("https://evil.test/minecraft/mc-mods/foo"))

    def test_wrong_version_loader_and_malformed_project_are_rejected(self):
        for tags in (["Fabric", "1.21.1"], ["NeoForge", MC]):
            self.files[PROJECT] = [release(gameVersions=tags)]
            self.assertIsNone(catalogue.download(PROJECT, MC, LOADER, force=True))
        self.files[PROJECT] = [release(pid="123")]
        with self.assertRaisesRegex(ValueError, "another project"):
            catalogue.versions(PROJECT, MC, LOADER, force=True)

    def test_restricted_download_keeps_release_and_external_page(self):
        self.projects[PROJECT]["allowModDistribution"] = False
        versions = catalogue.versions(PROJECT, MC, LOADER)
        self.assertTrue(versions[0]["compatible"])
        self.assertIsNone(versions[0]["url"])
        with self.assertRaises(catalogue.ExternalDownloadRequired) as raised:
            catalogue.download(PROJECT, MC, LOADER)
        self.assertEqual(raised.exception.url, PAGE + "/files/" + FILE)

    def test_release_pagination_and_retry_empty_cache(self):
        self.files[PROJECT] = [release(fid=str(100 + i)) for i in range(51)]
        first = catalogue.versions(PROJECT, MC, LOADER)
        second = catalogue.versions(PROJECT, MC, LOADER, offset=first.next_offset)
        self.assertEqual((len(first), len(second), second.next_offset), (50, 1, None))
        self.files[PROJECT] = []
        self.assertEqual(catalogue.versions(PROJECT, MC, LOADER, force=True), [])
        self.files[PROJECT] = [release()]
        self.assertEqual(catalogue.versions(PROJECT, MC, LOADER), [])
        self.assertEqual(len(catalogue.versions(PROJECT, MC, LOADER, force=True)), 1)

    def test_negative_cache_expires_and_failure_is_not_no_build(self):
        self.files[PROJECT] = []
        with patch.object(local_cache.time, "time", return_value=100):
            self.assertEqual(catalogue.versions(PROJECT, MC, LOADER), [])
        self.files[PROJECT] = [release()]
        with patch.object(local_cache.time, "time", return_value=161):
            self.assertEqual(len(catalogue.versions(PROJECT, MC, LOADER)), 1)
        self.files[PROJECT] = []
        catalogue.versions(PROJECT, MC, LOADER, force=True)
        with patch.object(modpacks, "_cf_request", side_effect=OSError("offline")):
            with self.assertRaisesRegex(OSError, "offline"):
                catalogue.versions(PROJECT, MC, LOADER, force=True)

    def test_missing_credentials_and_cancel(self):
        with patch.object(modpacks, "curseforge_enabled", return_value=False):
            with self.assertRaisesRegex(ValueError, "API key"):
                catalogue.search("portals", MC, LOADER)
        event = threading.Event(); event.set()
        with self.assertRaises(net.DownloadCancelled):
            catalogue.download(PROJECT, MC, LOADER, cancel_event=event)
        self.assertEqual(self.calls, [])

    def test_dependency_cycles_optional_edges_and_missing_build(self):
        self.projects["42"] = project("42")
        self.files["42"] = [release("42", "4242", dependencies=[{"modId": int(PROJECT), "relationType": 3}])]
        self.files[PROJECT][0]["dependencies"] = [{"modId": 42, "relationType": 3}, {"modId": 999, "relationType": 2}]
        root = catalogue.download(PROJECT, MC, LOADER)
        self.assertEqual([d["project_id"] for d in catalogue.required_dependencies(root, MC, LOADER)], ["42"])
        local_cache.invalidate("cf_mod_versions")
        self.files["42"] = []
        with self.assertRaisesRegex(ValueError, "no matching build"):
            catalogue.required_dependencies(root, MC, LOADER)

    def test_install_source_metadata_real_jar_graph_and_hash_validation(self):
        def transfer(path, url, **kwargs):
            payload = jar()
            self.assertEqual(kwargs["expected_hash"], ("sha1", hashlib.sha1(payload).hexdigest()))
            Path(path).write_bytes(payload)
        with patch.object(mods.net, "download_to", side_effect=transfer):
            result = mods.install_mod_with_dependencies("unused", FILENAME, MC, LOADER,
                project_id=PROJECT, source="curseforge", file_id=FILE)
        self.assertEqual(result["installed"], [FILENAME])
        self.assertEqual(result["failed"], [])
        installed = next(m for m in mods.list_mods(MC, LOADER) if m["filename"] == FILENAME)
        self.assertEqual((installed["source"], installed["project_id"], installed["file_id"]), ("curseforge", PROJECT, FILE))
        self.assertEqual(mods._mod_ref(installed), "curseforge:" + PROJECT)
        self.assertIn("curseforge:" + PROJECT, mods.installed_project_ids(MC, LOADER))
        self.assertNotIn(PROJECT, mods.installed_project_ids(MC, LOADER))
        directory = mods.resolve_profile_dir(MC, LOADER)
        mods._write_meta(directory, FILENAME, None, icon_url="new-icon")
        self.assertEqual(mods._read_meta(directory, FILENAME)["source"], "curseforge")

    def test_jar_metadata_rejects_mislabeled_download_before_publication(self):
        name = "wrong-version.jar"
        payload = jar("wrong", "1.21.1")
        with patch.object(mods.net, "download_to", side_effect=lambda path, *a, **k: Path(path).write_bytes(payload)):
            with self.assertRaisesRegex(ValueError, "does not support"):
                mods.download_mod("https://edge.forgecdn.net/wrong.jar", name, mc_version=MC,
                    loader=LOADER, project_id="99", source="curseforge",
                    hashes={"sha1": hashlib.sha1(payload).hexdigest()})
        self.assertFalse(Path(mods.resolve_profile_dir(MC, LOADER), name).exists())

    def test_hash_failure_does_not_publish_and_updates_keep_previous_bytes(self):
        name = "verified-update.jar"
        payload = jar("verified_update")
        with patch.object(mods.net, "download_to", side_effect=lambda path, *a, **k: Path(path).write_bytes(payload)):
            with self.assertRaisesRegex(ValueError, "published content hash"):
                mods.download_mod("https://edge.forgecdn.net/update.jar", name, mc_version=MC,
                    loader=LOADER, project_id=PROJECT, slug="immersive-portal", source="curseforge",
                    hashes={"sha1": "0" * 40})
        directory = mods.get_profile_dir(MC, LOADER)
        self.assertFalse(Path(directory, name).exists())
        Path(directory, name).write_bytes(payload)
        mods._write_meta(directory, name, "immersive-portal", project_id=PROJECT, source="curseforge", file_id="old")
        updated = payload + b"revision"
        with patch.object(mods.net, "download_to", side_effect=lambda path, *a, **k: Path(path).write_bytes(updated)):
            mods.download_mod("https://edge.forgecdn.net/update.jar", name, mc_version=MC,
                loader=LOADER, project_id=PROJECT, slug="immersive-portal", source="curseforge", file_id="new",
                hashes={"sha1": hashlib.sha1(updated).hexdigest()})
        backup = Path(directory, "previous-old-" + name + ".disabled")
        self.assertEqual(backup.read_bytes(), payload)
        self.assertEqual(Path(directory, name).read_bytes(), updated)
        self.assertEqual(mods._read_meta(directory, backup.name)["file_id"], "old")

    def test_legacy_metadata_and_cross_source_same_slug(self):
        directory = mods.get_profile_dir(MC, LOADER)
        for name, source in (("same-1.jar", "modrinth"), ("same-2.jar", "curseforge")):
            Path(directory, name).write_bytes(jar("same"))
            mods._write_meta(directory, name, "same", project_id="22", source=source)
        self.assertEqual(mods.find_other_copies(directory, "same-2.jar", "same", "22"), [])
        Path(directory, "legacy.jar").write_bytes(jar("legacy"))
        mods._write_meta(directory, "legacy.jar", "legacy", project_id="legacy-id")
        item = next(m for m in mods.list_mods(MC, LOADER) if m["filename"] == "legacy.jar")
        self.assertEqual(item["source"], "modrinth")


class QueuedThread:
    jobs = []
    def __init__(self, target, **kwargs):
        self.target = target
    def start(self):
        self.jobs.append(self.target)


class CatalogueUITests(unittest.TestCase):
    def setUp(self):
        import flet as ft
        from _fuzz_common import FakePage
        from cubeon.theme import THEME, section_label
        from test_content_install_feedback import functions, env, ImmediateExecutor
        from ui import mods_tab
        self.ui, self.env = mods_tab, env
        self.patches = [patch.object(mods_tab.threading, "Thread", QueuedThread),
                        patch.object(mods_tab, "ThreadPoolExecutor", ImmediateExecutor),
                        patch.object(thread_safe_ui, "refresh"),
                        patch.object(mods_tab.core, "list_mods", return_value=[]),
                        patch.object(mods_tab, "check_content", return_value={"unfixed": []})]
        for patched in self.patches:
            patched.start(); self.addCleanup(patched.stop)
        self.state = dict(selected_mc_version=MC, mod_loader=LOADER)
        self.tab, refresh, load, profile = mods_tab.build_mods_tab(FakePage(), {}, self.state,
            ft.Dropdown(value=MC), section_label=section_label, **THEME)
        self.view = load.__self__
        self.fns = functions(refresh, load, profile)
        self.search = env(self.fns["run_mod_search"])["mod_search_field"]
        self.search.value = "immersive portals"
        QueuedThread.jobs.clear()

    def finish_search(self, response):
        def search(*args, **kwargs):
            if isinstance(response, Exception):
                raise response
            return copy.deepcopy(response)
        with patch.object(self.ui.core, "search_mods", side_effect=search):
            self.view.run_mod_search()
            self.assertEqual(len(QueuedThread.jobs), 1)
            while QueuedThread.jobs:
                QueuedThread.jobs.pop(0)()
        return self.view.browse_state

    def test_provider_tabs_isolate_results_and_late_completions(self):
        view = self.view

        def search(*args, **kwargs):
            return [dict(project_id=PROJECT, title="Immersive Portals")]

        with patch.object(self.ui.core, "search_mods", side_effect=search) as query:
            view.run_mod_search()
            modrinth = QueuedThread.jobs.pop(0)
            view.provider_buttons["curseforge"].on_click(None)
            self.assertEqual(self.search.value, "immersive portals")
            curseforge = QueuedThread.jobs.pop(0)
            curseforge()
            modrinth()
            while QueuedThread.jobs:
                QueuedThread.jobs.pop(0)()
            self.assertEqual([h["source"] for h in view.browse_state["results"]], ["curseforge"])
            self.assertFalse(view.browse_state["provider_pending"])
            view.provider_buttons["modrinth"].on_click(None)
            self.assertEqual([h["source"] for h in view.browse_state["results"]], ["modrinth"])
            self.assertEqual([call.kwargs.get("source", "modrinth") for call in query.call_args_list],
                             ["curseforge", "modrinth"])

    def test_link_opens_its_provider_tab(self):
        self.search.value = "https://www.curseforge.com/minecraft/mc-mods/immersive-portals"
        state = self.finish_search([dict(project_id=PROJECT, title="Immersive Portals")])
        self.assertEqual(self.view.browse_source, "curseforge")
        self.assertEqual([h["source"] for h in state["results"]], ["curseforge"])

    def test_popular_mods_scroll_past_old_cap_without_remounting_cards(self):
        self.search.value = ""
        view = self.view
        limit = view.BROWSE_PAGE_SIZE
        near_end = SimpleNamespace(pixels=900, max_scroll_extent=1000)
        far_from_end = SimpleNamespace(pixels=200, max_scroll_extent=1000)
        def recommend(*args, offset, source="modrinth", **kwargs):
            count = 1 if source == "modrinth" and offset == 6 * limit else (
                1 if source == "curseforge" and offset == 5 * limit else limit)
            return [dict(project_id=str(n), title=f"Project {n}") for n in range(offset, offset + count)]

        def drain():
            while QueuedThread.jobs:
                QueuedThread.jobs.pop(0)()

        with patch.object(self.ui.core, "get_recommended_mods", side_effect=recommend) as recommend_call, \
             patch.object(self.ui.scrolling, "to_top") as to_top:
            view.run_mod_search()
            drain()
            original = tuple(view.browse_results_view.controls)
            view._browse_scrolled(far_from_end)
            self.assertFalse(QueuedThread.jobs)
            self.assertFalse(view.browse_pager_next.visible)
            self.assertTrue(view.browse_load_more.visible)
            for page in range(1, 7):
                before = tuple(view.browse_results_view.controls)
                view._browse_scrolled(near_end)
                worker_count = len(QueuedThread.jobs)
                self.assertGreater(worker_count, 0)
                view._browse_scrolled(near_end)
                self.assertEqual(len(QueuedThread.jobs), worker_count)
                self.assertEqual(tuple(view.browse_results_view.controls), before)
                drain()
                self.assertEqual(view.browse_state["page"], page)
                self.assertEqual(tuple(view.browse_results_view.controls[:len(before)]), before)
            self.assertEqual(tuple(view.browse_results_view.controls[:len(original)]), original)
            self.assertEqual(len(view.browse_state["results"]), 6 * limit + 1)
            self.assertFalse(view.browse_load_more.visible)
            view._browse_scrolled(near_end)
            self.assertFalse(QueuedThread.jobs)
            self.assertEqual([call.kwargs["offset"] for call in recommend_call.call_args_list],
                             [p * limit for p in range(7)])
            self.assertFalse(any(call.kwargs.get("source") == "curseforge"
                                 for call in recommend_call.call_args_list))
            to_top.assert_called_once()

    def test_popular_mods_retry_tail_preserves_results_and_offsets(self):
        self.search.value = ""
        view = self.view
        limit = view.BROWSE_PAGE_SIZE
        def recommend(*args, offset, source="modrinth", force=False, **kwargs):
            if not offset:
                return [dict(project_id=str(n), title=f"Project {n}") for n in range(limit)]
            if source == "modrinth" and not force:
                raise OSError("offline")
            return [dict(project_id="0", title="Duplicate"), dict(project_id="tail", title="New project")]

        def drain():
            while QueuedThread.jobs:
                QueuedThread.jobs.pop(0)()

        with patch.object(self.ui.core, "get_recommended_mods", side_effect=recommend) as recommend_call:
            view.run_mod_search()
            drain()
            original = tuple(view.browse_results_view.controls)
            view._load_more_browse()
            drain()
            self.assertTrue(view.browse_state["provider_errors"])
            self.assertFalse(view.browse_retry.disabled)
            self.assertFalse(view.browse_load_more.visible)
            self.assertEqual(len(view.browse_state["results"]), limit)
            view._retry_search()
            drain()
            self.assertEqual(tuple(view.browse_results_view.controls[:len(original)]), original)
            self.assertEqual(len(view.browse_state["results"]), limit + 1)
            self.assertTrue(view.browse_retry.disabled)
            self.assertFalse(view.browse_load_more.visible)
            forced = [call for call in recommend_call.call_args_list if call.kwargs.get("force")]
            self.assertEqual(len(forced), 1)
            self.assertEqual(forced[0].kwargs["offset"], limit)
            self.assertNotEqual(forced[0].kwargs.get("source"), "curseforge")

    def test_provider_failure_only_affects_its_tab(self):
        self.view.browse_source = "curseforge"
        state = self.finish_search(OSError("CF offline"))
        self.assertEqual(set(state["provider_errors"]), {"curseforge"})
        self.assertFalse(self.view.browse_retry.disabled)
        self.view.browse_source = "modrinth"
        state = self.finish_search([dict(project_id="a", title="A")])
        self.assertEqual([hit["source"] for hit in state["results"]], ["modrinth"])
        self.assertFalse(state["provider_errors"])

    def test_stale_instance_response_cannot_paint(self):
        with patch.object(self.ui.core, "search_mods", return_value=[dict(project_id="old", title="Old")]):
            self.fns["run_mod_search"]()
            jobs, QueuedThread.jobs = QueuedThread.jobs[:], []
            self.state["selected_mc_version"] = "1.20.1"
            for job in jobs:
                job()
        self.assertNotEqual(self.env(self.fns["_render_browse_page"])["browse_state"]["results"], [dict(project_id="old", title="Old")])

    def test_retry_forces_active_provider_and_negative_session_expires(self):
        self.finish_search([])
        with patch.object(self.ui.core, "search_mods", return_value=[]) as search:
            self.fns["_retry_search"]()
            while QueuedThread.jobs:
                QueuedThread.jobs.pop(0)()
            self.assertEqual(search.call_count, 1)
            self.assertTrue(all(call.kwargs.get("force") for call in search.call_args_list))
            state = self.env(self.fns["_render_browse_page"])["browse_state"]
            state["fetched_at"] -= 61
            self.fns["run_mod_search"]()
            self.assertEqual(len(QueuedThread.jobs), 1)

    def test_curseforge_row_detail_and_version_actions_share_source_claim(self):
        hit = dict(source="curseforge", project_id=PROJECT, title="Immersive Portal", slug="immersive-portal")
        row = self.fns["build_browse_row"](hit)
        action = row.content.controls[-1]
        action.on_click(None)
        install_job = QueuedThread.jobs.pop()
        with patch.object(self.ui.core, "get_mod_details", return_value=hit) as details, \
             patch.object(self.ui.core, "get_mod_versions", return_value=[dict(id=FILE, file_id=FILE,
                filename=FILENAME, url="https://edge.forgecdn.net/mod.jar", compatible=True)]):
            row.on_click(None)
            QueuedThread.jobs.pop()()
            self.assertEqual(details.call_args.args[0], "curseforge:" + PROJECT)
        buttons = [control for control in __import__("_fuzz_common").walk(self.tab)
                   if hasattr(control, "_cubeon_install_paint")]
        self.assertTrue(any(control is not action and not control.disabled for control in buttons))
        versions = next(control for control in buttons if control is not action)
        versions.on_click(None)
        with patch.object(self.ui.core, "get_mod_download") as lookup:
            install_job()
            lookup.assert_not_called()


if __name__ == "__main__":
    unittest.main()
