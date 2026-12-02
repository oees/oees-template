"""The address of the client that connected to App Platform, for every limit.

Every limit and the admin lockout use `client_ip`, so they all count the same
client in the same way.

App Platform sets `DO-Connecting-IP` to the address that opened the connection to
its edge. That address is the real client only when the domain is DNS-only in
Cloudflare. If Cloudflare proxies the domain, the header holds a Cloudflare
address, and one limit then counts many people together.

Nobody has yet recorded whether App Platform replaces a value that a client
forges in this header. Until then, tech tests it for each site at launch.

`X-Forwarded-For` is never read: a client can write any value in it.
"""

import ipaddress

import structlog
from django.http import HttpRequest

logger = structlog.get_logger(__name__)

PLATFORM_CLIENT_IP_HEADER = "HTTP_DO_CONNECTING_IP"
# A carrier gives each IPv6 customer a whole /64, so one person could use a new
# address for each try: every limit counts the /64.
IPV6_CUSTOMER_PREFIX = 64


def counted_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> str:
    """The address that a limit counts: the customer, not one of their addresses.

    An IPv4 address counts alone. An IPv4 address in IPv6 form counts as that
    IPv4 address. An IPv6 address counts as the first address of its /64, which
    the Postgres `inet` type accepts.
    """
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is not None:
            return str(address.ipv4_mapped)
        network = ipaddress.ip_network((address, IPV6_CUSTOMER_PREFIX), strict=False)
        return str(network.network_address)
    return str(address)


def client_ip(request: HttpRequest) -> str | None:
    """The counted address of the client: the platform header, else the socket.

    `AXES_CLIENT_IP_CALLABLE` names this function. It gives None when no address
    is valid.
    """
    header = request.META.get(PLATFORM_CLIENT_IP_HEADER)
    if header:
        address = _parse(header)
        if address is not None:
            return address
        # A client can put any text in the header, so the value never reaches the log.
        logger.warning("client_ip_header_invalid", header=PLATFORM_CLIENT_IP_HEADER)
    return _parse(request.META.get("REMOTE_ADDR") or "")


def _parse(value: str) -> str | None:
    """The counted form of one address, or None if Postgres `inet` refuses it."""
    try:
        address = ipaddress.ip_address(value.strip())
    except ValueError:
        return None
    # Python accepts an IPv6 zone ("fe80::1%eth0"), but `inet` does not.
    if isinstance(address, ipaddress.IPv6Address) and address.scope_id is not None:
        return None
    return counted_address(address)
