"""Сторож: каждая запись каталога событий выпускается, и выпускает её владелец.

Каталог (`awgbot/proto/events.toml`) называет владельца каждой записи — события и сигнала («agent.<модуль>»).
Модуль перечисляет, что он выпускает, в `EMITS` своего `events.py`; ядро выпускает только замечания при запуске
(`kernel/starts.py`). Правила по модулям обеих ролей (`roles.defs`):

- объединение `EMITS` модулей и выпуска ядра — ровно имена каталога: записи без выпускающего нет (её никто не
  выпустит — интерфейсы ждут события, которого не будет), имени вне каталога в `EMITS` нет;
- `EMITS` каждого модуля — ровно записи, чей владелец — этот модуль; модуль без `events.py` на обеих ролях не
  владеет ни одной записью. На шлюзе общие договоры сервера (`peers`, `sshaccess`, `firewall`) объявлены без
  событий — их записи выпускает модуль с тем же именем на сервере.

Сверку на месте выпуска делает очередь (`Queue.emitter_of`); здесь — что перечни и каталог не разошлись.

Цена ошибки: событие, которое никто не выпускает, — уведомление, которого человек не увидит; запись в `EMITS`
чужого модуля очередь в работе пропустит строкой журнала, но перечни уже лгут.
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Iterable, Mapping

from awgbot.agent import roles
from awgbot.agent.kernel.events import KERNEL
from awgbot.proto import events_load
from awgbot.proto.events import evt_health_startup_remarks

PREFIX = "agent."
KERNEL_EMITS = (evt_health_startup_remarks,)          # единственное место выпуска вне модулей


def gaps(defs: Iterable[Any], kernel_emits: Iterable[str], owners: Mapping[str, str]) -> list[str]:
    """Расхождения перечней выпуска с каталогом: `defs` — объявления модулей (`name`, `events` с `EMITS` или
    `None`), `owners` — имя записи каталога → владелец."""
    emits: dict[str, set[str]] = {}
    declared: set[str] = set()
    for d in defs:
        declared.add(d.name)
        if d.events is not None:
            emits.setdefault(d.name, set()).update(getattr(d.events, "EMITS", ()))
    emits[KERNEL] = set(kernel_emits)
    every: set[str] = set().union(*emits.values())
    out = [f"{n}: запись каталога, которую никто не выпускает" for n in sorted(set(owners) - every)]
    out += [f"{n}: в EMITS, но не в каталоге" for n in sorted(every - set(owners))]
    for name in sorted(declared | {KERNEL}):
        owned = {n for n, o in owners.items() if o == PREFIX + name}
        mine = emits.get(name, set())
        if mine != owned:
            out.append(f"{name}: EMITS без своих записей {sorted(owned - mine)}, с чужими {sorted(mine - owned)}")
    return out


def _shipped_owners() -> dict[str, str]:
    owners = {n: r.owner for n, r in events_load.catalog().items()}
    owners.update({n: s.owner for n, s in events_load.signals().items()})
    return owners


def test_every_record_is_emitted_and_every_module_emits_exactly_its_records():
    owners = _shipped_owners()
    assert len(owners) > 100 and any(n.startswith("sig_") for n in owners), "каталог прочитан не тот"
    found = [*roles.defs("server"), *roles.defs("gateway")]
    assert sum(1 for d in found if d.events is not None) > 20, "объявления модулей прочитаны не те"
    assert gaps(found, KERNEL_EMITS, owners) == []


def _mod(name: str, *emits: str) -> Any:
    return SimpleNamespace(name=name, events=SimpleNamespace(EMITS=emits))


PLANTED = {"evt_a_one": "agent.a", "sig_a_changed": "agent.a", "evt_b_one": "agent.b", "evt_x_note": "agent.kernel"}
CLEAN = (_mod("a", "evt_a_one", "sig_a_changed"), _mod("b", "evt_b_one"))


def test_the_planted_catalog_without_gaps_is_clean():
    assert gaps(CLEAN, ["evt_x_note"], PLANTED) == []


def test_a_record_without_an_emitter_is_caught():
    got = gaps([CLEAN[0], _mod("b")], ["evt_x_note"], PLANTED)
    assert any(g.startswith("evt_b_one:") for g in got) and any(g.startswith("b:") for g in got)


def test_a_signal_without_an_emitter_is_caught():
    got = gaps([_mod("a", "evt_a_one"), CLEAN[1]], ["evt_x_note"], PLANTED)
    assert any(g.startswith("sig_a_changed:") for g in got)


def test_emits_with_a_name_of_another_module_is_caught():
    got = gaps([_mod("a", "evt_a_one", "sig_a_changed", "evt_b_one"), CLEAN[1]], ["evt_x_note"], PLANTED)
    assert got and all(g.startswith("a:") for g in got)


def test_a_name_out_of_the_catalog_is_caught():
    got = gaps([_mod("a", "evt_a_one", "sig_a_changed", "evt_a_ghost"), CLEAN[1]], ["evt_x_note"], PLANTED)
    assert any(g.startswith("evt_a_ghost:") for g in got)


def test_a_module_without_events_owns_nothing_unless_the_same_name_declares_them():
    bare = SimpleNamespace(name="b", events=None)
    assert any(g.startswith("b:") for g in gaps([CLEAN[0], bare], ["evt_x_note"], PLANTED))
    assert gaps([CLEAN[0], bare, CLEAN[1]], ["evt_x_note"], PLANTED) == []


def test_a_kernel_record_emitted_by_a_module_is_caught():
    got = gaps([_mod("a", "evt_a_one", "sig_a_changed", "evt_x_note"), CLEAN[1]], [], PLANTED)
    assert any(g.startswith("a:") for g in got) and any(g.startswith("kernel:") for g in got)
