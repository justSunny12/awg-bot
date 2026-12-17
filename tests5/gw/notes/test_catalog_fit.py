"""Сторож каталога: всё, что модули роли шлюза выпускают администратору шлюза, сервер примет как событие шлюза —
записи проходят правило годности приёма (`kernel/events/adopt.fit`: модуль из модулей шлюза, не сторона сервера,
без полей-ссылок, администратор среди адресатов, поля образца по схеме).

Записи стороны сервера (`side = "server"`) и записи общих модулей, которые выпускает только сервер, шлюз не выпускает —
они вне сторожа; вторые названы поимённо с причиной.

Цена ошибки: событие шлюза доезжает до сервера и показывается администратору запасным шаблоном без полей —
«что-то случилось на шлюзе» вместо того, что случилось.
"""
from __future__ import annotations

from awgbot.agent.kernel.events.adopt import fit
from awgbot.agent.roles import defs
from awgbot.proto import events_load
from awgbot.proto.events_records import module_of

# записи общих модулей, которые выпускает только сервер (у области не `gateway` стороны в каталоге нет)
SERVER_ONLY = {
    "evt_softwareUpdate_fleet_progress": "ход набора шлюзов ведёт сервер (поле slot — номер его слота)",
}


def _gateway_records():
    found = defs("gateway")
    names = tuple(d.name for d in found)
    catalog = events_load.catalog()
    out = []
    for d in found:
        for kind in getattr(d.events, "EMITS", ()):
            if not kind.startswith("evt_") or catalog[kind].side == "server" or kind in SERVER_ONLY:
                continue
            out.append((kind, catalog[kind]))
    return names, catalog, out


def test_every_record_the_gateway_emits_passes_the_rule_of_the_server_adoption():
    names, catalog, records = _gateway_records()
    assert len(records) >= 40, "записи модулей шлюза не найдены — проверка пуста"
    unfit = []
    for kind, record in records:
        for variant in record.variants or ("",):
            resolved, flaw, why = fit(catalog, kind, variant, record.sample(variant), names)
            if resolved is None:
                unfit.append(f"{kind}.{variant}: {flaw} ({why})")
    assert not unfit, f"сервер положит событие шлюза с изъяном: {unfit}"


def test_the_server_only_records_are_of_shared_modules_and_would_not_pass():
    names, catalog, _ = _gateway_records()
    server = {d.name for d in defs("server")}
    for kind in SERVER_ONLY:
        record = catalog[kind]
        assert module_of(record.owner) in server and module_of(record.owner) in names, \
            f"{kind}: исключение не общего модуля — ему не место в перечне"
        assert all(fit(catalog, kind, v, record.sample(v), names)[0] is None for v in record.variants or ("",)), \
            f"{kind} годна приёму — исключение лишнее"
