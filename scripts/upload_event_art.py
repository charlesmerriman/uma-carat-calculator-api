"""
Upload the event pictures listed in scripts/data/event_art.csv to the Space
(notes/carat-data-sheet-plan.md, PR 9). The sibling of upload_borderless_cards.py.

    python scripts/upload_event_art.py            # report only: what would be sent
    python scripts/upload_event_art.py --upload   # fetch from the Drive, convert, send

Each file is fetched from a teammate's Drive by its file id (the folders are shared
by link, so no sign-in), converted to WebP at its own size, and put in the Space
public-read under the name the list gives. A name already in the Space is never
replaced. It WRITES TO THE PRODUCTION BUCKET, so it runs by hand, at release, on
the owner's go; nothing runs it on a deploy. `manage.py link_event_art` then
gives each row with no picture the file named for it.
"""

import argparse
import csv
import io
import os
from pathlib import Path

import requests
from PIL import Image

from space_files import CACHE_CONTROL

LIST = Path(__file__).parent / "data" / "event_art.csv"
DRIVE = "https://drive.google.com/uc"
WEBP_QUALITY = 88
TIMEOUT = 60


def read_list():
    with LIST.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def fetch(drive_file_id):
    """The PNG bytes of one Drive file. Refuses anything that is not a PNG
    (a sign-in page, a quota page), so nothing but a picture is ever sent."""
    response = requests.get(DRIVE, params={"export": "download", "id": drive_file_id}, timeout=TIMEOUT)
    response.raise_for_status()
    if not response.content.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError(f"Drive file {drive_file_id} did not come back as a PNG")
    return response.content


def to_webp(png_bytes):
    """The picture at its own size, transparency kept, as WebP bytes."""
    with Image.open(io.BytesIO(png_bytes)) as image:
        out = io.BytesIO()
        image.convert("RGBA").save(out, "WEBP", quality=WEBP_QUALITY, method=6)
        return out.getvalue()


def upload(rows):
    # Imported here so the report-only run works without boto3 or credentials.
    import boto3  # pylint: disable=import-outside-toplevel
    from dotenv import load_dotenv  # pylint: disable=import-outside-toplevel

    load_dotenv(Path(__file__).parent.parent / ".env")
    bucket = os.environ["DO_SPACES_BUCKET_NAME"]
    s3 = boto3.client(
        "s3",
        endpoint_url=os.environ["DO_SPACES_ENDPOINT_URL"],
        aws_access_key_id=os.environ["DO_SPACES_ACCESS_KEY"],
        aws_secret_access_key=os.environ["DO_SPACES_SECRET_KEY"],
    )
    existing = set()
    for prefix in sorted({row["name"].split("/")[0] + "/" for row in rows}):
        for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
            existing.update(obj["Key"] for obj in page.get("Contents", []))
    sent, kept, failed = 0, 0, []
    for row in rows:
        if row["name"] in existing:
            kept += 1
            continue
        try:
            body = to_webp(fetch(row["drive_file_id"]))
        except (requests.RequestException, ValueError, OSError) as error:
            failed.append(f"{row['name']}: {error}")
            continue
        s3.put_object(
            Bucket=bucket, Key=row["name"], Body=body,
            ACL="public-read", CacheControl=CACHE_CONTROL, ContentType="image/webp",
        )
        sent += 1
    print(f"space: {sent} uploaded, {kept} already present, {len(failed)} failed")
    for line in failed:
        print(f"  ! {line}")


def main():
    parser = argparse.ArgumentParser(description="Upload the event pictures in scripts/data/event_art.csv.")
    parser.add_argument("--upload", action="store_true", help="send to the Space (default: report only)")
    args = parser.parse_args()
    rows = read_list()
    folders = {}
    for row in rows:
        folders[row["name"].split("/")[0]] = folders.get(row["name"].split("/")[0], 0) + 1
    print(f"{len(rows)} files in the list: " + ", ".join(f"{count} in {folder}/" for folder, count in sorted(folders.items())))
    if args.upload:
        upload(rows)
    else:
        print("Report only. Run with --upload to fetch and send (writes to the production bucket).")


if __name__ == "__main__":
    main()
