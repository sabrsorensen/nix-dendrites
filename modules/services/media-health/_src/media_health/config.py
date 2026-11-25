"""/etc/media-health/config.json (written by the NixOS module) + secrets from the environment
(the sops dotenv file loaded by systemd's EnvironmentFile)."""

import json
import os
from dataclasses import dataclass, field

DEFAULT_PATH = "/etc/media-health/config.json"


class ConfigError(Exception):
    pass


@dataclass
class Instance:
    name: str
    kind: str          # sonarr | radarr
    url: str
    key: str
    root_folders: list = field(default_factory=list)


@dataclass
class Config:
    data_root: str
    stores: dict
    roots: dict
    instances: list = field(default_factory=list)
    tautulli_url: str | None = None
    tautulli_key: str | None = None
    gotify_url: str | None = None
    gotify_token: str | None = None
    probation: bool = True
    auto_redownload: bool = False
    btn_indexer_id: int = 1
    jobs: int = 4
    gpu_jobs: int = 0
    governor_idle_minutes: float = 5
    theme_series: list = field(default_factory=list)
    state_dir: str = "/var/lib/media-health"
    # the video libraries under data_root - nothing outside them is ever checked, fixed or linked
    library_dirs: list = field(default_factory=lambda: ["tv_shows", "4k_shows", "anime", "movies", "4k_movies"])


def _secret(env, name):
    v = env.get(name)
    if not v:
        raise ConfigError("missing secret {} (expected in the media-health environment file)".format(name))
    return v


def load(path=DEFAULT_PATH, env=None):
    env = os.environ if env is None else env
    try:
        with open(path) as f:
            raw = json.load(f)
    except (OSError, ValueError) as e:
        raise ConfigError("can't read {}: {}".format(path, e)) from e
    instances = [Instance(name=i["name"], kind=i["kind"], url=i["url"].rstrip("/"),
                          key=_secret(env, i["key_env"]), root_folders=i.get("root_folders", []))
                 for i in raw.get("instances", [])]
    tautulli_url, gotify_url = raw.get("tautulli_url"), raw.get("gotify_url")
    known = set(Config.__dataclass_fields__) - {"instances", "tautulli_key", "gotify_token"}
    rest = {k: v for k, v in raw.items() if k in known}
    return Config(**rest, instances=instances,
                  tautulli_key=_secret(env, "TAUTULLI_API_KEY") if tautulli_url else None,
                  gotify_token=_secret(env, "GOTIFY_TOKEN") if gotify_url else None)
