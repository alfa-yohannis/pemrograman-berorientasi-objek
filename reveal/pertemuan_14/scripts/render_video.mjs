#!/usr/bin/env node

import { spawnSync } from "node:child_process";
import {
  existsSync,
  mkdirSync,
  readdirSync,
  readFileSync,
  rmSync,
  writeFileSync
} from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const scriptDir = path.dirname(fileURLToPath(import.meta.url));
const deckDir = path.resolve(scriptDir, "..");
const indexPath = path.join(deckDir, "index.html");
const audioDir = path.join(deckDir, "assets", "audio");
const outputDir = path.join(deckDir, "build", "video");
const framesDir = path.join(outputDir, "frames");
const chromeProfileDir = path.join(outputDir, "chrome-profile");
const outputPath = path.join(outputDir, "pertemuan_14_tutorial.mp4");
const width = Number(process.env.VIDEO_WIDTH || 1280);
const height = Number(process.env.VIDEO_HEIGHT || 720);
const fps = Number(process.env.VIDEO_FPS || 5);
const videoPreset = process.env.VIDEO_PRESET || "ultrafast";
const skipCapture = process.argv.includes("--skip-capture") || process.env.SKIP_CAPTURE === "1";
const skipAudio = process.argv.includes("--skip-audio") || process.env.SKIP_AUDIO === "1";

function run(command, args, options = {}) {
  const result = spawnSync(command, args, { stdio: "inherit", ...options });
  if (result.error) throw result.error;
  if (result.status !== 0) {
    throw new Error(`${command} exited with status ${result.status}`);
  }
}

function capture(command, args) {
  const result = spawnSync(command, args, { encoding: "utf8" });
  if (result.error) throw result.error;
  if (result.status !== 0) {
    throw new Error(`${command} exited with status ${result.status}: ${result.stderr.trim()}`);
  }
  return result.stdout.trim();
}

function findChrome() {
  const candidates = [
    process.env.CHROME_BIN,
    "/usr/bin/google-chrome",
    "/usr/bin/google-chrome-stable",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser"
  ].filter(Boolean);

  const chrome = candidates.find((candidate) => existsSync(candidate));
  if (!chrome) {
    throw new Error("Could not find Chrome. Set CHROME_BIN to the browser executable.");
  }
  return chrome;
}

function getTopLevelSlideCount() {
  const html = readFileSync(indexPath, "utf8");
  const slidesMatch = html.match(/<div class="slides">([\s\S]*?)<nav class="deck-nav"/);
  if (!slidesMatch) throw new Error("Could not find the reveal slides container.");
  return (slidesMatch[1].match(/^\s*<section\b/gm) || []).length;
}

function getDuration(file) {
  const raw = capture("ffprobe", [
    "-v",
    "error",
    "-show_entries",
    "format=duration",
    "-of",
    "default=noprint_wrappers=1:nokey=1",
    file
  ]);
  const duration = Number(raw);
  if (!Number.isFinite(duration) || duration <= 0) {
    throw new Error(`Could not read duration for ${file}`);
  }
  return duration;
}

function ffconcatPath(file) {
  return `file '${file.replace(/'/g, "'\\''")}'`;
}

function padSlide(index) {
  return String(index + 1).padStart(2, "0");
}

function validateInputs(slideCount) {
  const expected = Array.from({ length: slideCount }, (_, index) => `slide_${padSlide(index)}.mp3`);
  const available = new Set(readdirSync(audioDir).filter((name) => name.endsWith(".mp3")));
  const missing = expected.filter((name) => !available.has(name));
  if (missing.length) {
    throw new Error(`Missing audio files: ${missing.join(", ")}`);
  }
  return expected.map((name) => path.join(audioDir, name));
}

function captureSlides(chrome, slideCount) {
  rmSync(framesDir, { recursive: true, force: true });
  rmSync(chromeProfileDir, { recursive: true, force: true });
  mkdirSync(framesDir, { recursive: true });
  mkdirSync(chromeProfileDir, { recursive: true });

  const baseUrl = pathToFileURL(indexPath).href;
  for (let index = 0; index < slideCount; index += 1) {
    const slideNumber = padSlide(index);
    const framePath = path.join(framesDir, `slide_${slideNumber}.png`);
    const slideUrl = `${baseUrl}?videoExport=1#/${index}`;
    console.log(`Capturing slide ${slideNumber}/${String(slideCount).padStart(2, "0")}`);
    run(chrome, [
      "--headless=new",
      "--no-sandbox",
      "--disable-gpu",
      "--disable-dev-shm-usage",
      "--hide-scrollbars",
      "--force-device-scale-factor=1",
      `--window-size=${width},${height}`,
      "--start-fullscreen",
      "--autoplay-policy=no-user-gesture-required",
      "--run-all-compositor-stages-before-draw",
      "--virtual-time-budget=2000",
      `--user-data-dir=${chromeProfileDir}`,
      `--screenshot=${framePath}`,
      slideUrl
    ]);
  }
}

function writeConcatFiles(audioFiles, durations) {
  const slideConcatPath = path.join(outputDir, "slides.ffconcat");
  const audioConcatPath = path.join(outputDir, "audio.ffconcat");
  const timingsPath = path.join(outputDir, "timings.json");
  let elapsed = 0;

  const slideLines = ["ffconcat version 1.0"];
  const slides = durations.map((duration, index) => {
    const slideNumber = padSlide(index);
    const framePath = path.join(framesDir, `slide_${slideNumber}.png`);
    slideLines.push(ffconcatPath(framePath), `duration ${duration.toFixed(6)}`);
    const item = {
      slide: index + 1,
      frame: path.relative(deckDir, framePath),
      audio: path.relative(deckDir, audioFiles[index]),
      start: Number(elapsed.toFixed(3)),
      duration: Number(duration.toFixed(3))
    };
    elapsed += duration;
    return item;
  });
  slideLines.push(ffconcatPath(path.join(framesDir, `slide_${padSlide(durations.length - 1)}.png`)));

  const audioLines = ["ffconcat version 1.0", ...audioFiles.map(ffconcatPath)];
  writeFileSync(slideConcatPath, `${slideLines.join("\n")}\n`);
  writeFileSync(audioConcatPath, `${audioLines.join("\n")}\n`);
  writeFileSync(
    timingsPath,
    `${JSON.stringify(
      {
        width,
        height,
        fps,
        totalDuration: Number(elapsed.toFixed(3)),
        slides
      },
      null,
      2
    )}\n`
  );

  return { slideConcatPath, audioConcatPath, timingsPath };
}

function renderVideo(slideConcatPath, audioConcatPath) {
  const narrationPath = path.join(outputDir, "narration.m4a");
  if (skipAudio && existsSync(narrationPath)) {
    console.log("Skipping narration rebuild and reusing existing narration.m4a");
  } else {
    run("ffmpeg", [
      "-y",
      "-f",
      "concat",
      "-safe",
      "0",
      "-i",
      audioConcatPath,
      "-c:a",
      "aac",
      "-b:a",
      "192k",
      narrationPath
    ]);
  }

  run("ffmpeg", [
    "-y",
    "-f",
    "concat",
    "-safe",
    "0",
    "-i",
    slideConcatPath,
    "-i",
    narrationPath,
    "-vf",
    `fps=${fps},format=yuv420p`,
    "-c:v",
    "libx264",
    "-preset",
    videoPreset,
    "-crf",
    "18",
    "-c:a",
    "copy",
    "-shortest",
    "-movflags",
    "+faststart",
    outputPath
  ]);
}

function main() {
  mkdirSync(outputDir, { recursive: true });
  const chrome = findChrome();
  const slideCount = getTopLevelSlideCount();
  const audioFiles = validateInputs(slideCount);
  const durations = audioFiles.map(getDuration);
  const totalAudioDuration = durations.reduce((sum, duration) => sum + duration, 0);

  console.log(`Rendering ${slideCount} slides at ${width}x${height}, ${fps} fps`);
  console.log(`Narration duration: ${totalAudioDuration.toFixed(2)} seconds`);
  if (skipCapture) {
    console.log("Skipping Chrome capture and reusing existing slide frames");
  } else {
    captureSlides(chrome, slideCount);
  }
  const { slideConcatPath, audioConcatPath, timingsPath } = writeConcatFiles(audioFiles, durations);
  renderVideo(slideConcatPath, audioConcatPath);

  const videoDuration = getDuration(outputPath);
  console.log(`Wrote ${path.relative(process.cwd(), outputPath)}`);
  console.log(`Wrote ${path.relative(process.cwd(), timingsPath)}`);
  console.log(`Video duration: ${videoDuration.toFixed(2)} seconds`);
}

main();
