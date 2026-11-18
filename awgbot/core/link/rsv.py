"""rsv.py — линк шлюза к резерву `awgrsv`: скрипт `reserve-gw-setup.sh` под службой хоста.

Скрипт ведёт конфиг линка (из раздела резерва документа конфигурации), юнит
`awg-rsv-gw.service`, свою таблицу nft (вход с линка закрыт, пересылка — по набору
открытых источников, ответы — по connmark) и файл состояния (`rsv.status`: открыта ли
пересылка, для кого, включён ли выход Bot API). Когда открывать пересылку, решает агент.
Состояние служба хоста читает сама — файлом и ядром, без запуска скрипта (такт зовёт его
каждые 5 с). Выход Bot API метит сокеты юнита части бота (`TG_CGROUP` — служба хоста
называет его скрипту явно: Bot API говорит только бот).
"""
from __future__ import annotations

import itertools
import os
from typing import Final, Mapping

from awgbot.core.link import _script as S
from awgbot.core.link._res import RSV_CONF, RSV_IF, RSV_SCRIPT, RSV_STATE, TG_CGROUP
from awgbot.core.link.gw import render
from awgbot.core.link.model import (GW_SCRIPT_S, Conf, RsvPutHow, RsvPutStep, RsvReassertHow, RsvState, RsvTgHow,
                                    RsvUpHow, Transfer)
from awgbot.core.model import Ran
from awgbot.core.os import scriptout
from awgbot.core.os.host import Done, Host, read_failed
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.types import SHAPES, Addr4, Bytes, Net4

READ_S: Final = 4.0
_ANY: Final = range(256)
_UP: Final[Mapping[str, RsvUpHow]] = {"ok": "up", "same": "same"}
_PUT: Final[Mapping[RsvPutStep, tuple[str, RsvPutHow]]] = {"close": ("close", "closed"), "down": ("down", "down"),
                                                           "remove": ("remove", "removed")}
_REASSERT: Final[Mapping[str, RsvReassertHow]] = {"ok": "done", "конфига нет": "no_conf"}


class Rsv:
    def __init__(self, host: Host, *, scripts: str | None, state: str) -> None:
        """`scripts` — каталог скриптов поставки; `state` — каталог состояния службы хоста
        (временный файл конфига — в его `link/`)."""
        self._host: Final = host
        self._scripts: Final = scripts
        self._tmp: Final = f"{state.rstrip('/')}/link"
        self._seq: Final = itertools.count(1)

    # ── чтения ──────────────────────────────────────────────────────────────
    def state(self) -> RsvState:
        try:
            text = self._host.read(RSV_STATE).decode("utf-8", "replace")
        except FileNotFoundError:
            text = ""
        except OSError as e:
            raise read_failed(RSV_STATE, e) from None
        got: dict[str, str] = {}
        for line in text.splitlines():
            key, sep, value = line.partition("=")
            if sep and key not in got:
                got[key] = value.strip()
        sources = tuple(Net4(s) for s in (_net(x) for x in got.get("src", "").split(",")) if s)
        up = self._host.run(["ip", "link", "show", "dev", RSV_IF], timeout=READ_S, ok=_ANY).code == 0
        return RsvState(conf=self._host.exists(RSV_CONF), up=up, open=got.get("open") == "1", sources=sources[:64],
                        tg=got.get("tg") == "1")

    def transfer(self) -> Transfer:
        done = self._host.run(["awg", "show", RSV_IF, "transfer"], timeout=READ_S, ok=_ANY)
        if done.code != 0:
            return Transfer(False, Bytes(0), Bytes(0))
        rx = tx = 0
        for line in done.out.splitlines():
            parts = line.split()
            if len(parts) >= 3 and parts[1].isdigit() and parts[2].isdigit():
                rx += int(parts[1])
                tx += int(parts[2])
        return Transfer(True, Bytes(rx), Bytes(tx))

    # ── шаги ────────────────────────────────────────────────────────────────
    def up(self, conf: Conf, admin_ips: tuple[Addr4, ...]) -> Ran[RsvUpHow]:
        if conf.kind != "rsvlink":
            raise invalid("conf.kind", "shape")
        text = render(conf)
        env = {"ADMIN_IPS": ",".join(str(a) for a in admin_ips)}
        if self._scripts is None:
            raise ApiError("unavailable", {"why": "scripts"})
        self._host.mkdir(self._tmp, mode=0o700)
        path = f"{self._tmp}/rsvlink-{os.getpid()}-{next(self._seq)}.conf"
        self._host.write(path, text.encode("utf-8"), mode=0o600)
        try:
            return S.outcome(self._run(["--up", path], env), "up", _UP, where=RSV_SCRIPT)
        finally:
            try:
                self._host.remove(path)
            except OSError:
                pass

    def put(self, step: RsvPutStep, sources: tuple[Net4, ...]) -> Ran[RsvPutHow]:
        if step == "open":
            if not sources:
                raise invalid("sources", "empty")      # закрыть — это `close`
            opened: RsvPutHow = "opened"
            return S.plain(self._run(["--open", ",".join(str(s) for s in sources)], {}), opened, where=RSV_SCRIPT)
        if step not in _PUT:
            raise invalid("step", "enum")
        if sources:
            raise invalid("sources", "extra")
        label, how = _PUT[step]
        hows: Mapping[str, RsvPutHow] = {"ok": how}
        return S.outcome(self._run([f"--{step}"], {}), label, hows, where=RSV_SCRIPT)

    def reassert(self) -> Ran[RsvReassertHow]:
        return S.outcome(self._run(["--reassert"], {}), "reassert", _REASSERT, where=RSV_SCRIPT)

    def tg(self, on: bool) -> Ran[RsvTgHow]:
        done = self._run(["--tg", "on" if on else "off"], {})
        if done is None or done.code != 0:
            how: RsvTgHow = "off"
            return S.plain(done, how, where=RSV_SCRIPT)
        word = scriptout.word_of(done.out, "tg") or scriptout.word_of(done.err, "tg") or ""
        got: RsvTgHow | None = ("off" if word == "off" else "on" if word == "on"
                                else "on_pending_link" if word.startswith("on — линк")
                                else "on_pending_unit" if word.startswith("on — юнит") else None)
        if got is None:
            return scriptout.refused("unknown", text=done.out)
        both = "\n".join(x for x in (done.out, done.err) if x)
        return scriptout.ok(got, warns=scriptout.warns_of(both, where=RSV_SCRIPT), text=done.out)

    def _run(self, args: list[str], env: Mapping[str, str]) -> Done | None:
        return S.run(self._host, self._scripts, RSV_SCRIPT, args, {**env, "TG_CGROUP": TG_CGROUP},
                     timeout=GW_SCRIPT_S)


def _net(text: str) -> str | None:
    """Источник из файла состояния: подсеть или адрес (как `/32`)."""
    text = text.strip()
    if SHAPES[Net4](text):
        return text
    if SHAPES[Addr4](text):
        return f"{text}/32"
    return None


__all__ = ["Rsv"]
