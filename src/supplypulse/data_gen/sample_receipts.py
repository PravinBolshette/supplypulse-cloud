"""Restore only confirmed receipts from the original synthetic portfolio."""
import csv
import hashlib
import io
import json
from pathlib import Path

SNAPSHOT = "e996976c86a5d5174c1b96758df570f8b0095bc5e460d1c6c0d52bc45615854b"
RECEIPTS = Path(__file__).resolve().parents[3] / "sql/fixtures/jury_receipts.csv"
CHECKSUM = "bca6f0f1f69d250962363a50ec7e3e72cef140df9398d9a472e40835726241f8"


def restore_receipts(cur):
    """Idempotent on existing or newly restored samples. Never match on supplier IDs alone."""
    cur.execute("""SELECT 1 FROM dwh.erp_ingestion_registry WHERE entity_type='demo_snapshot'
        AND source_system='synthetic_demo_restore' AND batch_id='2026-10-31'
        AND status='SUCCESS' AND file_checksum=%s LIMIT 1""", (SNAPSHOT,))
    if not cur.fetchone():
        return 0
    data = RECEIPTS.read_text(encoding="utf-8")
    if hashlib.sha256(data.encode()).hexdigest() != CHECKSUM:
        raise ValueError("Synthetic supplier receipt archive checksum mismatch")
    records = list(csv.DictReader(io.StringIO(data)))
    cur.execute("""INSERT INTO dwh.sample_supplier_receipts
        SELECT h.* FROM json_populate_recordset(NULL::dwh.sample_supplier_receipts, %s::json) h
        WHERE EXISTS (SELECT 1 FROM dwh.dim_supplier d WHERE d.supplier_id=h.supplier_id)
        ON CONFLICT (shipment_id) DO NOTHING""", (json.dumps(records),))
    return cur.rowcount
