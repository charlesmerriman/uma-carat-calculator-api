"""
Lets browsers keep the pictures already in storage for a week. A picture
uploaded since 2026-12-30 is stored that way (`object_parameters` in
settings.STORAGES); one from before has no setting of its own, and the CDN then
says an hour, so a visitor who comes back asks about every picture again.

ONLY THE HEADER CHANGES. Storage has no way to edit one in place: the picture is
copied onto itself, by the storage server, with the same bytes, type and
public read. The copy is refused if the file changed since it was read, and its
fingerprint (the ETag) is checked after. A picture with a setting already is
skipped, so a run cut short can be started again.

Only files in a folder a picture field uploads to, and only pictures: anything
else in the bucket is left alone.

The default storage is the PRODUCTION bucket even on a developer's machine, and
that is where to run it: it is slow, and it needs no database.

FIRST, ONE FILE, to see that the CDN passes the header on (it never had one to
pass, so nobody has seen it do so):

    python manage.py set_picture_cache --prefix event_kinds --limit 1
    curl -sI "<the address it prints>?now" | grep -i cache-control

(`?now` because the CDN may hold its old answer for the plain address an hour.)

    python manage.py set_picture_cache --dry-run
    python manage.py set_picture_cache
"""

from concurrent.futures import ThreadPoolExecutor  # pylint: disable=no-name-in-module
from functools import partial

from django.conf import settings
from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand, CommandError

from calculatorapi.image_library import IMAGE_EXTENSIONS, image_prefixes, normalize_prefix

# What a copy would drop if it were not passed on again.
KEPT = ("ContentType", "ContentDisposition", "ContentEncoding", "ContentLanguage", "Metadata")
EVERYONE = "http://acs.amazonaws.com/groups/global/AllUsers"
AT_ONCE = 8


def is_public(client, bucket, key):
    grants = client.get_object_acl(Bucket=bucket, Key=key)["Grants"]
    return any(
        grant["Grantee"].get("URI") == EVERYONE and grant["Permission"] in ("READ", "FULL_CONTROL")
        for grant in grants
    )


def wanted_prefixes(only):
    prefixes = sorted(image_prefixes())
    if not only:
        return prefixes
    if normalize_prefix(only) not in prefixes:
        raise CommandError(f"Not a picture folder. One of: {', '.join(prefixes)}")
    return [normalize_prefix(only)]


def pictures_in(client, bucket, prefixes):
    pages = client.get_paginator("list_objects_v2")
    return [
        item["Key"] for prefix in prefixes for page in pages.paginate(Bucket=bucket, Prefix=prefix)
        for item in page.get("Contents", []) if item["Key"].lower().endswith(IMAGE_EXTENSIONS)
    ]


def by_result(keys, answers):
    results = {}
    for key, answer in zip(keys, answers):
        results.setdefault(answer, []).append(key)
    return results


def _or_failed(work, key):
    # One failure at a time: a file that can't be read must not stop the rest.
    try:
        return work(key)
    except Exception as error:  # pylint: disable=broad-except
        return f"failed ({type(error).__name__})"


def set_header(client, bucket, key, header, dry_run):
    """What was done with one file: "set", or why it was not."""
    head = client.head_object(Bucket=bucket, Key=key)
    if head.get("CacheControl"):
        return "already set"
    if not head.get("ContentType", "").startswith("image/"):
        return "not a picture"
    if not is_public(client, bucket, key):
        # Never make a private file public.
        return "not public"
    if dry_run:
        return "set"
    copied = client.copy_object(
        Bucket=bucket, Key=key, CopySource={"Bucket": bucket, "Key": key}, CopySourceIfMatch=head["ETag"],
        MetadataDirective="REPLACE", CacheControl=header, ACL="public-read",
        **{name: head[name] for name in KEPT if head.get(name)},
    )
    if copied["CopyObjectResult"]["ETag"].strip('"') != head["ETag"].strip('"'):
        return "CHANGED"
    return "set"


class Command(BaseCommand):
    help = "Let browsers keep the pictures already in storage for a week. Changes only that header."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Read every file's settings and write nothing.")
        parser.add_argument("--prefix", help="One picture folder, e.g. umas_layered/base.")
        parser.add_argument("--limit", type=int, help="Stop after this many files.")

    def handle(self, *args, **options):
        prefixes = wanted_prefixes(options["prefix"])
        header = settings.STORAGES["default"]["OPTIONS"]["object_parameters"]["CacheControl"]
        client, bucket = default_storage.connection.meta.client, default_storage.bucket_name

        keys = pictures_in(client, bucket, prefixes)[:options["limit"]]
        work = partial(set_header, client, bucket, header=header, dry_run=options["dry_run"])
        with ThreadPoolExecutor(AT_ONCE) as pool:
            results = by_result(keys, pool.map(partial(_or_failed, work), keys))

        self._report("Would set" if options["dry_run"] else "Set", header, results)

    def _report(self, verb, header, results):
        everything = sum(len(keys) for keys in results.values())
        done = results.pop("set", [])
        self.stdout.write(self.style.SUCCESS(f"{verb} {header!r} on {len(done)} of {everything} pictures."))
        for key in done[:3]:
            self.stdout.write(f"    {default_storage.url(key)}")
        for result, left in sorted(results.items()):
            self.stdout.write(f"    {len(left)} left alone, {result}: {', '.join(left[:3])}")
        if "CHANGED" in results:
            raise CommandError("A picture's fingerprint changed. Look at those before running this again.")
