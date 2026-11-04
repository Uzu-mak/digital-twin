"""Reading list and goals: storage, the admin-protected API, and the Twin's use of it."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import server
from journal import LocalJournalStore, RedisJournalStore, evidence_text, ordered
from retrieval import GROUNDING_POLICY, retrieve_sources
from fake_redis import FakeRedis

TOKEN = "test-admin-token-0123456789abcdef"
AUTH = {"Authorization": f"Bearer {TOKEN}"}

PAPER = {
    "kind": "paper",
    "title": "From Local to Global: A Graph RAG Approach to Query-Focused Summarization",
    "authors": "Edge et al.",
    "year": 2024,
    "url": "https://arxiv.org/abs/2404.16130",
    "date": "2026-10",
    "note": "Community summaries help global questions that plain vector search misses.",
    "tags": ["GraphRAG", "retrieval"],
}
GOAL = {"kind": "goal", "title": "Publish the Gnoseis validation paper", "status": "in_progress", "date": "2027-06",
        "note": "Turn the readiness checks into a reproducible benchmark."}


class JournalStoreTests(unittest.TestCase):
    def test_local_store_round_trips_and_starts_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = LocalJournalStore(Path(tmp) / "journal.json")
            self.assertEqual(store.load(), [])
            store.save([{"id": "a1", "kind": "goal", "title": "x"}])
            self.assertEqual(store.load()[0]["id"], "a1")

    def test_redis_store_writes_one_document(self):
        fake = FakeRedis()
        store = RedisJournalStore(redis_client=fake)
        store.save([{"id": "b2", "kind": "paper", "title": "y"}])
        self.assertEqual(json.loads(fake.values[RedisJournalStore.KEY])["entries"][0]["id"], "b2")
        self.assertEqual(store.load()[0]["title"], "y")

    def test_goals_in_progress_come_first_and_papers_newest_first(self):
        groups = ordered([
            {"id": "1", "kind": "goal", "status": "achieved", "title": "done"},
            {"id": "2", "kind": "goal", "status": "in_progress", "title": "now"},
            {"id": "3", "kind": "paper", "date": "2026-01", "title": "old"},
            {"id": "4", "kind": "paper", "date": "2026-10", "title": "new"},
        ])
        self.assertEqual([g["title"] for g in groups["goals"]], ["now", "done"])
        self.assertEqual([p["title"] for p in groups["papers"]], ["new", "old"])


class JournalApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = LocalJournalStore(Path(self.tmp.name) / "journal.json")
        self.patches = [
            patch.object(server, "_journal_store", return_value=self.store),
            patch.dict(os.environ, {"TWIN_ADMIN_TOKEN": TOKEN}),
        ]
        for p in self.patches:
            p.start()
        self.client = TestClient(server.app)

    def tearDown(self) -> None:
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def test_anyone_can_read_but_only_the_admin_can_write(self):
        self.assertEqual(self.client.get("/journal").json(), {"papers": [], "goals": []})
        self.assertEqual(self.client.post("/journal", json=PAPER).status_code, 401)
        self.assertEqual(self.client.post("/journal", json=PAPER, headers={"Authorization": "Bearer wrong"}).status_code, 401)
        self.assertEqual(self.client.post("/journal/verify", headers=AUTH).json(), {"ok": True})

    def test_editing_is_off_without_a_long_enough_token(self):
        with patch.dict(os.environ, {"TWIN_ADMIN_TOKEN": "short"}):
            r = self.client.post("/journal", json=PAPER, headers={"Authorization": "Bearer short"})
        self.assertEqual(r.status_code, 503)

    def test_create_update_delete(self):
        created = self.client.post("/journal", json=PAPER, headers=AUTH)
        self.assertEqual(created.status_code, 201, created.text)
        entry = created.json()
        self.assertEqual(entry["status"], "read")  # default for a paper
        self.client.post("/journal", json=GOAL, headers=AUTH)

        listed = self.client.get("/journal")
        self.assertIn("max-age", listed.headers["cache-control"])
        self.assertEqual(len(listed.json()["papers"]), 1)
        self.assertEqual(listed.json()["goals"][0]["status"], "in_progress")

        updated = self.client.put(f"/journal/{entry['id']}", json={**PAPER, "status": "reading"}, headers=AUTH)
        self.assertEqual(updated.json()["status"], "reading")
        self.assertEqual(updated.json()["created_at"], entry["created_at"])

        self.assertEqual(self.client.delete(f"/journal/{entry['id']}", headers=AUTH).status_code, 204)
        self.assertEqual(self.client.get("/journal").json()["papers"], [])
        self.assertEqual(self.client.delete("/journal/missing", headers=AUTH).status_code, 404)

    def test_bad_input_is_refused(self):
        for bad in (
            {**PAPER, "url": "javascript:alert(1)"},
            {**PAPER, "status": "achieved"},
            {**GOAL, "status": "read"},
            {**PAPER, "date": "next week"},
            {**PAPER, "title": "   "},
        ):
            self.assertEqual(self.client.post("/journal", json=bad, headers=AUTH).status_code, 422, bad)

    def test_goals_drop_paper_only_fields(self):
        r = self.client.post("/journal", json={**GOAL, "authors": "me", "year": 2026}, headers=AUTH)
        self.assertIsNone(r.json()["authors"])
        self.assertIsNone(r.json()["year"])

    def test_cors_allows_the_admin_header(self):
        r = self.client.options("/journal", headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "PUT",
            "Access-Control-Request-Headers": "authorization,content-type",
        })
        self.assertEqual(r.status_code, 200)
        self.assertIn("authorization", r.headers["access-control-allow-headers"].lower())


class JournalRetrievalTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.profile = Path(self.tmp.name)
        (self.profile / "facts.json").write_text(json.dumps({"full_name": "Jeremiah"}), encoding="utf-8")
        (self.profile / "summary.txt").write_text("AI engineer.", encoding="utf-8")
        self.entries = [{"id": "p", **PAPER, "status": "read"}, {"id": "g", **GOAL}]

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _sources(self, query):
        return retrieve_sources(query, catalog={"repositories": []}, profile_data_dir=self.profile,
                                journal_entries=self.entries)

    def test_reading_questions_bring_in_the_list_with_its_citation(self):
        journal = [s for s in self._sources("What papers has Jerry been reading?") if s["source_id"] == "profile:journal"]
        self.assertEqual(len(journal), 1)
        self.assertEqual(journal[0]["citation"], "[Reading list and goals]")
        self.assertIn("Graph RAG Approach", journal[0]["content"])
        self.assertIn("Goal (in progress, target 2027-06)", journal[0]["content"])

    def test_a_matching_word_also_brings_it_in(self):
        ids = [s["source_id"] for s in self._sources("Tell me about Gnoseis")]
        self.assertIn("profile:journal", ids)

    def test_unrelated_questions_leave_it_out(self):
        ids = [s["source_id"] for s in self._sources("Which university did he attend?")]
        self.assertNotIn("profile:journal", ids)

    def test_goals_are_intentions_and_takeaways_are_his(self):
        text = evidence_text(self.entries)
        self.assertIn("Jeremiah's takeaway:", text)
        self.assertIn("never present a planned or in-progress goal as something he has done", GROUNDING_POLICY)


if __name__ == "__main__":
    unittest.main()
