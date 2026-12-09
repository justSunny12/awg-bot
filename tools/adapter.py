"""
tools/adapter.py — `awg-bot reconfigure --bot` и шаг установки «Бот Telegram»: токен бота.

  put          спросить токен бота в терминале и отдать агенту
  put --keep   файл токена уже на месте (установка поверх сохранённых настроек):
               сначала спросить, оставить ли его; да — бот поднимается на нём

Токен вводится без эха и только с терминала SSH-сессии: в аргументах команды, в
окружении, в журналах и в выводе его нет. Проверяет его сам бот — называет себя
у Telegram на новом токене; не назвал — прежний токен остаётся на месте.
Токен не по форме или не принят Telegram — спрашивается снова; Telegram не
ответил — повторить с тем же токеном или прервать. Без принятого токена шаг не
кончается: код возврата не 0 (4 — не ответила служба хоста).
"""
from __future__ import annotations

# Токен пишет только агент (`channels.telegram.adapter_put`, файл части бота кладёт служба хоста): команда базу и
# файлы не открывает и в Telegram не ходит. Ввод — с управляющего терминала, а не со stdin: установка идёт и
# как `curl … | sudo bash`, тогда stdin — труба, а человек — за терминалом.

import getpass
import io
import sys
from typing import Any, Final, Protocol, TextIO, cast

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.channels.telegram.model import NO_FILE, TOKEN, Adapter
from awgbot.proto.client import remote
from awgbot.proto.errors import RemoteError
from awgbot.proto.transport.base import Caller
from awgbot.proto.types import bot_token
from tools import agentcli

USAGE: Final = "usage: awg-bot reconfigure --bot"
OP: Final = "channels.telegram.adapter_put"
OP_KEEP: Final = "channels.telegram.adapter_on"
TTY: Final = "/dev/tty"
RC_CORE: Final = 4                     # служба хоста не ответила: дело не в токене — установщик говорит, где смотреть

ASK: Final = "Токен бота (от @BotFather, ввод не отображается):"
KEEP: Final = "Бот уже задан — оставить? [Y/n]:"
AGAIN: Final = "Повторить с тем же токеном? [Y/n]:"
CHECKING: Final = "проверяю токен: бот называет себя у Telegram (до минуты)…"
KEEP_NONE: Final = "сохранённый токен бота не годится — нужен новый"
NO_TTY: Final = ("токен бота вводится только в терминале — запусти в SSH-сессии: "
                 "sudo awg-bot reconfigure --bot")
EMPTY: Final = "токен не введён — без него бот не запустится"
SHAPE: Final = "это не токен бота: он выглядит как 123456789:AAE… — скопируй его из @BotFather целиком"
REFUSED: Final = "Telegram этот токен не принял — проверь его в @BotFather (/mybots → API Token)"
UNREACHABLE: Final = "Telegram не ответил или бот не назвал себя за срок — токен не проверен"
NOT_SET: Final = "токен не сменён"

_YES: Final = frozenset({"", "y", "yes", "д", "да"})


class Tty(Protocol):
    """Терминал человека: `secret` — ввод без эха, `line` — ответ на вопрос. Конец ввода — `EOFError`."""

    def secret(self, prompt: str) -> str: ...

    def line(self, prompt: str) -> str: ...


class _DevTty:
    def __init__(self, f: TextIO) -> None:
        self._f = f

    def secret(self, prompt: str) -> str:
        return getpass.getpass(prompt + " ")

    def line(self, prompt: str) -> str:
        self._f.write(prompt + " ")
        self._f.flush()
        got = self._f.readline()
        if not got:
            raise EOFError
        return got.strip()

    def close(self) -> None:
        self._f.close()


def open_tty() -> Tty | None:
    """Управляющий терминал; нет его (труба без терминала, сценарий) — `None`."""
    try:
        # без буфера: буферное открытие на чтение и запись требует перемотки, а терминал не перематывается —
        # `open(TTY, "r+")` на нём падает всегда, и шаг считал бы, что терминала нет
        f = io.TextIOWrapper(io.FileIO(TTY, "r+"), encoding="utf-8", write_through=True)
    except OSError:
        return None
    return _DevTty(f)


def telegram(caller: Caller) -> telegram_api.Api:
    """Договор модуля канала Telegram у агента — от имени терминала."""
    return cast(telegram_api.Api, remote(cast("type[Any]", telegram_api.Api), "channels.telegram", caller,
                                         actor=lambda: agentcli.ACTOR))


def _check(e: RemoteError) -> str:
    """Чем не прошёл токен (`shape`, `refused`, `unreachable`); не отказ токена — пусто."""
    if e.name == "failed" and e.data.get("why") == TOKEN:
        return str(e.data.get("check") or "unreachable")
    return ""


def accepted(a: Adapter) -> str:
    if a.handle:
        return f"Токен принят: бот @{a.handle}" + (f" ({a.name})" if a.name else "")
    return "Токен принят"


def _failed(op: str, e: RemoteError, link: Caller) -> int:
    """Отказ не о токене — словами; служба хоста не ответила — свой код."""
    agentcli.say(agentcli.refusal(op, e, caller=link))
    if e.name == "unavailable" and e.data.get("via") == "core":
        return RC_CORE
    return agentcli.RC_REFUSED


def _keep(tg: telegram_api.Api, tty: Tty, link: Caller) -> int | None:
    """Файл токена на месте: оставить — бот поднимается на нём без смены. `None` — дальше ввод нового."""
    if tty.line(KEEP).lower() not in _YES:
        return None
    while True:
        agentcli.say(CHECKING)
        try:
            got = tg.adapter_on()
        except RemoteError as e:
            check = _check(e)
            if e.name == "failed" and e.data.get("why") == NO_FILE:
                agentcli.say(KEEP_NONE)
                return None
            if check in ("shape", "refused"):
                agentcli.say(REFUSED)
                return None
            if check:
                agentcli.say(UNREACHABLE)
                if tty.line(AGAIN).lower() in _YES:
                    continue
                agentcli.say(NOT_SET)
                return agentcli.RC_REFUSED
            return _failed(OP_KEEP, e, link)
        print(accepted(got))
        return agentcli.RC_OK


def _put(tg: telegram_api.Api, tty: Tty, link: Caller) -> int:
    token = ""
    while True:
        if not token:
            token = tty.secret(ASK).strip()
            if not token:
                agentcli.say(EMPTY)
                continue
            if not bot_token(token):   # не по форме — без «проверяю токен» и вызова
                agentcli.say(SHAPE)
                token = ""
                continue
        agentcli.say(CHECKING)
        try:
            got = tg.adapter_put(token)
        except ValueError:
            # короче или длиннее токена кодек вызова не пропускает ещё до агента: тот же отказ формы
            agentcli.say(SHAPE)
            token = ""
            continue
        except RemoteError as e:
            check = _check(e)
            if check in ("shape", "refused"):
                agentcli.say(SHAPE if check == "shape" else REFUSED)
                token = ""
                continue
            if check:
                agentcli.say(UNREACHABLE)
                if tty.line(AGAIN).lower() in _YES:
                    continue
                agentcli.say(NOT_SET)
                return agentcli.RC_REFUSED
            return _failed(OP, e, link)
        print(accepted(got))
        return agentcli.RC_OK


def main(argv: list[str] | None = None, *, caller: agentcli.Keyed | None = None, tty: Tty | None = None) -> int:
    """`caller` — связь с агентом, `tty` — терминал (тесты); не названы — сокет агента и /dev/tty."""
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] in ("-h", "--help", "help"):
        print(__doc__.strip())
        return agentcli.RC_OK
    if args not in (["put"], ["put", "--keep"]):
        agentcli.say(USAGE)
        return agentcli.RC_USAGE
    term = tty if tty is not None else open_tty()
    if term is None:
        agentcli.say(NO_TTY)
        return agentcli.RC_REFUSED
    try:
        link = caller if caller is not None else agentcli.connect()
        tg = telegram(link)
        kept = _keep(tg, term, link) if args[1:] == ["--keep"] else None
        return kept if kept is not None else _put(tg, term, link)
    except agentcli.Absent as e:
        agentcli.say(agentcli.absent_text(e))
        return agentcli.RC_ABSENT
    except (EOFError, KeyboardInterrupt):
        agentcli.say("\n" + NOT_SET)
        return agentcli.RC_REFUSED
    finally:
        if tty is None and isinstance(term, _DevTty):     # открыл сам — сам и закрывает
            term.close()


if __name__ == "__main__":
    sys.exit(main())
