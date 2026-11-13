"""ops.py — исполнение договора модуля sshaccess: порт входа на сервере.

sshd, настройка порта и фильтр входа — порты сборки: модуль решает, что
делать, а sshd правит служба хоста, настройки пишет прежний слой, фильтр
живёт у своего модуля. Отказ службы хоста порт отдаёт исключением `Refused`
с её ответом: модуль либо передаёт его дальше (`unavailable`), либо, в такте,
ничего не решает до следующего раза — «не узнать» не значит «нет».

Владелец конфига здесь — бот. Расхождение порта sshd с настройкой почти всегда
ошибка человека (правил конфиг sshd руками при включённом фильтре — и запер
себя молча), поэтому такт предупреждает, а не следует; следует только при
найденном чужом владельце: облачный образ порт не трогает, а программа
управления конфигами — может.

Слово такта администратору — событие очереди, выпущенное тем же шагом, что
ставит отметку «сказано»: отметка без события (и событие без отметки) при
обрыве не остаётся.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Final, Protocol

from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import Emitter, LogEmitter
from awgbot.agent.sshaccess.model import BUSY, FOREIGN_OWNER, SAME, SSHD, PortFact, SshdOwner, SshNote
from awgbot.agent.sshaccess.store import Store
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Port

# строки журнала — под прежним именем: переезд модуля журнал службы не меняет
log = logging.getLogger("awgbot.services")


class Refused(Exception):
    """Служба хоста не ответила или отказала; текст — её ответ словами порта."""


class Sshd(Protocol):
    """sshd хоста — порт к службе хоста; отказ — `Refused`."""

    def listening(self) -> list[Port]:
        """Порты, которые sshd слушает сейчас (факт, не конфиг); пусто — не запущен."""

    def owner(self) -> SshdOwner:
        """Кто владеет конфигом sshd."""

    def port_busy(self, port: Port) -> str:
        """Кто слушает порт: имя процесса, «?» — сокет без имени, пусто — свободен."""

    def port_put(self, port: Port) -> None:
        """Перевести sshd на порт. Любой провал — `Refused`, файлы sshd как были."""


class Settings(Protocol):
    """Порт входа в настройках установки — порт сборки: по его записи прежний
    слой переставляет таблицу фильтра."""

    def ssh_port(self) -> Port: ...

    def ssh_port_put(self, port: Port) -> None: ...


@dataclass(frozen=True)
class Allowed:
    """Список входа фильтра: `allow` — как в настройках; `allow4`, `allow6` —
    что из него встало адресами (с прежними адресами имён, удержанными до
    резолва); `unresolved` — имена, которые не резолвятся."""
    allow: tuple[str, ...] = ()
    allow4: tuple[str, ...] = ()
    allow6: tuple[str, ...] = ()
    unresolved: tuple[str, ...] = ()


class Filter(Protocol):
    """Фильтр входа — порт к модулю файервола."""

    def enabled(self) -> bool: ...

    def allowed(self) -> Allowed:
        """Список входа с резолвом имён; пустой список не резолвится вовсе."""


@dataclass(frozen=True)
class Ports:
    sshd: Sshd
    settings: Settings
    filter: Filter


def _unavailable(e: Refused) -> ApiError:
    return ApiError("unavailable", {"via": "core", "detail": str(e)})


class SshAccess:
    def __init__(self, kernel: Kernel, *, ports: Ports, events: Emitter | None = None) -> None:
        self._store: Final = Store(kernel)
        self._sshd: Final = ports.sshd
        self._settings: Final = ports.settings
        self._filter: Final = ports.filter
        self._events: Final[Emitter] = events if events is not None else LogEmitter()

    def _say(self, note: SshNote) -> None:
        """Слово такта — событием очереди администратору."""
        if note.what == "port_followed":
            # кто задал порт — владелец конфига sshd (у этого слова он есть всегда: без владельца
            # порт не следуют, а предупреждают)
            self._events.emit(ev.evt_firewall_ssh_port_followed, "server",
                              {"before": int(note.conf or 0), "after": int(note.listening or 0),
                               "owner": str(note.owner)})
        elif note.what == "port_locked":
            self._events.emit(ev.evt_firewall_ssh_port_locked, "",
                              {"listening": int(note.listening or 0), "conf": int(note.conf or 0)})
        else:
            self._events.emit(ev.evt_firewall_ssh_open_to_all, "", {"names": [str(n) for n in note.names]})

    # ── чтение ───────────────────────────────────────────────────────────────
    def port(self) -> PortFact:
        conf = self._settings.ssh_port()
        known = True
        try:
            ports = list(self._sshd.listening())
        except Refused:
            ports, known = [], False
        listening = conf if conf in ports else (ports[0] if ports else None)
        return PortFact(conf=conf, listening=listening, ports=ports,
                        drift=listening is not None and listening != conf, known=known)

    def owner(self) -> SshdOwner:
        try:
            return self._sshd.owner()
        except Refused as e:
            raise _unavailable(e) from None

    def port_busy(self, port: Port) -> str:
        try:
            return self._sshd.port_busy(port)
        except Refused as e:
            raise _unavailable(e) from None

    # ── смена порта ──────────────────────────────────────────────────────────
    # Порядок: сначала настройка — по её записи таблица открывает новый порт до
    # перезапуска sshd; sshd не принял — настройка возвращается, иначе фильтр
    # ждал бы порт, на котором sshd нет. Срока отката нет намеренно: идущие
    # сеансы перезапуск sshd не рвёт, а вернуть порт можно той же операцией.
    def port_change(self, port: Port) -> Port:
        old = self._settings.ssh_port()
        owner = self.owner()                       # не узнать владельца — не менять: «нет владельца» не факт
        if owner.kind:
            # другая программа перепишет конфиг при первой своей генерации, и порт вернётся
            listening: Port | None = None
            try:
                ports = self._sshd.listening()
                listening = ports[0] if ports else None
            except Refused:
                pass
            raise ApiError("failed", {"why": FOREIGN_OWNER, "kind": owner.kind, "where": owner.where,
                                      "listening": listening})
        # порт — и в данных отказа: слова «порт N уже …» рисует тот, кто показывает
        if port == old:
            raise ApiError("failed", {"why": SAME, "port": int(port)})
        busy = self.port_busy(port)
        if busy:
            raise ApiError("failed", {"why": BUSY, "by": busy, "port": int(port)})
        self._settings.ssh_port_put(port)
        try:
            self._sshd.port_put(port)
        except Refused as e:
            self._settings.ssh_port_put(old)
            raise ApiError("failed", {"why": SSHD, "detail": str(e)}) from None
        return old

    # ── такт ─────────────────────────────────────────────────────────────────
    def tick(self) -> list[SshNote]:
        return self.drift_tick() + self.open_tick()

    # ── прежнему слою в процессе (в договор не входит, на провод не идёт) ─────
    # Половины такта по отдельности: прежний планировщик зовёт их порознь, и
    # отказ одной не должен отнимать у другой её такт.
    def drift_tick(self) -> list[SshNote]:
        """Расхождение порта: чужой владелец — настройка следует за sshd, иначе
        предупреждение; раз на значение. Фильтр выключен — никакой порт не
        заперт, предупреждать не о чем."""
        fact = self.port()
        if not fact.known:
            return []                              # не узнать — не «расхождения нет»: отметку не снимаем
        if not fact.drift or not self._filter.enabled():
            with self._store.tx():
                self._store.drift_clear()
            return []
        assert fact.listening is not None
        with self._store.snapshot():
            seen = self._store.drift_seen()
        if seen == str(fact.listening):
            return []
        try:
            owner = self._sshd.owner()
        except Refused as e:
            # владелец решает, следовать или предупреждать: не узнали — скажем следующим тактом, отметку не ставим
            log.warning("firewall: владелец sshd_config не прочитан: %s", e)
            return []
        if owner.kind:
            with self._store.tx():
                self._store.drift_seen_put(fact.listening)
            self._settings.ssh_port_put(fact.listening)
            note = SshNote(what="port_followed", conf=fact.conf, listening=fact.listening, owner=owner.kind)
            self._say(note)                        # после записи настройки: слово говорит «последовал»
            return [note]
        note = SshNote(what="port_locked", conf=fact.conf, listening=fact.listening)
        with self._store.tx():
            self._store.drift_seen_put(fact.listening)
            self._say(note)
        return [note]

    def open_tick(self) -> list[SshNote]:
        """Фильтр включён, в списке только имена, ни одно не резолвится и
        прежних адресов нет — таблица открыла вход снаружи всем (запереть
        администратора хуже, чем открыть). Сказать раз на состав имён; адреса
        появились — отметку снять."""
        bad: tuple[str, ...] = ()
        if self._filter.enabled():
            got = self._filter.allowed()
            if got.allow and not got.allow4 and not got.allow6:
                bad = got.unresolved
        with self._store.snapshot():
            seen = self._store.open_seen()
        if not bad:
            if seen:
                with self._store.tx():
                    self._store.open_clear()
            return []
        key = ",".join(sorted(bad))
        if seen == key:
            return []
        note = SshNote(what="open_to_all", names=bad)
        with self._store.tx():
            self._store.open_seen_put(key)
            self._say(note)
        log.warning("firewall: ни одно имя списка SSH не резолвится (%s), прежних адресов нет — SSH снаружи открыт всем",
                    ", ".join(bad))
        return [note]
