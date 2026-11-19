"""Раздел `bot` документа (`gw.md` §11, §16.2, §22 Г-9; `gw/cfg/api.py`): токен — пробой и `adapter_put` модуля канала
Telegram, «без бота» — `adapter_off`; агент не перезапускается; только бот сменён — итог говорит новый бот; действие
после доставки `gw.cfg.token_note_shown`.

Цена ошибки: итог документа говорит отозванный бот — администратор его не увидит; новый бот не открывает висящие
вопросы заново (прежний их показывал) — ответить негде, сервер вечно «ждёт решения на шлюзе»; мёртвый токен ставится
поверх живого — шлюз остаётся без бота.
"""
from __future__ import annotations

from awgbot.agent.channels.telegram.model import Adapter
from awgbot.agent.wire.gwchan import doc, prints
from awgbot.proto.errors import ApiError

from ._make import APPLIED, NEW_BOT, OLD_BOT, SWITCHED, THIRD_BOT, TOKEN, TOKEN2, document, note_codes


def _bot(token: str = TOKEN) -> doc.BotSec:
    return doc.BotSec(p="telegram", token=token)


def test_a_token_of_another_bot_switches_the_adapter_without_a_restart(rig):
    rig.scene.probe_id = NEW_BOT
    ack = rig.send(document(bot=_bot()))
    assert [a["token"] for a in rig.scene.calls("telegram.adapter_put")] == [TOKEN]
    assert ack is not None and "bot" in ack.applied and not ack.failed, ack
    assert len(rig.events.of(SWITCHED)) == 1, rig.events.kinds()


def test_only_the_bot_changed_is_told_by_the_new_bot_not_by_a_document_note(rig):
    """Итог «документ применён» уходил бы отозванным ботом: только бот сменён — одно событие смены бота."""
    rig.scene.probe_id = NEW_BOT
    rig.send(document(bot=_bot()))
    assert rig.events.kinds() == [(SWITCHED, "")], rig.events.kinds()


def test_a_token_with_other_changes_tells_the_rest_too(rig):
    rig.scene.probe_id = NEW_BOT
    rig.scene.box = None
    from ._make import mail
    rig.send(document(bot=_bot(), mail=mail()))
    kinds = [k for k, _ in rig.events.kinds()]
    assert SWITCHED in kinds and APPLIED in kinds, kinds
    [ev] = rig.events.of(APPLIED)
    assert "mail" in ev.fields["sections"], ev.fields


def test_the_same_bot_document_twice_puts_the_token_once(rig):
    d = document(bot=_bot())
    rig.send(d)
    rig.send(d)
    assert len(rig.scene.calls("telegram.adapter_put")) == 1


def test_a_bot_section_without_a_provider_turns_the_adapter_off(rig):
    ack = rig.send(document(bot=doc.BotSec(p="")))
    assert rig.scene.calls("telegram.adapter_off") == [{}], rig.scene.journal
    assert rig.scene.calls("telegram.adapter_put") == []
    assert ack is not None and "bot" in ack.applied, ack


def test_a_token_telegram_refuses_fails_the_section_and_keeps_the_running_bot(rig):
    code = "bot_refused"
    rig.scene.fail["telegram.probe"] = ApiError("failed", {"why": "token", "check": "refused"})
    ack = rig.send(document(bot=_bot()))
    assert rig.scene.calls("telegram.adapter_put") == [], "мёртвый токен поставлен поверх живого"
    assert ack is not None and ack.failed.get("bot") is not None and ack.failed["bot"].c == code, ack
    assert rig.scene.adapter.number == OLD_BOT


def test_a_refused_token_is_told_by_the_running_bot_and_an_unreachable_one_is_only_repeated(rig):
    """Токен не принят — итог документа с пояснением `bot_failed` (бот на прежнем токене жив и скажет); Telegram не
    ответил — ни слова человеку, только повтор сервером."""
    rig.scene.fail["telegram.probe"] = ApiError("failed", {"why": "token", "check": "refused"})
    rig.send(document(bot=_bot()))
    [ev] = rig.events.of(APPLIED)
    assert note_codes(ev.fields) == ["bot_failed"], ev.fields
    del rig.scene.fail["telegram.probe"]
    rig.scene.fail["telegram.adapter_put"] = ApiError("failed", {"why": "token", "check": "unreachable"})
    rig.send(document(gen=8, bot=_bot()))
    assert len(rig.events.of(APPLIED)) == 1, rig.events.kinds()


def test_a_token_whose_probe_names_another_bot_is_not_put(rig):
    """Токен живой, но проба называет не тот номер, что в самом токене, — токен не принят, бот не тронут."""
    rig.scene.probe_id = THIRD_BOT
    ack = rig.send(document(bot=_bot()))
    assert rig.scene.calls("telegram.adapter_put") == [], "токен поставлен, хотя проба назвала другого бота"
    assert ack is not None and ack.failed.get("bot") is not None and ack.failed["bot"].c == "bot_refused", ack
    assert not ack.retry and rig.events.of(SWITCHED) == []


def test_a_token_of_a_wrong_shape_at_the_probe_is_refused_like_any_bad_token(rig):
    """Проба отвергла токен по форме (`check: shape`) — тот же код, что и «Telegram не принял», без повтора: токен
    сменит только новый документ."""
    rig.scene.fail["telegram.probe"] = ApiError("failed", {"why": "token", "check": "shape"})
    ack = rig.send(document(bot=_bot()))
    assert rig.scene.calls("telegram.adapter_put") == []
    assert ack is not None and ack.failed["bot"].c == "bot_refused" and not ack.retry, ack


def test_without_a_bot_to_probe_the_token_is_put_unprobed(rig):
    """Бота нет или он не ответил на пробу (`no_adapter`) — токен ставится без пробы, итог скажет `adapter_put`."""
    rig.scene.adapter = Adapter(on=False)
    rig.scene.fail["telegram.probe"] = ApiError("failed", {"why": "no_adapter"})
    ack = rig.send(document(bot=_bot()))
    assert [a["token"] for a in rig.scene.calls("telegram.adapter_put")] == [TOKEN]
    assert ack is not None and "bot" in ack.applied, ack


def test_telegram_unreachable_while_putting_fails_the_section_with_its_code(rig):
    rig.scene.fail["telegram.adapter_put"] = ApiError("failed", {"why": "token", "check": "unreachable"})
    ack = rig.send(document(bot=_bot()))
    assert ack is not None and ack.failed.get("bot") is not None, ack
    assert ack.failed["bot"].c == "bot_unreachable", ack.failed
    assert rig.events.of(SWITCHED) == []


def test_the_delivered_switch_event_reannounces_hanging_questions_for_the_new_bot(rig):
    """Новый бот вопрос не показывал: доставка события смены бота — `gw.ask.announce(again=True)`."""
    rig.scene.probe_id = NEW_BOT
    rig.send(document(bot=_bot()))
    [ev] = rig.events.of(SWITCHED)
    rig.ack_action(ev)
    assert [a["again"] for a in rig.scene.calls("ask.announce")] == [True], rig.scene.journal


def test_the_bot_print_follows_the_token_of_the_applied_section(rig):
    rig.send(document(bot=_bot(TOKEN2)))
    assert rig.api.prints().prints.get("bot") == prints.bot_print(_bot(TOKEN2))


def test_the_token_never_reaches_events_or_the_answer(rig):
    rig.scene.fail["telegram.probe"] = ApiError("failed", {"why": "token", "check": "refused"})
    rig.send(document(bot=_bot()))
    told = repr([(e.kind, e.fields) for e in rig.events.emitted]) + repr(rig.scene.calls("channel.queue"))
    assert TOKEN.split(":")[1] not in told, "токен бота в событии или ответе серверу"
