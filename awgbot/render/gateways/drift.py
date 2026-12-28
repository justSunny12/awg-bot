"""drift.py — слова «🛰 Расхождения конфигурации» шлюза: что на шлюзе иначе, чем выдал сервер, — на сейчас.

Слова настроек обвязки, значений и групп устройств администратора — те же, что у уведомления о расхождении
(`render/gateway/drift.py`): экран и уведомление говорят одно. Настройки — таблицей «что — у сервера …, на шлюзе …»,
устройства — группами строк страницами; группа, начатая на прошлой странице, продолжается под своей шапкой. Чего шлюз не
применил — строкой без значений, с причиной отказа. Расхождений нет — так и сказано; шлюз ещё не прислал своих настроек — сравнивать не с
чем, и это не «актуальна»; шлюз не на связи — сказано, что сравнение по его последним данным.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Final

from awgbot.render.gateway import drift as said
from awgbot.render.gateway.doc import HUMAN
from awgbot.render.lists import page_label
from awgbot.render.gateways import terms
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import _e
from awgbot.render.textfmt.fit import Step

STEP: Final = "Расхождения"                 # шаг пути: чего — сказано шагом раньше, полное имя в путь не встаёт
FRESH: Final = "Конфигурация актуальна — расхождений сейчас нет"
NO_SNAP: Final = "Шлюз ещё не присылал своих настроек — сравнивать не с чем"
CUT: Final = "Длинные значения показаны не целиком"
# устройства администратора по виду расхождения: (одно, несколько) — слова уведомления
GROUPS: Final[Mapping[str, tuple[str, str]]] = {"admin_missing": said.ADMIN_MISSING, "admin_alien": said.ADMIN_ALIEN,
                                                "admin_gone": said.ADMIN_GONE}
# не применённое шлюзом (вид расхождения) → (что, что с ним)
_UNAPPLIED: Final = "шлюз не применил"
BROKEN: Final[Mapping[str, tuple[str, str]]] = {
    "contract": (said.LINK_ROW[1], _UNAPPLIED),
    "link_unreverted": (said.LINK_ROW[1], f"{_UNAPPLIED} и не вернул прежний"),
    "env_unreverted": (said.ENV_ROW[1], f"{_UNAPPLIED} и не вернул прежние"),
}

SECTIONS: Final[Mapping[str, str]] = {"contract": "link", "link_unreverted": "link", "env_unreverted": "env"}
REJECTED: Final = "Шлюз отклонил настройки целиком и ничего не менял"
NO_WHY: Final = "причина не названа"


def count(n: int) -> str:
    return rich.para(f"Расхождений: {n}")


def head(usable: bool, stale: str) -> list[str]:
    """Абзацы под путём: шлюз чужой линии выпусков (`usable` ложно); шлюз не на связи — `stale`, момент его последних
    данных (готовая разметка часов; пусто — на связи)."""
    out = [] if usable else [rich.para(terms.OTHER_LINE)]
    if stale:
        out.append(rich.para(f"⚠️ Шлюз не на связи — сравнение по его данным на {stale}"))
    return out


def clean(seen: bool) -> str:
    """Расхождений нет: `seen` — шлюз присылал свои настройки (иначе сравнивать не с чем)."""
    return rich.para(FRESH if seen else NO_SNAP)


def settings(rows: Sequence[tuple[str, str]]) -> str:
    """Настройки обвязки таблицей (`env`); строк нет — таблицы нет."""
    return rich.table(rows)


def cut(was: bool) -> str:
    return rich.para(CUT) if was else ""


def env(key: str, mine: str, theirs: str) -> tuple[str, str]:
    """Строка настройки обвязки (`key` — ключ договора, `DriftItem.key`); незнакомый ключ — как есть."""
    name, human = said.ENV_KEYS.get(key, (key, key))
    return _e(human), said.drift_value(name, mine, theirs, html=True)


def group(kind: str, rows: Sequence[tuple[str, str]], total: int) -> str:
    """Устройства администратора одного вида на странице: (адрес, имя; пусто — имени не узнать); `total` — сколько их
    всего: шапка согласуется со всем числом, а не со страницей."""
    one, many = GROUPS[kind]
    words = (one, one) if total == 1 else (many, many)
    return rich.para(*said.admin_group([a for a, _ in rows], dict(rows), words, len(rows), lambda _n: ""))


def _unapplied(what: str, how: str, why: str) -> str:
    """«Конфиг линка — шлюз не применил: …»; причина, которая сама начинается с имени раздела, его не повторяет."""
    why = why.removeprefix(f"{what}: ")
    return f"{what[:1].upper()}{what[1:]} — {how}" + (f": {why}" if why else "")


def broken(kinds: Sequence[str], why: Mapping[str, str]) -> str:
    """Что шлюз не применил, строками; `why` — раздел документа → причина (разметка); пусто — ничего."""
    lines = [_unapplied(*BROKEN[kind], why.get(SECTIONS[kind], "")) for kind in kinds]
    return rich.para(*lines) if lines else ""


def refused(why: Mapping[str, str], kinds: Sequence[str]) -> str:
    """Отказы шлюза, которых среди расхождений `kinds` нет: документ целиком (`*`) и прочие разделы; пусто — нет."""
    told = {SECTIONS[kind] for kind in kinds}
    lines = [f"⚠️ {REJECTED}: {words or NO_WHY}" if section == "*" else
             _unapplied(HUMAN.get(section, _e(section)), _UNAPPLIED, words)
             for section, words in why.items() if section not in told]
    return rich.para(*lines) if lines else ""


def page(steps: Sequence[Step], blocks: Sequence[str], turns: str, *, at: tuple[int, int]) -> str:
    """Расхождения страницей: `blocks` — готовые абзацы и таблица по порядку."""
    return "".join([rich.path(*steps, Step(STEP), page=page_label(*at)), *blocks, turns])


__all__ = ["BROKEN", "CUT", "FRESH", "GROUPS", "NO_SNAP", "NO_WHY", "REJECTED", "SECTIONS", "STEP", "broken", "clean", "count", "cut", "env",
           "group", "head", "page", "refused", "settings"]
