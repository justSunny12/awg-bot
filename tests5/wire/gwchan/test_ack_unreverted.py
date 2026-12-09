"""Поле `cfg_ack.unreverted` — разделы отказа, чьё прежнее значение шлюз не вернул: необязательное (нет — «нет», как
у `retry`), разделами по порядку документа, только из разобранного `failed`.

Цена ошибки: сервер верит, что раздел, которого нет в отказе, «не вернулся», и шлёт администратору ложную тревогу;
незнакомый раздел более нового выпуска роняет разбор; слово без поля отброшено целиком.
"""
from __future__ import annotations

from awgbot.agent.wire.gwchan import doc, kinds
from awgbot.agent.wire.gwchan.reasons import Reason

from . import _make as M

WHY = Reason("link_down")


def _ack(**kw: object) -> doc.Ack:
    base: dict[str, object] = {"gen": 4, "hash": M.HEX16, "applied": (), "wait": {}, "declined": {},
                               "failed": {"env": WHY, "link": WHY}}
    return doc.Ack(**{**base, **kw})  # type: ignore[arg-type]


def test_the_mark_goes_in_the_order_of_the_document_and_comes_back():
    body = doc.ack_build(_ack(unreverted=("link", "env")))
    assert body["unreverted"] == ["env", "link"]
    assert doc.ack_parse(body).unreverted == ("env", "link")


def test_without_the_mark_there_is_no_field():
    assert "unreverted" not in doc.ack_build(_ack())
    assert doc.ack_parse(doc.ack_build(_ack())).unreverted == ()


def test_a_section_outside_the_refusal_and_an_unknown_one_are_dropped():
    body = doc.ack_build(_ack(failed={"env": WHY}))
    body["unreverted"] = ["zz_section", "link", "env", "mail"]
    assert doc.ack_parse(body).unreverted == ("env",)


def test_a_mark_not_as_a_list_is_none():
    body = doc.ack_build(_ack())
    body["unreverted"] = "env"
    assert doc.ack_parse(body).unreverted == ()


def test_the_dictionary_carries_the_field_and_does_not_need_it():
    body = doc.ack_build(_ack(unreverted=("link",)))
    assert kinds.parse("gateway", {"t": "cfg_ack", **body}).body["unreverted"] == ["link"]
    bare = doc.ack_build(_ack())
    assert "unreverted" not in kinds.parse("gateway", {"t": "cfg_ack", **bare}).body
