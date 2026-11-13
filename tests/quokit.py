"""Зонды кворума службы хоста (`awgbot/core/zone/quo`) над подставным хостом.

`QuoWorld` — программы хоста голосующего за `FakeHost` тем же поведением, что у
подставных программ эталонов вызовов (`tests/shfake.py`): интерфейсы — множеством
имён, `ip netns add/del` — файлом пространства в `/run/netns`, `ip netns exec`
исполняет программу сам (обе строки — в журнал, как у эталонов), правила случая —
образцом `fnmatch` по строке вызова. Журнал `calls` — в форме эталонов: команда
строкой, ввод `nft -f -` и ключа, файлы `awg setconf`/`syncconf` в момент вызова, код
(у обёртки `ip netns exec` — `None`).

Пути хоста в строках журнала — с меткой корня `<R>` (как в эталонах), временное имя
нового интерфейса — `awgq<PID>`.

    host = FakeHost()
    world = QuoWorld(host, links=("awgqah",), rules=(rule("awg syncconf *", rc=1),))
    got = Probes(host, "awg-quo", fresh=lambda: TMP).up(DIR, 8789, "awgqah", conf(), 60.0)
"""
from __future__ import annotations

import fnmatch
import re
import shlex
from typing import Sequence

from awgbot.core.os.host import Done
from tests.corekit import File, FakeHost
from tests.shcases._common import key
from tests.shfake import NET, b_awg, b_ip, b_nft, wants_stdin

TMP = "awgq<PID>"                                     # временное имя нового интерфейса в журнале
DIR = "/var/lib/awg-bot/quorum"
NS = "awg-quo"
NSP = f"/run/netns/{NS}"
AWG_BIN = "/usr/bin/awg"                              # amneziawg-tools на месте: его ищут в каталогах программ
# пути хоста, которые эталоны пишут с меткой корня (как обвязка эталонов уводит их под корень)
_HOST_PATH = re.compile(r"/(etc|var|run|root|opt|proc|sys|usr/local|usr/sbin)(/|$)")
_PREFIXES = (("ip", "netns"), ("ip", "link"), ("ip", "-o"), ("ip", "addr"), ("ip", "route"), ("awg",),
             ("modprobe",), ("sysctl",), ("ping",), ())


def conf(addr: str = "169.254.88.5/32", resp: str = "169.254.88.1/32", extra: str = "", tag: str = "a") -> str:
    """Конфиг зонда, как его собирает сервер: [Interface] и один [Peer]."""
    return (f"[Interface]\nAddress = {addr}\nPrivateKey = {key('qpriv' + tag)}\nJc = 5\nH1 = 100-200\n{extra}"
            f"\n[Peer]\nPublicKey = {key('qpub' + tag)}\nPresharedKey = {key('qpsk' + tag)}\n"
            f"AllowedIPs = {resp}\nEndpoint = 203.0.113.10:43125\n")


def rooted(arg: str) -> str:
    return "<R>" + arg if _HOST_PATH.match(arg) else arg


class QuoWorld:
    """Программы хоста голосующего за подставным хостом (см. описание модуля)."""

    def __init__(self, host: FakeHost, *, links: Sequence[str] = (), rules: Sequence[dict] = (),
                 awg: bool = True) -> None:
        self.host = host
        self.st: dict = {"links": {"lo": "lo"}}
        for spec in links:
            n, _, kind = spec.partition("=")
            self.st["links"][n] = kind or ("awg" if n.startswith("awg") else "eth")
        self.rules = list(rules)
        self.used: dict[int, int] = {}
        self.calls: list[dict] = []
        if awg:
            host.files[AWG_BIN] = File(b"", 0o755)
        for prefix in _PREFIXES:
            host.on(prefix, self._answer)

    # ── что видно тесту ──────────────────────────────────────────────────────
    def links(self) -> list[str]:
        return sorted(n for n in self.st["links"] if n != "lo")

    def cmds(self) -> list[str]:
        return [c["cmd"] for c in self.calls]

    def tables(self) -> list[str]:
        """Тексты таблицы, ушедшие в `nft -f -`, по порядку."""
        return ["\n".join(c["stdin"]) for c in self.calls if c["cmd"] == "nft -f -" and "stdin" in c]

    def namespaces(self) -> list[str]:
        return sorted(p.rsplit("/", 1)[1] for p in self.host.files if p.startswith("/run/netns/"))

    # ── программы ────────────────────────────────────────────────────────────
    def _answer(self, argv: tuple[str, ...], stdin: bytes | None) -> Done:
        return self._one(list(argv), stdin)

    def _one(self, argv: list[str], stdin: bytes | None) -> Done:
        prog, args = argv[0], argv[1:]
        rec: dict = {"cmd": shlex.join(rooted(a) for a in argv)}
        if prog == "ip" and args[:2] == ["netns", "exec"] and len(args) > 3:
            rec["rc"] = None
            self.calls.append(rec)
            return self._one(args[3:], stdin)
        text = stdin.decode("utf-8", "replace") if stdin is not None else None
        rc, out, err = self._model(prog, args, " ".join(argv), text)
        if text is not None and wants_stdin(prog, args):
            rec["stdin"] = text.split("\n")
        if prog == "awg" and args[:1] and args[0] in ("setconf", "syncconf") and len(args) > 2:
            f = self.host.files.get(args[2])
            rec["files"] = {rooted(args[2]): f.data.decode("utf-8").split("\n") if f else None}
        rec["rc"] = rc
        self.calls.append(rec)
        return Done(rc, out, err)

    def _model(self, prog: str, args: list[str], line: str, stdin: str | None) -> tuple[int, str, str]:
        for i, r in enumerate(self.rules):
            if fnmatch.fnmatchcase(line, r["m"]) and ("times" not in r or self.used.get(i, 0) < r["times"]):
                self.used[i] = self.used.get(i, 0) + 1
                return r.get("rc", 0), r.get("out", ""), r.get("err", "")
        if prog in NET:
            raise AssertionError(f"сетевая программа без правила случая: {line}")
        if prog == "ip" and args[:1] == ["netns"] and len(args) > 2 and args[1] in ("add", "del", "delete"):
            return self._netns(args[1], args[2])
        if prog == "ip":
            return b_ip(None, self.st, args, stdin)
        if prog == "awg":
            return b_awg(None, self.st, args, stdin)
        if prog == "nft":
            return b_nft(None, self.st, args, stdin)
        return 0, "", ""

    def _netns(self, verb: str, name: str) -> tuple[int, str, str]:
        path = f"/run/netns/{name}"
        if verb == "add":
            if path in self.host.files:
                return 1, "", f'Cannot create namespace file "{path}": File exists\n'
            if "/run/netns" not in self.host.dirs:
                self.host.dirs.add("/run/netns")
                self.host.dir_modes["/run/netns"] = 0o755
            self.host.files[path] = File(b"", 0o644)
            return 0, "", ""
        if path not in self.host.files:
            return 1, "", f'Cannot remove namespace file "{path}": No such file or directory\n'
        del self.host.files[path]
        return 0, "", ""


def seeded(host: FakeHost, seed: dict) -> None:
    """Файлы хоста до операции (путь → текст или (текст, права)) с каталогами над ними."""
    for path, val in seed.items():
        text, mode = val if isinstance(val, tuple) else (val, 0o644)
        host.files[path] = File(text.encode("utf-8"), mode)
        parts = path.strip("/").split("/")[:-1]
        for i in range(1, len(parts) + 1):
            d = "/" + "/".join(parts[:i])
            if d not in host.dirs:
                host.dirs.add(d)
                host.dir_modes[d] = 0o755
