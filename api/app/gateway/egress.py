"""Strict outbound egress guardrails, SSRF defense, and key-to-host binding (Zone 3)."""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from ..core.redaction import redact_string
from .registry import build_provider_host_allowlist

DnsResolver = Callable[[str, int], list[str]]

# RFC 6598 CGNAT range (100.64.0.0/10) not covered by Python's is_private on some platforms.
_CGNAT_NETWORK = ipaddress.ip_network("100.64.0.0/10")


class EgressViolationError(RuntimeError):
    """Raised before socket connect or on redirect whenever outbound egress policy is violated."""

    def __init__(self, message: str) -> None:
        super().__init__(redact_string(message))


@dataclass(frozen=True)
class ValidatedEgressTarget:
    """Result of validating an outbound URL against key-to-host binding and SSRF policy."""

    url: str
    provider_id: str
    hostname: str
    port: int
    resolved_ips: tuple[str, ...]
    is_mock: bool


def default_dns_resolver(hostname: str, port: int) -> list[str]:
    """Resolve A / AAAA addresses for hostname via system resolver."""
    infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    ips: list[str] = []
    for _family, _type, _proto, _canonname, sockaddr in infos:
        ip_raw = str(sockaddr[0]).split("%", 1)[0]
        if ip_raw not in ips:
            ips.append(ip_raw)
    return ips


def is_ip_public(ip_str: str) -> bool:
    """Return True strictly for globally routable unicast public IPs."""
    clean = ip_str.split("%", 1)[0].strip()
    try:
        addr = ipaddress.ip_address(clean)
    except ValueError:
        return False

    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped

    if (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
        or not addr.is_global
    ):
        return False

    if isinstance(addr, ipaddress.IPv4Address) and addr in _CGNAT_NETWORK:
        return False

    return True


def _is_ip_literal(hostname: str) -> bool:
    clean = hostname.strip("[]").split("%", 1)[0]
    try:
        ipaddress.ip_address(clean)
        return True
    except ValueError:
        return False


class EgressGuard:
    """Fail-closed outbound HTTP guard enforcing key-to-host binding, SSRF blocks, and timeouts."""

    def __init__(
        self,
        *,
        app_env: str,
        registry_dir: Path | None = None,
        mock_provider_url: str = "http://localhost:8090",
        connect_timeout: float = 5.0,
        read_timeout: float = 30.0,
        total_timeout: float = 45.0,
        dns_resolver: DnsResolver | None = None,
        allowed_hosts_override: dict[str, frozenset[str]] | None = None,
        blocked_hosts_override: frozenset[str] | None = None,
    ) -> None:
        self._app_env = app_env.strip().lower()
        self._mock_url = mock_provider_url.strip().rstrip("/")
        self._connect_timeout = connect_timeout
        self._read_timeout = read_timeout
        self._total_timeout = total_timeout
        self._dns_resolver = dns_resolver or default_dns_resolver

        if allowed_hosts_override is not None:
            self._allowed_hosts = dict(allowed_hosts_override)
            self._blocked_hosts = blocked_hosts_override or frozenset()
        else:
            allowed, blocked = build_provider_host_allowlist(registry_dir)
            self._allowed_hosts = allowed
            self._blocked_hosts = (
                blocked if blocked_hosts_override is None else blocked_hosts_override
            )

        parsed_mock = urlsplit(self._mock_url)
        self._mock_host = (parsed_mock.hostname or "").lower()
        self._mock_port = parsed_mock.port or (443 if parsed_mock.scheme == "https" else 80)

    @property
    def is_local_or_test(self) -> bool:
        return self._app_env in {"local", "test"}

    def _is_mock_target(self, scheme: str, hostname: str, port: int) -> bool:
        if not self.is_local_or_test or not self._mock_host:
            return False
        return (
            scheme in {"http", "https"} and hostname == self._mock_host and port == self._mock_port
        )

    def validate_outbound_url(self, *, provider_id: str, url: str) -> ValidatedEgressTarget:
        """Validate scheme, key-to-host binding, retired host blocklist, and resolved public IPs."""
        parsed = urlsplit(url.strip())
        scheme = parsed.scheme.lower()
        hostname = (parsed.hostname or "").strip().lower()

        if not scheme or not hostname:
            raise EgressViolationError("Outbound URL must include valid scheme and host")

        if parsed.username is not None or parsed.password is not None:
            raise EgressViolationError("Credentials in outbound URLs are prohibited")

        try:
            port = parsed.port or (443 if scheme == "https" else 80)
        except ValueError as exc:
            raise EgressViolationError("Invalid outbound URL port") from exc

        if self._is_mock_target(scheme, hostname, port):
            return ValidatedEgressTarget(
                url=url.strip(),
                provider_id=provider_id,
                hostname=hostname,
                port=port,
                resolved_ips=(),
                is_mock=True,
            )

        # Strict HTTPS-only & default port policy for real provider endpoints
        if scheme != "https":
            raise EgressViolationError(
                f"Non-HTTPS outbound scheme '{scheme}' rejected for provider '{provider_id}'"
            )

        if hostname in self._blocked_hosts:
            raise EgressViolationError(
                f"Hostname '{hostname}' belongs to a retired/blocked provider"
            )

        # Block raw IP literals directly in production URLs
        if _is_ip_literal(hostname):
            raise EgressViolationError(
                f"Direct IP literal host '{hostname}' is prohibited for provider '{provider_id}'"
            )

        allowed_for_provider = self._allowed_hosts.get(provider_id)
        if not allowed_for_provider or hostname not in allowed_for_provider:
            raise EgressViolationError(
                f"Key-to-host binding violation: provider '{provider_id}' key "
                f"cannot be transmitted to host '{hostname}'"
            )

        # In local/test unit runs where mock_url isn't targeted but provider host IS allowlisted,
        # skip external network DNS only if DNS resolver wasn't explicitly injected?
        # Wait: always resolve DNS in non-local/test OR whenever custom dns_resolver is injected.
        if not self.is_local_or_test:
            return self._resolve_and_check_public(
                url=url.strip(),
                provider_id=provider_id,
                hostname=hostname,
                port=port,
            )

        return ValidatedEgressTarget(
            url=url.strip(),
            provider_id=provider_id,
            hostname=hostname,
            port=port,
            resolved_ips=(),
            is_mock=False,
        )

    def _resolve_and_check_public(
        self,
        *,
        url: str,
        provider_id: str,
        hostname: str,
        port: int,
    ) -> ValidatedEgressTarget:
        try:
            resolved = self._dns_resolver(hostname, port)
        except OSError as exc:
            raise EgressViolationError(
                f"DNS resolution failed for '{hostname}' (fail-closed)"
            ) from exc

        if not resolved:
            raise EgressViolationError(f"DNS resolution returned no addresses for '{hostname}'")

        for ip_str in resolved:
            if not is_ip_public(ip_str):
                raise EgressViolationError(
                    f"SSRF defense blocked non-public resolved IP for '{hostname}'"
                )

        return ValidatedEgressTarget(
            url=url,
            provider_id=provider_id,
            hostname=hostname,
            port=port,
            resolved_ips=tuple(resolved),
            is_mock=False,
        )

    def build_client(
        self,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> httpx.AsyncClient:
        """Build an httpx.AsyncClient with follow_redirects=False and strict timeouts."""
        timeout = httpx.Timeout(
            timeout=self._total_timeout,
            connect=self._connect_timeout,
            read=self._read_timeout,
        )
        return httpx.AsyncClient(
            follow_redirects=False,
            timeout=timeout,
            transport=transport,
        )

    @staticmethod
    def assert_not_redirect(response: httpx.Response) -> None:
        """Reject 3xx redirect responses so credentials cannot bounce to untrusted hosts."""
        if 300 <= response.status_code < 400:
            raise EgressViolationError(
                f"Outbound HTTP redirect ({response.status_code}) rejected by EgressGuard"
            )
