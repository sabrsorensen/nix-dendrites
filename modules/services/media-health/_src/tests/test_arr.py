import pytest

from media_health.arr import Gotify, GrabRefused, Radarr, Sonarr, Tautulli, instance_for_path
from media_health.config import Instance
from tests.fakehttp import FakeServer


@pytest.fixture
def server():
    s = FakeServer({})
    yield s
    s.close()


def inst(server, name="sonarr", kind="sonarr", roots=()):
    return Instance(name=name, kind=kind, url=server.url, key="k-" + name, root_folders=list(roots))


def test_instance_for_path_picks_owner_by_root_folder():
    a = Instance("sonarr", "sonarr", "u", "k", ["/x/shows"])
    b = Instance("sonarr4k", "sonarr", "u", "k", ["/x/4k_shows"])
    r = Instance("radarr4k", "radarr", "u", "k", ["/x/4k_movies"])
    assert instance_for_path("/x/4k_shows/Show/S1/a.mkv", [a, b, r]) is b
    assert instance_for_path("/x/shows/Show/S1/a.mkv", [a, b, r]) is a
    assert instance_for_path("/x/4k_movies/M (2020)/m.mkv", [a, b, r]) is r
    assert instance_for_path("/elsewhere/a.mkv", [a, b, r]) is None


def test_requests_carry_api_key(server):
    server.routes[("GET", "/api/v3/series")] = [{"id": 1, "title": "CatDog"}]
    assert Sonarr(inst(server)).series() == [{"id": 1, "title": "CatDog"}]
    assert server.calls[0]["headers"]["X-Api-Key"] == "k-sonarr"


def test_episodes_count_files_shared_by_episodes(server):
    server.routes[("GET", "/api/v3/episode")] = [
        {"seasonNumber": 1, "episodeNumber": 4, "title": "A", "runtime": 11, "hasFile": True, "episodeFileId": 9},
        {"seasonNumber": 1, "episodeNumber": 5, "title": "B", "runtime": 11, "hasFile": True, "episodeFileId": 9},
        {"seasonNumber": 1, "episodeNumber": 6, "title": "C", "runtime": 11, "hasFile": False, "episodeFileId": 0}]
    server.routes[("GET", "/api/v3/episodefile")] = [{"id": 9, "path": "/x/shows/S/a.mkv", "sceneName": "S.S01E04E05"}]
    eps = Sonarr(inst(server)).episodes(3)
    assert [(e["e"], e["file_eps"], e["file"]) for e in eps] == [(4, 2, "/x/shows/S/a.mkv"), (5, 2, "/x/shows/S/a.mkv"), (6, 0, None)]
    assert eps[0]["runtime"] == 11 and eps[0]["scene"] == "S.S01E04E05"


def test_remove_from_queue_keeps_client_download(server):
    server.routes[("DELETE", "/api/v3/queue/77")] = {}
    Sonarr(inst(server)).remove_from_queue(77)
    assert server.calls[0]["query"] == {"removeFromClient": "false", "blocklist": "false"}


def test_grab_refuses_non_btn_without_fallback(server):
    server.routes[("POST", "/api/v3/release")] = {}
    s = Sonarr(inst(server), preferred_indexer=1)
    with pytest.raises(GrabRefused):
        s.grab({"guid": "g2", "indexerId": 2, "title": "pack"})
    assert server.calls == []
    s.grab({"guid": "g1", "indexerId": 1, "title": "pack"})
    s.grab({"guid": "g2", "indexerId": 2, "title": "pack"}, allow_fallback=True)
    assert [c["body"] for c in server.calls] == [{"guid": "g1", "indexerId": 1}, {"guid": "g2", "indexerId": 2}]


def test_manual_import_payload(server):
    server.routes[("POST", "/api/v3/command")] = {"id": 5}
    Sonarr(inst(server)).manual_import([{"path": "/d/split/S.S01E04.mkv", "seriesId": 3, "episodeIds": [41]}])
    body = server.calls[0]["body"]
    assert body["name"] == "ManualImport" and body["importMode"] == "move"
    assert body["files"] == [{"path": "/d/split/S.S01E04.mkv", "seriesId": 3, "episodeIds": [41]}]


def test_radarr_rescan_movie(server):
    server.routes[("POST", "/api/v3/command")] = {"id": 6}
    Radarr(inst(server, "radarr4k", "radarr")).rescan_movie(12)
    assert server.calls[0]["body"] == {"name": "RescanMovie", "movieId": 12}


def test_tautulli_history_pages_until_done(server):
    rows = [{"id": i} for i in range(5)]

    def hist(q, _):
        start, length = int(q["start"]), int(q["length"])
        return {"response": {"result": "success", "data": {"recordsFiltered": 5, "data": rows[start:start + length]}}}
    server.routes[("GET", "/api/v2")] = hist
    t = Tautulli(server.url, "tk", page=2)
    assert [r["id"] for r in t.history(after="2026-11-01")] == [0, 1, 2, 3, 4]
    assert {c["query"]["cmd"] for c in server.calls} == {"get_history"}
    assert all(c["query"]["apikey"] == "tk" and c["query"]["after"] == "2026-11-01" for c in server.calls)


def test_gotify_send(server):
    server.routes[("POST", "/message")] = {"id": 1}
    Gotify(server.url, "gt").send("media-health", "3 files fixed", 4)
    c = server.calls[0]
    assert c["headers"]["X-Gotify-Key"] == "gt"
    assert c["body"] == {"title": "media-health", "message": "3 files fixed", "priority": 4}


def test_manual_import_preview_finds_the_file(server):
    server.routes[("GET", "/api/v3/manualimport")] = [{"path": "/d/a.mkv", "quality": {"q": 1}}, {"path": "/d/b.mkv", "quality": {"q": 2}}]
    assert Sonarr(inst(server)).manual_import_preview("/d/b.mkv")["quality"] == {"q": 2}
    assert server.calls[0]["query"] == {"folder": "/d", "filterExistingFiles": "false"}


def test_releases_for_episode(server):
    server.routes[("GET", "/api/v3/release")] = [{"guid": "g"}]
    assert Sonarr(inst(server)).releases_for_episode(41) == [{"guid": "g"}]
    assert server.calls[0]["query"] == {"episodeId": "41"}


def test_api_errors_carry_the_server_message(server):
    server.routes[("GET", "/api/v2")] = (400, {"response": {"result": "error", "message": "Invalid apikey", "data": {}}})
    with pytest.raises(RuntimeError, match="Invalid apikey"):
        Tautulli(server.url, "wrong").activity()
    server.routes[("GET", "/api/v3/series")] = (401, {"message": "Unauthorized"})
    with pytest.raises(RuntimeError, match="401.*Unauthorized"):
        Sonarr(inst(server)).series()
