"""Шлюз, подключённый «Без бота», насквозь: выбор при выдаче команды →
сопряжение → первый документ → вопросы администратора и почты на шлюзе →
ответ с терминала шлюза по сокету агента (`awg-bot ask`) → ответ на документ
серверу → карточка слота на сервере. И ответ «принято, но не работает»:
почта с сервера сохранена, а вход в ящик не вышел.

Сервер — настоящие Services поверх модели скрипта линка; шлюз — настоящий
GatewayServices сцены подключения командой, без токена бота: в его env строки
BOT_TOKEN нет от начала до конца. Команды терминала — настоящие `tools/ask`
против живого сокета агента шлюза; ответ серверу уходит тем же путём, что в
процессе шлюза (порт Relay → клиент канала → `cfg_ack`), клиент канала здесь —
отправитель, чьё «слово в линк» сервер принимает словами слушателя. Почта
сервера и описатель его администратора — словами портов канала сервера; вход в
ящик — подмена IMAP прежнего слоя (сеть закрыта).

Цена ошибки: шлюз без бота, у которого вопрос не виден терминалу или ответ с
терминала не доходит до сервера, — карточка вечно «ждёт решения на шлюзе», а
отвечать больше негде (чата нет); ответ «принято, но не работает», ушедший
серверу отказом, — сервер шлёт почту снова и снова и твердит «ждёт решения»,
хотя человек уже решил; принятый, но не работающий ящик, о котором терминал
молчит, — аварийный выход по почте на шлюзе не действует, и никто не знает.
"""
from __future__ import annotations

import asyncio
import types

import pytest

from awgbot.agent.gw.channel.feeds import FeedsMixin
from awgbot.agent.gw.model import Answer
from awgbot.bot import gwbot
from awgbot.bot.callbacks import GwSlotCB
from awgbot.bot.handlers import settings as sh
from awgbot.bot.texts.routing import card as tcard
from awgbot.common import config, idwire
from awgbot.common.gwchan import gwcfg, id1
from awgbot.infra import mail as mailmod
from awgbot.proto import events as ev
from awgbot.runtime import linkclient
from awgbot.util import joinsas
from tests import eventkit
from tests.conftest import FakeCallback, FakeMessage, FakeState
from tests.integration import _join_common as jc
from tests.integration import test_gw_agent_socket as _sock
from tests.integration import test_join_end_to_end as e2e
from tools import agentcli, ask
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

ADMIN = config.ADMIN_ID
SECOND = "222000"                          # второй аккаунт администратора сервера
NEW_GW = tuple(id1.gateway_caps())
MINE = {"login": "gw-own@example.org", "password": "DUMMY-own", "imap_host": "imap.example.org",
        "imap_port": 993, "smtp_host": "smtp.example.org", "smtp_port": 465}
SERVERS = {"login": "awg-srv@example.org", "password": "DUMMY-srv", "imap_host": "imap.example.org",
           "imap_port": 993, "smtp_host": "smtp.example.org", "smtp_port": 465}
WHY = "DUMMY-imap-login-refused"


# ── сцена ────────────────────────────────────────────────────────────────────

def _snapshot(srv, gw) -> dict:
    rev = int((srv.gwlink_snapshot(1) or {}).get("rev") or 0) + 1
    assert srv.gwlink_snapshot_in(1, gw.s.gw_snapshot(), rev, True), "сервер не принял снимок шлюза"
    return srv.gwlink_snapshot(1)


def _card(srv) -> dict:
    return chan(srv).cfg.card(srv.db.gateway(1), srv.gwlink_snapshot(1))


def _telegram(gw) -> list[str]:
    got = gw.s.agent.identity.admin()
    return [] if got is None else [b.subject for b in got.bindings if b.provider == idwire.PROVIDER]


def _server_words(srv, monkeypatch) -> list[dict]:
    """Что сервер везёт шлюзу сверх обычного: свой ящик и второй аккаунт администратора."""
    two = [{"p": idwire.PROVIDER, "s": str(ADMIN)}, {"p": idwire.PROVIDER, "s": SECOND}]
    monkeypatch.setattr(srv.agent.chan.p.identity, "admin_descriptor", lambda: two)
    monkeypatch.setattr(srv.agent.chan.p.mail, "account", lambda: types.SimpleNamespace(**SERVERS))
    return two


def _joined_without_bot(srv, gw, monkeypatch) -> dict:
    """«Без бота» при подключении → код → постоянные ключи → новая форма →
    первый документ применён. На шлюзе свой ящик; у сервера — другой и второй
    аккаунт администратора: оба раздела — вопросом человеку на шлюзе.
    Возвращает ответ шлюза на документ."""
    srv.forget_gw_bot_token(1)                            # токена у сервера нет: выбрали «Без бота»
    gw.join(srv.agent.join.issue(no_bot=True)["command"])
    code = e2e._pair(srv, gw)
    assert srv.agent.join.code(1, srv.gwjoin(1)["id"], joinsas.show(code))["result"] == "ok"
    assert srv.gateway_bot_is_off(1), "верный код не записал решение «без бота»"
    e2e._keys(srv, gw)
    assert _telegram(gw) == [str(ADMIN)], "администратор из ответа сопряжения не назван"
    gw.s.email_save(MINE["login"], MINE["password"], MINE["imap_host"], MINE["imap_port"],
                    MINE["smtp_host"], MINE["smtp_port"])
    two = _server_words(srv, monkeypatch)
    srv.gwlink_session_opened(1, "5.0.0", 2, list(NEW_GW))
    gw.s.set_link_role(True, caps=list(id1.server_caps(NEW_GW)), bot="DUMMY_srv_bot")
    _snapshot(srv, gw)
    doc = srv.gwcfg_due(srv.db.gateway(1))
    assert doc is not None and doc["bot"] == {"p": ""} and doc["admin"] == two, sorted(doc or {})
    assert doc["mail"]["login"] == SERVERS["login"]
    res = gw.s.apply_cfg(doc)
    srv.gwcfg_ack_take(1, res["ack"])                     # как слушатель канала: ответ и события о нём
    assert config.BOT_TOKEN == "" and e2e._env_token(gw) == "", "у шлюза без бота появился токен"
    _snapshot(srv, gw)
    return res


class _Channel:
    """Клиент канала процесса шлюза с открытой сессией: очередь `cfg_ack` он
    отправляет настоящим телом (`flush_cfg_ack`), а слово в линк — это ответ
    серверу, который тот принимает словами слушателя."""

    def __init__(self, srv, gw) -> None:
        self.services = gw.s
        self._srv = srv
        self._writer = object()
        self.said: list[dict] = []
        self.notes: list[str] = []
        self.done = asyncio.Event()

    async def _send(self, t: str, body: dict, pad: int = 0) -> bool:
        assert t == "cfg_ack", t
        before = {e.seq for e in eventkit.queued(self._srv)}
        _got, notes = await asyncio.to_thread(self._srv.gwcfg_ack_take, 1, body)
        self.said.append(body)
        # уведомления ответа и события очереди, выпущенные им
        self.notes += [n.kind for n in notes] + [e.kind for e in eventkit.queued(self._srv) if e.seq not in before]
        return True

    async def flush_cfg_ack(self) -> bool:
        sent = await FeedsMixin.flush_cfg_ack(self)       # type: ignore[arg-type]
        self.done.set()                                   # очередь разобрана — ответ ушёл и снят
        return sent


def _acb(bot):
    nav = FakeMessage(chat_id=ADMIN, user_id=ADMIN, bot=bot)
    return FakeCallback(message=nav, user_id=ADMIN, bot=bot), nav


async def _card_text(fake_bot, srv) -> str:
    cb, nav = _acb(fake_bot)
    await _thin(srv)(sh.gw_slot_card, cb, GwSlotCB(action="card", slot=1), state=FakeState())
    return [t for k, t, _m in nav.sent if k == "edit_text"][-1]


def _wait_line(section: str) -> str:
    """Строка карточки «ждёт решения на шлюзе» для слота без бота — словами самой карточки."""
    got = tcard._cfg_lines({"wait": [section]}, {}, True)
    assert len(got) == 1, got
    return got[0]


async def _answer(path: str, chan: _Channel, argv: list[str], stdin=None) -> int:
    """Команда терминала шлюза; ответ ушёл серверу — дождаться его слова."""
    chan.done.clear()
    rc = await _sock._run(ask.main, argv, caller=_sock._link(path), stdin=stdin)
    if rc == agentcli.RC_OK:
        await asyncio.wait_for(chan.done.wait(), 10)
    return rc


# ── 3. «Без бота» при подключении, ответы с терминала ────────────────────────

async def test_a_botless_gateway_asks_on_its_terminal_and_the_answers_clear_the_card(
        server, vps, pi, fake_bot, monkeypatch, capsys):
    """Шлюз без бота: раздел «без бота» принят; первый документ с env и link
    доводит сопряжение — агент просит перезапуск полным входом (без бота),
    вопросы администратора и почты встали и видны терминалу; карточка
    слота на сервере — «бота нет» и обе строки «ждёт решения на шлюзе» в
    варианте без бота. Ответы `awg-bot ask` уходят серверу сразу; после них
    карточка ничего не ждёт, аккаунты администратора на шлюзе — серверные,
    почта — своя."""
    res = _joined_without_bot(server, pi, monkeypatch)
    assert "bot" in res["ack"]["applied"] and res["restart"], res["ack"]
    assert set(res["ask"]) == {"admin", "mail"}, res["ask"]
    waiting = [e.variant for e in eventkit.queued(server, ev.evt_gateway_answer_awaited)]
    assert sorted(waiting) == ["admin", "mail"], "шлюз без бота: каждый вопрос на шлюзе — событием"
    got = _card(server)
    assert set(got["wait"]) == {"admin", "mail"} and not {"admin", "mail", "bot"} & set(got["due"]), got
    assert await gwbot.no_bot(server, 1)
    text = (await _card_text(fake_bot, server)).splitlines()
    assert tcard.NO_BOT_LINE in text and _wait_line("admin") in text and _wait_line("mail") in text, text

    chan = _Channel(server, pi)
    monkeypatch.setattr(linkclient, "_client", chan)
    async with _sock._live(pi.s, monkeypatch) as path:
        listed = await _sock._run(ask.main, [], caller=_sock._link(path))
        shown = capsys.readouterr().out
        assert listed == agentcli.RC_OK and "sudo awg-bot ask accept admin" in shown and SECOND in shown, shown
        assert "sudo awg-bot ask accept mail" in shown, shown
        rc_admin = await _answer(path, chan, ["accept", "admin"], stdin=_sock._Tty(f"{_sock.HOST}\n"))
        rc_mail = await _answer(path, chan, ["keep", "mail"])
    assert (rc_admin, rc_mail) == (agentcli.RC_OK, agentcli.RC_OK), capsys.readouterr().err
    assert [sorted(b.get("applied") or []) for b in chan.said][0] == ["admin"], chan.said
    assert chan.said[1]["declined"] == {"mail": gwcfg.mail_print(SERVERS)}, chan.said
    assert chan.notes == [], chan.notes
    assert eventkit.queued(server, ev.evt_gateway_answer_awaited) == [], "ответили на шлюзе — ждать нечего"
    assert pi.s.cfg_ack_pending_get() == {}, "ответ остался в очереди шлюза"
    assert _telegram(pi) == [str(ADMIN), SECOND] and pi.s.email_account().login == MINE["login"]
    _snapshot(server, pi)
    got = _card(server)
    assert got["wait"] == [] and not {"admin", "mail"} & (set(got["due"]) | set(got["failed"])), got
    text = (await _card_text(fake_bot, server)).splitlines()
    assert _wait_line("admin") not in text and _wait_line("mail") not in text, text
    assert tcard.NO_BOT_LINE in text


# ── 5. «принято, но не работает» ─────────────────────────────────────────────

async def test_mail_accepted_on_the_terminal_that_does_not_log_in_is_an_accepted_section_on_the_server(
        server, vps, pi, fake_bot, monkeypatch, capsys):
    """Почта с сервера принята с терминала, вход в ящик не вышел: команда —
    успех с оговоркой и причиной; серверу — «применено» по почте, а не отказ; в
    карточке слота вопрос почты снят и отказа почты нет; на шлюзе — почта сервера."""
    _joined_without_bot(server, pi, monkeypatch)

    def refused(acc, timeout=15.0):
        raise mailmod.MailError(WHY)
    monkeypatch.setattr(mailmod, "check_imap", refused)
    monkeypatch.setattr(mailmod, "check_smtp", lambda acc, timeout=15.0: None)
    chan = _Channel(server, pi)
    monkeypatch.setattr(linkclient, "_client", chan)
    async with _sock._live(pi.s, monkeypatch) as path:
        await _sock._run(ask.main, [], caller=_sock._link(path))
        capsys.readouterr()
        rc = await _answer(path, chan, ["accept", "mail"], stdin=_sock._Tty(f"{_sock.HOST}\n"))
    out = capsys.readouterr()
    assert rc == agentcli.RC_OK, out.err
    warned = ask.outcome(Answer(state="ok", section="mail", accepted=True, why=WHY))[1]
    assert warned in out.out, out.out
    assert len(chan.said) == 1 and chan.said[0]["applied"] == ["mail"], chan.said
    assert not chan.said[0].get("failed") and not chan.said[0].get("declined"), chan.said
    assert chan.notes == [], chan.notes
    assert pi.s.email_account().login == SERVERS["login"], "почта сервера не сохранена на шлюзе"
    snap = _snapshot(server, pi)
    assert snap["cfg"]["mail"] == gwcfg.mail_print(SERVERS)
    got = _card(server)
    assert "mail" not in got["wait"] and "mail" not in got["failed"] and "mail" not in got["due"], got
    assert "mail" not in (got.get("declined") or []), got
    text = (await _card_text(fake_bot, server)).splitlines()
    assert _wait_line("mail") not in text, text
