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


FILLER = {"the", "a", "an", "and", "of", "to", "in", "on", "for", "with", "at", "by", "from", "is", "it", "its",
          "vs", "or", "s", "my", "your", "his", "her"}


def _significant(title):
    w = [x for x in words(title) if x not in FILLER and len(x) >= 3]
    return w or ["".join(words(title))]          # "F.U.N." -> ["fun"]


def judge(text, expected, titles):
    """OCR text of a title card -> {verdict, best}.
    match:      at least half of the expected title's distinctive words are there, and no other
                title is read more completely
    mismatch:   another title is read (almost) completely, with more words than the expected one
    unreadable: everything else - noise sharing a word or two with some title is not evidence"""
    seen = set(words(text))

    def hits(title):
        sig = _significant(title)
        n = sum(1 for w in sig if w in seen)
        return n, n / len(sig), sig
    e_n, e_score, _ = hits(expected)
    rivals = []
    for t in titles:
        if t == expected:
            continue
        n, score, sig = hits(t)
        if score >= 0.8 and n > e_n and (n >= 2 or (len(sig) == 1 and len(sig[0]) >= 6)):
            rivals.append((score, n, t))
    if rivals:
        return {"verdict": "mismatch", "best": max(rivals)[2]}
    if e_n and e_score >= 0.5:
        return {"verdict": "match", "best": expected}
    return {"verdict": "unreadable", "best": None}


def verify_part(part_path, expected_title, series_titles, start=0.0, window=90):
    """Read the title card in the first `window` s after `start` (the end of a prepended theme).
    -> {verdict: match|mismatch|unreadable, read, best}"""
    titles = list(dict.fromkeys(list(series_titles) + [expected_title]))
    reads = []
    with tempfile.TemporaryDirectory() as tmp:
        for n, (t, d) in enumerate(freezes(part_path, start, window)):
            if not 1.2 <= d <= 12:
                continue
            img = frame(part_path, t + min(0.4, d / 2), os.path.join(tmp, "{}.png".format(n)))
            if not img:
                continue
            text = ocr(img)
            if not text:
                continue
            reads.append(text)
            r = judge(text, expected_title, titles)
            if r["verdict"] != "unreadable":           # the first card that says something decides
                return dict(r, read=" || ".join(reads))
    return {"verdict": "unreadable", "read": " || ".join(reads), "best": None}
