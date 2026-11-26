"""The shapes the API answers with, as type hints. They describe dictionaries; nothing here
runs. The server may add keys."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, TypedDict, Union

# Two shapes have a key that is a Python keyword, so they are written as a call.
Note = TypedDict("Note", {"term": str, "message": str, "try": str}, total=False)
FieldChange = TypedDict("FieldChange", {"from": str, "to": str})


class Service(TypedDict, total=False):
    """One record of a search. With `fields`, only the keys that were asked for."""

    ip: str
    port: int
    transport: str
    protocol: str
    tls: int
    server: str
    title: str
    version: str
    os: str
    redirect: str
    asn: str
    asn_type: str
    org: str
    isp: str
    country: str
    countryCode: str
    region: str
    city: str
    html_hash: str
    headers_hash: str
    favicon_hash: str
    cert_hash: str
    probe: str
    signature: str
    tags: List[str]
    first_seen: str
    last_seen: str
    banner: str
    decoded: str


class SearchPage(TypedDict):
    success: bool
    count: int
    total_found: int
    page: int
    next_after: Optional[List[Any]]
    has_more: bool
    content_truncated: bool
    content_set_size: int
    content_total: int
    content_total_lower_bound: bool
    content_negated: bool
    where_hosts: Optional[int]
    where_truncated: bool
    where_negated: bool
    notes: List[Note]
    results: List[Service]


class Count(TypedDict):
    success: bool
    query: str
    total_found: int
    hosts: int
    honeypots: int
    content_truncated: bool
    content_total_lower_bound: bool
    where_hosts: Optional[int]
    where_truncated: bool
    notes: List[Note]


class Bucket(TypedDict, total=False):
    key: str
    count: int
    name: str


class Breakdown(TypedDict):
    success: bool
    query: str
    field: str
    label: str
    total: int
    count: int
    buckets: List[Bucket]
    content_truncated: bool
    content_set_size: int
    content_total: int
    content_total_lower_bound: bool
    content_negated: bool


class BreakdownField(TypedDict):
    field: str
    label: str


class Certificate(TypedDict):
    cert_hash: str
    sha256: str
    subject_cn: str
    issuer_cn: str
    san: Optional[List[str]]
    not_before: str
    not_after: str
    sig_alg: str


class SSH(TypedDict):
    hassh: str
    host_key_type: str
    host_key_sha256: str


class Liveness(TypedDict):
    state: str
    last_check: str
    last_answered: str


class HostService(TypedDict, total=False):
    port: int
    transport: str
    protocol: str
    tls: int
    server: str
    version: str
    os: str
    title: str
    redirect: str
    html_hash: str
    headers_hash: str
    favicon_hash: str
    tags: Optional[List[str]]
    first_seen: str
    last_seen: str
    banner: str
    decoded: str
    certificate: Certificate
    ssh: SSH
    liveness: Liveness


class HostName(TypedDict):
    name: str
    source: str
    last_seen: str


class DeviceTag(TypedDict):
    port: int
    transport: str
    tag: str


class HostChange(TypedDict):
    port: int
    transport: str
    before: str
    at: str
    alternating: bool
    fields: Dict[str, FieldChange]


class Host(TypedDict, total=False):
    """When `found` is false only success, ip and found are there."""

    success: bool
    ip: str
    found: bool
    asn: str
    asn_type: str
    org: str
    isp: str
    country: str
    region: str
    city: str
    first_seen: str
    last_seen: str
    tags: Optional[List[str]]
    services: List[HostService]
    service_count: int
    truncated: bool
    names: List[HostName]
    device_tags: List[DeviceTag]
    changes: List[HostChange]


class DomainName(TypedDict, total=False):
    name: str
    first_seen: str
    last_resolved: str
    last_checked: str
    sources: List[str]
    addresses: List[str]
    more_addresses: bool


class DomainTotal(TypedDict):
    names: int
    resolved: int
    on_certificates: int
    lower_bound: bool


class DomainPage(TypedDict, total=False):
    success: bool
    domain: str
    count: int
    names: List[DomainName]
    next_after: Optional[str]
    has_more: bool
    total: DomainTotal


class Account(TypedDict, total=False):
    success: bool
    plan: str
    credits_used: int
    credits_total: int
    credits_remaining: int
    searches_used: int
    searches_total: int
    searches_remaining: int
    resets_at: str
    access_expires: str
    unlimited: bool


class ExportStarted(TypedDict):
    success: bool
    id: int
    status: str
    requested_rows: int
    format: str
    status_url: str
    download_url: str


class ExportStatus(TypedDict, total=False):
    success: bool
    id: int
    status: str
    records_count: int
    requested_rows: int
    format: str
    download_url: str
    note: str
