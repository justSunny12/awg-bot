"""slot.py — линк слота до шлюза на сервере: скрипт `routing-link-setup.sh` под службой хоста.

Режим скрипта выводится из операции и шага; параметры слота (`SlotLink`) — окружением
`FORMS`, второй рубеж — проверки самого скрипта. Ключи обеих сторон скрипт создаёт и кладёт
сам; файлов скрипту агент не даёт. Каталог конфигов — константа службы хоста. Полную
постановку (`--apply`) и режимы юнита (`--down`) агент этими операциями не зовёт.

Замок — на линк: два прогона по одному линку разом не идут, а разные слоты друг друга не
ждут (шаг чужого слота, занявший замок дольше ожидания, сорвал бы шаг, чей итог вызывающий
не проверяет, — снятие и возврат ключей при смене).
"""
from __future__ import annotations

import ipaddress
import re
import statistics
import threading
from typing import Final

from awgbot.core.iface.model import ConfStage
from awgbot.core.link import _script as S
from awgbot.core.link import allow
from awgbot.core.link._res import SIDE, SLOT_NAME, SLOT_SCRIPT
from awgbot.core.link.model import (PING_WAIT_S, SCRIPT_S, Conf, I1, JoinId, SlotJoinHow, SlotJoinStep, SlotLink,
                                    SlotPing, SlotPutHow, SlotPutStep, SlotRekeyHow, SlotRekeyStep, SlotResetHow,
                                    SlotRollbackHow)
from awgbot.core.model import Ran
from awgbot.core.os.gate import Gate
from awgbot.core.os.host import Done, Host, read_failed
from awgbot.proto.errors import ApiError, invalid

GATES_MAX: Final = 64                 # замков по линкам держим не больше: дальше — общий (имена линков называет агент)
READ_S: Final = 4.0
PING_GAP_S: Final = 0.2               # пауза между запросами пинга
_TIME: Final = re.compile(r"time[=<]([0-9.]+) ?ms")
_JOIN_HOWS: Final[tuple[SlotJoinHow, ...]] = ("staged", "reverted", "dropped", "nothing")
_REKEY_HOWS: Final[tuple[SlotRekeyHow, ...]] = ("staged", "committed", "reverted", "dropped")


class Slot:
    def __init__(self, host: Host, *, scripts: str | None, conf_dir: str, scale: float = 1.0) -> None:
        """`scripts` — каталог скриптов поставки (с косой чертой на конце); нет —
        `unavailable`. `conf_dir` — каталог конфигов AWG: скрипту — `AWG_CONF_DIR`. `scale` —
        множитель ожидания замка линка."""
        self._host: Final = host
        self._scripts: Final = scripts
        self._conf_dir: Final = conf_dir.rstrip("/")
        self._wait: Final = S.LOCK_WAIT_S * scale
        self._gates: dict[str, Gate] = {}
        self._guard: Final = threading.Lock()

    # ── шаги ────────────────────────────────────────────────────────────────
    def put(self, link: SlotLink, step: SlotPutStep) -> Ran[SlotPutHow]:
        mode = {"reassert": "--reassert", "adopt": "--adopt"}.get(step)
        if mode is None:
            raise invalid("step", "enum")
        how: SlotPutHow = "done"
        return S.plain(self._run(link, mode, {}), how, where=SLOT_SCRIPT)

    def join(self, link: SlotLink, step: SlotJoinStep, join: JoinId | None, replace: bool) -> Ran[SlotJoinHow]:
        extra: dict[str, str] = {}
        if step == "stage":
            if join is None:
                raise invalid("join", "required")
            extra["JOIN_ID"] = S.ident("join", join)
            if replace:
                extra["JOIN_PREV"] = "1"
        elif step in ("revert", "drop"):
            if join is not None or replace:
                raise invalid("join" if join is not None else "replace", "extra")
        else:
            raise invalid("step", "enum")
        return S.outcome(self._run(link, f"--join-{step}", extra), "join", _JOIN_HOWS, where=SLOT_SCRIPT)

    def rekey(self, link: SlotLink, step: SlotRekeyStep, i1: I1 | None) -> Ran[SlotRekeyHow]:
        if step not in ("stage", "commit", "revert", "drop"):
            raise invalid("step", "enum")
        extra: dict[str, str] = {}
        if i1 is not None:
            if step != "stage":
                raise invalid("i1", "extra")
            extra["LINK_I1"] = S.line("i1", i1)
        return S.outcome(self._run(link, f"--rekey-{step}", extra), "rekey", _REKEY_HOWS, where=SLOT_SCRIPT)

    def reset(self, link: SlotLink) -> Ran[SlotResetHow]:
        how: SlotResetHow = "done"
        return S.plain(self._run(link, "--rekey", {}), how, where=SLOT_SCRIPT)

    def rollback(self, link: SlotLink) -> Ran[SlotRollbackHow]:
        how: SlotRollbackHow = "done"
        return S.plain(self._run(link, "--rollback", {}), how, where=SLOT_SCRIPT)

    def _run(self, link: SlotLink, mode: str, extra: dict[str, str]) -> Done | None:
        env = {**self._env(link), **extra}
        if self._scripts is None:
            raise ApiError("unavailable", {"why": "scripts"})
        with self._gate(str(link.iface)):
            return S.run(self._host, self._scripts, SLOT_SCRIPT, [mode], env, timeout=SCRIPT_S)

    def _env(self, link: SlotLink) -> dict[str, str]:
        """Окружение скрипта из `SlotLink`; значение не по форме — `invalid` до замка и до запуска."""
        _slot_name(str(link.iface))                       # действия — только по линкам слотов, как чтения
        env = {"LINK_IF": str(link.iface), "LINK_PORT": str(int(link.port)),
               "LINK_CIDR": S.link_net("link.net", str(link.net)), "AWG_CONF_DIR": self._conf_dir}
        if link.endpoint_host is not None:
            env["ENDPOINT_HOST"] = S.host_name("link.endpoint_host", link.endpoint_host)
        if link.keepalive is not None:
            env["LINK_KEEPALIVE"] = S.keepalive("link.keepalive", link.keepalive)
        if link.client_subnet is not None:
            env["CLIENT_SUBNET"] = S.net("link.client_subnet", str(link.client_subnet))
        if link.peer_lan_nets:
            env["PEER_LAN_NETS"] = " ".join(str(n) for n in link.peer_lan_nets)
        return env

    def _gate(self, link: str) -> Gate:
        with self._guard:
            key = link if link in self._gates or len(self._gates) < GATES_MAX else ""
            return self._gates.setdefault(key, Gate("link.slot", self._wait))

    # ── чтения ──────────────────────────────────────────────────────────────
    def side(self, iface: str, stage: ConfStage) -> Conf:
        _slot_name(iface)
        if stage not in ("live", "next"):
            raise invalid("stage", "unknown")
        path = SIDE.format(iface) + (".next" if stage == "next" else "")
        try:
            text = self._host.read(path).decode("utf-8", "replace")
        except (FileNotFoundError, IsADirectoryError):
            raise invalid("iface", "unknown") from None
        except OSError as e:
            raise read_failed(path, e) from None
        try:
            return allow.lines_of(text, "link")
        except ValueError:
            raise read_failed(path, OSError(22, "whitelist")) from None

    def ping(self, iface: str, count: int) -> SlotPing:
        """Адрес шлюза в линке: линк — /30, адресов ровно два, свой — со слов ядра, второй
        вычисляется однозначно (ядро вернее файла, который могли не применить)."""
        _slot_name(iface)
        done = self._host.run(["ip", "-4", "-o", "addr", "show", "dev", iface], timeout=READ_S, ok=range(256))
        if done.code != 0:
            return SlotPing(None)
        peer: str | None = None
        for token in done.out.split():
            try:
                net = ipaddress.IPv4Interface(token)
            except ValueError:
                continue
            if net.network.prefixlen != 30:
                return SlotPing(None)
            peer = next((str(h) for h in net.network.hosts() if h != net.ip), None)
            break
        if peer is None:
            return SlotPing(None)
        budget = int(count * (PING_WAIT_S + PING_GAP_S + 0.5)) + 3
        done = self._host.run(["ping", "-n", "-c", str(int(count)), "-i", str(PING_GAP_S), "-W", str(PING_WAIT_S),
                               peer], timeout=budget, ok=range(256))
        times = [float(m.group(1)) for m in _TIME.finditer(done.out)]
        return SlotPing(int(round(statistics.median(times))) if times else None)


def _slot_name(iface: str) -> None:
    if SLOT_NAME.fullmatch(iface) is None:
        raise invalid("iface", "link")


__all__ = ["GATES_MAX", "Slot"]
