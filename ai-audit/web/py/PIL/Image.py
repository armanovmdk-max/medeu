from PIL import UnidentifiedImageError


class Image:
    pass


class DecompressionBombError(Exception):
    pass


def open(*_a, **_k):
    raise UnidentifiedImageError("В браузерной версии картинки читает сам браузер")


new = fromarray = frombytes = frombuffer = open
