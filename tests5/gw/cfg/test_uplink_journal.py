"""Журнал отката аплинка (`gw.host.uplink_pending()`, откат — `uplink_recover`): пока он стоит, на диске может быть
ещё новый конфиг — раздел документа и такт со стоящим его не сравнивают.

Цена ошибки: полуновое на диске сравнивается как «то же» — серверу «применено», а откат вот-вот уберёт этот конфиг, и
шлюз остаётся на прежнем, о котором сервер думает, что он новый; документ, пришедший при стоящем журнале, получает
окончательный отказ — сервер его не повторит.
"""
from __future__ import annotations

from awgbot.agent.gw.cfg.model import UPLINK_DEAD_S
from awgbot.agent.gw.host.model import Recovered, UplinkPut
from awgbot.agent.wire.gwchan import prints

from ._make import APPLIED, DEAD, EMERGENCY, MOVED_UPLINK, STANDING_UPLINK, Rig, document, note_codes


def test_a_standing_journal_compares_nothing_and_asks_the_server_to_repeat(rig):
    rig.scene.txn_open = True
    d = document(gen=3, uplink=STANDING_UPLINK)
    ack = rig.send(d)
    assert ack is not None and ack.retry is True, ack
    assert (ack.failed["uplink"].c, ack.failed["uplink"].k) == ("busy", "applying"), ack
    assert "uplink" not in ack.applied, "полуновое на диске сравнилось как «то же»"
    assert rig.scene.calls("gwhost.uplink_put") == [] and rig.events.of(APPLIED) == []
    got = rig.held()
    assert got is not None and (got.gen, got.digest, got.server) == (3, d.hash, prints.uplink_print(STANDING_UPLINK))


def test_a_journal_finished_by_the_document_is_told_and_the_section_goes_on(rig):
    rig.scene.txn_open = True
    rig.scene.recovered = Recovered(ok=True, interrupted=True)
    rig.scene.gwhost.answer_with("uplink_recover", lambda: _finish(rig))
    ack = rig.send(document(uplink=MOVED_UPLINK))
    assert ack is not None and "uplink" in ack.applied, ack
    [ev] = rig.events.of(APPLIED)
    assert note_codes(ev.fields) == ["uplink_recovered"], ev.fields


def _finish(rig: Rig) -> Recovered | None:
    got, rig.scene.recovered = rig.scene.recovered, None
    rig.scene.txn_open = False
    return got


def test_the_tick_does_not_take_a_half_new_disk_for_the_held_value(rig):
    """Журнал стоит, а на диске уже присланное: такт не отвечает «применено» по сравнению — он ставит (транзакция сама
    доводит журнал)."""
    rig.scene.up_put = UplinkPut(state="reverted", why="no_handshake")
    rig.send(document(gen=9, uplink=MOVED_UPLINK))
    rig.scene.up_put = UplinkPut(state="applied")
    rig.scene.up, rig.scene.txn_open = MOVED_UPLINK, True
    before = len(rig.scene.acks())
    rig.scene.up_fact = DEAD
    rig.tick()
    rig.tick(seconds=UPLINK_DEAD_S)
    assert len(rig.scene.calls("gwhost.uplink_put")) == 2, "такт сравнил полуновое на диске"
    assert rig.events.of(EMERGENCY) and rig.scene.acks()[before:][-1].applied == ("uplink",)
