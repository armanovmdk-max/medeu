"""Stand-in for `cryptography` in the browser edition.

Nothing secret is kept here: no API key, no passwords of 1C or iiko. The modules
exist because pdfminer and the vault import them; any use fails openly.
"""


class NotHere(RuntimeError):
    pass


def no(*_a, **_k):
    raise NotHere("Шифрование недоступно в браузерной версии")
