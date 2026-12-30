from cryptography import no


class _Any:
    def __getattr__(self, _name):
        return no


Cipher, algorithms, modes = no, _Any(), _Any()
