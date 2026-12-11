#!/usr/bin/env python3
"""Slice a built picture-book HyperFrames project into render segments.

A whole longform film (10+ min at 1080p24) exceeds GitHub Actions' 6h job
cap on 4-vCPU software-render runners, so each film is rendered as
parallel segments split at plan block boundaries, then concatenated
losslessly (ffmpeg -c copy) and muxed with the book's audio/mix.wav.

Segment rules (from plan.json block kinds):
  poems  (SID KAV-*): new segment at each card; intro/contents ride the
                      first segment, recap/cta ride the last.
  stories(SID GOS-*): new segment at each section divider; intro/contents
                      ride the first, recap/cta ride the last.

Usage:
  segment.py segments <book_dir>                  -> JSON [{id, book, dir}]
  segment.py make <book_dir> <seg_id> <out_dir>   -> builds <out_dir>/hf
  segment.py concat-list <book_dir> <segs_dir>    -> ffmpeg concat list
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
from pathlib import Path


def load_plan(book_dir: Path) -> dict:
    return json.loads((book_dir / "plan.json").read_text(encoding="utf-8"))


SEGMENT_SECONDS = 100.0  # greedy target for non-poem/story books


def segments_for(plan: dict) -> list[list[dict]]:
    sid = str(plan.get("sid", ""))
    if sid.startswith(("KAV", "GOS")):
        return _segments_by_unit(plan, poems=sid.startswith("KAV"))
    return _segments_greedy(plan, SEGMENT_SECONDS)


def _segments_by_unit(plan: dict, poems: bool) -> list[list[dict]]:
    segs: list[list[dict]] = []
    cur: list[dict] = []
    for b in plan["blocks"]:
        if b["kind"] in ("intro", "contents", "recap", "cta"):
            cur.append(b)
            continue
        starts_new = b["kind"] == "card" if poems else b["kind"] == "section"
        has_unit = any(x["kind"] not in ("intro", "contents") for x in cur)
        if starts_new and has_unit:
            segs.append(cur)
            cur = [b]
        else:
            cur.append(b)
    if cur:
        segs.append(cur)
    return segs


def _segments_greedy(plan: dict, target: float) -> list[list[dict]]:
    """Any other book (varnamala, dhyana, course...): pack blocks in
    order into ~target-second segments, cutting only at block edges."""
    segs: list[list[dict]] = []
    cur: list[dict] = []
    acc = 0.0
    for b in plan["blocks"]:
        if cur and acc >= target:
            segs.append(cur)
            cur, acc = [], 0.0
        cur.append(b)
        acc += float(b["seconds"])
    if cur:
        segs.append(cur)
    return segs


def seg_id(book: str, i: int) -> str:
    return f"{book}-{i:02d}"


def cmd_segments(book_dir: Path) -> None:
    book = book_dir.name
    plan = load_plan(book_dir)
    out = [{"id": seg_id(book, i), "book": book, "dir": book}
           for i in range(len(segments_for(plan)))]
    print(json.dumps(out))


def cmd_make(book_dir: Path, sid_seg: str, out_dir: Path) -> None:
    book = book_dir.name
    plan = load_plan(book_dir)
    segs = segments_for(plan)
    idx = int(sid_seg.rsplit("-", 1)[1])
    seg = segs[idx]
    src_hf = book_dir / "hf"
    dst_hf = out_dir / "hf"
    if dst_hf.exists():
        shutil.rmtree(dst_hf)
    shutil.copytree(src_hf, dst_hf,
                    ignore=shutil.ignore_patterns(".hyperframes", "out"))
    index = (src_hf / "index.html").read_text(encoding="utf-8")
    m = re.search(r'data-composition-id="([^"]+)"', index)
    comp_id = m.group(1) if m else f"{book}_full"
    sm = re.search(r"<style>.*?</style>", index, re.S)
    style = sm.group(0) if sm else ""
    offset = float(seg[0]["start"])
    total = round(sum(float(b["seconds"]) for b in seg), 3)
    lines = []
    for b in seg:
        src = (f"compositions/cards/{b['id']}.html"
               if b["kind"] in ("card", "moral")
               else f"compositions/blocks/{b['id']}.html")
        start = round(float(b["start"]) - offset, 3)
        lines.append(
            f'  <div id="scene-{b["id"]}" data-composition-id="{b["id"]}" '
            f'data-composition-src="{src}" data-start="{start:g}" '
            f'data-duration="{float(b["seconds"]):g}" data-track-index="0"></div>')
    html = f"""<!doctype html>
<html lang="mr">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=1920, height=1080" />
{style}
</head>
<body>
<div id="root" data-composition-id="{comp_id}" data-start="0"
     data-duration="{total:g}" data-fps="24"
     data-width="1920" data-height="1080" data-no-timeline>
{chr(10).join(lines)}
</div>
</body>
</html>
"""
    (dst_hf / "index.html").write_text(html, encoding="utf-8")
    print(f"segment {sid_seg}: {len(seg)} blocks, {total:g}s -> {dst_hf}")


def cmd_concat_list(book_dir: Path, segs_dir: Path) -> None:
    book = book_dir.name
    plan = load_plan(book_dir)
    root = segs_dir.resolve()
    for i in range(len(segments_for(plan))):
        print(f"file '{root / (seg_id(book, i) + '.mp4')}'")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("segments"); p.add_argument("book_dir", type=Path)
    p = sub.add_parser("make")
    p.add_argument("book_dir", type=Path); p.add_argument("seg_id")
    p.add_argument("out_dir", type=Path)
    p = sub.add_parser("concat-list")
    p.add_argument("book_dir", type=Path); p.add_argument("segs_dir", type=Path)
    a = ap.parse_args()
    if a.cmd == "segments":
        cmd_segments(a.book_dir)
    elif a.cmd == "make":
        cmd_make(a.book_dir, a.seg_id, a.out_dir)
    else:
        cmd_concat_list(a.book_dir, a.segs_dir)


if __name__ == "__main__":
    main()
