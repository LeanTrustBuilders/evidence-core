"""Bridges and carries.

A **bridge** proves that the old version of a rewritten declaration equals the new one: in a bridges
repository (mathlib-bridges), TrustAnnotations' ``bridge_import`` rebuilds the old versions as
``<ns>.OLD.c`` and states a goal ``<ns>.goal.c``, recorded as a ``bridge_goal`` annotation with the
old meaning hash; a theorem marked ``@[bridge]`` proves a goal, one marked ``@[bridge_refuted]`` its
negation. The repository's dataset (S2) carries the annotations as facets, and each ``OLD`` copy as a
node with its meaning hash.

A **carry** (S3) gives a record a key at the new version, citing the bridges that justify it, in
one of two forms, each checked against the cited bridges dataset:

* **a goal on the record's declaration** (``via.theorem``): the theorem is a bridge for a goal on the
  declaration, from the meaning hash of the key carried (the record's, or its latest carry's); the
  ``OLD`` copy has that hash, so it is the old version itself; the theorem rests on Lean's standard
  axioms only;
* **restored** (``via.bridges``): the dataset's ``bridge.restored`` facet (trust-extract
  ``--restored``) gives the declaration, with the roots its bridges prove equal keeping their old
  hashes, the meaning hash of the key carried: it differs from the version carried only at those
  roots. The relation is ``defeq`` when every one of them is definitionally equal, else ``eq``.

In both, the declaration has, there, the meaning hash of the carry's new key.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from . import records as rec
from .dataset import Dataset

#: The axioms a bridge may rest on.
STANDARD_AXIOMS = frozenset({"propext", "Classical.choice", "Quot.sound"})


@dataclass
class Goal:
    """A bridge goal, with what settles it."""
    goal: str
    of: str
    old: str
    old_hash: str
    relation: str
    source: dict
    bridges: list[str] = field(default_factory=list)
    refutations: list[str] = field(default_factory=list)

    @property
    def open(self) -> bool:
        return not self.bridges and not self.refutations


def _entries(ds: Dataset, attr: str) -> list[tuple[str, dict]]:
    return [(decl, json.loads(p) if isinstance(p, str) else p)
            for decl, payloads in ds.annotations(attr).items() for p in payloads]


def goals(ds: Dataset) -> dict[str, Goal]:
    """The bridge goals of a bridges dataset, by goal name, with the bridges and refutations of each."""
    out: dict[str, Goal] = {}
    for decl, p in _entries(ds, "bridge_goal"):
        out[decl] = Goal(goal=decl, of=p.get("of", ""), old=p.get("old", ""), old_hash=p.get("oldHash", ""),
                         relation=p.get("relation", "eq"), source=p.get("from", {}))
    for decl, p in _entries(ds, "bridge"):
        if p.get("goal") in out:
            out[p["goal"]].bridges.append(decl)
    for decl, p in _entries(ds, "bridge_refuted"):
        if p.get("goal") in out:
            out[p["goal"]].refutations.append(decl)
    return out


def open_goals(ds: Dataset) -> list[Goal]:
    """The goals neither proved nor refuted: the list of open bridges."""
    return sorted((g for g in goals(ds).values() if g.open), key=lambda g: g.goal)


def restored(ds: Dataset, name: str) -> dict | None:
    """The ``bridge.restored`` row of a declaration: its hash with the bridged roots keeping their old
    hashes, ``defeq``, and the ``bridges`` (``{theorem, of, oldHash, defeq}``) of the roots it rests on."""
    rows = ds.facet("bridge.restored").get(name)
    return rows[0] if rows else None


def axioms_of(ds: Dataset, name: str) -> tuple[set[str], bool] | None:
    rows = ds.facet("axioms").get(name)
    if not rows:
        return None
    return set(rows[0].get("axioms", [])), bool(rows[0].get("sorry", False))


def verify_carry(carry: dict, carried: dict, bridges: Dataset) -> list[str]:
    """Why ``carry`` does not justify moving the key ``carried`` (the record's subject, or its
    latest carry's) to ``carry["subject"]``, against the bridges dataset ``bridges`` of the commit the
    carry cites. Empty when it does."""
    errs = []
    if (carried.get("hasher") or {}).get("meaning") != bridges.hasher.get("meaning"):
        return [f"the key carried is by hasher {(carried.get('hasher') or {}).get('meaning')}, "
                f"the bridges dataset by {bridges.hasher.get('meaning')}"]
    if "bridges" in (carry.get("via") or {}):
        return _verify_restored(carry, carried, bridges)
    theorem = (carry.get("via") or {}).get("theorem", "")
    by_bridge = {t: g for g in goals(bridges).values() for t in g.bridges}
    g = by_bridge.get(theorem)
    if g is None:
        return [f"{theorem} is not a bridge in the cited dataset"]
    if g.of != carried.get("name"):
        errs.append(f"{theorem} bridges {g.of}, not {carried.get('name')}")
    was = (carried.get("hashes") or {}).get("meaning")
    if g.old_hash != was:
        errs.append(f"{theorem}'s goal is from meaning hash {g.old_hash}, the key carried has {was}")
    old = bridges.by_name.get(g.old)
    if old is None or old.meaning != g.old_hash:
        errs.append(f"the old copy {g.old} does not have the old hash {g.old_hash}: it is not the old version")
    new = bridges.by_name.get(g.of)
    now = ((carry.get("subject") or {}).get("hashes") or {}).get("meaning")
    if new is None or new.meaning != now:
        errs.append(f"{g.of} has meaning hash {new.meaning if new else None} in the bridges dataset, the carry says {now}")
    ax = axioms_of(bridges, theorem)
    if ax is None:
        errs.append(f"the cited dataset has no axioms for {theorem}")
    elif ax[1] or not ax[0] <= STANDARD_AXIOMS:
        errs.append(f"{theorem} rests on {sorted(ax[0])}{' and sorry' if ax[1] else ''}")
    if carry.get("relation") != g.relation:
        errs.append(f"the carry says {carry.get('relation')}, the goal states {g.relation}")
    return errs


#: Modules of Lean's own implementation (elaborator, compiler): a declaration that rests on them is a
#: metaprogram (a tactic, an elaborator, a macro), not mathematics.
LEAN_IMPLEMENTATION = ("Lean.",)


def is_metaprogram(ds: Dataset, name: str) -> bool:
    return any(d.module.startswith(LEAN_IMPLEMENTATION) for d in ds.closure(name, "meaning", include_self=False))


def roots(old: Dataset, new: Dataset, packages: set[str] | None = None, metaprograms: bool = False,
          changed: str = "local") -> list[str]:
    """What needs a bridge after a library's update from ``old`` to ``new`` (two of its datasets): the
    declarations rewritten (local hash changed) in the old meaning closures of the project
    declarations stale underneath, kept to ``packages`` when given (``mathlib``, ``lean4``). A
    declaration removed has nothing to bridge to, and is left out. So are the metaprograms, unless
    ``metaprograms``: what Lean's implementation rewrote under a tactic is no mathematics to carry a
    review across.

    With ``changed="meaning"``, also the upstream declarations in those closures whose *meaning* hash
    changed though they were not rewritten. A library's dataset stops at the upstream declarations it
    uses directly, so a definition rewritten deeper in a dependency (under `Module`, say) is in no
    closure, and a cone computed from the rewritten roots reaches it only if another root rests on
    it. From a root whose meaning changed, the cone descends to whatever was rewritten under it."""
    from .status import changed_underneath
    if changed not in ("local", "meaning"):
        raise ValueError(f"changed is `local` or `meaning`, not {changed!r}")
    for k in ("meaning", "local"):
        if old.hasher.get(k) != new.hasher.get(k):
            raise ValueError(f"the two datasets are hashed by different rules ({k}: {old.hasher.get(k)}, "
                             f"{new.hasher.get(k)}): extract the old one again with the current trust-extract")
    keep = lambda d: packages is None or d.package in packages
    out: set[str] = set()
    for d in old.decls:
        if not d.is_project:
            continue
        now = new.by_name.get(d.name)
        if now is None or now.meaning == d.meaning or now.local != d.local:
            continue
        if not metaprograms and is_metaprogram(old, d.name):
            continue
        for n in changed_underneath(d.name, new, old):
            if n in new.by_name and keep(old.by_name[n]):
                out.add(n)
        if changed == "meaning":
            for x in old.closure(d.name, "meaning", include_self=False):
                y = new.by_name.get(x.name)
                if not x.is_project and y is not None and y.meaning != x.meaning and keep(x):
                    out.add(x.name)
    return sorted(out)


def _verify_restored(carry: dict, carried: dict, bridges: Dataset) -> list[str]:
    name, was = carried.get("name"), (carried.get("hashes") or {}).get("meaning")
    row = restored(bridges, name)
    if row is None:
        return [f"{name} rests on no bridged root in the cited dataset"]
    errs = []
    if row["hash"] != was:
        errs.append(f"{name}'s hash with its bridged roots restored is {row['hash']}, the key carried has {was}: "
                    "something else changed beneath it")
    used = sorted(b["theorem"] for b in row.get("bridges", []))
    if sorted(carry["via"]["bridges"]) != used:
        errs.append(f"the carry cites {sorted(carry['via']['bridges'])}, the declaration rests on {used}")
    relation = "defeq" if row.get("defeq") else "eq"
    if carry.get("relation") != relation:
        errs.append(f"the carry says {carry.get('relation')}, its bridges give {relation}")
    new = bridges.by_name.get(name)
    now = ((carry.get("subject") or {}).get("hashes") or {}).get("meaning")
    if new is None or new.meaning != now:
        errs.append(f"{name} has meaning hash {new.meaning if new else None} in the bridges dataset, the carry says {now}")
    return errs


def carry(target: dict, carried: dict, decl, dataset: Dataset, via: dict, relation: str, by: dict,
          at: str) -> dict:
    """A carry of the record ``target``, whose key ``carried`` (its subject, or its latest carry's)
    moves to ``decl`` of ``dataset``, by the bridge ``via`` (``{repo, commit, theorem}``)."""
    return rec.with_id({"schema": rec.SCHEMA, "kind": "carry", "target": target["id"],
                        "subject": rec.subject_from_decl(decl, dataset, carried.get("aspect")),
                        "from": {k: carried[k] for k in ("commit", "hashes") if k in carried},
                        "relation": relation, "via": via, "by": by, "at": at})


def plan(records: list[dict], now: Dataset, bridges: Dataset, repo: str, by: dict, at: str) -> list[dict]:
    """The carries the bridges dataset ``bridges`` (of the repository ``repo``) justifies for
    ``records`` against ``now``, the library's current dataset: for each record that is not a comment,
    status or carry, whose key (or its latest carry's) is not current in ``now``, a bridge proved for
    its declaration from its meaning hash, leading to the declaration as it is in ``now``."""
    from .status import classify, CURRENT
    proved = {(g.of, g.old_hash): g for g in goals(bridges).values() if g.bridges}
    latest = latest_carries(records)
    restored_rows = bridges.facet("bridge.restored")
    out = []
    for r in records:
        if r.get("kind") in ("comment", "status", "carry") or not r.get("subject") or not r.get("id"):
            continue
        carried = latest[r["id"]]["subject"] if r["id"] in latest else r["subject"]
        if classify(carried, now).state == CURRENT:
            continue
        name, was = carried.get("name"), (carried.get("hashes") or {}).get("meaning")
        decl, there = now.by_name.get(name), bridges.by_name.get(name)
        if decl is None or there is None or there.meaning != decl.meaning:
            continue
        g = proved.get((name, was))
        row = (restored_rows.get(name) or [None])[0]
        if g is not None:
            via, relation = {"repo": repo, "commit": bridges.commit, "theorem": g.bridges[0]}, g.relation
        elif row is not None and row["hash"] == was:
            via = {"repo": repo, "commit": bridges.commit,
                   "bridges": sorted(b["theorem"] for b in row.get("bridges", []))}
            relation = "defeq" if row.get("defeq") else "eq"
        else:
            continue
        c = carry(r, carried, decl, now, via, relation, by, at)
        if not verify_carry(c, carried, bridges):
            out.append(c)
    return out


def latest_carries(records: list[dict]) -> dict[str, dict]:
    """Each record's latest carry, by the id of the record carried."""
    out: dict[str, dict] = {}
    for r in sorted((r for r in records if r.get("kind") == "carry"), key=lambda r: (r.get("at", ""), r.get("id", ""))):
        if r.get("target"):
            out[r["target"]] = r
    return out
