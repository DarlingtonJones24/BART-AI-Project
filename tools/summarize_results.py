"""Summarise BART test captures.

Reads test_results/results_log.csv (written by src/BART_Software.py) and prints:
  * per field: how often the value was read correctly and how often the
    readings agreed (consensus);
  * per capture: approved or not, and why not;
  * every wrong reading, so you can open its crop in test_results/captures.

Usage (from the LabelIntegration folder):
    .\\run.cmd tools\\summarize_results.py
    .\\run.cmd tools\\summarize_results.py --since 2026-11-13_09-00-00
    .\\run.cmd tools\\summarize_results.py --label 45573

It also writes test_results/summary.md, which you can paste into your report.
"""
import argparse
import csv
from collections import OrderedDict, defaultdict
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
LOG = PROJECT_DIR / "test_results" / "results_log.csv"
SUMMARY = PROJECT_DIR / "test_results" / "summary.md"


def yes(value):
    return str(value).strip().lower() == "true"


def pct(part, total):
    return f"{(100.0 * part / total):.1f}%" if total else "-"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--since", help="only runs with run_id >= this (YYYY-MM-DD_HH-MM-SS)")
    parser.add_argument("--label", help="only this label number, e.g. 45573")
    args = parser.parse_args()

    if not LOG.exists():
        print(f"No log found at {LOG}. Run src\\BART_Software.py first.")
        return

    with open(LOG, newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle, delimiter=";"))
    if args.since:
        rows = [r for r in rows if r["run_id"] >= args.since]
    if args.label:
        rows = [r for r in rows if r["label"] == args.label]
    if not rows:
        print("No matching captures in the log.")
        return

    # Group rows per capture.
    captures = OrderedDict()
    for row in rows:
        captures.setdefault((row["run_id"], row["photo"]), []).append(row)

    field_total = defaultdict(int)
    field_correct = defaultdict(int)
    field_consensus = defaultdict(int)
    wrong = []
    approved = 0
    reasons = defaultdict(int)

    for (run_id, photo), fields in captures.items():
        first = fields[0]
        if yes(first["approved"]):
            approved += 1
        else:
            failed_fields = [f["field"] for f in fields if not yes(f["match"])]
            if failed_fields:
                reasons["value not read correctly: " + ", ".join(failed_fields)] += 1
            if not yes(first["position_ok"]):
                reasons["label position check failed"] += 1
            if not yes(first["rotation_ok"]):
                reasons["label rotation check failed"] += 1
            if all(yes(f["match"]) for f in fields) and not all(yes(f["consensus"]) for f in fields):
                reasons["values correct but readings did not agree"] += 1
            if first["status"] not in ("VERIFICATION_FAILED", "VERIFIED"):
                reasons[f"status {first['status']}"] += 1
        for f in fields:
            name = f["field"]
            field_total[name] += 1
            field_correct[name] += yes(f["match"])
            field_consensus[name] += yes(f["consensus"])
            if not yes(f["match"]):
                wrong.append((run_id, photo, name, f["expected"], f["read"]))

    n = len(captures)
    lines = []
    lines.append(f"# BART test results ({n} captures)")
    lines.append("")
    lines.append(f"Approved: **{approved} of {n}** ({pct(approved, n)})")
    lines.append("")
    lines.append("| Field | Read correctly | Readings agreed |")
    lines.append("|---|---|---|")
    for name in field_total:
        t = field_total[name]
        lines.append(f"| {name} | {field_correct[name]}/{t} ({pct(field_correct[name], t)}) "
                     f"| {field_consensus[name]}/{t} ({pct(field_consensus[name], t)}) |")
    if reasons:
        lines.append("")
        lines.append("Why captures were not approved:")
        lines.append("")
        for reason, count in sorted(reasons.items(), key=lambda x: -x[1]):
            lines.append(f"- {reason}: {count}x")
    if wrong:
        lines.append("")
        lines.append("Wrong readings (open the crop in test_results/captures/<run>_foto<n>):")
        lines.append("")
        lines.append("| Run | Field | Expected | Read |")
        lines.append("|---|---|---|---|")
        for run_id, photo, name, expected, read in wrong:
            lines.append(f"| {run_id}_foto{photo} | {name} | {expected} | {read} |")

    text = "\n".join(lines)
    print(text)
    SUMMARY.write_text(text + "\n", encoding="utf-8")
    print(f"\nSaved: {SUMMARY}")


if __name__ == "__main__":
    main()
