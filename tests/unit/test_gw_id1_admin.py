"""
Администратор шлюза в новой форме канала (возможность `id1`): описатель из
ответа сопряжения применяется сразу, раздел `admin` документа — только
вопросом человеку на шлюзе; ответ — в чате бота шлюза или операцией договора
`gw.answer` от `cli:root`; старт агента берёт администратора из окружения,
только пока участника нет.

Это защита шлюза от сервера. Цена ошибки: раздел `admin`, принятый молча, —
взломанный сервер прописывает свою привязку администратору шлюза и вместе с
разделом бота получает панель шлюза и его SSH-доступ; «оставить как есть», не
запомненное по отпечатку, — тот же вопрос на каждом документе; ответ на
устаревший отпечаток, принятый, — согласие на одно значение становится
согласием на другое; ответ не администратора — сервер или посторонний решает,
кому верит шлюз; старт, вернувший администратора из устаревшего окружения, —
принятое на шлюзе откатывается перезапуском.

Хост шлюза — `_Host` теста документа конфигурации; база и идентичность —
настоящие; файл окружения — во временном каталоге.
"""
from __future__ import annotations

import json
import time

import pytest

from awgbot.agent.gw import api as gw_api
from awgbot.agent.identity.model import BOUND_ELSEWHERE, BindingRef
from awgbot.agent.kernel import tables
from awgbot.agent.kernel.actlog import ActionLog
from awgbot.agent.kernel.idem import DbIdem
from awgbot.common import config
from awgbot.common.gwchan import gwcfg, id1
from awgbot.domain import adminid
from awgbot.domain.gateway import GatewayServices
from awgbot.domain.gateway.agentmods import gw as gw_mods
from awgbot.proto.dispatch import Dispatcher, Session
from awgbot.proto.frame import Meta, Request
from awgbot.util import joinsas
from tests.unit import test_gw_cfg_apply as _apply
from tests.unit.test_gw_join_agent import JID, _server_side

pytestmark = pytest.mark.unit

conf_dir, svc, host = _apply.conf_dir, _apply.svc, _apply.host
SERVER_CAPS = list(id1.server_caps(id1.gateway_caps()))


def tg(subject: str, handle: str = "") -> dict:
    return {"p": "telegram", "s": subject, **({"h": handle} if handle else {})}


def _new_form(s) -> None:
    """Сервер назвал новую форму в своём первом сообщении."""
    s.set_link_role(True, caps=SERVER_CAPS)


def _doc(gen: int = 7, **sections) -> dict:
    return gwcfg.build(gen, _apply.DIGEST, {"env": dict(_apply.SAME_ENV), **sections}, id1.SECTIONS)


def _name_admin(s, *subjects: str) -> None:
    """Администратор шлюза с этими привязками Telegram (и терминалом) — как после сопряжения."""
    refs = [BindingRef(provider="telegram", subject=x, label="", handle="") for x in subjects]
    s.agent.identity.admin_put(refs + [BindingRef(provider="cli", subject="root", label="", handle="")])


def _telegram(s) -> list[str]:
    admin = s.agent.identity.admin()
    return [] if admin is None else [b.subject for b in admin.bindings if b.provider == "telegram"]


def _root_is_admin(s) -> bool:
    admin = s.agent.identity.admin()
    return admin is not None and any((b.provider, b.subject) == ("cli", "root") for b in admin.bindings)


@pytest.fixture()
def env_file(tmp_path, monkeypatch):
    """Файл окружения шлюза и номер администратора в окружении процесса — с откатом после теста."""
    path = tmp_path / "env"
    path.write_text("BOT_TOKEN=DUMMY\nADMIN_ID=111\n", encoding="utf-8")
    monkeypatch.setattr(config, "ENV_PATH", path)
    monkeypatch.setattr(config, "_ENV_ADMIN_ID", 111)
    monkeypatch.setenv("ADMIN_ID", "111")
    yield path
    adminid.stop()


# ── раздел admin: совпало, отличается, пусто ─────────────────────────────────

def test_the_same_descriptor_is_applied_without_a_question(svc, host):
    _new_form(svc)
    _name_admin(svc, "111")
    res = svc.apply_cfg(_doc(admin=[tg("111", "anna")]))
    assert "admin" in res["ack"]["applied"] and "admin" not in res["ack"]["wait"] and res["ask"] == []
    assert svc.cfg_questions() == [] and _telegram(svc) == ["111"]


@pytest.mark.parametrize("server, adds, drops", [
    ([tg("111"), tg("222", "bob")], [("222", "bob")], []),
    ([tg("333")], [("333", "")], [("111", "")]),
    ([], [], [("111", "")]),
])
def test_a_different_descriptor_is_a_question_and_changes_nothing(svc, host, server, adds, drops):
    _new_form(svc)
    _name_admin(svc, "111")
    res = svc.apply_cfg(_doc(admin=server))
    assert res["ack"]["wait"] == {"admin": id1.admin_print(server)} and "admin" in res["ask"]
    assert "admin" not in res["ack"]["applied"] and _telegram(svc) == ["111"], "раздел применён молча"
    q = svc.cfg_question("admin")
    assert [(b["s"], b["h"]) for b in q["adds"]] == adds and [(b["s"], b["h"]) for b in q["drops"]] == drops


@pytest.mark.parametrize("standing", ["nobody", "root_only"])
def test_an_empty_standing_is_a_question_too(svc, host, standing):
    """Шлюз без привязок Telegram — не заглушка: первая привязка вместе с ботом и есть панель шлюза."""
    _new_form(svc)
    if standing == "root_only":
        _name_admin(svc)
    res = svc.apply_cfg(_doc(admin=[tg("111")]))
    assert res["ack"]["wait"] == {"admin": id1.admin_print([tg("111")])} and res["ask"] == ["admin"]
    assert _telegram(svc) == []


@pytest.mark.parametrize("bad", [[{"p": "cli", "s": "root"}], [tg("111"), tg("111")], {"p": "telegram"},
                                 [tg(str(500 + i)) for i in range(5)]],
                         ids=["terminal", "duplicate", "not-a-list", "too-many"])
def test_an_admin_section_out_of_form_refuses_the_whole_document(svc, host, bad):
    _new_form(svc)
    _name_admin(svc, "111")
    res = svc.apply_cfg(_doc(admin=bad, server={"name": "awg-srv"}))
    assert set(res["ack"]["failed"]) == {"*"} and res["ack"]["applied"] == [] and res["ask"] == []
    assert _telegram(svc) == ["111"] and svc.cfg_questions() == []


def test_the_question_is_asked_once_per_value(svc, host):
    _new_form(svc)
    _name_admin(svc, "111")
    assert svc.apply_cfg(_doc(admin=[tg("222")]))["ask"] == ["admin"]
    assert svc.apply_cfg(_doc(gen=8, admin=[tg("222")]))["ask"] == [], "тот же вопрос показан снова"
    assert svc.apply_cfg(_doc(gen=9, admin=[tg("333")]))["ask"] == ["admin"], "новое значение — новый вопрос"


# ── «оставить как есть» ──────────────────────────────────────────────────────

def test_keeping_is_remembered_by_the_server_print(svc, host):
    _new_form(svc)
    _name_admin(svc, "111")
    server = [tg("222")]
    svc.apply_cfg(_doc(admin=server))
    answer = gw_mods(svc).cfg.answer("admin", False)
    assert answer["ok"] and not answer["accepted"] and _telegram(svc) == ["111"]
    assert svc.cfg_answer_ack(answer)["declined"] == {"admin": id1.admin_print(server)}
    again = svc.apply_cfg(_doc(gen=8, admin=server))
    assert again["ack"]["declined"] == {"admin": id1.admin_print(server)} and again["ask"] == []
    assert svc.cfg_questions() == [], "то же значение спрошено снова"
    other = svc.apply_cfg(_doc(gen=9, admin=[tg("333")]))
    assert other["ask"] == ["admin"] and svc.cfg_questions() == ["admin"]


# ── «принять» из чата бота шлюза ─────────────────────────────────────────────

def test_accepting_in_the_chat_replaces_the_telegram_bindings_and_keeps_the_terminal(svc, host, env_file):
    _new_form(svc)
    _name_admin(svc, "111")
    server = [tg("222", "bob"), tg("333")]
    svc.apply_cfg(_doc(admin=server))
    answer = gw_mods(svc).cfg.answer("admin", True)
    assert answer["ok"] and answer["accepted"] and answer["note"] == {"state": "ok"}
    assert _telegram(svc) == ["222", "333"] and _root_is_admin(svc)
    assert svc.cfg_answer_ack(answer)["applied"] == ["admin"]
    assert svc.cfg_questions() == [] and svc.cfg_fingerprints()["admin"] == id1.admin_print(server)
    lines = env_file.read_text(encoding="utf-8").splitlines()
    assert lines.count("ADMIN_ID=222") == 1 and "BOT_TOKEN=DUMMY" in lines and config.admin_env() == 222


def test_accepting_an_empty_descriptor_takes_the_admin_id_line_away(svc, host, env_file):
    _new_form(svc)
    _name_admin(svc, "111")
    svc.apply_cfg(_doc(admin=[]))
    assert gw_mods(svc).cfg.answer("admin", True)["ok"]
    assert _telegram(svc) == [] and _root_is_admin(svc), "терминал шлюза ушёл вместе с привязками"
    assert env_file.read_text(encoding="utf-8").splitlines() == ["BOT_TOKEN=DUMMY"] and config.admin_env() == 0


def test_an_account_of_another_participant_fails_and_the_question_stays(svc, host):
    _new_form(svc)
    _name_admin(svc, "111")
    svc.agent.identity.peer_admin_put([BindingRef(provider="telegram", subject="222", label="", handle="")])
    svc.apply_cfg(_doc(admin=[tg("222")]))
    answer = gw_mods(svc).cfg.answer("admin", True)
    assert answer["ok"] and answer["failed"] and answer["note"]["state"] == "fail"
    assert _telegram(svc) == ["111"] and svc.cfg_questions() == ["admin"]
    assert set(svc.cfg_answer_ack(answer)["failed"]) == {"admin"}
    assert BOUND_ELSEWHERE not in answer["failed"], "причина — словами, не кодом"


def test_a_local_change_while_asking_drops_the_question(svc, host):
    """Привязки поменяли на шлюзе (код администратора) — вопрос о прежнем стоящем снят без памятки."""
    _new_form(svc)
    _name_admin(svc, "111")
    svc.apply_cfg(_doc(admin=[tg("222")]))
    _name_admin(svc, "444")
    assert svc.cfg_questions() == [] and gw_mods(svc).cfg.answer("admin", True)["ok"] is False


def test_a_document_without_the_section_drops_the_question(svc, host):
    _new_form(svc)
    _name_admin(svc, "111")
    svc.apply_cfg(_doc(admin=[tg("222")]))
    res = svc.apply_cfg(_doc(gen=8))
    assert svc.cfg_questions() == [] and "admin" not in res["ack"]["wait"] and _telegram(svc) == ["111"]


# ── операции договора: вопросы и ответ с отпечатком ──────────────────────────

class _Wire:
    """Диспетчер агента шлюза: права — модулем прав агента, журнал действий — его ядром."""

    def __init__(self, s) -> None:
        kernel = s.db._kernel
        with kernel.tx(immediate=True):
            tables.ensure_services(kernel.conn())
        self.kernel = kernel
        self.d = Dispatcher(classes=frozenset({"bot", "cli"}), primary=frozenset({"bot", "cli"}), greeter=None,
                            actor_rules={"bot": ("telegram:",), "cli": ("cli:root",)}, idem=DbIdem(kernel),
                            authorize=s.agent.access.authorize, authorize_args=s.agent.access.authorize_args,
                            on_act=ActionLog(kernel).on_act, read_scope=kernel.snapshot)
        self.d.add("gw", gw_api.Api, s.agent.gw)
        self.n = 0

    def call(self, client: str, actor: str, method: str, **params):
        self.n += 1
        return self.d.handle(Session(client), Request(f"gw.{method}", params, Meta(actor, idem=f"k{self.n}"),
                                                      self.n))[0]

    def journal(self) -> list[tuple]:
        return [tuple(r) for r in self.kernel.conn().execute("SELECT actor, op, outcome FROM action_log ORDER BY id")]


def _asked(s, server) -> str:
    _new_form(s)
    _name_admin(s, "111")
    s.apply_cfg(_doc(admin=server))
    return id1.admin_print(server)


def test_the_questions_name_the_section_the_difference_and_the_server_print(svc, host):
    want = _asked(svc, [tg("111"), tg("222", "bob")])
    got = _Wire(svc).call("cli", "cli:root", "questions")
    assert got.error is None
    assert [(q["section"], q["server_print"]) for q in got.result] == [("admin", want)]
    assert got.result[0]["adds"] == [{"subject": "222", "handle": "bob"}] and got.result[0]["drops"] == []


def test_root_answers_with_the_print_and_the_server_gets_the_answer_in_the_queue(svc, host, env_file):
    want = _asked(svc, [tg("222")])
    w = _Wire(svc)
    got = w.call("cli", "cli:root", "answer", section="admin", server_print=want, accept=True)
    assert got.error is None and got.result == {"state": "ok", "section": "admin", "accepted": True, "why": "",
                                                "how": "", "back_why": ""}
    assert _telegram(svc) == ["222"] and _root_is_admin(svc)
    ack = svc.cfg_ack_pending_get()
    assert ack["applied"] == ["admin"] and ack["gen"] == 7, "ответ серверу не встал в очередь cfg_ack"
    assert ("cli:root", "gw.answer", "ok") in w.journal()
    again = w.call("cli", "cli:root", "answer", section="admin", server_print=want, accept=True)
    assert again.result["state"] == "stale", "второй ответ на решённый вопрос принят"


def test_the_gateway_admin_answers_in_the_bot_of_the_gateway(svc, host, env_file):
    want = _asked(svc, [tg("111"), tg("222")])
    got = _Wire(svc).call("bot", "telegram:111", "answer", section="admin", server_print=want, accept=False)
    assert got.error is None and got.result["state"] == "ok" and _telegram(svc) == ["111"]
    assert svc.cfg_ack_pending_get()["declined"] == {"admin": want}


def test_an_answer_to_another_server_value_is_stale(svc, host):
    _asked(svc, [tg("222")])
    got = _Wire(svc).call("cli", "cli:root", "answer", section="admin", server_print=id1.admin_print([tg("333")]),
                          accept=True)
    assert got.result["state"] == "stale" and _telegram(svc) == ["111"] and svc.cfg_questions() == ["admin"]
    assert svc.cfg_ack_pending_get() == {}, "серверу ушёл ответ на значение, которого человек не видел"


@pytest.mark.parametrize("client, actor", [("bot", "telegram:999"), ("bot", "telegram:222")])
def test_an_answer_from_someone_who_is_not_the_gateway_admin_is_refused(svc, host, client, actor):
    want = _asked(svc, [tg("222")])
    got = _Wire(svc).call(client, actor, "answer", section="admin", server_print=want, accept=True)
    assert got.error is not None and got.error.name == "denied"
    assert _telegram(svc) == ["111"] and svc.cfg_questions() == ["admin"]


def test_a_question_that_is_not_there_is_stale(svc, host):
    _new_form(svc)
    _name_admin(svc, "111")
    got = _Wire(svc).call("cli", "cli:root", "answer", section="mail", server_print="ab" * 8, accept=True)
    assert got.result["state"] == "stale"


# ── сопряжение: описатель сразу ──────────────────────────────────────────────

class _Joining(GatewayServices):
    def __init__(self, tmp_path, db):
        super().__init__(db)
        self._join_file = str(tmp_path / "join.json")
        self._join_status_file = str(tmp_path / "join.status")
        self.env = tmp_path / "join-env"

    def _cfg_env_path(self):
        return str(self.env)


def _paired(tmp_path, db) -> tuple[_Joining, bytes]:
    s = _Joining(tmp_path, db)
    s._join_save({"id": JID, "slot": 2, "version": "5.0.0", "expires": int(time.time()) + 3600,
                  "channel_port": 8787, "state": "pairing", "name": ""})
    body, _code, kp = _server_side(s.join_hello())
    s.join_eph_in(body)
    return s, kp


def _box(admin: list, adapters: list | None = None, name: str = "Шлюз 2") -> dict:
    return {"admin": admin, "server_adapters": adapters or [], "slot": 2, "name": name}


@pytest.mark.parametrize("admin", [[], [tg("500")], [tg("500", "anna"), tg("501"), tg("502"), tg("503")]],
                         ids=["empty", "one", "four"])
def test_the_join_answer_names_the_admin_by_the_descriptor_with_the_terminal(tmp_path, db, admin):
    s, kp = _paired(tmp_path, db)
    s.env.write_text("ADMIN_ID=1\n", encoding="utf-8")
    assert s.join_ok_in({"box": joinsas.seal(kp, _box(admin))})
    assert _telegram(s) == [e["s"] for e in admin] and _root_is_admin(s)
    lines = [ln for ln in s.env.read_text(encoding="utf-8").splitlines() if ln]
    assert lines == ([f"ADMIN_ID={admin[0]['s']}"] if admin else []), "строка ADMIN_ID — не основная привязка"
    assert s.join_state()["state"] == "accepted", "без привязок Telegram сопряжение не идёт дальше"


def test_the_join_answer_keeps_the_server_bot_and_the_slot_name(tmp_path, db):
    s, kp = _paired(tmp_path, db)
    adapters = [{"p": "telegram", "handle": "DUMMY_srv_bot", "name": "DUMMY"}]
    assert s.join_ok_in({"box": joinsas.seal(kp, _box([tg("500")], adapters, name=""))})
    st = s.join_state()
    assert st["server_bot"] == "DUMMY_srv_bot" and st["name"] == "Шлюз 2", "пустое имя затёрло имя из команды"


def test_a_join_answer_of_the_prior_form_is_refused_like_an_undecrypted_one(tmp_path, db):
    s, kp = _paired(tmp_path, db)
    box = joinsas.seal(kp, {"admin_id": 500, "server_bot": "DUMMY_srv_bot", "slot": 2, "name": "Шлюз 2"})
    assert s.join_ok_in({"box": box}) is False
    assert s.agent.identity.admin() is None and not s.env.exists() and s.join_state()["state"] == "pairing"


def test_the_join_answer_again_after_a_break_changes_nothing(tmp_path, db):
    s, kp = _paired(tmp_path, db)
    box = joinsas.seal(kp, _box([tg("500")]))
    assert s.join_ok_in({"box": box})
    _name_admin(s, "777")
    assert s.join_ok_in({"box": box}) and _telegram(s) == ["777"], "повтор join_ok переписал администратора"


# ── старт агента: окружение — только пока участника нет ─────────────────────

def test_the_start_does_not_follow_the_environment_once_the_admin_is_there(svc, env_file):
    _name_admin(svc, "500")
    adminid.start_gateway(svc)
    assert _telegram(svc) == ["500"], "старт вернул администратора из окружения"
    assert config.ADMIN_ID == 500 and "ADMIN_ID=500" in env_file.read_text(encoding="utf-8").splitlines()
    _name_admin(svc, "600")
    assert config.ADMIN_ID == 600, "принятое на шлюзе действует только после перезапуска"


def test_the_start_takes_the_admin_from_the_environment_while_there_is_none(svc, env_file):
    adminid.start_gateway(svc)
    assert _telegram(svc) == ["111"] and _root_is_admin(svc)


def test_the_gateway_modules_see_the_same_identity(svc):
    """Документ и сопряжение называют администратора в той же идентичности, что видит модуль прав."""
    assert gw_mods(svc).cfg.identity is svc.agent.identity is gw_mods(svc).join.identity


def test_the_answer_body_is_json_ready(svc, host):
    want = _asked(svc, [tg("222")])
    got = _Wire(svc).call("cli", "cli:root", "questions")
    assert json.loads(json.dumps(got.result))[0]["server_print"] == want


# ── экран вопроса в чате бота шлюза ──────────────────────────────────────────

def test_the_chat_question_shows_numbers_always_and_names_when_known():
    from awgbot.bot import keyboards as kb
    from awgbot.bot import texts
    q = {"section": "admin", "adds": [{"s": "222", "h": "bob"}, {"s": "333", "h": ""}],
         "drops": [{"s": "111", "h": ""}]}
    text = texts.cfg_question_text(q)
    assert "<code>222</code> (@bob)" in text and "<code>333</code>" in text and "<code>111</code>" in text
    assert "@" not in text.replace("(@bob)", ""), "имя показано там, где его не прислали"
    data = [b.callback_data for row in kb.gateway_cfg_question_kb("admin").inline_keyboard for b in row]
    assert any("cfg_ok!" in d and "admin" in d for d in data) and any("cfg_no" in d and "admin" in d for d in data)
    assert texts.QUESTION_STALE["admin"] and texts.cfg_pending_line(["admin"])
    for accepted, note in ((True, {"state": "ok"}), (True, {"state": "fail", "why": "DUMMY"}), (False, None)):
        assert texts.cfg_answer_text("admin", accepted, note) != texts.cfg_answer_text("mail", accepted, note)
