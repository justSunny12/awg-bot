"""net4.py — исходящие соединения только по IPv4: HTTP(S), IMAP, SMTP.

Проект поддерживает только IPv4: туннели и маркировка на шлюзах — v4, у сервера v6-маршрута
наружу нет. Резолвер при этом отдаёт для многих хостов и AAAA, и стандартная библиотека
перебирает адреса по порядку: v6 первым — соединение уходит мимо туннеля (на шлюзе) или в
никуда (на сервере) и стоит секунды на каждом запросе. Здесь — те же клиенты стандартной
библиотеки, которые берут только A-записи.

Сроки — правило проекта: соединение не дольше `CONNECT_S` (неудача соединения повторяется один
раз по всем адресам), запрос целиком — не дольше `TIMEOUT_S`. Наследники классов стандартной
библиотеки живут здесь, а не у потребителей: частям агента наследование чужих классов закрыто.
"""
from __future__ import annotations

import http.client
import imaplib
import smtplib
import socket
import ssl
import urllib.request
from typing import Any

TIMEOUT_S = 10.0                # запрос наружу — не дольше
CONNECT_S = 5.0                 # соединение — короче, и его неудача повторяется
CONNECT_TRIES = 2


def getaddrinfo4(host: str, port: int) -> list[Any]:
    """Только IPv4-адреса хоста (TCP); пусто — у хоста нет A-записи (`connect4` даст `OSError`)."""
    return socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)


def connect4(host: str, port: int, timeout: float | None = TIMEOUT_S, source_address: Any = None,
             connect_timeout: float = CONNECT_S) -> socket.socket:
    """TCP-соединение по первому ответившему IPv4-адресу: на соединение — `connect_timeout`
    (не дольше `timeout`), неудача — второй проход по адресам; дальше сокет живёт со сроком
    `timeout`. Все отказали — последняя ошибка."""
    if timeout is not None:
        connect_timeout = min(connect_timeout, timeout)
    last: Exception = OSError(f"у {host} нет IPv4-адреса")
    for _ in range(CONNECT_TRIES):
        for _family, _type, _proto, _canon, sa in getaddrinfo4(host, port):
            try:
                sock = socket.create_connection(sa, connect_timeout, source_address)
            except OSError as e:
                last = e
                continue
            sock.settimeout(timeout)
            return sock
    raise last


def _tunnel(conn: http.client.HTTPConnection) -> str:
    """Прокси-туннель соединения, если он задан (закрытые поля `http.client`): имя хоста за
    туннелем; без туннеля — пусто."""
    host = str(getattr(conn, "_tunnel_host", "") or "")
    if host:
        getattr(conn, "_tunnel")()
    return host


class _HTTPConnection4(http.client.HTTPConnection):
    def connect(self) -> None:
        self.sock = connect4(self.host, self.port, self.timeout, getattr(self, "source_address", None))
        _tunnel(self)


class _HTTPSConnection4(http.client.HTTPSConnection):
    def connect(self) -> None:
        sock = connect4(self.host, self.port, self.timeout, getattr(self, "source_address", None))
        self.sock = sock
        server_hostname = _tunnel(self) or self.host
        context: ssl.SSLContext = getattr(self, "_context")
        self.sock = context.wrap_socket(sock, server_hostname=server_hostname)


class _HTTPHandler4(urllib.request.HTTPHandler):
    def http_open(self, req: urllib.request.Request) -> Any:
        return self.do_open(_HTTPConnection4, req)


class _HTTPSHandler4(urllib.request.HTTPSHandler):
    def https_open(self, req: urllib.request.Request) -> Any:
        return self.do_open(_HTTPSConnection4, req, context=getattr(self, "_context"))


_OPENER = urllib.request.build_opener(_HTTPHandler4, _HTTPSHandler4)


def urlopen(url_or_req: str | urllib.request.Request, timeout: float = TIMEOUT_S, data: bytes | None = None) -> Any:
    """Как `urllib.request.urlopen`, но соединение только по IPv4; срок по умолчанию — правило
    проекта, а не «без предела», как у urllib."""
    return _OPENER.open(url_or_req, data=data, timeout=timeout)


class IMAP4_SSL4(imaplib.IMAP4_SSL):
    """IMAP по TLS, соединение только по IPv4 (SNI и проверка имени — по хосту)."""

    def _create_socket(self, timeout: float | None) -> socket.socket:
        sock = connect4(self.host, self.port, timeout)
        context: ssl.SSLContext = getattr(self, "ssl_context")
        return context.wrap_socket(sock, server_hostname=self.host)


class IMAP44(imaplib.IMAP4):
    """IMAP без TLS на входе (STARTTLS по месту вызова), соединение только по IPv4."""

    def _create_socket(self, timeout: float | None) -> socket.socket:
        return connect4(self.host, self.port, timeout)


def _ehlo_name(local_hostname: str | None) -> str:
    """Имя для EHLO: заданное — как есть; иначе локальное имя машины, если оно с точкой (в EHLO
    — полное имя или адресный литерал; голое имя строгий SMTP отвергает); имя без точки —
    адресный литерал с уже открытого сокета, а до соединения — заглушка-литерал. smtplib по
    умолчанию зовёт `socket.getfqdn()` — обратный запрос в DNS без предела по времени."""
    if local_hostname:
        return local_hostname
    name = socket.gethostname() or ""
    return name if "." in name else "[127.0.0.1]"


def _ehlo_literal(obj: Any, sock: socket.socket) -> None:
    """Имя машины без точки и имя не задано — EHLO адресным литералом с сокета."""
    if getattr(obj, "_ehlo_given", False) or "." in (socket.gethostname() or ""):
        return
    try:
        obj.local_hostname = "[%s]" % sock.getsockname()[0]
    except (OSError, IndexError, TypeError):
        pass


class SMTP4(smtplib.SMTP):
    """SMTP (STARTTLS по месту вызова), соединение только по IPv4."""

    def __init__(self, host: str = "", port: int = 0, local_hostname: str | None = None,
                 timeout: float = TIMEOUT_S) -> None:
        self._ehlo_given = bool(local_hostname)
        super().__init__(host, port, _ehlo_name(local_hostname), timeout=timeout)

    def _get_socket(self, host: str, port: int, timeout: float) -> socket.socket:
        if timeout is not None and not timeout:
            raise ValueError("Non-blocking socket (timeout=0) is not supported")
        sock = connect4(host, port, timeout, self.source_address)
        _ehlo_literal(self, sock)
        return sock


class SMTP_SSL4(smtplib.SMTP_SSL):
    """SMTP с TLS сразу (порт 465), соединение только по IPv4 (SNI и проверка имени — по хосту)."""

    def __init__(self, host: str = "", port: int = 0, local_hostname: str | None = None,
                 timeout: float = TIMEOUT_S, context: ssl.SSLContext | None = None) -> None:
        self._ehlo_given = bool(local_hostname)
        super().__init__(host, port, _ehlo_name(local_hostname), timeout=timeout, context=context)

    def _get_socket(self, host: str, port: int, timeout: float) -> socket.socket:
        if timeout is not None and not timeout:
            raise ValueError("Non-blocking socket (timeout=0) is not supported")
        sock = connect4(host, port, timeout, self.source_address)
        _ehlo_literal(self, sock)
        return self.context.wrap_socket(sock, server_hostname=str(getattr(self, "_host", host)))


__all__ = ["CONNECT_S", "IMAP44", "IMAP4_SSL4", "SMTP4", "SMTP_SSL4", "TIMEOUT_S", "connect4", "getaddrinfo4",
           "urlopen"]
