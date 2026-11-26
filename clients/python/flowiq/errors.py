"""What can go wrong. Every error is a FlowIQError; an answer from the server is an APIError
and its text is the server's own message."""

from __future__ import annotations

from typing import Dict, Optional, Type


class FlowIQError(Exception):
    """Base of every error this package raises."""


class ConfigError(FlowIQError):
    """The client was set up wrong: no key, or a server address it will not send a key to."""


class ConnectionFailed(FlowIQError):
    """The server could not be reached, or went away before it answered."""


class IncompleteResponse(FlowIQError):
    """The answer began and did not finish. What was sent may have been charged."""


class ExportFailed(FlowIQError):
    """An export ended without a file. `status` is failed or expired."""

    def __init__(self, message: str, status: str = "") -> None:
        super().__init__(message)
        self.status = status


class APIError(FlowIQError):
    """The server refused, or failed.

    status       the HTTP status
    message      the server's sentence
    refused      unavailable, too_broad or out_of_time, when the server says which
    retry_after  seconds, when the server says when to come back
    """

    def __init__(
        self,
        status: int,
        message: str,
        refused: Optional[str] = None,
        retry_after: Optional[float] = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.refused = refused
        self.retry_after = retry_after

    def __str__(self) -> str:
        return "%s (HTTP %d)" % (self.message, self.status)


class BadRequest(APIError):
    """400: a parameter out of range, or a query that was refused."""


class Unauthorized(APIError):
    """401: no key, or a key the server does not know."""


class Forbidden(APIError):
    """403: the plan, the expiry date, or not enough credits. The message says which."""


class NotFound(APIError):
    """404."""


class NotReady(APIError):
    """409: the export is still being written."""


class Gone(APIError):
    """410: the export failed, expired, or was removed."""


class RateLimited(APIError):
    """429, after the retries were used up."""


class ServerError(APIError):
    """5xx."""


class ServiceUnavailable(ServerError):
    """503, after the retries were used up."""


_BY_STATUS: Dict[int, Type[APIError]] = {
    400: BadRequest,
    401: Unauthorized,
    403: Forbidden,
    404: NotFound,
    409: NotReady,
    410: Gone,
    429: RateLimited,
    503: ServiceUnavailable,
}


def error_for(
    status: int,
    message: str,
    refused: Optional[str] = None,
    retry_after: Optional[float] = None,
) -> APIError:
    cls = _BY_STATUS.get(status) or (ServerError if status >= 500 else APIError)
    return cls(status, message, refused, retry_after)
