"""CLI scorer for the collector/backfill (option B).

Examples:
  python model/score.py --reading '{"voltage":220,"current":0.5,"power":110,"energy":1.2,"frequency":50,"pf":0.9}'
  python model/score.py --file readings.jsonl            # one JSON object per line
  python model/score.py --csv data.csv --out scored.csv   # batch backfill
"""
from __future__ import annotations

import argparse
import json
import sys

import pandas as pd

from inference import AnomalyModel, DEFAULT_ARTIFACT, FIELD_MAP


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--artifact", default=DEFAULT_ARTIFACT)
    ap.add_argument("--reading", help="JSON string of one reading (collector field names)")
    ap.add_argument("--file", help="JSONL file of readings")
    ap.add_argument("--csv", help="CSV file to score (batch backfill)")
    ap.add_argument("--out", help="Output CSV path (with --csv)")
    args = ap.parse_args()

    model = AnomalyModel(args.artifact)

    if args.reading:
        reading = json.loads(args.reading)
        print(json.dumps(model.score_reading(reading), ensure_ascii=False))
        return

    if args.file:
        fh = sys.stdin if args.file == '-' else open(args.file)
        with fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                print(json.dumps(model.score_reading(json.loads(line)), ensure_ascii=False))
        return

    if args.csv:
        df = pd.read_csv(args.csv)
        results = []
        for _, row in df.iterrows():
            results.append(model.score_reading(row.to_dict()))
        res_df = pd.DataFrame(results)
        out = pd.concat([df.reset_index(drop=True), res_df.reset_index(drop=True)], axis=1)
        out_path = args.out or args.csv.replace(".csv", ".scored.csv")
        out.to_csv(out_path, index=False)
        print(f"wrote {out_path} rows={len(out)} anomalies={int(out['is_anomaly'].fillna(False).sum())}")
        return

    ap.error("provide --reading, --file, or --csv")


if __name__ == "__main__":
    main()
