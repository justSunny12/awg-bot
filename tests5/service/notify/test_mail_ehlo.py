"""EHLO почтовых клиентов: на хосте с именем без точки сервер называет себя адресом соединения, а не заглушкой.

Цена ошибки: почтовый сервер, сверяющий EHLO, отвергает письма хоста — тревоги и копии почтой не доходят.
"""
from __future__ import annotations

import io
import socket

import pytest

from awgbot.common import net4

pytestmark = pytest.mark.unit


class _Sock:
    def makefile(self, mode: str) -> io.BytesIO:
        return io.BytesIO(b"220 mx ready\r\n")

    def getsockname(self) -> tuple[str, int]:
        return ("192.0.2.7", 40000)

    def close(self) -> None:
        pass


class _Tls:
    def wrap_socket(self, sock: _Sock, server_hostname: str) -> _Sock:
        return sock


def _made(monkeypatch, kind: str, name: str, given: str | None = None):
    monkeypatch.setattr(net4, "connect4", lambda *a, **kw: _Sock())
    monkeypatch.setattr(socket, "gethostname", lambda: name)
    if kind == "tls":
        return net4.SMTP_SSL4("mx.example.com", 465, given, context=_Tls())      # type: ignore[arg-type]
    return net4.SMTP4("mx.example.com", 587, given)


@pytest.mark.parametrize("kind", ["plain", "tls"])
def test_a_host_without_a_full_name_says_the_address_of_the_connection(monkeypatch, kind):
    assert _made(monkeypatch, kind, "vps").local_hostname == "[192.0.2.7]"


@pytest.mark.parametrize("kind", ["plain", "tls"])
def test_a_full_name_and_a_given_name_stay(monkeypatch, kind):
    assert _made(monkeypatch, kind, "vps.example.com").local_hostname == "vps.example.com"
    assert _made(monkeypatch, kind, "vps", "mail.example.com").local_hostname == "mail.example.com"
