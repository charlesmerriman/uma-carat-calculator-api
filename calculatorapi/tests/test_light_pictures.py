"""The light copies of the event pictures (light_pictures.py), and the browser
cache on the pictures already in storage (`set_picture_cache`)."""

import io
from io import StringIO
from unittest import mock

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import CommandError, call_command
from PIL import Image

from calculatorapi.light_pictures import FOLDERS, MODELS, light_copy, light_name
from calculatorapi.models import AnniversaryEvent, ChampionsMeeting, LeagueOfHeroes, Scenario
from calculatorapi.models.light_picture import LightPicture
from calculatorapi.tests.test_layered_art import ScratchStorage
from calculatorapi.views.anniversary_event import AnniversaryEventSerializer
from calculatorapi.views.champions_meeting import ChampionsMeetingSerializer
from calculatorapi.views.league_of_heroes import LeagueOfHeroesSerializer
from calculatorapi.views.scenario import ScenarioSerializer

CUP = "champions_meetings/cm-19.png"
LIGHT, SMALL = light_name(CUP), light_name(CUP, 480)


def picture_bytes(size=(1600, 900), mode="RGB", kind="PNG"):
    buffer = io.BytesIO()
    Image.new(mode, size, (200, 30, 30, 128)[:len(mode)]).save(buffer, kind)
    return buffer.getvalue()


class LightPictureTests(ScratchStorage):

    def _store(self, *names):
        for name in names:
            default_storage.save(name, ContentFile(picture_bytes()))

    def _cup(self, **fields):
        return ChampionsMeeting.objects.create(**{"name": "Aries Cup", "cm_number": 19, "image": CUP, **fields})

    def _run(self, command, *flags):
        out = StringIO()
        call_command(command, *flags, stdout=out)
        return out.getvalue()

    def test_every_model_with_copies_has_its_folder_here(self):
        models = LightPicture.__subclasses__()
        self.assertEqual({model.__name__ for model in models}, set(MODELS))
        self.assertEqual({model._meta.get_field("image").upload_to.strip("/") for model in models}, set(FOLDERS))

    def test_a_copy_is_webp_at_its_width_and_never_enlarged(self):
        for size, mode, width, wanted in (
                ((1600, 900), "RGB", 1280, (1280, 720)), ((1024, 1024), "RGBA", 480, (480, 480)),
                ((400, 300), "RGB", 480, (400, 300))):
            with self.subTest(size=size, width=width):
                copy = Image.open(io.BytesIO(light_copy(picture_bytes(size, mode), width)))
                self.assertEqual((copy.format, copy.size, copy.mode), ("WEBP", wanted, mode))

    def test_two_pictures_of_one_name_never_share_a_copy(self):
        self.assertNotEqual(light_name("scenarios/a.png"), light_name("scenarios/a.jpg"))
        self.assertEqual(light_name("scenarios/a.JFIF"), "light_pictures/1280/scenarios/a.JFIF.webp")
        self.assertEqual(light_name("umas/a.png"), "")
        self.assertEqual(light_name(""), "")

    def test_the_picture_itself_is_sent_until_there_is_a_copy_of_it(self):
        rows = (
            (self._cup(), ChampionsMeetingSerializer),
            (LeagueOfHeroes.objects.create(name="LoH", image="league_of_heroes/a.png"), LeagueOfHeroesSerializer),
            (AnniversaryEvent.objects.create(name="Anni", image="anniversary_events/a.jpg"),
             AnniversaryEventSerializer),
            (Scenario.objects.create(name="Grand Live", image="scenarios/a.png"), ScenarioSerializer),
        )
        for row, serializer in rows:
            with self.subTest(model=type(row).__name__):
                url = default_storage.url
                sent = serializer(row).data
                self.assertEqual((sent["image"], sent["image_small"]), (url(row.image.name), None))
                row.light_image = light_name(row.image.name)
                sent = serializer(row).data
                self.assertEqual(sent["image"], url(light_name(row.image.name)))
                self.assertEqual(sent["image_small"], url(light_name(row.image.name, 480)))
                row.image = f"{row.image.name.split('/')[0]}/another.png"
                sent = serializer(row).data
                self.assertEqual(
                    (sent["image"], sent["image_small"]), (url(row.image.name), None), "an editor swapped it")
                row.image = None
                sent = serializer(row).data
                self.assertEqual((sent["image"], sent["image_small"]), (None, None))

    def test_an_upload_gets_its_copies(self):
        cup = self._cup(image=SimpleUploadedFile("cm-19.png", picture_bytes(), "image/png"))
        cup.refresh_from_db()
        self.assertEqual((cup.image.name, cup.light_image), (CUP, LIGHT))
        self.assertTrue(default_storage.exists(LIGHT) and default_storage.exists(SMALL))

    def test_a_copy_that_fails_never_fails_the_upload(self):
        with mock.patch("calculatorapi.light_pictures.light_copy", side_effect=OSError("broken")), self.assertLogs(
                "calculatorapi.light_pictures", "ERROR"):
            cup = self._cup(image=SimpleUploadedFile("cm-19.png", picture_bytes(), "image/png"))
        cup.refresh_from_db()
        self.assertEqual((cup.image.name, cup.light_image), (CUP, ""))

    def test_a_picture_picked_from_the_library_brings_its_copies(self):
        cup = self._cup()
        cup.use_copy_in_storage()
        self.assertEqual(cup.light_image, "", "none made yet")
        self._store(LIGHT)
        cup.use_copy_in_storage()
        self.assertEqual(cup.light_image, LIGHT)
        with mock.patch.object(type(default_storage), "exists", side_effect=OSError("offline"), create=True):
            cup.use_copy_in_storage()
        self.assertEqual(cup.light_image, "")

    def test_the_command_adds_what_is_missing_and_links_it(self):
        self._store(CUP, "scenarios/a.png")
        default_storage.save(SMALL, ContentFile(b"already here"))
        cup = self._cup()

        out = self._run("make_light_pictures", "--dry-run")
        self.assertIn("Would make 3 copies of 2 pictures.", out)
        self.assertIn(f"-> {LIGHT}", out)
        self.assertFalse(default_storage.exists(LIGHT))

        self.assertIn("Made 3.", self._run("make_light_pictures"))
        with default_storage.open(SMALL) as handle:
            self.assertEqual(handle.read(), b"already here", "a copy already there is never written over")
        with default_storage.open(CUP) as handle:
            self.assertEqual(handle.read(), picture_bytes(), "the picture is never touched")
        cup.refresh_from_db()
        self.assertEqual(cup.light_image, LIGHT)
        self.assertIn("Making 0 copies", self._run("make_light_pictures"))

    def test_one_bad_picture_does_not_stop_the_rest(self):
        default_storage.save(CUP, ContentFile(b"not a picture"))
        self._store("scenarios/a.png")
        out = self._run("make_light_pictures")
        self.assertIn("Made 2.", out)
        self.assertIn(f"failed, {CUP}", out)

    def test_the_deploys_link_waits_for_both_copies(self):
        self._store(LIGHT)
        cup = self._cup()
        for ready in (False, True):
            if ready:
                self._store(SMALL)
                self._run("link_event_art", "--dry-run")
                cup.refresh_from_db()
                self.assertEqual(cup.light_image, "")
            out = self._run("link_event_art")
            cup.refresh_from_db()
            self.assertEqual(bool(cup.light_image), ready, out)

    def test_a_storage_that_cannot_be_listed_never_stops_the_deploy(self):
        with mock.patch("calculatorapi.light_pictures.files_in", side_effect=OSError("offline")):
            self.assertIn("Light copies not linked", self._run("link_event_art"))


class SetPictureCacheTests(ScratchStorage):
    """Storage is a stand-in: this is the one command that writes to a file
    already there, so what it sends is what matters."""

    PUBLIC = {"Grants": [{"Grantee": {"URI": "http://acs.amazonaws.com/groups/global/AllUsers"}, "Permission": "READ"}]}

    def _run(self, heads, *flags, public=True, etag=None):
        client = mock.Mock()
        client.get_paginator.return_value.paginate.side_effect = lambda **wanted: [
            {"Contents": [{"Key": key} for key in heads if key.startswith(wanted["Prefix"])]}]
        client.head_object.side_effect = lambda **wanted: {"ETag": '"one"', **heads[wanted["Key"]]}
        client.get_object_acl.return_value = self.PUBLIC if public else {"Grants": []}
        client.copy_object.return_value = {"CopyObjectResult": {"ETag": etag or '"one"'}}
        storage = mock.Mock(bucket_name="bucket")
        storage.connection.meta.client = client
        storage.url.side_effect = lambda key: f"https://cdn/{key}"
        options = {"object_parameters": {"CacheControl": "public, max-age=604800"}}
        out = StringIO()
        with (
            mock.patch("calculatorapi.management.commands.set_picture_cache.default_storage", storage),
            self.settings(STORAGES={"default": {"OPTIONS": options}}),
        ):
            call_command("set_picture_cache", *flags, stdout=out)
        return client.copy_object.call_args_list, out.getvalue()

    def test_a_copy_onto_itself_keeps_everything_but_the_header(self):
        # The type is the file's own: some .png names hold a WebP.
        calls, _out = self._run({"umas/a.png": {"ContentType": "image/webp", "Metadata": {"made": "by hand"}}})
        self.assertEqual([call.kwargs for call in calls], [{
            "Bucket": "bucket", "Key": "umas/a.png", "CopySource": {"Bucket": "bucket", "Key": "umas/a.png"},
            "CopySourceIfMatch": '"one"', "MetadataDirective": "REPLACE", "ACL": "public-read",
            "CacheControl": "public, max-age=604800", "ContentType": "image/webp", "Metadata": {"made": "by hand"},
        }])

    def test_what_it_leaves_alone(self):
        png = {"ContentType": "image/png"}
        for heads, flags, public in (
                ({"umas/a.png": {**png, "CacheControl": "no-store"}}, (), True),
                ({"umas/a.png": {"ContentType": "application/json"}}, (), True),
                ({"umas/notes.json": png, "backups/a.png": png}, (), True),
                ({"umas/a.png": png}, (), False),
                ({"umas/a.png": png}, ("--dry-run",), True),
                ({"umas/a.png": png}, ("--prefix", "scenarios"), True)):
            with self.subTest(heads=heads, flags=flags, public=public):
                self.assertEqual(self._run(heads, *flags, public=public)[0], [])

    def test_the_limit_and_the_folder(self):
        png = {"ContentType": "image/png"}
        heads = {"umas/a.png": png, "umas/b.png": png, "scenarios/a.png": png}
        self.assertEqual(len(self._run(heads, "--prefix", "umas", "--limit", "1")[0]), 1)
        with self.assertRaises(CommandError):
            self._run(heads, "--prefix", "backups")

    def test_a_changed_file_is_said_out_loud(self):
        with self.assertRaisesMessage(CommandError, "fingerprint changed"):
            self._run({"umas/a.png": {"ContentType": "image/png"}}, etag='"two"')
