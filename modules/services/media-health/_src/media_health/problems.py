"""Problem records: one per (file, class), kept in the library store's `problems` kind."""

import time
from dataclasses import asdict, dataclass, field

STATES = ("new", "fixing", "fixed", "awaiting_approval", "approved", "rejected", "failed", "flagged")


@dataclass
class Problem:
    file: str
    cls: str
    evidence: dict = field(default_factory=dict)
    priority: int = 0
    state: str = "new"
    updated: int = 0
    created: int = 0
    notified: bool = False

    @property
    def key(self):
        return "{}:{}".format(self.cls, self.file)

    def to_dict(self):
        return dict(asdict(self), rel=self.key)

    @classmethod
    def from_dict(cls, d):
        return cls(**{k: d[k] for k in cls.__dataclass_fields__ if k in d})

    def save(self, store):
        self.updated = int(time.time())
        store.put("problems", self.key, self.to_dict())


def record(store, problem):
    """Add or refresh a problem. A pending one keeps its state; a fixed one is re-opened."""
    old = store.get("problems", problem.key)
    if old:
        p = Problem.from_dict(old)
        p.evidence.update(problem.evidence)
        if p.state == "fixed":
            p.state, p.notified = "new", False
    else:
        p = problem
        p.created = p.created or int(time.time())
    p.save(store)
    return p


def load_all(store):
    return [Problem.from_dict(d) for d in store.all("problems").values()]
