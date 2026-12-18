"""Сторож каталога для приёма событий шлюза сервером (`kernel/events/adopt.fit` с модулями шлюза, которые называет
сборка сервера — модули роли шлюза, у которых там есть события):

1. всё, что модули роли шлюза выпускают администратору шлюза и что не помечено `side = "server"`, годно приёму —
   модуль из модулей шлюза, без полей-ссылок, администратор среди адресатов, поля образца по схеме;
2. ни у одной годной приёму записи каталог не называет кнопок: кнопка действует на установку, чей бот её показал, и
   под событием шлюза исполнилась бы на сервере — появилась кнопка у записи шлюза, нужно решение, как вести нажатие
   к шлюзу;
3. годно приёму только то, что объявляет хоть один модуль роли шлюза: запись, которую выпускает только сервер, шлюз с
   чужим кодом прислать не может — у записей общих модулей такая пометка `side = "server"`.

Цена ошибки: событие шлюза доезжает до сервера и показывается администратору запасным шаблоном без полей —
«что-то случилось на шлюзе» вместо того, что случилось; или шлюз с чужим кодом показывает администратору сервера
событие сервера («обновление применено», «ресурс на исходе»), будто его сказал сервер.
"""
from __future__ import annotations

from awgbot.agent.kernel.events.adopt import fit
from awgbot.agent.roles import defs
from awgbot.proto import events_load


def _owners() -> tuple[str, ...]:
    return tuple(d.name for d in defs("gateway") if d.events is not None)


def _emitted() -> set[str]:
    return {kind for d in defs("gateway") for kind in getattr(d.events, "EMITS", ()) if kind.startswith("evt_")}


def _fit_pairs() -> list[tuple[str, str, events_load.Resolved]]:
    catalog = events_load.catalog()
    names = _owners()
    out = []
    for kind, record in catalog.items():
        for variant in record.variants or ("",):
            resolved, _, _ = fit(catalog, kind, variant, record.sample(variant), names)
            if resolved is not None:
                out.append((kind, variant, resolved))
    return out


def test_every_record_the_gateway_emits_passes_the_rule_of_the_server_adoption():
    catalog = events_load.catalog()
    names = _owners()
    records = [(kind, catalog[kind]) for kind in sorted(_emitted()) if catalog[kind].side != "server"]
    assert len(records) >= 40, "записи модулей шлюза не найдены — проверка пуста"
    unfit = []
    for kind, record in records:
        for variant in record.variants or ("",):
            resolved, flaw, why = fit(catalog, kind, variant, record.sample(variant), names)
            if resolved is None:
                unfit.append(f"{kind}.{variant}: {flaw} ({why})")
    assert not unfit, f"сервер положит событие шлюза с изъяном: {unfit}"


def test_no_record_the_server_adopts_names_buttons():
    pairs = _fit_pairs()
    assert len(pairs) >= 40, "годных приёму записей нет — проверка пуста"
    buttons = [f"{kind}.{variant}: {', '.join(r.actions)}" for kind, variant, r in pairs if r.actions]
    assert not buttons, f"у события шлюза кнопки — решить, как нажатие дойдёт до шлюза: {buttons}"


def test_the_server_adopts_only_what_a_module_of_the_gateway_declares():
    emitted = _emitted()
    stray = sorted({kind for kind, _, _ in _fit_pairs() if kind not in emitted})
    assert not stray, f"приём пустит запись, которую шлюз не выпускает (пометить side = \"server\"): {stray}"
