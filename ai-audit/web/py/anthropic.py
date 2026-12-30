"""Stand-in for the Anthropic SDK in the browser edition.

Claude answers here through the page, on the viewer's own claude.ai account
(see `audit_web.account`). There is no API key, so the SDK has nothing to do. Only
the names that `audit.ai.client` mentions are kept.
"""


class AnthropicError(Exception):
    pass


class APIStatusError(AnthropicError):
    pass


class AuthenticationError(APIStatusError):
    pass


class PermissionDeniedError(APIStatusError):
    pass


class NotFoundError(APIStatusError):
    pass


class RateLimitError(APIStatusError):
    pass


class APIConnectionError(AnthropicError):
    pass


class AsyncAnthropic:
    def __init__(self, **_k):
        raise AnthropicError("В браузерной версии API-ключ не используется")
