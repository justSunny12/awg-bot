"""net4.py — исходящие соединения только по IPv4: HTTP(S), IMAP, SMTP.

Проект поддерживает только IPv4: туннели и маркировка на шлюзах — v4, у сервера v6-маршрута
наружу нет. Резолвер при этом отдаёт для многих хостов и AAAA, и стандартная библиотека
перебирает адреса по порядку: v6 первым — соединение уходит мимо туннеля (на шлюзе) или в
никуда (на сервере) и стоит секунды на каждом запросе. Здесь — те же клиенты стандартной
библиотеки, которые берут только A-записи.

Сроки — правило проекта: попытка соединения не дольше `CONNECT_S` (неудача повторяется один
раз по всем адресам), соединение целиком, с разрешением имени, — не дольше `TIMEOUT_S` по
монотонным часам, запрос целиком — не дольше `TIMEOUT_S`. У резолвера системы своего срока нет
(по 5 с на каждую попытку к каждому серверу `resolv.conf`), поэтому разрешение имени идёт в
потоке-демоне со сроком (`bounded`, `resolve4`): не уложилось — `TimeoutError`, поток отвиснет
сам и выход процесса не держит. Наследники классов стандартной
библиотеки живут здесь, а не у потребителей: частям агента наследование чужих классов закрыто.
"""
from __future__ import annotations

import http.client
import imaplib
import smtplib
import socket
import ssl
import threading
import time
import urllib.request
from typing import Any, Callable, TypeVar

T = TypeVar("T")

TIMEOUT_S = 10.0                # запрос наружу — не дольше
CONNECT_S = 5.0                 # соединение — короче, и его неудача повторяется
CONNECT_TRIES = 2


def getaddrinfo4(host: str, port: int) -> list[Any]:
    """Только IPv4-адреса хоста (TCP); пусто — у хоста нет A-записи (`connect4` даст `OSError`)."""
    return socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)


class Late(TimeoutError):
    """Вызов в потоке не уложился в срок (`bounded`)."""


def bounded(fn: Callable[..., T], *args: Any, timeout: float, name: str) -> T:
    """`fn(*args)` в потоке-демоне `name`; не кончился за `timeout` — `Late` (`TimeoutError`; поток
    отвиснет сам, выход процесса его не ждёт). Отказ `fn` — как есть."""
    box: dict[str, Any] = {}
    done = threading.Event()

    def run() -> None:
        try:
            box["out"] = fn(*args)
        except BaseException as e:                       # noqa: BLE001 — отказ отдаётся спросившему как есть
            box["error"] = e
        finally:
            done.set()

    threading.Thread(target=run, name=name, daemon=True).start()
    if not done.wait(max(0.0, timeout)):
        raise Late(name)
    if "error" in box:
        raise box["error"]
    out: T = box["out"]
    return out


def resolve4(host: str, port: int, timeout: float) -> list[Any]:
    """Адреса IPv4 хоста (TCP) — `getaddrinfo4`, но не дольше `timeout`: не уложилось — `TimeoutError`;
    пусто — у хоста нет A-записи."""
    try:
        return [ai[4] for ai in bounded(getaddrinfo4, host, port, timeout=timeout, name="net4-resolve")]
    except Late:
        raise TimeoutError(f"{host}: DNS не ответил за {timeout:g} с") from None


_clock = time.monotonic          # часы срока соединения: монотонные, перевод системных его не двигает


def connect4(host: str, port: int, timeout: float | None = TIMEOUT_S, source_address: Any = None,
             connect_timeout: float = CONNECT_S) -> socket.socket:
    """TCP-соединение по первому ответившему IPv4-адресу: на попытку — `connect_timeout`
    (не дольше `timeout`), неудача — второй проход по адресам; всё соединение, с разрешением
    имени, — не дольше `TIMEOUT_S` (и не дольше `timeout`); дальше сокет живёт со сроком
    `timeout`. Все отказали — последняя ошибка; срок вышел раньше первой попытки — `TimeoutError`."""
    total = TIMEOUT_S if timeout is None else min(TIMEOUT_S, timeout)
    if timeout is not None:
        connect_timeout = min(connect_timeout, timeout)
    deadline = _clock() + total
    # Имя — один раз: второй проход идёт по тем же адресам, а повторное разрешение стоило бы
    # ещё одного срока резолвера. Само разрешение ограничено общим сроком, а ушедшее на него
    # время вычитается из остатка попыток.
    addrs = resolve4(host, port, deadline - _clock())
    last: Exception = OSError(f"у {host} нет IPv4-адреса") if not addrs else \
        TimeoutError(f"срок соединения с {host} вышел")
    for _ in range(CONNECT_TRIES):
        for sa in addrs:
            left = deadline - _clock()
            if left <= 0:
                raise last
            # остаток срока только убывает: урезанный предел попытки годится и всем следующим
            connect_timeout = min(connect_timeout, left)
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


__all__ = ["CONNECT_S", "IMAP44", "IMAP4_SSL4", "Late", "SMTP4", "SMTP_SSL4", "TIMEOUT_S", "bounded", "connect4",
           "getaddrinfo4", "resolve4", "urlopen"]
