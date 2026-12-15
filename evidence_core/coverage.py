"""Coverage of a claim, under a policy chosen by the reader.

A claim is **covered** when every project declaration in its ``meaning`` closure (the claim itself
included) has at least one review that *counts* under the reader's policy, and none has an open
problem. Upstream declarations are reported separately and, by default, not required.

Reviews are data; which ones count is the reader's policy. The same records serve a cautious
referee (people only, current reviews only) and a relaxed user (anyone, stale underneath accepted).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .dataset import Dataset, Decl
from . import records as rec
from .bridges import latest_carries
from . import status as st


@dataclass(frozen=True)
class Policy:
    """Which reviews count toward coverage."""

    #: Count reviews by AI agents.
    agents: bool = False
    #: Count acceptances whose subject changed underneath since (the declaration itself did not).
    stale_underneath: bool = False
    #: Count acceptances with caveats.
    caveats: bool = True
    #: Count reviews whose reviewer is the declaration's author.
    authors: bool = True
    #: Require upstream declarations in the closure to be reviewed too.
    upstream: bool = False
    #: Count reviews from the stores this one imports (S3, "Imported records").
    imported: bool = True
    #: Count reviews carried to the current version, by a bridge or a characterization (S3, "Carries").
    carried: bool = True


#: The policy's switches that decide whether a review counts (``upstream`` decides instead which
#: declarations a claim requires), in the order of a policy's key.
POLICY_SWITCHES = ("agents", "stale_underneath", "caveats", "authors", "imported", "carried")


def policy_key(policy: Policy) -> str:
    """The policy's switches as a string of 0s and 1s, in the order of ``POLICY_SWITCHES``: the key
    under which a page stores what a policy decides."""
    return "".join("1" if getattr(policy, k) else "0" for k in POLICY_SWITCHES)


def all_policies() -> list[Policy]:
    """Every setting of the switches: a static page computes each once, and the reader picks one."""
    return [Policy(**{k: bool(n >> (len(POLICY_SWITCHES) - 1 - i) & 1) for i, k in enumerate(POLICY_SWITCHES)})
            for n in range(1 << len(POLICY_SWITCHES))]


#: The state a record is in when it has no status: a problem or question is open, anything else
#: stands.
OPEN = "open"
STANDS = "stands"
#: Where a declaration stands under a policy (``Evidence.decl_state``).
COVERED, UNCOUNTED, STALE, UNREVIEWED, PROBLEM, DISPUTED = \
    "covered", "uncounted", "stale", "unreviewed", "problem", "disputed"
DECL_STATES = (COVERED, UNCOUNTED, STALE, UNREVIEWED, PROBLEM, DISPUTED)


@dataclass
class Evidence:
    """Every record about the current declarations, resolved against a dataset, and read as threads
    (S3, "Threads"): each record's latest status, the comments replying to it, and whether a later
    review by the same reviewer superseded it."""

    dataset: Dataset
    #: current declaration name → [(record, status)], reviews, tests, named results and comments
    by_decl: dict[str, list[tuple[dict, st.Status]]] = field(default_factory=dict)
    #: records whose subject has no current declaration
    orphans: list[tuple[dict, st.Status]] = field(default_factory=list)
    #: record id → the record
    by_id: dict[str, dict] = field(default_factory=dict)
    #: record id → the statuses about it, in time order
    statuses: dict[str, list[dict]] = field(default_factory=dict)
    #: record id → the comments replying to it, in time order
    replies: dict[str, list[dict]] = field(default_factory=dict)
    #: review id → the id of the later review, by the same reviewer, that superseded it
    superseded_by: dict[str, str] = field(default_factory=dict)
    #: problem record id → latest state ("open", "fixed", "intended", "invalid", "withdrawn")
    problem_state: dict[str, str] = field(default_factory=dict)
    #: imported record id → the store it comes from, ``{repo, name}``; the store's own records are
    #: not in it
    source: dict[str, dict] = field(default_factory=dict)

    @classmethod
    def resolve(cls, records: list[dict], dataset: Dataset, old: dict[str, Dataset] | None = None,
                sources: dict[str, dict] | None = None) -> "Evidence":
        """Resolves records against ``dataset``. ``old`` optionally maps commits to datasets of
        those commits, so that stale-underneath statuses can name what changed. ``sources`` maps the
        ids of imported records to the store each comes from, ``{repo, name}`` (S3, "Imported
        records"): an imported
        record whose subject is not a node here is left out, with the comments and statuses about
        it, and a status counts for a record only if it is held in the record's store or made by the
        record's maker. Records a reader of this version cannot use are left out
        (`records.readable`)."""
        ev = cls(dataset=dataset, source=dict(sources or {}))
        old = old or {}
        ordered = sorted((r for r in records if rec.readable(r)),
                         key=lambda r: (r.get("at", ""), r.get("id", "")))
        ev.by_id = {r["id"]: r for r in ordered if r.get("id")}
        irrelevant = (st.INCOMPARABLE, st.ORPHANED, st.UNAVAILABLE)
        dropped: set[str] = set()
        decl_of: dict[str, str] = {}
        statuses: list[dict] = []
        # a record's latest carry, held in the record's own store (S3)
        carried = {t: c for t, c in latest_carries(ordered).items()
                   if t in ev.by_id and ev.source.get(c.get("id", "")) == ev.source.get(t)}
        for r in ordered:
            kind, rid = r.get("kind"), r.get("id", "")
            imported = rid in ev.source
            if kind == "carry":
                continue
            if kind == "status":
                if r.get("target"):
                    statuses.append(r)
                continue
            if kind == "comment":
                target = (r.get("links") or {}).get("replies_to")
                if target in dropped:
                    dropped.add(rid)
                    continue
                name = decl_of.get(target or "")
                subject = r.get("subject")
                if name is None and subject:
                    s = st.classify(subject, dataset, old.get(rec.key_commit(r)))
                    if s.decl is not None and not (imported and s.state in irrelevant):
                        name = s.decl.name
                if name is None and imported:
                    dropped.add(rid)
                    continue
                if target:
                    ev.replies.setdefault(target, []).append(r)
                if name is not None:
                    ev.by_decl.setdefault(name, []).append((r, st.Status(st.CURRENT, dataset.by_name.get(name))))
                    decl_of[rid] = name
                continue
            carry = carried.get(rid)
            if carry is not None:
                s = st.classify(carry["subject"], dataset, old.get(carry["subject"].get("commit", "")))
                s.carry = carry
            else:
                subject = r.get("subject") or {}
                s = st.classify(subject, dataset, old.get(rec.key_commit(r)))
            if imported and (s.decl is None or s.state in irrelevant):
                dropped.add(rid)
                continue
            if s.decl is not None:
                ev.by_decl.setdefault(s.decl.name, []).append((r, s))
                decl_of[rid] = s.decl.name
            else:
                ev.orphans.append((r, s))
            earlier = (r.get("links") or {}).get("supersedes")
            if kind == "review" and earlier in ev.by_id and \
                    rec.same_reviewer(ev.by_id[earlier].get("by", {}), r.get("by", {})):
                ev.superseded_by[earlier] = r["id"]
        for r in statuses:
            target_id = r["target"]
            target = ev.by_id.get(target_id)
            if target_id in dropped or (target is None and r.get("id") in ev.source):
                continue
            if target is not None and ev.source.get(r.get("id", ""), "") != ev.source.get(target_id, "") \
                    and not rec.same_reviewer(r.get("by", {}), target.get("by", {})):
                continue  # another store cannot set the state of this record
            ev.statuses.setdefault(target_id, []).append(r)
        for r in ordered:
            if r.get("kind") == "review" and r.get("verdict") == "problem" and r.get("id") not in dropped:
                ev.problem_state[r["id"]] = ev.state(r["id"])
        return ev

    def state(self, record_id: str) -> str:
        """The latest status of a record: ``open`` for a problem, question or challenge with none
        (or reopened), ``stands`` for anything else with none."""
        latest = (self.statuses.get(record_id) or [None])[-1]
        r = self.by_id.get(record_id, {})
        opens = (r.get("kind") == "review" and r.get("verdict") in ("problem", "question")) or \
            r.get("kind") == "challenge"
        if latest is None or latest.get("state") == "reopened":
            return OPEN if opens else STANDS
        return latest["state"]

    def in_force(self, r: dict, s: st.Status | None = None) -> bool:
        """Whether a review still counts as its reviewer's view of the current code: it applies,
        and is neither withdrawn nor superseded."""
        if r.get("id") in self.superseded_by or self.state(r.get("id", "")) == "withdrawn":
            return False
        return s is None or s.applies

    def records_on(self, name: str, kind: str | None = None) -> list[tuple[dict, st.Status]]:
        rows = self.by_decl.get(name, [])
        return [(r, s) for r, s in rows if kind is None or r.get("kind") == kind]

    def open_problems(self, name: str) -> list[dict]:
        """Problems reported on the declaration and not resolved, whatever version they were
        reported against: a problem stays open until someone says it was fixed."""
        return [r for r, _ in self.records_on(name, "review")
                if r.get("verdict") == "problem" and r["id"] not in self.superseded_by
                and self.state(r["id"]) == OPEN]

    def open_questions(self, name: str) -> list[dict]:
        return [r for r, _ in self.records_on(name, "review")
                if r.get("verdict") == "question" and self.state(r["id"]) == OPEN]

    def counting_accepts(self, name: str, policy: Policy) -> list[dict]:
        out = []
        for r, s in self.records_on(name, "review"):
            if r.get("verdict") != "accept":
                continue
            if not self.in_force(r):
                continue
            if not (s.applies or (policy.stale_underneath and s.state == st.STALE_UNDERNEATH)):
                continue
            by = r.get("by", {})
            if by.get("kind") == "agent" and not policy.agents:
                continue
            if by.get("involvement") == "author" and not policy.authors:
                continue
            if r.get("caveats") and not policy.caveats:
                continue
            if r.get("id") in self.source and not policy.imported:
                continue
            if s.carry is not None and not policy.carried:
                continue
            out.append(r)
        return out

    def reviewed(self, name: str, policy: Policy) -> bool:
        return bool(self.counting_accepts(name, policy)) and not self.open_problems(name)

    def decl_state(self, name: str, policy: Policy) -> str:
        """Where a declaration stands under a policy: ``problem`` (an open problem), ``disputed`` (an
        open problem and an acceptance in force), ``covered`` (a review that counts), ``uncounted``
        (current acceptances, none of which the policy counts), ``stale`` (acceptances only of
        earlier versions) or ``unreviewed``."""
        accepts = [(r, s) for r, s in self.records_on(name, "review")
                   if r.get("verdict") == "accept" and self.in_force(r)]
        if self.open_problems(name):
            return DISPUTED if any(s.applies for _, s in accepts) else PROBLEM
        if self.counting_accepts(name, policy):
            return COVERED
        if any(s.applies for _, s in accepts):
            return UNCOUNTED
        return STALE if accepts else UNREVIEWED

    def why_uncounted(self, name: str, policy: Policy) -> str:
        """Why the current acceptances of an ``uncounted`` declaration do not count: ``agents`` (all by
        AI agents, which the policy does not count), ``authors`` (all by its authors), ``imported``
        (all from imported stores), ``carried`` (all carried), else ``policy``."""
        live = [r for r, s in self.records_on(name, "review")
                if r.get("verdict") == "accept" and self.in_force(r, s)]
        if live and not policy.imported and all(r.get("id") in self.source for r in live):
            return "imported"
        if live and not policy.agents and all(r.get("by", {}).get("kind") == "agent" for r in live):
            return "agents"
        if live and not policy.authors and all(r.get("by", {}).get("involvement") == "author" for r in live):
            return "authors"
        if not policy.carried and all(s.carry is not None for r, s in self.records_on(name, "review")
                                      if r.get("verdict") == "accept" and self.in_force(r, s)):
            return "carried"
        return "policy"

    def disagreement(self, name: str) -> bool:
        """An acceptance in force and an open problem on the same declaration."""
        accepts = [r for r, s in self.records_on(name, "review")
                   if r.get("verdict") == "accept" and self.in_force(r, s)]
        return bool(accepts) and bool(self.open_problems(name))

    def latest_status(self, record_id: str) -> dict | None:
        return (self.statuses.get(record_id) or [None])[-1]

    def test_result(self, test_name: str, key: dict | None = None) -> tuple[str, str]:
        """Whether a test (a declaration of the library) is there at the dataset's commit, and
        without ``sorry``: (``passes``, ``sorry`` or ``missing``, its current name). A test renamed
        with the same meaning is followed, when its key has a meaning hash."""
        d = self.dataset.by_name.get(test_name)
        if d is None and key and (key.get("hashes") or {}).get("meaning"):
            s = st.classify(key, self.dataset)
            d = s.decl if s.state == st.RENAMED else None
        if d is None:
            return "missing", test_name
        axioms = self.dataset.facet_row("axioms", d.name) or {}
        return ("sorry" if axioms.get("sorry") else "passes"), d.name

    def tests(self, name: str) -> list[dict]:
        """The tests of a declaration, as a page lists them: each `test` record not withdrawn, and
        each challenge met by a declaration it names. Each has ``record``, ``test`` (the name of the
        testing declaration), ``text`` (what it checks), ``result`` (``passes``, ``sorry``, ``missing``), ``mentions``
        (whether the test's statement mentions the declaration, which `@[specifies]` requires of a
        specification too; None when the test is missing) and, for a met challenge, ``challenge``."""
        out = []
        for r, _ in self.records_on(name, "test"):
            if self.state(r["id"]) == "withdrawn":
                continue
            key = r.get("test") or {}
            result, now = self.test_result(key.get("name", ""), key)
            out.append({"record": r, "test": now, "text": r.get("text", ""), "result": result,
                        "mentions": self.mentions(now, name)})
        for r, _ in self.records_on(name, "challenge"):
            latest = self.latest_status(r["id"])
            key = (latest or {}).get("test") or {}
            if isinstance(key, str):
                key = {"name": key}
            if latest and latest.get("state") == "met" and key.get("name"):
                result, now = self.test_result(key["name"], key)
                out.append({"record": r, "test": now, "text": r.get("text", ""),
                            "result": result, "mentions": self.mentions(now, name), "challenge": r, "met": latest})
        return out

    def mentions(self, test: str, name: str) -> bool | None:
        """Whether the statement of ``test`` mentions ``name`` (a `statement` edge), as `@[specifies]`
        checks of a specification; None when either is not in the dataset."""
        ds = self.dataset
        t, d = ds.by_name.get(test), ds.by_name.get(name)
        if t is None or d is None:
            return None
        edges = ds.edges("statement") if "statement" in ds.notions() else ds.edges("meaning")
        return d.id in edges.get(t.id, ())

    def challenges(self, name: str) -> list[tuple[dict, str]]:
        """The challenges (proposed tests) about a declaration, each with its state: ``open``,
        ``met``, ``failed``, ``declined`` or ``withdrawn``."""
        return [(r, self.state(r["id"])) for r, _ in self.records_on(name, "challenge")]

    def open_challenges(self, name: str) -> list[dict]:
        return [r for r, state in self.challenges(name) if state == OPEN]

    def named(self, name: str) -> list[dict]:
        """The `named` records about a declaration that are not withdrawn."""
        return [r for r, _ in self.records_on(name, "named") if self.state(r["id"]) != "withdrawn"]

    def checked(self, name: str, rubric: str | None = None) -> dict[str, list[dict]]:
        """For each axis (of ``rubric``, if given), the acceptances in force that say they checked it."""
        out: dict[str, list[dict]] = {}
        for r, s in self.records_on(name, "review"):
            if r.get("verdict") == "accept" and self.in_force(r, s) and rubric in (None, r.get("rubric")):
                for mode, state in (r.get("checked") or {}).items():
                    if state == "checked":
                        out.setdefault(mode, []).append(r)
        return out


@dataclass
class Coverage:
    claim: str
    members: list[Decl]
    covered: list[Decl]
    uncovered: list[Decl]
    with_problems: list[Decl]
    upstream: list[Decl]

    @property
    def is_covered(self) -> bool:
        return not self.uncovered and not self.with_problems

    @property
    def fraction(self) -> float:
        return len(self.covered) / len(self.members) if self.members else 1.0

    def summary(self) -> dict:
        return {"claim": self.claim, "covered": self.is_covered, "members": len(self.members),
                "reviewed": len(self.covered), "unreviewed": [d.name for d in self.uncovered],
                "with_problems": [d.name for d in self.with_problems],
                "upstream": len(self.upstream)}


def coverage(ev: Evidence, claim: str, policy: Policy = Policy(), notion: str = "meaning"
             ) -> Coverage:
    closure = ev.dataset.closure(claim, notion)
    members = [d for d in closure if d.is_project or policy.upstream]
    upstream = [d for d in closure if not d.is_project]
    covered, uncovered, problems = [], [], []
    for d in members:
        if ev.open_problems(d.name):
            problems.append(d)
        elif ev.reviewed(d.name, policy):
            covered.append(d)
        else:
            uncovered.append(d)
    return Coverage(claim=claim, members=members, covered=covered, uncovered=uncovered,
                    with_problems=problems, upstream=upstream)


def queue(ev: Evidence, claims: list[str], policy: Policy = Policy(), notion: str = "meaning",
          limit: int | None = None) -> list[tuple[Decl, int]]:
    """Unreviewed project declarations in the claims' closures, ranked by how many claims rest on
    them, then by how many project declarations use them."""
    weight: dict[str, int] = {}
    for c in claims:
        for d in ev.dataset.closure(c, notion):
            if d.is_project and not ev.reviewed(d.name, policy):
                weight[d.name] = weight.get(d.name, 0) + 1
    rev = ev.dataset.reverse(notion)
    ranked = sorted(weight.items(), key=lambda kv: (-kv[1], -len(rev.get(ev.dataset.by_name[kv[0]].id,
                                                                        [])), kv[0]))
    out = [(ev.dataset.by_name[n], w) for n, w in ranked]
    return out[:limit] if limit else out
