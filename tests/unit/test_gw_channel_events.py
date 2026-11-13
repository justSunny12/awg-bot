"""Итоги канала конфигурации шлюза — событиями очереди: смена ключей линка (правка
приглашения — первой попыткой), команда обновления, такт аплинка, настройки из копии на
сервере.

Цена ошибки: итог, который правкой приглашения сказать не вышло, теряется — человек не
узнаёт, что ключи линка вернулись на прежние или запрос отозван; итог, сказанный и правкой,
и событием, приходит дважды; событие, слова которого разошлись с прежними (вариант
повтора набора, «вернулся» против «не выполнено», дата копии), говорит человеку не то.
Очередь здесь настоящая и строгая: событие не по каталогу — отказ на месте выпуска.
"""
from __future__ import annotations

import logging
from types import SimpleNamespace

import pytest

from awgbot.agent.gw.cfg import _uplinkback
from awgbot.agent.gw.channel import upd as chan_upd
from awgbot.agent.gw.keep import _send
from awgbot.agent.gw.keep.ops import Keep
from awgbot.agent.gw.keep._ports import Ports as KeepPorts
from awgbot.domain.notices import fleet as nf
from awgbot.proto import events as ev
from awgbot.render import events as rev
from awgbot.render import words
from awgbot.render.gateway.server import RETRY_WORDS
from awgbot.runtime import linkclient
from awgbot.runtime.linkclient import rekey as lrk
from awgbot.util import timeutil
from tests import eventkit
from tests.gwdocstand import KeepSvc, Stand

pytestmark = pytest.mark.unit

def _queue(tmp_path):
    return eventkit.queue_at(tmp_path / "ev.db")


def _text(row) -> str:
    """Слова события, как их соберёт интерфейс (чат бота сервера — без адреса)."""
    tpl = rev.find(row.kind, row.variant, row.role)
    assert tpl is not None, row.name
    return words.linked(tpl.marked(row.fields, timeutil.TZ), chats={"server_bot": None})


# ── смена ключей линка: правка приглашения, не вышло — событие ───────────────

class _Svc:
    """Сервисы клиента канала: ответы модуля смены ключей и очередь событий агента."""

    def __init__(self, events, **answers):
        self.agent = SimpleNamespace(events=events)
        self.answers = answers

    def rekey_next_in(self, msg):
        return self.answers["next_in"]

    def rekey_go(self, msg):
        return self.answers["go"]

    def rekey_cancel(self, msg):
        return self.answers["cancel"]

    def rekey_server_answered(self):
        return self.answers["answered"]

    def rekey_tick(self):
        return self.answers["tick"]


def _client(svc):
    class _C(lrk.RekeyMixin):
        services = svc
        _writer = None

        async def _send(self, kind, body, pad=0):
            return True

        def rekey_kick(self):
            pass
    return _C()


@pytest.fixture()
def chat(monkeypatch):
    """Крючок правки приглашения: записывает правки; `ok` — удалась ли."""
    got = SimpleNamespace(edits=[], ok=True, boom=False)

    async def edit(chat_id, message_id, text, **kw):
        if got.boom:
            raise RuntimeError("Telegram недоступен")
        got.edits.append((chat_id, message_id, text))
        return got.ok
    monkeypatch.setattr(linkclient, "_edit", edit)
    monkeypatch.setattr(linkclient, "_ask", None)
    return got


CASES = [
    ("next_in", {"reply": None, "replaced": [5, 42], "ask": False}, "_rekey_next",
     ev.evt_gateway_link_keys_superseded, ""),
    ("cancel", {"msg": [5, 42]}, "_rekey_cancel", ev.evt_gateway_link_keys_withdrawn, "cancelled"),
    ("go", {"ok": False, "error": "DUMMY", "msg": [5, 42]}, "_rekey_go", ev.evt_gateway_link_keys_failed, ""),
    ("answered", {"done": None, "say": "switched", "msg": [5, 42]}, "_rekey_answered",
     ev.evt_gateway_link_keys_switched, ""),
    ("tick", {"say": "expired", "msg": [5, 42]}, "rekey_tick", ev.evt_gateway_link_keys_withdrawn, "expired"),
    ("tick", {"say": "failed", "msg": [5, 42]}, "rekey_tick", ev.evt_gateway_link_keys_failed, ""),
]


async def _run(client, method):
    fn = getattr(client, method)
    if method in ("_rekey_next", "_rekey_cancel", "_rekey_go"):
        await fn({"id": "a1b2c3d4e5f6"})
    else:
        await fn()


@pytest.mark.parametrize("answer, res, method, kind, variant", CASES)
async def test_an_edited_invitation_says_the_outcome_and_no_event_follows(tmp_path, chat, answer, res, method,
                                                                         kind, variant):
    svc = _Svc(_queue(tmp_path), **{answer: res})
    await _run(_client(svc), method)
    assert [(c, m) for c, m, _t in chat.edits] == [(5, 42)]
    assert chat.edits[0][2] == lrk.EDIT_WORDS[res.get("say") or {
        "_rekey_next": "superseded", "_rekey_cancel": "withdrawn", "_rekey_go": "failed"}[method]]
    assert eventkit.queued(svc) == [], "итог сказан и правкой, и событием"


@pytest.mark.parametrize("answer, res, method, kind, variant", CASES)
async def test_an_invitation_that_cannot_be_edited_gives_the_event(tmp_path, chat, answer, res, method, kind,
                                                                  variant):
    chat.ok = False
    svc = _Svc(_queue(tmp_path), **{answer: res})
    await _run(_client(svc), method)
    [row] = eventkit.queued(svc)
    assert (row.kind, row.variant, row.role, row.pid, row.urgency) == (kind, variant, "admin", 0, "normal")
    assert row.fields == {} and _text(row) == chat.edits[0][2], "событие говорит не то, что правка"


async def test_without_a_known_invitation_the_outcome_goes_as_an_event_at_once(tmp_path, chat):
    svc = _Svc(_queue(tmp_path), tick={"say": "expired", "msg": None})
    await _client(svc).rekey_tick()
    assert chat.edits == [] and eventkit.said_names(svc) == [ev.name(ev.evt_gateway_link_keys_withdrawn, "expired")]


async def test_a_broken_edit_says_nothing_more_as_before(tmp_path, chat, caplog):
    """Крючок правки отказал исключением — строка в журнал, отдельного итога нет (как прежде:
    правка и отдельное сообщение шли одной попыткой)."""
    chat.boom = True
    svc = _Svc(_queue(tmp_path), cancel={"msg": [5, 42]})
    with caplog.at_level(logging.WARNING):
        await _client(svc)._rekey_cancel({"id": "a1b2c3d4e5f6"})
    assert eventkit.queued(svc) == [] and "итог смены ключей не ушёл" in caplog.text


async def test_quiet_outcomes_give_no_event(tmp_path, chat):
    """Без вопроса (auto) и устаревший link_go — человек ничего не начинал: ни правки, ни события."""
    svc = _Svc(_queue(tmp_path), go={"ok": False, "error": "x", "msg": [5, 42], "quiet": True},
               cancel={"msg": [5, 42], "auto": "i1"}, tick={"say": "", "msg": [5, 42]},
               answered={"done": None, "say": "", "msg": None})
    c = _client(svc)
    await c._rekey_go({"id": "x"})
    await c._rekey_cancel({"id": "x"})
    await c.rekey_tick()
    await c._rekey_answered()
    assert chat.edits == [] and eventkit.queued(svc) == []


async def test_services_without_an_agent_log_the_outcome_instead(chat):
    """Сервисы, собранные без агента, очереди не имеют: итог — строкой журнала, клиент не падает."""
    chat.ok = False

    class _Bare:
        def rekey_cancel(self, msg):
            return {"msg": [5, 42]}

    class _C(lrk.RekeyMixin):
        services = _Bare()
        _writer = None
    await _C()._rekey_cancel({"id": "x"})
    assert chat.edits == [(5, 42, lrk.WITHDRAWN)]


# ── команда обновления ───────────────────────────────────────────────────────

UPDATE_CASES = [("fleet", 0, "fleet"), ("", 0, "fleet"), ("catchup", 0, "retry"), ("follow", 2, "retry"),
                ("catchup", len(RETRY_WORDS), "final"), ("follow", 7, "final")]


@pytest.mark.parametrize("why, tries, variant", UPDATE_CASES)
@pytest.mark.parametrize("state", ["rolled_back", "refused", "failed"])
def test_a_failed_update_is_an_event_with_the_words_of_before(tmp_path, why, tries, variant, state):
    events = _queue(tmp_path)
    cmd = {"target": "v4.2.1", "prev": "v4.2.0", "error": "a <b> & c", "state": state, "why": why, "tries": tries}
    chan_upd.say_failed(events, cmd)
    [row] = eventkit.queued(events)
    assert (row.kind, row.variant, row.urgency) == (ev.evt_gateway_update_failed, variant, "silent")
    assert row.fields == {"version": "4.2.1", "prev": "4.2.0", "reason": "a <b> & c", "state": state, "tries": tries}
    assert _text(row) == nf.agent_update_failed("v4.2.1", "v4.2.0", "a <b> & c", None, state=state, why=why,
                                                tries=tries)


def test_a_failed_update_without_a_readable_previous_version_says_it_as_before(tmp_path):
    events = _queue(tmp_path)
    cmd = {"target": "v4.2.1", "prev": "", "error": "", "state": "failed", "why": "fleet", "tries": 0}
    chan_upd.say_failed(events, cmd)
    [row] = eventkit.queued(events)
    assert "prev" not in row.fields
    assert _text(row) == nf.agent_update_failed("v4.2.1", "", "", None, state="failed", why="fleet", tries=0)


@pytest.mark.parametrize("revert_to", ["v4.1.0", ""])
def test_a_reverted_set_is_an_event_with_the_words_of_before(tmp_path, revert_to):
    events = _queue(tmp_path)
    cmd = {"target": "v4.2.1", "prev": "v4.2.0", "revert_to": revert_to}
    chan_upd.say_reverted(events, cmd)
    [row] = eventkit.queued(events)
    assert (row.kind, row.urgency) == (ev.evt_gateway_reverted, "silent")
    assert _text(row) == nf.agent_reverted(revert_to or "v4.2.0", "v4.2.1")


async def test_the_update_outcome_goes_to_the_queue_of_the_services_agent(tmp_path):
    svc = SimpleNamespace(agent=SimpleNamespace(events=_queue(tmp_path)),
                          upd_cmd=lambda: {"target": "v4.2.1", "revert_to": "v4.2.0"})

    class _C(chan_upd.UpdMixin):
        services = svc
    await _C()._upd_notify("reverted")
    assert eventkit.said(svc) == [(ev.evt_gateway_reverted, "", "admin", 0)]


# ── такт аплинка: исходы вне документа ──────────────────────────────────────

def _cfg(tmp_path):
    return SimpleNamespace(events=_queue(tmp_path))


@pytest.mark.parametrize("ok", [True, False])
@pytest.mark.parametrize("pending", [True, False])
def test_a_recovered_transaction_is_an_event_with_the_words_of_the_document_line(tmp_path, ok, pending):
    c = _cfg(tmp_path)
    _uplinkback._say_recovered(c, (ok, pending))
    [row] = eventkit.queued(c)
    kind = ev.evt_gateway_uplink_rolled_back if ok else ev.evt_gateway_uplink_rollback_failed
    assert (row.kind, row.variant) == (kind, "deferred" if pending else "interrupted")
    assert _text(row) == _uplinkback.recovered_note((ok, pending))


def test_no_recovery_no_event(tmp_path):
    c = _cfg(tmp_path)
    _uplinkback._say_recovered(c, None)
    assert eventkit.queued(c) == [] and _uplinkback.recovered_note(None) == ""


@pytest.mark.parametrize("res, variant", [
    ({"ok": False, "state": "refused", "error": "ОШИБКА: <x>"}, "refused"),
    ({"ok": False, "state": "refused", "error": ""}, "refused"),
    ({"ok": False, "state": "reverted", "error": "не поднялся"}, "reverted"),
    ({"ok": False, "state": "revert_failed", "error": "e", "back_why": "откат отложен: x"}, "revert_failed"),
    ({"ok": False, "state": "revert_failed", "error": "e", "back_why": ""}, "revert_failed"),
])
def test_a_failed_emergency_attempt_is_an_event_with_the_words_of_the_document_line(tmp_path, res, variant):
    c = _cfg(tmp_path)
    _uplinkback._say_failed(c, res)
    [row] = eventkit.queued(c)
    assert (row.kind, row.variant) == (ev.evt_gateway_uplink_apply_failed, variant)
    assert _text(row) == _uplinkback.fail_note(res)


@pytest.mark.parametrize("same", [True, False])
def test_the_emergency_event_says_what_the_document_line_said(tmp_path, same):
    c = _cfg(tmp_path)
    c.events.emit(ev.evt_gateway_uplink_emergency_applied, "", {"same_device": same})
    [row] = eventkit.queued(c)
    assert _text(row) == _uplinkback.emergency_note(same)


# ── настройки того же устройства из копии на сервере ─────────────────────────

class _KeepHost:
    """Настройки и файл файервола шлюза в памяти."""
    settings_error = OSError

    def __init__(self, broken: bool = False):
        self.values: dict = {}
        self.broken = broken

    def setting(self, key):
        return self.values.get(key)

    def setting_put(self, key, value):
        if self.broken:
            raise ValueError("app.yaml только для чтения")
        self.values[key] = value

    def settings_drop(self, keys):
        for key in keys:
            self.values.pop(key, None)

    def fw_env(self):
        return {}

    def fw_check(self, key, value):
        pass

    def fw_write(self, values):
        pass


def _keep(tmp_path, *, broken: bool = False):
    st = Stand()
    svc = KeepSvc()
    events = _queue(tmp_path)
    k = Keep(clock=st.clock, ports=KeepPorts(db=lambda: st.db, svc=svc, host=_KeepHost(broken)),  # type: ignore[arg-type]
             events=events)
    st.db.state["agent_first_start_at"] = st.clock.moment()
    st.db.state[_send.GW_KEEP_BASE_KEY] = _send.keep_print(k)     # новая установка, ничего не правили
    return k, events


SERVER_BLOCK = {"conf": {"app.gateway.handshake_max_age": 600}, "fw": {}, "mail": None}


@pytest.mark.parametrize("at, field", [
    ("2026-01-15T12:00:00+05:00", "2026-01-15T12:00:00+05:00"),
    ("2026-01-15T12:00:00", "2026-01-15T12:00:00+03:00"),       # без пояса — пояс хранения, как читали слова
    ("вчера", None), ("", None),
])
def test_settings_of_the_same_device_go_silently_with_the_date_of_the_copy(tmp_path, at, field):
    k, events = _keep(tmp_path)
    assert k.back_in({"why": "same", "items": SERVER_BLOCK, "hash": "h1", "at": at}) == {"action": "send"}
    [row] = eventkit.queued(events)
    assert (row.kind, row.urgency) == (ev.evt_backup_gateway_settings_returned, "silent")
    assert row.fields["groups"] and row.fields.get("at") == field, row.fields
    from awgbot.domain.notices import gateway as ng
    assert _text(row) == ng.keep_received(row.fields["groups"], at), "слова разошлись с прежними"


def test_settings_that_did_not_apply_say_why_and_wait(tmp_path):
    k, events = _keep(tmp_path, broken=True)
    assert k.back_in({"why": "same", "items": SERVER_BLOCK, "hash": "h1"}) == {"action": "wait"}
    [row] = eventkit.queued(events)
    assert (row.kind, row.urgency) == (ev.evt_backup_gateway_settings_not_returned, "silent")
    assert row.fields == {"reason": "app.yaml только для чтения"}


def test_a_question_and_the_same_block_say_nothing(tmp_path):
    k, events = _keep(tmp_path)
    assert k.back_in({"why": "restore", "items": SERVER_BLOCK, "hash": "h2"})["action"] == "ask"
    assert k.back_in({"why": "device", "items": {"conf": {}, "fw": {}, "mail": None}, "hash": "h3"}) == {
        "action": "send"}
    assert eventkit.queued(events) == []
