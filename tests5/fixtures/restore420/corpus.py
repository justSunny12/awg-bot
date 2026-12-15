"""Эталоны корпуса и сравнение с ними — для стороны текущего кода.

Эталон — проекция итоговой базы слияния 4.2.0 (golden/<сценарий>.json, снимает
build.py). Сторона текущего кода строит ту же проекцию по своей базе-результату
и зовёт `diff`: отличие, которого нет в ALLOWED, — ошибка слияния.

Пути проекции — через «/»: `profiles/<время создания>/sub/status`,
`devices/<ключ>/gateway`, `slots/<номер>/device`, `state/<ключ>`, `liveness/<номер>/up`, `lost`,
`dead`, `blocked`, `admin`, `plan/cases`, `recheck`. Списки — листья.
"""
from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

from tests5.fixtures.restore420 import scenarios

HERE = Path(__file__).resolve().parent
GOLDEN = HERE / "golden"
PARTS = ("profiles", "devices", "slots", "state", "liveness", "admin", "blocked", "lost", "dead", "plan", "recheck")


@dataclass(frozen=True)
class Allowed:
    """Отличие от 4.2.0, принятое намеренно: сценарии и пути — шаблонами fnmatch; `fields` — отличие принято только
    в этих полях значения-объекта (JSON-текст), прочее значение сравнивается."""
    scenarios: tuple[str, ...]
    paths: tuple[str, ...]
    reason: str
    fields: tuple[str, ...] = ()    # пусто — отличие принято в значении целиком

    def covers(self, scenario: str, path: str) -> bool:
        return (any(fnmatchcase(scenario, s) for s in self.scenarios)
                and any(fnmatchcase(path, p) for p in self.paths))

    def accepts(self, scenario: str, path: str, want: object, got: object) -> bool:
        if not self.covers(scenario, path):
            return False
        return not self.fields or _without(want, self.fields) == _without(got, self.fields)


def _without(value: object, fields: tuple[str, ...]) -> object:
    """Значение без названных полей; не JSON-объект — как есть (сравнивается целиком)."""
    try:
        doc = json.loads(value) if isinstance(value, str) else None
    except ValueError:
        doc = None
    if not isinstance(doc, dict):
        return value
    return {k: v for k, v in doc.items() if k not in fields}


# копия настроек шлюза: текущему слоту на читаемой живой — живая (значение другое целиком), слоту из копии и
# любому при нечитаемой живой — блок копии без пометки вопроса; пары «сценарий → слот» — по описанию корпуса тем
# же признаком, которым судит слияние, а не перечнем имён. Правило — одной записью на номер слота с одним путём:
# `covers` берёт произведение сценариев и путей, и общие множества прикрыли бы в сценарии и чужой слот (добавленный
# после копии), а по слоту произведение совпадает с парами — новый сценарий не окажется молча вне правила или под
# ним
_KEPT_CASES = ("same", "rekeyed", "device", "twin")
_KEPT = sorted({(s.name, n) for s in scenarios.SCENARIOS if not s.live.unreadable
                for n, c in s.cases if c in _KEPT_CASES})
_COPIED = sorted({(s.name, n) for s in scenarios.SCENARIOS
                  for n, c in s.cases if c == "restored" or (s.live.unreadable and c in _KEPT_CASES)})


def _by_slot(pairs: list[tuple[str, int]]) -> list[tuple[int, tuple[str, ...]]]:
    """Пары «сценарий → слот» по номеру слота: сценарии, где этот слот попадает под правило."""
    out: dict[int, set[str]] = {}
    for name, slot in pairs:
        out.setdefault(slot, set()).add(name)
    return [(slot, tuple(sorted(names))) for slot, names in sorted(out.items())]


ALLOWED: tuple[Allowed, ...] = (
    Allowed(("same_*",),
            ("recheck", "recheck/*", "blocked", "profiles/*/block", "profiles/*/sub/status", "profiles/*/sub/notified",
             "profiles/*/quota/notified", "devices/*/block"),
            "пересчёт сроков и учёта идёт на любой линии; 4.2.0 пересчитывал только на другой"),
    Allowed(("clean_*", "foreign_*", "unreadable_*"), ("state/email_check",),
            "итог проверки ящика сбрасывается и на другой линии: ящик проверяется на этом хосте заново"),
    Allowed(("clean_removed_added", "foreign_removed_added"), ("state/gwkeep_1",),
            "слот, снятый и назначенный заново после копии, берёт копию настроек шлюза живой базы: новому шлюзу — "
            "его настройки, а не копии снятого"),
    *(Allowed(names, (f"state/gwkeep_{slot}",),
              "текущему слоту — его живая копия настроек шлюза, а не блок из резервной копии с вопросом "
              "«вернуть?»: шлюз остаётся на своих настройках") for slot, names in _by_slot(_KEPT)),
    *(Allowed(names, (f"state/gwkeep_{slot}",),
              "блок из резервной копии кладётся без пометки вопроса: шлюз получит подтверждение и пришлёт свои "
              "настройки сам", fields=("offer", "offer_from")) for slot, names in _by_slot(_COPIED)),
    Allowed(("clean_*", "foreign_*"), tuple(f"state/{k}" for k in scenarios.HOST_FACTS),
            "факты хоста на другой линии — текущие: отметки, счётчики и признаки этого хоста, а не того, где снята "
            "копия"),
    Allowed(("clean_device_on_slot_address", "foreign_same_key_on_slot_address"),
            ("lost", f"devices/{scenarios.key(11)}/id"),
            "устройство шлюза копии, место которого занял шлюз этого сервера, — не потеря пользователя: перенос "
            "занимает его запись (и её номер), в итоге его нет"),
    Allowed(("*",), ("slots/*/preferred",),
            "признака «предпочтительный» у слота нет: после перезагрузки трафик несёт последний использованный шлюз, "
            "записи нет — первый отвечающий по номеру"),
)
# Признак шлюза в проекции — «устройство слота или его двойник» по таблице слотов: колонка
# is_gateway в 4.2.0 пуста с 2.24.0, и устройство снятого слота у 4.2.0 уже не шлюз — снятие
# признака текущим кодом с эталоном совпадает, отличия здесь нет.
# Ключи состояния без аналога в 4.2.0 не сравниваются — сторона текущего кода называет в
# `prefixes` только ключи с аналогом, правило прочих задаёт реестр и проверяют тесты
# читателя. Коды и привязки администратора в 4.2.0 аналога не имеют и в проекцию не
# входят; пиры конфига основного интерфейса — файл, а не база: оба отличия проверяют
# тесты шагов слияния, а не корпус.


def names() -> list[str]:
    return [s.name for s in scenarios.SCENARIOS]


def load(name: str) -> dict[str, Any]:
    """Эталон сценария целиком: {scenario, digest, now, projection}."""
    data = json.loads((GOLDEN / f"{name}.json").read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(name)
    return data


def projection(name: str) -> dict[str, Any]:
    doc = load(name)["projection"]
    if not isinstance(doc, dict):
        raise ValueError(name)
    return doc


def flat(doc: Mapping[str, object], prefix: str = "") -> dict[str, object]:
    """Проекция листьями по путям; словарь — ветвь, всё прочее — лист."""
    out: dict[str, object] = {}
    for k, v in doc.items():
        path = f"{prefix}/{k}" if prefix else str(k)
        if isinstance(v, Mapping) and v:
            out.update(flat(v, path))
        else:
            out[path] = v
    return out


def diff(name: str, got: Mapping[str, object], *, prefixes: Iterable[str],
         allowed: Iterable[Allowed] = ALLOWED) -> list[str]:
    """Отличия проекции `got` от эталона сценария под путями `prefixes`, кроме
    принятых; пустой список — совпало. Путь, которого нет с одной стороны, —
    тоже отличие."""
    want, have = flat(projection(name)), flat(got)
    pre = tuple(prefixes)
    rules = tuple(allowed)
    out = []
    for path in sorted(set(want) | set(have)):
        if not any(path == p or path.startswith(p + "/") for p in pre):
            continue
        a, b = want.get(path, "<нет>"), have.get(path, "<нет>")
        if a != b and not any(r.accepts(name, path, a, b) for r in rules):
            out.append(f"{name}: {path}: 4.2.0 {a!r}, сейчас {b!r}")
    return out
