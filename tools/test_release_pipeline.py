#!/usr/bin/env python3
"""
test_release_pipeline.py - dry-run the release workflow offline.

`.github/workflows/build.yml` publishes a release on every push, and almost
nothing in it is exercised by the other suites: the version maths
(tools/release_version.py) has its own unit tests, but the *plumbing* around it
- tag reservation, re-run idempotency, the draft-until-complete publish - only
runs on GitHub. A mistake there is expensive and silent: two releases for one
commit, a version skipped for good, or a release that goes public before its
assets exist (which the in-app updater and the download worker both read).

So this runs the REAL `run:` script text, extracted from the workflow, against a
throwaway repo + a `gh` stand-in, and asserts what the pipeline promises:

  1. a push releases the next version (APP_VERSION, bumped, in tag, in the tree);
  2. a RE-RUN of the same push reuses that version instead of minting another;
  3. the next push bumps the patch;
  4. a run that loses the tag race bumps past the winner;
  5. an unparseable APP_VERSION aborts instead of releasing garbage;
  6. a human tag push (v*) is released verbatim;
  7. publish refuses a release whose assets are incomplete;
  8. publish only moves `latest` forwards.

No network, no PyYAML (requirements.txt has none - the workflow is parsed by
indentation), no git remote but a local directory.

Run: python3 tools/test_release_pipeline.py
"""
from __future__ import annotations

import os
import json
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
REPO = TOOLS.parent
WORKFLOW = REPO / ".github" / "workflows" / "build.yml"

passed = failed = 0


def check(label, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ok   {label}")
    else:
        failed += 1
        print(f"  FAIL {label}" + (f"\n       {detail}" if detail else ""))
    return bool(cond)


def section(text):
    print(text)


# --------------------------------------------------------------- workflow read ---
def extract_run(step_name: str) -> str:
    """The `run: |` body of the workflow step with this name.

    Hand-rolled on purpose: the repo has no YAML dependency and this file is
    the only consumer. Indentation decides the block, same as YAML does.
    """
    lines = WORKFLOW.read_text(encoding="utf-8").splitlines()
    for i, line in enumerate(lines):
        if line.strip() != f"- name: {step_name}":
            continue
        step_indent = len(line) - len(line.lstrip())
        for j in range(i + 1, len(lines)):
            nxt = lines[j]
            if nxt.strip() and (len(nxt) - len(nxt.lstrip())) <= step_indent:
                break          # the next step / job started
            if nxt.strip() != "run: |":
                continue
            indent = len(nxt) - len(nxt.lstrip())
            body = []
            for line in lines[j + 1:]:
                if line.strip() and (len(line) - len(line.lstrip())) <= indent:
                    break
                body.append(line[indent + 2:] if len(line) > indent + 2 else "")
            return "\n".join(body) + "\n"
    raise AssertionError(f"no `run: |` found for the step {step_name!r} in {WORKFLOW}")


def job_block(job: str) -> str:
    """The text of one top-level job, for structural assertions."""
    lines = WORKFLOW.read_text(encoding="utf-8").splitlines()
    out, inside = [], False
    for line in lines:
        if re.match(r"^  [A-Za-z0-9_-]+:\s*$", line):
            inside = line.strip() == f"{job}:"
        elif inside:
            out.append(line)
    return "\n".join(out)


section("workflow contract (text-level, before running anything)")
wf = WORKFLOW.read_text(encoding="utf-8")
check("the workflow exists where GitHub expects it", WORKFLOW.is_file())
check("every release is opened as a DRAFT",
      "--draft" in extract_run("Decide the version, stamp it, tag it, open the draft"))
for builder in ("build-linux-appimage", "build-windows-exe", "build-macos"):
    block = job_block(builder)
    check(f"{builder} waits for the version job", "needs: release" in block)
    check(f"{builder} builds the TAGGED commit",
          "ref: ${{ needs.release.outputs.tag }}" in block)
    check(f"{builder} stamps the version before its build",
          "release_version.py stamp" in block)
    check(f"{builder} uploads to the path the version job set",
          "RELEASE_TAG: ${{ needs.release.outputs.tag }}" in block)
pub = job_block("publish")
mac = job_block("build-macos")
check("native macOS builds run on Apple Silicon and Intel runners",
      "if: ${{ false }}" not in mac and "runner: macos-15\n" in mac
      and "runner: macos-15-intel" in mac and "arch: arm64" in mac and "arch: x64" in mac)
check("macOS bundles pass native startup before upload",
      'test_macos_package.py --native --arch "${{ matrix.arch }}"' in mac
      and mac.index("test_macos_package.py") < mac.index("gh release upload"))
check("publish waits for supported builders",
      all(f"- {b}" in pub.split("needs:")[1].split("\n")[0] or b in pub
          for b in ("build-linux-appimage", "build-windows-exe", "build-macos")))
check("Windows packaging verifies the actual installer transactions",
      "test_launcher_installers.py --native-windows" in job_block("build-windows-exe"))
check("Windows packaging executes the updater handoff before building",
      "test_auto_update.py --native-windows" in job_block("build-windows-exe"))
for builder in ("build-linux-appimage", "build-windows-exe"):
    check(f"{builder} generates and uploads its incremental map",
          "release_version.py blockmap" in job_block(builder)
          and ".blockmap.json\" --clobber" in job_block(builder))
windows_tests = extract_run("Run startup-critical tests")
windows_loop = windows_tests.split("foreach ($t in $tests) {", 1)[-1]
check("Windows startup suites cannot share an instance storage registry",
      "$env:CUBEON_GAME_DIR = Join-Path" in windows_loop
      and "[guid]::NewGuid()" in windows_loop
      and windows_loop.index("$env:CUBEON_GAME_DIR") < windows_loop.index("python $t"))
check("publish un-drafts (that is the whole point of the draft)",
      "--draft=false" in pub)
check("update metadata is verified and uploaded before publication",
      'release_version.py manifest "${TAG#v}"' in pub
      and 'dist/update-${TAG#v}.json' in pub
      and pub.index("release_version.py manifest") < pub.index("--draft=false"))
check("new releases require both block maps before publication", "--require-blockmaps" in pub)
check("Linux release only builds the regular AppImage and shell installer",
      "Attach Debian package" not in wf and "Setup.AppImage" not in wf
      and "build_linux_installers.py" in job_block("build-linux-appimage"))
check("the workflow pins GH_REPO at the top level for every API/upload step",
      re.search(r"(?m)^env:\n(?:[ \t].*\n)*?[ \t]+GH_REPO:", wf) is not None)
check("the version job is the only writer of the version",
      wf.count("APP_VERSION = ") == 0 and "release_version.py stamp" in wf)
check("a human tag push still bypasses the auto-bump",
      "refs/tags/v*" in extract_run("Decide the version, stamp it, tag it, open the draft"))

section("bounded CI selection (execute the real workflow test loop)")
test_script = extract_run("Run test suite")
with tempfile.TemporaryDirectory(prefix="cubeon-ci-selection-") as directory:
    fixture = Path(directory)
    (fixture / "tools").mkdir()
    (fixture / "bin").mkdir()
    for name in set(re.findall(r"tools/test_[a-z0-9_]+\.py", test_script)) | {
            "tools/test_expensive_fuzz.py", "tools/test_visual_fixture.py"}:
        (fixture / name).touch()
    stub = fixture / "bin" / "python3"
    stub.write_text('#!/usr/bin/env bash\n'
                    'printf "%s\\n" "$1" >> "$CI_SELECTED_TESTS"\n'
                    'test "$1" != "${CI_FAIL_TEST:-}"\n', encoding="utf-8")
    stub.chmod(0o755)
    log = fixture / "selected.txt"
    env = dict(os.environ, PATH=str(stub.parent) + os.pathsep + os.environ["PATH"],
               CI_SELECTED_TESTS=str(log))
    for full in ("false", "true"):
        log.write_text('', encoding="utf-8")
        result = subprocess.run(["bash", "-c", test_script], cwd=fixture,
                                env=dict(env, FULL_TEST_SUITE=full),
                                capture_output=True, text=True, timeout=15)
        selected = log.read_text(encoding="utf-8").splitlines()
        check(f"CI selection {full} completes successfully", result.returncode == 0, result.stderr)
        check(f"CI selection {full} retains pack discovery and resolver gates",
              all(name in selected for name in ("tools/test_modpack_search.py", "tools/test_mod_resolver.py",
                                                "tools/test_modpack_integrity.py")))
        check(f"CI selection {full} gates fuzz campaigns explicitly",
              ("tools/test_expensive_fuzz.py" in selected) == (full == "true"))
        check(f"CI selection {full} excludes graphical manual probes",
              "tools/test_visual_fixture.py" not in selected)
    result = subprocess.run(["bash", "-c", test_script], cwd=fixture,
                            env=dict(env, FULL_TEST_SUITE="false", CI_FAIL_TEST="tools/test_mod_resolver.py"),
                            capture_output=True, text=True, timeout=15)
    check("a failing quick regression still fails CI", result.returncode != 0)
check("CI has a five-minute default cap and per-script timeouts",
      "timeout-minutes: ${{ inputs.full_tests && 30 || 5 }}" in job_block("test")
      and 'timeout "$test_timeout" python3 "$t"' in test_script)
check("full test dispatch does not create another release or run platform builds",
      "github.event_name != 'workflow_dispatch' || !inputs.full_tests" in job_block("release"))


# ------------------------------------------------------------------ sandbox gh ---
GH_STUB = r'''#!/usr/bin/env bash
# Minimal `gh` stand-in. State lives in $RELSTATE.
set -euo pipefail
cmd="${1:-}"; shift || true
case "$cmd" in
  api)
    # Mirrors GitHub: the releases/tags/<tag> endpoint returns PUBLISHED
    # releases only - a draft 404s. Getting this wrong once cost a real run
    # (the re-run path concluded "no release yet" and re-created it), so the
    # stub is deliberately faithful rather than permissive.
    path="$1"
    case "$path" in
      */releases/latest)
        # What /releases/latest means: the release marked latest, else (as
        # GitHub does for a repo with releases) the highest published version.
        latest=""
        for f in "$RELSTATE"/latest/*; do
          [ -f "$f" ] && latest="$(basename "$f")"
        done
        if [ -z "$latest" ]; then
          for f in "$RELSTATE"/releases/*; do
            [ -f "$f" ] || continue
            t="$(basename "$f")"
            [ -f "$RELSTATE/published/$t" ] || continue
            latest="v$(printf '%s\n%s\n' "${latest#v}" "${t#v}" | sort -V | tail -1)"
          done
        fi
        [ -n "$latest" ] || { echo "gh: Not Found (HTTP 404)" >&2; exit 1; }
        echo "{\"tag_name\":\"$latest\"}";;
      */releases/[0-9]*)
        release_id="${path##*/}"
        tag="$(cat "$RELSTATE/release-ids/$release_id")"
        [ -f "$RELSTATE/releases/$tag" ] || exit 1
        if [ -f "$RELSTATE/api-$tag.json" ]; then
          cat "$RELSTATE/api-$tag.json"
        else
          python3 - "$tag" <<'PYASSETS'
import hashlib, json, os, sys
from pathlib import Path
state = Path(os.environ["RELSTATE"])
tag = sys.argv[1]
draft = not (state / "published" / tag).exists()
slug = "untagged-" + (state / "releases" / tag).read_text().strip() if draft else tag
assets = []
for name in (state / "assets" / tag).read_text().splitlines():
    assets.append({"name": name, "size": 2048, "state": "uploaded",
                   "digest": "sha256:" + hashlib.sha256(name.encode()).hexdigest(),
                   "browser_download_url": f"https://github.com/fake/repo/releases/download/{slug}/{name}"})
print(json.dumps({"tag_name": tag, "draft": draft, "html_url": f"https://github.com/fake/repo/releases/tag/{slug}",
                  "prerelease": (state / "prerelease" / tag).exists(), "assets": assets}))
PYASSETS
        fi;;
      *)
        tag="${path##*/}"
        if [ -f "$RELSTATE/releases/$tag" ] && [ -f "$RELSTATE/published/$tag" ]; then
          echo "{\"tag_name\":\"$tag\"}"
        else
          echo "gh: Not Found (HTTP 404)" >&2; exit 1
        fi;;
    esac;;
  release)
    sub="$1"; shift || true
    case "$sub" in
      create)
        tag="$1"; shift || true
        [ -f "$RELSTATE/releases/$tag" ] && { echo "422 already_exists" >&2; exit 1; }
        case " $* " in *" --verify-tag "*) ;; *) echo "gh: --verify-tag missing" >&2; exit 1;; esac
        case " $* " in *" --draft "*) ;; *) echo "gh: --draft missing" >&2; exit 1;; esac
        shopt -s nullglob
        ids=("$RELSTATE"/release-ids/*)
        release_id=$((1000 + ${#ids[@]}))
        printf '%s\n' "$release_id" > "$RELSTATE/releases/$tag"
        printf '%s\n' "$tag" > "$RELSTATE/release-ids/$release_id"
        case " $* " in *" --prerelease "*) touch "$RELSTATE/prerelease/$tag";; esac
        echo "created draft $tag";;
      upload)
        tag="$1"; shift || true
        [ -f "$RELSTATE/releases/$tag" ] || { echo "gh: no such release" >&2; exit 1; }
        for f in "$@"; do [ "$f" = "--clobber" ] && continue
          echo "$(basename "$f")" >> "$RELSTATE/assets/$tag"; done;;
      view)
        tag="$1"; shift || true
        [ -f "$RELSTATE/releases/$tag" ] || { echo "gh: not found" >&2; exit 1; }
        json=""
        while [ $# -gt 0 ]; do [ "$1" = "--json" ] && { json="$2"; shift; }; shift; done
        if [ -n "$json" ]; then
          # Real gh rejects fields it does not know; a permissive stub hid an
          # `--json ...,isLatest` in the closing summary, which failed the live
          # publish job AFTER it had already published. Same lesson as the
          # draft-404 above: model the tool, not the happy path.
          for f in ${json//,/ }; do
            case "$f" in
              assets) ;;
              tagName|isDraft|isPrerelease|isImmutable|name|url|apiUrl|id|\
author|body|createdAt|publishedAt|tarballUrl|zipballUrl|targetCommitish|uploadUrl) ;;
              *) echo "Unknown JSON field: \"$f\"" >&2
                 echo "  (the real gh lists the fields it accepts)" >&2
                 exit 1;;
            esac
          done
        fi
        case "$json" in *assets*) cat "$RELSTATE/assets/$tag" 2>/dev/null || true;;
          apiUrl) echo "https://api.github.com/repos/fake/repo/releases/$(cat "$RELSTATE/releases/$tag")";;
          id) echo "RE_fixture_node_id";;
          *) echo "{\"tagName\":\"$tag\"}";; esac;;
      list)
        # Mirrors `--json tagName,isDraft --jq 'select(.isDraft == false)'`.
        json=""
        while [ $# -gt 0 ]; do [ "$1" = "--json" ] && { json="$2"; shift; }; shift; done
        if [ -n "$json" ]; then
          for f in ${json//,/ }; do
            case "$f" in
              tagName|isDraft|isLatest|isPrerelease|isImmutable|name|createdAt|publishedAt) ;;
              *) echo "Unknown JSON field: \"$f\"" >&2; exit 1;;
            esac
          done
        fi
        for f in "$RELSTATE"/releases/*; do
          [ -f "$f" ] || continue
          t="$(basename "$f")"
          [ -f "$RELSTATE/published/$t" ] && echo "$t"
        done
        ;;
      edit)
        tag="$1"; shift || true
        [ -f "$RELSTATE/releases/$tag" ] || { echo "gh: not found" >&2; exit 1; }
        case " $* " in *" --draft=false "*) touch "$RELSTATE/published/$tag";; esac
        case " $* " in *" --draft=true "*) rm -f "$RELSTATE/published/$tag";; esac
        # --prerelease is what keeps a beta out of /releases/latest.
        case " $* " in *" --prerelease "*) touch "$RELSTATE/prerelease/$tag";; esac
        case " $* " in *" --prerelease=false "*) rm -f "$RELSTATE/prerelease/$tag";; esac
        case " $* " in *" --latest "*) touch "$RELSTATE/latest/$tag";; esac;;
      *) echo "gh-stub: unhandled release $sub" >&2; exit 1;;
    esac;;
  *) echo "gh-stub: unhandled $cmd" >&2; exit 1;;
esac
'''

GIT_STUB = r'''#!/usr/bin/env bash
set -euo pipefail
if [ "${1:-}" = push ] && [[ " $* " == *":refs/tags/"* ]] && [ -n "${TAG_PUSH_FAULT:-}" ]; then
  attempts=0
  [ ! -f "$RELSTATE/tag-attempts" ] || read -r attempts < "$RELSTATE/tag-attempts"
  attempts=$((attempts + 1))
  echo "$attempts" > "$RELSTATE/tag-attempts"
  printf '%s\n' "$*" >> "$RELSTATE/tag-attempt-refs"
  case "$TAG_PUSH_FAULT" in
    transient)
      if [ "$attempts" -le 2 ]; then
        echo "remote: fatal: unable to rename temporary '*.pack' file" >&2
        echo "! [remote rejected] release -> tag (missing necessary objects)" >&2
        exit 1
      fi;;
    lost-response)
      if [ "$attempts" -eq 1 ]; then
        "$REAL_GIT" "$@"
        echo "fatal: the remote end hung up unexpectedly" >&2
        exit 1
      fi;;
    exhausted)
      echo "remote: fatal: unable to rename temporary '*.pack' file" >&2
      exit 1;;
    denied)
      echo "remote: Permission denied" >&2
      exit 1;;
  esac
fi
exec "$REAL_GIT" "$@"
'''


class Sim:
    """A throwaway git repo + gh stand-in that can run the workflow's steps."""

    def __init__(self) -> None:
        self.real_git = shutil.which("git")
        assert self.real_git, "git is required for release workflow checks"
        self.dir = Path(tempfile.mkdtemp(prefix="cubeon-release-pipeline-"))
        self.origin = self.dir / "origin.git"
        self.work = self.dir / "work"
        self.state = self.dir / "state"
        self.bin = self.dir / "bin"
        self.home = self.dir / "home"
        self.log = self.dir / "last.log"
        for d in (self.state / "releases", self.state / "release-ids", self.state / "published",
                  self.state / "prerelease",
                  self.state / "assets", self.state / "latest", self.bin, self.home):
            d.mkdir(parents=True, exist_ok=True)
        # Copy only the release tool and its shared filename contract.
        (self.work / "tools").mkdir(parents=True, exist_ok=True)
        shutil.copy2(TOOLS / "release_version.py",
                     self.work / "tools" / "release_version.py")
        (self.work / "cubeon").mkdir()
        (self.work / "cubeon" / "updater.py").write_text(
            re.sub(r'^APP_VERSION = "[^"]+"', 'APP_VERSION = "1.1.2"',
                   (REPO / "cubeon/updater.py").read_text(), flags=re.MULTILINE),
            encoding="utf-8")
        (self.work / "web").mkdir()
        (self.work / "web" / "index.html").write_text(
            '<p class="meta">v1.1.2 &middot; Installer</p>\n'
            '<p class="hero-note">v1.1.2 &middot; Free</p>\n', encoding="utf-8")
        (self.work / "web" / "download.html").write_text(
            "<span>Version 1.1.2 &middot; Installer</span>\n"
            "<span>Version 1.1.2 &middot; Single file</span>\n", encoding="utf-8")
        gh = self.bin / "gh"
        gh.write_text(GH_STUB, encoding="utf-8")
        gh.chmod(gh.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)
        git = self.bin / "git"
        git.write_text(GIT_STUB, encoding="utf-8")
        git.chmod(0o755)
        # Exercise the real retry loop without spending its backoff time.
        sleep = self.bin / "sleep"
        sleep.write_text('#!/usr/bin/env bash\nprintf "%s\\n" "$1" >> "$RELSTATE/tag-backoffs"\n',
                         encoding="utf-8")
        sleep.chmod(0o755)

        self.git("init", "--bare", "-q", str(self.origin), cwd=self.dir)
        self.git("init", "-q", "-b", "main", cwd=self.work)
        self.git("add", "-A", cwd=self.work)
        self.git("commit", "-qm", "init", cwd=self.work)
        self.git("tag", "v1.1.2", cwd=self.work)
        self.git("remote", "add", "origin", str(self.origin), cwd=self.work)
        self.git("push", "-q", "origin", "HEAD:refs/heads/main", "--tags", cwd=self.work)

    def git(self, *args, cwd=None) -> str:
        # env= on purpose: the sandbox HOME keeps a developer's global git
        # config (identity, hooks, commit signing) out of this, and the
        # GIT_AUTHOR/GIT_COMMITTER pair below is what lets the very first
        # `git commit` work on a fresh CI runner, which has NO identity
        # configured at all (that is exactly how this test first failed there).
        return subprocess.run(["git", "-C", str(cwd or self.work), *args],
                              capture_output=True, text=True, check=True,
                              env=self.env()).stdout.strip()

    def git_ok(self, *args, cwd=None) -> bool:
        return subprocess.run(["git", "-C", str(cwd or self.work), *args],
                              capture_output=True, text=True,
                              env=self.env()).returncode == 0

    def env(self) -> dict:
        env = dict(os.environ)
        env.update({
            "PATH": f"{self.bin}:{env.get('PATH', '')}",
            "HOME": str(self.home),
            "GH_TOKEN": "fake",
            "CHANNEL": "beta",
            "REAL_GIT": self.real_git,
            "RELSTATE": str(self.state),
            "GITHUB_REPOSITORY": "fake/repo",
            "GITHUB_OUTPUT": str(self.dir / "gh_output"),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "test", "GIT_AUTHOR_EMAIL": "t@t",
            "GIT_COMMITTER_NAME": "test", "GIT_COMMITTER_EMAIL": "t@t",
        })
        return env

    def push(self, message: str) -> str:
        """A new commit on main, as a maintainer would push. Returns its sha."""
        (self.work / "note.txt").open("a", encoding="utf-8").write(message + "\n")
        self.git("add", "-A", cwd=self.work)
        self.git("commit", "-qm", message, cwd=self.work)
        self.git("push", "-q", "origin", "HEAD:refs/heads/main", cwd=self.work)
        return self.git("rev-parse", "HEAD", cwd=self.work)

    def run_step(self, script: str, ref: str, sha: str = "", **extra) -> int:
        """Run an extracted `run:` body the way the workflow does."""
        step = self.dir / "step.sh"
        step.write_text(script, encoding="utf-8")
        env = self.env()
        env["GITHUB_REF"] = ref
        env["GITHUB_REF_NAME"] = ref.split("/", 2)[-1]
        env["GITHUB_SHA"] = sha or self.git("rev-parse", "HEAD")
        env.update({k: str(v) for k, v in extra.items()})
        (self.dir / "gh_output").write_text("", encoding="utf-8")
        proc = subprocess.run(["bash", str(step)], cwd=self.work, env=env,
                              capture_output=True, text=True)
        self.log.write_text(proc.stdout + proc.stderr, encoding="utf-8")
        return proc.returncode

    def released(self, version: str) -> str:
        """The version printed by the last run's output block."""
        m = re.search(r"^version=([0-9.]+)$", (self.dir / "gh_output").read_text(),
                      re.MULTILINE)
        return m.group(1) if m else ""

    def has(self, kind: str, tag: str) -> bool:
        return (self.state / kind / tag).exists()

    def tags(self) -> list[str]:
        out = self.git("tag", "-l", cwd=self.origin)
        return [t for t in out.splitlines() if t]

    def cleanup(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)


RELEASE_STEP = extract_run("Decide the version, stamp it, tag it, open the draft")
VERIFY_STEP = extract_run("Verify every asset landed")
PUBLISH_STEP = extract_run("Publish")

section("the release job looks drafts up the way that actually works")
def _code(step: str) -> str:
    """The step's shell, comments stripped - a comment ABOUT the trap must not
    count as the trap."""
    return "\n".join(l for l in step.splitlines() if not l.lstrip().startswith("#"))


check("`gh release view`, never the tags API "
      "(releases/tags/<tag> 404s for a draft - that broke the first real run)",
      "releases/tags/" not in _code(RELEASE_STEP)
      and _code(RELEASE_STEP).count("gh release view") >= 2)
check("and the uploads it hands off to can see a draft too (same lookup)",
      "releases/tags/" not in _code(VERIFY_STEP))

sim = Sim()
try:
    section("1. a push to main releases the next version")
    first = sim.push("feature one")
    rc = sim.run_step(RELEASE_STEP, "refs/heads/main", first)
    check("the step succeeds", rc == 0, sim.log.read_text()[-600:])
    check("released 1.1.3 (APP_VERSION 1.1.2 was already tagged)",
          sim.released("") == "1.1.3", sim.log.read_text()[-400:])
    check("stamped APP_VERSION in the tree",
          'APP_VERSION = "1.1.3"' in (sim.work / "cubeon" / "updater.py").read_text())
    check("committed the bump back with [skip ci]",
          sim.git("log", "-1", "--pretty=%s") == "release: v1.1.3 [skip ci]")
    check("the tag points at that bump commit, not at the pushed one",
          sim.git("rev-parse", "v1.1.3^{commit}", cwd=sim.origin)
          == sim.git("rev-parse", "HEAD"))
    check("the bump commit's parent is the pushed commit",
          sim.git("rev-parse", "HEAD^") == first)
    check("the release is a DRAFT until publish", not sim.has("published", "v1.1.3"))
    # 1.1.3 is a BETA (patch != 0): the site advertises the last STABLE
    # (/releases/latest excludes prereleases), so it must not move. The stable
    # case is section 6b.
    check("a beta leaves the site on the last stable",
          (sim.work / "web" / "index.html").read_text().count("v1.1.2") == 2
          and "v1.1.3" not in (sim.work / "web" / "index.html").read_text())
    check("the tag name matches the version the app now reports (updater contract)",
          sim.git("rev-parse", "v1.1.3^{commit}", cwd=sim.origin)
          == sim.git("rev-parse", "HEAD"))

    section("2. a RE-RUN of the same push reuses its version")
    n = len(sim.tags())
    rc = sim.run_step(RELEASE_STEP, "refs/heads/main", first)   # same GITHUB_SHA
    check("the step succeeds", rc == 0, sim.log.read_text()[-400:])
    check("reused 1.1.3", sim.released("") == "1.1.3", sim.log.read_text()[-400:])
    check("minted no second tag", len(sim.tags()) == n, str(sim.tags()))
    check("printed why", "already covers" in sim.log.read_text())

    section("2b. re-running an ALREADY PUBLISHED release re-drafts it for the re-upload")
    (sim.state / "published" / "v1.1.3").touch()      # as if `publish` had run
    rc = sim.run_step(RELEASE_STEP, "refs/heads/main", first)
    check("the step succeeds", rc == 0, sim.log.read_text()[-400:])
    check("back to draft while assets are replaced (--clobber deletes first)",
          not sim.has("published", "v1.1.3"))
    check("still no extra tag", len(sim.tags()) == n, str(sim.tags()))
    (sim.state / "published" / "v1.1.3").touch()      # publish would re-publish

    section("3. the next push bumps the patch")
    sim.push("feature two")
    rc = sim.run_step(RELEASE_STEP, "refs/heads/main")
    check("the step succeeds", rc == 0, sim.log.read_text()[-400:])
    check("released 1.1.4", sim.released("") == "1.1.4", sim.log.read_text()[-400:])

    section("4. losing the tag race bumps past the winner")
    # Another run published v1.1.4 pointing somewhere else while we were queued.
    sim.git("fetch", "-q", "origin", "--tags", "--force")
    sim.git("tag", "-d", "v1.1.4")
    stolen = sim.git("rev-parse", "HEAD~1")
    sim.git("update-ref", "refs/tags/v1.1.4", stolen, cwd=sim.origin)
    sim.push("raced")
    rc = sim.run_step(RELEASE_STEP, "refs/heads/main")
    check("the step succeeds", rc == 0, sim.log.read_text()[-400:])
    check("released 1.1.5 instead of clobbering v1.1.4",
          sim.released("") == "1.1.5", sim.log.read_text()[-400:])
    check("v1.1.4 was left alone",
          sim.git("rev-parse", "v1.1.4^{commit}", cwd=sim.origin) == stolen)

    section("5. an unusable APP_VERSION aborts the release")
    (sim.work / "cubeon" / "updater.py").write_text(
        'APP_VERSION = "oops"\n', encoding="utf-8")
    sim.git("add", "-A"); sim.git("commit", "-qm", "bad version")
    n = len(sim.tags())
    rc = sim.run_step(RELEASE_STEP, "refs/heads/main", sim.git("rev-parse", "HEAD"))
    check("the step fails loudly", rc != 0, sim.log.read_text()[-300:])
    check("and tagged nothing", len(sim.tags()) == n, str(sim.tags()))
    sim.git("reset", "-q", "--hard", "HEAD~1")
    sim.git("push", "-q", "-f", "origin", "HEAD:refs/heads/main")

    section("6. a human tag push is released verbatim")
    sim.git("tag", "v1.5.0")
    sim.git("push", "-q", "origin", "refs/tags/v1.5.0")
    rc = sim.run_step(RELEASE_STEP, "refs/tags/v1.5.0")
    check("the step succeeds", rc == 0, sim.log.read_text()[-400:])
    check("released the tag as-is", sim.released("") == "1.5.0", sim.log.read_text()[-400:])
    check("stamped the tree to match the tag",
          'APP_VERSION = "1.5.0"' in (sim.work / "cubeon" / "updater.py").read_text())

    section("6b. a STABLE release leaves website files to the web repository")
    sim.git("tag", "v1.6.0")
    sim.git("push", "-q", "origin", "refs/tags/v1.6.0")
    rc = sim.run_step(RELEASE_STEP, "refs/tags/v1.6.0")
    check("the step succeeds", rc == 0, sim.log.read_text()[-400:])
    check("released 1.6.0", sim.released("") == "1.6.0", sim.log.read_text()[-400:])
    check("the launcher stamp does not touch website files",
          (sim.work / "web" / "index.html").read_text().count("v1.1.2") == 2
          and "v1.6.0" not in (sim.work / "web" / "index.html").read_text(),
          (sim.work / "web" / "index.html").read_text())

    section("7. publish refuses an incomplete release")
    previously_published = sim.has("published", "v1.1.3")
    PACKAGES = ["Cubeon-1.1.3-Windows-x64-Setup.exe",
                "Cubeon-1.1.3-Linux-x86_64.AppImage", "Cubeon-1.1.3-Linux-x86_64-Setup.sh",
                "Cubeon-1.1.3-macOS-arm64.zip", "Cubeon-1.1.3-macOS-x64.zip",
                "Cubeon-1.1.3-macOS-arm64.dmg", "Cubeon-1.1.3-macOS-x64.dmg"]
    BLOCKMAPS = [name + ".blockmap.json" for name in PACKAGES[:2]]
    COMPLETE = PACKAGES + BLOCKMAPS
    (sim.state / "assets" / "v1.1.3").write_text(
        "Cubeon-macOS.zip\n", encoding="utf-8")
    rc = sim.run_step(VERIFY_STEP, "refs/heads/main", TAG="v1.1.3")
    check("missing platforms fail the job", rc != 0)
    (sim.state / "assets" / "v1.1.3").write_text(
        "\n".join(COMPLETE) + "\n", encoding="utf-8")
    rc = sim.run_step(VERIFY_STEP, "refs/heads/main", TAG="v1.1.3")
    check("a complete release passes", rc == 0, sim.log.read_text()[-400:])
    manifest = json.loads((sim.work / "dist/update-1.1.3.json").read_text())
    check("one versioned manifest covers every Windows/Linux/Mac asset",
          manifest["version"] == "1.1.3" and manifest["channel"] == "beta"
          and {asset["name"] for asset in manifest["assets"].values()} == set(PACKAGES)
          and all(len(asset["sha256"]) == 64 and asset["size"] == 2048
                  and "/v1.1.3/" in asset["url"] for asset in manifest["assets"].values()))
    check("both incremental block maps are verified and recorded",
          {asset["name"] for asset in manifest["blockmaps"].values()} == set(BLOCKMAPS))
    check("the verified manifest is attached to the draft",
          "update-1.1.3.json" in (sim.state / "assets/v1.1.3").read_text().splitlines())
    for missing in COMPLETE:
        (sim.state / "assets" / "v1.1.3").write_text(
            "\n".join(asset for asset in COMPLETE if asset != missing) + "\n", encoding="utf-8")
        check(f"publish refuses missing {missing}",
              sim.run_step(VERIFY_STEP, "refs/heads/main", TAG="v1.1.3") != 0)
    # Another version must not satisfy this release's required asset.
    (sim.state / "assets" / "v1.1.3").write_text(
        "\n".join(COMPLETE[:-1]) + "\n" + COMPLETE[-1].replace("1.1.3", "1.1.2") + "\n", encoding="utf-8")
    check("a stale versioned asset does not satisfy this release",
          sim.run_step(VERIFY_STEP, "refs/heads/main", TAG="v1.1.3") != 0)

    release = json.loads((sim.work / "build/release-assets.json").read_text())
    release["assets"][-1]["name"] = COMPLETE[-1]
    release["assets"][-1]["browser_download_url"] = f"https://github.com/fake/repo/releases/download/v1.1.3/{COMPLETE[-1]}"
    for field, value in (("digest", None), ("digest", "sha256:bad"), ("size", 0),
                         ("state", "new"), ("browser_download_url", "https://example.org/file")):
        malformed = json.loads(json.dumps(release))
        malformed["assets"][0][field] = value
        override = sim.state / "api-v1.1.3.json"
        override.write_text(json.dumps(malformed))
        check(f"manifest rejects invalid {field}={value!r}",
              sim.run_step(VERIFY_STEP, "refs/heads/main", TAG="v1.1.3") != 0)
    override.unlink()
    for label, malformed in (("wrong tag", dict(release, tag_name="v1.1.2")),
                             ("wrong channel", dict(release, prerelease=False)),
                             ("duplicate installer", dict(release, assets=release["assets"] + release["assets"][:1]))):
        override.write_text(json.dumps(malformed))
        check(f"manifest rejects {label}", sim.run_step(VERIFY_STEP, "refs/heads/main", TAG="v1.1.3") != 0)
    override.unlink()
    draft = dict(release, draft=True, html_url="https://github.com/fake/repo/releases/tag/untagged-fixture")
    draft["assets"] = [dict(asset, browser_download_url=asset["browser_download_url"].replace("/v1.1.3/", "/untagged-fixture/"))
                       for asset in release["assets"]]
    override.write_text(json.dumps(draft))
    check("GitHub's trusted temporary draft URLs generate final tagged download URLs",
          sim.run_step(VERIFY_STEP, "refs/heads/main", TAG="v1.1.3") == 0
          and all("/v1.1.3/" in asset["url"] and "untagged" not in asset["url"]
                  for asset in json.loads((sim.work / "dist/update-1.1.3.json").read_text())["assets"].values()))
    for label, malformed in (("foreign draft URL", dict(draft, html_url="https://github.com/foreign/repo/releases/tag/untagged-fixture")),
                             ("another draft slug", dict(draft, html_url="https://github.com/fake/repo/releases/tag/untagged-other")),
                             ("draft URLs on a public release", dict(draft, draft=False))):
        override.write_text(json.dumps(malformed))
        check(f"manifest rejects {label}", sim.run_step(VERIFY_STEP, "refs/heads/main", TAG="v1.1.3") != 0)
    override.unlink()
    override.write_text(json.dumps(dict(release, prerelease=False)))
    check("stable releases also generate and attach the combined manifest",
          sim.run_step(VERIFY_STEP, "refs/heads/main", TAG="v1.1.3", CHANNEL="stable") == 0
          and json.loads((sim.work / "dist/update-1.1.3.json").read_text())["channel"] == "stable")
    override.unlink()
    check("asset verification leaves publication state unchanged",
          sim.has("published", "v1.1.3") == previously_published)

    section("8. publish only moves `latest` forwards")
    # A newer release is already public (the normal case when re-running an
    # older failed build): publishing the older one must not drag `latest` back.
    (sim.state / "published" / "v1.1.5").touch()
    env = sim.env()
    # CHANNEL is one of the workflow's outputs (tools/release_version.py
    # channel). This first run is the STABLE branch on purpose: latest-forward
    # only exists there. The beta branch is checked separately below.
    env.update({"TAG": "v1.1.3", "CHANNEL": "stable",
                "GITHUB_REF": "refs/heads/main"})
    (sim.state / "assets" / "v1.1.3").write_text("\n".join(COMPLETE) + "\n",
                                                 encoding="utf-8")
    step = sim.dir / "step.sh"
    step.write_text(PUBLISH_STEP, encoding="utf-8")
    # The exit code matters: the live run PUBLISHED the release and then failed
    # the job on its last line (a gh --json field that does not exist), so a
    # step that publishes and then errors must not pass here either.
    rc = subprocess.run(["bash", str(step)], cwd=sim.work, env=env,
                        capture_output=True, text=True)
    check("the publish step exits 0", rc.returncode == 0,
          detail=rc.stderr.strip() or rc.stdout.strip())
    check("an older release is published, but not as Latest",
          sim.has("published", "v1.1.3") and not sim.has("latest", "v1.1.3"))
    check("the public release kept `latest`",
          not sim.has("latest", "v1.1.3"))

    section("8b. a BETA is published as a prerelease and never as Latest")
    (sim.state / "assets" / "v1.5.0").write_text(
        "\n".join(name.replace("1.1.3", "1.5.0") for name in COMPLETE) + "\n", encoding="utf-8")
    env["TAG"] = "v1.5.0"
    env["CHANNEL"] = "beta"
    rc = subprocess.run(["bash", str(step)], cwd=sim.work, env=env,
                        capture_output=True, text=True)
    check("the publish step exits 0 for a beta",
          rc.returncode == 0, detail=rc.stderr.strip() or rc.stdout.strip())
    check("the beta is public, marked prerelease, and not Latest",
          sim.has("published", "v1.5.0") and sim.has("prerelease", "v1.5.0")
          and not sim.has("latest", "v1.5.0"))

    section("8c. a STABLE ahead of the public one does become Latest")
    env["CHANNEL"] = "stable"
    rc = subprocess.run(["bash", str(step)], cwd=sim.work, env=env,
                        capture_output=True, text=True)
    check("the publish step exits 0 when it publishes as Latest",
          rc.returncode == 0, detail=rc.stderr.strip() or rc.stdout.strip())
    check("a version ahead of the public one does become Latest",
          sim.has("published", "v1.5.0") and sim.has("latest", "v1.5.0"))
    check("stable publication clears a previous prerelease flag",
          not sim.has("prerelease", "v1.5.0"))
finally:
    sim.cleanup()

section("9. GitHub tag-write failures do not change the reserved version")
for fault, expected_attempts, succeeds in (
        ("transient", 3, True), ("lost-response", 1, True),
        ("exhausted", 5, False), ("denied", 1, False)):
    sim = Sim()
    try:
        pushed = sim.push("tag-write regression")
        rc = sim.run_step(RELEASE_STEP, "refs/heads/main", pushed, TAG_PUSH_FAULT=fault)
        log = sim.log.read_text()
        check(f"{fault}: expected workflow outcome", (rc == 0) == succeeds, log[-600:])
        check(f"{fault}: bounded tag write attempts",
              int((sim.state / "tag-attempts").read_text()) == expected_attempts)
        refs = (sim.state / "tag-attempt-refs").read_text().splitlines()
        check(f"{fault}: every attempt uses the same tag and commit", len(set(refs)) == 1)
        check(f"{fault}: no version skipped or unrelated tag changed",
              sim.tags() == (["v1.1.2", "v1.1.3"] if succeeds else ["v1.1.2"]))
        if succeeds:
            check(f"{fault}: tag targets the stamped source commit",
                  sim.released("") == "1.1.3"
                  and sim.git("rev-parse", "v1.1.3^{commit}", cwd=sim.origin)
                  == sim.git("rev-parse", "HEAD"))
        else:
            check(f"{fault}: no draft opened after failure", not sim.has("releases", "v1.1.3"))
        if fault == "exhausted":
            check("exhausted: retries use bounded exponential backoff",
                  (sim.state / "tag-backoffs").read_text().splitlines() == ["1", "2", "4", "8"])
    finally:
        sim.cleanup()

print()
if failed:
    print(f"RESULT: {failed} FAILED, {passed} passed")
    sys.exit(1)
print(f"RESULT: {passed} passed, 0 failed")
