"""«🚫 Убрать бота шлюза» и новый токен — насквозь, от кнопки в боте сервера до
шлюза и обратно в карточку слота; шлюз прежней формы при решении «без бота».

Сервер — настоящие Services поверх модели скрипта линка, кнопки — настоящие
обработчики бота сервера; шлюз — настоящий GatewayServices сцены подключения
командой (подключён, работает со своим ботом). Между ними — тела ровно те, что
строит отправитель: документ, который ушёл в сессию слушателя (или собрал
сервер при подключении шлюза), применяется шлюзом, его ответ и снимок
(`gw_snapshot` самого шлюза) возвращаются серверу. Перезапуск процесса агента
после смены env — подменой `config.BOT_TOKEN`, как его прочёл бы новый процесс.

Путь «убрать»: решение записано у слота → документ несёт раздел `bot` «без
бота» → шлюз убирает строку BOT_TOKEN из своего env и просит перезапуск →
ответ «применено» → снимок без адаптера → карточка слота говорит «бота нет»,
документ больше не расходится. Обратно: новый токен кнопкой снимает решение,
раздел `bot` везёт токен, шлюз его ставит, карточка — прежняя, с ботом.

Шлюз прежней формы (без `id1` в hello): кнопки «убрать» у него нет, документ —
прежней формы без раздела `bot`; решение, записанное, пока шлюз говорил новой
формой, после понижения формы шлюзу не уходит, и бот шлюза остаётся.

Цена ошибки: раздел «без бота», не дошедший до шлюза, — токен на сервере уже
стёрт, бот шлюза жив, и аварийно сменить его токен с сервера нечем; карточка,
расходящаяся с шлюзом, — документ уходит на каждом такте или человека ведут в
чат, которого нет; решение «без бота», пережившее новый токен, — бот шлюза
выключается снова на следующем документе; раздел `bot` шлюзу прежнего выпуска
— он отвергает документ целиком, и подсети с ним не доезжают.
"""
from __future__ import annotations

import pytest

from awgbot.bot import gwbot
from awgbot.bot import keyboards as kb
from awgbot.bot.callbacks import GwSlotCB, SetCB
from awgbot.bot.handlers import settings as sh
from awgbot.bot.texts.routing import card as tcard
from awgbot.common import config, idwire
from awgbot.common.gwchan import gwcfg, id1
from awgbot.proto import events as ev
from tests import eventkit
from awgbot.util import joinsas
from tests.conftest import FakeCallback, FakeMessage, FakeState
from tests.e2e import test_gateway_rekey_ui as _rekey
from tests.e2e import test_gateway_token_ui as _token
from tests.integration import _join_common as jc
from tests.integration import test_join_end_to_end as e2e
from awgbot.domain.services.gwchannel.common import chan

pytestmark = pytest.mark.integration


def _thin(services):
    """Обработчик над клиентом агента, позванный напрямую от администратора (tests/botagent.Thin)."""
    from awgbot.common import config as _config
    from tests.botagent import Thin
    services.ensure_admin_client()
    return Thin(services, _config.ADMIN_ID, role="admin")


admin, vps = jc.admin, jc.vps
server, pi = e2e.server, e2e.pi
listener = _rekey.listener
tg = _token.tg

ADMIN = config.ADMIN_ID
GW_BOT = "DUMMY_gw_bot"
NEW_TOKEN = _token.NEW                    # тот же бот, новый токен (двойник Telegram его знает)
NEW_GW = tuple(id1.gateway_caps())        # шлюз новой формы называет id1 всегда
PRIOR_GW = tuple(id1.CAPS_PRIOR)          # шлюз прежнего выпуска


# ── сцена ────────────────────────────────────────────────────────────────────

def _hello(srv, gw, caps=NEW_GW) -> None:
    """Сессия: hello шлюза с его возможностями и первое слово сервера в ответ."""
    srv.gwlink_session_opened(1, "5.0.0" if id1.CAP in caps else "4.2.0", 2, list(caps))
    gw.s.set_link_role(True, caps=list(id1.server_caps(caps)), bot="DUMMY_srv_bot")


def _snapshot(srv, gw) -> dict:
    """Снимок, который собрал сам шлюз, — серверу; возвращает принятый сервером."""
    rev = int((srv.gwlink_snapshot(1) or {}).get("rev") or 0) + 1
    assert srv.gwlink_snapshot_in(1, gw.s.gw_snapshot(), rev, True), "сервер не принял снимок шлюза"
    return srv.gwlink_snapshot(1)


def _restart(gw, monkeypatch) -> None:
    """Новый процесс агента: BOT_TOKEN — из env шлюза, имя бота — из getMe на старте."""
    token = e2e._env_token(gw)
    monkeypatch.setattr(config, "BOT_TOKEN", token)
    gw.s.bot_username, gw.s.bot_name = (GW_BOT, "DUMMY") if token else ("", "")


def _apply(srv, gw, doc: dict) -> dict:
    """Шлюз применяет документ, ответ — серверу словами слушателя (с уведомлениями)."""
    res = gw.s.apply_cfg(doc)
    before = {e.seq for e in eventkit.queued(srv)}
    _got, notes = srv.gwcfg_ack_take(1, res["ack"])
    # уведомления ответа и события очереди, выпущенные им
    res["notes"] = [n.kind for n in notes] + [e.kind for e in eventkit.queued(srv) if e.seq not in before]
    return res


def _present(sections: dict) -> set[str]:
    """Разделы, которые документ действительно везёт (у отсутствующего значение None)."""
    return {k for k, v in sections.items() if v is not None}


def _card(srv) -> dict:
    return chan(srv).cfg.card(srv.db.gateway(1), srv.gwlink_snapshot(1))


def _joined_with_bot(srv, gw, monkeypatch) -> None:
    """Шлюз подключён командой, говорит новой формой, работает со своим ботом;
    всё доехало — документу расходиться не в чем."""
    gw.join(srv.agent.join.issue()["command"])
    code = e2e._pair(srv, gw)
    assert srv.agent.join.code(1, srv.gwjoin(1)["id"], joinsas.show(code))["result"] == "ok"
    e2e._keys(srv, gw)
    _hello(srv, gw)
    _snapshot(srv, gw)
    res = _apply(srv, gw, srv.gwcfg_due(srv.db.gateway(1)))
    assert "bot" in res["ack"]["applied"] and res["restart"], res["ack"]
    _restart(gw, monkeypatch)
    assert gw.s.join_finish_start(GW_BOT)
    e2e._done(srv, gw)
    snap = _snapshot(srv, gw)
    assert [a["handle"] for a in snap["adapters"]] == [GW_BOT], snap.get("adapters")
    assert not gwbot.without_bot(srv.gateway_bot_is_off(1), srv.gwlink_agent_caps(1), snap), \
        "сцена: у шлюза с ботом карточка уже «без бота»"


def _acb(bot):
    nav = FakeMessage(chat_id=ADMIN, user_id=ADMIN, bot=bot)
    return FakeCallback(message=nav, user_id=ADMIN, bot=bot), nav


def _edits(nav):
    return [(t, m) for k, t, m in nav.sent if k == "edit_text"]


def _data(markup) -> list[str]:
    return [b.callback_data for r in markup.inline_keyboard for b in r]


async def _gtk(fake_bot, srv, key: str, state: FakeState | None = None):
    cb, nav = _acb(fake_bot)
    await _thin(srv)(sh.gwtoken_action, cb, SetCB(sec="gtk", act="do", key=key, val="1"), state=state or FakeState())
    return cb, nav


async def _prompt_data(fake_bot, srv) -> list[str]:
    """Кнопки приглашения к вводу токена слота 1 в «🔧 Сервис → 🤖 Токен шлюза»."""
    _, nav = await _gtk(fake_bot, srv, "ask")
    return _data(_edits(nav)[-1][1])


async def _card_text(fake_bot, srv) -> str:
    """Карточка слота 1 так, как её рисует бот сервера."""
    cb, nav = _acb(fake_bot)
    await _thin(srv)(sh.gw_slot_card, cb, GwSlotCB(action="card", slot=1), state=FakeState())
    return _edits(nav)[-1][0]


OFF_ASK = SetCB(sec="gtk", act="do", key="off_ask", val="1").pack()


def _assert_botless_and_in_sync(srv, gw) -> None:
    """Шлюз без бота, сервер видит то же: снимок без адаптера, отпечаток раздела
    `bot` снимка — тот же, что у документа, раздел не ждёт, не отказан и не идёт снова."""
    assert e2e._env_token(gw) == "" and config.BOT_TOKEN == "", "строка BOT_TOKEN осталась в env шлюза"
    snap = srv.gwlink_snapshot(1)
    assert snap["adapters"] == [], snap["adapters"]
    doc = srv.gwcfg_doc(srv.db.gateway(1))
    assert doc["sections"]["bot"] == {"p": ""} and snap["cfg"]["bot"] == doc["prints"]["bot"], \
        "отпечаток раздела bot у шлюза и у сервера разошёлся"
    got = _card(srv)
    assert "bot" not in got["due"] and "bot" not in got["failed"] and "bot" not in got["wait"], got
    # (обвязка в сцене подставная: env шлюза не встаёт, и его раздел расходится всегда — смотрим раздел bot)
    assert "bot" not in chan(srv).cfg.diff(srv.db.gateway(1), doc, snap["cfg"]), "раздел bot уходит снова"


# ── 1. «🚫 Убрать бота шлюза» насквозь ───────────────────────────────────────

async def test_removing_the_bot_of_an_online_gateway_reaches_it_and_the_card_says_no_bot(
        server, vps, pi, listener, fake_bot, monkeypatch):
    """Шлюз на связи: документ, ушедший в его сессию сразу после нажатия,
    шлюз применяет — BOT_TOKEN прочь из его env, ответ «применено» без
    уведомления об отказе; после перезапуска снимок без адаптера, карточка —
    строка «бота нет», расхождений нет."""
    _joined_with_bot(server, pi, monkeypatch)
    listener.open(1, caps=NEW_GW)
    assert OFF_ASK in await _prompt_data(fake_bot, server), "кнопки «убрать» у шлюза новой формы с ботом нет"
    await _gtk(fake_bot, server, "off")
    assert server.gateway_bot_is_off(1) and server.gw_bot_token(1) == "", "решение не записано или токен на сервере"
    task = listener.__dict__.get("_deliver_task")
    assert task is not None, "документ шлюзу на связи не позван"
    await task
    cfgs = [m for m in listener.sent(1) if m["t"] == "cfg"]
    assert cfgs and cfgs[-1]["bot"] == {"p": ""}, cfgs
    res = _apply(server, pi, cfgs[-1])
    assert "bot" in res["ack"]["applied"] and "bot" in res["changed"] and res["restart"], res["ack"]
    assert ev.evt_gateway_token_apply_failed not in res["notes"], res["notes"]
    assert e2e._env_token(pi) == "", "строка BOT_TOKEN осталась в env шлюза"
    _restart(pi, monkeypatch)
    _snapshot(server, pi)
    _assert_botless_and_in_sync(server, pi)
    assert await gwbot.no_bot(server, 1)
    assert tcard.NO_BOT_LINE in (await _card_text(fake_bot, server)).splitlines(), "в карточке нет строки «бота нет»"


async def test_removing_the_bot_of_an_offline_gateway_reaches_it_when_it_connects(
        server, vps, pi, fake_bot, monkeypatch):
    """Шлюз не на связи: решение ждёт; при подключении снимок ещё с ботом —
    сервер собирает документ «без бота», шлюз его применяет, карточка та же,
    что у шлюза на связи."""
    _joined_with_bot(server, pi, monkeypatch)
    server.gwlink_session_closed(1)
    await _gtk(fake_bot, server, "off")
    assert server.gateway_bot_is_off(1) and server.gw_bot_token(1) == ""
    _hello(server, pi)                                    # шлюз вышел на связь
    snap = _snapshot(server, pi)
    assert [a["handle"] for a in snap["adapters"]] == [GW_BOT], "сцена: бот шлюза ещё жив"
    doc = server.gwcfg_due(server.db.gateway(1))
    assert doc is not None and doc["bot"] == {"p": ""}, "решение не уехало при подключении"
    res = _apply(server, pi, doc)
    assert "bot" in res["ack"]["applied"] and res["restart"], res["ack"]
    _restart(pi, monkeypatch)
    _snapshot(server, pi)
    _assert_botless_and_in_sync(server, pi)
    assert tcard.NO_BOT_LINE in (await _card_text(fake_bot, server)).splitlines()


async def test_the_no_bot_document_twice_changes_nothing_the_second_time(server, vps, pi, fake_bot, monkeypatch):
    """Повтор того же документа (ответ потерялся, сервер прислал снова): шлюз
    без бота — «то же», без перезапуска и без нового «применено: бот»."""
    _joined_with_bot(server, pi, monkeypatch)
    server.gwlink_session_closed(1)
    await _gtk(fake_bot, server, "off")
    _hello(server, pi)
    _snapshot(server, pi)
    doc = server.gwcfg_due(server.db.gateway(1))
    assert _apply(server, pi, doc)["restart"]
    _restart(pi, monkeypatch)
    again = _apply(server, pi, doc)
    assert "bot" in again["ack"]["applied"] and not again["restart"] and "bot" not in again["changed"], again
    _snapshot(server, pi)
    _assert_botless_and_in_sync(server, pi)


# ── 2. новый токен слоту без бота ────────────────────────────────────────────

async def test_a_new_token_brings_the_bot_back_and_the_card_is_the_one_with_a_bot(
        server, vps, pi, fake_bot, tg, monkeypatch):
    """Слот без бота, «🤖 Токен шлюза» → новый токен: решение «без бота»
    снято, раздел `bot` везёт токен, шлюз его ставит; после перезапуска снимок
    с адаптером, карточка без строки «бота нет», кнопка «убрать» снова есть."""
    _joined_with_bot(server, pi, monkeypatch)
    server.gwlink_session_closed(1)
    await _gtk(fake_bot, server, "off")
    _hello(server, pi)
    _snapshot(server, pi)
    _apply(server, pi, server.gwcfg_due(server.db.gateway(1)))
    _restart(pi, monkeypatch)
    _snapshot(server, pi)
    assert await gwbot.no_bot(server, 1), "сцена: шлюз ещё с ботом"
    state = FakeState()
    await _gtk(fake_bot, server, "ask", state)
    assert await state.get_state() == "GatewayBotToken:value"
    msg = FakeMessage(text=NEW_TOKEN, chat_id=ADMIN, user_id=ADMIN, bot=fake_bot)
    await _thin(server)(sh.gwtoken_received, msg, state)
    assert not server.gateway_bot_is_off(1), "новый токен не снял решение «без бота»"
    assert server.gw_bot_token(1) == NEW_TOKEN and server.gateway_token_pushed(1, NEW_TOKEN)
    doc = server.gwcfg_due(server.db.gateway(1))
    assert doc is not None and doc["bot"] == {"p": idwire.PROVIDER, "token": NEW_TOKEN}, sorted(doc)
    res = _apply(server, pi, doc)
    assert "bot" in res["ack"]["applied"] and res["restart"] and res["notes"] == [], res
    assert e2e._env_token(pi) == NEW_TOKEN, "токен не записан в env шлюза"
    _restart(pi, monkeypatch)
    snap = _snapshot(server, pi)
    assert [a["handle"] for a in snap["adapters"]] == [GW_BOT]
    got = _card(server)
    assert not {"bot"} & (set(got["due"]) | set(got["failed"]) | set(got["wait"])), got
    now = server.gwcfg_doc(server.db.gateway(1))
    assert "bot" not in chan(server).cfg.diff(server.db.gateway(1), now, snap["cfg"]), "раздел bot уходит снова"
    assert not await gwbot.no_bot(server, 1)
    assert tcard.NO_BOT_LINE not in await _card_text(fake_bot, server), "у шлюза с ботом карточка «без бота»"
    assert OFF_ASK in await _prompt_data(fake_bot, server), "кнопка «убрать» не вернулась к шлюзу с ботом"


# ── 4. шлюз прежней формы ────────────────────────────────────────────────────

async def test_a_prior_form_gateway_has_no_remove_button_and_gets_no_bot_section(
        server, vps, pi, fake_bot, monkeypatch):
    """Шлюз прежнего выпуска (hello без id1): приглашение к токену прежнее,
    байт в байт; устаревшая кнопка «убрать» ничего не меняет; документ — прежней
    формы, без разделов новой; бот шлюза на месте."""
    _joined_with_bot(server, pi, monkeypatch)
    _hello(server, pi, PRIOR_GW)
    _, nav = await _gtk(fake_bot, server, "ask")
    assert _edits(nav)[-1][1] == kb.cancel_input("set_svc", 0), "приглашение шлюзу прежней формы не прежнее"
    cb, nav = await _gtk(fake_bot, server, "off")
    assert cb.answers[-1][1] is True and not _edits(nav), cb.answers
    assert not server.gateway_bot_is_off(1) and server.gw_bot_token(1) == e2e.TOKEN
    doc = server.gwcfg_doc(server.db.gateway(1))
    assert doc["form"] == gwcfg.SECTIONS and not {"bot", "admin"} & _present(doc["sections"]), doc["form"]


async def test_a_no_bot_decision_made_before_the_downgrade_never_reaches_the_prior_form(
        server, vps, pi, fake_bot, monkeypatch):
    """Бота убрали, пока шлюз говорил новой формой и был не на связи; шлюз
    вернули на прежний выпуск: документ ему — прежней формы без разделов `bot`
    и `token` (токен с сервера стёрт), шлюз его принимает целиком, своего бота
    не теряет и не перезапускается; снимок прежней формы называет его бота."""
    _joined_with_bot(server, pi, monkeypatch)
    server.gwlink_session_closed(1)
    await _gtk(fake_bot, server, "off")
    assert server.gateway_bot_is_off(1)
    _hello(server, pi, PRIOR_GW)                          # откат шлюза: hello без id1
    snap = _snapshot(server, pi)
    assert snap.get("agent_bot", {}).get("username") == GW_BOT and "adapters" not in snap, snap
    doc = server.gwcfg_doc(server.db.gateway(1))
    assert doc["form"] == gwcfg.SECTIONS and not {"bot", "admin", "token"} & _present(doc["sections"]), \
        sorted(_present(doc["sections"]))
    body = gwcfg.build(doc["gen"], doc["hash"], doc["sections"], doc["form"])   # тело, которое уходит шлюзу
    assert not {"bot", "admin", "token"} & set(body), sorted(body)
    res = _apply(server, pi, body)
    assert not res["ack"]["failed"] and not res["restart"], res["ack"]
    assert not {"bot", "token"} & (set(res["ack"]["applied"]) | set(res["changed"])), res["ack"]
    assert e2e._env_token(pi) == e2e.TOKEN and config.BOT_TOKEN == e2e.TOKEN, "бот шлюза прежней формы пропал"
    assert "bot" not in _card(server)["due"]
