"""Сервер о слоте шлюза без своего бота (`agent/slots/_awaited` и места выпуска): раздел
документа, ключи линка или настройки из резервной копии ждут решения на шлюзе — одно событие
на ожидание; на шлюзе лежат непрочитанные уведомления (поле `attn` снимка) — одно событие на
появление. Ждущее снимает конец ожидания: ответ по разделу, ответ на другой документ, выход
из «шлюз спросил», принятый блок, счётчик вернулся к нулю, замена устройства, снятие слота.

Цена ошибки: событие на каждый повтор ответа шлюза — шум администратору; ждущее, которое
никто не снял, — человек идёт на шлюз отвечать на вопрос, которого уже нет; событие о шлюзе
с ботом — второе место для того, что человек и так видит в чате шлюза; поле, которого нет,
прочитанное как «ноль» или как «есть», — неправда в карточке и в очереди.
"""
from __future__ import annotations

import base64

import pytest

from awgbot.agent.kernel import keys
from awgbot.agent.slots import _awaited
from awgbot.agent.slots.link.store import slot_key
from awgbot.agent.slots.token.ops import BOT_OFF_KEY
from awgbot.common.gwchan import gwcfg, gwkeep, gwsnapshot, id1
from awgbot.proto import events as ev
from tests import eventkit
from tests import slotschanstand, slotslinkstand

pytestmark = pytest.mark.unit

ANSWER = ev.evt_gateway_answer_awaited
UNREAD = ev.evt_gateway_notices_unread
PRIV = base64.b64encode(b"\x11" * 32).decode()
PEER = base64.b64encode(b"\x22" * 32).decode()
UPLINK_CONF = (f"[Interface]\nPrivateKey = {PRIV}\nAddress = 10.8.1.5/32\n\n"
               f"[Peer]\nPublicKey = {PEER}\nEndpoint = 203.0.113.10:443\nAllowedIPs = 0.0.0.0/0\n")


@pytest.fixture()
def ch(tmp_path):
    stand = slotschanstand.Stand(tmp_path / "chan.db")
    yield stand
    stand.close()


@pytest.fixture()
def ln(tmp_path):
    stand = slotslinkstand.Stand(tmp_path / "link.db")
    yield stand
    stand.close()


def _waiting(src) -> list[tuple[str, str, int]]:
    """(имя, вариант, слот) ждущих событий по порядку."""
    return [(e.kind, e.variant, e.fields["slot"]["id"]) for e in eventkit.queued(src)]


def _no_bot(ch, slot: int = 1) -> None:
    """Администратор убрал бота шлюза слота (возможности шлюза ещё неизвестны — действует решение)."""
    ch.w.bot_off.add(slot)


# ── документ: разделы, ждущие решения на шлюзе ───────────────────────────────

def test_each_waiting_section_is_said_once_and_a_repeat_is_silent(ch):
    ch.slot(1)
    _no_bot(ch)
    body = gwcfg.ack_build(2, "ab" * 8, wait={"uplink": "01" * 8, "mail": "02" * 8, "server": "03" * 8})
    ch.chan.cfg.ack_take(1, body)
    got = eventkit.queued(ch)
    assert [(e.kind, e.variant, e.role) for e in got] == [(ANSWER, "uplink", "admin"), (ANSWER, "mail", "admin")]
    assert got[0].fields == {"slot": {"id": 1, "name": "slot-1"}}, "отпечатка нет: аплинк сервера не собран"
    ch.chan.cfg.ack_take(1, body)
    assert len(eventkit.queued(ch)) == 2, "тот же ответ — молча"
    eventkit.take(ch)
    ch.chan.cfg.ack_take(1, body)
    assert eventkit.queued(ch) == [], "доставленное второй раз не говорится"


def test_an_answer_on_one_section_withdraws_only_its_event(ch):
    ch.slot(1)
    _no_bot(ch)
    ch.chan.cfg.ack_take(1, gwcfg.ack_build(2, "ab" * 8, wait={"uplink": "01" * 8, "mail": "02" * 8}))
    ch.chan.cfg.ack_take(1, gwcfg.ack_build(2, "ab" * 8, applied=["mail"]))
    assert _waiting(ch) == [(ANSWER, "uplink", 1)], "почта решена — её событие снято, аплинк ждёт"
    ch.chan.cfg.ack_take(1, gwcfg.ack_build(2, "ab" * 8, declined={"uplink": "01" * 8}))
    assert _waiting(ch) == [(ev.evt_gateway_uplink_declined, "", 1)], "отклонён — ожидания нет, есть отказ"


def test_an_answer_on_another_document_keeps_only_what_still_waits_with_the_same_print(ch):
    ch.slot(1)
    _no_bot(ch)
    ch.chan.cfg.ack_take(1, gwcfg.ack_build(2, "ab" * 8, wait={"uplink": "01" * 8, "mail": "02" * 8}))
    ch.chan.cfg.ack_take(1, gwcfg.ack_build(3, "cd" * 8, wait={"uplink": "01" * 8}))
    assert _waiting(ch) == [(ANSWER, "uplink", 1)], "другой документ без почты — её ждущее снято"
    ch.chan.cfg.ack_take(1, gwcfg.ack_build(4, "ef" * 8, wait={"uplink": "09" * 8}))
    [one] = eventkit.queued(ch)
    assert (one.variant, ch.chan.store.json("gwcfg_wait_told_1", {})) == ("uplink", {"uplink": "09" * 8}), (
        "ждёт другого значения — новое событие вместо прежнего")
    ch.chan.cfg.ack_take(1, gwcfg.ack_build(5, "12" * 8, applied=["env"]))
    assert eventkit.queued(ch) == [] and ch.raw("gwcfg_wait_told_1") == ""


def test_a_temporary_refusal_touches_neither_the_mark_nor_the_events(ch):
    ch.slot(1)
    _no_bot(ch)
    ch.chan.cfg.ack_take(1, gwcfg.ack_build(2, "ab" * 8, wait={"mail": "02" * 8}))
    ch.chan.cfg.ack_take(1, gwcfg.ack_build(2, "ab" * 8, retry=True, failed={"env": "DUMMY"}))
    assert _waiting(ch) == [(ANSWER, "mail", 1)]
    ch.chan.cfg.ack_take(1, gwcfg.ack_build(2, "ab" * 8, wait={"mail": "02" * 8}))
    assert len(eventkit.queued(ch)) == 1, "после «повтори» тот же вопрос — не новость"


def test_the_admin_accounts_section_of_the_new_form_is_said_too(ch):
    ch.slot(1)
    ch.chan.session_opened(1, "v4.9.0", 2, [id1.CAP])
    _no_bot(ch)
    ch.chan.cfg.ack_take(1, gwcfg.ack_build(2, "ab" * 8, wait={"admin": "04" * 8}, names=id1.SECTIONS))
    assert _waiting(ch) == [(ANSWER, "admin", 1)]


def test_a_gateway_with_its_bot_is_not_said_and_nothing_is_marked(ch):
    ch.slot(1)
    ch.chan.cfg.ack_take(1, gwcfg.ack_build(2, "ab" * 8, wait={"uplink": "01" * 8}))
    assert eventkit.queued(ch) == [] and ch.raw("gwcfg_wait_told_1") in (None, "")
    ch.chan.session_opened(1, "v4.9.0", 2, [id1.CAP])
    ch.chan.snapshot_in(1, {"adapters": [{"p": "telegram", "handle": "DUMMY_gw_bot", "name": "G"}]}, 1, True)
    ch.chan.cfg.ack_take(1, gwcfg.ack_build(3, "cd" * 8, wait={"mail": "02" * 8}))
    assert eventkit.queued(ch) == [], "шлюз новой формы с ботом в снимке — вопрос в его чате"
    ch.chan.snapshot_in(1, {"adapters": []}, 1, True)
    ch.chan.cfg.ack_take(1, gwcfg.ack_build(4, "ef" * 8, wait={"mail": "02" * 8}))
    assert _waiting(ch) == [(ANSWER, "mail", 1)], "снимок новой формы без бота — шлюз без бота"


def test_the_uplink_print_names_the_keys_only_when_the_server_value_is_the_waiting_one(ch, monkeypatch):
    ch.slot(1)
    _no_bot(ch)
    monkeypatch.setattr(slotschanstand.Slots, "uplink_conf", lambda self, dev: UPLINK_CONF)
    up = ch.chan.cfg.uplink(ch.w.gws[1])
    assert up is not None
    want = gwcfg.uplink_print(up["conf"], up["pubkey"], up["prev_pubkey"])
    ch.chan.cfg.ack_take(1, gwcfg.ack_build(2, "ab" * 8, wait={"uplink": "77" * 8}))
    assert "fp" not in eventkit.take(ch)[0].fields, "на шлюзе ждёт другой конфиг — его ключи не наши"
    ch.chan.cfg.ack_take(1, gwcfg.ack_build(3, "cd" * 8, wait={"uplink": want}))
    [got] = eventkit.queued(ch)
    assert got.fields["fp"] == gwcfg.key_fp(keys.pubkey_or_empty(PRIV), PEER) != ""


def test_replacing_the_device_withdraws_what_waited_for_the_previous_one(ch):
    ch.slot(1)
    _no_bot(ch)
    ch.chan.cfg.ack_take(1, gwcfg.ack_build(2, "ab" * 8, wait={"uplink": "01" * 8}))
    ch.chan.forget(1)
    assert eventkit.queued(ch) == []


# ── копия настроек шлюза ─────────────────────────────────────────────────────

ITEMS = {"conf": {"quiet_hours.quiet_hours_enabled": True}}


def test_a_keep_question_is_said_once_and_withdrawn_when_the_block_comes(ch):
    ch.slot(1)
    _no_bot(ch)
    digest = ch.chan.keep_in(1, {"items": ITEMS})
    ch.w.devs[101].public_key = slotschanstand.PUB2              # в слоте другое устройство
    assert ch.chan.keep_hello(1, digest, True, False)[0] == "keep_back"
    [said] = eventkit.queued(ch)
    assert (said.kind, said.variant, said.fields) == (ANSWER, "keep", {"slot": {"id": 1, "name": "slot-1"}})
    ch.chan.keep_hello(1, digest, True, False)
    assert len(eventkit.queued(ch)) == 1, "тот же вопрос на следующем hello — молча"
    ch.chan.keep_in(1, {"items": ITEMS})
    assert eventkit.queued(ch) == [] and "asked" not in ch.chan.keep(1)


def test_a_restore_offer_is_withdrawn_when_the_gateway_already_holds_the_block(ch):
    ch.slot(1)
    _no_bot(ch)
    ch.chan.keep_save(1, {"v": gwkeep.V, "hash": "ab" * 8, "items": ITEMS, "offer": "restore"})
    ch.chan.keep_hello(1, "", True, False)
    assert _waiting(ch) == [(ANSWER, "keep", 1)]
    ch.chan.keep_hello(1, "ab" * 8, True, False)
    assert eventkit.queued(ch) == [], "у шлюза уже этот блок — предложение снято"


def test_a_keep_question_of_a_gateway_with_its_bot_is_not_said(ch):
    ch.slot(1)
    digest = ch.chan.keep_in(1, {"items": ITEMS})
    ch.w.devs[101].public_key = slotschanstand.PUB2
    ch.chan.keep_hello(1, digest, True, False)
    assert ch.chan.keep(1)["asked"] == "device" and eventkit.queued(ch) == []


# ── ключи линка ──────────────────────────────────────────────────────────────

def _ln_no_bot(ln, slot: int = 1) -> None:
    ln.w.caps[slot] = ["cfg1", "rekey2", id1.CAP]
    ln.link.store.put(slot_key(BOT_OFF_KEY, slot), "1")


def test_asked_keys_are_said_with_their_print_once_and_the_answer_withdraws(ln):
    ln.slot(1)
    _ln_no_bot(ln)
    ln.rekey.stage(1)
    rid = ln.rekey.state(1)["id"]
    ln.rekey.ack_in(1, {"id": rid, "state": "asked"})
    [said] = eventkit.queued(ln)
    assert (said.kind, said.variant, said.fields) == (ANSWER, "link", {"slot": {"id": 1, "name": "NASPi"},
                                                                      "fp": "fp1"})
    ln.rekey.ack_in(1, {"id": rid, "state": "asked"})
    assert len(eventkit.queued(ln)) == 1, "повтор «спросил» — молча"
    assert ln.rekey.ack_in(1, {"id": rid, "state": "ready"})[0] == "go"
    assert len(eventkit.queued(ln)) == 1, "«можно переключать» — ещё не ответ на сервере"
    ln.rekey.go(1)
    assert eventkit.queued(ln) == [], "согласие дано — ждать на шлюзе нечего"


def test_declined_and_expired_keys_withdraw_the_question(ln):
    ln.slot(1)
    _ln_no_bot(ln)
    ln.rekey.stage(1)
    rid = ln.rekey.state(1)["id"]
    ln.rekey.ack_in(1, {"id": rid, "state": "asked"})
    ln.rekey.ack_in(1, {"id": rid, "state": "declined"})
    assert eventkit.said(ln) == [(ev.evt_gateway_rekey_declined, "", "admin", 0)]
    eventkit.take(ln)
    ln.rekey.stage(1)
    rid = ln.rekey.state(1)["id"]
    ln.rekey.ack_in(1, {"id": rid, "state": "asked"})
    ln.tick(24 * 3600 + 60)
    ln.rekey.tick()
    assert [e.kind for e in eventkit.queued(ln)] == [ev.evt_gateway_rekey_expired], "срок вышел — вопрос снят"


def test_keys_changed_without_a_question_or_of_a_gateway_with_its_bot_are_not_said(ln):
    ln.slot(1)
    ln.slot(2)
    _ln_no_bot(ln, 2)
    ln.rekey.stage(1)
    ln.rekey.ack_in(1, {"id": ln.rekey.state(1)["id"], "state": "asked"})
    ln.rekey.stage(2, auto="join")
    ln.rekey.ack_in(2, {"id": ln.rekey.state(2)["id"], "state": "asked"})
    assert eventkit.queued(ln) == [] and ln.rekey.state(1)["state"] == ln.rekey.state(2)["state"] == "asked"


# ── снятие слота ─────────────────────────────────────────────────────────────

def test_removing_the_slot_withdraws_every_event_waiting_about_it(ln):
    ln.slot(1)
    ln.slot(2)
    ref = {"id": 1, "name": "NASPi"}
    for variant in ("uplink", "mail", "admin", "link", "keep"):
        _awaited.say_answer(ln.events, variant, ref)
    _awaited.say_unread(ln.events, ref, 3)
    _awaited.say_answer(ln.events, "mail", {"id": 2, "name": "Pi"})
    ln.mark.remove(1)
    assert _waiting(ln) == [(ANSWER, "mail", 2)], "о другом слоте — ждёт"


# ── непрочитанное на шлюзе ───────────────────────────────────────────────────

@pytest.fixture()
def attn_in(monkeypatch):
    """Приём поля `attn` в снимке (его чистку добавляет сторона шлюза): здесь поле проходит как
    пришло — тест сам кладёт то, что прислал бы шлюз."""
    clean = gwsnapshot.sanitize

    def keep_attn(raw: dict) -> dict:
        out = clean(raw)
        if isinstance(raw, dict) and "attn" in raw:
            out["attn"] = raw["attn"]
        return out
    monkeypatch.setattr(gwsnapshot, "sanitize", keep_attn)


def test_unread_notices_are_said_once_with_the_count_and_withdrawn_at_zero(ch, attn_in):
    ch.slot(1)
    _no_bot(ch)
    assert ch.chan.snapshot_in(1, {"rev": 1, "attn": 3}, 1, True)
    [said] = eventkit.queued(ch)
    assert (said.kind, said.variant, said.urgency, said.fields) == (UNREAD, "", "silent",
                                                                   {"slot": {"id": 1, "name": "slot-1"}, "count": 3})
    assert ch.chan.snapshot_in(1, {"attn": 5}, 2, False)
    assert len(eventkit.queued(ch)) == 1, "число выросло — то же ожидание, второго события нет"
    assert ch.chan.snapshot_in(1, {"rev": 1, "attn": 5}, 1, True)
    assert len(eventkit.queued(ch)) == 1, "полный снимок новой сессии — то же самое"
    assert ch.chan.snapshot_in(1, {"attn": 0}, 2, False)
    assert eventkit.queued(ch) == [] and ch.raw("gwlink_unread_told_1") == ""
    assert ch.chan.snapshot_in(1, {"attn": 2}, 3, False)
    assert [e.fields["count"] for e in eventkit.queued(ch)] == [2], "снова появилось — снова сказано"
    assert ch.chan.snapshot_in(1, {"attn": None}, 4, False)
    assert eventkit.queued(ch) == [], "поле исчезло — ждущее снято"


def test_unread_notices_of_a_gateway_with_its_bot_or_without_the_field_are_not_said(ch, attn_in):
    ch.slot(1)
    ch.slot(2)
    _no_bot(ch, 2)
    ch.chan.snapshot_in(1, {"rev": 1, "attn": 3}, 1, True)
    ch.chan.snapshot_in(2, {"rev": 1}, 1, True)
    assert eventkit.queued(ch) == [] and ch.raw("gwlink_unread_told_1") in (None, "")


def test_replacing_the_device_withdraws_the_unread_notices(ch, attn_in):
    ch.slot(1)
    _no_bot(ch)
    ch.chan.snapshot_in(1, {"rev": 1, "attn": 3}, 1, True)
    ch.chan.forget(1)
    assert eventkit.queued(ch) == []


@pytest.mark.parametrize("value,count", [(3, 3), (999, 999), (0, 0), (-1, 0), (1000, 0), (True, 0), ("3", 0),
                                         (2.0, 0), (None, 0)])
def test_the_count_is_read_only_from_a_whole_number_in_range(value, count):
    assert _awaited.attn({"attn": value}) == count
    assert _awaited.attn({}) == 0 and _awaited.attn(None) == 0


def test_the_threads_are_the_ones_the_queue_writes_for_the_event(ch):
    """Снятие ищет ждущее по нити: ключ — по той же записи каталога, что у выпуска."""
    ref = {"id": 4, "name": "G"}
    for variant in ("uplink", "link", "keep"):
        _awaited.say_answer(ch.events, variant, ref)
        _awaited.withdraw(ch.events, _awaited.answer_thread(4, variant))
    _awaited.say_unread(ch.events, ref, 1)
    _awaited.withdraw(ch.events, _awaited.unread_thread(4))
    assert eventkit.queued(ch) == []
    with pytest.raises(ValueError):
        _awaited.say_answer(ch.events, "server", ref)
