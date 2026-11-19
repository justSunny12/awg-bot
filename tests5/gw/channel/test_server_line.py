"""Первое слово сервера и «что сервер сказал о себе»: `role` своей линии — сессия и `server()`; другая линия —
сессия закрыта и `State.need`; слово не формы 5.x — поставщику `ForeignServer` как есть (или никому), сессия
закрыта как порча, `need` пуст; сопряжение — `joining`.

Цена ошибки: шлюз работает с сервером другой линии и применяет то, чего не понимает; бот шлюза не может сказать
«обнови шлюз» или «сервер на другой линии»; сервер 4.2.x считается порчей без следа, и пакет перехода не узнаёт,
что шлюз застрял; версия сервера с мусором попадает на экран; адреса чужой сети в туннеле без предела.
"""
from __future__ import annotations

import pytest

from awgbot.agent.gw.channel.model import Server, State
from awgbot.agent.wire import envelope
from awgbot.proto.release import LINE, VERSION
from tests5.wire.gwchan import _make as words

from ._make import offline_state, wait


def _role_fields():
    return dict(active=True, standby=True, name="gw-one", lan_virtual=["10.200.3.0/24", "10.200.4.0/24"],
                adapters=[{"p": "telegram", "handle": "srv_one_bot", "name": "Srv one"}])


# ── role → server() ──────────────────────────────────────────────────────────

def test_the_role_is_what_the_server_said_of_itself(ch):
    ch.open(**_role_fields())
    assert ch.api.server() == Server(role="active", carries=True, standby=True, slot_name="gw-one", version=VERSION,
                                     bot="srv_one_bot", bot_name="Srv one",
                                     lan_virtual=("10.200.3.0/24", "10.200.4.0/24")), ch.api.server()


def test_a_standby_role_carries_no_users(ch):
    ch.open(active=False, standby=False)
    s = ch.api.server()
    assert (s.role, s.carries, s.standby) == ("standby", False, False), s


def test_an_active_role_over_a_dead_link_carries_no_users(ch):
    """«Несёт трафик» — роль активная и линк жив (`gw.host.link().alive`)."""
    ch.scene.alive = False
    ch.open(active=True)
    assert ch.api.server().carries is False


def test_a_server_without_its_bot_has_empty_bot_fields(ch):
    ch.open(adapters=[])
    s = ch.api.server()
    assert (s.bot, s.bot_name) == ("", ""), s


def test_a_new_role_mid_session_updates_the_server(ch):
    srv = ch.open(name="gw-one", lan_virtual=["10.200.3.0/24"])
    srv.role_again(name="gw-renamed", lan_virtual=["10.200.3.0/24", "10.200.9.0/24"])
    assert wait(lambda: ch.api.server().slot_name == "gw-renamed")
    assert ch.api.server().lan_virtual == ("10.200.3.0/24", "10.200.9.0/24")


def test_the_server_is_kept_between_sessions(ch):
    srv = ch.open(**_role_fields())
    said = ch.api.server()
    srv.peer.close()
    assert wait(lambda: not ch.api.state().online)
    assert ch.api.server().slot_name == said.slot_name and ch.api.server().version == VERSION


def test_a_role_with_a_version_out_of_form_mid_session_changes_nothing(ch):
    """Версия сервера — только X.Y.Z[.P]: слово с мусором в версии отброшено целиком, прежнее стоит."""
    srv = ch.open(name="gw-one")
    body = srv.role_body(name="gw-junk", server="5.0.0-beta<script>")
    body.pop("nonce")
    srv.raw_word("role", body)
    ch.mark()
    s = ch.api.server()
    assert (s.slot_name, s.version) == ("gw-one", VERSION), s


@pytest.mark.parametrize("nets", [
    [f"10.{i // 256}.{i % 256}.0/24" for i in range(65)],                # больше 64
    ["10.200.3.0/31"],                                                    # уже /30
    ["10.0.0.0/15"],                                                      # шире /16
    ["10.200.3.0/24", "not-a-net"],                                       # негодная запись
], ids=["over_64", "narrower_than_30", "wider_than_16", "junk"])
def test_tunnel_addresses_out_of_the_rule_are_not_shown_at_all(ch, nets):
    srv = ch.accept()
    srv.hello()
    srv.role_raw(lan_virtual=nets)                  # мимо словаря отправителя: правило держит приёмник
    assert wait(lambda: ch.api.state().online), "слово с негодными адресами сорвало сессию"
    assert ch.api.server().lan_virtual == (), ch.api.server().lan_virtual
    assert ch.api.server().slot_name == "gw-one", "остальное слово потеряно вместе с адресами"


def test_sixty_four_tunnel_subnets_from_slash_16_to_slash_30_are_kept(ch):
    nets = ["10.1.0.0/16"] + [f"10.200.{i}.0/30" for i in range(63)]
    ch.open(lan_virtual=nets)
    assert ch.api.server().lan_virtual == tuple(nets)


# ── другая линия ─────────────────────────────────────────────────────────────

def test_need_release_closes_the_session_and_says_which_release_this_gateway_needs(ch):
    ch.scene.part("gw.cfg", ["cfg"])
    srv = ch.accept()
    srv.hello()
    srv.need_release("6.0.1", "6.0.0")
    assert srv.peer.wait_closed(), "сессия с сервером другой линии не закрыта"
    assert wait(lambda: ch.api.state().need == "6.0.1"), ch.api.state()
    st = ch.api.state()
    assert st.online is False and st.need_here is True, st
    assert ch.scene.entries("opened") == [], "части получили сессию сервера другой линии"


def test_a_role_of_another_line_closes_the_session_and_sets_need(ch):
    ch.scene.part("gw.cfg", ["cfg"])
    srv = ch.accept(version="6.0.2", line="6.0.0")
    srv.hello()
    srv.role()
    srv.say("cfg", words.body("cfg"))
    assert srv.peer.wait_closed()
    assert wait(lambda: ch.api.state().need is not None), ch.api.state()
    st = ch.api.state()
    assert st.online is False and st.need_here is True and st.need == "6.0.2", st
    assert ch.scene.words() == [] and ch.scene.entries("opened") == []


def test_a_server_of_an_older_line_needs_the_server_to_update(ch):
    srv = ch.accept(version="4.9.0", line="4.9.0")
    srv.hello()
    srv.role()
    assert srv.peer.wait_closed()
    assert wait(lambda: ch.api.state().need is not None), ch.api.state()
    assert ch.api.state().need_here is False, ch.api.state()


def test_the_other_line_still_proves_the_link_alive(ch):
    srv = ch.accept()
    srv.hello()
    srv.need_release("6.0.1", "6.0.0")
    assert srv.peer.wait_closed()
    assert wait(lambda: ch.scene.updates.calls_of("alive") == [{"reason": "channel"}])


def test_a_session_of_the_same_line_clears_need(ch):
    srv = ch.accept()
    srv.hello()
    srv.need_release("6.0.1", "6.0.0")
    assert srv.peer.wait_closed()
    ch.redial()
    ch.open()
    assert ch.api.state().need is None and ch.api.state().need_here is False


# ── чужая форма ──────────────────────────────────────────────────────────────

def _foreign_first(srv):
    """Первое слово сервера 4.2.0 литералом: `role` без линии, с `caps` — постоянной части 5.x нет."""
    return srv.raw_first({"nonce": envelope.nonce_b64(srv.nonce), "active": True, "standby": False,
                          "name": "gw-one", "server": "4.2.0", "caps": ["id1", "keep1", "upd1"]})


def test_a_foreign_first_word_goes_to_the_provider_as_is_once_and_the_session_closes(ch):
    ch.scene.provider()
    ch.scene.part("gw.cfg", ["cfg"])
    srv = ch.accept()
    srv.hello()
    at = ch.clock.moment()
    _, raw = _foreign_first(srv)
    assert srv.peer.wait_closed(), "сессия с сервером чужой формы не закрыта"
    assert wait(lambda: ch.scene.entries("seen"))
    assert ch.scene.entries("seen") == [("seen", raw, at)], ch.scene.entries("seen")
    assert ch.api.state() == offline_state(), ch.api.state()
    assert ch.scene.entries("opened") == []


def test_without_a_provider_a_foreign_first_word_just_closes_the_session(ch):
    srv = ch.accept()
    srv.hello()
    _foreign_first(srv)
    assert srv.peer.wait_closed()
    assert ch.api.state() == offline_state()
    assert ch.api.server().version is None, "шлюз разобрал слово чужой формы"


def test_a_foreign_word_proves_the_link_alive(ch):
    srv = ch.accept()
    srv.hello()
    _foreign_first(srv)
    assert srv.peer.wait_closed()
    assert wait(lambda: ch.scene.updates.calls_of("alive") == [{"reason": "channel"}])


def test_a_provider_exception_changes_nothing_and_the_gateway_redials_by_the_pauses(ch):
    ch.scene.provider(raises=RuntimeError("DUMMY provider failure"))
    srv = ch.accept()
    srv.hello()
    _foreign_first(srv)
    assert srv.peer.wait_closed()
    assert ch.api.state() == offline_state()
    n = ch.net.count()
    ch.redial()
    assert ch.net.wait_dials(n + 1), "после исключения поставщика шлюз перестал подключаться"


def test_each_foreign_session_is_one_call(ch):
    ch.scene.provider()
    for _ in range(2):
        srv = ch.accept()
        srv.hello()
        _foreign_first(srv)
        assert srv.peer.wait_closed()
        ch.redial()
    assert wait(lambda: len(ch.scene.entries("seen")) == 2), ch.scene.entries("seen")


def test_a_first_word_with_a_bad_signature_is_not_the_provider_s_and_proves_nothing(ch):
    ch.scene.provider()
    srv = ch.accept()
    srv.hello()
    srv.raw_word("role", srv.role_body(), key=envelope.channel_key(words.WG_PUB))
    assert srv.peer.wait_closed()
    assert ch.scene.entries("seen") == [], "слово без подписи ушло поставщику"
    assert ch.scene.updates.calls_of("alive") == [], "неподписанное слово подтвердило жизнь процесса"
    assert ch.api.state() == offline_state()


# ── сопряжение ───────────────────────────────────────────────────────────────

def _join(ch):
    eph = envelope.b64u(b"\x03" * 32)
    ch.scene.part("gw.join", ["join_eph", "join_ok", "join_wrong", "join_refused", "join_done_ok"], port=9123,
                  hello={"join": "0123456789abcdef", "eph": eph, "host": "gw-host"})
    srv = ch.accept()
    hello = srv.hello()
    assert hello.body["join"] == "0123456789abcdef"
    at = ch.clock.moment()
    srv.join_eph(envelope.b64u(b"\x04" * 32))
    return srv, at


def test_a_join_session_is_joining(ch):
    """Сессия сопряжения — тоже сессия на связи (как и прежде: `online`), с признаком `joining`; частям
    `opened` не зовётся."""
    srv, at = _join(ch)
    assert wait(lambda: ch.api.state().joining), ch.api.state()
    assert ch.api.state() == State(online=True, since=at, joining=True, need=None, need_here=False), ch.api.state()
    assert [k for k, _ in ch.scene.words("gw.join")] == ["join_eph"]
    assert ch.scene.entries("opened") == []
    assert LINE == srv.line


def test_a_join_session_carries_only_the_words_of_pairing_and_the_key_switch_result(ch):
    """В сессии сопряжения сервер разбирает только слова сопряжения и итог перехода ключей (`link_done`): прочее
    он счёл бы нарушением — канал такое не отправляет."""
    srv, _ = _join(ch)
    assert wait(lambda: ch.api.state().joining)
    assert ch.api.send("cfg_ack", words.body("cfg_ack")) is False
    assert ch.api.send("link_done", words.body("link_done")) is True
    assert srv.take().kind == "link_done"
