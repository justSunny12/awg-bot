"""Поля события «документ конфигурации не прошёл проверку» — образцы, снятые на прежнем коде: код и раздел,
«о чём» (`key`) — первое непустое из данных проверки по порядку «ключ, подсеть, значение, поле, причина, вид»,
не длиннее 64 знаков; данных нет — поля нет.

Цена ошибки: экран отказа называет не тот ключ или подсеть, а длинное значение с провода уходит в событие
целиком.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from awgbot.agent.gw.cfg import apply
from awgbot.agent.wire.gwchan.check import CfgRefused


class _Events:
    def __init__(self) -> None:
        self.got: list[tuple[str, str, dict[str, object]]] = []

    def emit(self, kind: str, variant: str, fields: dict[str, object]) -> None:
        self.got.append((kind, variant, fields))


@pytest.mark.parametrize("e, fields", [
    (CfgRefused("env", "lan_mode"), {"reason": "lan_mode", "section": "env"}),
    (CfgRefused("env", "client_subnet", {"value": "a" * 80}),
     {"reason": "client_subnet", "section": "env", "key": "a" * 64}),
    (CfgRefused("link", "link_not_in_cidr", {"value": "192.0.2.9", "net": "192.0.2.0/24"}),
     {"reason": "link_not_in_cidr", "section": "link", "key": "192.0.2.0/24"}),
    (CfgRefused("env", "missing_key", {"key": "", "why": "w"}),
     {"reason": "missing_key", "section": "env", "key": "w"}),
    (CfgRefused("adapters", "section_form", {"kind": "k", "field": "handle"}),
     {"reason": "section_form", "section": "adapters", "key": "handle"}),
    (CfgRefused("env", "missing_key", {"other": "x"}), {"reason": "missing_key", "section": "env"}),
])
def test_the_fields_of_a_rejected_document_are_the_sample(e, fields):
    events = _Events()
    out = SimpleNamespace(gen=7, failed={})
    apply._rejected(SimpleNamespace(events=events), out, e)
    assert events.got == [("evt_gateway_cfg_rejected", "", fields)]
    assert out.failed["*"] == apply.reply.reason(e.code, k=str(fields.get("key", "")))
