#!/usr/bin/env python3
"""Merge per-clip SRTs into one combined SRT, offsetting timestamps by each clip's duration."""
import os, re, subprocess, sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SUB_DIR = os.path.join(BASE, "subtitles")
CLIP_DIR = os.path.join(BASE, "clips")
OUT_SRT = os.path.join(BASE, "pertemuan_13.srt")

def parse_ts(ts):
    h, m, rest = ts.split(":")
    s, ms = rest.split(",")
    return int(h)*3600 + int(m)*60 + int(s) + int(ms)/1000.0

def fmt_ts(t):
    if t < 0: t = 0
    h = int(t // 3600); t -= h*3600
    m = int(t // 60); t -= m*60
    s = int(t); ms = int(round((t - s)*1000))
    if ms >= 1000:
        s += 1; ms -= 1000
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

def get_dur(mp4):
    out = subprocess.check_output(
        ["ffprobe","-v","error","-show_entries","format=duration","-of","csv=p=0", mp4]
    ).decode().strip()
    return float(out)

def parse_srt(path):
    """Return list of (start, end, text) tuples in seconds."""
    with open(path, encoding="utf-8") as f:
        data = f.read().strip()
    if not data:
        return []
    entries = []
    blocks = re.split(r"\n\s*\n", data)
    for blk in blocks:
        lines = blk.strip().splitlines()
        if len(lines) < 2: continue
        # find the timestamp line
        ts_line = None
        text_start = None
        for idx, ln in enumerate(lines):
            if "-->" in ln:
                ts_line = ln; text_start = idx+1; break
        if not ts_line: continue
        m = re.match(r"\s*(\d+:\d+:\d+,\d+)\s*-->\s*(\d+:\d+:\d+,\d+)", ts_line)
        if not m: continue
        s = parse_ts(m.group(1)); e = parse_ts(m.group(2))
        text = "\n".join(lines[text_start:]).strip()
        entries.append((s, e, text))
    return entries

idx = 1
offset = 0.0
out = []
for i in range(1, 45):
    ii = f"{i:02d}"
    srt = os.path.join(SUB_DIR, f"clip_{ii}.srt")
    mp4 = os.path.join(CLIP_DIR, f"clip_{ii}.mp4")
    dur = get_dur(mp4)
    if os.path.exists(srt):
        entries = parse_srt(srt)
        # Fix non-monotonic edges and clip to duration
        last_end = 0.0
        for s, e, text in entries:
            s = max(s, last_end)
            e = max(e, s + 0.1)
            if e > dur: e = dur
            if s >= dur: continue
            out.append(f"{idx}\n{fmt_ts(offset+s)} --> {fmt_ts(offset+e)}\n{text}\n")
            idx += 1
            last_end = e
    offset += dur

with open(OUT_SRT, "w", encoding="utf-8") as f:
    f.write("\n".join(out))
print(f"Wrote {OUT_SRT}: {idx-1} entries, total duration {offset:.2f}s")
