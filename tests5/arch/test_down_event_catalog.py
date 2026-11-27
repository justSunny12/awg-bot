"""Сторожа-потолки: поле события в каталоге не несёт текста — причина едет кодом.

Событие читают все интерфейсы и журнал; его поля — факты. Счета по каталогу
`awgbot/proto/events.toml`:

- поле причины без кода: поле с именем причины (`reason`, `error`, `why`, `cause`, `detail` и
  имена с такими хвостами — `back_why`, `peer_why`), у которого тип — не код причины
  (`reason_code`, `list<reason_code>`). Закрытый перечень «событие[.вариант] поле тип» —
  `down_event_reason_text.txt` рядом. Поле типа «текст ошибки системы» (`SYSTEM_TEXT_TYPE`) в
  перечень не идёт: вывод скрипта и текст исключения — отдельный тип, который показывают
  отдельной обрезанной строкой;
- поля готовой разметки (`marked`, `list<marked>`) и поля свободной строки (`str`, `list<str>`)
  — числом: новое поле получает тип по смыслу (ссылка, адрес, версия, код причины).

Места выпуска, кладущие текст в поля, судит `test_down_event_text.py`.

Цена ошибки: причина срыва переезда или отказа шлюза уходит во второй интерфейс и в письмо
русской фразой; формулировку не поменять без правки модуля, а клиент не может по ней выбрать
ни слова, ни действие. Всё только убывает.
"""
from __future__ import annotations

from pathlib import Path

from tests5.kit.arch import closed_list_problems, evcatalog
from tests5.kit.arch.evcatalog import (CODE_TYPE, SYSTEM_TEXT_TYPE, Catalog, base_type, catalog_fields, catalog_of,
                                       names_a_reason, product_catalog)

REASON_LIST = Path(__file__).resolve().parent / "down_event_reason_text.txt"

REASON_FIELDS = 0                                       # строк перечня полей причины без кода — только вниз
MARKED_FIELDS = 0                                       # полей готовой разметки в каталоге — только вниз
FREE_STRING_FIELDS = 40                                  # полей `str` и `list<str>` в каталоге — только вниз


def reason_text_fields(catalog: Catalog) -> list[str]:
    """Поля причины, тип которых — не код причины и не текст ошибки системы."""
    return [f"{where} {name} {typ}" for where, name, typ in catalog_fields(catalog)
            if names_a_reason(name) and base_type(typ) not in (CODE_TYPE, SYSTEM_TEXT_TYPE)]


def fields_of_type(catalog: Catalog, *types: str) -> list[str]:
    return [f"{where} {name} {typ}" for where, name, typ in catalog_fields(catalog) if base_type(typ) in types]


# ── потолки ─────────────────────────────────────────────────────────────────

def test_reason_fields_without_a_code_in_the_catalog_are_a_closed_list():
    grown, gone = closed_list_problems(reason_text_fields(product_catalog()), REASON_LIST, REASON_FIELDS)
    assert not grown, ("поле причины в каталоге событий — не код: дай ему тип reason_code, слова по коду соберёт "
                       f"шаблон; вывод системы — отдельным типом {SYSTEM_TEXT_TYPE}:\n" + grown)
    assert not gone, gone


def test_marked_and_free_string_fields_of_the_catalog_only_go_down():
    for what, found, ceiling in (("готовой разметки", fields_of_type(product_catalog(), "marked"), MARKED_FIELDS),
                                 ("свободной строки", fields_of_type(product_catalog(), "str"), FREE_STRING_FIELDS)):
        assert len(found) <= ceiling, (f"полей {what} в каталоге событий стало {len(found)} при потолке {ceiling} — "
                                       "новому полю дай тип по смыслу (ссылка, адрес, версия, код причины):\n  "
                                       + "\n  ".join(found))
        assert len(found) == ceiling, f"полей {what} стало меньше — опусти потолок до {len(found)} (записано {ceiling})"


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


def test_the_reason_list_is_closed_both_ways(tmp_path, monkeypatch):
    """Новое поле причины строкой — рост с названным полем; поле, ставшее кодом, — «сними строку»
    и «опусти потолок»."""
    monkeypatch.setattr("tests5.kit.arch.ROOT", tmp_path)
    path = tmp_path / "list.txt"
    path.write_text("# пояснение\nevt_a reason str\nevt_b reason str?\n", encoding="utf-8")
    grown, gone = closed_list_problems(["evt_a reason str", "evt_c error str"], path, 2)
    assert grown.splitlines() == ["  нет в перечне list.txt: evt_c error str"]
    assert gone.splitlines() == ["  больше не находится — сними строку из list.txt: evt_b reason str?"]
    path.write_text("evt_a reason str\n", encoding="utf-8")
    assert closed_list_problems(["evt_a reason str"], path, 2) == (
        "", "  строк в list.txt стало меньше — опусти потолок до 1 (записано 2)")
