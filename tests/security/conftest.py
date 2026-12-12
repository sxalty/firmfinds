"""Fixtures shared by the security tests."""

import socket

import pytest

from firmfinds.discovery import websites


@pytest.fixture
def local_listener():
    """A socket on localhost that records whether anyone connected to it."""
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    listener.setblocking(False)
    yield listener
    listener.close()


def connections_made(listener: socket.socket) -> int:
    count = 0
    while True:
        try:
            connection, _ = listener.accept()
        except BlockingIOError:
            return count
        connection.close()
        count += 1


def point_names_at(monkeypatch, port: int, ip: str = "127.0.0.1") -> None:
    """Every name looked up answers with this address: no real network is used."""

    def getaddrinfo(host, _port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]

    monkeypatch.setattr(websites.socket, "getaddrinfo", getaddrinfo)
