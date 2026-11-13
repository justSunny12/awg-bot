"""Самопроверка «сокет у хоста» на модуле ядра этой машины: интерфейс AWG, созданный
в одном пространстве и перенесённый в другое, принимает пакеты через сокет того, где
создан. На этом держатся зонды кворума: зонд создаётся у хоста и уходит в своё
пространство, а шифрованный пакет идёт маршрутом хоста.

Ответчик — интерфейс у хоста (свой сокет, свой адрес), «зонд» — создан в пространстве
«клиента» с концом veth и перенесён в пустое пространство без маршрута наружу. Ответ на
пинг через туннель и рукопожатие у ответчика — обе половины: `RESULT_SOCKET_AT_HOST=1`
и `RESULT_TUNNEL_PING=1`, код 0. Пространства и интерфейсы самопроверки убираются и
до, и после — при любом исходе.

Программы — через хост службы хоста (`LinuxHost` на стенде, подставной в тестах): те
же правила запуска и тот же перечень, что у зондов. Только стенд (root, модуль AWG):

    python -m tests.lab.quocli --selftest
"""
from __future__ import annotations

from typing import Final

from awgbot.core.os.host import Host
from awgbot.core.os.programs import PATH_ENV
from awgbot.core.zone.quo.steps import Died, Steps, perform, Result

ST_Z: Final = "awgquotst-z"                           # пространство зонда
ST_C: Final = "awgquotst-c"                           # пространство «клиента» с концом veth
ST_VH: Final = "awgquotv0"                            # veth у хоста
ST_VC: Final = "awgquotv1"
ST_IF: Final = "awgquotst"                            # ответчик у хоста
PROBE: Final = "awgqtst"
PORT: Final = 45998


def _cleanup(s: Steps) -> None:
    for argv in (["ip", "netns", "del", ST_Z], ["ip", "netns", "del", ST_C], ["ip", "link", "del", ST_VH],
                 ["ip", "link", "del", ST_IF]):
        s.run(argv, err=False)


def _key(s: Steps, argv: list[str], stdin: bytes | None = None) -> str:
    return s.run(argv, stdin=stdin, out=False).out.rstrip("\n")


def _seen(shown: str) -> bool:
    """Рукопожатие было: второе поле строки больше нуля (числом; не число — строкой, как у awk)."""
    for line in shown.split("\n"):
        fields = line.split()
        if len(fields) < 2:
            continue
        try:
            if float(fields[1]) > 0:
                return True
        except ValueError:
            if fields[1] > "0":
                return True
    return False


def _body(s: Steps, host: Host, port: int) -> None:
    if not any(host.exists(f"{d}/awg") for d in PATH_ENV.split(":")):
        s.die("нет amneziawg-tools (awg)")
    s.run(["modprobe", "amneziawg"], err=False)
    try:
        _cleanup(s)
        if s.run(["ip", "netns", "add", ST_Z]).code or s.run(["ip", "netns", "add", ST_C]).code:
            s.die("пространство не создалось")
        if s.run(["ip", "link", "add", ST_VH, "type", "veth", "peer", "name", ST_VC]).code:
            s.die("veth не создался")
        s.run(["ip", "link", "set", ST_VC, "netns", ST_C])
        s.run(["ip", "addr", "add", "192.0.2.5/30", "dev", ST_VH])
        s.run(["ip", "link", "set", ST_VH, "up"])
        for argv in (["ip", "addr", "add", "192.0.2.6/30", "dev", ST_VC], ["ip", "link", "set", ST_VC, "up"],
                     ["ip", "link", "set", "lo", "up"]):
            s.run(["ip", "netns", "exec", ST_C, *argv])
        sp = _key(s, ["awg", "genkey"])
        spub = _key(s, ["awg", "pubkey"], sp.encode("utf-8"))
        cp = _key(s, ["awg", "genkey"])
        cpub = _key(s, ["awg", "pubkey"], cp.encode("utf-8"))
        # «ответчик» — у хоста (сокет хоста, интерфейс у хоста), «зонд» — создан у клиента и перенесён
        if s.run(["ip", "link", "add", ST_IF, "type", "amneziawg"]).code:
            s.die("интерфейс amneziawg не создался")
        if s.run(["awg", "set", ST_IF, "private-key", "/dev/stdin", "listen-port", str(port), "peer", cpub,
                  "allowed-ips", "10.255.88.2/32"], stdin=sp.encode("utf-8")).code:
            s.die("awg set на интерфейсе хоста не прошёл")
        s.run(["ip", "addr", "add", "10.255.88.1/30", "dev", ST_IF])
        s.run(["ip", "link", "set", ST_IF, "up"])
        if s.run(["ip", "netns", "exec", ST_C, "ip", "link", "add", PROBE, "type", "amneziawg"]).code:
            s.die("интерфейс зонда не создался")
        if s.run(["ip", "netns", "exec", ST_C, "awg", "set", PROBE, "private-key", "/dev/stdin", "peer", spub,
                  "allowed-ips", "10.255.88.1/32", "endpoint", f"192.0.2.5:{port}"], stdin=cp.encode("utf-8")).code:
            s.die("awg set зонда не прошёл")
        if s.run(["ip", "netns", "exec", ST_C, "ip", "link", "set", PROBE, "netns", ST_Z]).code:
            s.die("перенос зонда в пространство не прошёл")
        for argv in (["ip", "link", "set", "lo", "up"], ["ip", "addr", "add", "10.255.88.2/32", "dev", PROBE],
                     ["ip", "link", "set", PROBE, "up"], ["ip", "route", "add", "10.255.88.1/32", "dev", PROBE]):
            s.run(["ip", "netns", "exec", ST_Z, *argv])
        ok_ping = s.run(["ip", "netns", "exec", ST_Z, "ping", "-c1", "-W3", "10.255.88.1"], out=False, err=False).code == 0
        ok_sock = _seen(s.run(["awg", "show", ST_IF, "latest-handshakes"], out=False, err=False).out)
        s.say(f"RESULT_SOCKET_AT_HOST={int(ok_sock)}")
        s.say(f"RESULT_TUNNEL_PING={int(ok_ping)}")
        if not (ok_sock and ok_ping):
            raise Died()
    finally:
        _cleanup(s)


def selftest(host: Host, *, port: int = PORT, budget: float = 120.0) -> Result:
    import time
    return perform(Steps(host, ST_Z, budget, time.monotonic), lambda s: _body(s, host, port))
