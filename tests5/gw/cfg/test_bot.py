"""Раздел `bot` документа (`gw/cfg/api.py`): токен — пробой и `adapter_lay` модуля канала
Telegram (без ожидания слова бота); агент не перезапускается; только бот сменён — итог
говорит новый бот, событие о нём — после итога «принят» (такт); действие после доставки `gw.cfg.token_note_shown`.

Цена ошибки: итог документа говорит отозванный бот — администратор его не увидит; новый бот не открывает висящие
вопросы заново (прежний их показывал) — ответить негде, сервер вечно «ждёт решения на шлюзе»; мёртвый токен ставится
поверх живого — шлюз остаётся без бота; «Telegram не ответил» гоняет документ по кругу (юнит бота дёргается на
каждом круге, поколение не пишется никогда); отвергнутый токен ставится заново на каждом снимке.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.agent.channels.telegram.model import Adapter
from awgbot.agent.wire.gwchan import doc, prints
from awgbot.proto.errors import ApiError

from ._make import APPLIED, NEW_BOT, OLD_BOT, SWITCHED, THIRD_BOT, TOKEN, TOKEN2, document, env_fact, note_codes


def _bot(token: str = TOKEN) -> doc.BotSec:
    return doc.BotSec(p="telegram", token=token)


def test_a_token_of_another_bot_switches_the_adapter_without_a_restart(rig):
    rig.scene.probe_id = NEW_BOT
    ack = rig.send(document(bot=_bot()))
    assert [a["token"] for a in rig.scene.calls("telegram.adapter_lay")] == [TOKEN]
    assert ack is not None and "bot" in ack.applied and not ack.failed, ack
    assert rig.events.of(SWITCHED) == [], "«бот на новом токене» сказан до итога"
    rig.scene.accept()
    rig.tick()
    assert len(rig.events.of(SWITCHED)) == 1, rig.events.kinds()


def test_only_the_bot_changed_is_told_by_the_new_bot_not_by_a_document_note(rig):
    """Итог «документ применён» уходил бы отозванным ботом: только бот сменён — одно событие смены бота, после
    итога «принят»."""
    rig.scene.probe_id = NEW_BOT
    rig.send(document(bot=_bot()))
    assert rig.events.kinds() == [], rig.events.kinds()
    rig.tick()
    assert rig.events.kinds() == [], "событие о новом боте до его итога"
    rig.scene.accept()
    rig.tick()
    rig.tick()
    assert rig.events.kinds() == [(SWITCHED, "")], rig.events.kinds()


def test_a_late_refusal_drops_the_switch_event_silently(rig):
    rig.send(document(bot=_bot()))
    rig.scene.late_refusal()
    rig.tick()
    rig.scene.adapter = Adapter(on=True, number=NEW_BOT, handle="gw_new_bot", name="New")
    rig.tick()
    assert rig.events.of(SWITCHED) == [], "о боте, чей токен Telegram не принял, сказано «новый бот»"


def test_the_switch_event_waits_out_an_agent_restart(rig):
    rig.send(document(bot=_bot()))
    rig.restart()
    rig.scene.accept()
    rig.tick()
    assert len(rig.events.of(SWITCHED)) == 1, rig.events.kinds()


def test_a_gateway_linked_but_not_done_is_not_told_of_a_new_bot(rig):
    rig.scene.phase = "linked"                      # до обвязки документ не применяется вовсе
    rig.send(document(bot=_bot()))
    rig.scene.accept()
    rig.tick()
    assert rig.events.of(SWITCHED) == []


def test_a_token_with_other_changes_tells_the_rest_too(rig):
    rig.scene.probe_id = NEW_BOT
    rig.scene.box = None
    from ._make import mail
    rig.send(document(bot=_bot(), mail=mail()))
    rig.scene.accept()
    rig.tick()
    kinds = [k for k, _ in rig.events.kinds()]
    assert SWITCHED in kinds and APPLIED in kinds, kinds
    [ev] = rig.events.of(APPLIED)
    assert "mail" in ev.fields["sections"], ev.fields


def test_the_same_bot_document_twice_puts_the_token_once(rig):
    d = document(bot=_bot())
    rig.send(d)
    rig.send(d)
    assert len(rig.scene.calls("telegram.adapter_lay")) == 1


def test_a_bot_section_without_a_provider_refuses_the_document(rig):
    """Раздела «выключить бота» на проводе нет: пустой поставщик — отказ документа целиком, на шлюзе ничего не
    тронуто."""
    ack = rig.send(document(bot=doc.BotSec(p="")))
    assert ack is not None and set(ack.failed) == {"*"} and ack.failed["*"].c == "bot_provider", ack
    assert rig.scene.telegram.calls == [], "адаптер тронут отвергнутым документом"
    assert rig.scene.writes() == [], rig.scene.journal


@pytest.mark.parametrize("refused", [False, True], ids=["waiting", "refused"])
def test_an_adapter_turned_off_has_an_empty_bot_print(rig, refused):
    """Адаптер выключен (шлюз ждёт токен; Telegram первый токен не принял) — отпечаток раздела `bot` пуст, «не
    знаю»: сервер пришлёт свой раздел, если он у него есть."""
    rig.scene.adapter = Adapter(on=False, refused=refused)
    assert rig.api.prints(env_fact(rig.scene.env), rig.scene.gwhost.plumbing()).prints.get("bot") == ""


def test_a_token_telegram_refuses_fails_the_section_and_keeps_the_running_bot(rig):
    code = "bot_refused"
    rig.scene.fail["telegram.probe"] = ApiError("failed", {"why": "token", "check": "refused"})
    ack = rig.send(document(bot=_bot()))
    assert rig.scene.calls("telegram.adapter_lay") == [], "мёртвый токен поставлен поверх живого"
    assert ack is not None and ack.failed.get("bot") is not None and ack.failed["bot"].c == code, ack
    assert rig.scene.adapter.number == OLD_BOT


def test_a_refused_token_is_told_by_the_running_bot(rig):
    """Токен не принят — итог документа с пояснением `bot_failed` (бот на прежнем токене жив и скажет)."""
    rig.scene.fail["telegram.probe"] = ApiError("failed", {"why": "token", "check": "refused"})
    rig.send(document(bot=_bot()))
    [ev] = rig.events.of(APPLIED)
    assert note_codes(ev.fields) == ["bot_failed"], ev.fields


@pytest.mark.parametrize("err,code", [
    (ApiError("failed", {"why": "token", "check": "shape"}), "bot_refused"),
    (ApiError("unavailable", {"via": "core", "why": "restart"}), "host"),
])
def test_a_lay_refusal_fails_the_section_with_a_note_and_without_retry(rig, err, code):
    rig.scene.fail["telegram.adapter_lay"] = err
    ack = rig.send(document(bot=_bot()))
    assert ack is not None and ack.failed["bot"].c == code and not ack.retry, ack
    [ev] = rig.events.of(APPLIED)
    assert note_codes(ev.fields) == ["bot_failed"], ev.fields


def test_a_token_whose_probe_names_another_bot_is_not_put(rig):
    """Токен живой, но проба называет не тот номер, что в самом токене, — токен не принят, бот не тронут."""
    rig.scene.probe_id = THIRD_BOT
    ack = rig.send(document(bot=_bot()))
    assert rig.scene.calls("telegram.adapter_lay") == [], "токен поставлен, хотя проба назвала другого бота"
    assert ack is not None and ack.failed.get("bot") is not None and ack.failed["bot"].c == "bot_refused", ack
    assert not ack.retry and rig.events.of(SWITCHED) == []


def test_a_token_of_a_wrong_shape_at_the_probe_is_refused_like_any_bad_token(rig):
    """Проба отвергла токен по форме (`check: shape`) — тот же код, что и «Telegram не принял», без повтора: токен
    сменит только новый документ."""
    rig.scene.fail["telegram.probe"] = ApiError("failed", {"why": "token", "check": "shape"})
    ack = rig.send(document(bot=_bot()))
    assert rig.scene.calls("telegram.adapter_lay") == []
    assert ack is not None and ack.failed["bot"].c == "bot_refused" and not ack.retry, ack


def test_without_a_bot_to_probe_the_token_is_put_unprobed(rig):
    """Бота нет или он не ответил на пробу (`no_adapter`) — токен ставится без пробы, итог скажет `adapter_put`."""
    rig.scene.adapter = Adapter(on=False)
    rig.scene.fail["telegram.probe"] = ApiError("failed", {"why": "no_adapter"})
    ack = rig.send(document(bot=_bot()))
    assert [a["token"] for a in rig.scene.calls("telegram.adapter_lay")] == [TOKEN]
    assert ack is not None and "bot" in ack.applied, ack


def test_telegram_silent_before_and_after_the_lay_still_applies_the_document(rig):
    """Ни проба, ни бот на новом токене не дошли до Telegram — раздел применён, без повтора, поколение записано."""
    rig.scene.fail["telegram.probe"] = ApiError("failed", {"why": "no_adapter"})
    d = document(gen=9, bot=_bot())
    ack = rig.send(d)
    assert ack is not None and "bot" in ack.applied and not ack.failed and not ack.retry, ack
    got = rig.api.document()
    assert (got.gen, got.digest) == (9, d.hash), got
    rig.send(d)
    assert len(rig.scene.calls("telegram.adapter_lay")) == 1, "тот же документ поставил токен снова"


def test_a_late_refusal_is_answered_from_the_mark_without_a_new_lay(rig):
    d = document(bot=_bot())
    rig.send(d)
    rig.scene.late_refusal()
    assert rig.api.prints(env_fact(rig.scene.env), rig.scene.gwhost.plumbing()).prints.get("bot") == "", "стоящий отпечаток — об отвергнутом токене"
    before = len(rig.events.of(APPLIED))
    ack = rig.send(d)
    assert ack is not None and ack.failed["bot"].c == "bot_refused" and not ack.retry, ack
    assert len(rig.scene.calls("telegram.adapter_lay")) == 1, "отвергнутый токен поставлен снова"
    evs = rig.events.of(APPLIED)[before:]
    assert [note_codes(e.fields) for e in evs] == [["bot_failed"]], evs


def test_no_loop_after_a_late_refusal(rig):
    """Документ → поздний отказ → снимок с новым отпечатком → тот же документ ещё трижды: постановка одна, ответов
    `bot_refused` — три."""
    d = document(bot=_bot())
    rig.send(d)
    rig.scene.late_refusal()
    acks = [rig.send(d) for _ in range(3)]
    assert len(rig.scene.calls("telegram.adapter_lay")) == 1
    assert [a.failed["bot"].c for a in acks if a is not None] == ["bot_refused"] * 3, acks


def test_a_late_refusal_and_a_new_token_lays_it(rig):
    rig.send(document(bot=_bot()))
    rig.scene.late_refusal()
    ack = rig.send(document(gen=8, bot=_bot(TOKEN2)))
    assert [a["token"] for a in rig.scene.calls("telegram.adapter_lay")] == [TOKEN, TOKEN2]
    assert ack is not None and "bot" in ack.applied, ack


def test_the_delivered_switch_event_lets_the_next_new_bot_be_told(rig):
    """Доставка события о новом боте снимает отметку: о следующей смене бота снова скажет событие."""
    rig.scene.probe_id = NEW_BOT
    rig.send(document(bot=_bot()))
    rig.scene.accept()
    rig.tick()
    [ev] = rig.events.of(SWITCHED)
    rig.ack_action(ev)
    rig.scene.probe_id = None
    rig.send(document(gen=8, bot=_bot(TOKEN2)))
    rig.scene.accept()
    rig.tick()
    assert len(rig.events.of(SWITCHED)) == 2, rig.events.kinds()


def test_the_bot_print_follows_the_token_of_the_applied_section(rig):
    rig.send(document(bot=_bot(TOKEN2)))
    assert rig.api.prints(env_fact(rig.scene.env), rig.scene.gwhost.plumbing()).prints.get("bot") == prints.bot_print(_bot(TOKEN2))


def test_the_token_never_reaches_events_or_the_answer(rig):
    rig.scene.fail["telegram.probe"] = ApiError("failed", {"why": "token", "check": "refused"})
    rig.send(document(bot=_bot()))
    told = repr([(e.kind, e.fields) for e in rig.events.emitted]) + repr(rig.scene.calls("channel.queue"))
    assert TOKEN.split(":")[1] not in told, "токен бота в событии или ответе серверу"


def test_a_new_token_after_a_late_refusal_is_told_after_its_acceptance(rig):
    """Вернувшийся прежний бот ещё не назвал номера: стоит не положенный бот — о новом сказать после итога."""
    rig.send(document(bot=_bot()))
    rig.scene.late_refusal()
    rig.send(document(gen=8, bot=_bot(TOKEN2)))
    rig.scene.accept()
    rig.tick()
    assert len(rig.events.of(SWITCHED)) == 1, rig.events.kinds()


def test_a_late_refusal_keeps_the_token_out_of_answers_events_and_the_log(rig, caplog):
    secret = TOKEN.split(":", 1)[1]
    d = document(bot=_bot())
    with caplog.at_level(logging.DEBUG):
        rig.send(d)
        rig.scene.late_refusal()
        rig.tick()
        ack = rig.send(d)
    assert ack is not None and ack.failed["bot"].c == "bot_refused", ack
    told = (repr([(e.kind, e.fields) for e in rig.events.emitted]) + repr(rig.scene.calls("channel.queue"))
            + caplog.text)
    assert secret not in told, "токен бота в ответе серверу, событии или журнале"
