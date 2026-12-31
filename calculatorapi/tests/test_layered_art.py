"""The layered uma art (notes/layered-uma-art-plan.md): the two fields, the
pair rule, WebP on upload, the small copies (small_uma_art.py), the link command
and the routes that send it. And
the Team Trials horseshoe portrait (Uma.trained_icon), linked the same way."""

import io
import json
import re
import tempfile
from io import StringIO
from pathlib import Path
from unittest import mock

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import override_settings
from PIL import Image

from calculatorapi import views as calculator_views
from calculatorapi.management.commands import link_borderless_art
from calculatorapi.models import Uma
from calculatorapi.small_uma_art import small_copy, small_name
from calculatorapi.tests.base import PLAIN_TEST_STORAGES, CalculatorTestCase
from calculatorapi.views.uma import UmaSerializer


def png_bytes(size=(392, 420)):
    buffer = io.BytesIO()
    Image.new("RGBA", size, (200, 30, 30, 128)).save(buffer, "PNG")
    return buffer.getvalue()


class ScratchStorage(CalculatorTestCase):
    """Plain file storage in a scratch folder: the default storage is the
    Spaces bucket, which a test must never read from or write to."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(self.tmp.cleanup)
        for override in (override_settings(STORAGES=PLAIN_TEST_STORAGES), override_settings(MEDIA_ROOT=self.tmp.name)):
            override.enable()
            self.addCleanup(override.disable)


class PortraitLayersTests(ScratchStorage):

    def test_none_without_both_layers(self):
        uma = Uma(name="Special Week", game_id=100101)
        self.assertIsNone(uma.portrait_layers)
        uma.image_layer_base = "umas_layered/base/100101-Special-Week.webp"
        self.assertIsNone(uma.portrait_layers, "half a pair never reaches a page")
        uma.image_layer_base, uma.image_layer_foreground = None, "umas_layered/foreground/100101-Special-Week.webp"
        self.assertIsNone(uma.portrait_layers)

    def test_both_layers_as_urls(self):
        uma = Uma(
            name="Special Week", game_id=100101,
            image_layer_base="umas_layered/base/100101-Special-Week.webp",
            image_layer_foreground="umas_layered/foreground/100101-Special-Week.webp",
        )
        self.assertEqual(uma.portrait_layers, {
            "base": default_storage.url("umas_layered/base/100101-Special-Week.webp"),
            "foreground": default_storage.url("umas_layered/foreground/100101-Special-Week.webp"),
        })


class WebpUploadTests(ScratchStorage):

    def test_an_uploaded_png_is_stored_as_lossless_webp(self):
        uma = Uma.objects.create(name="Special Week", game_id=100101)
        uma.image_layer_foreground = SimpleUploadedFile("100101-Special-Week.png", png_bytes(), "image/png")
        uma.save()

        uma.refresh_from_db()
        self.assertEqual(uma.image_layer_foreground.name, "umas_layered/foreground/100101-Special-Week.webp")
        with uma.image_layer_foreground.open("rb") as handle:
            stored = Image.open(handle)
            stored.load()
        self.assertEqual((stored.format, stored.size, stored.mode), ("WEBP", (392, 420), "RGBA"))
        self.assertEqual(stored.getpixel((5, 5)), (200, 30, 30, 128), "lossless keeps every pixel")

    def test_a_file_already_in_storage_is_left_alone(self):
        default_storage.save("umas_layered/base/100101-Special-Week.png", ContentFile(png_bytes((360, 360))))
        uma = Uma.objects.create(
            name="Special Week", game_id=100101, image_layer_base="umas_layered/base/100101-Special-Week.png",
        )
        uma.refresh_from_db()
        self.assertEqual(uma.image_layer_base.name, "umas_layered/base/100101-Special-Week.png")


class LinkLayersTests(ScratchStorage):
    """`link_borderless_art --kind layers`, which runs on every deploy."""

    def setUp(self):
        super().setUp()
        self.paired = Uma.objects.create(name="Phalaenopsis", game_id=114901)
        self.half = Uma.objects.create(name="Kiseki", game_id=113701)
        self.bare = Uma.objects.create(name="Vivlos", game_id=110801)
        for path in ("umas_layered/base/114901-Phalaenopsis.webp",
                     "umas_layered/foreground/114901-Phalaenopsis.webp",
                     "umas_layered/base/113701-Kiseki.webp"):
            default_storage.save(path, ContentFile(b"webp"))

    def _run(self, *flags):
        out = StringIO()
        call_command("link_borderless_art", "--kind", "layers", *flags, stdout=out)
        return out.getvalue()

    def test_links_both_layers_of_a_full_pair_only(self):
        out = self._run()

        for row in (self.paired, self.half):
            row.refresh_from_db()
        self.assertEqual(self.paired.image_layer_base.name, "umas_layered/base/114901-Phalaenopsis.webp")
        self.assertEqual(self.paired.image_layer_foreground.name, "umas_layered/foreground/114901-Phalaenopsis.webp")
        self.assertFalse(self.half.image_layer_base, "half a pair is never linked")
        self.assertIn("1 id(s) have a base or a foreground but not both: 113701", out)
        self.assertIn("Vivlos (110801)", out)

    def test_leaves_a_hand_pick_alone(self):
        self.paired.image_layer_foreground = "umas_layered/foreground/custom.webp"
        self.paired.save()

        self._run()

        self.paired.refresh_from_db()
        self.assertFalse(self.paired.image_layer_base)
        self.assertEqual(self.paired.image_layer_foreground.name, "umas_layered/foreground/custom.webp")

    def test_dry_run_writes_nothing(self):
        out = self._run("--dry-run")

        self.paired.refresh_from_db()
        self.assertFalse(self.paired.image_layer_base)
        self.assertIn("Would link 1 uma(s) from 1 layered pair(s).", out)


BASE, FOREGROUND = "umas_layered/base/100101-Special-Week.webp", "umas_layered/foreground/100101-Special-Week.webp"
SMALL_BASE, SMALL_FOREGROUND = small_name(BASE), small_name(FOREGROUND)


class SmallCopyTests(ScratchStorage):
    """The small copies: how one is made, when one is sent, who makes them."""

    def _store(self, *names):
        for name in names:
            default_storage.save(name, ContentFile(png_bytes((360, 360) if "/base/" in name else (392, 420))))

    def _uma(self, **fields):
        return Uma.objects.create(**{
            "name": "Special Week", "game_id": 100101,
            "image_layer_base": BASE, "image_layer_foreground": FOREGROUND, **fields})

    def _make(self, *flags):
        out = StringIO()
        call_command("make_small_uma_art", *flags, stdout=out)
        return out.getvalue()

    def _files(self):
        return {f"umas_layered_small/{layer}/{name}" for layer in ("base", "foreground")
                if default_storage.exists(f"umas_layered_small/{layer}")
                for name in default_storage.listdir(f"umas_layered_small/{layer}")[1]}

    def test_a_copy_is_smaller_lossless_and_never_enlarged(self):
        for layer, size, wanted in (
                ("base", (360, 360), (192, 192)), ("foreground", (392, 420), (209, 224)),
                ("base", (100, 80), (100, 80))):
            with self.subTest(size=size):
                copy = Image.open(io.BytesIO(small_copy(png_bytes(size), layer)))
                self.assertEqual((copy.format, copy.size, copy.mode), ("WEBP", wanted, "RGBA"))
                # Resizing weighs each pixel by its transparency, which rounds by one.
                for got, drawn in zip(copy.getpixel((5, 5)), (200, 30, 30, 128)):
                    self.assertAlmostEqual(got, drawn, delta=1)

    def test_sent_only_when_both_are_copies_of_what_she_has_now(self):
        self.assertIsNone(self._uma().portrait_layers_small)
        uma = Uma.objects.get()
        uma.small_layer_base = SMALL_BASE
        self.assertIsNone(uma.portrait_layers_small, "half a pair")
        uma.small_layer_foreground = SMALL_FOREGROUND
        self.assertEqual(uma.portrait_layers_small, {
            "base": default_storage.url(SMALL_BASE), "foreground": default_storage.url(SMALL_FOREGROUND)})
        uma.image_layer_base = "umas_layered/base/redrawn.webp"
        self.assertIsNone(uma.portrait_layers_small, "an editor swapped the base")
        uma.image_layer_base = None
        self.assertIsNone(uma.portrait_layers_small)

    def test_an_upload_gets_its_copy(self):
        uma = Uma.objects.create(name="Special Week", game_id=100101)
        for field, size in (("image_layer_base", (360, 360)), ("image_layer_foreground", (392, 420))):
            setattr(uma, field, SimpleUploadedFile("100101-Special-Week.png", png_bytes(size), "image/png"))
        uma.save()

        uma.refresh_from_db()
        self.assertEqual((uma.small_layer_base, uma.small_layer_foreground), (SMALL_BASE, SMALL_FOREGROUND))
        self.assertIsNotNone(uma.portrait_layers_small)
        self.assertEqual(self._files(), {SMALL_BASE, SMALL_FOREGROUND})

    def test_a_copy_that_fails_never_fails_the_upload(self):
        uma = Uma.objects.create(name="Special Week", game_id=100101)
        uma.image_layer_base = SimpleUploadedFile("100101-Special-Week.png", png_bytes(), "image/png")
        with mock.patch("calculatorapi.small_uma_art.small_copy", side_effect=OSError("broken")), self.assertLogs(
                "calculatorapi.small_uma_art", "ERROR"):
            uma.save()
        uma.refresh_from_db()
        self.assertEqual((uma.image_layer_base.name, uma.small_layer_base), (BASE, ""))

    def test_an_ordinary_save_touches_no_file(self):
        self._store(BASE, FOREGROUND)
        uma = self._uma()
        uma.purpose = "Great pace parent"
        uma.save()
        self.assertEqual(self._files(), set())

    def test_the_command_adds_what_is_missing_and_links_it(self):
        self._store(BASE, FOREGROUND, "umas_layered/base/100201-Silence-Suzuka.webp")
        default_storage.save(SMALL_BASE, ContentFile(b"already here"))
        uma = self._uma()

        out = self._make()

        self.assertIn("Making 2 small copies.", out)
        self.assertEqual(
            self._files(), {SMALL_BASE, SMALL_FOREGROUND, "umas_layered_small/base/100201-Silence-Suzuka.webp"})
        with default_storage.open(SMALL_BASE) as handle:
            self.assertEqual(handle.read(), b"already here", "a copy already there is never written over")
        uma.refresh_from_db()
        self.assertIsNotNone(uma.portrait_layers_small)
        self.assertIn("Making 0 small copies.", self._make())

    def test_a_dry_run_writes_nothing(self):
        self._store(BASE, FOREGROUND)
        uma = self._uma()
        out = self._make("--dry-run")
        self.assertIn("Would make 2 small copies.", out)
        self.assertIn(f"-> {SMALL_FOREGROUND}", out)
        self.assertEqual(self._files(), set())
        uma.refresh_from_db()
        self.assertEqual(uma.small_layer_base, "")

    def test_one_bad_picture_does_not_stop_the_rest(self):
        self._store(FOREGROUND)
        default_storage.save(BASE, ContentFile(b"not a picture"))
        out = self._make()
        self.assertIn("Made 1.", out)
        self.assertIn(f"failed, {BASE}", out)
        self.assertEqual(self._files(), {SMALL_FOREGROUND})

    def test_the_deploys_link_finds_copies_for_umas_linked_long_ago(self):
        self._store(BASE, FOREGROUND, SMALL_BASE)
        uma = self._uma()
        for ready in (False, True):
            if ready:
                self._store(SMALL_FOREGROUND)
            out = StringIO()
            call_command("link_borderless_art", "--kind", "layers", stdout=out)
            uma.refresh_from_db()
            self.assertEqual(uma.portrait_layers_small is not None, ready, out.getvalue())


class RoutesSendLayersTests(ScratchStorage):
    """Every route that sends `portrait` sends `portrait_layers` and
    `portrait_layers_small` beside it."""

    def setUp(self):
        super().setUp()
        self.uma = Uma.objects.create(
            name="Special Week", game_id=100101, image="umas/100101.png",
            image_layer_base="umas_layered/base/100101-Special-Week.webp",
            image_layer_foreground="umas_layered/foreground/100101-Special-Week.webp",
            small_layer_base=SMALL_BASE, small_layer_foreground=SMALL_FOREGROUND,
        )

    def test_the_picker_options(self):
        rows = self.client.get("/umas").json()
        row = next(row for row in (rows["results"] if isinstance(rows, dict) else rows) if row["id"] == self.uma.pk)
        self.assertEqual(row["portrait_layers"], self.uma.portrait_layers)
        self.assertEqual(row["portrait_layers_small"], self.uma.portrait_layers_small)

    def test_the_calculator_payload_uma(self):
        # /calculator-data nests this serializer in every banner it sends.
        sent = UmaSerializer(self.uma).data
        self.assertEqual(sent["portrait_layers"], self.uma.portrait_layers)
        self.assertEqual(sent["portrait_layers_small"], self.uma.portrait_layers_small)

    def test_the_encyclopedia_uma_page(self):
        page = self.client.get(f"/encyclopedia/umas/{self.uma.game_id}")
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.json()["portrait_layers"], self.uma.portrait_layers)
        self.assertEqual(page.json()["portrait_layers_small"], self.uma.portrait_layers_small)
        self.assertEqual(self.uma.portrait_layers_small["base"], default_storage.url(SMALL_BASE))

    def test_every_serializer_with_the_one_has_the_other(self):
        # A new route that sends the full art and forgets the small is the one
        # heavy list on the site, and nothing else would say so.
        views = Path(calculator_views.__file__).parent
        for path in sorted(views.glob("*.py")):
            source = path.read_text(encoding="utf-8")
            full = len(re.findall(r'"portrait_layers"', source))
            self.assertEqual(len(re.findall(r'"portrait_layers_small"', source)), full, path.name)


class LinkTrainedTests(ScratchStorage):
    """`link_borderless_art --kind trained` (notes/team-trials-plan-2.md, PR 3):
    the game's horseshoe portrait, joined on the outfit's race dress."""

    def setUp(self):
        super().setUp()
        # Each outfit's race dress, as the extractor writes cards.json. Curren
        # Chan (Wedding)'s matches her card id; Air Groove (Wedding)'s doesn't.
        cards = [
            {"id": 103802, "race_dress_id": 103826},
            {"id": 102602, "race_dress_id": 102613},
            {"id": 101101, "race_dress_id": 101101},
            {"id": 100101, "race_dress_id": 100101},
            {"id": 104601, "race_dress_id": 104601},
        ]
        snapshot = f"{self.tmp.name}/cards.json"
        with open(snapshot, "w", encoding="utf-8") as handle:
            json.dump(cards, handle)
        patcher = mock.patch.object(link_borderless_art, "DRESS_SNAPSHOTS", (snapshot,))
        patcher.start()
        self.addCleanup(patcher.stop)

        self.gold = Uma.objects.create(name="Curren Chan (Wedding)", game_id=103802)
        self.dress = Uma.objects.create(name="Air Groove (Wedding)", game_id=102602)
        self.silver = Uma.objects.create(name="Grass Wonder", game_id=101101)
        self.picked = Uma.objects.create(name="Special Week", game_id=100101, trained_icon="umas_trained/mine.png")
        self.bare = Uma.objects.create(name="Fine Motion", game_id=104601)
        self.undressed = Uma.objects.create(name="Vivlos", game_id=110801)
        for name in (
            "trained_chr_icon_1038_103826_01.png", "trained_chr_icon_1038_103826_02.png",
            "trained_chr_icon_1038_103826_03.png",
            # Her card id as the dress names no file the game ships: never read.
            "trained_chr_icon_1026_102602_02.png", "trained_chr_icon_1026_102613_02.png",
            "trained_chr_icon_1011_101101_01.png",
            # As it comes from the Drive export, with its number on.
            "trained_chr_icon_1001_100101_02__5527768841782059082.png",
            # The school uniform: no outfit races in it.
            "trained_chr_icon_1046_000001_01.png",
        ):
            default_storage.save(f"umas_trained/{name}", ContentFile(b"png"))

    def _run(self, *flags):
        out = StringIO()
        call_command("link_borderless_art", "--kind", "trained", *flags, stdout=out)
        return out.getvalue()

    def _icon(self, row):
        row.refresh_from_db()
        return row.trained_icon.name if row.trained_icon else None

    def test_gold_where_there_is_one(self):
        self._run()
        self.assertEqual(self._icon(self.gold), "umas_trained/trained_chr_icon_1038_103826_02.png")

    def test_silver_when_the_outfit_has_no_gold(self):
        self._run()
        self.assertEqual(self._icon(self.silver), "umas_trained/trained_chr_icon_1011_101101_01.png")

    def test_the_race_dress_not_the_card_id(self):
        self._run()
        self.assertEqual(self._icon(self.dress), "umas_trained/trained_chr_icon_1026_102613_02.png")

    def test_a_file_named_as_the_drive_exports_it(self):
        self.picked.trained_icon = None
        self.picked.save()
        self._run()
        self.assertEqual(
            self._icon(self.picked), "umas_trained/trained_chr_icon_1001_100101_02__5527768841782059082.png",
        )

    def test_never_overwrites(self):
        self._run()
        self.assertEqual(self._icon(self.picked), "umas_trained/mine.png")

    def test_an_outfit_with_neither_is_left_blank_and_reported(self):
        out = self._run()

        self.assertIsNone(self._icon(self.bare))
        self.assertIsNone(self._icon(self.undressed))
        self.assertIn("Linking 3 uma(s) (2 gold, 1 silver)", out)
        self.assertIn("Fine Motion (104601, dress 104601)", out)
        self.assertIn("1 uma(s) have no race dress in the snapshots: Vivlos (110801)", out)

    def test_dry_run_writes_nothing(self):
        out = self._run("--dry-run")

        self.assertIsNone(self._icon(self.gold))
        self.assertIn("Would link 3 uma(s) (2 gold, 1 silver)", out)

    def test_a_missing_folder_links_nothing(self):
        for name in default_storage.listdir("umas_trained")[1]:
            default_storage.delete(f"umas_trained/{name}")
        out = self._run()

        self.assertIsNone(self._icon(self.gold))
        self.assertIn("Linking 0 uma(s)", out)


class CatalogueSendsTrainedIconTests(ScratchStorage):
    """`trained_icon` rides on the PvP catalogue's umas, the one route the
    Team Trials page reads them from, and nowhere else."""

    def setUp(self):
        super().setUp()
        self.uma = Uma.objects.create(
            name="Special Week", game_id=100101, image="umas/100101.png",
            trained_icon="umas_trained/trained_chr_icon_1001_100101_02.png",
        )

    def _catalogue_uma(self):
        with mock.patch("calculatorapi.views.pvp_catalogue.released_umas", return_value={self.uma.pk}):
            umas = self.client.get("/pvp-catalogue").json()["umas"]
        return next(row for row in umas if row["id"] == self.uma.pk)

    def test_the_pvp_catalogue(self):
        self.assertEqual(
            self._catalogue_uma()["trained_icon"],
            default_storage.url("umas_trained/trained_chr_icon_1001_100101_02.png"),
        )

    def test_null_until_linked(self):
        self.uma.trained_icon = None
        self.uma.save()
        self.assertIsNone(self._catalogue_uma()["trained_icon"])

    def test_not_on_the_calculator_payload(self):
        self.assertNotIn("trained_icon", UmaSerializer(self.uma).data)
