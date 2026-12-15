"""Bridges and carries, against the extractor's fixture: `tests/vectors/fixture-bridges` is the dataset
of a module of version B that rebuilds version A's `double` (`n + n`; B has `2 * n`) with
`bridge_import`, states the goal `∀ n, OLD.double n = double n`, and proves it with `@[bridge]`;
`tests/vectors/fixture-restored` is version B with that module, extracted with `--restored`;
`tests/vectors/fixture-a2` is version A with a class `Doubler` whose law is a field, and
`tests/vectors/fixture-restored-structure` a version C where `Doubler` repackages it in a class, with
its bridge (`up-to`), extracted with `--restored`; `tests/vectors/fixture-a3` is version A with
definitions characterized by a property, and `tests/vectors/fixture-characterized` a version C where each is
rewritten, extracted with `--restored` and `--characterized` fixture-a3 (LeanTrustBuilders/extractor,
`test/run.sh vectors-dir`).

Run with ``python3 -m unittest discover -s tests``.
"""
from __future__ import annotations

import unittest
from pathlib import Path

from evidence_core import Dataset, Evidence, Policy, coverage, validate
from evidence_core import bridges as br
from evidence_core import records as rec
from evidence_core import status as st

from test_core import A, B, F, review

VECTORS = Path(__file__).parent / "vectors"
BR = Dataset.load(VECTORS / "fixture-bridges")
NS = "Fixture.Bridges.FromA."
VIA = {"repo": "LeanTrustBuilders/fixture-bridges", "commit": "C", "theorem": NS + "bridge.Fixture.double"}
BOT = {"kind": "bot", "identity": {"kind": "github", "id": "ltb-bridges[bot]"}}
AT = "2026-12-02T10:00:00Z"


def carry_of(r: dict, carried: dict | None = None, via: dict = VIA, relation: str = "eq") -> dict:
    return br.carry(r, carried or r["subject"], B.by_name[F + "double"], B, via, relation, BOT, AT)


class GoalTests(unittest.TestCase):
    def test_the_goal_and_its_bridge(self):
        [g] = br.goals(BR).values()
        self.assertEqual((g.goal, g.of, g.old, g.relation), (NS + "goal.Fixture.double", F + "double",
                                                             NS + "OLD.Fixture.double", "eq"))
        self.assertEqual(g.old_hash, A.by_name[F + "double"].meaning)
        self.assertEqual((g.bridges, g.refutations, g.open), ([NS + "bridge.Fixture.double"], [], False))
        self.assertEqual(br.open_goals(BR), [])
        self.assertEqual(g.source["commit"], "A")

    def test_the_old_copy_is_the_old_version(self):
        self.assertEqual(BR.by_name[NS + "OLD.Fixture.double"].meaning, A.by_name[F + "double"].meaning)
        self.assertNotEqual(B.by_name[F + "double"].meaning, A.by_name[F + "double"].meaning)


RS = Dataset.load(VECTORS / "fixture-restored")
RVIA = {"repo": "test/fixture", "commit": "C", "bridges": [NS + "bridge.Fixture.double"]}


class RestoredTests(unittest.TestCase):
    """`fixture-restored`: version B with `double`'s bridge, extracted with `--restored`: what rests on
    `double` has, with `double` keeping its old hash, its version A hash."""

    def test_the_facet(self):
        for n in ("double_triple", "double_zero"):
            row = br.restored(RS, F + n)
            self.assertEqual(row["hash"], A.by_name[F + n].meaning)
            self.assertNotEqual(row["hash"], B.by_name[F + n].meaning)
            self.assertEqual((row["relation"], [b["of"] for b in row["bridges"]]), ("eq", [F + "double"]))
        self.assertIsNone(br.restored(RS, F + "triple"))

    def test_plan_and_verify(self):
        records = [review("double_triple"), review("double_zero"), review("double"), review("triple")]
        carries = {c["subject"]["name"]: c for c in br.plan(records, B, RS, "test/fixture", BOT, AT)}
        self.assertEqual(set(carries), {F + "double_triple", F + "double_zero", F + "double"})
        c = carries[F + "double_triple"]
        self.assertEqual((c["via"], c["relation"]), (RVIA, "eq"))
        self.assertEqual(carries[F + "double"]["via"]["theorem"], NS + "bridge.Fixture.double")
        for r in records[:3]:
            c = carries[r["subject"]["name"]]
            self.assertEqual((validate(c), br.verify_carry(c, r["subject"], RS)), ([], []))
        ev = Evidence.resolve(records + list(carries.values()), B)
        [(_, s)] = ev.records_on(F + "double_triple", "review")
        self.assertEqual((s.state, s.carry["relation"]), (st.CURRENT, "eq"))

    def test_what_a_restored_carry_must_match(self):
        r = review("double_triple")
        c = br.carry(r, r["subject"], B.by_name[F + "double_triple"], B, RVIA, "defeq", BOT, AT)
        self.assertEqual(br.verify_carry(c, r["subject"], RS), ["the carry says defeq, its certificates give eq"])
        c = br.carry(r, r["subject"], B.by_name[F + "double_triple"], B, dict(RVIA, bridges=["x"]), "eq", BOT, AT)
        self.assertIn("the carry cites", br.verify_carry(c, r["subject"], RS)[0])
        t = review("triple")
        c = br.carry(t, t["subject"], B.by_name[F + "triple"], B, RVIA, "eq", BOT, AT)
        self.assertEqual(br.verify_carry(c, t["subject"], RS), [F + "triple rests on no certified root in the cited dataset"])
        both = dict(RVIA, theorem="x")
        self.assertTrue(any("not both" in e for e in validate(rec.with_id(dict(c, via=both)))))


A2 = Dataset.load(VECTORS / "fixture-a2")
RS2 = Dataset.load(VECTORS / "fixture-restored-structure")
NS2 = "Fixture.Bridges.FromA2."
SVIA = {"repo": "test/fixture", "commit": "C", "bridges": [NS2 + "bridge.Fixture.Doubler"]}


class StructureTests(unittest.TestCase):
    """`fixture-restored-structure`: what rests on the class `Doubler`, whose `Prop` field C repackages,
    has its version A hash with `Doubler` keeping its old hash; its carries are `up-to`, and count by
    default."""

    def test_the_goal(self):
        g = br.goals(RS2)[NS2 + "goal.Fixture.Doubler"]
        self.assertEqual((g.of, g.relation, g.old_hash, g.bridges),
                         (F + "Doubler", "up-to", A2.by_name[F + "Doubler"].meaning, [NS2 + "bridge.Fixture.Doubler"]))
        self.assertEqual(RS2.by_name[g.old].meaning, g.old_hash)

    def test_plan_verify_and_count(self):
        records = [review(n, A2) for n in ("dblTwice", "dblTwice_eq", "natDoubler", "dblOf")]
        carries = {c["subject"]["name"]: c for c in br.plan(records, RS2, RS2, "test/fixture", BOT, AT)}
        self.assertEqual(set(carries), {F + "dblTwice", F + "dblTwice_eq", F + "natDoubler"})
        for r in records[:3]:
            c = carries[r["subject"]["name"]]
            self.assertEqual((c["relation"], c["via"]), ("up-to", SVIA))
            self.assertEqual((validate(c), br.verify_carry(c, r["subject"], RS2)), ([], []))
        ev = Evidence.resolve(records + list(carries.values()), RS2)
        [(_, s)] = ev.records_on(F + "dblTwice", "review")
        self.assertEqual((s.state, s.carry["relation"]), (st.CURRENT, "up-to"))
        self.assertTrue(ev.counting_accepts(F + "dblTwice", Policy()))
        self.assertFalse(ev.counting_accepts(F + "dblTwice", Policy(carried=False)))
        # a match on the structure binds its `Prop` field with its type, in a matcher of its own: it
        # reads as rewritten, and is not carried
        [(_, s)] = ev.records_on(F + "dblOf", "review")
        self.assertEqual((s.state, s.carry), (st.STALE, None))

    def test_the_relation_must_be_the_facets(self):
        r = review("dblTwice", A2)
        c = br.carry(r, r["subject"], RS2.by_name[F + "dblTwice"], RS2, SVIA, "eq", BOT, AT)
        self.assertEqual(br.verify_carry(c, r["subject"], RS2), ["the carry says eq, its certificates give up-to"])


A3 = Dataset.load(VECTORS / "fixture-a3")
CH = Dataset.load(VECTORS / "fixture-characterized")
CHAR = "Fixture.Char."


class CharacterizationTests(unittest.TestCase):
    """`fixture-characterized`: definitions rewritten since `fixture-a3` and characterized by the same property
    in both (`big`; `far`, whose property mentions `big`; `fourfold`, whose property mentions the bridged
    structure `Doubler`), and definitions that are not (`loop`, `capped`, `other`)."""

    def plan(self, records):
        return {c["subject"]["name"].removeprefix(CHAR): c for c in br.plan(records, CH, CH, "test/fixture", BOT, AT)}

    def test_plan_verify_and_count(self):
        records = [review("Char." + n, A3) for n in (
            "big", "big_le", "useFar", "useFourfold", "useLoop", "useCapped", "useOther", "loop")]
        carries = self.plan(records)
        bridge = "Fixture.Bridges.FromA2.bridge.Fixture.Doubler"
        self.assertEqual({n: (c["relation"], {k: v for k, v in c["via"].items() if k not in ("repo", "commit")})
                          for n, c in carries.items()}, {
            "big": ("eq", {"characterizations": [CHAR + "big_iff"]}),
            "big_le": ("eq", {"characterizations": [CHAR + "big_iff"]}),
            "useFar": ("eq", {"characterizations": [CHAR + "big_iff", CHAR + "far_iff"]}),
            "useFourfold": ("up-to", {"bridges": [bridge], "characterizations": [CHAR + "fourfold_iff"]})})
        ev = Evidence.resolve(records + list(carries.values()), CH)
        for r in records:
            name = r["subject"]["name"]
            c = carries.get(name.removeprefix(CHAR))
            [(_, s)] = ev.records_on(name, "review")
            if c is None:
                self.assertNotEqual(s.state, st.CURRENT)
                self.assertFalse(ev.counting_accepts(name, Policy()))
                continue
            self.assertEqual((validate(c), br.verify_carry(c, r["subject"], CH)), ([], []))
            self.assertEqual((s.state, s.carry["id"]), (st.CURRENT, c["id"]))
            # counted by default, like a review carried by a bridge
            self.assertTrue(ev.counting_accepts(name, Policy()))
            self.assertFalse(ev.counting_accepts(name, Policy(carried=False)))

    def test_the_certificates_cited_are_the_facets(self):
        r = review("Char.useFourfold", A3)
        c = self.plan([r])["useFourfold"]
        bridges, characterizations = c["via"]["bridges"], c["via"]["characterizations"]

        def carry(relation="up-to", **via):
            return br.carry(r, r["subject"], CH.by_name[CHAR + "useFourfold"], CH,
                            {"repo": "test/fixture", "commit": "C", **via}, relation, BOT, AT)

        def errors(**kw):
            return br.verify_carry(carry(**kw), r["subject"], CH)
        self.assertEqual(errors(bridges=bridges, characterizations=characterizations), [])
        self.assertEqual(errors(characterizations=characterizations),
                         [f"the carry cites the bridges [], the declaration rests on {bridges}"])
        self.assertEqual(errors(bridges=bridges),
                         [f"the carry cites the characterizations [], the declaration rests on {characterizations}"])
        self.assertEqual(errors(relation="eq", bridges=bridges, characterizations=characterizations),
                         ["the carry says eq, its certificates give up-to"])
        for via in ({}, {"bridges": []}, {"theorem": "t", "characterizations": characterizations}):
            self.assertNotEqual(validate(carry(**via)), [], via)

    def test_the_facet_names_the_earlier_version(self):
        was = {r["of"]: r for rows in A3.facet("characterization.property").values() for r in rows}
        found = {c["of"]: c for rows in CH.facet("bridge.restored").values() for r in rows for c in r["characterizations"]}
        self.assertEqual(set(found), {CHAR + n for n in ("big", "far", "fourfold")})
        for of, c in found.items():
            self.assertEqual((c["oldHash"], c["property"], c["from"]),
                             (was[of]["meaning"], was[of]["property"], {"repo": "test/fixture", "commit": "A3"}))
            self.assertEqual(A3.by_name[of].meaning, c["oldHash"])
            self.assertNotEqual(CH.by_name[of].meaning, c["oldHash"])


def tiny(nodes: list[tuple], edges: list[tuple[str, str]], upstream: bool = True) -> Dataset:
    """A dataset in memory: ``nodes`` (name, package, meaning, local), project when the package is `Lib`,
    and meaning ``edges``; those from an upstream node are its own (`upstream-meaning`), dropped
    without ``upstream``, as in an extraction without an upstream closure."""
    from evidence_core.dataset import Decl
    decls = [Decl(id=i, name=n, module="M", package=p, scope="project" if p == "Lib" else "upstream",
                  kind="definition", is_prop=False, meaning=m, content=None, local=loc)
             for i, (n, p, m, loc) in enumerate(nodes)]
    by = {d.name: d for d in decls}
    adj: dict[str, dict[int, list[int]]] = {"meaning": {}, "upstream-meaning": {}}
    for a, b in edges:
        notion = "meaning" if by[a].is_project else "upstream-meaning"
        adj[notion].setdefault(by[a].id, []).append(by[b].id)
    if not upstream:
        del adj["upstream-meaning"]
    meta = {"hasher": {"meaning": "ltb-meaning/2", "local": "ltb-local/4"},
            "edges": [{"name": n, "format": "i32le-pairs"} for n in adj]}
    return Dataset(root=Path("."), meta=meta, decls=decls, by_name=by, by_meaning={}, _edges=adj)


class RootsTests(unittest.TestCase):
    def test_what_needs_a_bridge(self):
        # B rewrites `double`, under `double_zero`, `double_triple`, … (stale underneath)
        self.assertIn(F + "double", br.roots(A, B))
        self.assertEqual(br.roots(A, B, {"lean4"}), [])

    def test_past_what_the_library_uses_directly(self):
        # `p` uses `Module` directly; Mathlib rewrote `D` under it: `Module`'s meaning changed, its
        # local hash did not. With an upstream closure, `D` is in `p`'s closure.
        def version(k: int, upstream: bool = True) -> Dataset:
            return tiny([("p", "Lib", f"p{k}", "lp"), ("Module", "mathlib", f"m{k}", "lm"),
                         ("D", "mathlib", f"d{k}", f"ld{k}"), ("Nat", "lean4", "n", "ln")],
                        [("p", "Module"), ("p", "Nat"), ("Module", "D")], upstream)
        old, new = version(1), version(2)
        self.assertEqual([d.name for d in old.closure("p", include_self=False)], ["Module", "Nat"])
        self.assertEqual([d.name for d in old.closure("p", include_self=False, upstream=True)],
                         ["Module", "Nat", "D"])
        self.assertEqual(st.changed_underneath("p", new, old), ["D"])
        self.assertEqual(br.roots(old, new), ["D"])
        self.assertEqual(br.roots(old, new, {"lean4"}), [])
        # without the closure on either side, nothing past `Module`: deeper would read as removed
        for o, n in ((version(1, False), new), (old, version(2, False))):
            self.assertEqual(st.changed_underneath("p", n, o), [])
            self.assertEqual(br.roots(o, n), [])


class CarryTests(unittest.TestCase):
    def setUp(self):
        self.review = review("double")            # of A's double, stale in B
        self.carry = carry_of(self.review)

    def test_a_valid_carry(self):
        self.assertEqual(validate(self.carry), [])
        self.assertEqual(br.verify_carry(self.carry, self.review["subject"], BR), [])

    def test_what_a_carry_must_match(self):
        wrong = dict(VIA, theorem=NS + "goal.Fixture.double")
        self.assertIn("not a bridge", br.verify_carry(carry_of(self.review, via=wrong), self.review["subject"], BR)[0])
        other = review("triple")
        errs = br.verify_carry(carry_of(other), other["subject"], BR)
        self.assertTrue(any("bridges Fixture.double, not Fixture.triple" in e for e in errs), errs)
        self.assertTrue(any("from meaning hash" in e for e in errs), errs)
        errs = br.verify_carry(carry_of(self.review, relation="iff"), self.review["subject"], BR)
        self.assertEqual(errs, ["the carry says iff, the goal states eq"])
        # carried onto a key the bridges dataset does not have: A's double, not B's
        to_a = dict(self.carry, subject=self.review["subject"])
        self.assertTrue(any("has meaning hash" in e for e in br.verify_carry(to_a, self.review["subject"], BR)))

    def test_validation(self):
        bad = dict(self.carry, relation="close enough", via={"repo": "x"})
        errs = validate(rec.with_id(bad))
        self.assertIn("missing via.commit", errs)
        self.assertTrue(any(e.startswith("relation must be") for e in errs), errs)

    def test_a_carried_review_is_current_and_counts(self):
        ev = Evidence.resolve([self.review], B)
        [(_, s)] = ev.records_on(F + "double", "review")
        self.assertEqual((s.state, s.carry), (st.STALE, None))
        ev = Evidence.resolve([self.review, self.carry], B)
        [(_, s)] = ev.records_on(F + "double", "review")
        self.assertEqual((s.state, s.carry["id"]), (st.CURRENT, self.carry["id"]))
        self.assertTrue(coverage(ev, F + "double").is_covered)
        self.assertFalse(coverage(ev, F + "double", Policy(carried=False)).is_covered)
        self.assertEqual(ev.why_uncounted(F + "double", Policy(carried=False)), "carried")

    def test_the_latest_carry_is_followed(self):
        later = dict(self.carry, at="2026-12-03T10:00:00Z", relation="defeq")
        later = rec.with_id({k: v for k, v in later.items() if k != "id"})
        self.assertEqual(br.latest_carries([later, self.carry])[self.review["id"]]["id"], later["id"])

    def test_the_plan(self):
        records = [self.review, review("triple"), review("double_triple")]
        [c] = br.plan(records, B, BR, VIA["repo"], BOT, AT)
        self.assertEqual((c["target"], c["via"], c["relation"]), (self.review["id"], VIA, "eq"))
        self.assertEqual(c["id"], self.carry["id"])
        self.assertEqual(br.plan(records + [c], B, BR, VIA["repo"], BOT, AT), [])

    def test_store_check(self):
        from evidence_core import store as sto
        ok = sto.check([self.review], [self.review, self.carry], author="ltb-bridges[bot]",
                       carrier="ltb-bridges[bot]", bridges={(VIA["repo"], VIA["commit"]): BR})
        self.assertEqual(ok, [])
        errs = sto.check([self.review], [self.review, self.carry], author="ltb-bridges[bot]",
                         carrier="someone-else", bridges={(VIA["repo"], VIA["commit"]): BR})
        self.assertEqual(errs, [f"record {self.carry['id']}: a carry by ltb-bridges[bot], but the store's carrier is someone-else"])
        errs = sto.check([self.review], [self.review, self.carry], author="ltb-bridges[bot]",
                         carrier="ltb-bridges[bot]", bridges={})
        self.assertIn("no dataset of", errs[0])
        self.assertIn("not a record of the store",
                      sto.check([], [self.carry], carrier="ltb-bridges[bot]", bridges={(VIA["repo"], VIA["commit"]): BR})[0])

    def test_a_carry_from_another_store_is_not_followed(self):
        ev = Evidence.resolve([self.review, self.carry], B, sources={self.carry["id"]: {"repo": "other/store"}})
        [(_, s)] = ev.records_on(F + "double", "review")
        self.assertEqual((s.state, s.carry), (st.STALE, None))


if __name__ == "__main__":
    unittest.main()
