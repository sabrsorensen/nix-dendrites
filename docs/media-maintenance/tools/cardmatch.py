#!/usr/bin/env python3
"""Find a recurring logo/title-card frame in many episodes by template matching.

Usage: cardmatch.py REF_VIDEO REF_SECONDS VIDEO... [--window 0:420] [--fps 2]

Use when a show's title card sits at a different time in every episode (e.g. Power Rangers' logo before the
episode title): grab one frame where the logo is on screen (REF_VIDEO at REF_SECONDS), then for each VIDEO
report the best-matching second and its score. Frames are reduced to 32x18 grayscale, mean-centred and
L2-normalised; the score is cosine similarity (>0.9 = same shot). Then render framesheet.sh just after that
time to read the episode title.

Needs numpy:  nix-shell -p "python3.withPackages(p: [p.numpy])" --run "python3 cardmatch.py ..."
"""
import argparse, subprocess, os
import numpy as np

def thumbs(f, a, b, fps):
    out = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(a), "-t", str(b - a), "-i", f,
                          "-vf", f"fps={fps},scale=32:18,format=gray", "-f", "rawvideo", "-"], capture_output=True).stdout
    x = np.frombuffer(out, np.uint8).reshape(-1, 18 * 32).astype(float)
    x -= x.mean(1, keepdims=True)
    return x / (np.linalg.norm(x, axis=1, keepdims=True) + 1e-9)

ap = argparse.ArgumentParser()
ap.add_argument("ref"); ap.add_argument("ref_t", type=float); ap.add_argument("videos", nargs="+")
ap.add_argument("--window", default="0:420"); ap.add_argument("--fps", type=float, default=2)
a = ap.parse_args()
w0, w1 = (float(x) for x in a.window.split(":"))
ref = thumbs(a.ref, a.ref_t, a.ref_t + 1, 1)[0]
for f in a.videos:
    s = thumbs(f, w0, w1, a.fps) @ ref
    i = int(np.argmax(s))
    print("%-70.70s logo@%7.1fs score %.2f" % (os.path.basename(f), w0 + i / a.fps, s[i]))
