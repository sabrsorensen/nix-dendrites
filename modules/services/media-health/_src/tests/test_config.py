import json

import pytest

from media_health.config import ConfigError, load

ATLAS = {
    "data_root": "/AnomalyRealm/media",
    "stores": {"downloads": "/AnomalyRealm/media/downloads/split", "library": "/AnomalyRealm/media/downloads/split-library"},
    "roots": {"downloads": "/AnomalyRealm/media/downloads/completed/sonarr", "library": "/AnomalyRealm/media"},
    "instances": [
        {"name": "sonarr", "kind": "sonarr", "url": "http://127.0.0.1:8989", "key_env": "SONARR_API_KEY"},
        {"name": "radarr4k", "kind": "radarr", "url": "http://127.0.0.1:7879", "key_env": "RADARR4K_API_KEY"},
    ],
    "tautulli_url": "http://127.0.0.1:8181/tautulli",
    "gotify_url": "http://127.0.0.1:8070",
    "probation": True, "auto_redownload": False, "btn_indexer_id": 1, "jobs": 24, "governor_idle_minutes": 5,
    "theme_series": [{"pattern": "SpongeBob.SquarePants.S0[1-5]", "theme_end": [38, 75], "skip": ["S05E02"]}],
}
SECRETS = {"SONARR_API_KEY": "s", "RADARR4K_API_KEY": "r", "TAUTULLI_API_KEY": "t", "GOTIFY_TOKEN": "g"}


def write(tmp_path, data):
    p = tmp_path / "config.json"
    p.write_text(json.dumps(data))
    return str(p)


def test_load_merges_env_secrets(tmp_path):
    cfg = load(write(tmp_path, ATLAS), env=SECRETS)
    assert [(i.name, i.kind, i.key) for i in cfg.instances] == [("sonarr", "sonarr", "s"), ("radarr4k", "radarr", "r")]
    assert (cfg.tautulli_key, cfg.gotify_token) == ("t", "g")
    assert cfg.stores["library"] == "/AnomalyRealm/media/downloads/split-library"
    assert cfg.probation is True and cfg.btn_indexer_id == 1


def test_missing_secret_raises_config_error_naming_it(tmp_path):
    env = dict(SECRETS)
    del env["RADARR4K_API_KEY"]
    with pytest.raises(ConfigError, match="RADARR4K_API_KEY"):
        load(write(tmp_path, ATLAS), env=env)


def test_workstation_config_without_urls_needs_no_secrets(tmp_path):
    ws = {"data_root": "/mnt/media", "stores": {"downloads": "/mnt/media/downloads/split"},
          "roots": {"downloads": "/mnt/media/downloads/completed/sonarr"}}
    cfg = load(write(tmp_path, ws), env={})
    assert cfg.instances == [] and cfg.tautulli_url is None and cfg.probation is True
