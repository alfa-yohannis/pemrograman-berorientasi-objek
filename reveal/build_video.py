#!/usr/bin/env python3
"""Headless reveal.js → narrated MP4 builder.

Pipeline (single pass per stage, no per-slide clip encoding):
  1. Read slide count from index.html and audio durations via ffprobe.
  2. Open the deck in headless Chromium at 1920x1080, navigate slide by
     slide with Reveal.slide(i), and screenshot the full viewport — that
     includes the deck-nav footer.
  3. Build two ffmpeg concat manifests:
       slides.ffconcat — each PNG with `duration <audio length>`.
       audio.ffconcat  — the source slide_NN.mp3 files in order.
  4. ffmpeg concat'd audio → single AAC narration track.
  5. ffmpeg concat'd slides + narration → final MP4 (tune=stillimage).

The deck's ?videoExport=1 flag (already handled in index.html) is used to
turn off transitions and audio autoplay during capture.

Usage:
  ~/venv/bin/python reveal/build_video.py \\
    --reveal-dir reveal/pertemuan_14 \\
    --target reveal/pertemuan_14/build/video
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path


_START = time.monotonic()


def log(msg: str) -> None:
    el = int(time.monotonic() - _START)
    print(f"[{el // 60:02d}:{el % 60:02d}] {msg}", flush=True)


def need_bin(name: str) -> None:
    if shutil.which(name) is None:
        sys.exit(f"[fatal] Required tool not found: {name}")


def ffprobe_duration(path: Path) -> float:
    out = subprocess.check_output([
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        str(path),
    ]).decode().strip()
    return float(out)


def slide_count(index_html: Path) -> int:
    html = index_html.read_text(encoding="utf-8")
    after_open = html.split('<div class="slides">', 1)[1]
    # Bound the slides block by the next sibling — the deck's footer nav.
    # If you ever rename that, fall back to counting all top-level sections.
    if '<nav class="deck-nav"' in after_open:
        slides_html = after_open.split('<nav class="deck-nav"', 1)[0]
    else:
        slides_html = after_open
    # Count only top-level <section> tags — those at the indent level of
    # the slides container. Nested <section>s for vertical slides are not
    # supported by this counter; add it if/when needed.
    return sum(
        1 for line in slides_html.splitlines()
        if line.lstrip().startswith("<section")
    )


# ---------------------------------------------------------------------------
# Stage A: capture per-slide frames
# ---------------------------------------------------------------------------


def stage_capture(index_html: Path, frames_dir: Path, count: int,
                  width: int, height: int, chrome_bin: str | None) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        sys.exit("[fatal] playwright not installed. Use ~/venv/bin/python.")

    shutil.rmtree(frames_dir, ignore_errors=True)
    frames_dir.mkdir(parents=True, exist_ok=True)
    url = index_html.resolve().as_uri() + "?videoExport=1"
    log(f"[capture] headless chromium at {width}x{height}, {count} slides")

    with sync_playwright() as pw:
        launch_kw = {"headless": True,
                     "args": ["--no-sandbox", "--disable-dev-shm-usage"]}
        if chrome_bin:
            launch_kw["executable_path"] = chrome_bin
        browser = pw.chromium.launch(**launch_kw)
        page = browser.new_page(
            viewport={"width": width, "height": height},
            device_scale_factor=1,
        )
        page.goto(url, wait_until="load")
        page.wait_for_function(
            "window.Reveal && Reveal.isReady && Reveal.isReady()"
        )
        page.evaluate(
            "async () => { if (document.fonts) await document.fonts.ready; }"
        )

        for i in range(count):
            page.evaluate(
                """async (i) => {
                    Reveal.slide(i);
                    await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
                    const slide = Reveal.getCurrentSlide();
                    const imgs = Array.from(slide.querySelectorAll('img'));
                    await Promise.all(imgs.map(img => {
                        if (img.complete && img.naturalWidth) return Promise.resolve();
                        if (img.decode) return img.decode().catch(() => {});
                        return new Promise(r => {
                            img.addEventListener('load', r, { once: true });
                            img.addEventListener('error', r, { once: true });
                        });
                    }));
                    await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
                }""",
                i,
            )
            png = frames_dir / f"slide_{i + 1:02d}.png"
            page.screenshot(path=str(png), full_page=False)
            log(f"[capture] slide {i+1}/{count} -> {png.name}")

        browser.close()


# ---------------------------------------------------------------------------
# Stage B: write ffconcat manifests + timings.json
# ---------------------------------------------------------------------------


def _ffconcat_path(p: Path) -> str:
    return "file '{}'\n".format(str(p).replace("'", "'\\''"))


def stage_manifests(frames_dir: Path, audio_files: list[Path],
                    durations: list[float], target: Path,
                    width: int, height: int, fps: int) -> tuple[Path, Path]:
    slides_concat = target / "slides.ffconcat"
    audio_concat = target / "audio.ffconcat"
    timings_path = target / "timings.json"

    elapsed = 0.0
    lines = ["ffconcat version 1.0\n"]
    timing_slides = []
    for i, dur in enumerate(durations, start=1):
        png = frames_dir / f"slide_{i:02d}.png"
        lines.append(_ffconcat_path(png))
        lines.append(f"duration {dur:.6f}\n")
        timing_slides.append({
            "slide": i,
            "frame": str(png.relative_to(target.parent.parent))
                if png.is_relative_to(target.parent.parent)
                else str(png),
            "audio": str(audio_files[i - 1]),
            "start": round(elapsed, 3),
            "duration": round(dur, 3),
        })
        elapsed += dur
    # ffmpeg ignores the last `duration`, so repeat the final frame.
    lines.append(_ffconcat_path(frames_dir / f"slide_{len(durations):02d}.png"))
    slides_concat.write_text("".join(lines), encoding="utf-8")

    audio_concat.write_text(
        "ffconcat version 1.0\n" + "".join(_ffconcat_path(p) for p in audio_files),
        encoding="utf-8",
    )

    timings_path.write_text(
        json.dumps({"width": width, "height": height, "fps": fps,
                    "totalDuration": round(elapsed, 3),
                    "slides": timing_slides}, indent=2) + "\n",
        encoding="utf-8",
    )
    log(f"[manifest] {len(durations)} slides, total {elapsed:.1f}s "
        f"({elapsed/60:.1f} min)")
    return slides_concat, audio_concat


# ---------------------------------------------------------------------------
# Stage C: encode
# ---------------------------------------------------------------------------


def _nice_preexec(nice_level: int, cpu_set: list[int] | None):
    """preexec_fn that lowers priority and (optionally) pins to a CPU set
    so heavy ffmpeg work doesn't starve the rest of the desktop."""
    def _apply():
        try:
            os.nice(nice_level)
        except Exception:
            pass
        if cpu_set:
            try:
                os.sched_setaffinity(0, set(cpu_set))
            except Exception:
                pass
    return _apply


def stage_encode(slides_concat: Path, audio_concat: Path, target: Path,
                 out_mp4: Path, fps: int, crf: int, preset: str,
                 audio_bitrate: str, loglevel: str,
                 rebuild_audio: bool, threads: int,
                 nice_level: int, cpu_set: list[int] | None) -> None:
    narration = target / "narration.m4a"
    pre = _nice_preexec(nice_level, cpu_set)

    if rebuild_audio or not narration.exists():
        log(f"[encode] audio -> {narration}")
        subprocess.run([
            "ffmpeg", "-y", "-hide_banner", "-loglevel", loglevel,
            "-threads", str(threads),
            "-f", "concat", "-safe", "0", "-i", str(audio_concat),
            "-c:a", "aac", "-b:a", audio_bitrate, str(narration),
        ], check=True, preexec_fn=pre)

    log(f"[encode] video+audio -> {out_mp4} "
        f"(threads={threads}, nice={nice_level}"
        + (f", cpus={cpu_set}" if cpu_set else "") + ")")
    subprocess.run([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", loglevel,
        "-f", "concat", "-safe", "0", "-i", str(slides_concat),
        "-i", str(narration),
        "-vf", f"fps={fps},format=yuv420p",
        "-c:v", "libx264",
        "-preset", preset,
        "-tune", "stillimage",
        "-threads", str(threads),
        "-crf", str(crf),
        "-c:a", "copy",
        "-shortest",
        "-movflags", "+faststart",
        str(out_mp4),
    ], check=True, preexec_fn=pre)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main() -> None:
    p = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--reveal-dir", required=True, type=Path,
                   help="Directory containing index.html + assets/audio/.")
    p.add_argument("--target", required=True, type=Path,
                   help="Output dir (frames, manifests, final MP4 all land here).")
    p.add_argument("--final-name", default=None,
                   help="Output filename stem (default: <reveal-dir>_tutorial).")
    p.add_argument("--width", type=int, default=1920)
    p.add_argument("--height", type=int, default=1080)
    p.add_argument("--fps", type=int, default=30)
    p.add_argument("--crf", type=int, default=18,
                   help="libx264 CRF; 18 is visually lossless for slides.")
    p.add_argument("--preset", default="veryfast",
                   choices=["ultrafast","superfast","veryfast","faster","fast",
                            "medium","slow","slower","veryslow"])
    p.add_argument("--audio-bitrate", default="192k")
    p.add_argument("--chrome", default=os.environ.get("CHROME_BIN"),
                   help="Override chromium binary (default: Playwright bundled).")
    p.add_argument("--skip-capture", action="store_true",
                   help="Reuse existing frames/ — only re-encode.")
    p.add_argument("--rebuild-audio", action="store_true",
                   help="Re-concat the narration track even if it exists.")
    p.add_argument("--loglevel", default="warning",
                   help="ffmpeg loglevel (quiet|error|warning|info).")
    p.add_argument("--threads", type=int, default=0,
                   help="ffmpeg encoder thread count (0 = auto).")
    p.add_argument("--nice", type=int, default=10,
                   help="nice level for ffmpeg (default 10 = low priority "
                        "so VS Code/desktop stay responsive).")
    p.add_argument("--cpus", default=None,
                   help="Comma-separated CPU IDs to pin ffmpeg to "
                        "(e.g. '0,1,2,3'). Defaults to no pinning.")
    args = p.parse_args()

    need_bin("ffmpeg"); need_bin("ffprobe")

    reveal_dir = args.reveal_dir.resolve()
    index_html = reveal_dir / "index.html"
    audio_dir = reveal_dir / "assets" / "audio"
    if not index_html.exists():
        sys.exit(f"[fatal] {index_html} not found")
    if not audio_dir.is_dir():
        sys.exit(f"[fatal] {audio_dir} not found")

    target = args.target.resolve()
    target.mkdir(parents=True, exist_ok=True)
    frames_dir = target / "frames"
    final_stem = args.final_name or f"{reveal_dir.name}_tutorial"
    out_mp4 = target / f"{final_stem}.mp4"

    count = slide_count(index_html)
    audio_files = [audio_dir / f"slide_{i:02d}.mp3" for i in range(1, count + 1)]
    missing = [str(f) for f in audio_files if not f.exists()]
    if missing:
        sys.exit(f"[fatal] missing audio: {', '.join(missing)}")
    durations = [ffprobe_duration(f) for f in audio_files]
    log(f"[probe] {count} slides, narration {sum(durations):.1f}s "
        f"({sum(durations)/60:.1f} min)")

    if not args.skip_capture:
        stage_capture(index_html, frames_dir, count,
                      args.width, args.height, args.chrome)
    else:
        existing = sorted(frames_dir.glob("slide_*.png"))
        if len(existing) < count:
            sys.exit(f"[fatal] --skip-capture but only {len(existing)}/{count} "
                     f"frames exist in {frames_dir}")
        log(f"[capture] reusing {len(existing)} existing frames")

    slides_concat, audio_concat = stage_manifests(
        frames_dir, audio_files, durations, target,
        args.width, args.height, args.fps,
    )
    cpu_set = None
    if args.cpus:
        cpu_set = [int(x.strip()) for x in args.cpus.split(",") if x.strip()]
    stage_encode(slides_concat, audio_concat, target, out_mp4,
                 args.fps, args.crf, args.preset, args.audio_bitrate,
                 args.loglevel, args.rebuild_audio, args.threads,
                 args.nice, cpu_set)
    log(f"[done] {out_mp4} ({out_mp4.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
