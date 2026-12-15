"""Tests against the extractor's two-version fixture (tests/vectors/fixture-a and fixture-b).

The fixture's version B changes `double`, rewrites the statement of `triple_one`, changes only the
proof of `triple_two`, renames a binder of `triple_comm`, and renames `triple_three` to
`triple_three'`. The vectors are real output of `trust-extract` (see LeanTrustBuilders/extractor,
`test/run.sh vectors-dir`).

Run with ``python3 -m unittest discover -s tests``.
"""
from __future__ import annotations

import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from evidence_core import Dataset, Evidence, Policy, classify, coverage, queue, with_id, validate
from evidence_core import records as rec
from evidence_core import status as st
from evidence_core import migrate as mig
from evidence_core import store as sto
from evidence_core import rubric as rb
from evidence_core import STANDARD_RUBRIC
from evidence_core.cli import main as cli

VECTORS = Path(__file__).parent / "vectors"
A = Dataset.load(VECTORS / "fixture-a")
B = Dataset.load(VECTORS / "fixture-b")
# Version B extracted as if `Fixture.Uses` did not build: it and the root module are unavailable.
B_PARTIAL = Dataset.load(VECTORS / "fixture-b-partial")
F = "Fixture."


def review(name: str, ds: Dataset = A, verdict: str = "accept", agent: bool = False,
           at: str = "2026-09-25T10:00:00Z", **extra) -> dict:
    by = {"kind": "agent", "agent": {"tool": "test agent"}} if agent else \
        {"kind": "person", "identity": {"kind": "github", "id": "tester"}}
    r = {"schema": rec.SCHEMA, "kind": "review",
         "subject": rec.subject_from_decl(ds.by_name[F + name], ds), "verdict": verdict,
         "by": by, "at": at, "origin": {"kind": "cli"}}
    if agent or verdict == "problem":
        r["text"] = "because"
    if verdict == "problem":
        r["category"] = "object"
    r["rubric"] = "ltb-rubric/1"
    r.update(extra)
    return with_id(r)


class DatasetTests(unittest.TestCase):
    def test_meta(self):
        self.assertEqual(A.commit, "A")
        self.assertEqual(B.commit, "B")
        self.assertEqual(set(A.notions()), {"statement", "meaning", "term", "source"})
        self.assertEqual(A.hasher, {"meaning": "ltb-meaning/2", "local": "ltb-local/4", "content": "ltb-content/1",
                                    "defaults": "ltb-defaults/1", "property": "ltb-property/1"})
        self.assertEqual(A.content_hasher, "ltb-content/1")

    def test_closure(self):
        names = {d.name for d in A.closure(F + "triple_pos")}
        self.assertIn(F + "triple_pos", names)
        self.assertIn(F + "triple", names)
        self.assertNotIn(F + "double", names)
        self.assertIn("Nat", names)  # upstream nodes are in the closure, and are leaves

    def test_meaning_skips_proof_fields(self):
        self.assertIn(F + "one_pos'", A.successors(F + "one", "term"))
        self.assertNotIn(F + "one_pos'", A.successors(F + "one", "meaning"))

    def test_facets(self):
        self.assertEqual(A.annotations("claim")[F + "triple_pos"], [{"reference": "Fixture, Theorem 1"}])
        self.assertEqual(A.facet_row("source", F + "double")["keyword"], "def")
        self.assertIsNone(A.facet_row("source", "Nat"))


class RecordTests(unittest.TestCase):
    def test_id_is_canonical(self):
        r = review("triple")
        shuffled = dict(reversed(list(r.items())))
        self.assertEqual(rec.record_id(shuffled), r["id"])
        self.assertEqual(validate(r), [])

    def test_validation(self):
        r = review("triple")
        del r["at"]
        self.assertIn("missing at", validate(r))
        bad = review("triple")
        bad["verdict"] = "maybe"
        self.assertTrue(any("verdict" in e for e in validate(bad)))
        agent = review("triple", agent=True)
        del agent["text"]
        self.assertTrue(any("agent needs its text" in e for e in validate(agent)))
        tampered = review("triple")
        tampered["text"] = "changed after the id was computed"
        self.assertIn("id does not match the canonical form", validate(tampered))

    def test_append_and_load(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "evidence.jsonl"
            rec.append(path, [review("triple"), review("double")])
            self.assertEqual(len(rec.load(path)), 2)
            with self.assertRaises(ValueError):
                rec.append(path, [{"schema": rec.SCHEMA, "kind": "review"}])


class StatusTests(unittest.TestCase):
    def status(self, name):
        return classify(review(name)["subject"], B, old=A)

    def test_current(self):
        for name in ("triple", "triple_comm", "triple_two", "triple_pos"):
            self.assertEqual(self.status(name).state, st.CURRENT, name)

    def test_stale_underneath_names_the_cause(self):
        s = self.status("double_zero")
        self.assertEqual(s.state, st.STALE_UNDERNEATH)
        self.assertEqual(s.changed, [F + "double"])
        self.assertEqual(self.status("double_triple").state, st.STALE_UNDERNEATH)

    def test_stale(self):
        self.assertEqual(self.status("double").state, st.STALE)
        self.assertEqual(self.status("triple_one").state, st.STALE)

    def test_renamed(self):
        s = self.status("triple_three")
        self.assertEqual(s.state, st.RENAMED)
        self.assertEqual(s.decl.name, F + "triple_three'")
        self.assertEqual(review("triple_three")["subject"]["aspect"], "statement")

    def test_orphaned_unknown_incomparable(self):
        subject = dict(review("triple")["subject"])
        self.assertEqual(classify(dict(subject, name=F + "gone",
                                       hashes={"meaning": "0" * 16}), B).state, st.ORPHANED)
        self.assertEqual(classify(dict(subject, hashes={}), B).state, st.UNKNOWN)
        self.assertEqual(subject["hasher"], {"meaning": "ltb-meaning/2", "local": "ltb-local/4",
                                             "defaults": "ltb-defaults/1"})
        for other in ({"meaning": "ltb-meaning/1", "local": "ltb-local/4"},
                      {"meaning": "ltb-meaning/2", "local": "ltb-local/3"},
                      {"name": "ltb-meaning/2", "local": "ltb-local/4"}):   # another shape: another hasher
            self.assertEqual(classify(dict(subject, hasher=other), B).state, st.INCOMPARABLE, other)
        # A record leaves the content hash out: it takes no part in the status.
        self.assertNotIn("content", subject["hashes"])

    def test_key_commit(self):
        from evidence_core.records import key_commit
        r = review("triple")
        self.assertEqual(key_commit(r), "A")
        # A record re-keyed under a new hasher keeps the commit it was made at; its hashes were taken
        # at another, where the old dataset that names what changed is looked up.
        self.assertEqual(key_commit(dict(r, migration={"from": "ltb-meaning/1", "hashes_from": "B"})), "B")

    def test_defaults_changed(self):
        # `bump`'s data default changed from A to B, its meaning did not: current, with the note.
        bump = review("bump")["subject"]
        s = classify(bump, B, old=A)
        self.assertEqual((s.state, s.defaults_changed), (st.CURRENT, True))
        # `Bounded`'s default proof changed: a proof, which no note follows; nor does anything else.
        for name in ("Bounded", "triple", "double_zero", "triple_three"):
            self.assertFalse(classify(review(name)["subject"], B, old=A).defaults_changed, name)
        # Only by the same defaults hasher, and only when the key has a defaults hash.
        self.assertFalse(classify(dict(bump, hasher=dict(bump["hasher"], defaults="ltb-defaults/0")), B).defaults_changed)
        self.assertFalse(classify(dict(bump, hashes={k: v for k, v in bump["hashes"].items() if k != "defaults"}),
                                  B).defaults_changed)

    def test_unavailable(self):
        self.assertEqual(B_PARTIAL.unavailable, {"Fixture", "Fixture.Uses"})
        self.assertEqual(classify(review("double_triple")["subject"], B_PARTIAL).state, st.UNAVAILABLE)
        # A declaration of a module that built is classified as usual.
        self.assertEqual(classify(review("double_zero")["subject"], B_PARTIAL, old=A).state,
                         st.STALE_UNDERNEATH)


class CoverageTests(unittest.TestCase):
    def test_covered_by_people(self):
        ev = Evidence.resolve([review("triple_pos"), review("triple")], B)
        c = coverage(ev, F + "triple_pos")
        self.assertTrue(c.is_covered, c.summary())
        self.assertEqual({d.name for d in c.members}, {F + "triple_pos", F + "triple"})
        self.assertGreater(len(c.upstream), 0)

    def test_agents_count_only_by_policy(self):
        ev = Evidence.resolve([review("triple_pos"), review("triple", agent=True)], B)
        self.assertFalse(coverage(ev, F + "triple_pos").is_covered)
        self.assertTrue(coverage(ev, F + "triple_pos", Policy(agents=True)).is_covered)

    def test_stale_underneath_counts_only_by_policy(self):
        records = [review("double_triple"), review("double"), review("triple")]
        ev = Evidence.resolve(records, B)
        # `double` changed (stale): never counts; `double_triple` changed underneath.
        c = coverage(ev, F + "double_triple", Policy(stale_underneath=True))
        self.assertEqual({d.name for d in c.uncovered}, {F + "double"})
        c = coverage(ev, F + "double_triple")
        self.assertEqual({d.name for d in c.uncovered}, {F + "double", F + "double_triple"})

    def test_problem_lifecycle(self):
        problem = review("triple", verdict="problem", at="2026-09-25T11:00:00Z")
        records = [review("triple_pos"), review("triple"), problem]
        ev = Evidence.resolve(records, B)
        c = coverage(ev, F + "triple_pos")
        self.assertFalse(c.is_covered)
        self.assertEqual([d.name for d in c.with_problems], [F + "triple"])
        fixed = with_id({"schema": rec.SCHEMA, "kind": "status", "target": problem["id"],
                         "state": "fixed", "at": "2026-09-25T12:00:00Z",
                         "by": {"kind": "person", "identity": {"kind": "github", "id": "maintainer"}}})
        self.assertEqual(validate(fixed), [])
        ev = Evidence.resolve(records + [fixed], B)
        self.assertTrue(coverage(ev, F + "triple_pos").is_covered)

    def test_queue(self):
        ev = Evidence.resolve([review("triple_pos")], B)
        ranked = [d.name for d, _ in queue(ev, [F + "triple_pos", F + "double_triple"])]
        self.assertEqual(ranked[0], F + "triple")  # in both claims' closures
        self.assertNotIn(F + "triple_pos", ranked)


class MigrationTests(unittest.TestCase):
    def test_reviewed_by(self):
        records = [{"schema": "reviewed-by/v1", "decl": F + "triple", "hash": "f48b835ce630",
                    "tauceti": "A", "trailer": "Reviewed-by", "by": "someone", "kind": "person",
                    "agent": "", "evidence": "LGTM", "source": {"issue": 4},
                    "at": "2026-09-21T15:05:54Z"},
                   {"schema": "reviewed-by/v1", "decl": F + "double", "hash": "0",
                    "tauceti": "A", "by": "someone", "kind": "agent", "agent": "An agent",
                    "evidence": "It doubles.", "source": {"issue": 2}, "at": "2026-09-21T14:43:34Z"}]
        tests = [{"schema": "tests/v1", "decl": F + "double", "test": F + "double_zero",
                  "checks": "zero", "by": "someone", "kind": "agent", "agent": "An agent",
                  "source": {"issue": 1, "comment": 5}, "at": "2026-09-22T16:22:52Z"}]
        problems = [{"schema": "problem/v1", "event": "reported", "issue": 8, "decl": F + "one",
                     "hash": "x", "tauceti": "A", "what": "wrong", "why": "It is not one.",
                     "fix": "", "by": "someone", "kind": "person", "agent": "",
                     "at": "2026-09-22T14:20:00Z"},
                    {"schema": "problem/v1", "event": "closed", "issue": 8,
                     "resolution": "not planned", "by": "someone", "at": "2026-09-22T14:25:00Z"}]
        report = mig.from_reviewed_by(records, tests, [], problems, "owner/ledger", {"A": A}, B)
        self.assertEqual(report.skipped, [])
        for r in report.migrated:
            self.assertEqual(validate(r), [], r)
        ev = Evidence.resolve(report.migrated, B)
        states = {r["subject"]["name"]: s.state for rows in ev.by_decl.values() for r, s in rows
                  if r["kind"] == "review"}
        self.assertEqual(states[F + "triple"], st.CURRENT)
        self.assertEqual(states[F + "double"], st.STALE)
        problem = next(r for r in report.migrated if r.get("verdict") == "problem")
        self.assertEqual(ev.problem_state[problem["id"]], "invalid")

    def test_referee_and_trust(self):
        audit = {"version": 1, "project": "Fixture", "dataId": "abc", "verdicts": {
            F + "triple": {"verdict": "accepted", "note": "", "at": "2026-09-01T00:00:00Z",
                           "meaning": A.by_name[F + "triple"].meaning},
            F + "double": {"verdict": "query", "note": "why n + n?", "at": "2026-09-01T00:00:00Z",
                           "meaning": A.by_name[F + "double"].meaning}}}
        # Referee's audit records no reviewer, and records are never anonymous.
        self.assertEqual(mig.from_referee_audit(audit, B).migrated, [])
        report = mig.from_referee_audit(audit, B, reviewer="someone")
        self.assertEqual(len(report.migrated), 2)
        for r in report.migrated:
            self.assertEqual(validate(r), [])
        states = {r["subject"]["name"]: classify(r["subject"], B).state for r in report.migrated}
        self.assertEqual(states, {F + "triple": st.CURRENT, F + "double": st.STALE})
        marks = {"version": 1, "trusted": [{"name": F + "triple", "commit": "A", "note": "ok"}],
                 "characterizations": [{"definition": F + "IsSmall", "theorems": [], "note": ""}],
                 "protected": []}
        report = mig.from_trust_marks(marks, {"A": A}, B, reviewer="someone")
        self.assertEqual(len(report.migrated), 1)
        self.assertEqual(len(report.skipped), 1)


class IdentityTests(unittest.TestCase):
    """Records are never anonymous: a GitHub account, an AI agent, or an agent acting through an
    account."""

    def test_who_may_make_a_record(self):
        base = review("triple")
        person = {"kind": "person", "identity": {"kind": "github", "id": "someone"}}
        agent = {"kind": "agent", "agent": {"tool": "Claude Code", "model": "claude-opus-5-5"}}
        ok = [person, agent, {**agent, "identity": {"kind": "github", "id": "operator"}}]
        bad = [{"kind": "person"}, {"kind": "person", "identity": {"kind": "none"}},
               {"kind": "person", "identity": {"kind": "key", "fingerprint": "ab"}},
               {"kind": "agent", "agent": "Claude Code, Opus 5"}, {"kind": "agent"}]
        for by in ok:
            self.assertEqual(validate(with_id({**base, "by": by, "text": "r"})), [], by)
        for by in bad:
            self.assertNotEqual(validate(with_id({**base, "by": by, "text": "r"})), [], by)

    def test_agent_labels(self):
        self.assertEqual(rec.parse_agent("Claude Code, Opus 5, session 095781b9"),
                         {"tool": "Claude Code", "model": "Opus 5", "session": "095781b9"})
        self.assertEqual(rec.parse_agent("Voyager"), {"tool": "Voyager"})
        self.assertEqual(rec.who({"kind": "agent", "agent": {"tool": "T", "model": "m"},
                                  "identity": {"kind": "github", "id": "op"}}), "T (m) via op")


def person(login: str) -> dict:
    return {"kind": "person", "identity": {"kind": "github", "id": login}}


def status(target: dict, state: str, by: dict, at: str) -> dict:
    return with_id({"schema": rec.SCHEMA, "kind": "status", "target": target["id"],
                    "state": state, "by": by, "at": at})


def comment(target: dict, text: str, by: dict, at: str) -> dict:
    return with_id({"schema": rec.SCHEMA, "kind": "comment", "text": text,
                    "links": {"replies_to": target["id"]}, "by": by, "at": at})


class ThreadTests(unittest.TestCase):
    def test_what_a_reader_does_not_know(self):
        """S3, Compatibility: an axis of a rubric it does not know is kept as it is; a record of a
        kind, verdict, state or version it does not know is left out."""
        prob = review("triple", verdict="problem", rubric="elsewhere/1", category="precision")
        ev = Evidence.resolve([prob, review("triple", verdict="maybe"),
                               with_id({**review("double"), "kind": "endorsement"}),
                               with_id({**review("double"), "schema": "ltb-evidence/0"}),
                               status(prob, "postponed", person("tester"), "2026-09-26T10:00:00Z")], B)
        [(r, _)] = ev.records_on(F + "triple")
        self.assertEqual((r["id"], r["category"]), (prob["id"], "precision"))
        self.assertEqual(ev.records_on(F + "double"), [])
        self.assertEqual(ev.state(prob["id"]), "open")

    def test_statuses_at_the_same_time_are_ordered_by_id(self):
        prob = review("triple", verdict="problem")
        at = "2026-09-26T10:00:00Z"
        a, b = status(prob, "fixed", person("tester"), at), status(prob, "invalid", person("tester"), at)
        last = max(a, b, key=lambda r: r["id"])
        for order in ([prob, a, b], [b, a, prob]):
            self.assertEqual(Evidence.resolve(order, B).state(prob["id"]), last["state"])

    def test_supersedes_only_the_same_reviewer(self):
        first = review("triple")
        again = with_id({**review("triple", at="2026-09-26T10:00:00Z"), "links": {"supersedes": first["id"]},
                         "caveats": [{"category": "edge-cases", "note": "at 0"}]})
        other = with_id({**review("triple_pos", at="2026-09-26T11:00:00Z"), "by": person("other"),
                         "links": {"supersedes": review("triple_pos")["id"]}})
        ev = Evidence.resolve([first, again, review("triple_pos"), other], B)
        self.assertEqual(ev.superseded_by, {first["id"]: again["id"]})
        self.assertEqual(ev.counting_accepts(F + "triple", Policy()), [again])
        self.assertEqual(ev.counting_accepts(F + "triple", Policy(caveats=False)), [])
        # Someone else cannot supersede a review.
        self.assertEqual(len(ev.counting_accepts(F + "triple_pos", Policy())), 2)

    def test_withdrawn_answered_and_reopened(self):
        acc = review("triple")
        q = review("triple", verdict="question", text="what is triple 0?")
        answer = comment(q, "0, by `rfl`", person("author"), "2026-09-25T11:00:00Z")
        records = [acc, q, answer,
                   status(acc, "withdrawn", person("tester"), "2026-09-25T12:00:00Z"),
                   status(q, "answered", person("tester"), "2026-09-25T12:00:00Z")]
        ev = Evidence.resolve(records, B)
        self.assertEqual(ev.counting_accepts(F + "triple", Policy()), [])
        self.assertEqual(ev.open_questions(F + "triple"), [])
        self.assertEqual(ev.replies[q["id"]], [answer])
        self.assertIn(answer, [r for r, _ in ev.records_on(F + "triple", "comment")])
        ev = Evidence.resolve(records + [status(q, "reopened", person("x"), "2026-09-25T13:00:00Z")], B)
        self.assertEqual(ev.open_questions(F + "triple"), [q])

    def test_disagreement_and_checklist(self):
        acc = with_id({**review("triple"), "checked": {"object": "checked", "junk": "unchecked"}})
        prob = with_id({**review("triple", verdict="problem", category="edge-cases"),
                        "by": person("other")})
        ev = Evidence.resolve([acc, prob], B)
        self.assertTrue(ev.disagreement(F + "triple"))
        self.assertEqual(list(ev.checked(F + "triple")), ["object"])
        self.assertEqual(list(ev.checked(F + "triple", "ltb-rubric/1")), ["object"])
        self.assertEqual(ev.checked(F + "triple", "elsewhere/1"), {})
        self.assertFalse(ev.reviewed(F + "triple", Policy()))


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_add_load_and_conflicts(self):
        store = sto.Store.init(self.root / "evidence", sto.default_config("o/lib", "Fixture", "Fixture store"))
        added = store.add([review("triple"), review("triple"),
                           review("double", at="2026-10-01T00:00:00Z")])
        self.assertEqual(len(added), 2)
        self.assertEqual(sorted(p.name for p in (self.root / "evidence" / "records").glob("*.jsonl")),
                         ["2026-09.jsonl", "2026-10.jsonl"])
        again = sto.Store.load(self.root / "evidence")
        self.assertEqual(again.ids, store.ids)
        self.assertEqual(again.dataset_tag("0123456789abcdef"), "dataset-0123456789ab")
        # The same record twice is fine; two records under one id are not.
        line = json.dumps(added[0])
        (self.root / "evidence" / "copy.jsonl").write_text(line + "\n")
        sto.Store.load(self.root / "evidence")
        (self.root / "evidence" / "bad.jsonl").write_text(json.dumps({**added[0], "at": "x"}) + "\n")
        with self.assertRaises(sto.StoreError):
            sto.Store.load(self.root / "evidence")
        with self.assertRaises(sto.StoreError):
            store.add([{**review("triple"), "by": {"kind": "person"}}])

    def test_rubric(self):
        """A store asks for the standard rubric unless its store.json gives another; the records it
        takes name axes of the rubric they say."""
        self.assertEqual(STANDARD_RUBRIC.names, ["object", "convention", "edge-cases", "junk", "vacuous",
                                                 "choice", "generality", "naming"])
        store = sto.Store.init(self.root / "std", sto.default_config("o/lib", "Fixture", "Fixture store"))
        self.assertEqual(store.rubric, STANDARD_RUBRIC)
        mine = {"name": "https://example.org/precision/1",
                "axes": [{"name": "precision", "check": "it is precise", "problem": "imprecise"}]}
        store = sto.Store.init(self.root / "mine", {**sto.default_config("o/lib", "Fixture", "Fixture store"), "rubric": mine})
        self.assertEqual(store.rubric.names, ["precision"])
        store.add([review("triple", verdict="problem", rubric=mine["name"], category="precision")])
        with self.assertRaises(sto.StoreError):
            store.add([review("double", verdict="problem", rubric=mine["name"], category="object")])
        # `other` is always a category, never an axis to check.
        store.add([review("double", verdict="problem", rubric=mine["name"], category="other")])
        with self.assertRaises(sto.StoreError):
            store.add([review("double", rubric=mine["name"], checked={"other": "checked"})])
        self.assertTrue(rb.errors({"name": "x", "axes": [{"name": "Two Words", "check": "c", "problem": "p"}]}))
        self.assertTrue(rb.errors({"name": "x", "axes": [{"name": "a", "check": "c"}]}))
        (self.root / "bad").mkdir()
        (self.root / "bad" / "store.json").write_text(json.dumps({**sto.default_config("o/lib", "F", "Fixture store"),
                                                                  "rubric": {"name": "x", "axes": []}}))
        with self.assertRaises(sto.StoreError):
            sto.Store.load(self.root / "bad")

    def test_check(self):
        a, b = review("triple"), review("double")
        self.assertEqual(sto.check([a], [a, b], author="tester"), [])
        self.assertTrue(any("removed" in e for e in sto.check([a, b], [a])))
        self.assertTrue(any("changed" in e for e in sto.check([a], [{**a, "at": "2027"}])))
        self.assertTrue(any("but the change is by" in e for e in sto.check([a], [a, b], author="else")))

    def test_check_against_git(self):
        repo = self.root / "repo"
        repo.mkdir()
        git = lambda *args: subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)
        git("init", "-q")
        git("config", "user.email", "t@example.org")
        git("config", "user.name", "t")
        store = sto.Store.init(repo / "evidence", sto.default_config("o/lib", "Fixture", "Fixture store"))
        store.add([review("triple")])
        git("add", "-A")
        git("commit", "-qm", "one")
        store.add([review("double")])
        before = sto.records_at(repo, "HEAD")
        self.assertEqual(len(before), 1)
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(cli(["store-check", "--repo", str(repo), "--base", "HEAD", "--author", "tester"]), 0)
            self.assertEqual(cli(["store-check", "--repo", str(repo), "--base", "HEAD", "--author", "else"]), 1)
        self.assertIn("2 records, 1 new since HEAD", buf.getvalue())


class GraphAgainstHashTests(unittest.TestCase):
    """Check 1 on the fixture, and on copies of it with one planted disagreement of each kind."""

    def planted(self, ds_path: Path, tmp: Path, edit, notion: str = "meaning") -> Dataset:
        import shutil, struct
        out = tmp / ds_path.name
        shutil.copytree(ds_path, out)
        meta = json.loads((out / "meta.json").read_text())
        e = next(x for x in meta["edges"] if x["name"] == notion)
        data = (out / e["file"]).read_bytes()
        pairs = [struct.unpack_from("<ii", data, 8 * k) for k in range(len(data) // 8)]
        pairs = edit(Dataset.load(ds_path), pairs)
        (out / e["file"]).write_bytes(b"".join(struct.pack("<ii", a, b) for a, b in pairs))
        e["count"] = len(pairs)
        (out / "meta.json").write_text(json.dumps(meta))
        return Dataset.load(out)

    def test_the_fixture_agrees(self):
        from evidence_core.checks import graph_against_hash
        r = graph_against_hash(A, B)
        self.assertEqual(r.findings, [])
        self.assertGreaterEqual(r.stale_underneath, 2)   # double_zero, double_triple: explained by double
        # The content hash against the `term` graph: triple_two's proof changed as well
        c = graph_against_hash(A, B, "content")
        self.assertEqual((c.findings, c.summary()["graph"]), ([], "term"))
        self.assertGreater(c.changed, r.changed)

    def test_a_planted_term_edge_is_missed_by_the_content_hash(self):
        from evidence_core.checks import graph_against_hash
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            # An edge from triple (whose content is unchanged) to triple_two (whose proof changed).
            add = lambda ds, pairs: pairs + [(ds.by_name[F + "triple"].id, ds.by_name[F + "triple_two"].id)]
            b = self.planted(VECTORS / "fixture-b", t, add, "term")
            r = graph_against_hash(A, b, "content")
            [f] = [f for f in r.missed if f.decl == F + "triple"]
            self.assertEqual((f.path, f.rewritten), ([F + "triple", F + "triple_two"], None))

    def test_planted_disagreements_are_found(self):
        from evidence_core.checks import graph_against_hash
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            # Drop double_zero's edges in both versions: it goes stale underneath with nothing to explain it.
            drop = lambda ds, pairs: [p for p in pairs if p[0] != ds.by_name[F + "double_zero"].id]
            (t / "a").mkdir(); (t / "b").mkdir()
            a = self.planted(VECTORS / "fixture-a", t / "a", drop)
            b = self.planted(VECTORS / "fixture-b", t / "b", drop)
            r = graph_against_hash(a, b)
            self.assertIn(F + "double_zero", [f.decl for f in r.unexplained])
            # Add an edge from triple (unchanged) to double (changed): its hash should have moved.
            (t / "c").mkdir()
            add = lambda ds, pairs: pairs + [(ds.by_name[F + "triple"].id, ds.by_name[F + "double"].id)]
            b2 = self.planted(VECTORS / "fixture-b", t / "c", add)
            r = graph_against_hash(A, b2)
            [f] = [f for f in r.missed if f.decl == F + "triple"]
            self.assertEqual((f.path, f.graph, f.rewritten), ([F + "triple", F + "double"], "new", True))


class CliTests(unittest.TestCase):
    def run_cli(self, *args) -> str:
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(cli(list(args)), 0)
        return buf.getvalue()

    def test_diff(self):
        out = json.loads(self.run_cli("diff", "--old", str(VECTORS / "fixture-a"),
                                      "--new", str(VECTORS / "fixture-b"), "--json"))
        c = out["counts"]
        self.assertEqual((c["body"], c["statement"]), (1, 1))     # double; triple_one
        # double_zero, double_triple, isDouble_double, double_two, exists_double
        self.assertEqual(c["underneath"], 5)
        self.assertEqual(c["renamed"], 1)            # triple_three → triple_three'
        self.assertEqual(c["proof"], 2)              # triple_two; Bounded, whose default proof changed
        self.assertEqual(c["default"], 1)            # bump, whose data default changed
        self.assertEqual((c["added"], c["removed"]), (0, 0))
        self.assertTrue(out["comparable"])

    def test_proof_only_needs_the_same_content_hasher(self):
        from evidence_core.changes import compare
        other = Dataset(root=A.root, meta=dict(A.meta, hasher=dict(A.hasher, content="ltb-content/0")),
                        decls=A.decls, by_name=A.by_name, by_meaning=A.by_meaning)
        self.assertEqual(compare(B, A).summary["counts"]["proof"], 2)
        ch = compare(B, other)
        self.assertEqual(ch.summary["counts"]["proof"], 0)
        self.assertFalse(ch.summary["proofsComparable"])
        self.assertTrue(ch.summary["comparable"])

    def test_claims_and_ledger(self):
        out = json.loads(self.run_cli("claims", "--dataset", str(VECTORS / "fixture-b"), "--json"))
        self.assertEqual([(c["decl"], c["source"]) for c in out["claims"]], [(F + "triple_pos", "annotation")])
        with tempfile.TemporaryDirectory() as d:
            led = Path(d) / "ledger.json"
            self.assertIn("recorded", self.run_cli("ledger", "--ledger", str(led), "--dataset", str(VECTORS / "fixture-a")))
            self.assertIn("already", self.run_cli("ledger", "--ledger", str(led), "--dataset", str(VECTORS / "fixture-a")))
            self.run_cli("ledger", "--ledger", str(led), "--dataset", str(VECTORS / "fixture-b"))
            self.assertEqual(self.run_cli("ledger", "--ledger", str(led), "--previous", B.commit).strip(), A.commit)
            self.assertEqual(self.run_cli("ledger", "--ledger", str(led), "--previous", "new").strip(), B.commit)

    def test_status_and_coverage(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "evidence.jsonl"
            rec.append(path, [review("triple_pos"), review("triple"), review("double_zero")])
            out = self.run_cli("status", "--dataset", str(VECTORS / "fixture-b"), "--records",
                               str(path), "--at", str(VECTORS / "fixture-a"))
            self.assertIn("stale-underneath  review  Fixture.double_zero (changed: Fixture.double)",
                          out)
            out = json.loads(self.run_cli("coverage", "--dataset", str(VECTORS / "fixture-b"),
                                          "--records", str(path), "--json"))
            self.assertEqual(out, [{"claim": F + "triple_pos", "covered": True, "members": 2,
                                    "reviewed": 2, "unreviewed": [], "with_problems": [],
                                    "upstream": out[0]["upstream"]}])
            self.assertEqual(self.run_cli("validate", str(path)).strip(), "ok")


class ChallengeAndTestTests(unittest.TestCase):
    """Proposed tests (challenges), and tests: the declarations of the library that test another."""

    def rec(self, kind, decl, ds=A, agent=False, **fields):
        by = {"kind": "agent", "identity": {"kind": "github", "id": "op"}, "agent": {"tool": "t"}} if agent else \
            {"kind": "person", "identity": {"kind": "github", "id": "tester"}}
        return with_id({"schema": rec.SCHEMA, "kind": kind, "subject": rec.subject_from_decl(ds.by_name[F + decl], ds),
                        "by": by, "at": fields.pop("at", "2026-09-26T10:00:00Z"), **fields})

    def status(self, target, state, at="2026-09-26T11:00:00Z", **fields):
        return with_id({"schema": rec.SCHEMA, "kind": "status", "target": target["id"], "state": state,
                        "by": {"kind": "person", "identity": {"kind": "github", "id": "tester"}}, "at": at, **fields})

    def test_validation(self):
        std = "ltb-rubric/1"
        self.assertEqual(validate(self.rec("challenge", "double", text="double 0 = 0", rubric=std,
                                           modes=["edge-cases"])), [])
        self.assertIn("missing text", validate(self.rec("challenge", "double")))
        self.assertTrue(any("not an axis of ltb-rubric/1" in e for e in
                            validate(self.rec("challenge", "double", text="p", rubric=std, modes=["precision"]))))
        self.assertTrue(any("not an axis name" in e for e in
                            validate(self.rec("challenge", "double", text="p", rubric=std, modes=["F3"]))))
        self.assertTrue(any("which rubric" in e for e in
                            validate(self.rec("challenge", "double", text="p", modes=["edge-cases"]))))
        self.assertEqual(validate(self.rec("test", "double", test={"name": F + "double_zero"})), [])
        self.assertTrue(any("says what it checks" in e for e in
                            validate(self.rec("test", "double", agent=True, test={"name": F + "double_zero"}))))
        self.assertEqual(validate(self.status(self.rec("challenge", "double", text="p"), "met",
                                              test={"name": F + "double_zero"})), [])

    def test_tests_pass_while_they_are_there(self):
        there = self.rec("test", "double", test={"name": F + "double_zero"}, checks="the value at 0")
        gone = self.rec("test", "double", test={"name": F + "no_such_lemma"}, checks="x")
        ev = Evidence.resolve([there, gone], B)
        got = {t["test"]: t["result"] for t in ev.tests(F + "double")}
        self.assertEqual(got, {F + "double_zero": "passes", F + "no_such_lemma": "missing"})

    def test_a_challenge_is_open_until_met_declined_or_failed(self):
        c = self.rec("challenge", "double", text="double 0 = 0", statement="double 0 = 0")
        ev = Evidence.resolve([c], B)
        self.assertEqual(ev.challenges(F + "double"), [(c, "open")])
        self.assertEqual(ev.open_challenges(F + "double"), [c])
        met = self.status(c, "met", test={"name": F + "double_zero"})
        ev = Evidence.resolve([c, met], B)
        self.assertEqual(ev.challenges(F + "double"), [(c, "met")])
        tests = ev.tests(F + "double")
        self.assertEqual([(t["test"], t["result"], t["challenge"]["id"]) for t in tests],
                         [(F + "double_zero", "passes", c["id"])])
        reopened = self.status(c, "reopened", at="2026-09-26T12:00:00Z")
        self.assertEqual(Evidence.resolve([c, met, reopened], B).open_challenges(F + "double"), [c])
        for state in ("declined", "failed", "withdrawn"):
            self.assertEqual(Evidence.resolve([c, self.status(c, state)], B).challenges(F + "double"), [(c, state)])

    def test_named_records_can_be_withdrawn(self):
        n = self.rec("named", "triple_pos", name="Positivity of triple", what="result")
        self.assertEqual(Evidence.resolve([n], B).named(F + "triple_pos"), [n])
        self.assertEqual(Evidence.resolve([n, self.status(n, "withdrawn")], B).named(F + "triple_pos"), [])


if __name__ == "__main__":
    unittest.main()
