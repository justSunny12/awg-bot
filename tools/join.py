#!/usr/bin/env python3
"""
tools/join.py — подключение шлюза к серверу AWG командой из его бота: зовёт установщик шлюза (`--join`), человек
эту команду руками не набирает.

    AWG_JOIN_TOKEN=<команда> python -m tools.join   сопряжение через агента (`gw.join.begin`) и ход до итога
    python -m tools.join --going                    номер идущего сопряжения (stdout), `new` или пусто

Токен — только окружением: argv виден в `ps` и в журнале sudo, а в выводе команды его нет. Линк по ключам токена,
запись сопряжения и сессию с сервером ведёт агент шлюза; команда печатает ход — рамку с кодом сверки, неверный код,
ход после кода, итог или отказ сервера словами. Закрыть терминал можно: подключение продолжится в агенте, код и
ход покажет `sudo awg-bot status`. Повтор той же команды линк не трогает — только ход (так решает `begin`), и строки
«линк поднят» нет: её печатает только начатое заново сопряжение.

`--going` — для установщика: номер печатается, пока сопряжение идёт или доведено (та же команда — без вопроса
«ключи будут заменены»). Сопряжения нет или сервер его закрыл: шлюз ещё ни разу не был подключён (администратора у него
нет — его назначает верный код) — `new`, и терять ему нечего; был — пусто.

Коды: 0 — шлюз подключён (у `--going` — ответ получен), 1 — отказ (агент, сервер, срок, линия выпусков, линк),
2 — не по форме, 3 — агент не принимает команды, 130 — прерван человеком (подключение идёт дальше в агенте).
"""
from __future__ import annotations

import os
import sys
import time
from datetime import datetime
from typing import Callable, Final, Mapping, cast

from awgbot.agent.gw.channel import api as chan_api
from awgbot.agent.gw.join import api as join_api
from awgbot.agent.gw.join.model import OPEN, Progress
from awgbot.agent.slots.model import JOIN_TRIES
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import Moment
from awgbot.render.moment import fmt_clock_ui, fmt_dt_ui
from tools import agentcli

USAGE: Final = "usage: AWG_JOIN_TOKEN=<команда подключения> python -m tools.join | python -m tools.join --going"
ENV: Final = "AWG_JOIN_TOKEN"
GOING_FLAG: Final = "--going"
NEW: Final = "new"                             # шлюз ещё не был подключён: спрашивать о прежних ключах не о чем
# фазы, в которых повтор той же команды линк не трогает (`gw.join` `begin.GOING`): из договора, не из тела соседа
GOING: Final = frozenset((*OPEN, "done"))
POLL_S: Final = 1.0
RC_INTERRUPTED: Final = 130
RULE: Final = "─" * 42
OP_BEGIN: Final = "gw.join.begin"
OP_PROGRESS: Final = "gw.join.progress"
OP_ADMIN: Final = "identity.admin"

_WHY: Final = {
    "code": "сервер AWG закрыл подключение: код не подтверждён трижды.\n"
            "Выпусти новую команду в боте сервера AWG и запусти её здесь",
    "cancel": "сервер AWG отменил подключение",
}
_GONE: Final = ("сервер AWG не отвечает по этой команде: она истекла, использована или отменена — выпусти новую в "
                "боте сервера AWG")
_DAMAGED: Final = "команда подключения повреждена — скопируй её из бота сервера AWG целиком"
_INTERRUPTED: Final = "[awg-bot] подключение продолжается в агенте; ход — sudo awg-bot status"
_LINKED: Final = "[awg-bot] получаю настройки шлюза: аплинк, обвязка…"
_DONE: Final = "[awg-bot] ✅ Готово: шлюз подключён."
_DONE_NAMED: Final = "[awg-bot] ✅ Готово: шлюз «{name}» подключён."
_LINK_UP: Final = "[awg-bot] линк до сервера AWG поднят по команде подключения — жду ответа…"


def host_now() -> datetime:
    return datetime.now().astimezone()                   # пояс хоста: срок команды человек сверяет со своими часами


def _p(text: str) -> None:
    print(text, flush=True)


def _err(text: str) -> None:
    print(f"[awg-bot:ОШИБКА] {text}", file=sys.stderr, flush=True)


def until_text(until: Moment | None, now: datetime) -> str:
    """Срок команды в поясе хоста: «13:07 (UTC+3)», не сегодня — с датой. Нет срока или не разобран — пусто."""
    if not until:
        return ""
    try:
        at = datetime.fromisoformat(str(until))
    except ValueError:
        return ""
    tz = now.tzinfo or at.tzinfo
    assert tz is not None                                # Moment — всегда со смещением
    at = at.astimezone(tz)
    if at.date() == now.astimezone(tz).date():
        return fmt_clock_ui(at, tz)
    return fmt_dt_ui(at, tz, now)


def _line(need: str) -> str:
    return (f"сервер AWG другой линии выпусков — нужен выпуск {need or '?'}: обнови сервер AWG либо выпусти команду "
            "на нём заново после обновления")


def _frame(code: str, until: str) -> None:
    _p(RULE)
    _p(f"  Код подтверждения:   {code}")
    _p("  Введи его в боте сервера AWG:")
    _p("  «✏️ Ввести код» в сообщении подключения")
    _p(RULE)
    _p(f"Жду до {until}. Закроешь терминал — подключение продолжится;" if until
       else "Закроешь терминал — подключение продолжится;")
    _p("код покажет sudo awg-bot status")


def _begin_refused(e: RemoteError, link: agentcli.Keyed) -> str:
    why = e.data.get("why")
    if e.name == "invalid" and why == "token":
        return _DAMAGED
    if e.name == "failed" and why == "expired":
        return _GONE
    if e.name == "failed" and why == "version":
        return _line(str(e.data.get("need") or ""))
    if e.name == "failed" and why == "link":
        lines = [ln for ln in str(e.data.get("detail") or "").splitlines() if ln.strip()]
        return "линк по команде подключения не поднялся: " + (lines[-1] if lines else "скрипт отказал")
    return agentcli.refusal(OP_BEGIN, e, host="шлюза", caller=link)


def _done(link: agentcli.Keyed) -> str:
    """Итог с именем слота, если его удалось узнать."""
    try:
        name = cast(chan_api.Api, agentcli.of(chan_api.Api, "gw.channel", link)).server().slot_name
    except RemoteError:
        name = ""
    return _DONE_NAMED.format(name=name) if name else _DONE


class _Follow:
    """Печать хода: каждая смена — один раз; одинаковые опросы подряд — ничего."""

    def __init__(self, link: agentcli.Keyed, now: Callable[[], datetime]) -> None:
        self._link = link
        self._now = now
        self._phase = ""
        self._code = ""
        self._left: int | None = None
        self._plumbing = False

    def step(self, got: Progress | None) -> int | None:
        """Код выхода, если ход кончился; иначе `None`."""
        if got is None:
            _err(_GONE)                                  # записи сопряжения больше нет — по этой команде ждать нечего
            return agentcli.RC_REFUSED
        if got.phase == "pairing":
            return self._pairing(got)
        if got.phase != self._phase:
            self._phase = got.phase
            if got.phase == "accepted":
                _p("[awg-bot] код подтверждён — ставлю постоянные ключи линка…")
            elif got.phase == "keyed":
                _p("[awg-bot] постоянные ключи приняты — ставлю обвязку шлюза (на свежем хосте — несколько минут)…")
            elif got.phase == "linked":
                _p(_LINKED)
        if got.phase == "keyed" and got.why == "plumbing" and not self._plumbing:
            self._plumbing = True
            _p(f"[awg-bot] обвязка не встала: {got.detail or '?'} — повторяю раз в минуту, пока не встанет")
        if got.phase == "done":
            _p(_done(self._link))
            return agentcli.RC_OK
        if got.phase == "refused":
            _err(_WHY.get(got.refused_why, _GONE))
            return agentcli.RC_REFUSED
        return None

    def _pairing(self, got: Progress) -> int | None:
        self._phase = "pairing"
        if got.why == "expired":
            _err(_GONE)
            return agentcli.RC_REFUSED
        if got.why == "version":
            _err(_line(got.need))
            return agentcli.RC_REFUSED
        if got.code and got.code != self._code:
            # новый код — шлюз переподключился и сервер дал новую пару: рамка снова, попытки — с её счёта
            self._code, self._left = got.code, got.tries_left
            _frame(got.code, until_text(got.until, self._now()))
        elif got.code and got.tries_left is not None and got.tries_left < (JOIN_TRIES if self._left is None
                                                                            else self._left):
            # до первого неверного кода агент числа попыток не знает (`None`): первое известное число — уже после
            # неверного, и оно меньше предела заявки
            self._left = got.tries_left
            _p(f"[awg-bot] код введён на сервере AWG неверно — осталось попыток: {got.tries_left}")
        return None


def _before(api: join_api.Api) -> Progress | None:
    """Сопряжение до `begin`: ответ `begin` не говорит, начал ли он новое, — тот же номер идущего говорит, что нет.
    Чтение отказало — как «не было»: строка о линке лишней будет, но ход не теряется."""
    try:
        return api.progress()
    except RemoteError:
        return None


def _join(link: agentcli.Keyed, token: str, sleep: Callable[[float], None], now: Callable[[], datetime]) -> int:
    api = cast(join_api.Api, agentcli.of(join_api.Api, "gw.join", link))
    was = _before(api)
    try:
        got: Progress | None = api.begin(token)
    except RemoteError as e:
        _err(_begin_refused(e, link))
        return agentcli.RC_REFUSED
    # повтор той же команды линк не трогал (4.2.0 тоже): строка о поднятом линке — только новому сопряжению
    if not (was is not None and was.phase in GOING and got is not None and got.id == was.id):
        _p(_LINK_UP)
    follow = _Follow(link, now)
    # срока после кода нет (как и раньше): ход кончается итогом либо отказом, а до кода — сроком команды в `why`
    while (rc := follow.step(got)) is None:
        sleep(POLL_S)
        try:
            got = api.progress()
        except RemoteError as e:
            _err(agentcli.refusal(OP_PROGRESS, e, host="шлюза", caller=link))
            return agentcli.RC_REFUSED
    return rc


def _going(link: agentcli.Keyed) -> int:
    op = OP_PROGRESS
    try:
        got = cast(join_api.Api, agentcli.of(join_api.Api, "gw.join", link)).progress()
        if got is not None and got.phase in GOING:
            print(got.id)
            return agentcli.RC_OK
        op = OP_ADMIN
        if agentcli.identity(link).admin() is None:
            print(NEW)
    except RemoteError as e:
        _err(agentcli.refusal(op, e, host="шлюза", caller=link))
        return agentcli.RC_REFUSED
    return agentcli.RC_OK


def main(argv: list[str] | None = None, *, caller: agentcli.Keyed | None = None,
         env: Mapping[str, str] | None = None, sleep: Callable[[float], None] = time.sleep,
         now: Callable[[], datetime] = host_now) -> int:
    """`caller` — связь с агентом (тесты); не названа — сокет агента. `env` — окружение (тесты); `sleep` и `now` —
    пауза опроса и часы показа срока."""
    args = list(sys.argv[1:] if argv is None else argv)
    going = args == [GOING_FLAG]
    token = "" if going else (os.environ if env is None else env).get(ENV, "").strip()
    if (args and not going) or (not going and not token):
        agentcli.say(USAGE)
        return agentcli.RC_USAGE
    try:
        link = caller if caller is not None else agentcli.connect()
        return _going(link) if going else _join(link, token, sleep, now)
    except agentcli.Absent as e:
        _err(agentcli.absent_text(e))
        return agentcli.RC_ABSENT
    except KeyboardInterrupt:
        if not going:
            _p(_INTERRUPTED)
        return RC_INTERRUPTED


if __name__ == "__main__":
    sys.exit(main())
