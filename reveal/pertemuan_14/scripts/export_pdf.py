#!/usr/bin/env python3

import shutil
import subprocess
from pathlib import Path

from playwright.sync_api import sync_playwright


DECK_DIR = Path(__file__).resolve().parents[1]
OUTPUT_DIR = DECK_DIR / "build" / "pdf"
OUTPUT_PATH = OUTPUT_DIR / "pertemuan_14_slides.pdf"
CHROME = "/usr/bin/google-chrome"
WIDTH = 1280
HEIGHT = 720


def slide_count():
    html = (DECK_DIR / "index.html").read_text(encoding="utf-8")
    slides = html.split('<div class="slides">', 1)[1].split('<nav class="deck-nav"', 1)[0]
    return sum(1 for line in slides.splitlines() if line.lstrip().startswith("<section"))


def pdf_page_count(path):
    result = subprocess.run(
        ["pdfinfo", str(path)],
        check=True,
        capture_output=True,
        text=True,
    )
    for line in result.stdout.splitlines():
        if line.startswith("Pages:"):
            return int(line.split(":", 1)[1].strip())
    raise RuntimeError(f"Could not read PDF page count from {path}")


def trim_extra_pages(path, expected_pages):
    if not shutil.which("qpdf"):
        return

    actual_pages = pdf_page_count(path)
    if actual_pages <= expected_pages:
        return

    trimmed_path = path.with_name(f"{path.stem}_{expected_pages}p{path.suffix}")
    subprocess.run(
        [
            "qpdf",
            str(path),
            "--pages",
            str(path),
            f"1-{expected_pages}",
            "--",
            str(trimmed_path),
        ],
        check=True,
    )
    trimmed_path.replace(path)


def main():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    url = (DECK_DIR / "index.html").as_uri() + "?pdfExport"
    count = slide_count()

    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path=CHROME,
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        page = browser.new_page(viewport={"width": WIDTH, "height": HEIGHT}, device_scale_factor=1)
        page.goto(url, wait_until="load")
        page.wait_for_function(
            """(expected) => document.documentElement.classList.contains('pdf-export')
                && document.querySelectorAll('.reveal .slides > section').length === expected
                && document.querySelectorAll('.pdf-footer').length === expected""",
            arg=count,
            timeout=10000,
        )
        page.add_style_tag(
            content="""
              .deck-nav,
              .progress {
                display: none !important;
              }
            """
        )
        page.evaluate(
            """async () => {
                if (document.fonts) await document.fonts.ready;
                await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
            }"""
        )
        page.emulate_media(media="print")
        page.pdf(
            path=str(OUTPUT_PATH),
            print_background=True,
            margin={"top": "0", "right": "0", "bottom": "0", "left": "0"},
            prefer_css_page_size=True,
        )
        browser.close()

    trim_extra_pages(OUTPUT_PATH, count)
    print(OUTPUT_PATH)


if __name__ == "__main__":
    main()
