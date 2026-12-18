"""
tools/agentcli.py — общее у инструментов терминала, которые зовут агента по его
сокету: аварийных команд `awg-bot admin`, `firewall`, `status`, `first-device`, `restore`,
сверки выпуска в `gw-kit`, `repair` на шлюзе и токена бота шагом установки
сервера (`tools/adapter.py`).

Команда не открывает базу сама: операцию исполняет процесс службы теми же
объектами модулей, что и вызовы бота. Сокет пускает только root, актор у
терминала один — `cli:root`; что ему можно, решает политика прав агента.

Повтор после обрыва. Каждое действие команды идёт под своим ключом
идемпотентности (ключ команды и номер действия в ней). Оборвалось соединение
после отправки или вышел срок ответа — исход неизвестен, и действие
повторяется под тем же ключом: исполненное агент второй раз не исполняет, а
отдаёт прежний исход (его он помнит и после перезапуска). Не ушедший запрос и
отказ соединения пережидает `Patient` — так же, как вызовы агента к службе
хоста.

Агент останавливается (`unavailable{why: closing}`) — то же, что агента нет:
новых вызовов он не берёт и этот не исполнял, а ждать его внутри команды
незачем — `Absent` сразу, без повтора, код 3 у каждого инструмента. Ушёл ли
до этого запрос по сроку ответа — исход прежней попытки неизвестен (`sent`).

Отказ, который агент передал от службы хоста (`unavailable{via: core}`), — ответ
агента, а не его отсутствие: тот же вид и те же причины транспорта (`connect`,
`io`…) говорят о связи агента со службой хоста, не о связи терминала с агентом.
Такой отказ не повторяется и не становится `Absent`: код 1, слова — о службе
хоста (`core_gone`).
"""
from __future__ import annotations

import contextlib
import os
import secrets
import socket
import sys
import time
from typing import Any, Callable, Final, Iterator, Mapping, Sequence, TextIO, cast

from awgbot.agent.access.model import ROLE
from awgbot.agent.gw.mon import api as mon_api
from awgbot.agent.identity import api as identity_api
from awgbot.agent.kernel.host.errors import GONE
from awgbot.agent.serve import CLOSING
from awgbot.common import timeouts
from awgbot.proto.client import remote
from awgbot.proto.errors import RemoteError
from awgbot.proto.transport.base import Caller, Result
from awgbot.proto.transport.local import AGENT_SOCK as SOCK
from awgbot.proto.transport.patient import Patient
from awgbot.proto.transport.sync import SyncClient

ACTOR: Final = "cli:root"
PART: Final = "cli"
VIA: Final = "agent"
SERVICE: Final = "awg-agent"                   # юнит процесса, который держит сокет агента
CORE_SERVICE: Final = "awg-core"               # юнит службы хоста: к ней ходит агент, не терминал
CORE_SILENT: Final = "служба хоста не отвечает"
DL_MS: Final = int(timeouts.LOCAL_CALL_MAX * 1000)   # класса операции инструмент не знает: ждёт самый длинный
RETRIES: Final = 3                             # повторов действия с неизвестным исходом под тем же ключом
BUSY_WAIT: Final = 1.0                         # с — пауза перед повтором, пока прежний запрос с ключом ещё исполняется

RC_OK: Final = 0
RC_REFUSED: Final = 1                          # агент отказал (права, аргументы, предметная причина)
RC_USAGE: Final = 2
RC_ABSENT: Final = 3                           # агент не принимает команды: не запущен, не отвечает или останавливается

_NOT_RUN: Final = frozenset({"connect", "unsent", "absent"})


class Absent(Exception):
    """Агент не принимает команды: сокета нет, соединение не принято или агент останавливается (`closing`).
    `sent` — до этого запрос уже уходил и оборвался без ответа: исход его неизвестен."""

    def __init__(self, path: str, missing: bool, sent: bool = False, closing: bool = False) -> None:
        super().__init__(path)
        self.path: Final = path
        self.missing: Final = missing
        self.sent: Final = sent
        self.closing: Final = closing


def absent_text(e: Absent) -> str:
    if e.sent:
        return (f"связь со службой {SERVICE} оборвалась после отправки — исполнено действие или нет, "
                f"неизвестно. Проверь результат, прежде чем повторять; служба: systemctl status {SERVICE}")
    if e.closing:
        return f"служба {SERVICE} останавливается и команд не принимает — проверь: systemctl status {SERVICE}"
    if e.missing:
        return (f"служба {SERVICE} не принимает команды: сокета {e.path} нет — служба не запущена "
                f"или ещё стартует. Проверь: systemctl status {SERVICE}")
    return (f"служба {SERVICE} не отвечает на сокете {e.path} — проверь: systemctl status {SERVICE}, "
            f"журнал: journalctl -u {SERVICE} -e")


class Keyed:
    """Вызывающая сторона одной команды: у каждого вызова свой ключ
    идемпотентности (`<ключ команды>.<номер>`), повтор с неизвестным исходом —
    под тем же ключом. Отказ соединения и остановка агента — `Absent`."""

    def __init__(self, inner: Caller, path: str, *, key: str | None = None,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self._inner: Final = inner
        self._path: Final = path
        self._sleep: Final = sleep
        self.key: Final = key or f"cli-{secrets.token_hex(8)}"
        self._n = 0
        self._patient = True

    @property
    def via(self) -> str:
        return self._inner.via

    @contextlib.contextmanager
    def impatient(self) -> Iterator[None]:
        """Вызовы внутри — без повтора после срока ответа: агент принял запрос и молчит, и
        ждать его ещё несколько сроков бесполезно, когда человеку надо действовать самому
        (аварийное выключение фильтра). Обрыв после отправки по-прежнему повторяется."""
        before, self._patient = self._patient, False
        try:
            yield
        finally:
            self._patient = before

    def call(self, method: str, params: Mapping[str, Any] | None = None, *, actor: str | None = None,
             idem: str | None = None, dl: int | None = None, fds: Sequence[int] = ()) -> Result:
        self._n += 1
        key = idem or f"{self.key}.{self._n}"
        tries = 0
        while True:
            try:
                return self._inner.call(method, params, actor=actor or ACTOR, idem=key, dl=dl or DL_MS, fds=fds)
            except RemoteError as e:
                why = e.data.get("why")
                if e.data.get("via") == "core":
                    # агент ответил: не ответила ему служба хоста — ни повтор, ни «агента нет» тут не правда
                    raise
                if e.name == "unavailable" and why == CLOSING:
                    # повтор под тем же ключом застал бы тот же отказ: останавливающийся агент новых вызовов не берёт
                    raise Absent(self._path, missing=False, sent=tries > 0, closing=True) from None
                if e.name == "unavailable" and why in _NOT_RUN:
                    raise Absent(self._path, missing=not os.path.exists(self._path), sent=tries > 0) from None
                unknown = e.name == "timeout" or (e.name == "unavailable" and why == "io")
                if not (unknown or (e.name == "busy" and e.data.get("retry"))) or tries >= RETRIES:
                    raise
                if e.name == "timeout" and not self._patient:
                    raise
                tries += 1
                if not unknown:
                    self._sleep(BUSY_WAIT)


def connect(path: str = SOCK, *, key: str | None = None, sleep: Callable[[float], None] = time.sleep,
            clock: Callable[[], float] = time.monotonic) -> Keyed:
    """Вызывающая сторона к агенту. Сокета нет — `Absent` сразу: ждать нечего,
    служба его не поднимала (а пока она перезапускается, `Patient` переждёт
    отказ соединения)."""
    if not os.path.exists(path):
        raise Absent(path, missing=True)
    inner = Patient(SyncClient(path, part=PART, via=VIA), clock=clock, sleep=sleep)
    return Keyed(inner, path, key=key, sleep=sleep)


def _remote(api: object, module: str, caller: Caller) -> Any:
    # договор — Protocol: mypy не пускает его туда, где ждут конкретный класс
    return remote(cast("type[Any]", api), module, caller, actor=lambda: ACTOR)


def of(api: object, module: str, caller: Caller) -> Any:
    """Договор модуля `module` у агента — от имени терминала (тип ответа называет вызывающий)."""
    return _remote(api, module, caller)


def identity(caller: Caller) -> identity_api.Api:
    """Договор модуля identity у агента — от имени терминала."""
    return cast(identity_api.Api, _remote(identity_api.Api, "identity", caller))


def mon(caller: Caller) -> mon_api.Api:
    """Договор монитора шлюза у агента шлюза — от имени терминала."""
    return cast(mon_api.Api, _remote(mon_api.Api, "gw.mon", caller))


# ── отказы словами ───────────────────────────────────────────────────────────

def core_gone(e: RemoteError) -> bool:
    """Отказ агента «служба хоста не отвечает»: агент до неё не достучался (её нет на сокете, соединение не
    принято или оборвалось). Отказ живой службы хоста (её код, сбой) — не он."""
    d = e.data
    return e.name == "unavailable" and d.get("via") == "core" and d.get("code") == "unavailable" \
        and d.get("why") in GONE


def refusal(op: str, e: RemoteError, *, host: str = "сервера", caller: Caller | None = None) -> str:
    """Отказ агента одной строкой: код и причина — как пришли (их и ищут в журнале).
    `host` — чей терминал: «сервера» или «шлюза». `caller` — связь той же команды с агентом: отказ
    ролью до назначения администратора называет, как его назначить (агент спрошен, назначен ли)."""
    why = e.data.get("why")
    if e.name == "denied" and why == ROLE and caller is not None and _unclaimed(caller):
        return f"{op}: {unclaimed_hint(where() == 'шлюза')}"
    if e.name == "denied":
        return f"{op}: терминалу {host} нельзя ({why or 'denied'})"
    if e.name == "unknown_op":
        return f"{op}: такой операции у агента нет или терминалу она закрыта"
    if e.name == "failed" and why == "shown_once":
        return (f"{op}: секрет уже был выпущен этой командой, но ответ до терминала не дошёл — показать его "
                "снова нельзя. Запусти команду заново: код администратора выпустится новый (прежний погаснет)")
    if e.name == "invalid":
        return f"{op}: аргумент {e.data.get('path', '$')} не по форме ({why or 'invalid'})"
    if e.name == "failed" and why == "interrupted":
        return (f"{op}: служба перезапустилась посреди действия — исполнено оно или нет, неизвестно. "
                "Проверь результат, прежде чем повторять")
    if e.name == "timeout":
        return f"{op}: ответа нет в срок — исход неизвестен, проверь результат"
    if e.name == "busy" and e.data.get("retry"):
        return f"{op}: прежний запрос этой команды ещё исполняется — исход неизвестен, проверь результат позже"
    if core_gone(e):
        return f"{op}: {CORE_SILENT} — проверь: systemctl status {CORE_SERVICE}"
    if e.name == "unavailable" and e.data.get("via") == "core":
        return f"{op}: служба хоста не ответила ({e.data.get('code') or 'unavailable'})"
    tail = f" ({why})" if why else ""
    return f"{op}: отказ {e.name}{tail}"


def unclaimed_hint(gateway: bool) -> str:
    """Администратора ещё нет — как его назначить. Администратора шлюза назначает его подключение с сервера AWG:
    кода с терминала шлюза для этого нет."""
    if gateway:
        return ("администратор ещё не назначен — его назначает подключение шлюза из бота сервера AWG "
                "(«🛰 Шлюзы» → «🛰 Подключить шлюз»)")
    return "администратор ещё не назначен — код: sudo awg-bot admin code"


def _unclaimed(caller: Caller) -> bool:
    """Администратора ещё нет (`identity.admin` терминалу открыт и до назначения). Не узнать — ложь: слова
    отказа остаются прежними, а не выдумывают причину."""
    try:
        return identity(caller).admin() is None
    except (Absent, RemoteError):
        return False


def where() -> str:
    """Чей терминал — для слов отказа: «шлюза» на установке роли шлюза, иначе «сервера».
    Роль не узнать (файла окружения службы хоста нет или он не прочёлся) — «сервера», как было до шлюза."""
    try:
        from awgbot.common import config
        return "шлюза" if config.role() == "gateway" else "сервера"
    except Exception:                                    # noqa: BLE001 — слово отказа не роняет команду
        return "сервера"


def install_role() -> str:
    """Роль установки (`server`, `gateway`) из файла окружения службы хоста. Не узнать — пустая строка: команда
    ведёт себя как на сервере, как и слова отказа (`where`)."""
    try:
        from awgbot.common import config
        return config.role()
    except Exception:                                    # noqa: BLE001 — роль не узнать, это не повод падать
        return ""


def say(text: str, out: TextIO | None = None) -> None:
    print(text, file=out if out is not None else sys.stderr)


# ── подтверждение в терминале ────────────────────────────────────────────────

def hostname() -> str:
    return socket.gethostname()


def terminal(stdin: TextIO | None = None) -> bool:
    src = stdin if stdin is not None else sys.stdin
    try:
        return bool(src.isatty())
    except (AttributeError, ValueError):
        return False


def typed(prompt: str, stdin: TextIO | None = None) -> str:
    """Набранное человеком в ответ на приглашение (без перевода строки); конец ввода — пусто.
    Приглашение — в stderr, как у `read -p`: stdout команды остаётся её выводом."""
    src = stdin if stdin is not None else sys.stdin
    sys.stderr.write(prompt + " ")
    sys.stderr.flush()
    line = src.readline()
    return line.rstrip("\r\n").strip()
