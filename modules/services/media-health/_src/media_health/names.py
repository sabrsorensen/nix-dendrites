"""Episode tags in release filenames, their titles, and the names split parts get."""

import os
import re

TAG_RES = [  # S01E02E03 / S01E02-E03 / S01E02-03 / S01.E02,  and 1x02 / 1x02-03 / 1x02x03
    re.compile(r"(?<![a-z0-9])(?P<tag>S(?P<season>\d{1,2})[ .]?E(?P<ep>\d{1,3})(?!\d)"
               r"(?P<more>(?:-?E\d{1,3}(?!\d)|-\d{1,3}(?!\d))*))", re.I),
    re.compile(r"(?<![a-z0-9])(?P<tag>(?P<season>\d{1,2})x(?P<ep>\d{2,3})(?!\d)"
               r"(?P<more>(?:-\d{2,3}(?!\d)|x\d{2,3}(?!\d))*))", re.I),
]
# first token of the release-info tail (everything before it is episode titles)
QUALITY_RE = re.compile(r"^(\d{3,4}[pi]|4k|uhd|web|web-?dl|web-?rip|webdl|hdtv|pdtv|sdtv|dvd\w*|bd\w*|blu-?ray|bluray|"
                        r"amzn|nf|dsnp|hulu|hmax|max|atvp|pcok|pmtp|ip|nick|pbsk|stan|crav|cbs|ctv|"
                        r"x26[45]|h\.?26[45]|hevc|avc|xvid|divx|aac.*|ac3|dd.*|ddp.*|repack|proper|internal)$", re.I)


def _tag(stem):
    return next((m for m in (r.search(stem) for r in TAG_RES) if m), None)


def parse_name(filename):
    """-> {prefix, sep, season, eps, tail} or None when there is no episode tag."""
    stem = os.path.splitext(filename)[0]
    m = _tag(stem)
    if not m:
        return None
    ep = int(m.group("ep"))
    more = m.group("more") or ""
    nums = [int(n) for n in re.findall(r"\d+", more)]
    if more.startswith("-") and len(nums) == 1 and nums[0] > ep:
        eps = list(range(ep, nums[0] + 1))
    else:
        eps = [ep] + nums
    sep = "." if stem.count(".") >= stem.count(" ") else " "
    rest = stem[m.end("tag"):].lstrip(" ._-")
    tail = ""
    for tm in re.finditer(r"[^ .]+", rest):
        tok = tm.group()
        if QUALITY_RE.match(tok) or QUALITY_RE.match(tok.split("-")[0]):
            tail = rest[tm.start():]
            break
    return {"prefix": stem[:m.start("tag")], "sep": sep, "season": int(m.group("season")), "eps": eps, "tail": tail}


def title_segments(filename):
    """Episode titles between the tag and the release info, split on ' - ', ' & ', ' + '."""
    p = parse_name(filename)
    if not p:
        return []
    stem = os.path.splitext(filename)[0]
    rest = stem[_tag(stem).end("tag"):].lstrip(" ._-")
    if p["tail"] and rest.endswith(p["tail"]):
        rest = rest[:-len(p["tail"])]
    rest = re.sub(r"[._]", " ", rest).strip(" -")
    parts = (x.strip() for x in re.split(r"\s+[-&+]\s+|\s+-\s*|\s*-\s+", rest))
    return [x for x in parts if re.search(r"[A-Za-z0-9]", x)]


def series_key(rel):
    name = os.path.basename(rel)
    p = parse_name(name)
    base = p["prefix"] if p else os.path.basename(os.path.dirname(rel)) or name
    return re.sub(r"[^a-z0-9]", "", base.lower())


def output_names(rel, season, episodes):
    """One Sonarr-parsable name per part: <prefix>SxxEyy<sep><release tail>.mkv.
    An episode may be [season, episode] when one file holds stories from several seasons."""
    name = os.path.basename(rel)
    p = parse_name(name)
    if p:
        prefix, sep, tail = p["prefix"], p["sep"], p["tail"]
    else:
        prefix, sep, tail = os.path.splitext(name)[0] + ".", ".", ""
    names = []
    for ep in episodes:
        s_, e_ = (ep[0], ep[1]) if isinstance(ep, (list, tuple)) else (season, ep)
        n = "{}S{:02d}E{:02d}".format(prefix, s_, e_)
        names.append(n + (sep + tail if tail else "") + ".mkv")
    return names
