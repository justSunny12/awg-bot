"""running.py — живое сообщение хода обновления парка и его итог: заголовок, строка каждого хоста, кто обновлён, кто
остался после неудавшегося отката. Что с каждым хостом, считает бот (`bot/fleet/hosts.py`), слова состояний —
`render/hosts.py`; здесь — сообщение вокруг них.

Сообщение правится по ходу и обязано влезть в предел Telegram при любом парке: у пятнадцати шлюзов длинные имена,
причины и тексты системы вместе длиннее предела, а не вошедшая правка оставила бы в чате прежний шаг. Поэтому сначала
уходят тексты системы, затем хосты сверх вошедших — числом, со ссылкой на экран, где видны все.
"""
from __future__ import annotations

import html
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Final

from awgbot.render import links
from awgbot.render.fleet import WHO
from awgbot.render.hosts import returned
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import clip
from awgbot.render.updates import AGENT_JOURNAL, LOST, changelog_lines, changelog_title
from awgbot.render.words import OS_SHOWN, esc_q, ver

GATEWAY: Final = "🛰"
BEGAN: Final = "Причина отката — "
# видимого текста на сообщение: запас до 4096 — на расхождение счёта (эмодзи вне BMP — две единицы) и на кнопки итога
BUDGET: Final = 3500
_TAGS: Final = re.compile(r"<[^>]+>")
_ROOM: Final = 40                                      # на заголовок раскрываемого блока и переводы строк


@dataclass(frozen=True)
class Host:
    """Строка хоста в таблице: подпись и значение — готовый HTML; `detail` — текст системы под ней, как есть."""
    label: str
    value: str
    detail: str = ""


@dataclass(frozen=True)
class Stay:
    """Хост, не вернувшийся откатом: кто (готовый HTML; пусто — сервер AWG), на чём остался, почему (готовый HTML) и
    текст системы, как есть."""
    who: str
    version: str
    why: str = ""
    detail: str = ""


def seen(text: str) -> int:
    """Видимая длина сообщения, как её считает Telegram: без разметки, в единицах UTF-16."""
    return len(html.unescape(_TAGS.sub("", text)).encode("utf-16-le")) // 2


def door(slot: int, name: str) -> str:
    """Имя шлюза — дверью в его карточку: сообщение остаётся в чате, меню под ним уже другое."""
    return rich.go(links.param(links.GW, int(slot)), name or f"шлюз {int(slot)}")


def plain(slot: int, name: str) -> str:
    """Имя шлюза простыми словами: пока идёт ход, уходить с его сообщения некуда."""
    return esc_q(name or f"шлюз {int(slot)}")


def gw_label(slot: int, name: str, label: str = "", *, over: bool = True) -> str:
    """Подпись шлюза в таблице хода: имя (ход кончился, `over`, — дверью) и подпись места."""
    return f"{GATEWAY} {door(slot, name) if over else plain(slot, name)}" + (f" ({esc_q(label)})" if label else "")


def _v(version: str) -> str:
    return esc_q(ver(version))


def _sys(detail: str) -> str:
    """Текст системы — моноширинным, обрезанным, одной строкой: перевод строки в строке сообщения не живёт."""
    flat = " ".join(str(detail or "").split())
    return f"<code>{html.escape(clip(flat, OS_SHOWN), quote=False)}</code>" if flat else ""


def more(n: int) -> str:
    """Хосты, не вошедшие в сообщение, — числом."""
    return f"… и ещё {n} — в «⚙️ Настройки» → «⬆️ Обновления»"


def _fit(make: Callable[[int, bool], str], n: int) -> str:
    """Самое полное сообщение, которое влезает: `make(k, details)` — с первыми `k` хостами из `n`, с текстами системы
    или без них."""
    for k, details in ((n, True), *((k, False) for k in range(n, -1, -1))):
        text = make(k, details)
        if seen(text) <= BUDGET or k == 0:
            return text
    raise AssertionError("unreachable")


def _table(hosts: Sequence[Host], k: int, details: bool) -> str:
    rows: list[tuple[str, str]] = []
    for h in hosts[:k]:
        rows.append((h.label, h.value))
        if details and h.detail:
            rows.append((rich.NEST + _sys(h.detail), ""))
    tail = rich.para(more(len(hosts) - k)) if k < len(hosts) else ""
    return rich.facts(rows) + tail


def _with_table(head: str, hosts: Sequence[Host], tail: str = "") -> str:
    return _fit(lambda k, details: rich.para(head) + _table(hosts, k, details) + tail, len(hosts))


def going(tag: str, hosts: Sequence[Host]) -> str:
    """Ход вперёд: шлюзы в порядке хода, сервер AWG последним."""
    return _with_table(f"⏳ <b>Обновление до {_v(tag)}</b>", hosts)


def undoing(tag: str, prev: str, who: str, hosts: Sequence[Host]) -> str:
    """Ход не удался и возвращает `who` (в середине фразы; пусто — некого) на `prev` (готовый HTML)."""
    back = f" — возвращаю {who} на {prev}" if who else ""
    return _with_table(f"⏳ <b>Обновление до {_v(tag)} не удалось{back}</b>", hosts)


def cancelled(tag: str, prev: str, who: tuple[str, bool], hosts: Sequence[Host], *, lost: bool, why: str = "") -> str:
    """Итог: ход отменён, откат прошёл; `why` — причина (готовый HTML), когда её нет ни в одной строке хоста; `prev` — куда вернулись (готовый HTML). `who` — кто вернулся и их ли несколько (`render/hosts.who`); никого — никто и не
    менялся. `lost` — сделанное за время обновления могло пропасть: причины — в строках хостов, поэтому после них."""
    back = f" — {who[0]} {returned(who[1])} на {prev}" if who[0] else ""
    return _with_table(f"⚠️ <b>Обновление до {_v(tag)} отменено</b>{back}{f': {why}' if why else ''}", hosts, rich.para(LOST) if lost else "")


def done(tag: str, server: bool, names: Sequence[str], body: str, repo: str) -> str:
    """Итог: обновлено. `server` и `names` (двери) — кто обновлялся этим ходом; `body` — список изменений выпуска
    (пусто — блока нет). Выпуск назван один раз: заголовком списка, а без списка — самим итогом."""
    changes = str(body or "").strip()
    said = "Обновление завершено" if changes else f"Обновлено до {_v(tag)}"
    who = [*(["сервер AWG"] if server else []), *names]

    def make(k: int, _details: bool) -> str:
        shown = who[:int(server) + k]
        rest = len(names) - k
        head = f"✅ <b>{said}</b>" + (f": {', '.join(shown)}" if shown else "")
        return rich.para(head, *([more(rest)] if rest > 0 else []))
    text = _fit(make, len(names))
    if not changes:
        return text
    budget = BUDGET - seen(text) - _ROOM
    return text + rich.fold(changelog_title(tag), rich.para(*changelog_lines(body, budget, tag, repo)))


def _stay(s: Stay, details: bool, *, inner: bool) -> list[str]:
    who = s.who or WHO["server"][1 if inner else 0]
    why = f" — {s.why}" if s.why else ""
    sys = _sys(s.detail) if details else ""
    return [f"{who} остался на {_v(s.version)}{why}", *([sys] if sys else [])]


def failed_back(stayed: Sequence[Stay], back: str, prev: str, absent: Sequence[str], tag: str,
                *, with_server: int = 0, lost: bool = False, began: str = "") -> str:
    """Итог: откат не удался. `stayed` — кто не вернулся, сервер AWG первым; `back` — кто вернулся (в середине фразы,
    пусто — никто), `prev` — на что (готовый HTML); `absent` — двери шлюзов, пропустивших откат без связи: остались на `tag`; `with_server` — сколько
    шлюзов осталось на `tag` вместе с сервером AWG; `lost` — сделанное за время обновления могло пропасть; `began` — из-за чего начат откат (готовый HTML), когда это не
    сказано больше нигде. Журнал — у сервера AWG,
    когда остался он, иначе — у шлюза."""
    head = "⚠️ <b>Откат не удался</b>"
    where = "хоста" if any(not s.who for s in stayed) else "шлюза"
    returned_line = f"{back[:1].upper()}{back[1:]} — {prev}. " if back else ""
    if with_server:
        returned_line = f"{'Шлюз остался' if with_server == 1 else 'Шлюзы остались'} на {_v(tag)} вместе с ним. "
    tail = (f"{returned_line}Пока не нажмёшь «🔁 Повторить», сервер AWG шлюзам команд не шлёт; журнал {where}: "
            f"{AGENT_JOURNAL}")
    gone = [f"🟡 {name} был не на связи — остался на {_v(tag)}" for name in absent]

    def make(k: int, details: bool) -> str:
        kept = list(stayed[:k])
        lines: list[str] = []
        if len(stayed) == 1 and kept:
            first, *rest = _stay(kept[0], details, inner=True)
            lines = [f"{head}: {first}", *rest]
        else:
            lines = [f"{head}:" if stayed else head, *(x for s in kept for x in _stay(s, details, inner=False))]
        lines += gone[:max(0, k - len(stayed))]
        left = len(stayed) + len(gone) - k
        return rich.para(*lines, *([more(left)] if left > 0 else []), *([f"{BEGAN}{began}"] if began else []), *([LOST] if lost else []), tail)
    return _fit(make, len(stayed) + len(gone))


__all__ = ["BEGAN", "BUDGET", "GATEWAY", "Host", "Stay", "cancelled", "done", "door", "failed_back", "going",
           "gw_label", "more", "plain", "seen", "undoing"]
