"""What every script that uploads a picture to the Space sends with it."""

# How long a browser may keep a picture before asking about it again: a week.
# Without one the CDN says an hour. Not longer, because a script can put new art
# under an old name. The same as `object_parameters` in settings.STORAGES, which
# covers what the admin uploads.
CACHE_CONTROL = "public, max-age=604800"
