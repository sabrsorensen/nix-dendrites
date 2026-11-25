"""Clients for Sonarr/Radarr (v3 API), Tautulli and Gotify. stdlib urllib only."""

import json
import os
import urllib.parse
import urllib.error
import urllib.request

from .config import missing_secret


class GrabRefused(Exception):
    """A release from a non-preferred indexer was offered without allow_fallback."""


def _request(method, url, headers=None, body=None, timeout=60):
    data = json.dumps(body).encode() if body is not None else None
    h = dict(headers or {})
    if data is not None:
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        try:                                   # Tautulli/*arr explain errors in their JSON body
            j = json.loads(body)
            body = (j.get("response") or {}).get("message") or j.get("message") or body
        except (ValueError, AttributeError):
            pass
        raise RuntimeError("{} {} -> HTTP {}: {}".format(method, url.split("?")[0], e.code, str(body)[:300])) from None
    return json.loads(raw) if raw else None


def instance_for_path(path, instances):
    """The *arr instance whose root folder holds `path` (longest matching root wins)."""
    best, best_len = None, -1
    for inst in instances:
        for root in inst.root_folders:
            root = root.rstrip("/") + "/"
            if path.startswith(root) and len(root) > best_len:
                best, best_len = inst, len(root)
    return best


class _Arr:
    def __init__(self, instance):
        self.inst = instance

    def call(self, method, path, body=None, **query):
        if not self.inst.key:
            raise missing_secret(self.inst.key_env or self.inst.name)
        url = self.inst.url + "/api/v3/" + path + ("?" + urllib.parse.urlencode(query) if query else "")
        return _request(method, url, {"X-Api-Key": self.inst.key}, body)

    def get(self, path, **query):
        return self.call("GET", path, **query)

    def command(self, name, **fields):
        return self.call("POST", "command", dict(name=name, **fields))

    def root_folders(self):
        return [r["path"] for r in self.get("rootfolder")]


class Sonarr(_Arr):
    def __init__(self, instance, preferred_indexer=1):
        super().__init__(instance)
        self.preferred_indexer = preferred_indexer

    def parse(self, title):
        return self.get("parse", title=title)

    def series(self):
        return self.get("series")

    def episodes(self, series_id):
        """[{s, e, title, overview, runtime, file_eps, file, scene}]; file_eps: 0 = no file,
        1 = its own file, 2+ = shares a multi-episode file."""
        raw = self.get("episode", seriesId=series_id)
        files = {f["id"]: f for f in self.get("episodefile", seriesId=series_id)}
        per_file = {}
        for e in raw:
            if e.get("hasFile") and e.get("episodeFileId"):
                per_file[e["episodeFileId"]] = per_file.get(e["episodeFileId"], 0) + 1
        out = []
        for e in raw:
            f = files.get(e.get("episodeFileId")) or {}
            out.append({"id": e.get("id"), "s": e["seasonNumber"], "e": e["episodeNumber"],
                        "title": e.get("title") or "", "overview": e.get("overview") or "",
                        "runtime": e.get("runtime") or 0,
                        "file_eps": per_file.get(e.get("episodeFileId"), 0) if e.get("hasFile") else 0,
                        "file": f.get("path"), "file_id": f.get("id"), "scene": f.get("sceneName")})
        return out

    def queue(self, series_id):
        return self.get("queue/details", seriesId=series_id)

    def remove_from_queue(self, queue_id):
        """Stop Sonarr tracking a download. Never removes it from the client or blocklists it."""
        return self.call("DELETE", "queue/{}".format(int(queue_id)), removeFromClient="false", blocklist="false")

    def releases(self, series_id, season):
        return self.get("release", seriesId=series_id, seasonNumber=season)

    def grab(self, release, allow_fallback=False):
        if release.get("indexerId") != self.preferred_indexer and not allow_fallback:
            raise GrabRefused("{} is from indexer {}, not the preferred {}".format(
                release.get("title"), release.get("indexerId"), self.preferred_indexer))
        return self.call("POST", "release", {"guid": release["guid"], "indexerId": release["indexerId"]})

    def manual_import_preview(self, path):
        """Sonarr's parse of one file (quality, languages) as ManualImport wants it, or None."""
        items = self.get("manualimport", folder=os.path.dirname(path), filterExistingFiles="false")
        return next((i for i in items if i.get("path") == path), None)

    def releases_for_episode(self, episode_id):
        return self.get("release", episodeId=episode_id)

    def manual_import(self, files, import_mode="move"):
        """files: [{path, seriesId, episodeIds, ...}] as Sonarr's ManualImport command takes them."""
        return self.command("ManualImport", files=files, importMode=import_mode)

    def rescan(self, series_id):
        return self.command("RescanSeries", seriesId=series_id)

    def command_status(self, command_id):
        return self.get("command/{}".format(int(command_id)))


class Radarr(_Arr):
    def rescan_movie(self, movie_id):
        return self.command("RescanMovie", movieId=movie_id)

    def movie_for_path(self, path):
        folder = os.path.dirname(path).rstrip("/")
        return next((m for m in self.get("movie") if (m.get("path") or "").rstrip("/") == folder), None)


class Tautulli:
    def __init__(self, url, key, page=500):
        if not key:
            raise missing_secret("TAUTULLI_API_KEY")
        self.url, self.key, self.page = url.rstrip("/"), key, page

    def call(self, cmd, **params):
        q = urllib.parse.urlencode(dict(params, apikey=self.key, cmd=cmd))
        res = _request("GET", self.url + "/api/v2?" + q)["response"]
        if res.get("result") != "success":
            raise RuntimeError("Tautulli {}: {}".format(cmd, res.get("message")))
        return res["data"]

    def activity(self):
        return self.call("get_activity").get("sessions", [])

    def history(self, **filters):
        out, start = [], 0
        while True:
            d = self.call("get_history", start=start, length=self.page, **filters)
            rows = d.get("data", [])
            out += rows
            start += len(rows)
            if not rows or start >= d.get("recordsFiltered", 0):
                return out

    def metadata(self, rating_key):
        return self.call("get_metadata", rating_key=rating_key)

    def stream_data(self, row_id):
        return self.call("get_stream_data", row_id=row_id)

    def plex_log(self, window=1000):
        return self.call("get_plex_log", window=window)


class Gotify:
    def __init__(self, url, token):
        if not token:
            raise missing_secret("GOTIFY_TOKEN")
        self.url, self.token = url.rstrip("/"), token

    def send(self, title, message, priority=5):
        return _request("POST", self.url + "/message", {"X-Gotify-Key": self.token},
                        {"title": title, "message": message, "priority": priority})
