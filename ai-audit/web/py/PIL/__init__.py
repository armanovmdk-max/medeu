"""Stand-in for Pillow in the browser edition.

Pillow has no build that a page may load, and the browser draws pictures itself
(see `audit_web.pictures`). The libraries that only import it start with this module;
opening a picture through it fails openly.
"""


class UnidentifiedImageError(OSError):
    pass
