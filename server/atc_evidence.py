"""Evidence inventories: incomplete reads never establish absence."""

from copy import deepcopy
from dataclasses import dataclass, field
import hashlib

from atc_payloads import comparison_row


def agent_id(session_key):
    tail = session_key.rsplit(" ", 1)[-1]
    return tail if tail.startswith("s_") else "a" + hashlib.blake2b(
        session_key.encode(), digest_size=4).hexdigest()


@dataclass
class Inventory:
    key: str = "id"
    rows: dict = field(default_factory=dict)
    observations: dict = field(default_factory=dict)
    complete: bool = False
    observed_at: int | None = None
    confirmed_at: int | None = None
    unconfirmed_since: int | None = None
    budget_stale: bool = False
    stale: bool = True
    source: str = ""
    data_revision: int = 0
    resource: str | None = None

    @property
    def needs_source_read(self):
        return self.observed_at is None

    def read(self, rows, *, complete, at, source):
        """A read covers this inventory's entire declared scope.

        Callers collect all pages before replacing anything. Partial rows can
        add knowledge, but cannot delete retained rows or certify absence.
        """
        incoming = {str(row[self.key]): deepcopy(row) for row in rows}
        self.data_revision += 1
        if complete:
            self.rows = incoming
            self.observations = {}
            self.confirmed_at = at
            self.unconfirmed_since = None
            self.budget_stale = False
        else:
            self.rows.update(incoming)
            for observation in self.observations.values():
                observation["freshness"] = "stale"
        for key in incoming:
            self.observations[key] = {
                "status": "known", "freshness": "live" if complete else "stale",
                "observedAt": at, "source": source, "complete": complete,
            }
        self.complete = complete
        self.stale = not complete
        self.observed_at = at
        self.source = source

    def invalidate(self):
        self.stale = True
        for observation in self.observations.values():
            observation["freshness"] = "stale"

    def mark_unconfirmed(self, at):
        """Keep completed data while recording that its feed missed an outage."""
        if self.complete and self.unconfirmed_since is None:
            self.unconfirmed_since = at

    def same_row(self, old, row):
        return comparison_row(self.resource, old) == comparison_row(self.resource, row)

    def payload(self, row, *, at, source, policy):
        """Only the follower's version-verified resource policy calls this.

        Immutable rows deduplicate by identity. Strict versions order mutable
        rows against reads and buffered events. Neither policy grants deletion.
        """
        key = str(row[self.key])
        old = self.rows.get(key)
        if policy == "immutable":
            if old is not None:
                if not self.same_row(old, row):
                    self.invalidate()
                    return False
                return True
        elif policy == "strict-version":
            version = row.get("rowVersion")
            if not isinstance(version, int):
                return False
            if old is not None:
                previous = old.get("rowVersion")
                if not isinstance(previous, int):
                    return False
                if version < previous:
                    return True
                if version == previous and not self.same_row(old, row):
                    self.invalidate()
                    return False
        else:
            raise ValueError("payload requires an established resource policy")
        self.rows[key] = deepcopy(row)
        self.data_revision += 1
        self.observations[key] = {
            "status": "known", "freshness": "live", "observedAt": at,
            "source": source, "complete": True,
        }
        # A new row does not prove that the rest of the inventory is complete.
        return True

    def evidence(self):
        freshness = ("stale" if self.stale or self.budget_stale else
                     "unconfirmed" if self.unconfirmed_since is not None else "live")
        return {
            "status": "known" if self.complete else "unknown",
            "freshness": freshness,
            "observedAt": self.observed_at, "source": self.source,
            "complete": self.complete, "unconfirmedSince": self.unconfirmed_since,
        }

    def evidence_for(self, row_id):
        """Return row evidence with inventory-wide stale/outage state applied."""
        observation = self.observations.get(str(row_id))
        fact = dict(observation) if observation is not None else self.evidence()
        if self.stale or self.budget_stale:
            fact["freshness"] = "stale"
        elif self.unconfirmed_since is not None:
            fact["freshness"] = "unconfirmed"
        fact["unconfirmedSince"] = self.unconfirmed_since
        return fact


def combined_evidence(*facts):
    known = bool(facts) and all(f["status"] == "known" for f in facts)
    times = [f["observedAt"] for f in facts if f.get("observedAt") is not None]
    unconfirmed = [f["unconfirmedSince"] for f in facts
                   if isinstance(f.get("unconfirmedSince"), (int, float))]
    if any(f["freshness"] == "stale" for f in facts):
        freshness = "stale"
    elif unconfirmed or any(f["freshness"] == "unconfirmed" for f in facts):
        freshness = "unconfirmed"
    else:
        freshness = "live" if facts and all(f["freshness"] == "live" for f in facts) else "stale"
    return {
        "status": "known" if known else "unknown",
        "freshness": freshness,
        "observedAt": min(times) if times else None,
        "source": sorted({s for f in facts for s in (
            f["source"] if isinstance(f["source"], list) else [f["source"]]) if s}),
        "complete": known, "unconfirmedSince": min(unconfirmed) if unconfirmed else None,
    }


def evidence_stage(item, assignments, attests, *, complete, summary=None, has_open=None,
                   review_timing_complete=True):
    """The canonical stages inventory actual evidence, without filling steps."""
    if not complete:
        return None
    if has_open is None:
        has_open = any(a["state"] == "open" for a in assignments)
    if item["state"] == "closed" and not has_open:
        return 6
    if summary is None:
        from atc_summary import summarize
        summary = summarize("attests", attests)
    kinds, verdicts = summary["kinds"], summary["verdicts"]
    stage = 0
    if "progress" in kinds:
        stage = 1
    if "tests-passed" in verdicts:
        stage = 2
    if "completion" in kinds:
        stage = 3
    if set(verdicts) & {"reviewed-clean", "spec-reviewed", "verified"}:
        stage = 4
    clean = summary["latest"].get("reviewed-clean")
    tested = summary["latest"].get("tests-passed")
    review_stale = clean is not None and tested is not None and tested > clean + 300_000
    if "completion" in kinds and "reviewed-clean" in verdicts and not has_open:
        if "tests-passed" in verdicts and not review_timing_complete:
            return None
        if not review_stale:
            stage = 5
    return stage


def code_state(assignments, producer_refs, *, complete):
    if producer_refs or any(a.get("effectKind") in {
            "code", "release", "live_mutation"} for a in assignments):
        return True
    if complete and assignments and all(a.get("effectKind") for a in assignments):
        return False
    return None


def merge_ring(stage, merged, ready, code):
    if stage is None or stage < 5:
        return None
    if merged is True:
        return "black"
    if ready is True:
        return "green"
    if code is False:
        return "light-gray"
    if code is True:
        # Yellow means the item is code but the canonical branch has not
        # confirmed it merged. That includes both an unknown lookup and a
        # confirmed negative lookup.
        return "yellow"
    return None


def turn_state(turns, *, complete):
    """A pending wake or a coarse session status cannot prove a queued turn."""
    if any(t.get("startedAt") is not None and t.get("endedAt") is None for t in turns):
        return "run"
    if any(t.get("startedAt") is None and t.get("endedAt") is None for t in turns):
        return "wait"
    return "idle" if complete else None


def merge_value_for_refs(observation, refs, refs_complete=True):
    """A positive proof survives additions only while all its refs remain."""
    if observation.get("value") is True and not refs_complete:
        return True
    proof_refs = observation.get("refs")
    if proof_refs == refs:
        return observation.get("value")
    # The aggregate resolver does not identify which ref proved the merge, so
    # retain its full original ref set rather than guessing a proving subset.
    if (observation.get("value") is True and proof_refs
            and all(ref in refs for ref in proof_refs)):
        return True
    return None


def fold_artifact_activity(activity, rows):
    for row in rows:
        wid = row.get("workItemId")
        times = [row.get(key) for key in ("createdAt", "updatedAt")]
        times = [at for at in times if isinstance(at, (int, float))
                 and not isinstance(at, bool) and 0 < at < float("inf")]
        if wid and times:
            activity[wid] = max(activity.get(wid, 0), *times)


class ArtifactActivity:
    """Fold a paged artifact read without retaining the individual rows."""

    def __init__(self):
        self.activity = {}

    def add(self, rows):
        fold_artifact_activity(self.activity, rows)


class ArtifactInventory(Inventory):
    """Artifact history contributes only a per-item activity maximum."""

    def __init__(self):
        super().__init__("artifactId", resource="artifacts")
        self.activity = {}
        self.released = False

    def refresh_activity(self, *, replace=False):
        if replace:
            self.activity = {}
        fold_artifact_activity(self.activity, self.rows.values())

    def read_activity(self, activity, *, complete, at, source):
        self.read([], complete=complete, at=at, source=source)
        for wid, timestamp in activity.items():
            self.activity[wid] = max(self.activity.get(wid, 0), timestamp)
        self.release_rows()

    def read(self, rows, *, complete, at, source):
        super().read(rows, complete=complete, at=at, source=source)
        self.refresh_activity(replace=complete)
        if complete:
            self.released = False

    def payload(self, row, *, at, source, policy):
        if self.released:
            # The old row may have moved to another item or supplied its
            # maximum. A complete reread resolves that without an ID ledger.
            return False
        accepted = super().payload(row, at=at, source=source, policy=policy)
        if accepted:
            self.refresh_activity(replace=True)
        return accepted

    def release_rows(self):
        self.rows.clear()
        self.observations.clear()
        self.released = True


class HistoryInventory(Inventory):
    """Current facts plus a short raw window, never the full history corpus."""

    def __init__(self, resource):
        from atc_summary import HISTORY_KEYS, summarize
        from atc_contributions import AttestFrontier
        super().__init__(HISTORY_KEYS[resource], resource=resource)
        self.keep_ids = set()
        self.fingerprint = None
        self.raw_expiry = None
        self._pruned_keep_ids = None
        self.folded = summarize(resource, ())
        self._restored_source = False
        if resource == "attests":
            self.attest_frontier = AttestFrontier()

    @property
    def needs_source_read(self):
        return self._restored_source or super().needs_source_read

    def restore_attest_contribution(self, contribution):
        """Restore released facts without completing this scope's discovery.

        A membership read recreates construction rows, not attest observations.
        Keep the prior actual observation and fold. A complete, non-stale
        observation keeps its completion credit, like any retained scope; only
        an incomplete or stale one still needs its scoped read. The flag is
        scheduling state, not confirmation. Never overwrite an observed/partial
        inventory or an accepted raw row.
        """
        if (self.resource != 'attests' or self.observed_at is not None
                or self.rows or self.folded['count'] or self.fingerprint is not None
                or contribution.evidence.observed_at is None):
            return False
        facts = contribution.evidence.publication()
        self.folded = contribution.attests.summary()
        self.attest_frontier = contribution.attests.frontier
        self.fingerprint = contribution.detail_fingerprint
        self.complete = facts['complete']
        self.stale = facts['freshness'] == 'stale'
        self.observed_at = facts['observedAt']
        self.confirmed_at = facts['observedAt'] if facts['complete'] else None
        self.unconfirmed_since = facts.get('unconfirmedSince')
        self.source = facts['source']
        self._restored_source = not self.complete or self.stale
        self.data_revision += 1
        return True

    def read_fold(self, fold, *, complete, at, source):
        from atc_summary import summarize
        previous = self.folded
        # A notice can establish positive attest facts before any read. A
        # first partial response cannot overwrite those facts with a subset.
        first_read = (self.observed_at is None and
                      not (self.resource == 'attests' and self.data_revision))
        self.keep_ids = fold.keep_ids
        super().read(fold.rows.values(), complete=complete, at=at, source=source)
        self._restored_source = False
        if complete or first_read:
            self.fingerprint = fold.fingerprint.hexdigest()
            self.folded = fold.summary
            if self.resource == "attests":
                self.attest_frontier = fold.attest_frontier
        else:
            # A partial walk cannot subtract previously established facts or
            # add its counts to them: the walks overlap. Keep counted evidence
            # unconfirmed until an authoritative complete walk replaces it.
            self.folded = previous
            for name in ("activity", "recentActivity"):
                values = [v for v in (previous[name], fold.summary[name]) if v is not None]
                previous[name] = max(values) if values else None
            for name in ("latest", "authors", "assignmentActivity", "jobRefActivity"):
                for key, value in fold.summary[name].items():
                    previous[name][key] = max(previous[name].get(key, 0), value)
            # Current rows can still establish a newer turn state or mark.
            current = summarize(self.resource, self.rows.values(), now=at)
            previous["live"] = current["live"]
            if self.resource in {"messages", "wakes"}:
                marks = {str(row[self.key]): row for row in previous["marks"]}
                marks.update((str(row[self.key]), row) for row in fold.summary["marks"])
                marks.update((str(row[self.key]), row) for row in current["marks"])
                field = "at" if self.resource == "messages" else "firedAt"
                previous["marks"] = sorted(marks.values(), key=lambda row: row[field], reverse=True)
        self.prune(at, force=True)
        # Identity of the last source read also pins on-demand detail pages.
        # Partial completeness remains independent of its text fingerprint.
        self.fingerprint = fold.fingerprint.hexdigest()

    def prune(self, now, *, force=False):
        from atc_summary import HISTORY_TIMES
        if (not force and self.keep_ids == self._pruned_keep_ids
                and (self.raw_expiry is None or self.raw_expiry > now)):
            if self.resource in {"messages", "wakes"}:
                field = "at" if self.resource == "messages" else "firedAt"
                self.folded["marks"][:] = [row for row in self.folded["marks"]
                                          if row[field] > now - 300_000]
            return
        self._pruned_keep_ids = set(self.keep_ids)
        self.raw_expiry = None
        timestamp = HISTORY_TIMES[self.resource]
        for key, row in list(self.rows.items()):
            if self.resource == "wakes" and key in self.keep_ids:
                self.rows[key] = comparison_row("wakes", row)
                self.observations.pop(key, None)
                continue
            at = row.get(timestamp)
            if isinstance(at, (int, float)) and at + 60_000 > now:
                self.raw_expiry = min(self.raw_expiry, at + 60_000) if self.raw_expiry is not None else at + 60_000
            if self.resource == "turns" and row.get("endedAt") is None:
                if not isinstance(at, (int, float)) or at <= now - 60_000:
                    self.rows[key] = comparison_row("turns", row)
                    self.observations.pop(key, None)
                continue
            if not isinstance(at, (int, float)) or at <= now - 60_000:
                del self.rows[key]
                self.observations.pop(key, None)
        if self.resource in {"messages", "wakes"}:
            field = "at" if self.resource == "messages" else "firedAt"
            self.folded["marks"][:] = [row for row in self.folded["marks"]
                                      if row[field] > now - 300_000]

    def payload(self, row, *, at, source, policy):
        from atc_summary import HISTORY_TIMES, summarize, apply_attest_notice
        key = str(row[self.key])
        old = self.rows.get(key)
        if self.resource == "attests":
            if not self.attest_frontier.usable(row):
                return False
            if old is not None and not self.same_row(old, row):
                self.invalidate()
                return False
            if self.attest_frontier.includes(row):
                return True
            revision = self.data_revision
            if not super().payload(row, at=at, source=source, policy=policy):
                return False
            self.attest_frontier = apply_attest_notice(self.folded, self.attest_frontier, row)
            # A partial read can retain this raw row without counting it in
            # the held complete fold. Its later notice changes that fold even
            # if the raw immutable row was already present.
            if self.data_revision == revision:
                self.data_revision += 1
            self.prune(at, force=True)
            return True
        timestamp = row.get(HISTORY_TIMES[self.resource])
        if old is None and (not isinstance(timestamp, (int, float))
                            or timestamp <= (self.folded["recentActivity"] or 0)):
            # An old identity may already have been counted and discarded.
            # The authoritative scoped read resolves it without an ID ledger.
            return False
        if not super().payload(row, at=at, source=source, policy=policy):
            return False
        if self.same_row(old, self.rows.get(key)):
            return True
        if old is None:
            summarize(self.resource, (row,), into=self.folded, now=at)
        elif self.resource in {"turns", "wakes"}:
            current = summarize(self.resource, self.rows.values(), now=at)
            self.folded["live"] = current["live"]
            if self.resource == "wakes":
                marks = {str(mark[self.key]): mark for mark in self.folded["marks"]}
                marks.pop(key, None)
                marks.update((str(mark[self.key]), mark) for mark in current["marks"])
                self.folded["marks"] = sorted(marks.values(),
                                              key=lambda mark: mark["firedAt"], reverse=True)
            for name in ("activity", "recentActivity"):
                values = [v for v in (self.folded[name], current[name]) if v is not None]
                self.folded[name] = max(values) if values else None
            for name in ("assignmentActivity", "jobRefActivity"):
                for key, when in current[name].items():
                    self.folded[name][key] = max(self.folded[name].get(key, 0), when)
        self.prune(at, force=True)
        return True
