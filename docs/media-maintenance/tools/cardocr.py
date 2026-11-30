#!/usr/bin/env python3
"""Search the first minutes of an episode for its expected title with Tesseract OCR.

Usage: cardocr.py VIDEO "Expected Title" [--secs 360] [--fps 1]
       cardocr.py --from-name VIDEO...      (expected title = the " - SxxEyy - Title - " part of a Sonarr filename)

Prints the best fuzzy match (difflib ratio), the second it was found at and the OCR'd words. ~0.8+ is a
confident hit; low scores mean "look at a framesheet", not "wrong episode" - stylised cards (Amazon
SpongeBob, Hot Wheels) often defeat OCR. Needs ffmpeg + tesseract on PATH (run via mh-wrap.sh on Atlas).
"""
import argparse, difflib, glob, os, re, subprocess, tempfile

def norm(s): return re.sub(r"[^a-z0-9 ]", "", s.lower()).strip()

def best_match(f, want, secs, fps):
    d = tempfile.mkdtemp()
    subprocess.run(["ffmpeg", "-v", "error", "-t", str(secs), "-i", f, "-vf", f"fps={fps},scale=960:-2,format=gray", d + "/%05d.png"])
    best, n = (0.0, None, ""), len(want.split())
    for p in sorted(glob.glob(d + "/*.png")):
        words = norm(subprocess.run(["tesseract", p, "-", "--psm", "11"], capture_output=True, text=True).stdout.replace("\n", " ")).split()
        for i in range(max(1, len(words) - n + 1)):
            r = difflib.SequenceMatcher(None, " ".join(words[i:i + n]), want).ratio()
            if r > best[0]: best = (r, (int(os.path.basename(p)[:5]) - 1) / fps, " ".join(words[i:i + n]))
        os.remove(p)
    os.rmdir(d)
    return best

ap = argparse.ArgumentParser()
ap.add_argument("items", nargs="+"); ap.add_argument("--from-name", action="store_true")
ap.add_argument("--secs", type=float, default=360); ap.add_argument("--fps", type=float, default=1)
a = ap.parse_args()
pairs = [(f, re.search(r" - S\d+E\d+ - (.*?) - ", os.path.basename(f)).group(1)) for f in a.items] if a.from_name else [(a.items[0], a.items[1])]
for f, title in pairs:
    r, t, got = best_match(f, norm(title), a.secs, a.fps)
    print("%-60.60s want=%-28.28s best=%.2f @%ss %r" % (os.path.basename(f), norm(title), r, t, got))
