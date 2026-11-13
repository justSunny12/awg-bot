"""
Новая форма канала ВПС ↔ шлюз на стороне сервера (возможность `id1`): человек
шлюза назван описателем, а бот шлюза — адаптер, которого может не быть. Шлюзу,
назвавшему возможность, документ собирается с разделами `admin` и `bot` вместо
`token`, первое сообщение сервера называет возможность и перечень его
адаптеров, снимок читается в обеих формах. Шлюзу без неё всё прежнее.

Цена ошибки: раздел `admin` или `bot` шлюзу прежнего выпуска — он отвергнет
документ целиком, и подсети с ним не доедут; раздел `token` шлюзу новой формы —
он его не знает, и аварийная смена токена не дойдёт; раздел `bot` без решения
администратора — бот шлюза сменится на токен, устаревший с настройки; «без
бота», пережившее новый токен, — бот выключится снова на следующем документе;
описатель длиннее предела — отказ раздела и с ним документа; отпечаток `admin`,
не доехавший в снимке, — документ уходил бы шлюзу на каждом такте; снимок новой
формы, прочитанный как прежний, — у слота пропала бы ссылка на бота шлюза.

Токены — в настоящем env-файле во временном каталоге (AWG_BOT_ENV); слот и
сервер — фикстуры документа конфигурации, слушатель — фикстуры роли.
"""
from __future__ import annotations

import asyncio

import pytest

from awgbot.common import config, idwire
from awgbot.common.gwchan import gwcfg, gwsnapshot, id1
from awgbot.proto import events as ev
from tests import eventkit
from awgbot.util import gwlink
from awgbot.util import joinsas
from tests.integration import _join_common as _jc
from tests.integration import test_gwcfg_delivery as _d
from tests.integration import test_gwlink_lists_role_diag as _role
from tests.integration.test_gwlink_channel import _Gw
from awgbot.domain.services.gwchannel.common import chan

pytestmark = pytest.mark.integration

host, slot = _d.host, _d.slot
link = _role.link
admin, vps = _jc.admin, _jc.vps
KEY, _next = _role.KEY, _role._next

TOKEN = "123456789:AA-dummy-token-for-tests"
PRIOR = ("cfg1", "confirm1", "token1", "keep1")
NEW = PRIOR + (id1.CAP,)


@pytest.fixture()
def env(tmp_path, monkeypatch):
    path = tmp_path / "env"
    monkeypatch.setenv("AWG_BOT_ENV", str(path))
    return path


def _caps(services, caps, slot_id: int = 1) -> None:
    services.gwlink_session_opened(slot_id, "5.0.0", 2, list(caps))


def _admin(services, monkeypatch, descriptor) -> None:
    """Описатель администратора — словами порта идентичности канала."""
    monkeypatch.setattr(services.agent.chan.p.identity, "admin_descriptor", lambda: descriptor)


def _entry(n: int, handle: str = "") -> dict:
    return {"p": idwire.PROVIDER, "s": str(n), **({"h": handle} if handle else {})}


# ── какая форма у слота ──────────────────────────────────────────────────────

def test_a_gateway_without_the_capability_gets_the_prior_document(services, slot, env, monkeypatch):
    """Шлюз прежнего выпуска: перечень разделов, отпечаток документа и тело —
    ровно прежние, что бы ни решил администратор о боте и кем бы он ни был."""
    _caps(services, PRIOR)
    _admin(services, monkeypatch, [_entry(111), _entry(222)])
    services.gateway_bot_off(1)
    sections = chan(services).cfg.desired(slot)
    assert set(sections) == set(gwcfg.SECTIONS)
    doc = services.gwcfg_doc(slot)
    assert set(doc["prints"]) == set(gwcfg.SECTIONS) and doc["hash"] == gwcfg.doc_print(doc["prints"])
    body = gwcfg.build(doc["gen"], doc["hash"], doc["sections"], doc["form"])
    assert body == gwcfg.build(doc["gen"], doc["hash"], doc["sections"]), "сборка без перечня — та же"
    assert not {"admin", "bot"} & set(body)


def test_a_gateway_with_the_capability_gets_admin_and_bot_in_place_of_the_token(services, slot, env):
    _caps(services, NEW)
    sections = chan(services).cfg.desired(slot)
    assert set(sections) == set(id1.SECTIONS) and "token" not in sections
    doc = services.gwcfg_doc(slot)
    assert doc["form"] == id1.SECTIONS and set(doc["prints"]) == set(id1.SECTIONS)
    assert doc["hash"] == gwcfg.doc_print(doc["prints"], id1.SECTIONS) != gwcfg.doc_print(doc["prints"])


def test_the_form_follows_the_capabilities_of_the_last_hello(services, slot, env):
    """Шлюз обновили — следующий hello называет возможность, документ меняет
    форму и поколение; вернули прежний выпуск — форма прежняя."""
    _caps(services, PRIOR)
    first = services.gwcfg_doc(slot)
    _caps(services, NEW)
    second = services.gwcfg_doc(slot)
    assert second["form"] == id1.SECTIONS and second["gen"] == first["gen"] + 1
    _caps(services, PRIOR)
    third = services.gwcfg_doc(slot)
    assert third["form"] == gwcfg.SECTIONS and third["hash"] == first["hash"]


# ── раздел admin ─────────────────────────────────────────────────────────────

def test_the_admin_section_is_the_descriptor_of_the_server_admin(services, slot, env):
    """Без подмены: описатель — привязки Telegram участника с ролью администратора;
    пока роли нет ни у кого — раздела нет."""
    _caps(services, NEW)
    assert chan(services).cfg.desired(slot)["admin"] is None
    services.ensure_admin_client()
    got = chan(services).cfg.desired(slot)["admin"]
    assert idwire.subjects(got) == [str(config.ADMIN_ID)]
    assert services.gwcfg_doc(slot)["prints"]["admin"] == id1.admin_print(got)


def test_the_admin_section_carries_one_to_four_bindings_main_first(services, slot, env, monkeypatch):
    _caps(services, NEW)
    many = [_entry(100 + i, f"name_{i}") for i in range(6)]
    _admin(services, monkeypatch, many)
    got = chan(services).cfg.desired(slot)["admin"]
    assert got == many[:idwire.MAX], "сверх предела описателя не едет; основная — первой"
    _admin(services, monkeypatch, many[:1])
    assert chan(services).cfg.desired(slot)["admin"] == many[:1]


def test_an_admin_without_telegram_bindings_gives_an_empty_descriptor(services, slot, env, monkeypatch):
    """Пустой описатель — раздел, а не его отсутствие: отпечаток у него есть,
    шлюз сверит его со своим стоящим."""
    _caps(services, NEW)
    _admin(services, monkeypatch, [])
    doc = services.gwcfg_doc(slot)
    assert doc["sections"]["admin"] == [] and doc["prints"]["admin"]
    assert gwcfg.build(doc["gen"], doc["hash"], doc["sections"], doc["form"])["admin"] == []


@pytest.mark.parametrize("descriptor", [None, [{"p": "telegram", "s": "не номер"}],
                                        [{"p": "telegram", "s": "5"}, {"p": "telegram", "s": "5"}],
                                        [{"p": "mail", "s": "5"}]])
def test_no_admin_section_without_an_admin_or_with_a_descriptor_the_gateway_would_refuse(
        services, slot, env, monkeypatch, descriptor):
    """Отказ одного раздела шлюз считает отказом документа — такой раздел не едет."""
    _caps(services, NEW)
    _admin(services, monkeypatch, descriptor)
    doc = services.gwcfg_doc(slot)
    assert doc["sections"]["admin"] is None and doc["prints"]["admin"] == ""
    assert "admin" not in gwcfg.build(doc["gen"], doc["hash"], doc["sections"], doc["form"])


def test_the_admin_section_goes_out_when_the_bindings_change_and_not_otherwise(services, slot, env, monkeypatch):
    _caps(services, NEW)
    _admin(services, monkeypatch, [_entry(111)])
    doc = services.gwcfg_doc(slot)
    _d._snap(services, {"gen": doc["gen"], **doc["prints"]})
    assert services.gwcfg_due(slot) is None, "на шлюзе стоит то же"
    _admin(services, monkeypatch, [_entry(111, "renamed")])
    assert services.gwcfg_due(slot) is None, "имя в отпечаток не входит — документ не уходит"
    _admin(services, monkeypatch, [_entry(111), _entry(222)])
    again = services.gwcfg_doc(slot)
    assert chan(services).cfg.diff(slot, again, {"gen": doc["gen"], **doc["prints"]}) == ["admin"]
    body = services.gwcfg_due(slot)
    assert body is not None and body["admin"] == [_entry(111), _entry(222)] and body["gen"] == doc["gen"] + 1


def test_a_snapshot_without_the_admin_print_makes_the_section_due(services, slot, env, monkeypatch):
    """Шлюз только что обновили: в его снимке отпечатки прежней формы — разделы
    новой уходят первым же документом."""
    _caps(services, NEW)
    _admin(services, monkeypatch, [_entry(111)])
    doc = services.gwcfg_doc(slot)
    have = {"gen": 1, **{s: doc["prints"][s] for s in gwcfg.SECTIONS if s in doc["prints"]}}
    assert chan(services).cfg.diff(slot, doc, have) == ["admin"]


# ── раздел bot ───────────────────────────────────────────────────────────────

def test_no_bot_section_without_a_decision_of_the_admin(services, slot, env):
    """Токен с настройки мог устареть — раздела нет, бот шлюза не трогается."""
    _caps(services, NEW)
    services.set_gw_bot_token(TOKEN, 1)
    doc = services.gwcfg_doc(slot)
    assert doc["sections"]["bot"] is None and doc["prints"]["bot"] == ""


def test_the_bot_section_carries_the_token_entered_by_the_button(services, slot, env):
    _caps(services, NEW)
    services.agent.token.replace(1, TOKEN)
    doc = services.gwcfg_doc(slot)
    want = {"p": idwire.PROVIDER, "token": TOKEN}
    assert doc["sections"]["bot"] == want and doc["prints"]["bot"] == id1.bot_print(want)
    assert id1.check_bot(gwcfg.build(doc["gen"], doc["hash"], doc["sections"], doc["form"])["bot"]) == want


def test_the_same_token_is_the_token_section_for_a_gateway_of_the_prior_form(services, slot, env):
    _caps(services, PRIOR)
    services.agent.token.replace(1, TOKEN)
    doc = services.gwcfg_doc(slot)
    assert doc["sections"]["token"] == {"value": TOKEN} and "bot" not in doc["sections"]


def test_removing_the_bot_takes_the_token_off_the_server_and_tells_the_gateway(services, slot, env):
    _caps(services, NEW)
    services.agent.token.replace(1, TOKEN)
    services.set_gw_bot_identity(1, "DUMMY_gw_bot", "DUMMY")
    services.gateway_bot_off(1)
    assert services.gateway_bot_is_off(1) and services.gw_bot_token(1) == ""
    assert not services.gateway_token_pushed(1, TOKEN) and services.gw_bot_identity(1) == {}
    doc = services.gwcfg_doc(slot)
    assert doc["sections"]["bot"] == {"p": ""} and doc["prints"]["bot"] == id1.bot_print({"p": ""})
    assert doc["prints"]["bot"] != id1.bot_print({"p": idwire.PROVIDER, "token": TOKEN})


def test_a_new_token_takes_the_no_bot_decision_back(services, slot, env):
    _caps(services, NEW)
    services.gateway_bot_off(1)
    services.agent.token.replace(1, TOKEN)
    assert not services.gateway_bot_is_off(1)
    assert services.gwcfg_doc(slot)["sections"]["bot"] == {"p": idwire.PROVIDER, "token": TOKEN}


def test_the_no_bot_decision_goes_away_with_the_slot(services, slot, env):
    services.gateway_bot_off(1)
    services.agent.mark.remove_slot(1)
    assert services.db.get_state("gw_bot_off_1") in (None, ""), "ключ слота — по реестру слотовых ключей"


def test_the_contract_operation_removes_the_bot_and_refuses_a_missing_slot(services, slot, env):
    from awgbot.agent.slots.model import NO_SLOT
    from awgbot.proto.errors import ApiError
    services.agent.token.bot_off(1)
    assert services.gateway_bot_is_off(1)
    with pytest.raises(ApiError) as e:
        services.agent.token.bot_off(7)
    assert e.value.data == {"why": NO_SLOT}


def test_a_token_out_of_form_is_refused_with_the_words_about_the_form(services, slot, env):
    """Операция договора Telegram не спрашивает: токен без номера бота — отказ словами
    о форме токена, а не «Telegram назвал другого бота»."""
    from awgbot.domain.services.types import ServiceError
    from awgbot.proto.errors import ApiError
    bad = "abcdefghij:KLMNOPQRSTUVWXYZ0123"
    with pytest.raises(ServiceError) as legacy:
        services.set_gw_bot_token(bad, 1)
    with pytest.raises(ApiError) as e:
        services.agent.token.bot_put(1, bad)
    assert e.value.data["bot"] == "refused" and e.value.data["detail"] == str(legacy.value)
    assert services.gw_bot_token(1) == ""


def test_the_channel_state_of_a_missing_slot_is_refused(services, slot):
    from awgbot.agent.slots.model import NO_SLOT
    from awgbot.proto.errors import ApiError
    assert services.agent.chan.channel(1).adapters == []
    with pytest.raises(ApiError) as e:
        services.agent.chan.channel(7)
    assert e.value.data == {"why": NO_SLOT}


# ── ответ шлюза и карточка ───────────────────────────────────────────────────

def test_the_answer_of_a_new_form_gateway_keeps_the_admin_question(services, slot, env, monkeypatch):
    """Раздел admin на шлюзе — вопрос человеку: сервер узнаёт о нём по ответу на
    документ и держит раздел, пока отпечаток тот же."""
    _caps(services, NEW)
    _admin(services, monkeypatch, [_entry(111), _entry(222)])
    doc = services.gwcfg_doc(slot)
    have = {"gen": doc["gen"], **{**doc["prints"], "admin": id1.admin_print([_entry(111)])}}
    _d._snap(services, have)
    assert chan(services).cfg.diff(slot, doc, have) == ["admin"]
    got = chan(services).cfg.ack_in(1, gwcfg.ack_build(doc["gen"], doc["hash"], applied=["env"],
                                                   wait={"admin": doc["prints"]["admin"]}, names=id1.SECTIONS))
    assert got["wait"] == {"admin": doc["prints"]["admin"]}
    assert chan(services).cfg.diff(slot, doc, have) == [], "ждёт человека на шлюзе — повторно не шлётся"
    assert chan(services).cfg.card(slot, services.gwlink_snapshot(1))["wait"] == ["admin"]
    _admin(services, monkeypatch, [_entry(111), _entry(333)])
    assert chan(services).cfg.diff(slot, services.gwcfg_doc(slot), have) == ["admin"], "другое значение — другой вопрос"


def test_the_answer_of_a_prior_form_gateway_never_names_the_new_sections(services, slot, env):
    _caps(services, PRIOR)
    doc = services.gwcfg_doc(slot)
    got = chan(services).cfg.ack_in(1, {"gen": doc["gen"], "hash": doc["hash"], "applied": ["env", "admin", "bot"],
                                    "wait": {"admin": "ab" * 8}, "failed": {"bot": "DUMMY"}})
    assert got["applied"] == ["env"] and got["wait"] == {} and got["failed"] == {}


def test_a_refused_bot_section_is_told_once_like_a_refused_token(services, slot, env):
    _caps(services, NEW)
    services.agent.token.replace(1, TOKEN)
    doc = services.gwcfg_doc(slot)
    body = gwcfg.ack_build(doc["gen"], doc["hash"], failed={"bot": "DUMMY"}, names=id1.SECTIONS)
    eventkit.take(services)
    _got, notes = services.gwcfg_ack_take(1, body)
    assert notes == [] and [e.kind for e in eventkit.take(services)] == [ev.evt_gateway_token_apply_failed]
    _got, notes = services.gwcfg_ack_take(1, body)
    assert notes == [] and eventkit.queued(services) == [], "тот же отказ того же документа — молча"


# ── снимок ──────────────────────────────────────────────────────────────────

PRIOR_SNAP = {"agent_version": "4.2.0", "agent_bot": {"username": "DUMMY_gw_bot", "name": "DUMMY"},
              "cfg": {"gen": 3, "env": "ab" * 8, "token": "cd" * 8}}


def test_a_snapshot_of_the_prior_form_is_kept_as_before():
    got = gwsnapshot.sanitize(PRIOR_SNAP)
    assert got["agent_bot"] == {"username": "DUMMY_gw_bot", "name": "DUMMY"} and "adapters" not in got
    assert set(got["cfg"]) == {"gen", *gwsnapshot._CFG_SECTIONS}, "отпечатков новой формы прежний снимок не несёт"
    assert gwsnapshot.bot_of(got) == {"username": "DUMMY_gw_bot", "name": "DUMMY"}


def test_a_snapshot_of_the_new_form_names_adapters_and_the_new_prints():
    raw = {"agent_version": "5.0.0",
           "adapters": [{"p": "telegram", "handle": "DUMMY_gw_bot", "name": "DUMMY", "extra": 1},
                        {"p": "other", "handle": "x", "name": "x"}, "мусор",
                        {"p": "telegram", "handle": "не имя", "name": "n" * 100}],
           "cfg": {"gen": 4, "env": "ab" * 8, "bot": "cd" * 8, "admin": "ef" * 8, "unknown": "aa" * 8}}
    got = gwsnapshot.sanitize(raw)
    assert got["adapters"] == [{"p": "telegram", "handle": "DUMMY_gw_bot", "name": "DUMMY"},
                               {"p": "telegram", "handle": "", "name": "n" * 64}]
    assert got["cfg"]["bot"] == "cd" * 8 and got["cfg"]["admin"] == "ef" * 8 and "unknown" not in got["cfg"]
    assert gwsnapshot.bot_of(got) == {"username": "DUMMY_gw_bot", "name": "DUMMY"}
    assert gwsnapshot.bot_of(gwsnapshot.sanitize({"adapters": []})) is None, "новая форма без бота"
    assert len(gwsnapshot.sanitize({"adapters": [raw["adapters"][0]] * 9})["adapters"]) == 4


def test_the_field_lists_of_the_new_form_differ_only_by_the_adapters_and_the_unread_count():
    # и адресом, по которому шлюз дошёл до сервера (`srv_ep`): его тоже знает только новая форма
    assert set(gwsnapshot.FIELDS_ID1) ^ set(gwsnapshot.FIELDS) == {"agent_bot", "adapters", "attn", "srv_ep"}
    assert set(gwsnapshot.FACT_FIELDS_ID1) ^ set(gwsnapshot.FACT_FIELDS) == {"agent_bot", "adapters"}
    assert set(gwsnapshot._CFG_SECTIONS) | set(gwsnapshot._CFG_SECTIONS_ID1) == set(id1.SECTIONS) | {"token"}


def test_the_bot_of_the_slot_is_read_from_a_snapshot_of_either_form(services, slot, env):
    """Ссылка на бота шлюза в текстах сервера: без ответа Telegram по токену —
    из снимка канала, какой бы формой шлюз ни говорил."""
    services.gwlink_snapshot_in(1, PRIOR_SNAP, 1, True)
    assert services.gw_bot_identity(1) == {"username": "DUMMY_gw_bot", "name": "DUMMY"}
    services.gwlink_snapshot_in(1, {"adapters": [{"p": "telegram", "handle": "DUMMY_new_bot", "name": "N"}]}, 1, True)
    assert services.gw_bot_identity(1) == {"username": "DUMMY_new_bot", "name": "N"}
    assert [(a.handle, a.name) for a in services.agent.chan.channel(1).adapters] == [("DUMMY_new_bot", "N")]
    services.gwlink_snapshot_in(1, {"adapters": []}, 1, True)
    assert services.gw_bot_identity(1) == {} and services.agent.chan.channel(1).adapters == []


# ── первое сообщение сервера ─────────────────────────────────────────────────

async def _role_for(link, caps) -> dict:
    host_, port = link._bound[0]
    gw = _Gw(*await asyncio.open_connection(host_, port, limit=8 * gwlink.MAX_LINE), key=KEY)
    await gw.send("hello", {"proto": gwlink.PROTO, "agent": "5.0.0", "caps": list(caps)})
    role = await _next(gw, "role")
    assert role is not None
    return role


async def test_the_role_names_the_capability_only_to_a_gateway_that_named_it(services, link):
    services.bot_username, services.bot_name = "DUMMY_srv_bot", "DUMMY"
    role = await _role_for(link, id1.gateway_caps())
    assert role["caps"] == list(id1.server_caps(id1.gateway_caps())) and id1.CAP in role["caps"]
    assert "bot" not in role
    assert id1.check_adapters(role["adapters"]) == [{"p": "telegram", "handle": "DUMMY_srv_bot", "name": "DUMMY"}]


async def test_the_role_for_a_gateway_of_the_prior_form_is_the_prior_one(services, link):
    services.bot_username, services.bot_name = "DUMMY_srv_bot", "DUMMY"
    role = await _role_for(link, id1.CAPS_PRIOR)
    assert role["caps"] == list(id1.SERVER_CAPS_PRIOR) and role["bot"] == "DUMMY_srv_bot"
    assert "adapters" not in role


async def test_a_server_without_a_bot_names_no_adapters(services, link):
    services.bot_username = ""
    role = await _role_for(link, id1.gateway_caps())
    assert role["adapters"] == []


# ── сопряжение ───────────────────────────────────────────────────────────────

def _join(services):
    res = services.agent.join.issue()
    return res, _jc.Gateway(res["command"])


def test_a_gateway_that_did_not_name_the_capability_is_refused_and_the_request_stays(services, vps):
    """Шлюз прежнего выпуска ждёт в ответе номер администратора, а сервер шлёт
    описатель: отказ — до обмена ключами, заявка остаётся (шлюз обновят —
    команда та же)."""
    _res, gwside = _join(services)
    for caps in (None, [], list(id1.CAPS_PRIOR), "id1"):
        hello = {**gwside.hello(), "caps": caps}
        if caps is None:
            del hello["caps"]
        out = services.gwjoin_hello(1, hello)
        assert out["ok"] is False and out["why"] == id1.JOIN_REFUSED_VERSION and out["st"]["slot"] == 1
    st = services.gwjoin(1)
    assert st["state"] == "waiting" and not int(st.get("sessions") or 0), "отказ по версии сессий не считает"
    assert _jc.connect(services, gwside, 1)["event"] == "connected", "обновлённый шлюз подключается той же командой"


def test_the_join_answer_names_the_admin_by_the_descriptor_and_the_server_adapters(services, vps):
    services.bot_username, services.bot_name = "DUMMY_srv_bot", "DUMMY"
    _res, gwside = _join(services)
    _jc.connect(services, gwside, 1)
    st = services.gwjoin(1)
    assert services.agent.join.code(1, st["id"], joinsas.show(gwside.code))["result"] == "ok"
    box = id1.check_join_box(joinsas.unseal(gwside.kp, services.gwjoin_ok_body(1)["box"]))
    assert idwire.subjects(box["admin"]) == [str(config.ADMIN_ID)] and box["slot"] == 1
    assert box["server_adapters"] == [{"p": "telegram", "handle": "DUMMY_srv_bot", "name": "DUMMY"}]
    assert box["name"] == services.gwjoin(1)["name"]


def test_the_join_answer_of_a_server_without_a_bot_names_no_adapters(services, vps):
    services.bot_username = ""
    _res, gwside = _join(services)
    _jc.connect(services, gwside, 1)
    services.agent.join.code(1, services.gwjoin(1)["id"], joinsas.show(gwside.code))
    assert joinsas.unseal(gwside.kp, services.gwjoin_ok_body(1)["box"])["server_adapters"] == []


async def test_the_chat_message_says_the_gateway_is_of_a_prior_version(services, vps):
    """Слушатель: отказ по версии уходит шлюзу, а сообщение подключения получает
    своё событие — заявка при этом не закрывается."""
    from awgbot.agent.slots.channel.join import JoinMixin
    _res, gwside = _join(services)
    sent, events = [], []

    class _Server(JoinMixin):
        def __init__(self):
            self.services = services

        async def _join_send(self, sess, kind, body=None):
            sent.append((kind, dict(body or {})))
            return True

        async def _join_event(self, event, st, **extra):
            events.append(event)

    await _Server()._serve_join(None, 1, object(), {**gwside.hello(), "caps": list(id1.CAPS_PRIOR)}, 0)
    assert sent == [("join_refused", {"why": id1.JOIN_REFUSED_VERSION})] and events == ["version"]
    assert services.gwjoin(1)["state"] == "waiting"


def _code(services, gwside) -> None:
    _jc.connect(services, gwside, 1)
    assert services.agent.join.code(1, services.gwjoin(1)["id"], joinsas.show(gwside.code))["result"] == "ok"


def test_the_no_bot_choice_of_the_join_is_written_to_the_slot_by_the_right_code(services, vps, env):
    """«Без бота» при подключении: до верного кода слот ничего не знает; с кодом
    решение записано, и шлюзу новой формы оно едет разделом документа."""
    res = services.agent.join.issue(no_bot=True)
    gwside = _jc.Gateway(res["command"])
    assert not services.gateway_bot_is_off(1), "заявка ещё не слот"
    _code(services, gwside)
    assert services.gateway_bot_is_off(1)
    _caps(services, NEW)
    assert services.gwcfg_doc(services.db.gateway(1))["sections"]["bot"] == {"p": ""}


def test_a_join_with_a_token_takes_a_stale_no_bot_decision_of_the_slot_number_back(services, vps, env):
    """Слот с этим номером когда-то был без бота (решение пережило снятую заявку):
    токен, введённый при новом подключении, едет шлюзу, а не «без бота»."""
    services.db.set_state("gw_bot_off_1", "1")
    services.set_gw_bot_token(TOKEN, 1)
    _res, gwside = _join(services)
    _code(services, gwside)
    assert not services.gateway_bot_is_off(1) and services.gateway_token_pushed(1, TOKEN)
    _caps(services, NEW)
    assert services.gwcfg_doc(services.db.gateway(1))["sections"]["bot"] == {"p": idwire.PROVIDER, "token": TOKEN}


def test_a_new_slot_does_not_inherit_the_no_bot_decision_of_its_number(services, vps, env):
    services.db.set_state("gw_bot_off_1", "1")
    _res, gwside = _join(services)
    _code(services, gwside)
    assert not services.gateway_bot_is_off(1)


# ── конец сессии прежнего устройства ─────────────────────────────────────────

def test_a_session_closing_after_the_slot_was_forgotten_leaves_no_last_seen(services, slot):
    """Слот сняли (или заменили устройство) при живом шлюзе, его сокет закрылся позже: конец той
    сессии не делает слот «выходившим на связь без возможностей» — иначе следующее подключение в
    этот номер сочли бы агентом прежних выпусков и смена ключей после кода не началась бы."""
    _caps(services, NEW)
    services.gwlink_forget(1)
    services.gwlink_session_closed(1)
    assert not services.db.get_state("gwlink_seen_1")
    assert not services.gwlink_agent_outdated(1)


def test_an_ordinary_end_of_a_session_still_says_when_the_gateway_was_last_seen(services, slot):
    _caps(services, PRIOR)
    services.db.set_state("gwlink_seen_1", "")
    services.gwlink_session_closed(1)
    assert services.db.get_state("gwlink_seen_1") and services.gwlink_session(1) == {}
    assert not services.gwlink_agent_outdated(1), "возможности последнего hello помнятся и после разрыва"
