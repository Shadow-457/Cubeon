"""Build and load Cubeon's Linux desktop wheel handling."""
import hashlib
import logging
import os
from pathlib import Path
import platform
import shlex
import subprocess
import sys
import tempfile


_SOURCE = Path(__file__).resolve().parents[1] / "native" / "desktop_scroll.c"
_LIBRARY = "libcubeon-wheel.so"


def build(output: Path) -> None:
    flags = subprocess.run(["pkg-config", "--cflags", "--libs", "gtk+-3.0"],
                           capture_output=True, text=True, timeout=5, check=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as directory:
        temporary = Path(directory) / _LIBRARY
        subprocess.run([
            "cc", "-std=gnu11", "-O2", "-Wall", "-Wextra", "-Werror",
            "-fPIC", "-fvisibility=hidden", "-shared", "-Wl,-z,defs",
            "-o", str(temporary), str(_SOURCE),
            *shlex.split(flags.stdout), "-ldl", "-lm",
        ], check=True, capture_output=True, text=True, timeout=15)
        os.replace(temporary, output)


def _library_path() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "native" / _LIBRARY
    from .paths import CACHE_DIR

    revision = hashlib.sha256(_SOURCE.read_bytes()).hexdigest()[:16]
    library = Path(CACHE_DIR) / "desktop-scroll" / f"{platform.machine()}-{revision}" / _LIBRARY
    if not library.is_file():
        build(library)
    return library


def client_environment(env: dict) -> dict:
    """Enable smoothing in the Flet child. Source runs cache a native build."""
    if sys.platform != "linux":
        return env
    try:
        library = _library_path()
    except (OSError, subprocess.SubprocessError) as error:
        logging.getLogger(__name__).debug("Desktop wheel helper unavailable: %s", error)
        return env
    path = str(library)
    # The Linux loader splits this list on spaces and colons.
    if ":" in path or any(character.isspace() for character in path) or not library.is_file():
        return env
    original = env.get("LD_PRELOAD", "")
    return {
        **env,
        "CUBEON_WHEEL_PRELOAD_ORIGINAL": original,
        "LD_PRELOAD": f"{path} {original}".rstrip(),
    }


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python -m cubeon.desktop_scroll OUTPUT")
    try:
        build(Path(sys.argv[1]))
    except subprocess.CalledProcessError as error:
        raise SystemExit((error.stderr or str(error)).rstrip()) from None
