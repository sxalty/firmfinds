"""Fixtures shared by the security tests."""

import socket

import pytest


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
