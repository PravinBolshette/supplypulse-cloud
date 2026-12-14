-- Closed, historical deliveries for the seven suppliers in the October teaching sample.
-- They cover other products too. Never add them to inventory or the open order book.
CREATE TABLE IF NOT EXISTS dwh.sample_supplier_receipts (
    shipment_id text PRIMARY KEY,
    order_id text NOT NULL UNIQUE,
    supplier_id text NOT NULL REFERENCES dwh.dim_supplier(supplier_id) ON DELETE CASCADE,
    component_id text NOT NULL,
    warehouse_id text NOT NULL,
    po_date date NOT NULL,
    promised_arrival date NOT NULL,
    actual_arrival date NOT NULL CHECK (actual_arrival BETWEEN po_date AND DATE '2026-10-31'),
    delay_days double precision NOT NULL CHECK (delay_days = actual_arrival - promised_arrival),
    qty_ordered int NOT NULL CHECK (qty_ordered > 0),
    qty_received int NOT NULL CHECK (qty_received >= 0),
    mode text, origin_port text, route_chokepoints text
);

-- Prefer an operational shipment if a later import supplies the same observation.
CREATE OR REPLACE VIEW dwh.supplemental_receipts AS
SELECT h.* FROM dwh.sample_supplier_receipts h
WHERE NOT EXISTS (SELECT 1 FROM dwh.fact_shipments s WHERE s.shipment_id=h.shipment_id)
  AND NOT EXISTS (SELECT 1 FROM dwh.fact_orders o WHERE o.order_id=h.order_id);
