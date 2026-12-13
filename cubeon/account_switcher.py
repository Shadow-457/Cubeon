"""Add Modrinth's In-Game Account Switcher to compatible Java instances."""
import os
import tempfile
import time

from . import mods, net, storage
from .atomicio import write_json
from .mod_dependencies import _scan, _stage
from .mod_loaders import MOD_CAPABLE_LOADERS
from .mod_resolver import Resolver, issues

_PROJECT = "cudtvDnd"
_SLUG = "in-game-account-switcher"
_PREFIXES = ("ias-", "ingameaccountswitcher-")
_REMOVED = ".cubeon-account-switcher-removed.json"
_SETUP_SECONDS = 20
_SUPPORT = {
    "P7dR8mSH": (("fabric-api", "fabric"), "fabric-api", "fabric"),
    "qvIfYCYJ": (("quilted_fabric_api",), "qsl", "quilt"),
    "mOgUt4GM": (("modmenu",), "modmenu", None),
}


def _is_account_switcher(filename, item, metadata):
    return ((metadata or {}).get("id") == "ias"
            or item.get("project_id") == _PROJECT
            or item.get("slug") == _SLUG
            or filename.lower().startswith(_PREFIXES))


def remember_removal(profile, filename, item, loader):
    """Keep a deliberate removal out of automatic setup on later launches."""
    path = os.path.join(profile, filename)
    if _is_account_switcher(filename, item or {}, mods.read_mod_metadata(path, loader)):
        write_json(storage.metadata_path(profile, _REMOVED), {"removed": True})


def _compatible_release(project, mc_version, loader, deadline, *, file_id=None):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise net.DownloadError("In-Game Account Switcher setup timed out")
    releases = mods.get_mod_versions(project, mc_version, loader, file_id=file_id,
                                     timeout=(min(3, remaining), min(5, remaining)),
                                     attempts=mods.LAUNCH_LOOKUP_ATTEMPTS)
    return next((release for release in releases
                 if release.get("compatible") and release.get("version_type") == "release"
                 and (file_id is None or release.get("id") == file_id)
                 and (release.get("filename") or "").lower().endswith(".jar")
                 and (release.get("hashes") or {}).get("sha512")), None)


def _stage_release(resolver, release, project, slug, identities):
    candidate = dict(release, project_id=project, slug=slug)
    for identity in identities:
        choice = resolver._stage_choice(candidate, identity, project)
        if choice and choice.key in identities:
            if mods._jar_read_error(choice.path, check_contents=True):
                return None
            return choice
    return None


def ensure_installed(mc_version, loader, version_id, runtime_versions, *, status_cb=None):
    """Stage an exact release, then add only a complete compatible set of JARs."""
    if not mc_version or loader not in MOD_CAPABLE_LOADERS or not runtime_versions.get("java"):
        return False
    profile = mods.get_profile_dir(mc_version, loader, version_id)
    if mods.is_modpack_profile(mc_version, loader, version_id, profile_dir=profile):
        return False
    if os.path.lexists(storage.metadata_path(profile, _REMOVED)) or any(
            storage.managed_removed(profile, prefix) for prefix in _PREFIXES):
        return False

    snapshot = mods._doctor_profile_snapshot(profile)
    entries = _scan(mc_version, loader, version_id)
    if any(_is_account_switcher(item["filename"], item, metadata) for item, metadata, _ in entries):
        return False  # Includes disabled, manually installed and differently named copies.

    runtime = mods._doctor_runtime_versions(mc_version, loader, version_id)
    runtime.update({key: str(value) for key, value in runtime_versions.items() if value is not None})
    deadline = time.monotonic() + _SETUP_SECONDS
    resolver = Resolver(entries, runtime, mc_version, loader, version_id, deadline,
                        len(_SUPPORT) + 1, True, _stage, _scan, status_cb,
                        snapshot=snapshot, directory=profile)
    if (sum(bool(item.get("enabled")) for item, _, _ in entries) != len(resolver.initial)
            or issues(resolver.initial, runtime, mc_version, loader)):
        return False

    release = _compatible_release(_PROJECT, mc_version, loader, deadline)
    if not release:
        return False
    if status_cb:
        status_cb("Checking In-Game Account Switcher…")
    with tempfile.TemporaryDirectory(prefix=".cubeon-account-switcher-", dir=profile) as stage:
        resolver.stage = stage
        root = _stage_release(resolver, release, _PROJECT, _SLUG, ("ias",))
        if not root:
            return False
        proposed = dict(resolver.initial)
        additions = [root]
        for dep in release.get("dependencies", []):
            project = dep.get("project_id")
            # Some historical Quilt builds require Mod Menu in the JAR but
            # list it as optional on Modrinth. Follow the actual descriptor.
            if dep.get("dependency_type") != "required" and not (
                    project == "mOgUt4GM" and "modmenu" in root.meta.get("depends", {})):
                continue
            support = _SUPPORT.get(project)
            if not support:
                return False
            identities, slug, support_loader = support
            installed = [choice for choice in resolver.originals
                         if choice.item.get("project_id") == project
                         or any(identity in choice.provided for identity in identities)]
            if installed:
                if any(choice.item.get("enabled") for choice in installed):
                    continue
                return False  # Keep manually disabled support mods disabled.
            build = _compatible_release(project, mc_version, support_loader or loader, deadline,
                                        file_id=dep.get("version_id"))
            if not build:
                return False
            dependency = _stage_release(resolver, build, project, slug, identities)
            if not dependency or dependency.key in proposed:
                return False
            proposed[dependency.key] = dependency
            additions.append(dependency)
        proposed[root.key] = root
        if issues(proposed, runtime, mc_version, loader) or any(
                runtime.get(identity) is None for choice in additions
                for identity in choice.meta.get("depends", {}) if identity in mods.DOCTOR_RUNTIME_IDS):
            return False
        storage.assert_writable()
        resolver._publish(proposed)
    return True
