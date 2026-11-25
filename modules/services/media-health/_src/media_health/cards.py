"""Title cards: still frames right after a black screen, read with OCR (from freezes.py,
cardsheet.py and sb_cards.py). Used to check that a split part really is the episode it will be
imported as."""

import os
import re
import tempfile

from . import media
from .titles import words

FRE = re.compile(r"freeze_start: ([\d.]+).*?\n.*?freeze_duration: ([\d.]+)", re.S)


def freezes(path, start=0, length=None, noise="-45dB", min_len=1.2):
    """[(start, duration)] of still pictures (absolute times)."""
    cmd = media.NICE + ["ffmpeg", "-nostats", "-hide_banner", "-ss", str(start)]
    if length:
        cmd += ["-t", str(length)]
    cmd += ["-i", path, "-an", "-sn", "-vf", "scale=320:-2,freezedetect=n={}:d={}".format(noise, min_len), "-f", "null", "-"]
    p = media.run(cmd)
    return [(round(start + float(a), 2), round(float(b), 2)) for a, b in FRE.findall(p.stderr)]


def candidates(rec, freezes_):
    """Stills that start within 3 s of a black screen ending - where title cards sit."""
    ends = [s + d for s, d in rec.get("blacks", [])]
    return [t for t, _d in freezes_ if any(0 <= t - e <= 3 for e in ends)]


def ocr(image):
    """Tesseract on the frame and its negative (light-on-dark and dark-on-light text)."""
    texts = []
    with tempfile.TemporaryDirectory() as tmp:
        for neg in (False, True):
            pre = os.path.join(tmp, "n.png" if neg else "p.png")
            media.run(["ffmpeg", "-v", "error", "-y", "-i", image, "-vf",
                       "scale=1600:-2,format=gray" + (",negate" if neg else ""), pre])
            t = media.run(["tesseract", pre, "-", "--psm", "11"]).stdout
            texts.append(" ".join(t.split()))
    return " | ".join(x for x in texts if x)


def frame(path, t, out, width=640):
    media.run(["ffmpeg", "-v", "error", "-y", "-ss", str(t), "-i", path, "-frames:v", "1", "-vf",
               "scale={}:-2".format(width), out])
    return out if os.path.exists(out) else None


def contact_sheet(rows, out_png):
    """rows: [(path, t)] -> one image, a strip of 4 frames over 8 s per row."""
    with tempfile.TemporaryDirectory() as tmp:
        strips = []
        for k, (path, t) in enumerate(rows):
            strip = os.path.join(tmp, "r{}.png".format(k))
            media.run(["ffmpeg", "-v", "error", "-y", "-ss", str(t + 0.3), "-t", "8", "-i", path,
                       "-vf", "fps=0.5,scale=220:-2,tile=4x1", "-frames:v", "1", strip])
            if os.path.exists(strip):
                strips.append(strip)
        if not strips:
            raise RuntimeError("no frames for the contact sheet")
        args = sum((["-i", s] for s in strips), [])
        filt = "vstack=inputs={}".format(len(strips)) if len(strips) > 1 else "null"
        p = media.run(["ffmpeg", "-v", "error", "-y"] + args + ["-filter_complex", filt, out_png])
        if p.returncode:
            raise RuntimeError("contact sheet failed: " + p.stderr[-200:])
    return out_png


def best_title(text, titles, threshold=0.6):
    """The title whose words are best covered by the OCR text, or None."""
    seen = set(words(text))
    scored = []
    for title in titles:
        tw = words(title)
        if tw:
            hit = sum(1 for w in tw if w in seen)
            scored.append((hit / len(tw), hit, title))
    scored.sort(reverse=True)
    return scored[0][2] if scored and scored[0][0] >= threshold else None


def verify_part(part_path, expected_title, series_titles, start=0.0, window=90):
    """Read the title card in the first `window` s after `start` (the end of a prepended theme).
    -> {verdict: match|mismatch|unreadable, read, best}"""
    titles = list(dict.fromkeys(list(series_titles) + [expected_title]))
    reads, best = [], None
    with tempfile.TemporaryDirectory() as tmp:
        for k, (t, d) in enumerate(freezes(part_path, start, window)):
            if not 1.2 <= d <= 12:
                continue
            img = frame(part_path, t + min(0.4, d / 2), os.path.join(tmp, "{}.png".format(k)))
            if not img:
                continue
            text = ocr(img)
            if text:
                reads.append(text)
            found = best_title(text, titles)
            if found:
                best = found
                break
    read = " || ".join(reads)
    if best is None:
        return {"verdict": "unreadable", "read": read, "best": None}
    return {"verdict": "match" if best == expected_title else "mismatch", "read": read, "best": best}
