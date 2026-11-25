"""Daily Gotify digest of what the healer did."""

import time

from .arr import Gotify
from .cli import command
from .config import load
from .problems import load_all
from .store import Store

SECTIONS = [("fixed", "fixed"), ("awaiting_approval", "awaiting approval"), ("flagged", "flagged"), ("failed", "failed")]


def digest(cfg, since, store=None, gotify=None):
    store = store or Store(cfg.stores.get("library") or next(iter(cfg.stores.values())))
    counts = {}
    for p in load_all(store):
        if p.updated >= since:
            counts.setdefault(p.state, {}).setdefault(p.cls, 0)
            counts[p.state][p.cls] += 1
    lines = ["{}: {}".format(label, ", ".join("{} {}".format(c, n) for c, n in sorted(counts[state].items())))
             for state, label in SECTIONS if counts.get(state)]
    text = "\n".join(lines)
    if gotify is None and cfg.gotify_url and cfg.gotify_token:
        gotify = Gotify(cfg.gotify_url, cfg.gotify_token)
    if text and gotify:
        gotify.send("media-health daily", text, 3)
    return text


@command("digest", "send the daily Gotify summary")
def cmd_digest(args):
    print(digest(load(args.config) if args.config else load(), since=time.time() - args.hours * 3600))


cmd_digest.configure = lambda p: (p.add_argument("--hours", type=float, default=24), p.add_argument("--config"))
