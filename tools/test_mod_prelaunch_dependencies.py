#!/usr/bin/env python3
"""Real jar fixtures for missing Cloth Config and the automatic Play repair gate."""
import ast
import hashlib
import io
import json
import logging
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path[:0] = [str(Path(__file__).resolve().parent),
                str(Path(__file__).resolve().parents[1])]
import _sandbox_home
_sandbox_home.isolate()
from cubeon import account_switcher, mod_dependencies as deps, mods, net, perf_mods


def jar(identity, version, depends=None, nested=None, breaks=None, conflicts=None):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("fabric.mod.json", json.dumps({
            "schemaVersion": 1, "id": identity, "version": version,
            "name": identity, "depends": depends or {}, "breaks": breaks or {},
            **({"conflicts": conflicts} if conflicts is not None else {})}))
        for key, child in (nested or {}).items():
            archive.writestr(f"META-INF/jars/{key}.jar", child)
    return buffer.getvalue()


def launch_gate(fixture, loader="fabric"):
    # Execute the actual guarded staging/spawn block with no Java process.
    source = Path(__file__).resolve().parents[1].joinpath("cubeon/launch.py").read_text(encoding="utf-8")
    gate = next(node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.With)
                and any(isinstance(item.context_expr, ast.Name)
                        and item.context_expr.id == "_spawn_lock" for item in node.items)
                and any(isinstance(child, ast.Name) and child.id == 'run_dependency_doctor'
                        for child in ast.walk(node)))
    module = ast.Module(body=[gate], type_ignores=[])
    from threading import Lock
    from types import SimpleNamespace
    from cubeon.launch import _check_game_available, _game_spawn_command
    events = []
    def spawn(*args, **kwargs):
        events.append("spawn")
        return SimpleNamespace(pid=123)
    scope = dict(_spawn_lock=Lock(), mc_version=fixture.mc, loader=loader, version_id=fixture.instance,
                 status_cb=None, command=["fixture-java"], game_dir=str(fixture.profile), log_fh=None, log_path="unused",
                 configured_java="configured-java", java_major_version=lambda executable:21,
                 install_account_switcher=False,
                 logging=logging,
                 popen_kwargs={}, session_id="test", username="test", stage_java=True, _active_logs=set(),
                 _prune_game_logs=lambda: None, subprocess=SimpleNamespace(Popen=spawn, DEVNULL=-1, STDOUT=-2),
                 _check_game_available=_check_game_available, _game_spawn_command=_game_spawn_command,
                 watchdog=SimpleNamespace(register=lambda *a, **kw:None, stale_session=lambda:None),
                 sync_mods_to_game=lambda *a:events.append("sync"), __name__="cubeon.launch", __package__="cubeon")
    return module, scope, events


class FirstInstallCompatibilityTests(unittest.TestCase):
    """A brand-new profile holds only Cubeon's own jar, and that must be clean.

    The launch gate raises when the dependency doctor reports anything unfixed,
    so if the bundled jar reading as broken (or as needing something the launcher
    does not install) every first launch of a modded profile would stop at a
    "review mod compatibility" screen the player never caused. Offline, because a
    fresh install may well be offline.
    """

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name) / "profiles"
        self.folder.mkdir()
        self.context = patch.object(mods, "PROFILES_DIR", str(self.folder))
        self.context.start()
        self.addCleanup(self.context.stop)

    def test_bundled_client_jar_is_clean_for_every_loader_it_ships_for(self):
        from cubeon import cubeonfriends
        for mc, loader in (("1.21.1", "fabric"), ("1.21.1", "quilt"), ("1.8.9", "forge")):
            with self.subTest(loader=loader):
                bundled = cubeonfriends.find_jar(mc, loader=loader)
                self.assertTrue(bundled, f"no bundled jar for {loader}")
                profile = Path(mods.get_profile_dir(mc, loader))
                shutil.rmtree(profile, ignore_errors=True)
                profile.mkdir(parents=True)
                shutil.copy(bundled, profile)
                report = deps.run_dependency_doctor(mc, loader, check_online=False,
                                                    auto_fix=False)
                self.assertEqual(report["unfixed"], [], report)
                self.assertEqual(report["checked"], 1, report)


class DependencyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name) / "profiles"
        self.folder.mkdir()
        self.context = patch.object(mods, "PROFILES_DIR", str(self.folder))
        self.context.start()
        self.addCleanup(self.context.stop)
        self.mc = "1.21.11"
        self.instance = "isolated-test"
        self.sidecars = patch.object(mods, "read_instance_meta", side_effect=lambda vid:
                                    {"profile": vid} if vid else None)
        self.sidecars.start()
        self.addCleanup(self.sidecars.stop)
        self.profile = Path(mods.get_profile_dir(self.mc, "fabric", self.instance))
        self.profile.joinpath("moreculling-1.6.2.jar").write_bytes(jar(
            "moreculling", "1.6.2", {"cloth-config": ">=16.0.0", "minecraft": ">=1.21", "java": ">=21"}))
        self.downloads, self.lookups, self.remote = [], [], {}

    def remote_jar(self, identity, version="16.0.141", **kw):
        blob = jar(identity, version, **kw)
        candidate = {"filename": f"{identity}-{version}.jar",
                     "url": f"https://cdn.modrinth.com/data/{identity}/{version}.jar",
                     "version_number": version,
                     "hashes": {"sha512": hashlib.sha512(blob).hexdigest()}}
        self.remote[identity] = candidate, blob
        return candidate

    def lookup(self, identity, **kwargs):
        self.lookups.append((identity, kwargs))
        return self.remote.get(identity, (None, None))[0]

    def download(self, path, url, **kwargs):
        self.downloads.append(kwargs)
        blob = next(blob for candidate, blob in self.remote.values() if candidate["url"] == url)
        self.assertEqual(kwargs["attempts"], 1)
        self.assertEqual(kwargs["expected_hash"], ("sha512", hashlib.sha512(blob).hexdigest()))
        Path(path).write_bytes(blob)
        return len(blob)

    def run_doctor(self, **kwargs):
        with patch.object(mods, "get_mod_download", side_effect=self.lookup), \
                patch.object(mods, "get_mod_versions", return_value=[]), \
                patch.object(net, "download_to", side_effect=self.download):
            return deps.run_dependency_doctor(self.mc, "fabric", version_id=self.instance, **kwargs)

    def test_reported_failure_repairs_existing_isolated_profile_and_is_idempotent(self):
        candidate = self.remote_jar("cloth-config")
        sibling = Path(mods.get_profile_dir(self.mc, "fabric", "other-instance"))
        sibling.joinpath("cloth-old.jar").write_bytes(jar("cloth-config", "1.0"))
        original = sibling.joinpath("cloth-old.jar").read_bytes()
        report = self.run_doctor()
        self.assertEqual(report["unfixed"], [])
        self.assertEqual(report["fixed"][0]["dependency"], "cloth-config")
        actual = mods.read_mod_metadata(str(self.profile / candidate["filename"]), "fabric")
        self.assertTrue(mods.version_satisfies(actual["version"], ">=16.0.0"))
        self.assertEqual(sibling.joinpath("cloth-old.jar").read_bytes(), original)
        self.assertEqual(len(self.lookups), 1)
        self.assertEqual(self.lookups[0][1]["timeout"], (3, 10))
        self.assertEqual(self.lookups[0][1]["version_predicates"], [">=16.0.0"])
        self.lookups.clear()
        self.assertEqual(self.run_doctor()["fixed"], [])
        self.assertEqual(self.lookups, [])

    def test_ingenium_short_version_satisfies_oldcannons_without_network(self):
        self.profile.joinpath('cloth.jar').write_bytes(jar('cloth-config', '16.0.141'))
        self.profile.joinpath('oldcannons.jar').write_bytes(jar('oldcannons', '1.0.5', {'ingeniumapi': '>=1.1.0'}))
        self.profile.joinpath('ingenium.jar').write_bytes(jar('ingeniumapi', '1.1'))
        report = self.run_doctor()
        self.assertEqual(report['unfixed'], [])
        self.assertEqual(self.lookups, [])
        self.assertEqual(self.downloads, [])

    def test_semantic_zero_padding_and_prerelease_ordering(self):
        for version in ('1.1', '1.1.0', '1.1.0.0', '1.1+fabric'):
            self.assertTrue(mods.version_satisfies(version, '>=1.1.0'))
            self.assertEqual(mods._cmp_versions(version, '1.1.0'), 0)
        self.assertFalse(mods.version_satisfies('1.1-rc.1', '>=1.1.0'))
        self.assertFalse(mods.version_satisfies('1.0.9', '>=1.1.0'))
        self.assertTrue(mods.version_satisfies('1.2', '>= 1.1.0 < 2.0'))
        self.assertLess(mods._cmp_versions('1.1-rc.2', '1.1-rc.10'), 0)
        self.assertLess(mods._cmp_versions('1.1-1', '1.1-alpha'), 0)

    def test_bundled_yumi_prerelease_is_clean_without_network(self):
        self.profile.joinpath('cloth.jar').write_bytes(jar('cloth-config', '16.0.141'))
        version = '1.0.0-beta.1+1.21.11'
        self.profile.joinpath('lamb.jar').write_bytes(jar(
            'lambdynlights', '4.9.1', {'yumi_mc_core': '^' + version},
            nested={'yumi': jar('yumi_mc_core', version)}))
        report = self.run_doctor()
        self.assertEqual(report['unfixed'], [])
        self.assertEqual(self.lookups, [])
        for predicate in ('^' + version, '~' + version):
            self.assertTrue(mods.version_satisfies(version, predicate))
            self.assertFalse(mods.version_satisfies('1.0.0-beta.0', predicate))
            self.assertTrue(mods.version_satisfies('1.0.0', predicate))
            self.assertFalse(mods.version_satisfies('2.0.0', predicate))
            self.assertFalse(mods.version_satisfies('2.0.0-alpha.1', predicate))
        self.assertTrue(mods.version_satisfies('0.9.0', '^0.2.3'))
        self.assertFalse(mods.version_satisfies('1.1.0-alpha.1', '~1.0.0'))
        self.assertFalse(mods.version_satisfies('1.1', '~1'))

    def test_fabric_multiline_description_is_not_an_unreadable_jar(self):
        self.profile.joinpath('cloth.jar').write_bytes(jar('cloth-config', '16.0.141'))
        path = self.profile / 'BetterGrassify.jar'
        with zipfile.ZipFile(path, 'w') as archive:
            archive.writestr('fabric.mod.json', '{"schemaVersion":1,"id":"bettergrass",'
                             '"version":"1.8.7","description":"Touch grass!\nBetter grass.",'
                             '"depends":{"minecraft":"1.21.11"}}')
        report = self.run_doctor()
        self.assertEqual(report['unfixed'], [])
        self.assertEqual(self.lookups, [])
        from cubeon.local_mods import _inspect
        self.assertEqual(_inspect(path, self.mc, 'fabric')[0]['id'], 'bettergrass')

    def test_outdated_dependency_is_replaced_with_byte_identical_backup(self):
        old = jar("cloth-config", "15.0.1")
        self.profile.joinpath("cloth-old.jar").write_bytes(old)
        self.remote_jar("cloth-config")
        self.assertFalse(self.run_doctor()["unfixed"])
        self.assertFalse(self.profile.joinpath("cloth-old.jar").exists())
        self.assertEqual(self.profile.joinpath("cloth-old.jar.disabled").read_bytes(), old)

    def test_disabled_compatible_copy_is_restored_offline_even_with_old_enabled_copy(self):
        old = jar("cloth-config", "15.0.1")
        self.profile.joinpath("cloth-old.jar").write_bytes(old)
        self.profile.joinpath("cloth-new.jar.disabled").write_bytes(jar("cloth-config", "16.0.141"))
        report = self.run_doctor(check_online=False)
        self.assertFalse(report["unfixed"], report)
        self.assertEqual(self.lookups, [])
        self.assertEqual(self.profile.joinpath("cloth-old.jar.disabled").read_bytes(), old)
        self.assertTrue(self.profile.joinpath("cloth-new.jar").exists())
        enabled = [item for item in mods.list_mods(self.mc, "fabric", self.instance)
                   if item["enabled"] and "cloth" in item["filename"]]
        self.assertEqual(len(enabled), 1)

    def test_transitive_dependencies_are_read_from_downloaded_jar(self):
        self.remote_jar("cloth-config", depends={"helper-library": ">=2"})
        self.remote_jar("helper-library", "2.0")
        report = self.run_doctor()
        self.assertFalse(report["unfixed"], report)
        self.assertEqual([key for key, _ in self.lookups], ["cloth-config", "helper-library"])

    def test_bad_download_cannot_replace_old_dependency_or_disable_requester(self):
        old = jar("cloth-config", "15.0.1")
        self.profile.joinpath("cloth-old.jar").write_bytes(old)
        candidate = self.remote_jar("cloth-config")
        bad = jar("unrelated-mod", "16.0.141")
        candidate["hashes"] = {"sha512": hashlib.sha512(bad).hexdigest()}
        self.remote["cloth-config"] = candidate, bad
        report = self.run_doctor()
        self.assertTrue(report["unfixed"])
        self.assertFalse(report["fixed"])
        self.assertEqual(self.profile.joinpath("cloth-old.jar").read_bytes(), old)
        self.assertTrue(self.profile.joinpath("moreculling-1.6.2.jar").exists())
        self.assertFalse(self.profile.joinpath(candidate["filename"]).exists())

    def test_failed_swap_rolls_back_renamed_dependencies(self):
        old = jar("cloth-config", "15.0.1")
        self.profile.joinpath("cloth-old.jar").write_bytes(old)
        candidate = self.remote_jar("cloth-config")
        replace = os.replace

        def fail_swap(source, destination):
            if Path(destination) == self.profile / candidate["filename"]:
                raise OSError("simulated locked file")
            return replace(source, destination)

        with patch.object(deps.os, "replace", side_effect=fail_swap):
            report = self.run_doctor()
        self.assertTrue(report["unfixed"])
        self.assertEqual(self.profile.joinpath("cloth-old.jar").read_bytes(), old)
        self.assertFalse(self.profile.joinpath("cloth-old.jar.disabled").exists())

    def test_actual_jar_version_and_minecraft_compatibility_are_verified(self):
        for version, requires in (("15.0", "*"), ("16.0.141", "1.20.1")):
            with self.subTest(version=version, requires=requires):
                candidate = self.remote_jar("cloth-config", version, depends={"minecraft": requires})
                # API version metadata can be wrong; the actual jar wins.
                candidate["version_number"] = "16.0.141"
                report = self.run_doctor()
                self.assertTrue(report["unfixed"])
                self.assertFalse(report["fixed"])
                self.assertFalse(self.profile.joinpath(candidate["filename"]).exists())

    def test_repair_budget_stops_before_network_when_expired(self):
        with patch.object(deps, "REPAIR_SECONDS", 0):
            report = self.run_doctor()
        self.assertTrue(report["unfixed"])
        self.assertEqual(self.lookups, [])

    def test_trickling_download_obeys_deadline_and_preserves_destination(self):
        from types import SimpleNamespace
        clock = [0.0]
        reads = []
        closed = []

        def read1(*args, **kwargs):
            reads.append(1)
            clock[0] += 1
            return b"x"  # never fills iter_content's 64 KiB chunk

        response = SimpleNamespace(raw=SimpleNamespace(read1=read1),
                                   headers={"content-length": "1000000"}, status_code=200,
                                   close=lambda:closed.append(True))
        target = self.profile / "existing.jar"
        target.write_bytes(b"previous")
        with patch.object(net, "get_with_retry", return_value=response), \
                patch.object(net.time, "monotonic", side_effect=lambda:clock[0]):
            with self.assertRaisesRegex(net.DownloadError, "time limit"):
                net.download_to(str(target), "https://cdn.modrinth.com/test", attempts=1, deadline=3)
        self.assertEqual(len(reads), 3)
        self.assertEqual(target.read_bytes(), b"previous")
        self.assertEqual(closed, [True])

    def test_deadline_download_still_checks_hash_and_completes(self):
        from types import SimpleNamespace
        blob = b"a verified body"
        chunks = iter((blob, b""))
        response = SimpleNamespace(raw=SimpleNamespace(read1=lambda *a, **kw:next(chunks)),
                                   headers={"content-length": str(len(blob))}, status_code=200,
                                   close=lambda:None)
        target = self.profile / "download.jar"
        expected = ("sha512", hashlib.sha512(blob).hexdigest())
        with patch.object(net, "get_with_retry", return_value=response), \
                patch.object(net.time, "monotonic", return_value=0):
            net.download_to(str(target), "https://cdn.modrinth.com/test", attempts=1,
                            expected_hash=expected, deadline=3)
        self.assertEqual(target.read_bytes(), blob)

    def test_connection_failure_stops_other_probes_and_preserves_mods(self):
        self.profile.joinpath("other.jar").write_bytes(jar("other", "1", {"another-dep": "*"}))
        before = {path.name: path.read_bytes() for path in self.profile.glob("*.jar")}
        with patch.object(mods, "get_mod_download", side_effect=net.DownloadError("no route")) as lookup:
            report = deps.run_dependency_doctor(self.mc, "fabric", version_id=self.instance)
        self.assertEqual(lookup.call_count, 1)
        self.assertEqual(len(report["unfixed"]), 2)
        self.assertEqual(before, {path.name: path.read_bytes() for path in self.profile.glob("*.jar")})

    def test_bundled_api_modules_are_satisfied_without_network(self):
        self.profile.joinpath("moreculling-1.6.2.jar").unlink()
        self.profile.joinpath("sodium.jar").write_bytes(jar("sodium", "0.6", {
            "fabric-rendering-fluids-v1": ">=2", "fabricloader": ">=0.16"}))
        self.profile.joinpath("fabric-api.jar").write_bytes(jar("fabric-api", "0.1", nested={
            "fluids": jar("fabric-rendering-fluids-v1", "2.5")}))
        report = self.run_doctor(check_online=False)
        self.assertFalse(report["unfixed"])
        self.assertEqual(self.lookups, [])

    def loader_fixture(self, bundled_version):
        self.profile.joinpath("moreculling-1.6.2.jar").unlink()
        self.mc = "26.3"
        self.profile.joinpath("lithium.jar").write_bytes(jar("lithium", "0.26.1", {
            "mixinextras": ">=0.5.5", "minecraft": "26.3"}))
        game = Path(self.temp.name) / "game"
        profile = game / "versions" / self.instance
        profile.mkdir(parents=True)
        profile.joinpath(self.instance + ".json").write_text(json.dumps({
            "libraries": [{"name": "net.fabricmc:fabric-loader:0.20.1"}]}))
        library = game / "libraries/net/fabricmc/fabric-loader/0.20.1/fabric-loader-0.20.1.jar"
        library.parent.mkdir(parents=True)
        library.write_bytes(jar("fabricloader", "0.20.1", nested={
            "mixinextras-fabric": jar("mixinextras", bundled_version)}))
        return patch.object(mods, "MINECRAFT_DIR", str(game))

    def test_lithium_uses_mixinextras_bundled_in_selected_fabric_loader(self):
        with self.loader_fixture("0.5.5"):
            runtime = mods._doctor_runtime_versions(self.mc, "fabric", self.instance)
            self.assertEqual(runtime["mixinextras"], "0.5.5")
            report = self.run_doctor()
            full_report = mods.mod_doctor(self.mc, "fabric", version_id=self.instance,
                                          auto_fix=False, check_online=False)
        self.assertEqual(report["unfixed"], [])
        self.assertEqual(full_report["unfixed"], [])
        self.assertEqual(self.lookups, [])
        self.assertEqual(self.downloads, [])

    def test_old_loader_bundle_does_not_satisfy_new_lithium_requirement(self):
        with self.loader_fixture("0.5.4"):
            report = self.run_doctor(check_online=False)
        self.assertEqual(len(report["unfixed"]), 1)
        self.assertEqual(report["unfixed"][0]["dependency"], "mixinextras")
        self.assertIn("installed: 0.5.4", report["unfixed"][0]["detail"])
        self.assertEqual(self.lookups, [])

    def test_quilt_runtime_reads_its_declared_fabric_loader_version(self):
        game = Path(self.temp.name) / "game"
        profile = game / "versions" / self.instance
        profile.mkdir(parents=True)
        profile.joinpath(self.instance + ".json").write_text(json.dumps({
            "libraries": [{"name": "org.quiltmc:quilt-loader:0.30.2"}]}))
        loader = game / "libraries/org/quiltmc/quilt-loader/0.30.2/quilt-loader-0.30.2.jar"
        loader.parent.mkdir(parents=True)
        with zipfile.ZipFile(loader, "w") as archive:
            archive.writestr("quilt.mod.json", json.dumps({"schema_version": 1, "quilt_loader": {
                "id": "quilt_loader", "group": "org.quiltmc", "version": "0.30.2",
                "provides": [{"id": "fabricloader", "version": "0.19.5"}],
            }}))
        with patch.object(mods, "MINECRAFT_DIR", str(game)):
            runtime = mods._doctor_runtime_versions(self.mc, "quilt", self.instance)
        self.assertEqual(runtime["quilt_loader"], "0.30.2")
        self.assertEqual(runtime["fabricloader"], "0.19.5")

    def test_explicit_newer_mixinextras_can_satisfy_old_loader_bundle(self):
        with self.loader_fixture("0.5.4"):
            self.profile.joinpath("mixinextras.jar").write_bytes(jar("mixinextras", "0.5.5"))
            report = self.run_doctor(check_online=False)
        self.assertEqual(report["unfixed"], [])
        self.assertEqual(self.lookups, [])

    def test_missing_api_submodule_installs_umbrella_project(self):
        self.profile.joinpath("moreculling-1.6.2.jar").unlink()
        self.profile.joinpath("sodium.jar").write_bytes(jar("sodium", "0.6", {
            "fabric-rendering-fluids-v1": ">=2"}))
        self.remote_jar("fabric-api", "0.1", nested={
            "fluids": jar("fabric-rendering-fluids-v1", "2.5")})
        self.assertFalse(self.run_doctor()["unfixed"])
        self.assertEqual([key for key, _ in self.lookups], ["fabric-api"])

    def test_all_requesters_constraints_are_required(self):
        self.profile.joinpath("pinned-mod.jar").write_bytes(jar("pinned-mod", "1", {
            "cloth-config": "<17"}))
        self.remote_jar("cloth-config", "17.0")
        self.assertTrue(self.run_doctor()["unfixed"])
        self.assertEqual(self.lookups[0][1]["version_predicates"], [">=16.0.0", "<17"])

    def test_version_lookup_can_select_older_compatible_build(self):
        versions = [{"version_number": version,
                     "files": [{"filename": f"cloth-{version}.jar", "url": "https://cdn.modrinth.com/dep.jar"}]}
                    for version in ("17.0", "16.0.141", "15.0")]
        with patch.object(net, "get_json", return_value=versions):
            found = mods.get_mod_download(f"constraint-probe-{id(self)}", self.mc,
                                          version_predicates=[">=16", "<17"], attempts=1)
        self.assertEqual(found["version_number"], "16.0.141")

    def test_perf_installer_repairs_dependencies_of_kept_mods(self):
        self.remote_jar("cloth-config")
        for slug in perf_mods.PERF_MOD_SLUGS:
            self.profile.joinpath(f"{slug}.jar").write_bytes(jar(slug, "1"))
        with patch.object(perf_mods, "get_mod_download") as perf_lookup, \
                patch.object(mods, "get_mod_download", side_effect=self.lookup), \
                patch.object(net, "download_to", side_effect=self.download):
            report = perf_mods.ensure_installed(self.mc, "fabric", version_id=self.instance)
        perf_lookup.assert_not_called()
        self.assertIn("repaired dependencies: cloth-config", report["detail"])
        self.assertFalse(self.run_doctor()["unfixed"])

    def account_switcher_releases(self):
        self.profile.joinpath("moreculling-1.6.2.jar").unlink()
        api = self.remote_jar("fabric-api", "1.0", nested={
            "screen": jar("fabric-screen-api-v1", "2.0")})
        ias = self.remote_jar("ias", "9.0", depends={
            "minecraft": self.mc, "java": ">=21", "fabric-screen-api-v1": ">=2.0"})
        api.update(compatible=True, version_type="release", id="api-build")
        ias.update(compatible=True, version_type="release", id="ias-build", dependencies=[{
            "project_id": "P7dR8mSH", "version_id": "api-build", "dependency_type": "required"}])
        return {"cudtvDnd": [ias], "P7dR8mSH": [api]}

    def test_switcher_and_its_libraries_skip_modpacks(self):
        self.profile.joinpath("_modpack.json").write_text("{}")
        before = set(self.profile.iterdir())
        with patch.object(mods, "get_mod_versions") as lookup:
            self.assertFalse(account_switcher.ensure_installed(self.mc, "fabric", self.instance, {"java": 21}))
            lookup.assert_not_called()
        self.assertEqual(set(self.profile.iterdir()), before)

    def test_play_installs_the_switcher_and_its_api_before_spawning(self):
        from cubeon import content, content_checks

        releases = self.account_switcher_releases()
        pack_jar = jar("pack-mod", "1.0")
        self.profile.joinpath("pack-mod.jar").write_bytes(pack_jar)
        module, scope, events = launch_gate(self)
        scope["install_account_switcher"] = True
        with patch.object(mods, "get_mod_versions", side_effect=lambda project, *a, **kw: releases[project]) as lookup, \
             patch.object(net, "download_to", side_effect=self.download), \
             patch.object(content_checks, "remember_runtime"), \
             patch.object(content, "sync_content_to_game"):
            exec(compile(module, "<actual Play gate with the account switcher>", "exec"), scope)
            self.assertEqual(events, ["sync", "spawn"])
            self.assertEqual(lookup.call_args_list[1].args, ("P7dR8mSH", self.mc, "fabric"))
            self.assertEqual(lookup.call_args_list[1].kwargs["file_id"], "api-build")
            self.assertEqual(self.profile.joinpath("pack-mod.jar").read_bytes(), pack_jar)
            self.assertEqual(mods._read_meta(str(self.profile), "ias-9.0.jar")["project_id"], "cudtvDnd")
            self.assertTrue(self.profile.joinpath("fabric-api-1.0.jar").is_file())
            self.assertFalse(account_switcher.ensure_installed(self.mc, "fabric", self.instance, {"java": 21}))
            self.assertEqual(lookup.call_count, 2)

    def test_switcher_setup_failure_does_not_block_play_or_leave_a_partial_install(self):
        from cubeon import content, content_checks

        releases = self.account_switcher_releases()
        module, scope, events = launch_gate(self)
        scope["install_account_switcher"] = True
        write_meta = mods._write_meta

        def fail_ias_metadata(profile, filename, *args, **kwargs):
            if filename == "ias-9.0.jar":
                raise OSError("Could not write IAS metadata")
            return write_meta(profile, filename, *args, **kwargs)

        with patch.object(mods, "get_mod_versions", side_effect=lambda project, *a, **kw: releases[project]), \
             patch.object(net, "download_to", side_effect=self.download), \
             patch.object(mods, "_write_meta", side_effect=fail_ias_metadata), \
             patch.object(content_checks, "remember_runtime"), \
             patch.object(content, "sync_content_to_game"):
            exec(compile(module, "<actual Play gate after account switcher setup fails>", "exec"), scope)
        self.assertEqual(events, ["sync", "spawn"])
        self.assertFalse(list(self.profile.glob("*.jar*")))

    def test_account_switcher_rejects_conflicts_and_keeps_a_deliberate_removal(self):
        releases = self.account_switcher_releases()
        conflicting = self.profile / "conflicting.jar"
        conflicting.write_bytes(jar("conflicting", "1.0", breaks={"ias": "*"}))
        with patch.object(mods, "get_mod_versions", side_effect=lambda project, *a, **kw: releases[project]), \
             patch.object(net, "download_to", side_effect=self.download):
            self.assertFalse(account_switcher.ensure_installed(self.mc, "fabric", self.instance, {"java": 21}))
        self.assertEqual(list(self.profile.glob("*.jar*")), [conflicting])
        conflicting.unlink()

        manually_disabled = self.profile / "renamed.jar.disabled"
        manually_disabled.write_bytes(jar("ias", "1.0"))
        with patch.object(mods, "get_mod_versions") as lookup:
            self.assertFalse(account_switcher.ensure_installed(self.mc, "fabric", self.instance, {"java": 21}))
            mods.delete_mod(self.mc, "fabric", manually_disabled.name, version_id=self.instance)
            self.assertFalse(account_switcher.ensure_installed(self.mc, "fabric", self.instance, {"java": 21}))
            self.assertFalse(account_switcher.ensure_installed(self.mc, "vanilla", self.instance, {"java": 21}))
            self.assertFalse(account_switcher.ensure_installed(self.mc, "rust", self.instance, {"java": 21}))
            lookup.assert_not_called()
        self.assertFalse(manually_disabled.exists())

    def test_pack_launch_uses_loader_resolution_and_still_blocks_bad_archives(self):
        from cubeon import content, content_checks
        self.profile.joinpath("_modpack.json").write_text("{}")
        self.profile.joinpath("opaque.jar").write_bytes(jar("opaque", "1"))
        # These are readable archives whose metadata cannot be parsed by
        # Cubeon. They must reach the loader, which owns its metadata rules.
        for loader, descriptor in (("fabric", "fabric.mod.json"), ("quilt", "quilt.mod.json"),
                                   ("forge", "META-INF/mods.toml"), ("neoforge", "META-INF/neoforge.mods.toml")):
            with self.subTest(loader=loader):
                with zipfile.ZipFile(self.profile / "opaque.jar", "w") as archive:
                    archive.writestr(descriptor, "custom loader metadata")
                module, scope, events = launch_gate(self, loader)
                before = {p.name: p.read_bytes() for p in self.profile.iterdir()}
                with patch.object(content, "sync_content_to_game", side_effect=lambda *a:events.append("content")), \
                        patch.object(content_checks, "remember_runtime"), \
                        patch.object(mods, "get_mod_download") as lookup, \
                        patch.object(net, "download_to") as download:
                    # The same actual gate retains the missing Cloth Config
                    # requester on Fabric; the installed loader decides.
                    exec(compile(module, "<actual pack launch gate>", "exec"), scope)
                    self.assertEqual(events, ["content", "sync", "spawn"])
                    self.assertEqual(before, {p.name: p.read_bytes() for p in self.profile.iterdir()})
                    lookup.assert_not_called()
                    download.assert_not_called()
                    events.clear()
                    self.profile.joinpath("bad.jar").write_bytes(b"<html>download failed</html>")
                    with self.assertRaises(deps.ModCompatibilityError) as failure:
                        exec(compile(module, "<actual broken pack gate>", "exec"), scope)
                    self.assertEqual(events, [])
                    self.assertEqual(failure.exception.report["unfixed"][0]["mod"], "bad.jar")
                    self.profile.joinpath("bad.jar").unlink()

    def test_real_launch_gate_is_offline_and_blocks_issues_before_sync_or_spawn(self):
        module, scope, events = launch_gate(self)
        from cubeon import content, content_checks
        self.remote_jar("cloth-config")
        with patch.object(content, "sync_content_to_game", side_effect=lambda *a:events.append("content")), \
                patch.object(content_checks, "remember_runtime") as remember, \
                patch.object(mods, "get_mod_download", side_effect=self.lookup), \
                patch.object(net, "download_to", side_effect=self.download):
            with self.assertRaises(deps.ModCompatibilityError) as failure:
                exec(compile(module, "<actual launch gate>", "exec"), scope)
        remember.assert_called_once_with(("mod", self.mc, "fabric", self.instance),
                                         "fixture-java", 21, "configured-java")
        self.assertEqual(events, [])
        self.assertEqual(self.lookups, [])
        self.assertEqual(self.downloads, [])
        self.assertEqual(failure.exception.target, ("mod", self.mc, "fabric", self.instance))
        self.assertTrue(failure.exception.report["unfixed"][0]["missing"])
        # Explicit Run anyway reaches the same staging/spawn path exactly once.
        import logging
        scope['logging'] = logging
        content_checks.allow_run_once(failure.exception.target, failure.exception.report)
        with patch.object(content, 'sync_content_to_game', side_effect=lambda *a: events.append('content')):
            exec(compile(module, '<actual launch gate>', 'exec'), scope)
        self.assertEqual(events, ['content', 'sync', 'spawn'])
        events.clear()
        with self.assertRaises(deps.ModCompatibilityError):
            exec(compile(module, '<actual launch gate>', 'exec'), scope)
        self.assertEqual(events, [])
        self.assertFalse(self.run_doctor()["unfixed"])
        with patch.object(content, "sync_content_to_game", side_effect=lambda *a:events.append("content")):
            exec(compile(module, "<actual launch gate>", "exec"), scope)
        self.assertEqual(events, ["content", "sync", "spawn"])
        for path in self.profile.glob("cloth*.jar"):
            path.unlink()
        events.clear()
        with patch.object(mods, "get_mod_download", side_effect=net.DownloadError("offline")):
            with self.assertRaisesRegex(RuntimeError, "cloth-config >=16.0.0"):
                exec(compile(module, "<actual launch gate>", "exec"), scope)
        self.assertEqual(events, [])


class FPSFirstStartupTests(unittest.TestCase):
    def setUp(self):
        self.fixture = DependencyTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.mc = "26.3"
        self.fixture.profile.joinpath("moreculling-1.6.2.jar").unlink()
        self.builds = {slug: jar(slug, "1.0") for slug in perf_mods.PERF_MOD_SLUGS}
        self.lookups = []
        self.root_downloads = []

    def prepare(self, optional_mods=()):
        source = Path(__file__).resolve().parents[1].joinpath("cubeon/launch.py").read_text(encoding="utf-8")
        launch = next(node for node in ast.parse(source).body
                      if isinstance(node, ast.FunctionDef) and node.name == "launch_game")
        block = next(node for node in launch.body if isinstance(node, ast.If)
                     and "sync_fps_boost" in ast.unparse(node))
        game = Path(self.fixture.temp.name) / "game"
        game.mkdir(exist_ok=True)

        def lookup(slug, **kwargs):
            self.lookups.append(slug)
            blob = self.builds.get(slug)
            if blob is None:
                return None
            return dict(url=f"https://cdn.modrinth.com/fps/{slug}.jar", filename=slug + ".jar",
                        hashes={"sha512": hashlib.sha512(blob).hexdigest()})

        def download(url, filename, **kwargs):
            slug = kwargs["slug"]
            self.root_downloads.append(slug)
            path = self.fixture.profile / filename
            path.write_bytes(self.builds[slug])
            if slug == "moreculling":
                perf_mods.allow_explicit_more_culling(str(self.fixture.profile))
            mods._write_meta(str(self.fixture.profile), filename, slug,
                             project_id=kwargs["project_id"], url=url)
            return str(path)

        project_slugs = {project: slug for slug, project, _ in perf_mods.PERF_MODS + perf_mods.OPTIONAL_PERF_MODS}
        with patch.object(perf_mods, "get_mod_download", side_effect=lookup), \
                patch.object(perf_mods, "download_mod", side_effect=download), \
                patch.object(mods, "get_mod_download", side_effect=lambda ref, **kwargs:
                             self.fixture.lookup(project_slugs.get(ref, ref), **kwargs)), \
                patch.object(mods, "get_mod_versions", return_value=[]), \
                patch.object(net, "download_to", side_effect=self.fixture.download):
            exec(compile(ast.Module(body=[block], type_ignores=[]), "<actual FPS preparation>", "exec"),
                 dict(__package__="cubeon", __name__="cubeon.launch", logging=logging,
                      is_modpack_profile=mods.is_modpack_profile,
                      cfg=dict(fps_boost_enabled=True, fps_boost_optional_mods=list(optional_mods)),
                      mc_version=self.fixture.mc, loader="fabric", version_id=self.fixture.instance,
                      java_path=None, find_java_for_version=lambda *args: "fixture-java",
                      java_major_version=lambda path: 21,
                      game_dir=str(game), status_cb=None))

    def assert_clean_first_and_repeat_startup(self, optional_mods=()):
        # This is the final Play gate's exact offline/read-only policy.
        with patch.object(mods, "get_mod_download", side_effect=AssertionError("unexpected network")), \
                patch.object(net, "download_to", side_effect=AssertionError("unexpected download")):
            report = deps.run_dependency_doctor(self.fixture.mc, "fabric", version_id=self.fixture.instance,
                                               auto_fix=False, check_online=False)
        self.assertEqual(report["unfixed"], [], report)
        self.lookups.clear()
        self.root_downloads.clear()
        self.fixture.lookups.clear()
        self.fixture.downloads.clear()
        self.prepare(optional_mods)
        self.assertEqual(self.lookups, [])
        self.assertEqual(self.root_downloads, [])
        self.assertEqual(self.fixture.lookups, [])
        self.assertEqual(self.fixture.downloads, [])

    def test_fresh_fps_suite_installs_actual_jar_dependencies_before_first_startup(self):
        self.builds["moreculling"] = jar("moreculling", "1.9.2", {"cloth-config": ">=16.0.0"})
        candidate = self.fixture.remote_jar("cloth-config")
        self.prepare(["moreculling"])
        self.assertTrue(self.fixture.profile.joinpath(candidate["filename"]).exists())
        self.assert_clean_first_and_repeat_startup(["moreculling"])

    def test_fps_sciophobia_library_and_java_requirement_are_fixed_before_play(self):
        self.builds['sciophobia'] = jar('sciophobia', '1', {'yet_another_config_lib_v3': '*'})
        self.builds['c2me-fabric'] = jar('c2me', '3', {'java': '>=21', 'c2me-opts-natives-math': '*'},
            nested={'natives': jar('c2me-opts-natives-math', '3', {'java': '>=25'})})
        yacl = self.fixture.remote_jar('yet_another_config_lib_v3', '3.8.2')
        self.fixture.remote['yacl'] = self.fixture.remote.pop('yet_another_config_lib_v3')
        c2me = self.fixture.remote_jar('c2me', '2', depends={'java': '>=21'})
        self.fixture.remote['c2me-fabric'] = self.fixture.remote.pop('c2me')
        self.prepare()
        self.assertTrue(self.fixture.profile.joinpath(yacl['filename']).exists())
        self.assertTrue(self.fixture.profile.joinpath(c2me['filename']).exists())
        self.assertEqual(self.fixture.profile.joinpath('c2me-fabric.jar.disabled').read_bytes(),
                         self.builds['c2me-fabric'])
        report = deps.run_dependency_doctor(self.fixture.mc, 'fabric', version_id=self.fixture.instance,
            auto_fix=False, check_online=False, runtime_versions={'java': 21})
        self.assertEqual(report['unfixed'], [], report)

    def test_fps_sodium_conflict_is_resolved_before_first_startup_preserving_existing_mod(self):
        moreculling = self.fixture.profile / "moreculling-1.9.2.jar"
        original = jar("moreculling", "1.9.2", {"cloth-config": ">=16.0.0"},
                       breaks={"sodium": "<=0.9.3-beta.1"})
        moreculling.write_bytes(original)
        self.builds["sodium"] = jar("sodium", "0.9.2+mc26.3")
        compatible = self.fixture.remote_jar("sodium", "0.9.3-beta.2")
        self.fixture.remote_jar("cloth-config")
        self.prepare()
        self.assertEqual(moreculling.read_bytes(), original)
        self.assertTrue(self.fixture.profile.joinpath(compatible["filename"]).exists())
        self.assertEqual(self.fixture.profile.joinpath("sodium.jar.disabled").read_bytes(), self.builds["sodium"])
        self.assert_clean_first_and_repeat_startup()


if __name__ == "__main__":
    unittest.main()
