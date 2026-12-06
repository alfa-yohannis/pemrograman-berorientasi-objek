#!/usr/bin/env python3
import re
import subprocess
from pathlib import Path


BASE = Path(__file__).resolve().parent
SLIDES = BASE / "slides"
SCRIPTS = BASE / "scripts"
AUDIO = BASE / "audio"
CLIPS = BASE / "clips"
SUBTITLES = BASE / "subtitles"
WORK = BASE / "work"


def run(cmd):
    print(" ".join(str(part) for part in cmd))
    subprocess.run(cmd, check=True)


def duration(path):
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        check=True,
        text=True,
        capture_output=True,
    )
    return float(result.stdout.strip())


def srt_time(seconds):
    millis = int(round(seconds * 1000))
    hours, millis = divmod(millis, 3_600_000)
    minutes, millis = divmod(millis, 60_000)
    secs, millis = divmod(millis, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def split_sentences(text):
    parts = re.split(r"(?<=[.!?])\s+", text.strip())
    return [part.strip() for part in parts if part.strip()]


def write_clip_srt(script_path, audio_duration, srt_path):
    sentences = split_sentences(script_path.read_text(encoding="utf-8"))
    weights = [max(1, len(sentence)) for sentence in sentences]
    total_weight = sum(weights) or 1
    elapsed_weight = 0

    with srt_path.open("w", encoding="utf-8") as handle:
        for index, (sentence, weight) in enumerate(zip(sentences, weights), start=1):
            start = audio_duration * elapsed_weight / total_weight
            elapsed_weight += weight
            end = audio_duration * elapsed_weight / total_weight
            if index == len(sentences):
                end = audio_duration

            handle.write(f"{index}\n")
            handle.write(f"{srt_time(start)} --> {srt_time(end)}\n")
            handle.write(f"{sentence}\n\n")


def parse_srt(path):
    content = path.read_text(encoding="utf-8").strip()
    if not content:
        return []

    cues = []
    for block in re.split(r"\n\s*\n", content):
        lines = block.strip().splitlines()
        if len(lines) < 3:
            continue
        start_text, end_text = lines[1].split(" --> ")
        cues.append((parse_srt_time(start_text), parse_srt_time(end_text), "\n".join(lines[2:])))
    return cues


def parse_srt_time(value):
    hours, minutes, rest = value.split(":")
    seconds, millis = rest.split(",")
    return (
        int(hours) * 3600
        + int(minutes) * 60
        + int(seconds)
        + int(millis) / 1000
    )


def write_final_srt(clip_numbers, clip_durations):
    output = SUBTITLES / "pertemuan_13.srt"
    cue_number = 1
    offset = 0.0

    with output.open("w", encoding="utf-8") as handle:
        for number, clip_duration in zip(clip_numbers, clip_durations):
            clip_srt = SUBTITLES / f"clip_{number:02d}.srt"
            for start, end, text in parse_srt(clip_srt):
                handle.write(f"{cue_number}\n")
                handle.write(f"{srt_time(offset + start)} --> {srt_time(offset + end)}\n")
                handle.write(f"{text}\n\n")
                cue_number += 1
            offset += clip_duration

    (BASE / "pertemuan_13.srt").write_text(output.read_text(encoding="utf-8"), encoding="utf-8")


def main():
    CLIPS.mkdir(exist_ok=True)
    SUBTITLES.mkdir(exist_ok=True)
    WORK.mkdir(exist_ok=True)

    clip_numbers = list(range(1, 45))
    clip_durations = []
    concat_list = WORK / "concat.txt"

    with concat_list.open("w", encoding="utf-8") as concat:
        for number in clip_numbers:
            stem = f"slide_{number:02d}"
            clip_stem = f"clip_{number:02d}"
            slide = SLIDES / f"{stem}.png"
            script = SCRIPTS / f"{stem}.txt"
            audio = AUDIO / f"{stem}.mp3"
            clip = CLIPS / f"{clip_stem}.mp4"
            srt = SUBTITLES / f"{clip_stem}.srt"

            audio_duration = duration(audio)
            write_clip_srt(script, audio_duration, srt)

            run(
                [
                    "ffmpeg",
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-loop",
                    "1",
                    "-framerate",
                    "30",
                    "-i",
                    str(slide),
                    "-i",
                    str(audio),
                    "-vf",
                    "scale=1920:1080:force_original_aspect_ratio=decrease,"
                    "pad=1920:1080:(ow-iw)/2:(oh-ih)/2,"
                    "setsar=1,format=yuv420p",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-tune",
                    "stillimage",
                    "-r",
                    "30",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "192k",
                    "-shortest",
                    "-movflags",
                    "+faststart",
                    str(clip),
                ]
            )

            clip_duration = duration(clip)
            clip_durations.append(clip_duration)
            concat.write(f"file '{clip.resolve()}'\n")

    write_final_srt(clip_numbers, clip_durations)

    final_video = BASE / "pertemuan_13.mp4"
    run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat_list),
            "-c",
            "copy",
            str(final_video),
        ]
    )


if __name__ == "__main__":
    main()
