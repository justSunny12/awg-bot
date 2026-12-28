"""Сторож каталога для приёма событий шлюза сервером (`kernel/events/adopt.fit` с модулями шлюза, которые называет
сборка сервера — модули роли шлюза, у которых там есть события, и ядро):

1. всё, что модули роли шлюза выпускают администратору шлюза и что не помечено `side = "server"`, годно приёму —
   модуль из модулей шлюза, без полей-ссылок, администратор среди адресатов, поля образца по схеме;
2. ни у одной годной приёму записи каталог не называет кнопок, кроме тех, что ведут нажатие самому шлюзу
   (`adopt.ROUTED`): прочая кнопка действует на установку, чей бот её показал, и
   под событием шлюза исполнилась бы на сервере — появилась кнопка у записи шлюза, нужно решение, как вести нажатие
   к шлюзу;
3. годно приёму только то, что объявляет хоть один модуль роли шлюза: запись, которую выпускает только сервер, шлюз с
   чужим кодом прислать не может — у записей общих модулей такая пометка `side = "server"`;
4. перечень записей общих модулей с пометкой `side = "server"` закрыт: пометка у записи, которую шлюз выпускает
   законно, вывела бы её из утверждения 1, и событие шлюза легло бы у сервера с изъяном — новая пометка требует
   осознанной правки перечня (почему её не выпускает шлюз — по коду выпуска).

Цена ошибки: событие шлюза доезжает до сервера и показывается администратору запасным шаблоном без полей —
«что-то случилось на шлюзе» вместо того, что случилось; или шлюз с чужим кодом показывает администратору сервера
событие сервера («обновление применено», «ресурс на исходе»), будто его сказал сервер.
"""
from __future__ import annotations

from awgbot.agent.kernel.events import KERNEL
from awgbot.agent.kernel.events.adopt import ROUTED, fit
from awgbot.agent.roles import defs
from awgbot.agent.roles.server import voices
from awgbot.proto import events_load


# записи общих модулей, которые выпускает только сервер (`side = "server"` вне области gateway)
SERVER_ONLY = {
    "evt_softwareUpdate_available": "такты проверки выпусков — только сервер (updates/jobs.py)",
    "evt_softwareUpdate_applied": "шлюз снимает отметку ожидания молча (updates/_self/apply.py)",
    "evt_softwareUpdate_not_applied": "шлюз снимает отметку ожидания молча (updates/_self/apply.py)",
    "evt_softwareUpdate_rolled_back": "откат хода набора — только сервер (updates/_fleet)",
    "evt_softwareUpdate_fleet_progress": "ход набора шлюзов ведёт сервер (updates/_fleet)",
    "evt_health_resource_high": "у шлюза свои evt_health_gateway_load_* (health/measure.py)",
    "evt_health_resource_recovered": "у шлюза свои evt_health_gateway_load_* (health/measure.py)",
}


def _owners() -> tuple[str, ...]:
    return voices()


def _emitted() -> set[str]:
    """Выпуски модулей роли шлюза и ядра (замечания при запуске: `kernel/starts.py`, модуля-владельца у них нет)."""
    kernel = {kind for kind, r in events_load.catalog().items() if r.owner == f"agent.{KERNEL}"}
    assert kernel, "записей ядра в каталоге нет — утверждение о них пусто"
    return kernel | {kind for d in defs("gateway") for kind in getattr(d.events, "EMITS", ()) if kind.startswith("evt_")}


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
    assert len(records) >= 33, "записи модулей шлюза не найдены — проверка пуста"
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
    buttons = [f"{kind}.{variant}: {', '.join(r.actions)}" for kind, variant, r in pairs
               if not ROUTED.issuperset(r.actions)]
    assert not buttons, f"у события шлюза кнопки — решить, как нажатие дойдёт до шлюза: {buttons}"


def test_the_server_adopts_only_what_a_module_of_the_gateway_declares():
    emitted = _emitted()
    stray = sorted({kind for kind, _, _ in _fit_pairs() if kind not in emitted})
    assert not stray, f"приём пустит запись, которую шлюз не выпускает (пометить side = \"server\"): {stray}"


def test_the_shared_records_marked_as_the_server_side_are_exactly_the_listed_ones():
    marked = {kind for kind, record in events_load.catalog().items() if record.side == "server"
              and record.area != "gateway"}
    assert marked == set(SERVER_ONLY), \
        f"пометка «только сервер» без причины в перечне или причина без пометки: {sorted(marked ^ set(SERVER_ONLY))}"
