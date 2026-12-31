from django.core.files.storage import default_storage
from django.db import models

from calculatorapi.light_pictures import WIDTHS, light_name, store_light_copies


class LightPicture(models.Model):
    """An event whose `image` has light copies (calculatorapi/light_pictures.py).

    The model declares `image` itself. A serializer sends `picture` as `image`
    and `small_picture` as `image_small`; the admin and the link previews go on
    reading `image`, the file an editor chose.
    """

    # Each model's own, for its folder and its help text.
    image: models.fields.files.ImageFieldFile

    # A plain name and not an ImageField: nobody picks or uploads one, and an
    # ImageField would offer its folder in the picture library. The database
    # default is for the version still running during the deploy.
    light_image = models.CharField(
        max_length=160, blank=True, default="", db_default="", editable=False,
        help_text="The picture's light copy in storage. Set by the site.",
    )

    class Meta:
        abstract = True

    def _copy(self, width):
        # Only while the copy is of the picture the row has NOW: an editor may
        # have picked another since.
        if not self.image or not self.light_image or self.light_image != light_name(self.image.name):
            return None
        field = self._meta.get_field("image")
        return field.attr_class(self, field, light_name(self.image.name, width))

    @property
    def picture(self):
        """What the site draws: the light copy, or the picture until there is one."""
        return self._copy(WIDTHS[0]) or self.image

    @property
    def small_picture(self):
        """The 480 px copy, for a thumbnail, or None: `picture` is drawn."""
        return self._copy(WIDTHS[1])

    def use_copy_in_storage(self):
        """Name the copy of a picture just PICKED from the library, whose copies
        were made when it was uploaded. Nothing until there is one."""
        name = light_name(self.image.name if self.image else "")
        try:
            self.light_image = name if name and default_storage.exists(name) else ""
        except Exception:  # pylint: disable=broad-except
            # Storage that can't be reached never stops a save; the next deploy links it.
            self.light_image = ""

    def save(self, *args, **kwargs):
        uploaded = self.image and not getattr(self.image, "_committed", True)
        super().save(*args, **kwargs)
        if uploaded:
            # After the save, which is what gives an upload its final name.
            self.light_image = store_light_copies(self.image.name)
            super().save(update_fields=["light_image"], using=self._state.db)
