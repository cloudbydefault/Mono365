"""Append-only SQLite custody ledger with schema versioning."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from mono365.asset_handover.models import (
    DOCUMENT_GENERATED,
    DOCUMENT_PENDING,
    HandoverEvent,
    HandoverItem,
)

SCHEMA_VERSION = 1

_CREATE_V1 = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY NOT NULL,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS handover_events (
    event_id TEXT PRIMARY KEY NOT NULL,
    event_type TEXT NOT NULL CHECK(event_type IN ('SUPPLY', 'RETURN')),
    created_at TEXT NOT NULL,
    tenant_id TEXT,
    operator_object_id TEXT,
    operator_upn TEXT,
    operator_display_name TEXT,
    employee_object_id TEXT,
    employee_display_name TEXT NOT NULL,
    employee_upn TEXT,
    department TEXT,
    company TEXT,
    job_title TEXT,
    related_supply_event_id TEXT,
    comments TEXT,
    generated_pdf_path TEXT,
    document_sha256 TEXT,
    document_status TEXT NOT NULL DEFAULT 'pending',
    return_without_supply INTEGER NOT NULL DEFAULT 0,
    user_signature_kind TEXT,
    it_signature_kind TEXT
);

CREATE TABLE IF NOT EXISTS handover_items (
    item_id TEXT PRIMARY KEY NOT NULL,
    event_id TEXT NOT NULL,
    item_kind TEXT NOT NULL CHECK(item_kind IN ('DEVICE', 'ACCESSORY', 'MANUAL')),
    asset_identifier TEXT,
    serial TEXT,
    display_name TEXT NOT NULL,
    manufacturer TEXT,
    model TEXT,
    os_name TEXT,
    ownership TEXT,
    assigned_upn TEXT,
    entra_device_id TEXT,
    intune_device_id TEXT,
    quantity INTEGER NOT NULL DEFAULT 1,
    condition_note TEXT,
    metadata_json TEXT,
    source_supply_item_id TEXT,
    FOREIGN KEY(event_id) REFERENCES handover_events(event_id)
);

CREATE INDEX IF NOT EXISTS idx_handover_items_event
    ON handover_items(event_id);
CREATE INDEX IF NOT EXISTS idx_handover_items_serial
    ON handover_items(serial);
CREATE INDEX IF NOT EXISTS idx_handover_items_source
    ON handover_items(source_supply_item_id);
CREATE INDEX IF NOT EXISTS idx_handover_events_employee
    ON handover_events(employee_upn, employee_display_name);
CREATE INDEX IF NOT EXISTS idx_handover_events_created
    ON handover_events(created_at);
"""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace(
        "+00:00", "Z"
    )


class AssetHandoverStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._bootstrap()

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def schema_version(self) -> int:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT MAX(version) AS version FROM schema_migrations"
            ).fetchone()
            return int(row["version"] or 0) if row is not None else 0

    def insert_pending_event(
        self,
        connection: sqlite3.Connection,
        event: HandoverEvent,
    ) -> None:
        connection.execute(
            """
            INSERT INTO handover_events (
                event_id, event_type, created_at, tenant_id,
                operator_object_id, operator_upn, operator_display_name,
                employee_object_id, employee_display_name, employee_upn,
                department, company, job_title, related_supply_event_id,
                comments, generated_pdf_path, document_sha256, document_status,
                return_without_supply, user_signature_kind, it_signature_kind
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event.event_id,
                event.event_type,
                event.created_at,
                event.tenant_id,
                event.operator_object_id,
                event.operator_upn,
                event.operator_display_name,
                event.employee_object_id,
                event.employee_display_name,
                event.employee_upn,
                event.department,
                event.company,
                event.job_title,
                event.related_supply_event_id,
                event.comments,
                None,
                None,
                DOCUMENT_PENDING,
                1 if event.return_without_supply else 0,
                event.user_signature_kind,
                event.it_signature_kind,
            ),
        )
        for item in event.items:
            self._insert_item(connection, item)

    def finalize_document(
        self,
        connection: sqlite3.Connection,
        event_id: str,
        *,
        pdf_path: Path,
        sha256: str,
    ) -> None:
        connection.execute(
            """
            UPDATE handover_events
            SET generated_pdf_path = ?, document_sha256 = ?, document_status = ?
            WHERE event_id = ?
            """,
            (str(pdf_path), sha256, DOCUMENT_GENERATED, event_id),
        )

    def get_event(self, event_id: str) -> HandoverEvent | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM handover_events WHERE event_id = ?",
                (event_id,),
            ).fetchone()
            if row is None:
                return None
            items = connection.execute(
                "SELECT * FROM handover_items WHERE event_id = ? ORDER BY display_name",
                (event_id,),
            ).fetchall()
            return _event_from_rows(row, items)

    def list_events(self) -> tuple[HandoverEvent, ...]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM handover_events ORDER BY created_at DESC, event_id DESC"
            ).fetchall()
            return tuple(self._hydrate(connection, row) for row in rows)

    def search_history(self, query: str) -> tuple[HandoverEvent, ...]:
        needle = query.strip()
        if not needle:
            return self.list_events()
        pattern = f"%{needle}%"
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT DISTINCT e.*
                FROM handover_events e
                LEFT JOIN handover_items i ON i.event_id = e.event_id
                WHERE e.employee_display_name LIKE ? COLLATE NOCASE
                   OR IFNULL(e.employee_upn, '') LIKE ? COLLATE NOCASE
                   OR IFNULL(i.serial, '') LIKE ? COLLATE NOCASE
                   OR IFNULL(i.asset_identifier, '') LIKE ? COLLATE NOCASE
                   OR IFNULL(i.display_name, '') LIKE ? COLLATE NOCASE
                   OR e.created_at LIKE ?
                   OR e.event_id LIKE ? COLLATE NOCASE
                ORDER BY e.created_at DESC, e.event_id DESC
                """,
                (pattern, pattern, pattern, pattern, pattern, pattern, pattern),
            ).fetchall()
            return tuple(self._hydrate(connection, row) for row in rows)

    def returned_quantity_for(self, supply_item_id: str) -> int:
        with self.connect() as connection:
            return self.returned_quantity_for_connection(connection, supply_item_id)

    def returned_quantity_for_connection(
        self,
        connection: sqlite3.Connection,
        supply_item_id: str,
    ) -> int:
        row = connection.execute(
            """
            SELECT COALESCE(SUM(quantity), 0) AS returned
            FROM handover_items
            WHERE source_supply_item_id = ?
            """,
            (supply_item_id,),
        ).fetchone()
        return int(row["returned"] if row is not None else 0)

    def supply_item(self, item_id: str) -> HandoverItem | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM handover_items WHERE item_id = ?",
                (item_id,),
            ).fetchone()
            return _item_from_row(row) if row is not None else None

    def _hydrate(
        self,
        connection: sqlite3.Connection,
        row: sqlite3.Row,
    ) -> HandoverEvent:
        items = connection.execute(
            "SELECT * FROM handover_items WHERE event_id = ? ORDER BY display_name",
            (row["event_id"],),
        ).fetchall()
        return _event_from_rows(row, items)

    def _insert_item(
        self,
        connection: sqlite3.Connection,
        item: HandoverItem,
    ) -> None:
        connection.execute(
            """
            INSERT INTO handover_items (
                item_id, event_id, item_kind, asset_identifier, serial,
                display_name, manufacturer, model, os_name, ownership,
                assigned_upn, entra_device_id, intune_device_id, quantity,
                condition_note, metadata_json, source_supply_item_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item.item_id,
                item.event_id,
                item.item_kind,
                item.asset_identifier,
                item.serial,
                item.display_name,
                item.manufacturer,
                item.model,
                item.os_name,
                item.ownership,
                item.assigned_upn,
                item.entra_device_id,
                item.intune_device_id,
                item.quantity,
                item.condition_note,
                json.dumps(dict(item.metadata), sort_keys=True),
                item.source_supply_item_id,
            ),
        )

    def _bootstrap(self) -> None:
        with self.connect() as connection:
            connection.executescript(_CREATE_V1)
            current = connection.execute(
                "SELECT MAX(version) AS version FROM schema_migrations"
            ).fetchone()
            version = int(current["version"] or 0) if current is not None else 0
            if version < SCHEMA_VERSION:
                connection.execute(
                    "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                    (SCHEMA_VERSION, utc_now_iso()),
                )
            connection.commit()


def _event_from_rows(row: sqlite3.Row, item_rows: Iterable[sqlite3.Row]) -> HandoverEvent:
    return HandoverEvent(
        event_id=row["event_id"],
        event_type=row["event_type"],
        created_at=row["created_at"],
        tenant_id=row["tenant_id"],
        operator_object_id=row["operator_object_id"],
        operator_upn=row["operator_upn"],
        operator_display_name=row["operator_display_name"],
        employee_object_id=row["employee_object_id"],
        employee_display_name=row["employee_display_name"],
        employee_upn=row["employee_upn"],
        department=row["department"],
        company=row["company"],
        job_title=row["job_title"],
        related_supply_event_id=row["related_supply_event_id"],
        comments=row["comments"] or "",
        generated_pdf_path=row["generated_pdf_path"],
        document_sha256=row["document_sha256"],
        document_status=row["document_status"],
        return_without_supply=bool(row["return_without_supply"]),
        user_signature_kind=row["user_signature_kind"],
        it_signature_kind=row["it_signature_kind"],
        items=tuple(_item_from_row(item) for item in item_rows),
    )


def _item_from_row(row: sqlite3.Row) -> HandoverItem:
    raw = row["metadata_json"]
    metadata: dict[str, object] = {}
    if raw:
        loaded = json.loads(raw)
        if isinstance(loaded, dict):
            metadata = loaded
    return HandoverItem(
        item_id=row["item_id"],
        event_id=row["event_id"],
        item_kind=row["item_kind"],
        asset_identifier=row["asset_identifier"],
        serial=row["serial"],
        display_name=row["display_name"],
        manufacturer=row["manufacturer"],
        model=row["model"],
        os_name=row["os_name"],
        ownership=row["ownership"],
        assigned_upn=row["assigned_upn"],
        entra_device_id=row["entra_device_id"],
        intune_device_id=row["intune_device_id"],
        quantity=int(row["quantity"]),
        condition_note=row["condition_note"],
        metadata=metadata,
        source_supply_item_id=row["source_supply_item_id"],
    )
