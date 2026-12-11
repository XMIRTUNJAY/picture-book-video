#!/usr/bin/env python3
"""Render a picture-book film on GitHub Actions and fetch it locally.

One command for any book whose project folder follows the bundle contract
(plan.json with sid + blocks[], hf/index.html built HyperFrames project,
audio/mix.wav):

    # daily use (Learn Marathi / Dhyana / any channel):
    python tools/gh_render.py render --source <project_dir> [--name <slug>] [--dest <mp4>]

    # finish a run that was dispatched some other way:
    python tools/gh_render.py finish --run <run_id> --book <slug> --dest <mp4>

    # purge GitHub artifact storage (frees Actions artifact quota):
    python tools/gh_render.py cleanup [--run <run_id>]

    # recent runs:
    python tools/gh_render.py status

Flow: sync project into this repo -> commit/push -> dispatch
.github/workflows/render.yml -> wait -> download final artifact ->
ffprobe-verify duration/streams vs plan.json -> delete ALL artifacts
of the run (segments + final) so GitHub storage stays at zero.
Use --dry-run to print every action without executing it.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
WORKFLOW = "render.yml"
IGNORE = shutil.ignore_patterns(".hyperframes", "out", "__pycache__",
                                "check.json", "story_check.json")


def run(cmd, *, dry=False, check=True, capture=True):
    label = " ".join(str(c) for c in cmd)
    print(f"$ {label}", flush=True)
    if dry:
        return subprocess.CompletedProcess(cmd, 0, "", "")
    r = subprocess.run([str(c) for c in cmd], cwd=str(REPO),
                       capture_output=capture, text=True)
    if capture and r.stdout.strip():
        print(r.stdout.rstrip())
    if check and r.returncode != 0:
        if r.stderr.strip():
            print(r.stderr.rstrip(), file=sys.stderr)
        raise SystemExit(f"command failed ({r.returncode}): {label}")
    return r


def repo_slug(dry=False) -> str:
    if dry:
        return "OWNER/REPO"
    r = run(["gh", "repo", "view", "--json", "nameWithOwner",
             "-q", ".nameWithOwner"])
    return r.stdout.strip()


def load_plan(project_dir: Path) -> dict:
    p = project_dir / "plan.json"
    if not p.exists():
        raise SystemExit(f"missing plan.json in {project_dir}")
    return json.loads(p.read_text(encoding="utf-8"))


def sync_project(source: Path, name: str, dry=False) -> dict:
    """Copy a built project (hf + plan + mix.wav) into the bundle."""
    for req in ("plan.json", "hf/index.html", "audio/mix.wav"):
        if not (source / req).exists():
            raise SystemExit(f"missing {req} under {source}")
    plan = load_plan(source)
    dest = REPO / name
    print(f"sync {source} -> {dest} (sid {plan.get('sid')})")
    if dry:
        print(f"DRY copytree {source / 'hf'} -> {dest / 'hf'}")
        print(f"DRY copy plan.json, audio/mix.wav -> {dest}")
        return plan
    dest_hf = dest / "hf"
    if dest_hf.exists():
        shutil.rmtree(dest_hf)
    shutil.copytree(source / "hf", dest_hf, ignore=IGNORE)
    (dest / "audio").mkdir(parents=True, exist_ok=True)
    shutil.copy2(source / "plan.json", dest / "plan.json")
    shutil.copy2(source / "audio" / "mix.wav", dest / "audio" / "mix.wav")
    return plan


def git_sync(name: str, dry=False) -> None:
    if dry:
        print(f"DRY git add {name} tools .github && commit && push")
        return
    run(["git", "config", "http.postBuffer", "524288000"])
    run(["git", "add", "-A", "--", name, "tools", ".github"])
    diff = run(["git", "diff", "--cached", "--quiet"], check=False)
    if diff.returncode == 0:
        print("nothing to commit")
        return
    run(["git", "commit", "-m", f"Sync {name} bundle for GH render"])
    for attempt in range(3):
        r = run(["git", "push"], check=False)
        if r.returncode == 0:
            return
        print(f"push failed (attempt {attempt + 1}/3), retrying...")
        time.sleep(10 * (attempt + 1))
    raise SystemExit("git push failed after 3 attempts")


def dispatch(book: str, dry=False) -> int:
    if dry:
        print(f"DRY gh workflow run {WORKFLOW} -f book={book}")
        return 0
    r = run(["gh", "workflow", "run", WORKFLOW, "-f", f"book={book}"])
    m = re.search(r"/runs/(\d+)", r.stdout + r.stderr)
    if not m:
        raise SystemExit("could not parse run id from gh workflow run output")
    run_id = int(m.group(1))
    print(f"dispatched run {run_id} for book={book}")
    return run_id


def wait_run(run_id: int, poll: int, dry=False) -> None:
    if dry:
        print(f"DRY wait for run {run_id} (poll every {poll}s)")
        return
    failures = 0
    while True:
        r = run(["gh", "run", "view", str(run_id), "--json",
                 "status,conclusion"], check=False)
        if r.returncode != 0:
            failures += 1
            if failures > 10:
                raise SystemExit(f"run {run_id}: gh api failed {failures} times in a row")
            print(f"poll failed ({failures}/10), retrying in {poll}s...")
            time.sleep(poll)
            continue
        failures = 0
        data = json.loads(r.stdout or "{}")
        state = f"{data.get('status', '?')}/{(data.get('conclusion') or '-')}"
        print(f"run {run_id}: {state}", flush=True)
        status, _, conclusion = state.partition("/")
        if status == "completed":
            if conclusion != "success":
                raise SystemExit(f"run {run_id} finished: {conclusion}")
            return
        time.sleep(poll)


def find_ffprobe() -> str | None:
    for c in (shutil.which("ffprobe"),
              r"C:\Users\kumar\anaconda3\Library\bin\ffprobe.exe",
              "/usr/bin/ffprobe"):
        if c and Path(c).exists():
            return c
    return None


def verify_mp4(mp4: Path, plan: dict) -> None:
    ffprobe = find_ffprobe()
    if not ffprobe:
        print("WARNING: ffprobe not found, skipping stream verification")
        return
    r = subprocess.run([ffprobe, "-v", "error", "-show_entries",
                        "format=duration,size", "-show_entries",
                        "stream=codec_type,codec_name",
                        "-of", "json", str(mp4)],
                       capture_output=True, text=True, check=True)
    info = json.loads(r.stdout)
    dur = float(info["format"]["duration"])
    codecs = {(s.get("codec_type"), s.get("codec_name"))
              for s in info.get("streams", [])}
    expect = float(plan.get("seconds", 0))
    print(f"verify: duration={dur:.3f}s size={mp4.stat().st_size} streams={sorted(codecs)}")
    if ("video", "h264") not in codecs or ("audio", "aac") not in codecs:
        raise SystemExit(f"missing h264/aac streams: {sorted(codecs)}")
    if expect and abs(dur - expect) > 2.0:
        raise SystemExit(f"duration {dur:.2f}s vs plan {expect:.2f}s differs by >2s")


def delete_artifact(slug: str, artifact_id, name: str, dry=False) -> None:
    print(f"delete artifact {artifact_id} ({name})")
    if not dry:
        run(["gh", "api", "-X", "DELETE",
             f"repos/{slug}/actions/artifacts/{artifact_id}"])


def cleanup_run_artifacts(run_id: int, dry=False) -> None:
    slug = repo_slug(dry)
    if dry:
        print(f"DRY list+delete all artifacts of run {run_id} on {slug}")
        return
    r = run(["gh", "api",
             f"repos/{slug}/actions/runs/{run_id}/artifacts",
             "--jq", ".artifacts[] | \"\\(.id) \\(.name)\""])
    n = 0
    for line in r.stdout.splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2:
            delete_artifact(slug, parts[0], parts[1])
            n += 1
    print(f"cleaned {n} artifact(s) from run {run_id}")


def cleanup_all_artifacts(dry=False) -> None:
    slug = repo_slug(dry)
    if dry:
        print(f"DRY list+delete ALL artifacts on {slug}")
        return
    r = run(["gh", "api", "--paginate",
             f"repos/{slug}/actions/artifacts",
             "--jq", ".artifacts[] | \"\\(.id) \\(.name)\""])
    n = 0
    for line in r.stdout.splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2:
            delete_artifact(slug, parts[0], parts[1])
            n += 1
    print(f"cleaned {n} artifact(s) repo-wide")


def finish(run_id: int, book: str, plan: dict, dest: Path,
           cleanup=True, dry=False) -> Path:
    sid = plan.get("sid", book)
    if not dest.name.lower().endswith(".mp4"):
        dest = dest / f"{sid}.mp4"
    print(f"finish run {run_id} book={book} sid={sid} -> {dest}")
    if dry:
        print(f"DRY gh run download {run_id} -n final-{book} -> tmp; verify; move to {dest}")
        if cleanup:
            print("DRY delete all artifacts of the run on GitHub")
        return dest
    tmp = Path(tempfile.mkdtemp(prefix=f"gh-render-{run_id}-"))
    saved = False
    try:
        run(["gh", "run", "download", str(run_id), "-n", f"final-{book}",
             "-D", str(tmp)])
        mp4s = sorted(tmp.rglob("*.mp4"))
        if not mp4s:
            raise SystemExit(f"no mp4 in final-{book} artifact (tmp={tmp})")
        mp4 = mp4s[0]
        verify_mp4(mp4, plan)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(mp4, dest)
        saved = True
        print(f"saved {dest} ({dest.stat().st_size / 1e6:.1f} MB)")
    finally:
        if saved:
            shutil.rmtree(tmp, ignore_errors=True)
        else:
            print(f"WARNING: download kept at {tmp} (copy failed)")
    if cleanup:
        cleanup_run_artifacts(run_id)
    return dest


def cmd_render(a) -> None:
    source = Path(a.source).resolve()
    name = a.name or source.name
    if a.no_sync:
        plan = load_plan(REPO / name)
    else:
        plan = sync_project(source, name, dry=a.dry_run)
    sid = plan.get("sid", name)
    dest = Path(a.dest) if a.dest else REPO / "downloads" / f"{sid}.mp4"
    if not a.no_sync:
        git_sync(name, dry=a.dry_run)
    run_id = dispatch(name, dry=a.dry_run)
    wait_run(run_id, a.poll, dry=a.dry_run)
    final = finish(run_id, name, plan, dest,
                   cleanup=not a.no_cleanup, dry=a.dry_run)
    print(f"DONE {final}")


def cmd_finish(a) -> None:
    plan = load_plan(REPO / a.book)
    dest = Path(a.dest) if a.dest else REPO / "downloads" / f"{plan.get('sid', a.book)}.mp4"
    final = finish(a.run, a.book, plan, dest,
                   cleanup=not a.no_cleanup, dry=a.dry_run)
    print(f"DONE {final}")


def cmd_cleanup(a) -> None:
    if a.run:
        cleanup_run_artifacts(a.run, dry=a.dry_run)
    else:
        cleanup_all_artifacts(dry=a.dry_run)


def cmd_status(a) -> None:
    r = run(["gh", "run", "list", "--workflow", WORKFLOW, "-L",
             str(a.limit), "--json",
             "databaseId,status,conclusion,displayTitle,createdAt"],
            dry=a.dry_run)
    if a.dry_run:
        return
    for row in json.loads(r.stdout or "[]"):
        print(f"{row['databaseId']}  {row['status']}/{row.get('conclusion') or '-'}"
              f"  {row['createdAt']}  {row['displayTitle']}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("render", help="sync, dispatch, wait, download, clean")
    p.add_argument("--source", required=True, help="project dir (plan.json + hf/ + audio/mix.wav)")
    p.add_argument("--name", help="bundle folder name (default: source folder name)")
    p.add_argument("--dest", help="final mp4 path (default: <repo>/downloads/<SID>.mp4)")
    p.add_argument("--no-sync", action="store_true", help="use bundle folder as-is")
    p.add_argument("--no-cleanup", action="store_true", help="keep GitHub artifacts")
    p.add_argument("--poll", type=int, default=60)
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(fn=cmd_render)

    p = sub.add_parser("finish", help="download+verify+clean an existing run")
    p.add_argument("--run", type=int, required=True)
    p.add_argument("--book", required=True)
    p.add_argument("--dest")
    p.add_argument("--no-cleanup", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(fn=cmd_finish)

    p = sub.add_parser("cleanup", help="delete artifacts (one run, or all)")
    p.add_argument("--run", type=int)
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(fn=cmd_cleanup)

    p = sub.add_parser("status", help="recent workflow runs")
    p.add_argument("--limit", type=int, default=10)
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(fn=cmd_status)

    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
