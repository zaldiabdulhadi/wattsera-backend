#!/usr/bin/env python3
"""Backfill anomaly_json for existing rows (idempotent, fail-soft).

Scores rows where anomaly_json IS NULL and writes the model result.
Safe to rerun; safe to run while the collector is ingesting (only fills NULLs).
Usage:
  DB_PATH=./data.db python3 backfill_anomalies.py
"""
import json
import os
import sqlite3
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("DB_PATH", os.path.join(BASE_DIR, "data.db"))
BATCH_COMMIT = 2000


def main():
    if not os.path.exists(DB_PATH):
        print(f"[backfill] db not found: {DB_PATH}", flush=True)
        return 1
    try:
        from model.inference import AnomalyModel, DEFAULT_ARTIFACT
    except Exception as e:
        print(f"[backfill] model not available, skip: {e}", flush=True)
        return 0

    try:
        model = AnomalyModel(DEFAULT_ARTIFACT)
    except Exception as e:
        print(f"[backfill] failed to load model, skip: {e}", flush=True)
        return 0

    con = sqlite3.connect(DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout=30000")
    try:
        cols = {r[1] for r in con.execute("PRAGMA table_info(pzem)").fetchall()}
    except Exception:
        print("[backfill] table not ready yet, skip", flush=True)
        con.close()
        return 0
    if not cols:
        print("[backfill] table not ready yet, skip", flush=True)
        con.close()
        return 0
    if "anomaly_json" not in cols:
        con.execute("ALTER TABLE pzem ADD COLUMN anomaly_json TEXT")
        con.commit()
        print("[backfill] added anomaly_json column", flush=True)

    rows = con.execute(
        "SELECT id, voltage, current, power, energy, frequency, pf FROM pzem WHERE anomaly_json IS NULL ORDER BY id ASC"
    ).fetchall()
    total = len(rows)
    if total == 0:
        print("[backfill] nothing to backfill", flush=True)
        con.close()
        return 0

    print(f"[backfill] scoring {total} rows...", flush=True)
    n = n_anom = n_err = 0
    for row in rows:
        reading = {k: row[k] for k in ("voltage", "current", "power", "energy", "frequency", "pf")}
        if any(reading[k] is None for k in reading):
            n_err += 1
            continue
        try:
            res = model.score_reading(reading)
        except Exception:
            n_err += 1
            continue
        if not isinstance(res, dict) or res.get("is_anomaly") is None:
            n_err += 1
            continue
        con.execute(
            "UPDATE pzem SET anomaly_json=? WHERE id=?",
            (json.dumps(res, ensure_ascii=False), row["id"]),
        )
        n += 1
        if res.get("is_anomaly"):
            n_anom += 1
        if n % BATCH_COMMIT == 0:
            con.commit()
            print(f"[backfill] progress {n}/{total}", flush=True)

    con.commit()
    con.close()
    print(f"[backfill] done scored={n} anomalies={n_anom} errors={n_err} total={total}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
