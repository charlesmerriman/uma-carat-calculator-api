"""
Upload the paid banners' pictures listed in scripts/data/paid_banners.csv to the
Space, as paid_banners/<game id>.webp (notes/paid-pictures-plan.md). The sibling of
upload_event_art.py, whose fetch, conversion and upload this uses.

    python scripts/upload_paid_banners.py              # report only: what would be sent
    python scripts/upload_paid_banners.py --to DIR     # fetch and convert into a local folder
    python scripts/upload_paid_banners.py --upload     # fetch, convert, send

A name already in the Space is never replaced. `--upload` WRITES TO THE PRODUCTION
BUCKET, so it runs by hand, on the owner's go; nothing runs it on a deploy. The rows
that point at the pictures (`PaidGameBanner`) are entered afterwards.
"""

import argparse
import csv
from pathlib import Path

from upload_event_art import fetch, to_webp, upload

LIST = Path(__file__).parent / "data" / "paid_banners.csv"


def main():
    parser = argparse.ArgumentParser(description="Upload the pictures in scripts/data/paid_banners.csv.")
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--upload", action="store_true", help="send to the Space (default: report only)")
    target.add_argument("--to", type=Path, metavar="DIR", help="write the converted pictures here instead")
    args = parser.parse_args()
    with LIST.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    print(f"{len(rows)} pictures in the list")
    if args.upload:
        upload(rows)
    elif args.to:
        for row in rows:
            path = args.to / row["name"]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(to_webp(fetch(row["drive_file_id"])))
        print(f"written to {args.to}")
    else:
        print("Report only. --to DIR rehearses it; --upload fetches and sends (writes to the production bucket).")


if __name__ == "__main__":
    main()
