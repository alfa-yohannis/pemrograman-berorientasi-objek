#!/usr/bin/env python3

import json
import os
import shutil
import subprocess
from pathlib import Path

from playwright.sync_api import sync_playwright


DECK_DIR = Path(__file__).resolve().parents[1]
INDEX_PATH = DECK_DIR / "index.html"
AUDIO_DIR = DECK_DIR / "assets" / "audio"
OUTPUT_DIR = DECK_DIR / "build" / "video"
FRAMES_DIR = OUTPUT_DIR / "frames"
OUTPUT_PATH = OUTPUT_DIR / "pertemuan_14_tutorial.mp4"
WIDTH = int(os.environ.get("VIDEO_WIDTH", "1920"))
HEIGHT = int(os.environ.get("VIDEO_HEIGHT", "1080"))
FPS = int(os.environ.get("VIDEO_FPS", "30"))
CRF = os.environ.get("VIDEO_CRF", "0")
CHROME = os.environ.get("CHROME_BIN", "/usr/bin/google-chrome")
SKIP_CAPTURE = "--skip-capture" in os.sys.argv or os.environ.get("SKIP_CAPTURE") == "1"
FFMPEG_LOGLEVEL = os.environ.get("FFMPEG_LOGLEVEL", "warning")
VIDEO_THREADS = os.environ.get("VIDEO_THREADS", "2")
FFMPEG_CPUS = os.environ.get("FFMPEG_CPUS", "0,1")


def run(args, nice=False):
    def limit_process():
        os.nice(10)
        if FFMPEG_CPUS:
            cpus = {int(item.strip()) for item in FFMPEG_CPUS.split(",") if item.strip()}
            os.sched_setaffinity(0, cpus)

    subprocess.run(args, check=True, preexec_fn=limit_process if nice else None)


def capture(args):
    return subprocess.check_output(args, text=True).strip()


def duration(path):
    value = capture(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ]
    )
    return float(value)


def slide_count():
    html = INDEX_PATH.read_text(encoding="utf-8")
    slides = html.split('<div class="slides">', 1)[1].split('<nav class="deck-nav"', 1)[0]
    return sum(1 for line in slides.splitlines() if line.lstrip().startswith("<section"))


def audio_files(count):
    files = [AUDIO_DIR / f"slide_{index:02d}.mp3" for index in range(1, count + 1)]
    missing = [str(path) for path in files if not path.exists()]
    if missing:
        raise RuntimeError(f"Missing audio files: {', '.join(missing)}")
    return files


def ffconcat_file(path):
    return "file '{}'\n".format(str(path).replace("'", "'\\''"))


def capture_frames(count):
    shutil.rmtree(FRAMES_DIR, ignore_errors=True)
    FRAMES_DIR.mkdir(parents=True, exist_ok=True)
    url = INDEX_PATH.as_uri() + "?videoExport=1"

    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path=CHROME,
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT}, device_scale_factor=1)
        page.goto(url, wait_until="load")
        page.wait_for_function("window.Reveal && Reveal.isReady && Reveal.isReady()")
        page.evaluate(
            """async () => {
                if (document.fonts) await document.fonts.ready;
            }"""
        )

        for index in range(count):
            print(f"Capturing slide {index + 1:02d}/{count:02d}")
            page.evaluate(
                """async (index) => {
                    Reveal.slide(index);
                    await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
                    const slide = Reveal.getCurrentSlide();
                    const images = Array.from(slide.querySelectorAll('img'));
                    await Promise.all(images.map((image) => {
                        if (image.complete && image.naturalWidth) return Promise.resolve();
                        if (image.decode) return image.decode().catch(() => {});
                        return new Promise((resolve) => {
                            image.addEventListener('load', resolve, { once: true });
                            image.addEventListener('error', resolve, { once: true });
                        });
                    }));
                    await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
                }""",
                index,
            )
            page.screenshot(path=FRAMES_DIR / f"slide_{index + 1:02d}.png", full_page=False)

        browser.close()


def write_manifests(files, durations):
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    slides_concat = OUTPUT_DIR / "slides.ffconcat"
    audio_concat = OUTPUT_DIR / "audio.ffconcat"
    timings = OUTPUT_DIR / "timings.json"

    elapsed = 0.0
    slide_lines = ["ffconcat version 1.0\n"]
    timing_slides = []
    for index, item_duration in enumerate(durations, start=1):
        frame = FRAMES_DIR / f"slide_{index:02d}.png"
        slide_lines.append(ffconcat_file(frame))
        slide_lines.append(f"duration {item_duration:.6f}\n")
        timing_slides.append(
            {
                "slide": index,
                "frame": str(frame.relative_to(DECK_DIR)),
                "audio": str(files[index - 1].relative_to(DECK_DIR)),
                "start": round(elapsed, 3),
                "duration": round(item_duration, 3),
            }
        )
        elapsed += item_duration
    slide_lines.append(ffconcat_file(FRAMES_DIR / f"slide_{len(files):02d}.png"))
    slides_concat.write_text("".join(slide_lines), encoding="utf-8")
    audio_concat.write_text(
        "ffconcat version 1.0\n" + "".join(ffconcat_file(path) for path in files),
        encoding="utf-8",
    )
    timings.write_text(
        json.dumps(
            {
                "width": WIDTH,
                "height": HEIGHT,
                "fps": FPS,
                "totalDuration": round(elapsed, 3),
                "slides": timing_slides,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return slides_concat, audio_concat, timings


def render(slides_concat, audio_concat):
    narration = OUTPUT_DIR / "narration.m4a"
    if not narration.exists() or os.environ.get("REBUILD_AUDIO") == "1":
        run(
            [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                FFMPEG_LOGLEVEL,
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(audio_concat),
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                str(narration),
            ]
        )

    run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            FFMPEG_LOGLEVEL,
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(slides_concat),
            "-i",
            str(narration),
            "-vf",
            f"fps={FPS},format=yuv420p",
            "-c:v",
            "libx264",
            "-preset",
            os.environ.get("VIDEO_PRESET", "veryfast"),
            "-tune",
            "stillimage",
            "-threads",
            VIDEO_THREADS,
            "-crf",
            CRF,
            "-c:a",
            "copy",
            "-shortest",
            "-movflags",
            "+faststart",
            str(OUTPUT_PATH),
        ],
        nice=True,
    )


def main():
    count = slide_count()
    files = audio_files(count)
    durations = [duration(path) for path in files]
    print(f"Rendering {count} slides at {WIDTH}x{HEIGHT}, {FPS} fps")
    print(f"Narration duration: {sum(durations):.2f} seconds")
    if SKIP_CAPTURE:
        print("Skipping browser capture and reusing existing 1080p frames")
    else:
        capture_frames(count)
    slides_concat, audio_concat, timings = write_manifests(files, durations)
    render(slides_concat, audio_concat)
    print(f"Wrote {OUTPUT_PATH.relative_to(Path.cwd())}")
    print(f"Wrote {timings.relative_to(Path.cwd())}")
    print(f"Video duration: {duration(OUTPUT_PATH):.2f} seconds")


if __name__ == "__main__":
    main()
