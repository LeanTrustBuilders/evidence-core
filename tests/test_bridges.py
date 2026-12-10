"""Bridges and carries, against the extractor's fixture: `tests/vectors/fixture-bridges` is the dataset
of a module of version B that rebuilds version A's `double` (`n + n`; B has `2 * n`) with
`bridge_import`, states the goal `∀ n, OLD.double n = double n`, and proves it with `@[bridge]`;
`tests/vectors/fixture-restored` is version B with that module, extracted with `--restored`
(LeanTrustBuilders/extractor, `test/run.sh vectors-dir`).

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
            self.assertEqual((row["defeq"], [b["of"] for b in row["bridges"]]), (False, [F + "double"]))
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
        self.assertEqual(br.verify_carry(c, r["subject"], RS), ["the carry says defeq, its bridges give eq"])
        c = br.carry(r, r["subject"], B.by_name[F + "double_triple"], B, dict(RVIA, bridges=["x"]), "eq", BOT, AT)
        self.assertIn("the carry cites", br.verify_carry(c, r["subject"], RS)[0])
        t = review("triple")
        c = br.carry(t, t["subject"], B.by_name[F + "triple"], B, RVIA, "eq", BOT, AT)
        self.assertEqual(br.verify_carry(c, t["subject"], RS), [F + "triple rests on no bridged root in the cited dataset"])
        both = dict(RVIA, theorem="x")
        self.assertTrue(any("not both" in e for e in validate(rec.with_id(dict(c, via=both)))))


def tiny(nodes: list[tuple], edges: list[tuple[str, str]]) -> Dataset:
    """A dataset of ``nodes`` (name, scope, package, meaning, local) and meaning ``edges``, in memory."""
    from evidence_core.dataset import Decl
    decls = [Decl(id=i, name=n, module="M", package=p, scope=s, kind="definition", is_prop=False,
                  meaning=m, content=None, local=loc) for i, (n, s, p, m, loc) in enumerate(nodes)]
    ids = {d.name: d.id for d in decls}
    adj: dict[int, list[int]] = {}
    for a, b in edges:
        adj.setdefault(ids[a], []).append(ids[b])
    return Dataset(root=Path("."), meta={"hasher": {"meaning": "ltb-meaning/2", "local": "ltb-local/4"}},
                   decls=decls, by_name={d.name: d for d in decls}, by_meaning={}, _edges={"meaning": adj})


class RootsTests(unittest.TestCase):
    def test_what_needs_a_bridge(self):
        # B rewrites `double`, under `double_zero`, `double_triple`, … (stale underneath)
        self.assertIn(F + "double", br.roots(A, B))
        self.assertEqual(br.roots(A, B, {"lean4"}), [])
        self.assertEqual(br.roots(A, B, changed="meaning"), br.roots(A, B))  # its upstream did not change

    def test_roots_by_meaning_reach_what_was_rewritten_deeper(self):
        # `p` uses `Module` directly; Mathlib rewrote something under `Module`, which the library's
        # dataset does not hold: `Module`'s meaning changed, its local hash did not.
        old = tiny([("p", "project", "Lib", "p1", "lp"), ("Module", "upstream", "mathlib", "m1", "lm"),
                    ("Nat", "upstream", "lean4", "n1", "ln")], [("p", "Module"), ("p", "Nat")])
        new = tiny([("p", "project", "Lib", "p2", "lp"), ("Module", "upstream", "mathlib", "m2", "lm"),
                    ("Nat", "upstream", "lean4", "n1", "ln")], [("p", "Module"), ("p", "Nat")])
        self.assertEqual(br.roots(old, new), [])
        self.assertEqual(br.roots(old, new, changed="meaning"), ["Module"])
        self.assertEqual(br.roots(old, new, {"lean4"}, changed="meaning"), [])
        with self.assertRaises(ValueError):
            br.roots(old, new, changed="content")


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
