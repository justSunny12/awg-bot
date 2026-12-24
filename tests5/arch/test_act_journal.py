"""Сторож журнала действий по договорам: какие действия пишутся, решает пометка операции, а не перечень в журнале.

Журнал действий отвечает, кто что изменил: профили, устройства, права, настройки, правила, шлюзы, копии,
обновления, перезапуск, рассылку, выданный ключ или код. Замер, проверка, проба связи, обновление показа, отметка
«на связи» или «написал боту» и служебное подтверждение доставки в него не идут — договор помечает такое действие
`@act(journal=False)`. Без пометки действие пишется. Перечень непишущихся ниже закрыт в обе стороны: новая пометка
или снятая — правка перечня, видимая в обзоре.

Цена ошибки: журнал растёт от каждого нажатия и просмотра экрана и тонет в «написал», а строка о смене прав,
выдаче кода или удалении профиля пропадает, потому что пометку «не писать» поставили не туда.
"""
from __future__ import annotations

import importlib
import inspect
from typing import Any, Callable

import pytest

from awgbot.agent.access.model import rule_of
from awgbot.proto.ops import act, journal_of, journaled, kind_of, read
from tests5.kit.arch.paths import PKG, module_name

# действия без последствий для данных — по имени на проводе; у договоров `core` журнала нет вовсе
QUIET = frozenset({
    "backups.delivered",                 # копия дошла до чата — подтверждение доставки
    "channels.telegram.ui_taken",        # бот принял часть интерфейса — подтверждение доставки
    "gw.mon.refresh",                    # «Статус» шлюза заново — обновление показа
    "health.measure",                    # замер ресурсов
    "identity.label_refresh",            # сверка имени привязки суточным тактом бота
    "identity.seen",                     # «написал боту» — на каждом нажатии
    "notify.eventq.ack",                 # исход доставки строк событий
    "notify.eventq.withdraw",            # снять показ ждущих событий, чьё условие кончилось
    "notify.mail.check",                 # проверка входа в ящик
    "notify.mail.send_test",             # пробное письмо — проба связи
    "peers.alive_refresh",               # замер «на связи» по кнопке
    "routing.probe",                     # замер слота, несущего трафик
    "slots.ping",                        # пинг шлюза
    "traffic.poll_now",                  # внеочередной опрос счётчиков
    "updates.check",                     # проверка выпусков
    "updates.alive",                     # новый процесс бота на связи
})


def _contracts() -> list[tuple[str, str, Callable[..., Any]]]:
    """(часть, имя на проводе, функция договора) всех операций всех договоров `agent` и `core`."""
    out: dict[tuple[str, str], Callable[..., Any]] = {}
    for part in ("agent", "core"):
        for path in sorted((PKG / part).rglob("api.py")):
            if "__pycache__" in path.parts:
                continue
            mod = importlib.import_module(module_name(path))
            wire = mod.__name__.removeprefix(f"awgbot.{part}.").removesuffix(".api")
            for cls in vars(mod).values():
                if not (isinstance(cls, type) and cls.__module__ == mod.__name__):
                    continue
                for name, fn in inspect.getmembers(cls, inspect.isfunction):
                    if getattr(fn, "__op_kind__", None) is not None:
                        out[(part, f"{wire}.{name}")] = fn
    return [(part, name, fn) for (part, name), fn in sorted(out.items())]


ALL = _contracts()


def test_the_walk_sees_the_contracts():
    acts = [name for _part, name, fn in ALL if kind_of(fn) == "act"]
    assert len(acts) >= 250, f"действий в договорах {len(acts)}: обход их не видит"
    assert {"devices.add", "identity.seen", "people.remove"} <= set(acts)


def test_the_quiet_actions_are_exactly_the_closed_list():
    quiet = {name for part, name, fn in ALL if kind_of(fn) == "act" and not journal_of(fn)}
    assert quiet == QUIET, (f"пометка journal=False без строки перечня: {sorted(quiet - QUIET)}; "
                            f"строка перечня без пометки: {sorted(QUIET - quiet)}")


def test_every_other_action_is_written_and_no_read_is():
    for part, name, fn in ALL:
        if kind_of(fn) == "read":
            assert not journal_of(fn), f"{part}:{name} — чтение в журнале действий"
        elif name not in QUIET or part != "agent":
            assert journal_of(fn), f"{part}:{name} — действие с последствиями без строки журнала"


def test_a_quiet_action_is_open_from_the_wire_of_the_agent():
    """Пометка у `@internal` ничего не решает (с провода его не зовут, журнал о нём молчит и так) и в `core`
    тоже (журнала нет): такая пометка — ошибка места."""
    for part, name, fn in ALL:
        if journal_of(fn) or kind_of(fn) == "read":
            continue
        found = rule_of(fn)
        assert part == "agent" and found is not None and (found.roles or found.anyone), \
            f"{part}:{name} — пометка journal=False не у действия провода агента"


def test_the_default_of_an_action_is_written():
    @act
    def plain() -> None: ...

    @act(time="script")
    def timed() -> None: ...

    @act(journal=False)
    def quiet() -> None: ...

    @read
    def look() -> None: ...
    assert (journal_of(plain), journal_of(timed), journal_of(quiet), journal_of(look)) == (True, True, False, False)


@pytest.mark.parametrize("journal, error, want", [
    (True, None, True), (True, "failed", True), (True, "denied", True),
    (False, None, False), (False, "failed", False), (False, "unavailable", False), (False, "denied", True),
])
def test_only_a_refusal_in_right_of_a_quiet_action_is_written(journal, error, want):
    assert journaled(journal, error) is want
