"""
tools/firewall_trial.py — часть `awg-bot firewall`: связь с агентом, кто
действует, слова отказов, вывод начала проверки входа, имена таблицы и срок
проверки по умолчанию.

Команда ходит к модулю файервола агента по его сокету (`tools/agentcli.py`) от
имени терминала: базу не открывает, таблицу не ставит, в Telegram не пишет —
сообщения о проверке входа шлёт процесс службы, который держит сокет. Отказ
агента приходит кодом договора; словами его делает команда (здесь), отказ
службы хоста — теми же словами, что в чате.
"""
from __future__ import annotations

import contextlib
import getpass
import os
import time
from typing import Any, Callable, Iterator, Mapping, cast

from awgbot.agent.firewall import api as fw_api
from awgbot.agent.firewall.model import ADMIN_SET, NOT_ACCEPTED, TRY_MAX, TRY_MIN, Trial
from awgbot.proto.client import remote
from awgbot.proto.errors import RemoteError
from awgbot.proto.transport.base import Caller, Result
from tools import agentcli

# с — сколько ждать агента перед проверкой входа: установщик зовёт мастер сразу после запуска службы.
# Срок — не меньше наихудшего старта до сокета. Служба поднимает сокет, как только открыта база, собраны
# сервисы и агент и у терминала есть роль, — до первого запроса к Bot API: запросов к Telegram до сокета
# ноль, и от Telegram срок не зависит. Расчёт: открытие базы, шаги схемы, сборка и отпечаток поставки на
# слабом хосте — до 60 с (прежний срок ожидания целиком); запас — два запроса к Bot API по наихудшему
# сроку, если какой-то шаг старта окажется раньше сокета: две неудачные попытки соединения по 5 с с паузой
# 0,5 с и сам запрос 10 с — 21 с на запрос. 60 + 2 × 21 = 102 — с запасом 120
READY_WAIT = 120
PAUSE = 1.0
CONFIRM_COMMAND = "awg-bot firewall confirm"
# имена для слов — те же, что у службы хоста и агента (сверяет тест): команде их не у кого спросить
TABLE = "inet awg_bot_guard"
RULES_FILE = "/etc/nftables.d/awg-bot-guard.nft"
SECONDS = 180                    # с — срок проверки входа, если не назван
FACTS = "facts"                  # операция в отказе: таблица не собралась по фактам хоста (слова — в detail)


class Fail(Exception):
    """Отказ словами — строкой «[ОШИБКА] …» и кодом 1."""


def who() -> str:
    """Кто действует из терминала (начал проверку входа, откатил её, выключил
    фильтр) — для слов итога: под sudo — тот, кто вошёл, а не root."""
    return (os.environ.get("SUDO_USER") or getpass.getuser())[:32]


class _Named:
    """Вызывающая сторона, которая помнит последнюю операцию — её имя стоит в словах отказа."""

    def __init__(self, inner: Caller, link: "Link") -> None:
        self._inner = inner
        self._link = link

    @property
    def via(self) -> str:
        return self._inner.via

    def call(self, method: str, params: Mapping[str, Any] | None = None, **kw: Any) -> Result:
        self._link.op = method
        return self._inner.call(method, params, **kw)


class Link:
    """Связь команды с агентом. Соединение — при первом вызове; `ready` ещё и
    ждёт агента, если он не слушает. `op` — последняя позванная операция."""

    def __init__(self, caller: agentcli.Keyed | None = None, *,
                 connect: Callable[[], agentcli.Keyed] | None = None, wait: float | None = None) -> None:
        self._caller = caller
        self._connect = connect if connect is not None else agentcli.connect
        self._wait = READY_WAIT if wait is None else wait
        self._api: fw_api.Api | None = None
        self._keyed: agentcli.Keyed | None = None
        self.op = "firewall"

    def fw(self) -> fw_api.Api:
        """Договор модуля файервола у агента. Агент не принимает команды — `Absent`."""
        if self._api is None:
            caller = self._caller if self._caller is not None else self._connect()
            self._keyed = caller
            self._api = cast(fw_api.Api, remote(cast("type[Any]", fw_api.Api), "firewall", _Named(caller, self),
                                                actor=lambda: agentcli.ACTOR))
        return self._api

    @contextlib.contextmanager
    def impatient(self) -> Iterator[None]:
        """Вызовы внутри — без повтора после срока ответа (`Keyed.impatient`); связи ещё нет — как есть."""
        keyed = self._keyed
        if keyed is None:
            yield
            return
        with keyed.impatient():
            yield

    def ready(self) -> fw_api.Api:
        """То же, дождавшись агента (не дольше `READY_WAIT`): служба могла стартовать
        только что. Готовность — ответ на чтение идущей проверки."""
        deadline = time.monotonic() + self._wait
        said = False
        while True:
            try:
                api = self.fw()
                api.trial()
                return api
            except agentcli.Absent as e:
                self._api = None
                if e.sent or time.monotonic() >= deadline:
                    raise
                if not said:
                    print(waiting())
                    said = True
                time.sleep(PAUSE)


def waiting() -> str:
    return f"жду запуска службы {agentcli.SERVICE}…"


def off_hung() -> str:
    """Аварийное выключение: служба приняла запрос и не ответила в срок — повторять его ей
    бесполезно, а рычаг без службы при живом процессе не срабатывает: что делать человеку."""
    return (f"служба {agentcli.SERVICE} приняла команду и не ответила в срок — снят ли фильтр, неизвестно. "
            f"Останови службу (systemctl stop {agentcli.SERVICE}) и повтори awg-bot firewall off: "
            "без службы фильтр снимет сама команда")


# ── слова ───────────────────────────────────────────────────────────────────

def _plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return one
    return few if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else many


def span(seconds: int) -> str:
    """Срок словами в винительном падеже («через …»): «3 минуты»; не целое число
    минут — секундами («90 секунд»). Тот же счёт, что в сообщении о проверке в чате."""
    s = max(1, int(seconds))
    if s % 60:
        return f"{s} {_plural(s, 'секунду', 'секунды', 'секунд')}"
    n = s // 60
    return f"{n} {_plural(n, 'минуту', 'минуты', 'минут')}"


# операция службы хоста → что не вышло
_WHAT = {
    "host_put": "таблица файервола",
    "host_try": "пробная таблица файервола",
    "host_try_end": "снятие пробы файервола",
    "host_state": "состояние файервола",
    "host_set": f"набор {ADMIN_SET}",
}
# вид и причина отказа службы хоста → почему; имена её кодов до человека не доходят
_WHY = {
    ("unavailable", None): "служба хоста не отвечает",
    ("busy", None): "служба хоста занята",
    ("invalid", "no_accepted"): "принятой таблицы ещё нет — её ставит бот при запуске",
    ("invalid", "range"): f"срок проверки — от {TRY_MIN} до {TRY_MAX} секунд",
    ("invalid", "shape"): "значение настроек файервола не по форме (подробности — в журнале awg-core)",
    ("invalid", "unknown"): "такого набора в таблице нет",
}
_ARGUMENT = "argument"           # причина: аргумент не по договору — до службы хоста не дошёл


def core_words(op: str, code: str, why: str = "", detail: str = "") -> str:
    """Отказ службы хоста словами: что не вышло (по её операции) и почему; `detail` —
    её слова (команда и хвост вывода)."""
    what = _WHAT.get(op, _WHAT["host_put"])
    if why == _ARGUMENT:
        return f"{what}: {detail}"
    said = _WHY.get((code, why or None)) or _WHY.get((code, None))
    text = f"{what}: {said}" if said else f"{what}: служба хоста отказала ({code}{', ' + why if why else ''})"
    return text + (f" — {detail}" if detail else "")


def _s(data: Mapping[str, Any], key: str) -> str:
    return str(data.get(key) or "")


def words(e: RemoteError, op: str = "firewall") -> str:
    """Отказ агента на операцию `op` словами. Служба хоста не ответила или (в
    подтверждении) не приняла таблицу — что не вышло и почему; прочее — код и
    причина, как пришли."""
    d = e.data
    if e.name == "unavailable" and d.get("via") == "core" and d.get("op") == FACTS:
        return _s(d, "detail")                           # слова уже сложил прежний слой — те же, что при своей сборке
    if e.name == "unavailable" and d.get("via") == "core":
        return core_words(_s(d, "op"), _s(d, "code"), _s(d, "why"), _s(d, "detail"))
    if e.name == "failed" and d.get("why") == NOT_ACCEPTED:
        return core_words(_s(d, "op"), _s(d, "code"), _s(d, "host_why"), _s(d, "detail"))
    return agentcli.refusal(op, e, host=agentcli.where())


def refused(e: RemoteError, why: str) -> bool:
    """Предметный отказ модуля с этой причиной."""
    return e.name == "failed" and e.data.get("why") == why


def started(trial: Trial) -> None:
    """Проверка входа началась: срок, как подтвердить и откатить; кнопки в чате — если
    сообщение туда ушло."""
    print(f"\n⏱ Проверка входа: {span(trial.seconds)}. Проверь вход НОВЫМ подключением.")
    print(f"   Проходит — подтверди:  {CONFIRM_COMMAND}")
    print("   Откатить сейчас:      awg-bot firewall rollback")
    if trial.msg:
        print("   То же — кнопками под сообщением в чате бота.")
    else:
        print("   (сообщение в чат не ушло — бот ещё не отвечает?)")
    print("Не подтвердишь — по сроку вернётся прежнее; в настройках до подтверждения ничего не меняется.")
