"""Операции договоров маршрутизации и слотов над хостом на гостевом экземпляре второго
сервера: отказ до тела, хост не тронут.

Прежний слой закрывал гостю эти действия подменой на экземпляре сервисов (обвязка
транзита, источники списков) и загородкой бота (шлюзы: снятие слота, смена ключей
линка, подключение командой, «SMB в туннеле»); операция договора зовёт тело мимо
обеих. Перечень ниже делит каждую операцию обоих договоров на закрытые гостю и
допустимые ему — с причиной; новая операция без места в перечне роняет сторож.

Цена ошибки: гостевой экземпляр, получивший провод, разворачивает обвязку транзита
или качает списки на хосте второго сервера, снимает чужой слот скриптом линка,
выпускает ключи линка шлюзам основы, перерисовывает файервол хоста или ставит
записи резолвера администратора — состояние хоста второго сервера меняет гость с
данными основы.
"""
from __future__ import annotations

import dataclasses

import pytest

from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing import model as rm
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots import model as sm
from awgbot.common import config
from awgbot.proto.errors import ApiError
from awgbot.proto.ops import ops_of
from tests.routingstand import Stand as RoutingStand
from tests.slotschanstand import Stand as ChanStand
from tests.slotsjoinstand import Stand as JoinStand
from tests.slotslinkstand import Stand as LinkStand

pytestmark = pytest.mark.unit

# закрыты гостю: тело идёт к хосту (скрипт обвязки или линка, файервол, резолвер администратора)
REFUSED = frozenset({
    "routing.provision",        # скрипт обвязки транзита и подъём линка
    "routing.lists_refresh",    # источники списков наружу и наборы транзита
    "slots.remove",             # скрипт линка (снятие или новые ключи), политика слота, файервол
    "slots.rekey",              # скрипт линка выпускает новые ключи
    "slots.join_issue",         # карантин в конфиге линка, файервол
    "slots.join_code",          # верный код меняет ключи линка
    "slots.join_cancel",        # линк слота возвращается скриптом
    "slots.smb_tunnel_put",     # записи резолвера администратора у службы хоста
    "slots.lan_nets",           # адреса в туннеле — таблица у службы хоста
    "slots.lan_mode",           # линки транзита — файервол хоста
})

# допустимы гостю — почему
ADMITTED = {
    # чтения: база гостя и замеры линка; запись на хосте не меняется
    "routing.state": "чтение; самопроверка обвязки — таблица транзита пространства гостя",
    "routing.counts": "чтение базы гостя",
    "routing.health": "чтение базы гостя",
    "routing.domains": "чтение базы гостя",
    "routing.shown": "чтение базы гостя и последнего замера; самопроверка — как у state",
    "routing.panel": "чтение базы гостя и последнего замера; самопроверка — как у state",
    "routing.grantable": "чтение базы гостя",
    "routing.admin_shown": "чтение базы гостя и замеров такта; самопроверка — как у state",
    "routing.params": "чтение настроек и кэша списков",
    "routing.probe": "замер через таблицу транзита пространства гостя; хост сервера не меняется",
    "slots.list": "чтение базы гостя и возраста хендшейка",
    "slots.get": "чтение базы гостя и возраста хендшейка",
    "slots.channel": "чтение записей канала в базе гостя",
    "slots.rekey_state": "чтение базы гостя",
    "slots.card": "чтение базы гостя и замеров линка; досчитанный документ слота — в базе гостя",
    "slots.overview": "чтение базы гостя и замеров линка",
    "slots.resolver": "чтение базы гостя и настроек резолвера",
    "slots.peers": "чтение базы гостя",
    "slots.peer_nets": "чтение базы гостя",
    "slots.drift": "чтение базы гостя; досчитанный документ слота — в базе гостя",
    "slots.by_device": "чтение базы гостя",
    "slots.rekey_slots": "чтение базы гостя",
    "slots.token_slots": "чтение базы гостя",
    "slots.old_uplink": "чтение базы гостя",
    "slots.smb_tunnel": "чтение настроек и проверка резолверов; запись на хосте не меняется",
    "slots.bot": "чтение базы гостя и файла окружения; запись на хосте не меняется",
    "slots.join": "чтение записи сопряжения в базе гостя",
    "slots.join_wait": "чтение записи сопряжения и памяти процесса",
    "slots.join_command": "чтение конфигов линка у службы хоста; запись на хосте не меняется",
    "slots.join_peek": "чтение базы гостя и настроек линков",
    "slots.candidates": "чтение базы гостя",
    "slots.ping": "замер линка, как у карточки; запись — кэш замера в базе гостя",
    # таблица транзита гостя — в его сетевом пространстве, не у службы хоста; прежний слой их гостю не закрывал
    "routing.switch": "переключение — таблица транзита пространства гостя",
    "routing.profiles_put": "база гостя и сверка таблицы транзита его пространства",
    "routing.device_put": "база гостя и сверка таблицы транзита его пространства",
    "routing.devices_put": "база гостя и сверка таблицы транзита его пространства",
    "routing.subject_put": "база гостя и сверка таблицы транзита его пространства",
    "routing.domains_add": "база гостя и сверка таблицы транзита его пространства",
    "routing.domain_remove": "база гостя и сверка таблицы транзита его пространства",
    "routing.domains_clear": "база гостя и сверка таблицы транзита его пространства",
    # только база гостя
    "slots.prefer": "строка слота в базе гостя",
    "slots.label": "строка слота в базе гостя",
    "slots.bot_put": "токен — в базе гостя; Telegram модуль не спрашивает",
    "slots.bot_off": "решение — в базе гостя",
    "slots.join_message": "номер сообщения в записи сопряжения базы гостя",
    "slots.join_bot_put": "токен — в базе гостя; Telegram модуль не спрашивает",
}

# тел у модуля ещё нет; когда появятся — к хосту пойдут (скрипт линка), место им — в REFUSED
NOT_YET = frozenset({"slots.rekey_cancel"})


def _ops() -> set[str]:
    return ({f"slots.{n}" for n in ops_of(slots_api.Api, "slots")}
            | {f"routing.{n}" for n in ops_of(routing_api.Api, "routing")})


def test_every_operation_of_both_contracts_is_classified_once():
    """Новая операция без места в перечне — её доступ гостю никто не взвесил."""
    named = [*REFUSED, *ADMITTED, *NOT_YET]
    assert len(named) == len(set(named)), "операция в двух местах перечня"
    assert set(named) == _ops()


def test_operations_without_a_body_are_still_without_one(tmp_path):
    """Тело появилось — операцию пора переложить из «ещё нет» в перечень гостя."""
    ls = LinkStand(tmp_path / "l.db")
    js = JoinStand(tmp_path / "j.db")
    cs = ChanStand(tmp_path / "c.db")
    try:
        mods = (ls.link, ls.mark, ls.rekey, ls.lanmap, ls.peers, ls.token, js.join, cs.chan)
        for op in NOT_YET:
            name = op.split(".", 1)[1]
            assert not any(hasattr(mod, name) for mod in mods), f"{op}: у модуля есть тело — реши, закрыт ли он гостю"
    finally:
        for s in (ls, js, cs):
            s.close()


def _guest_why(e: pytest.ExceptionInfo[ApiError]) -> object:
    return (e.value.name, e.value.data)


# ── маршрутизация ────────────────────────────────────────────────────────────

@pytest.fixture()
def rt(tmp_path):
    stand = RoutingStand(tmp_path / "rt.db")
    yield stand
    stand.close()


def _routing_host(rt: RoutingStand) -> list[str]:
    seen: list[str] = []
    rt.host.provision = lambda: seen.append("provision") or "link: up"          # type: ignore[method-assign]
    facade = rt.ports.routing
    facade.fetch = lambda url: seen.append("fetch") or (None, "DUMMY", 0)         # type: ignore[method-assign]
    facade.put_domain_lists = lambda lists: seen.append("lists") or True          # type: ignore[method-assign]
    return seen


@pytest.mark.parametrize("op", ["provision", "lists_refresh"])
def test_the_routing_host_operation_is_refused_to_the_guest_before_the_body(rt, op):
    seen = _routing_host(rt)
    rt.w.guest = True
    with pytest.raises(ApiError) as e:
        getattr(rt.r, op)()
    assert _guest_why(e) == ("failed", {"why": rm.GUEST})
    assert seen == [] and rt.w.calls == [], "гостю — до тела: хост не тронут"
    assert rt.r.store.get_state(rt.r._RT_LISTS_NEXT_KEY) is None, "такт списков гостю не записан"


def test_the_host_routing_still_provisions_and_refreshes(rt):
    seen = _routing_host(rt)
    assert rt.r.provision() == "link: up" and seen == ["provision"]
    rt.r.lists_refresh()
    assert rt.r.store.get_state(rt.r._RT_LISTS_NEXT_KEY), "такт списков у основы пишется, как прежде"


# ── слоты: линк, пометка, смена ключей ──────────────────────────────────────

@pytest.fixture()
def ls(tmp_path):
    stand = LinkStand(tmp_path / "link.db")
    stand.slot(1)
    stand.slot(2)
    yield stand
    stand.close()


@pytest.mark.parametrize("op", ["remove", "rekey"])
def test_the_slot_host_operation_is_refused_to_the_guest_before_the_body(ls, op):
    mod = ls.mark if op == "remove" else ls.rekey
    ls.w.guest = True
    with pytest.raises(ApiError) as e:
        getattr(mod, op)(2)
    assert _guest_why(e) == ("failed", {"why": sm.GUEST})
    assert ls.w.calls == [], "гостю — до тела: ни скрипта линка, ни файервола"
    assert sorted(ls.w.gws) == [1, 2], "слот на месте"


def test_the_guest_is_refused_before_the_slot_is_even_looked_up(ls):
    ls.w.guest = True
    with pytest.raises(ApiError) as e:
        ls.mark.remove(9)
    assert e.value.data == {"why": sm.GUEST}, "отказ гостю — раньше «слота нет»"


def test_the_host_still_removes_the_slot_through_the_link_script(ls):
    ls.mark.remove(2)
    assert ls.w.calls_of("link") and 2 not in ls.w.gws


# ── слоты: подключение шлюза командой ───────────────────────────────────────

@pytest.fixture()
def js(tmp_path):
    stand = JoinStand(tmp_path / "join.db")
    yield stand
    stand.close()


def test_every_join_operation_is_refused_to_the_guest_before_the_body(js):
    got = js.join.join_issue("new", None, None, sm.BotChoice(token=None))
    before = dict(js.join.get(got.slot))
    js.w.calls.clear()
    js.conf = dataclasses.replace(js.conf, guest=True)
    calls = [lambda: js.join.join_issue("new", None, None, sm.BotChoice(token=None)),
             lambda: js.join.join_code(got.slot, got.join, "K7F-2QX"),
             lambda: js.join.join_cancel(got.slot, got.join)]
    for call in calls:
        with pytest.raises(ApiError) as e:
            call()
        assert _guest_why(e) == ("failed", {"why": sm.GUEST})
    assert js.w.calls == [], "гостю — до тела: ни карантина, ни скрипта линка"
    assert js.join.get(got.slot) == before, "заявка основы не тронута"


# ── слоты: «SMB в туннеле» ──────────────────────────────────────────────────

def test_the_smb_toggle_is_refused_to_the_guest_before_the_body(tmp_path):
    cs = ChanStand(tmp_path / "chan.db")
    try:
        cs.w.guest = True
        with pytest.raises(ApiError) as e:
            cs.chan.smb_tunnel_put(True)
        assert _guest_why(e) == ("failed", {"why": sm.GUEST})
        assert cs.w.smb is False and cs.w.calls == [], "тумблер и резолвер администратора не тронуты"
    finally:
        cs.close()


# ── сборка над прежним слоем: признак гостя читается при каждом обращении ───

def test_the_guest_flag_reaches_every_port_from_the_installation(monkeypatch, services):
    from awgbot.domain.services import agentports_routing, agentports_slots_chan, agentports_slots_join
    from awgbot.domain.services import agentports_slots_link
    for guest in (True, False):
        monkeypatch.setattr(config, "GUEST", guest)
        assert agentports_routing.conf().guest is guest
        assert agentports_slots_join.conf(services).guest is guest
        assert agentports_slots_link._Setup().guest() is guest
        assert agentports_slots_chan._Site().guest() is guest


def test_the_guest_services_refuse_the_contract_before_the_host(db, fake_awg, fake_routing, monkeypatch):
    """Гостевой экземпляр, собранный как в бою: операции договора над его агентом
    отказывают, служба хоста обвязки не позвана."""
    from awgbot.domain.services import Services
    from awgbot.infra import routeprov
    monkeypatch.setattr(config, "GUEST", True)
    monkeypatch.setattr(routeprov, "provision", lambda: pytest.fail("обвязка хоста позвана гостем"))
    guest = Services(db)
    a = guest.agent
    for call in (a.routing.provision, a.routing.lists_refresh, lambda: a.chan.smb_tunnel_put(True),
                 lambda: a.mark.remove(1), lambda: a.rekey.rekey(1),
                 lambda: a.join.join_issue("new", None, None, sm.BotChoice(token=None))):
        with pytest.raises(ApiError) as e:
            call()
        assert e.value.data["why"] in (rm.GUEST, sm.GUEST)
