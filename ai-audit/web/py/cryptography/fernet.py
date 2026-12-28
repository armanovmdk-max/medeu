from cryptography import no


class InvalidToken(Exception):
    pass


class Fernet:
    def __init__(self, *_a):
        no()

    generate_key = staticmethod(no)
