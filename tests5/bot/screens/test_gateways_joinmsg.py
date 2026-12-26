"""Сообщение подключения шлюза командой — эталоны на стенде двух ролей, с кнопки, как у человека: выбор устройства →
команда → ход (шлюз в своём процессе вводит команду в терминал, его приветствие доходит до сервера каналом) → код с
экрана шлюза → итог. Новый шлюз, резерв, замена и «это же заново»; сервер не из выпуска; шлюз подключился, заново и с
двух адресов; код до подключения, приглашение, не тот формат, неверный, три неверных, верный и конец подключения;
отмена нового (и второе касание), вопрос об отмене замены, «да» и «Отмена» вопроса; срок нового и замены; новая
команда того же слота; отказ возврата линка при отмене; строка заявки в корне «Шлюзы» и карточка шлюза в замене.

Команда — секрет: в ней закрытый ключ шлюзовой стороны линка, номер заявки случаен (`secrets` в процессе роли),
код сверки — тоже. Лента стенда переменного не закрывает (маска эталонов — только ссылки `vpn://`), поэтому блок
снимка закрывается здесь: тело токена `AWGJ1.` — `DUMMY`, номера заявок в данных кнопок — по порядку появления,
набранный код — образцом. Где команды быть уже не должно (код верный, отмена, срок, попытки кончились), блок
проверяется до маски: токена в нём нет. Итог нового шлюза (отмена, срок, попытки, «ключи не встали») называет его
простым текстом: карточки у него нет.

Адреса, с которых шлюз пришёл, сервер узнаёт по рукопожатию линка (`iface.show`); модель хоста стенда их не знает —
снимок подставляет адрес пира линка слота сам.

Цена ошибки: администратор не видит, какой командой ставить шлюз и что вводить код; команда с закрытым ключом
остаётся в чате после верного кода или отмены; замена не говорит, что линк вернётся прежнему устройству; чужое
подключение с другого адреса проходит незамеченным; кнопка прежней заявки действует.
"""
from __future__ import annotations

import dataclasses
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import pytest

from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import Join
from awgbot.agent.updates import api as updates_api
from awgbot.bot.callbacks import GwJoinCB
from awgbot.bot.keyboards.gateways import joining as kb
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit import world_pair as WP
from tests5.bot.screens.kit import world_people as P
from tests5.bot.screens.kit.agent import VERSION
from tests5.bot.screens.kit.pair import Pair, pair
from tests5.bot.screens.kit.shots import Shot, Stand, Step, call, press, press_on, start, take, text
from tests5.bot.screens.kit.world import ADMIN
from tests5.bot.screens.kit.world_updates import Releases

PairWorld = Callable[[Pair], Awaitable[None]]
MACBOOK = 2                                  # второе своё устройство администратора по порядку заведения
ADDR_A, ADDR_B = "203.0.113.50", "198.51.100.23"
FOREIGN = "00000000000000ff"                 # номер заявки, которой у сервера нет: кнопка прежнего сообщения
TYPED_MASK = "k7f-2qx"                       # набранный код в эталоне: настоящий случаен
_TOKEN = re.compile(r"AWGJ1\.[A-Za-z0-9_\-=]+")
_JID = re.compile(r"(gwj:[a-z_]+:\d+:)([0-9a-f]{16})")


@dataclass
class _Live:
    """Состояние снимка, которое шаги читают по ходу: стенд, адреса пиров линков, что набрано."""
    p: Pair | None = None
    ends: dict[str, str] = field(default_factory=dict)     # линк слота → адрес пира, который видит сервер
    before: set[str] = field(default_factory=set)          # линки слотов до команды снимка
    slot: int = 0
    jid: str = ""
    mid: int = 0
    code: str = ""
    typed: str = ""


LIVE = _Live()


def _pair() -> Pair:
    assert LIVE.p is not None, "шаг снимка вне стенда"
    return LIVE.p


def _join() -> Join | None:
    """Открытая заявка сервера (у снимка она одна); нет — `None`."""
    got = _pair().server.agent.api("slots").joins()
    return got[-1] if got else None


def _iface(p: Pair) -> str:
    """Линк слота заявки: новый — тот, что завела команда; замена — линк того же слота."""
    links = set(p.server.agent.model.links.slots)
    fresh = sorted(links - LIVE.before)
    return fresh[0] if fresh else sorted(links)[0]


def _endpoints(p: Pair) -> None:
    """Пир линка слота — с адресом, с которого пришёл шлюз: так сервер называет его в сообщении подключения."""
    links: Any = p.server.agent.model.links
    real = links.link_show

    def show(iface: str) -> Any:
        got = real(iface)
        ep = LIVE.ends.get(iface)
        return tuple(dataclasses.replace(x, endpoint=ep) for x in got) if ep else got
    links.link_show = show


def _data(action: str) -> Callable[[], str]:
    """Данные кнопки сообщения подключения открытой заявки; заявки уже нет — последней, что была."""
    def made() -> str:
        j = _join()
        if j is not None:
            LIVE.slot, LIVE.jid = int(j.slot), str(j.id)
        return GwJoinCB(action=action, slot=LIVE.slot, jid=LIVE.jid).pack()
    return made


def _under(s: Stand) -> int:
    """Сообщение подключения в чате администратора: то, где кнопки заявки; их уже нет — последнее, где были."""
    held = s.bot.tg.chats.get(ADMIN, {})
    found = [mid for mid, v in held.items() if v["mine"] and f":{LIVE.jid}\"" in str(v["text"] or "")]
    if found:
        LIVE.mid = found[-1]
    assert LIVE.mid, "сообщения подключения в чате нет"
    return LIVE.mid


def _code(term: Any) -> Any:
    got = term.progress()
    return got if got is not None and got.code else None


def _connect(gateway: int, addr: str, title: str) -> Step:
    """Шлюз `gateway` вводит в терминал команду открытой заявки и приходит на линк с адреса `addr`."""
    async def run(w: W.World) -> None:
        p = _pair()
        j = _join()
        assert j is not None, "открытой заявки нет — подключаться нечем"
        said = await w.wire(w.admin, slots_api.Api, "slots", "join_command", int(j.slot), j.id)
        assert said, "команды заявки нет"
        iface = _iface(p)
        LIVE.ends[iface] = f"{addr}:51820"
        p.wire(gateway, iface)
        term = p.gateways[gateway].agent.terminal()
        term.begin(said)
        shown = await WP.until("код сверки на терминале шлюза", lambda: _code(term))
        LIVE.code = str(shown.code)
        await WP.until("шлюз на связи у сервера", lambda: (_join() or j).state == "connected")
    return call(title, run)


def _typed() -> str:
    """Код с экрана шлюза, как его набрал бы человек: строчными и с дефисом."""
    c = LIVE.code.replace("-", "")
    LIVE.typed = f"{c[:3]}-{c[3:]}".lower()
    return LIVE.typed


def _wrong(said: str) -> Callable[[], str]:
    def made() -> str:
        assert said != LIVE.code.replace("-", ""), "неверный код снимка совпал с настоящим"
        return said
    return made


async def _hour(w: W.World) -> None:
    """Час без итога: часы мира — за срок заявки, такт сроков сервера закрывает её."""
    p = _pair()
    p.clock.shift(seconds=3601)
    await WP.tick(p.server, "slots.terms")
    await WP.until("заявка закрыта сроком", lambda: _join() is None)


async def _keys(w: W.World) -> None:
    """Верный код — смена ключей до конца с обеих сторон: линк на постоянных ключах, итога шлюз ещё не сказал."""
    p = _pair()
    slots = p.server.agent.api("slots")
    await WP.until("сервер отдал шлюзу команду переключения ключей", lambda: slots.rekey_state(LIVE.slot).stage == "going")
    await WP.commit_keys(p)
    term = p.gateways[0].agent.terminal()
    await WP.until("шлюз закрепил новые ключи", lambda: _phase(term) in ("keyed", "linked"))


def _late(seconds: int) -> Callable[[W.World], Awaitable[None]]:
    """Часы мира — на `seconds` вперёд, такт сроков сервера."""
    async def run(w: W.World) -> None:
        p = _pair()
        p.clock.shift(seconds=seconds)
        await WP.tick(p.server, "slots.terms")
    return run


def _phase(term: Any) -> str:
    got = term.progress()
    return "" if got is None else str(got.phase)


async def _finish(w: W.World) -> None:
    """После верного кода — до конца, как в работе: смена ключей с обеих сторон, первый документ, итог шлюза."""
    p = _pair()
    slot, gw = LIVE.slot, p.gateways[0]
    slots = p.server.agent.api("slots")
    await WP.until("сервер отдал шлюзу команду переключения ключей", lambda: slots.rekey_state(slot).stage == "going")
    await WP.commit_keys(p)
    term = gw.agent.terminal()
    await WP.until("шлюз закрепил новые ключи", lambda: _phase(term) in ("keyed", "linked"))
    for job in ("gw.mon.tick", "gw.mon.push", "gw.join.finish"):
        await WP.tick(gw, job)
    channel = gw.agent.api("gw.channel")
    await WP.until("обычная сессия шлюза", lambda: _phase(term) == "linked" and channel.state().online
                   and not channel.state().joining)
    for job in ("gw.mon.tick", "gw.mon.push"):
        await WP.tick(gw, job)
    await WP.until("сопряжение на шлюзе дошло до конца", lambda: _phase(term) == "done")
    await WP.until("заявок у сервера нет", lambda: not slots.joins())


async def _revert_busy(w: W.World) -> None:
    """Возврат линка нового слота службе хоста не удаётся один раз: дальше она отвечает, как прежде."""
    p = _pair()
    host, links = p.server.agent.host, p.server.agent.model.links
    for op, method in (("link.slot_reset", links.slot_reset), ("link.slot_rollback", links.slot_rollback)):
        host.reset(op).refuse(op, "busy").answer_with(op, method)


def world(*, joined: bool = False) -> PairWorld:
    """Администратор с двумя своими устройствами, доступ развёрнут, выпуски прочитаны; `joined` — первый шлюз пары
    подключён сопряжением. Линки слотов, которые есть до снимка, запоминаются: линк команды снимка — новый."""
    async def build(p: Pair) -> None:
        w = p.server.world
        await A.base(w)
        await A.routing(w)
        for name in ("iPhone", "MacBook"):
            await P.device(w, w.admin, A.ADM, name)
        if joined:
            await WP.join(p, 0)
        await w.wire(w.admin, updates_api.Api, "updates", "check")
        await W.seen(w, w.admin, "Admin")
        LIVE.before = set(p.server.agent.model.links.slots)
    return build


FIRST, ONE = world(), world(joined=True)
OPEN_NEW, OPEN_1 = press("gws:join:0:"), press("gws:join:1:")
PICK_NEW, YES_NEW = press(f"gws:join_dev:0:{MACBOOK}"), press(f"gws:join_yes:0:{MACBOOK}")
PICK_1, YES_1 = press(f"gws:join_dev:1:{MACBOOK}"), press(f"gws:join_yes:1:{MACBOOK}")
NEW = (OPEN_NEW, PICK_NEW, YES_NEW)                    # команда нового шлюза своим устройством
REPLACE = (OPEN_1, PICK_1, YES_1)                      # команда замены устройства шлюза 1
CONNECT = _connect(0, ADDR_A, "подключился")
CODE = press_on(_data(kb.CODE), _under)
CANCEL = press_on(_data(kb.CANCEL), _under)
TYPED: Step = ("text", _typed)
WRONG = (("text", _wrong("AAAAAA")), ("text", _wrong("BBBBBB")), ("text", _wrong("CCCCCC")))
ROOT = press("set:rt:open::")
HOUR = call("час вышел", _hour)


# срок команды в уведомлении «не завершилось за час» — дата и время без метки пояса, как у прочих уведомлений
UNTIL = frozenset({"за час, до "})


def _shot(sid: str, steps: tuple[Step, ...], ready: tuple[Step, ...] = (), title: str = "") -> Shot:
    times = UNTIL if sid.endswith(".expired") else frozenset()
    return Shot(sid, "admin", steps, None, title or catalog.load("admin")[sid][0], me=ADMIN, ready=(start(""), *ready),
                times=times)


ADDED: set[str] = set()
REMOVED = {
    # токена бота шлюза в 5.0.0 нет: приглашения токена нет, команда выходит сразу из выбора устройства —
    # `adm.join.wait` (первый шлюз), `adm.rt.mark_yes.standby` (резерв), `adm.rt.new_ask` (новое устройство)
    "adm.rt.mark_yes", "adm.rt.token.done", "adm.rt.token.done.standby",
    # «Не подключать» строкой в корне «Шлюзы» нет: заявка там — строкой без двери, отменяют её кнопкой сообщения
    # подключения; корень после отмены — `adm.join.list.cancel`
    # после верного кода сервер пускает в сессию сопряжения только шлюз, чей код ввели; повторного приветствия того же
    # шлюза (обрыв сессии сопряжения посреди смены ключей) стенд двух ролей не собирает
    "adm.join.accepted.again",
}
# (снимок, мир, шлюзов в паре, выпуск на GitHub есть)
CASES: tuple[tuple[Shot, PairWorld, int, bool], ...] = (
    (_shot("adm.rt.new_ask", (press("gws:join_new:0:"),), (OPEN_NEW,),
           "первый шлюз новым устройством — команда сразу, без вопроса"), FIRST, 1, True),
    (_shot("adm.join.wait", (YES_NEW,), (OPEN_NEW, PICK_NEW), "команда подключения первого шлюза, жду шлюз"),
     FIRST, 1, True),
    (_shot("adm.rt.mark_yes.standby", (YES_NEW,), (OPEN_NEW, PICK_NEW),
           "резерв из своих устройств — команда подключения"), ONE, 1, True),
    (_shot("adm.join.kit", (YES_NEW,), (OPEN_NEW, PICK_NEW)), FIRST, 1, False),
    (_shot("adm.join.replace", (YES_1,), (OPEN_1, PICK_1)), ONE, 1, True),
    (_shot("adm.rt.same_yes", (press("gws:join_yes:1:same"),), (OPEN_1, press("gws:join_same:1:"))), ONE, 1, True),
    (_shot("adm.join.connected", (CONNECT,), NEW, "шлюз подключился: адрес и имя хоста"), FIRST, 1, True),
    (_shot("adm.join.reconnected", (_connect(1, ADDR_A, "заново"),), (*NEW, CONNECT)), FIRST, 2, True),
    (_shot("adm.join.two", (_connect(1, ADDR_B, "с двух адресов"),), (*NEW, CONNECT)), FIRST, 2, True),
    (_shot("adm.join.code.early", (CODE,), NEW), FIRST, 1, True),
    (_shot("adm.join.code.ask", (CODE,), (*NEW, CONNECT)), FIRST, 1, True),
    (_shot("adm.join.code.format", (text("K7F"),), (*NEW, CONNECT, CODE)), FIRST, 1, True),
    (_shot("adm.join.code.wrong", WRONG[:1], (*NEW, CONNECT, CODE)), FIRST, 1, True),
    (_shot("adm.join.code.refused", WRONG[2:], (*NEW, CONNECT, CODE, *WRONG[:2])), FIRST, 1, True),
    (_shot("adm.join.code.ok", (TYPED,), (*NEW, CONNECT, CODE)), FIRST, 1, True),
    (_shot("adm.join.done", (call("агент шлюза довёл подключение", _finish),), (*NEW, CONNECT, CODE, TYPED),
           "шлюз подключён — версия агента"), FIRST, 1, True),
    (_shot("adm.join.stuck", (call("час после кода", _late(3601)),), (*NEW, CONNECT, CODE, TYPED)), FIRST, 1, True),
    (_shot("adm.join.stale_linked", (call("сутки без итога", _late(86401)),),
           (*NEW, CONNECT, CODE, TYPED, call("ключи линка сменились", _keys))), FIRST, 1, True),
    (_shot("adm.join.cancel", (CANCEL,), NEW), FIRST, 1, True),
    (_shot("adm.join.cancel.twice", (CANCEL,), (*NEW, CANCEL)), FIRST, 1, True),
    (_shot("adm.join.revert_failed", (CANCEL,), (*NEW, call("служба хоста не вернёт линк", _revert_busy)),
           "отмена: возврат линка не удался — честно, один раз"), FIRST, 1, True),
    (_shot("adm.join.expired", (HOUR,), NEW), FIRST, 1, True),
    (_shot("adm.join.code.gone", (press_on(lambda: GwJoinCB(action=kb.CODE, slot=LIVE.slot or 1, jid=FOREIGN).pack(),
                                           _under),), (*NEW, press_on(_data(kb.BACK), _under))), FIRST, 1, True),
    (_shot("adm.join.list", (ROOT,), NEW, "«Шлюзы» — новый шлюз в подключении строкой"), ONE, 1, True),
    (_shot("adm.join.list.cancel", (ROOT,), (*NEW, CANCEL), "«Шлюзы» после отмены подключения — без строки"),
     ONE, 1, True),
    (_shot("adm.join.stale", (YES_1,), (*REPLACE, OPEN_1, PICK_1)), ONE, 1, True),
    (_shot("adm.join.replace.cancel_ask", (CANCEL,), REPLACE), ONE, 1, True),
    (_shot("adm.join.replace.cancel_yes", (press_on(_data(kb.CANCEL_YES), _under),), (*REPLACE, CANCEL)), ONE, 1, True),
    (_shot("adm.join.replace.cancel_no", (press_on(_data(kb.BACK), _under),), (*REPLACE, CANCEL)), ONE, 1, True),
    (_shot("adm.join.replace.expired", (HOUR,), REPLACE), ONE, 1, True),
    (_shot("adm.join.replace.refused", WRONG[2:], (*REPLACE, _connect(1, ADDR_B, "новое устройство подключилось"), CODE,
                                                   *WRONG[:2])), ONE, 2, True),
    (_shot("adm.join.replace.card", (press("gws:card:1:"),), REPLACE), ONE, 1, True),
)
SHOTS = tuple(c[0] for c in CASES)
# итог, после которого команды в сообщении быть не должно
NO_COMMAND = {"adm.join.code.ok", "adm.join.done", "adm.join.cancel", "adm.join.code.refused", "adm.join.expired",
              "adm.join.revert_failed", "adm.join.replace.cancel_yes", "adm.join.replace.expired",
              "adm.join.replace.refused"}

# итог нового шлюза: слота нет (или его сняли возвратом), имя — простым текстом, без двери в карточку
NO_DOOR = {"adm.join.cancel", "adm.join.code.refused", "adm.join.expired", "adm.join.stuck", "adm.join.revert_failed"}
_DOOR = re.compile(r"start=gw-\d|go:gw-\d")


def _masked(block: str) -> str:
    """Блок снимка без переменного: токен команды, номера заявок, набранный код."""
    if LIVE.typed:
        block = block.replace(f"«{LIVE.typed}»", f"«{TYPED_MASK}»")
    block = _TOKEN.sub("AWGJ1.DUMMY", block)
    order: dict[str, str] = {}

    def jid(m: re.Match[str]) -> str:
        if m.group(2) == FOREIGN:
            return m.group(0)
        order.setdefault(m.group(2), f"{len(order) + 1:016x}")
        return m.group(1) + order[m.group(2)]
    return _JID.sub(jid, block)


@pytest.mark.parametrize("case", CASES, ids=[c[0].id for c in CASES])
async def test_the_join_message_is_what_the_admin_sees(case, tmp_path, monkeypatch, sockdir):
    shot, chosen, count, released = case
    releases = Releases()
    if released:
        releases.publish(VERSION)
    LIVE.__init__()                                   # type: ignore[misc]
    async with pair(tmp_path, monkeypatch, sockdir, server_host=A.HOST, gateways=count, zone=shot.zone,
                    nets={"updates": releases}) as p:
        LIVE.p = p
        _endpoints(p)
        with p.sessions():
            await chosen(p)
            block = await take(shot, p.server)
    if shot.id in NO_COMMAND:
        assert "AWGJ1." not in block, f"{shot.id}: команда с закрытым ключом осталась в чате после итога"
    if shot.id in NO_DOOR:
        assert not _DOOR.search(block), f"{shot.id}: имя нового шлюза ведёт в карточку, которой нет"
    catalog.check(shot.role, {shot.id: _masked(block)})
