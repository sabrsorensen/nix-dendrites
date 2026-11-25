"""Matching the titles in a filename against Sonarr's episode titles."""

import os
import re

from .names import parse_name, title_segments


def words(text):
    return re.findall(r"[a-z0-9]+", text.lower().replace("'", "").replace("’", ""))


def dice(a, b):
    a, b = set(a), set(b)
    return 2 * len(a & b) / (len(a) + len(b)) if a and b else 0.0


def match_titles(filename, eps, season=None):
    """Title segments -> [(season, episode, title, score)]; a single segment may cover two
    consecutive episodes. Any segment that can't be placed means no match at all."""
    segs = title_segments(filename)
    if not segs or not eps:
        return []
    eps = sorted(eps, key=lambda x: (x["s"], x["e"]))
    out = []
    for seg in segs:
        sw = words(seg)
        best = max(eps, key=lambda x: (dice(sw, words(x["title"])), x["s"] == season))
        bs = dice(sw, words(best["title"]))
        if len(segs) == 1:
            pairs = [(dice(sw, words(a["title"]) + words(b["title"])), a, b)
                     for a, b in zip(eps, eps[1:]) if a["s"] == b["s"]]
            if pairs:
                ps, a, b = max(pairs, key=lambda x: x[0])
                if ps > bs + 0.1 and ps >= 0.7:
                    return [(a["s"], a["e"], a["title"], round(ps, 2)), (b["s"], b["e"], b["title"], round(ps, 2))]
        if bs < 0.6:
            return []
        out.append((best["s"], best["e"], best["title"], round(bs, 2)))
    return out


def title_check(filename, eps):
    """verdict: confirmed | conflict | no-titles | unmatched."""
    p = parse_name(filename)
    labelled = [(p["season"], e) for e in p["eps"]] if p else []
    by_num = {(x["s"], x["e"]): x["title"] for x in eps}
    m = match_titles(filename, eps, p["season"] if p else None)
    res = {"labelled": [[s, e, by_num.get((s, e))] for s, e in labelled], "matched": [list(x) for x in m]}
    if not title_segments(filename):
        res["verdict"] = "no-titles"
    elif not m:
        res["verdict"] = "unmatched"
    elif sorted((x[0], x[1]) for x in m) == sorted(labelled):
        res["verdict"] = "confirmed"
    else:
        res["verdict"] = "conflict"
    return res


def strong_titles(check):
    """Title matches good enough to trust over the numbers in the filename."""
    m = (check or {}).get("matched") or []
    if (check or {}).get("verdict") in ("confirmed", "conflict") and m and \
            all(x[3] >= 0.9 for x in m) and len({x[0] for x in m}) == 1:
        return m
    return None


def target_episodes(rel, info):
    """(season, [episodes ascending]) this file should become: strong title match, else the filename."""
    m = strong_titles((info or {}).get("check"))
    if m:
        return m[0][0], sorted(x[1] for x in m)
    p = parse_name(os.path.basename(rel))
    return (p["season"], sorted(p["eps"])) if p else None
