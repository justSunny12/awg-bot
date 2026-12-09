"""Транзакция env + link не встала, и откат не вернул прежнее (`gw.host.Applied.back`): ответ серверу называет
разделы, где на шлюзе осталось новое (`cfg_ack.unreverted`), пояснение итога — `env_unreverted` вместо `env_failed`.

Цена ошибки: оба бота пишут «вернул прежнюю», а на шлюзе стоит новый конфиг линка или новые строки обвязки — линк
может не подняться, и никто, кроме журнала шлюза, об этом не знает; признак, ушедший с временным отказом, держит у
сервера неправду до следующего документа.
"""
from __future__ import annotations

from typing import get_args

import pytest

from awgbot.agent.gw.cfg import reply
from awgbot.agent.gw.host.model import Applied, ApplyBack
from awgbot.agent.wire.gwchan import doc
from awgbot.agent.wire.gwchan.reasons import Reason

from ._make import APPLIED, document, link_conf, note_codes

NEW_LINK = doc.LinkConf(conf=link_conf("vpn2.example.org:51821"))


def _failed(back: str) -> Applied:
    return Applied(state="failed", changed=("link",), how=None, why="link_refused", detail="DUMMY",
                   back=back)  # type: ignore[arg-type]


@pytest.mark.parametrize("back,left", [("unit_restore", ("env",)), ("link_restore", ("link",)),
                                       ("unit_link_restore", ("env", "link"))])
def test_a_rollback_that_did_not_return_names_what_stayed_new(rig, back, left):
    rig.scene.applied = _failed(back)
    ack = rig.send(document(link=NEW_LINK))
    assert ack is not None and not ack.retry and set(ack.failed) == {"env", "link"}, ack
    assert ack.unreverted == left, "сервер не узнал, что прежнее не вернулось"
    [ev] = rig.events.of(APPLIED)
    [note] = ev.fields["notes"]
    assert (note["code"], note["names"], note.get("os")) == ("env_unreverted", ", ".join(left), "DUMMY"), \
        "человеку сказано «вернул прежнюю», а прежнее не вернулось"


def test_a_whole_rollback_answers_and_tells_as_before(rig):
    rig.scene.applied = _failed("")
    ack = rig.send(document(link=NEW_LINK))
    assert ack is not None and ack.unreverted == () and set(ack.failed) == {"env", "link"}, ack
    [ev] = rig.events.of(APPLIED)
    assert note_codes(ev.fields) == ["env_failed"], ev.fields


def test_without_a_link_in_the_document_only_the_unit_is_named(rig):
    """Раздела `link` в документе нет — в отказе его нет, и признак о нём ничего не говорит."""
    rig.scene.applied = _failed("unit_link_restore")
    ack = rig.send(document())
    assert ack is not None and set(ack.failed) == {"env"} and ack.unreverted == ("env",), ack


def test_a_temporary_outcome_carries_no_mark(rig):
    """`retry` — состояние переходное, документ придёт снова: признака в ответе нет, события нет."""
    rig.scene.applied = Applied(state="retry", changed=(), how=None, why="busy", back="unit_restore")
    ack = rig.send(document(link=NEW_LINK))
    assert ack is not None and ack.retry and ack.unreverted == (), ack
    assert rig.events.of(APPLIED) == []


def test_a_mark_set_before_a_later_temporary_refusal_does_not_go_out():
    """Итог документа стал временным уже после отказа env + link (аплинк при занятой обвязке) — ответ уходит с
    `retry` и без признака."""
    out = reply.Outcome(gen=3, digest="ab" * 8, failed={"env": Reason("unit")}, unreverted=["env"])
    assert out.ack().unreverted == ("env",)
    out.retry = True
    assert out.ack().unreverted == (), "признак ушёл с временным отказом"


def test_every_failed_rollback_step_is_translated_in_one_table():
    got = {b: reply.unreverted(Applied(state="failed", changed=(), how=None, back=b)) for b in get_args(ApplyBack)}
    assert got == {"": (), "unit_restore": ("env",), "link_restore": ("link",), "unit_link_restore": ("env", "link")}


def test_a_failed_reassert_with_nothing_to_change_leaves_the_link_applied(rig):
    """Менять было нечего (`changed` пуст): файлы стоят как в документе, не прошла обвязка, и строки юнита не
    вернулись — отказ и признак только у `env`; линк транзакция не трогала, он применён."""
    rig.scene.applied = Applied(state="failed", changed=(), how=None, why="reassert", detail="DUMMY",
                                back="unit_restore")
    ack = rig.send(document(link=NEW_LINK))
    assert ack is not None and set(ack.failed) == {"env"} and "link" in ack.applied, ack
    assert ack.unreverted == ("env",), "признак потерян при пустом changed"
    [ev] = rig.events.of(APPLIED)
    [note] = ev.fields["notes"]
    assert (note["code"], note["names"]) == ("env_unreverted", "env")
