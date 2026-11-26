"""Client for the FlowIQ REST API. Standard library only.

    from flowiq import FlowIQ

    fq = FlowIQ()                       # key from FLOWIQ_API_KEY
    for s in fq.search("protocol:mongodb country:BR", limit=500):
        print(s["ip"], s["port"], s["last_seen"])
"""

from ._version import __version__
from .client import (
    DEFAULT_BASE_URL,
    MAX_BREAKDOWN_BUCKETS,
    MAX_DOMAIN_NAMES,
    MAX_EXPORT_ROWS,
    MAX_SEARCH_ROWS,
    DomainNames,
    FlowIQ,
    SearchResults,
)
from .errors import (
    APIError,
    BadRequest,
    ConfigError,
    ConnectionFailed,
    ExportFailed,
    FlowIQError,
    Forbidden,
    Gone,
    IncompleteResponse,
    NotFound,
    NotReady,
    RateLimited,
    ServerError,
    ServiceUnavailable,
    Unauthorized,
)

__all__ = [
    "__version__",
    "FlowIQ",
    "SearchResults",
    "DomainNames",
    "DEFAULT_BASE_URL",
    "MAX_SEARCH_ROWS",
    "MAX_BREAKDOWN_BUCKETS",
    "MAX_DOMAIN_NAMES",
    "MAX_EXPORT_ROWS",
    "FlowIQError",
    "ConfigError",
    "ConnectionFailed",
    "IncompleteResponse",
    "ExportFailed",
    "APIError",
    "BadRequest",
    "Unauthorized",
    "Forbidden",
    "NotFound",
    "NotReady",
    "Gone",
    "RateLimited",
    "ServerError",
    "ServiceUnavailable",
]
