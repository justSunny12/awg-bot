"""
tools/status.py — строки агента в `awg-bot status`: назначен ли администратор, версия агента и канал.

  сервер   бот: включён ли адаптер Telegram и его имя
  шлюз     подключение командой, пока оно идёт (код сверки и срок — и до назначения администратора); связь с
           сервером AWG, чья сторона должна обновиться; что сервер сказал о себе; бот шлюза и его связь с Telegram

Строки частей (юниты, версия поставки) печатает обёртка `awg-bot.sh` — до этой команды и без
агента. Коды: 0 — агент ответил, 1 — не узнать, назначен ли администратор, 2 — не по форме,
3 — служба не принимает команды.

`--joined` — для обёртки (конец перенастройки шлюза): одно чтение «администратор есть», без вывода.
Коды: 0 — есть, 1 — нет, 2 — не узнать (отказ чтения), 3 — служба не принимает команды.
"""
from __future__ import annotations

# Команда только читает: зовёт агента по его сокету от имени терминала (`tools/agentcli.py`), базу не открывает.
# Отказ одного чтения — строка «не узнать» на месте факта, а не отрицательный факт: «бот не настроен» при
# неответившем модуле отправил бы человека менять токен, который в порядке.

import sys
from datetime import datetime
from typing import Callable, Final, cast

from awgbot.agent.channels.telegram import api as tg_api
from awgbot.agent.gw.channel import api as chan_api
from awgbot.agent.gw.join import api as join_api
from awgbot.agent.gw.join.model import CONFIRMED
from awgbot.agent.updates import api as updates_api
from awgbot.proto.errors import RemoteError
from tools import agentcli
from tools import join as join_cli

USAGE: Final = "usage: awg-bot status"
GATEWAY: Final = "gateway"
JOINED: Final = "--joined"
# коды `--joined`: «нет» и «не узнать» — разные исходы, обёртка говорит «не подключён» только на первом
RC_ADMIN: Final = 0
RC_NO_ADMIN: Final = 1
RC_ADMIN_UNKNOWN: Final = 2


def _unknown(label: str, op: str, e: RemoteError, link: agentcli.Keyed, gateway: bool) -> str:
    if agentcli.core_gone(e):
        return f"{label}: не узнать — {agentcli.CORE_SILENT}"
    return f"{label}: не узнать — {agentcli.refusal(op, e, host='шлюза' if gateway else 'сервера', caller=link)}"


def _version(link: agentcli.Keyed, tree: str, gateway: bool) -> None:
    """Версия агента — только если расходится с поставкой: совпадающую обёртка уже напечатала."""
    try:
        got = cast(updates_api.Api, agentcli.of(updates_api.Api, "updates", link)).installed().version
    except RemoteError as e:
        print(_unknown("версия агента", "updates.installed", e, link, gateway))
        return
    if tree and got != tree:
        print(f"версия агента: {got}, в поставке — {tree}")


def _bot(link: agentcli.Keyed) -> None:
    try:
        a = cast(tg_api.Api, agentcli.of(tg_api.Api, "channels.telegram", link)).adapter()
    except RemoteError as e:
        print(_unknown("бот", "channels.telegram.adapter", e, link, False))
        return
    if not a.on:
        print("бот: не настроен — токен: sudo awg-bot reconfigure --bot")
    elif a.handle:
        print(f"бот: включён, @{a.handle}")
    else:
        print("бот: включён, имя ещё не известно")


def _gw_bot(link: agentcli.Keyed) -> None:
    """Бот шлюза — последним словом бота о Telegram (`Adapter.heard`): «не узнать» — своей строкой, не «не отвечает».
    Токен положен, Telegram его не принял, а прежнего не было (адаптер выключен) — строка отказа, а не «не задан»:
    задавать новый — там же, где отвергнутый."""
    label = "бот шлюза"
    try:
        a = cast(tg_api.Api, agentcli.of(tg_api.Api, "channels.telegram", link)).adapter()
    except RemoteError as e:
        print(_unknown(label, "channels.telegram.adapter", e, link, True))
        return
    if a.heard == "refused" or (a.refused and not a.on):
        print(f"{label}: Telegram не принял токен — новый токен вводят в боте сервера AWG: "
              "«🔧 Сервис» → «🤖 Токен бота»")
    elif not a.on:
        print(f"{label}: не задан — его задают в боте сервера AWG")
    elif a.heard == "ok":
        print(f"{label}: @{a.handle}, на связи с Telegram" if a.handle else
              f"{label}: на связи с Telegram, имя ещё не известно")
    elif a.heard == "unreachable":
        print(f"{label}: Telegram не отвечает — проверь аплинк шлюза: Telegram идёт через него")
    else:
        print(f"{label}: связь с Telegram не узнать — бот не на связи с агентом")


def _channel(link: agentcli.Keyed) -> None:
    chan = cast(chan_api.Api, agentcli.of(chan_api.Api, "gw.channel", link))
    try:
        st = chan.state()
    except RemoteError as e:
        print(_unknown("связь с сервером AWG", "gw.channel.state", e, link, True))
    else:
        print("связь с сервером AWG: " + ("есть" if st.online else "нет"))
        if st.need is not None:
            who = "этот шлюз" if st.need_here else "сервер AWG"
            print(f"линии выпусков разошлись — обновить {who} до {st.need}")
    try:
        srv = chan.server()
    except RemoteError as e:
        print(_unknown("сервер AWG", "gw.channel.server", e, link, True))
        return
    if srv.role is None:
        print("сервер AWG: ещё не говорил о себе")
        return
    ver = srv.version or "не узнать"
    name = f", шлюз у него — «{srv.slot_name}»" if srv.slot_name else ""
    print(f"сервер AWG: выпуск {ver}{name}")


def _pairing(link: agentcli.Keyed, now: datetime) -> None:
    """Ход подключения командой: код — только пока сервер ждёт его ввода. Доведено, отказано или подключения
    нет — строки нет. Чтение открыто терминалу и до администратора: код нужен именно тогда."""
    try:
        got = cast(join_api.Api, agentcli.of(join_api.Api, "gw.join", link)).progress()
    except RemoteError as e:
        print(_unknown("подключение командой", "gw.join.progress", e, link, True))
        return
    if got is None:
        return
    if got.phase == "pairing" and got.code:
        until = join_cli.until_text(got.until, now)
        print(f"подключение командой: ждёт кода — код {got.code}" + (f", до {until}" if until else ""))
    elif got.phase == "pairing":
        print("подключение командой: ждёт ответа сервера AWG")
    elif got.phase == "keyed" and got.why == "plumbing":
        print(f"подключение командой: ключи приняты, обвязка не встала: {got.detail or '?'} — повтор раз в минуту")
    elif got.phase in CONFIRMED:
        print("подключение командой: код подтверждён, настройка идёт")


def _joined(caller: agentcli.Keyed | None) -> int:
    """Назначен ли администратор — тем же чтением, что у строк (`identity.admin`); молча: слова — у обёртки."""
    try:
        link = caller if caller is not None else agentcli.connect()
        admin = agentcli.identity(link).admin()
    except agentcli.Absent:
        return agentcli.RC_ABSENT
    except RemoteError:
        return RC_ADMIN_UNKNOWN
    return RC_NO_ADMIN if admin is None else RC_ADMIN


def _tree(args: list[str]) -> str | None:
    """Версия поставки из `--tree <версия>` (пусто — обёртка её не прочла); не по форме — `None`."""
    if not args:
        return ""
    if len(args) == 2 and args[0] == "--tree":
        return args[1]
    return None


def main(argv: list[str] | None = None, *, caller: agentcli.Keyed | None = None,
         role: Callable[[], str] | None = None, now: Callable[[], datetime] | None = None) -> int:
    """`caller` — связь с агентом (тесты); не названа — сокет агента. `role` — роль хоста (тесты); не названа —
    роль установки. `now` — часы показа срока команды подключения (тесты)."""
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] in ("-h", "--help", "help"):
        print(__doc__.strip())
        return agentcli.RC_OK
    if args == [JOINED]:
        return _joined(caller)
    tree = _tree(args)
    if tree is None:
        agentcli.say(USAGE)
        return agentcli.RC_USAGE
    gateway = (role or agentcli.install_role)() == GATEWAY
    try:
        link = caller if caller is not None else agentcli.connect()
        if gateway:
            _pairing(link, (now or join_cli.host_now)())
        try:
            admin = agentcli.identity(link).admin()
        except RemoteError as e:
            print(_unknown("администратор", "identity.admin", e, link, gateway))
            return agentcli.RC_REFUSED
        if admin is None:
            # прочие чтения — администратору: до назначения они ответили бы отказом ролью
            print(agentcli.unclaimed_hint(gateway))
            return agentcli.RC_OK
        _version(link, tree, gateway)
        if gateway:
            _channel(link)
            _gw_bot(link)
        else:
            _bot(link)
    except agentcli.Absent as e:
        agentcli.say(agentcli.absent_text(e))
        return agentcli.RC_ABSENT
    return agentcli.RC_OK


if __name__ == "__main__":
    sys.exit(main())
