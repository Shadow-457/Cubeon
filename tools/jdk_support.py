"""Locate the newest usable JDK for optional in-game integration tests."""
import glob
import os
import shutil
import subprocess

MIN_MAJOR = 17


def _java_version(javac):
    try:
        out = subprocess.run([javac, "-version"], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    text = (out.stdout + out.stderr).strip()
    if out.returncode != 0 or "javac " not in text:
        return None
    try:
        return int(text.split("javac ", 1)[1].split(".", 1)[0].split()[0])
    except (IndexError, ValueError):
        return None


def find_jdk():
    """(javac, java) for the newest usable JDK, or (None, None)."""
    candidates = []
    on_path = shutil.which("javac")
    if on_path:
        candidates.append(on_path)
    home = os.environ.get("JAVA_HOME")
    if home:
        candidates.append(os.path.join(home, "bin", "javac"))
    for pattern in ("/usr/lib/jvm/*/bin/javac", "/usr/java/*/bin/javac",
                    "/Library/Java/JavaVirtualMachines/*/Contents/Home/bin/javac",
                    os.path.expanduser("~/jdks/*/bin/javac")):
        candidates.extend(sorted(glob.glob(pattern)))
    best = (None, None, -1)
    seen = set()
    for javac in candidates:
        real = os.path.realpath(javac)
        if real in seen or not os.access(javac, os.X_OK):
            continue
        seen.add(real)
        major = _java_version(javac)
        if major is None or major < MIN_MAJOR or major <= best[2]:
            continue
        java = os.path.join(os.path.dirname(javac), "java")
        if os.access(java, os.X_OK):
            best = (javac, java, major)
    return best[0], best[1]
