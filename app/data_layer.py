"""Read-only access to the working synthetic SQLite database."""

import sqlite3
from contextlib import closing
from pathlib import Path

from app.models.contracts import (
    EquipmentEvent, EvidenceRef, ExecutionSummary, PlanSummary,
    TimeWindow, YardSummary,
)
from app.feature.plan_versions import resolve_plan_version


class SyntheticData:
    def __init__(self, database: Path):
        self.database = database.resolve()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database.as_uri() + "?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        return connection

    def visits_for_name(self, name: str) -> list[str]:
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT vessel_visit_id FROM vessel_visit WHERE vessel_name = ? COLLATE NOCASE "
                "ORDER BY vessel_visit_id", (name.strip(),),
            )
            return [row["vessel_visit_id"] for row in rows]

    def list_visits(self) -> list[tuple[str, str]]:
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT vessel_visit_id, vessel_name FROM vessel_visit ORDER BY vessel_visit_id"
            )
            return [(row["vessel_visit_id"], row["vessel_name"]) for row in rows]

    def get_plan(self, visit_id: str, selector: str) -> tuple[PlanSummary, list[EvidenceRef]] | None:
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT * FROM vessel_plan WHERE vessel_visit_id = ?", (visit_id,),
            ).fetchall()
            resolved = resolve_plan_version((row["plan_version"] for row in rows), selector)
            if resolved is None:
                return None
            matching = [row for row in rows if row["plan_version"] == resolved]
            if len(matching) != 1:
                raise ValueError(f"Multiple plan records for {visit_id} {resolved}")
            row = matching[0]
            evidence = [EvidenceRef(source=row["source"], ref=row["plan_ref"])]
            return PlanSummary(
                vessel_visit_id=visit_id, plan_version=resolved,
                planned_window=TimeWindow(start=row["window_start"], end=row["window_end"]),
                planned_moves=row["planned_moves"], planned_hours=row["planned_hours"],
                planned_productivity_mph=row["planned_productivity_mph"], quay_cranes=row["quay_cranes"],
            ), evidence

    def get_execution(self, visit_id: str) -> tuple[ExecutionSummary, list[EvidenceRef]] | None:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT * FROM vessel_execution WHERE vessel_visit_id = ?", (visit_id,),
            ).fetchone()
            if row is None:
                return None
            events = connection.execute(
                "SELECT * FROM equipment_event WHERE vessel_visit_id = ? ORDER BY start_time, event_ref",
                (visit_id,),
            ).fetchall()
            evidence = [EvidenceRef(source=row["source"], ref=row["exec_ref"])]
            evidence.extend(EvidenceRef(source=e["source"], ref=e["event_ref"]) for e in events)
            return ExecutionSummary(
                vessel_visit_id=visit_id,
                actual_window=TimeWindow(start=row["window_start"], end=row["window_end"]),
                actual_moves=row["actual_moves"], actual_hours=row["actual_hours"],
                actual_productivity_mph=row["actual_productivity_mph"], quay_cranes=row["quay_cranes"],
                executed_plan_version=row["plan_version"],
                equipment_events=[EquipmentEvent.model_validate(dict(event)) for event in events],
            ), evidence

    def get_yard(self, visit_id: str) -> tuple[YardSummary, list[EvidenceRef]] | None:
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT * FROM yard_status WHERE vessel_visit_id = ?", (visit_id,),
            ).fetchone()
            if row is None:
                return None
            return YardSummary(
                vessel_visit_id=visit_id, yard_block=row["yard_block"],
                containers_staged=row["containers_staged"], rehandles=row["rehandles"],
                yard_occupancy_pct=row["yard_occupancy_pct"],
            ), [EvidenceRef(source=row["source"], ref=row["yard_ref"])]
