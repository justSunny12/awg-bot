"""Случаи install/quorum-probe-setup.sh: зонды кворума в пространстве awg-quo."""
from __future__ import annotations

from tests.shcases._common import key
from tests.shkit import Case, rule

S = "quorum-probe-setup.sh"
DIR = "/var/lib/awg-bot/quorum"
NS = "/run/netns/awg-quo"


def conf(addr: str = "169.254.88.5/32", resp: str = "169.254.88.1/32", extra: str = "", tag: str = "a") -> str:
    """Конфиг зонда, как его собирает сервер: [Interface] и один [Peer]."""
    return (f"[Interface]\nAddress = {addr}\nPrivateKey = {key('qpriv' + tag)}\nJc = 5\nH1 = 100-200\n{extra}"
            f"\n[Peer]\nPublicKey = {key('qpub' + tag)}\nPresharedKey = {key('qpsk' + tag)}\n"
            f"AllowedIPs = {resp}\nEndpoint = 203.0.113.10:43125\n")


IN = "<T>/in/probe.conf"
UP = ("--up", IN)
CASES = [
    Case(S, "up.new", UP, env={"QUO_IF": "awgqah"}, seed={IN: conf(extra="MTU = 1380\n")}),
    # тот же конфиг при стоящем интерфейсе — только таблица (порт мог смениться)
    Case(S, "up.same", UP, env={"QUO_IF": "awgqah", "QUO_PORT": "8790"},
         seed={IN: conf(), f"{DIR}/awgqah.conf": (conf(), 0o600), f"{DIR}/awgqah.port": "8789\n", NS: ""},
         links=("awgqah",)),
    # другой конфиг при стоящем интерфейсе — syncconf без пересоздания
    Case(S, "up.syncconf", UP, env={"QUO_IF": "awgqah"},
         seed={IN: conf(addr="169.254.88.6/32", tag="b"), f"{DIR}/awgqah.conf": (conf(), 0o600), NS: ""},
         links=("awgqah",)),
    # syncconf не прошёл — интерфейс прочь и пересоздание у хоста
    Case(S, "up.syncconf-fails", UP, env={"QUO_IF": "awgqah"},
         seed={IN: conf(tag="b"), f"{DIR}/awgqah.conf": (conf(), 0o600), NS: ""},
         links=("awgqah",), rules=(rule("awg syncconf *", rc=1),)),
    # интерфейс не создался — конфиг прочь, отказ
    Case(S, "up.link-add-fails", UP, env={"QUO_IF": "awgqah"}, seed={IN: conf()},
         rules=(rule("ip link add *", rc=2, err="RTNETLINK answers: Operation not supported\n"),)),
    # awg setconf отказал — временный интерфейс прочь
    Case(S, "up.setconf-fails", UP, env={"QUO_IF": "awgqar"}, seed={IN: conf()},
         rules=(rule("awg setconf *", rc=1, err="Invalid argument\n"),)),
    Case(S, "up.refused-hook", UP, env={"QUO_IF": "awgqah"}, seed={IN: conf(extra="PostUp = id\n")}),
    Case(S, "up.bad-name", UP, env={"QUO_IF": "wg0"}, seed={IN: conf()}),
    # второй зонд остаётся: выход таблицы — его порт и его ответчик
    Case(S, "down.one-of-two", ("--down", "awgqah"),
         seed={f"{DIR}/awgqah.conf": (conf(), 0o600), f"{DIR}/awgqah.port": "8789\n",
               f"{DIR}/awgqbh.conf": (conf(addr="169.254.89.5/32", resp="169.254.89.1/32", tag="b"), 0o600),
               f"{DIR}/awgqbh.port": "8790\n", NS: ""},
         links=("awgqah", "awgqbh")),
    Case(S, "down.no-ns", ("--down", "awgqah"), seed={f"{DIR}/awgqah.conf": (conf(), 0o600)}),
    Case(S, "wipe", ("--wipe",),
         seed={f"{DIR}/awgqah.conf": (conf(), 0o600), f"{DIR}/awgqah.port": "8789\n",
               f"{DIR}/.awgqar.setconf": (conf(), 0o600), NS: ""},
         links=("awgqah", "awgqar", "eth0")),
    Case(S, "status", ("--status",),
         seed={f"{DIR}/awgqah.conf": (conf(), 0o600), NS: ""},
         links=("awgqah", "awgqar", "eth0"),
         rules=(rule("awg show awgqah latest-handshakes", out=f"{key('qpuba')}\t1799999880\n"),
                rule("awg show awgqar latest-handshakes", out=f"{key('qpubr')}\t0\n"))),
    Case(S, "status.no-ns", ("--status",)),
    # «сокет у хоста» на модуле ядра: ответчик у хоста, зонд перенесён в пространство
    Case(S, "selftest", ("--selftest",),
         rules=(rule("ping -c1 -W3 10.255.88.1"),
                rule("awg show awgquotst latest-handshakes", out=f"{key('stpub')}\t1799999990\n"))),
    Case(S, "usage", ()),
]
