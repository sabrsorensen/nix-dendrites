"""The logic behind the Approvals tab: what waits for a human, and recording their decision
(an atomic JSON write the Atlas healer picks up)."""

import time

from media_health.problems import load_all


def pending(store):
    decided = set(store.all("approvals"))
    return [p.to_dict() for p in sorted(load_all(store), key=lambda p: (-p.priority, p.created))
            if p.state == "awaiting_approval" and p.key not in decided]


def decide(store, key, decision, by):
    if decision not in ("approve", "reject"):
        raise ValueError("decision must be approve or reject, not {!r}".format(decision))
    store.put("approvals", key, {"rel": key, "decision": decision, "by": by, "at": int(time.time())})
