"""
Saving what a request changed, and nothing else.

A ModelSerializer's update() calls instance.save(), which writes EVERY column
back from the copy of the row loaded when the request began. On an account that
copy also holds what only staff may set (`content_creator`, `early_access`,
`publishing_blocked`), so a save already in flight when staff take one of them
away would put it back, with nobody told. Players' pages save themselves every
few seconds, so that is a real moment to land in.
"""


def save_only(instance, values):
    """Set `values` ({field name: value}, no many-to-many) on `instance` and
    write those columns alone. Returns the instance."""
    for name, value in values.items():
        setattr(instance, name, value)
    instance.save(update_fields=list(values))
    return instance
