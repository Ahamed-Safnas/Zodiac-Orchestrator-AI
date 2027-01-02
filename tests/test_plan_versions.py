"""Phase 1 tests, runnable with pytest or unittest discovery."""

import hashlib
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from pydantic import ValidationError

from agents.planner import get_plan_summary
from app.data_layer import SyntheticData
from app.models.contracts import (
    AgentRequest, AgentResponse, ExecutionSummary, PlanSummary, PlanningContext,
    ReviewRecommendation,
)
from app.feature.plan_versions import resolve_plan_version, select_planner_version
from data.prepare_data import prepare_data

SOURCE = Path(__file__).resolve().parents[1] / "data" / "orchestrator_test.db"


class VersionResolutionTests(unittest.TestCase):
    def test_numeric_latest(self):
        for versions, expected in [(["V1"], "V1"), (["V1", "V2", "V3"], "V3"),
                                   (["V10", "V2", "V1"], "V10")]:
            with self.subTest(versions=versions):
                self.assertEqual(resolve_plan_version(versions), expected)

    def test_original_specific_and_missing(self):
        self.assertEqual(resolve_plan_version(["V2", "V1"], "original"), "V1")
        self.assertEqual(resolve_plan_version(["V1", "V2"], "V2"), "V2")
        self.assertIsNone(resolve_plan_version(["V2"], "original"))
        self.assertIsNone(resolve_plan_version(["V1"], "V9"))
        self.assertIsNone(resolve_plan_version([], "latest"))

    def test_invalid_versions_are_rejected(self):
        for version in ["V0", "V01", "v1", "Vx", "latest"]:
            with self.subTest(version=version), self.assertRaises(ValueError):
                resolve_plan_version([version], "latest")
        with self.assertRaises(ValidationError):
            PlanningContext(vessel_visit_id="VV-A-001", plan_version="Vx")

    def test_selector_policy(self):
        self.assertEqual(select_planner_version("plan_vs_actual", "V1"), "latest")
        self.assertEqual(select_planner_version("plan_vs_actual", "original"), "latest")
        self.assertEqual(select_planner_version("planning", "original"), "original")
        self.assertEqual(select_planner_version("planning", "V2"), "V2")


class SyntheticDataTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.database = Path(self.temp.name) / "synthetic.db"
        self.source_hash = hashlib.sha256(SOURCE.read_bytes()).digest()
        prepare_data(SOURCE, self.database)
        self.data = SyntheticData(self.database)

    def tearDown(self):
        self.assertEqual(hashlib.sha256(SOURCE.read_bytes()).digest(), self.source_hash)

    def request(self, version, visit="VV-C-003"):
        return AgentRequest[PlanningContext](
            request_id="REQ-TEST", agent_id="vessel_planner", action="get_plan_summary",
            context=PlanningContext(vessel_visit_id=visit, plan_version=version),
        )

    def test_resolved_version_and_evidence(self):
        response = get_plan_summary(self.request("latest"), self.data)
        self.assertEqual(response.status, "success")
        self.assertEqual(response.data.plan_version, "V2")
        self.assertEqual(response.data.vessel_visit_id, "VV-C-003")
        self.assertEqual([e.ref for e in response.evidence], ["PLAN-C-V2"])
        self.assertEqual(get_plan_summary(self.request("original"), self.data).data.plan_version, "V1")
        self.assertEqual(get_plan_summary(self.request("V2"), self.data).data.plan_version, "V2")

    def test_missing_version_and_missing_plan(self):
        for request in [self.request("V9"), self.request("latest", "VV-B-002")]:
            response = get_plan_summary(request, self.data)
            self.assertEqual(response.status, "not_found")
            self.assertIsNone(response.data)
            self.assertTrue(response.errors)

    def test_numeric_latest_from_database(self):
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute("""INSERT INTO vessel_plan
                (plan_ref, vessel_visit_id, plan_version, window_start, window_end,
                 planned_moves, planned_hours, planned_productivity_mph, quay_cranes, source)
                SELECT 'PLAN-C-V10', vessel_visit_id, 'V10', window_start, window_end,
                       planned_moves, planned_hours, planned_productivity_mph, quay_cranes, source
                FROM vessel_plan WHERE plan_ref = 'PLAN-C-V2'""")
        self.assertEqual(get_plan_summary(self.request("latest"), self.data).data.plan_version, "V10")

    def test_working_copy_preserves_source_schema_and_rows(self):
        with closing(sqlite3.connect(SOURCE.resolve().as_uri() + "?mode=ro", uri=True)) as original:
            with closing(sqlite3.connect(self.database)) as working:
                tables = [row[0] for row in original.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
                )]
                self.assertEqual(tables, [row[0] for row in working.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
                )])
                for table in tables:
                    with self.subTest(table=table):
                        source_rows = original.execute(f"SELECT * FROM {table}").fetchall()
                        query = f"SELECT * FROM {table}"
                        if table == "vessel_plan":
                            query += " WHERE plan_ref != 'PLAN-C-V2'"
                        self.assertCountEqual(source_rows, working.execute(query).fetchall())
                plan_columns = [row[1] for row in working.execute("PRAGMA table_info(vessel_plan)")]
                self.assertNotIn("created_at", plan_columns)

    def test_name_lookup_and_execution_contract(self):
        self.assertEqual(self.data.visits_for_name(" vessel-a "), ["VV-A-001"])
        self.assertEqual(self.data.visits_for_name("unknown"), [])
        execution, evidence = self.data.get_execution("VV-K-010")
        self.assertIsInstance(execution, ExecutionSummary)
        self.assertEqual(execution.executed_plan_version, "V1")
        self.assertEqual(len(execution.equipment_events), 2)
        self.assertIn("EVT-K-0900", [e.ref for e in evidence])
        self.assertIsNone(self.data.get_execution("VV-G-007"))
        self.assertEqual(self.data.get_yard("VV-A-001")[0].yard_block, "BLOCK-1")

    def test_original_values_preserved(self):
        plan, _ = self.data.get_plan("VV-A-001", "latest")
        actual, _ = self.data.get_execution("VV-A-001")
        self.assertEqual(plan.planned_productivity_mph, 30)
        self.assertEqual(actual.actual_productivity_mph, 24)
        with self.assertRaises(FileExistsError):
            prepare_data(SOURCE, self.database)
        with self.assertRaises(ValueError):
            prepare_data(SOURCE, SOURCE)

    def test_contract_rejects_unresolved_versions_and_unreviewed_recommendations(self):
        with self.assertRaises(ValidationError):
            PlanSummary(vessel_visit_id="VV-A-001", plan_version="latest", planned_window={})
        with self.assertRaises(ValidationError):
            ReviewRecommendation(text="Review", review_required=False, evidence_refs=["EVT-A-0457"])
        with self.assertRaises(ValidationError):
            AgentResponse[PlanSummary](request_id="r", agent_id="p", agent_version="v", status="success", extra=True)
        with self.assertRaises(ValidationError):
            AgentResponse[PlanSummary](request_id="r", agent_id="p", agent_version="v", status="success")


if __name__ == "__main__":
    unittest.main()
