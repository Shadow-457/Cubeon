"""Select runtime assets and optional modules for the desktop bundles."""
from __future__ import annotations

import argparse
from importlib.util import find_spec
from pathlib import Path
import shutil
import tempfile


_DEVELOPMENT_MODULES = ("_pytest", "pytest", "IPython", "pandas", "test")
_VOICE_MODULES = ("numpy", "sounddevice")
_NON_RUNTIME_ASSETS = frozenset({
    "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    ".ds_store", "thumbs.db",
})


def pyinstaller_exclusions(*, public: bool = False) -> tuple[str, ...]:
    modules = _DEVELOPMENT_MODULES
    # A source or custom build may provide voice audio by installing both packages.
    if public or not all(find_spec(module) for module in _VOICE_MODULES):
        modules += _VOICE_MODULES
    return tuple(f"--exclude-module={module}" for module in modules)


def make_runtime_assets(repo: str | Path, *, public: bool = False) -> Path:
    source = Path(repo).resolve() / "assets"
    target = Path(tempfile.mkdtemp(prefix="cubeon-runtime-assets-"))

    def exclude(directory, names):
        path = Path(directory)
        ignored = {name for name in names if name.casefold() in _NON_RUNTIME_ASSETS
                   or name.endswith((".pyc", ".pyo"))}
        if path == source:
            ignored.add("tests")
            if public:
                ignored.add("jars")
        if path == source / "jars":
            ignored.add("connect-spigot.jar")
        if path == source / "icons":
            ignored.add("README.md")  # Developer index of launcher controls.
        return ignored

    try:
        shutil.copytree(source, target, dirs_exist_ok=True, ignore=exclude)
        if public:
            (target / "cubeon_no_friends").write_text(
                "This is a public Cubeon build without the Friends feature.\n", encoding="utf-8",
            )
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public", action="store_true", help="build without the Friends feature")
    parser.add_argument("--pyinstaller-excludes", action="store_true", help="print module exclusion arguments")
    args = parser.parse_args()
    if args.pyinstaller_excludes:
        print(" ".join(pyinstaller_exclusions(public=args.public)))
    else:
        print(make_runtime_assets(Path(__file__).resolve().parents[1], public=args.public))
