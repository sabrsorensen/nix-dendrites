"""In-memory Sonarr/Radarr that behave like the real APIs for the calls heal makes."""


class FakeSonarr:
    def __init__(self, name, root, series_id=7, episodes=None, preferred_indexer=1):
        self.inst = type("I", (), {"name": name, "kind": "sonarr", "root_folders": [root]})()
        self.series_id, self.preferred_indexer = series_id, preferred_indexer
        self.eps = episodes or []          # [{id, s, e, title, file_id, file}]
        self.calls, self.releases_ = [], []
        self.import_works = True

    def root_folders(self):
        return self.inst.root_folders

    def parse(self, title):
        self.calls.append(("parse", title))
        return {"series": {"id": self.series_id, "title": "Show"}}

    def episodes(self, series_id):
        out = []
        counts = {}
        for e in self.eps:
            if e.get("file_id"):
                counts[e["file_id"]] = counts.get(e["file_id"], 0) + 1
        for e in self.eps:
            out.append(dict(e, runtime=11, file_eps=counts.get(e.get("file_id"), 0), scene=None))
        return out

    def manual_import_preview(self, path):
        return {"path": path, "quality": {"quality": {"id": 3}}, "languages": [{"id": 1}]}

    def manual_import(self, files, import_mode="move"):
        self.calls.append(("manual_import", files, import_mode))
        if self.import_works:
            new_id = 1000 + len(self.calls)
            for f in files:
                for e in self.eps:
                    if e["id"] in f["episodeIds"]:
                        new_id += 1
                        e["file_id"], e["file"] = new_id, f["path"]
        return {"id": 99}

    def command_status(self, cid):
        return {"id": cid, "status": "completed"}

    def rescan(self, series_id):
        self.calls.append(("rescan", series_id))

    def remove_from_queue(self, qid):
        self.calls.append(("remove_from_queue", qid))

    def releases_for_episode(self, episode_id):
        return self.releases_

    def grab(self, release, allow_fallback=False):
        self.calls.append(("grab", release["guid"]))


class FakeRadarr:
    def __init__(self, name, root):
        self.inst = type("I", (), {"name": name, "kind": "radarr", "root_folders": [root]})()
        self.calls = []

    def root_folders(self):
        return self.inst.root_folders

    def movie_for_path(self, path):
        return {"id": 12}

    def rescan_movie(self, movie_id):
        self.calls.append(("rescan_movie", movie_id))


class FakeGotify:
    def __init__(self):
        self.sent = []

    def send(self, title, message, priority=5):
        self.sent.append((title, message, priority))


def add_series(fake, series):
    """series: {id: [episode dicts]} for library-wide queries."""
    fake.all_series = series
    fake.series = lambda: [{"id": sid} for sid in series]
    real = fake.episodes

    def episodes(sid):
        fake.eps = series[sid]
        return real(sid)
    fake.episodes = episodes
