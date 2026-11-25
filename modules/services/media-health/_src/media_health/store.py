"""The JSON store shared by the Atlas services and the review GUI:
<out>/.splitdb/<kind>/<sha1(rel)[:20]>.json plus a few summary files.
Every write goes to a temp file in the same directory and is renamed into place, so a reader
(possibly over SMB) never sees a half-written record."""

import hashlib
import json
import os
import tempfile

KINDS = ("scan", "keyframes", "decision", "done", "problems", "approvals")


def write_json(path, data):
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, separators=(",", ":"))
        umask = os.umask(0)
        os.umask(umask)
        os.chmod(tmp, 0o666 & ~umask)       # mkstemp creates 0600; match a normal open()
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except FileNotFoundError:
            pass
        raise


def _read(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


class Store:
    def __init__(self, out):
        self.out = out
        self.db = os.path.join(out, ".splitdb")
        for k in KINDS + ("tmp", "series"):
            os.makedirs(os.path.join(self.db, k), exist_ok=True)

    @staticmethod
    def key(rel):
        return hashlib.sha1(rel.encode()).hexdigest()[:20]

    def path(self, kind, rel):
        return os.path.join(self.db, kind, self.key(rel) + ".json")

    def get(self, kind, rel):
        return _read(self.path(kind, rel), None)

    def put(self, kind, rel, data):
        write_json(self.path(kind, rel), data)

    def delete(self, kind, rel):
        try:
            os.remove(self.path(kind, rel))
        except FileNotFoundError:
            pass

    def all(self, kind):
        out = {}
        d = os.path.join(self.db, kind)
        for name in os.listdir(d):
            if name.endswith(".json") and not name.startswith("."):
                rec = _read(os.path.join(d, name), None)
                if isinstance(rec, dict) and "rel" in rec:
                    out[rec["rel"]] = rec
        return out

    def index(self):
        """Scan summaries (no keyframes) in one file, so the GUI loads fast over SMB."""
        return _read(os.path.join(self.db, "index.json"), {})

    def write_index(self, idx):
        write_json(os.path.join(self.db, "index.json"), idx)

    def done_index(self):
        """done.json (written on the server; SMB directory listings can be stale) overlaid with
        whatever records the local listing does show, which are always at least as new."""
        idx = _read(os.path.join(self.db, "done.json"), {})
        idx.update(self.all("done"))
        return idx

    def write_done_index(self):
        write_json(os.path.join(self.db, "done.json"), self.all("done"))

    def sonarr(self):
        return _read(os.path.join(self.db, "sonarr.json"), {})

    def write_sonarr(self, data):
        write_json(os.path.join(self.db, "sonarr.json"), data)

    def series(self, inst, sid):
        return _read(os.path.join(self.db, "series", "{}-{}.json".format(inst, sid)), [])

    def write_series(self, inst, sid, eps):
        write_json(os.path.join(self.db, "series", "{}-{}.json".format(inst, sid)), eps)
