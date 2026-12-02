"""The client address that every limit counts: one rule, from one header."""

import ipaddress
import logging

import pytest
from django.test import RequestFactory

from apps.core.client_ip import client_ip, counted_address

NETWORK = "203.0.113.7"
SOCKET = "10.0.0.1"
NOT_AN_ADDRESS = "not-an-address"


def _events(caplog: pytest.LogCaptureFixture, event: str) -> list[logging.LogRecord]:
    return [
        record
        for record in caplog.records
        if isinstance(record.msg, dict) and record.msg.get("event") == event
    ]


@pytest.mark.parametrize(
    ("address", "counted"),
    [
        ("203.0.113.7", "203.0.113.7"),
        ("::ffff:203.0.113.7", "203.0.113.7"),
        ("2001:db8:1:2::7", "2001:db8:1:2::"),
        ("2001:DB8:1:2:AAAA:BBBB:CCCC:DDDD", "2001:db8:1:2::"),
        ("::1", "::"),
    ],
)
def test_a_limit_counts_the_customer_not_one_of_their_addresses(
    address: str, counted: str
) -> None:
    assert counted_address(ipaddress.ip_address(address)) == counted


def test_the_client_is_the_platform_header(rf: RequestFactory) -> None:
    request = rf.get("/", HTTP_DO_CONNECTING_IP=NETWORK, REMOTE_ADDR=SOCKET)

    assert client_ip(request) == NETWORK


def test_spaces_around_the_platform_header_do_not_matter(rf: RequestFactory) -> None:
    request = rf.get("/", HTTP_DO_CONNECTING_IP=f" {NETWORK} ", REMOTE_ADDR=SOCKET)

    assert client_ip(request) == NETWORK


def test_an_ipv6_client_counts_as_its_customer_network(rf: RequestFactory) -> None:
    """A carrier gives each customer a /64: a new address for each try counts once."""
    request = rf.get("/", HTTP_DO_CONNECTING_IP="2001:DB8::7", REMOTE_ADDR=SOCKET)

    assert client_ip(request) == "2001:db8::"


def test_an_ipv4_client_in_ipv6_form_counts_as_its_ipv4_address(
    rf: RequestFactory,
) -> None:
    request = rf.get("/", HTTP_DO_CONNECTING_IP=f"::ffff:{NETWORK}", REMOTE_ADDR=SOCKET)

    assert client_ip(request) == NETWORK


def test_without_the_platform_header_the_client_is_the_socket_address(
    rf: RequestFactory,
) -> None:
    assert client_ip(rf.get("/", REMOTE_ADDR=SOCKET)) == SOCKET


def test_an_empty_platform_header_falls_back_to_the_socket_address(
    rf: RequestFactory,
) -> None:
    request = rf.get("/", HTTP_DO_CONNECTING_IP="", REMOTE_ADDR=SOCKET)

    assert client_ip(request) == SOCKET


def test_the_socket_address_counts_by_the_same_rule(rf: RequestFactory) -> None:
    assert client_ip(rf.get("/", REMOTE_ADDR="2001:db8:5::9")) == "2001:db8:5::"


@pytest.mark.parametrize("remote_addr", ["", "unix:/run/app.sock"])
def test_no_usable_address_gives_none(rf: RequestFactory, remote_addr: str) -> None:
    assert client_ip(rf.get("/", REMOTE_ADDR=remote_addr)) is None


def test_the_forwarded_for_header_is_never_read(rf: RequestFactory) -> None:
    """A client writes X-Forwarded-For itself, so it cannot choose its own count."""
    request = rf.get("/", HTTP_X_FORWARDED_FOR="198.51.100.9", REMOTE_ADDR=SOCKET)

    assert client_ip(request) == SOCKET


@pytest.mark.parametrize(
    "header",
    [
        NOT_AN_ADDRESS,
        "203.0.113.7, 198.51.100.9",
        "300.1.2.3",
        "203.0.113.7:443",
        # Python accepts an IPv6 zone, but the Postgres inet type refuses it.
        "fe80::1%eth0",
    ],
)
def test_a_platform_header_that_is_not_an_address_falls_back_to_the_socket_address(
    rf: RequestFactory, header: str
) -> None:
    request = rf.get("/", HTTP_DO_CONNECTING_IP=header, REMOTE_ADDR=SOCKET)

    assert client_ip(request) == SOCKET


def test_a_platform_header_that_is_not_an_address_logs_a_warning_without_it(
    rf: RequestFactory, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)

    client_ip(rf.get("/", HTTP_DO_CONNECTING_IP=NOT_AN_ADDRESS, REMOTE_ADDR=SOCKET))

    [record] = _events(caplog, "client_ip_header_invalid")
    assert record.levelno == logging.WARNING
    assert NOT_AN_ADDRESS not in str(record.msg)


def test_a_valid_platform_header_logs_nothing(
    rf: RequestFactory, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)

    client_ip(rf.get("/", HTTP_DO_CONNECTING_IP=NETWORK))

    assert _events(caplog, "client_ip_header_invalid") == []
