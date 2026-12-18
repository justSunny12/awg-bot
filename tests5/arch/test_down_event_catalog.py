"""Сторожа: поле события в каталоге не несёт текста — причина едет кодом.

Событие читают все интерфейсы и журнал; его поля — факты. Счета по каталогу
`awgbot/proto/events.toml`:

- поле причины без кода: поле с именем причины (`reason`, `error`, `why`, `cause`, `detail` и
  имена с такими хвостами — `back_why`, `peer_why`), у которого тип — не код причины
  (`reason_code`, `list<reason_code>`), — таких полей нет. Поле типа «текст ошибки системы»
  (`SYSTEM_TEXT_TYPE`) не в счёт: вывод скрипта и текст исключения — отдельный тип, который
  показывают отдельной обрезанной строкой;
- поля готовой разметки (`marked`, `list<marked>`) — их нет; поля свободной строки (`str`,
  `list<str>`) — числом: новое поле получает тип по смыслу (ссылка, адрес, версия, код причины).

Места выпуска, кладущие текст в поля, судит `test_down_event_text.py`.

Цена ошибки: причина срыва переезда или отказа шлюза уходит во второй интерфейс и в письмо
русской фразой; формулировку не поменять без правки модуля, а клиент не может по ней выбрать
ни слова, ни действие. Счёт свободных строк только убывает.
"""
from __future__ import annotations

from tests5.kit.arch import evcatalog
from tests5.kit.arch.evcatalog import (CODE_TYPE, SYSTEM_TEXT_TYPE, Catalog, base_type, catalog_fields, catalog_of,
                                       names_a_reason, product_catalog)

# полей `str` и `list<str>` в каталоге — только вниз; `addresses` у `evt_interface_foreign_peer_found · removed` —
# значения `AllowedIPs` как записаны (бывают IPv6, их несколько): вида по смыслу для них в каталоге нет; `key` у
# `evt_gateway_config_drift` — о чём код причины шлюза (`Reason.k`: ключ проверки, подсеть, адрес или внутренний
# код применения), как `key` у `evt_gateway_cfg_rejected`: одного вида по смыслу у этих данных нет
# `key` трёх событий обновления шлюза (`catchup_failed`, `revert_failed`, `fleet_progress`) несёт данные `k`
# причины `upd` (версия, линия или код отказа применения) — как у `cfg`, одного вида по смыслу нет.
FREE_STRING_FIELDS = 39


def reason_text_fields(catalog: Catalog) -> list[str]:
    """Поля причины, тип которых — не код причины и не текст ошибки системы."""
    return [f"{where} {name} {typ}" for where, name, typ in catalog_fields(catalog)
            if names_a_reason(name) and base_type(typ) not in (CODE_TYPE, SYSTEM_TEXT_TYPE)]


def fields_of_type(catalog: Catalog, *types: str) -> list[str]:
    return [f"{where} {name} {typ}" for where, name, typ in catalog_fields(catalog) if base_type(typ) in types]


# ── правила и потолок ───────────────────────────────────────────────────────

def test_no_reason_field_of_the_catalog_goes_without_a_code():
    found = reason_text_fields(product_catalog())
    assert found == [], ("поле причины в каталоге событий — не код: дай ему тип reason_code, слова по коду соберёт "
                         f"шаблон; вывод системы — отдельным типом {SYSTEM_TEXT_TYPE}:\n  " + "\n  ".join(found))


def test_the_catalog_has_no_marked_fields_and_free_string_fields_only_go_down():
    marked = fields_of_type(product_catalog(), "marked")
    assert marked == [], ("поле готовой разметки в каталоге событий — новому полю дай тип по смыслу (ссылка, адрес, "
                          "версия, код причины):\n  " + "\n  ".join(marked))
    found, ceiling = fields_of_type(product_catalog(), "str"), FREE_STRING_FIELDS
    assert len(found) <= ceiling, (f"полей свободной строки в каталоге событий стало {len(found)} при потолке {ceiling} — "
                                   "новому полю дай тип по смыслу (ссылка, адрес, версия, код причины):\n  "
                                   + "\n  ".join(found))
    assert len(found) == ceiling, f"полей свободной строки стало меньше — опусти потолок до {len(found)} (записано {ceiling})"


def test_an_interface_name_field_of_the_catalog_goes_as_ifname():
    """Имя интерфейса — вид `ifname`, а не свободная строка: проверка значения та же, что у `IfName` договоров."""
    fields = [(f"{where} {name} {typ}", base_type(typ)) for where, name, typ in catalog_fields(product_catalog())
              if name == "iface"]
    assert len(fields) >= 4, "полей iface в каталоге меньше прежнего — сторож читает не тот файл"
    assert [f for f, typ in fields if typ != "ifname"] == [], "поле iface — дай ему вид ifname"


def test_the_walk_sees_the_events_and_their_fields():
    """Сторож не зелёный по пустоте: в каталоге — сотни событий и их полей."""
    catalog = product_catalog()
    assert len(catalog) >= 100, f"событий в каталоге {len(catalog)} — сторож читает не тот файл"
    assert len(catalog_fields(catalog)) >= 300


# ── сторож видит подложенное ────────────────────────────────────────────────

def test_the_guard_sees_reason_fields_without_a_code_and_spares_codes_and_system_text():
    catalog = catalog_of(evcatalog.SAMPLE)
    assert reason_text_fields(catalog) == [
        "evt_gateway_apply_failed reason str", "evt_gateway_apply_failed back_why str?",
        "evt_gateway_apply_failed.crashed error list<str>"]
    assert fields_of_type(catalog, "marked") == ["evt_gateway_apply_done rows list<marked>",
                                                 "evt_gateway_apply_done label marked?"]
    assert fields_of_type(catalog, "str") == [
        "evt_gateway_apply_failed reason str", "evt_gateway_apply_failed back_why str?",
        "evt_gateway_apply_failed note str", "evt_gateway_apply_failed.crashed error list<str>"]


def test_a_catalog_of_codes_and_facts_has_no_reason_text():
    catalog = catalog_of('[evt_a]\n[evt_a.fields]\nreason = "reason_code"\nslot = "slot"\n'
                         f'tail = "{SYSTEM_TEXT_TYPE}?"\nskipped = "list<reason_code>"\n')
    assert reason_text_fields(catalog) == [] and fields_of_type(catalog, "str", "marked") == []
