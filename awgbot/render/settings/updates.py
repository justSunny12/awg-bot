"""updates.py — слова «⬆️ Обновлений»: что с выпусками, строки сервера AWG и шлюзов, что не так под таблицей, список
изменений, слой срока проверки. Что со шлюзом в ходе — слова `render/hosts.py`, причины — `render/fleet.py`: одни у
экрана и у живого сообщения хода."""
from __future__ import annotations

import html
import re
from collections.abc import Sequence
from typing import Final

from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import TEXT_MAX
from awgbot.render.textfmt.base import _e
from awgbot.render.units import plural_ru
from awgbot.render.updates import changelog_lines, changelog_link
from awgbot.render.words import esc_q, ver

NOTIFY: Final = "🔔 Уведомлять"
NOTIFY_SAID: Final = "Уведомления об обновлениях"
SCHEDULE: Final = "📅 Проверка"
LAST: Final = rich.NEST + "последняя"
MORE: Final = "🛰 …"                          # строка вместо шлюзов сверх показанных
CHECKING: Final = "проверяю…"
NEVER: Final = "ещё не было"
UNKNOWN: Final = "версия неизвестна"
OK: Final = "🟢 Версия актуальна"
FAILED: Final = "🔴 Проверить выпуски не удалось"
ROLLBACK_FAILED: Final = "⚠️ Откат не удался — пока не нажмёшь «🔁 Повторить», сервер AWG шлюзам команд не шлёт"
ORDER: Final = ("Шлюзы обновятся по одному: сначала резервные, последним — активный, за ними сервер AWG. Линк шлюза на "
                "время его обновления ненадолго пропадёт. Не удастся обновить один из шлюзов — все вернутся на прежнюю "
                "версию")
ORDER_LATE: Final = ("Обновятся только отставшие шлюзы, по одному: сервер AWG уже на этой версии. Линк шлюза на время его "
                     "обновления ненадолго пропадёт. Не удастся обновить один из них — все вернутся на прежнюю версию")
RELEASE: Final = "Обновление"                 # шаг пути доступного выпуска
INSTALL: Final = "⬆️ Обновить"
MOVING: Final = "идёт переезд профилей на новое ядро — сначала заверши его"
# срок проверки выпусков: слово ключа → как его говорит строка, и подпись кнопки слоя
EVERY: Final = {"day": "раз в день", "week": "раз в неделю", "month": "раз в месяц"}
PICKS: Final = (("day", "День"), ("week", "Неделя"), ("month", "Месяц"))
SKIPPED_SHOWN: Final = 3                     # пропущенных выпусков поимённо; сверх — счётом
_ROOM: Final = 64                            # знаков на обёртку списка изменений и запас
_TAG: Final = re.compile(r"<[^>]+>")


def _v(version: str) -> str:
    return esc_q(ver(version))


def version(v: str) -> str:
    """Версия хоста; не узнать — словами, а не пустотой."""
    return _v(v) if v else UNKNOWN


def arrow(v: str, target: str) -> str:
    return f"{version(v)} → {_v(target)}"


def gateway(name: str, label: str) -> str:
    """Подпись строки шлюза: `name` — готовый HTML имени, `label` — подпись места от человека."""
    return f"🛰 {name}" + (f" ({_e(label)})" if label else "")


def more(n: int) -> str:
    return f"и ещё {n}"


def late(n: int) -> str:
    """`n` шлюзов старше сервера: его версия — строкой ниже."""
    return f"🟡 {n} {plural_ru(n, 'шлюз не обновлён', 'шлюза не обновлены', 'шлюзов не обновлены')}"


def running(tag: str) -> str:
    return f"⏳ Идёт обновление до {_v(tag)}"


def available(tag: str) -> str:
    return f"⬆️ <b>Доступна {_v(tag)}</b>"


def available_after(tag: str) -> str:
    """Есть выпуск новее, но сперва выравнивается парк: к новому выпуску с отставшим шлюзом не обновиться."""
    return f"⬆️ Доступна {_v(tag)} — сначала обнови отставшие шлюзы"


def back(tag: str, who: str, returned: str, now: str, why: str, newer: str = "") -> str:
    """Ход отменён: кто вернулся и на что (готовый HTML), почему (готовый HTML; пусто — причины нет); `newer` — цель новее отменённой."""
    back_ = f" — {who} {returned} на {now}" if who else ""
    line = f"⚠️ Обновление до {_v(tag)} отменено{back_}" + (f": {why}" if why else "")
    return line + (f". Доступна новее — {_v(newer)}" if newer else "")


def other_build(name: str, label: str, v: str) -> str:
    """Шлюз на сборке не из выпуска: командой сервера AWG его не обновить."""
    return f"⚠️ {gateway(name, label).removeprefix('🛰 ')}: агент {version(v)} собран не из выпуска — обнови его на самом шлюзе"


def skipped(tags: Sequence[str]) -> list[str]:
    """Выпуски, сведения о которых не прочитаны: до трёх поимённо, больше — первый и счёт прочих."""
    one = "⚠️ {} пропущен: сведения о выпуске не прочитаны — попробую при следующей проверке"
    if len(tags) <= SKIPPED_SHOWN:
        return [one.format(_v(t)) for t in tags]
    n = len(tags) - 1
    return [one.format(_v(tags[0])), f"⚠️ Ещё {n} {plural_ru(n, 'выпуск пропущен', 'выпуска пропущены', 'выпусков пропущены')}"]


def start(tag: str) -> str:
    """Подпись кнопки хода."""
    return f"⬆️ Обновить до {_v(tag)}"


def blocked(tag: str) -> str:
    return f"⛔ Обновить до {_v(tag)} сейчас нельзя: {MOVING}"


def unknown(tag: str) -> str:
    """Идёт переезд, а служба хоста не ответила о поколении ядра: можно ли обновиться — не узнать."""
    return f"⚠️ Можно ли сейчас обновиться до {_v(tag)}, не узнать: служба хоста не ответила"


def visible(page: str) -> int:
    """Сколько знаков экрана видит Telegram: без разметки."""
    return len(html.unescape(_TAG.sub("", page)))


def _title(tag: str) -> str:
    return f"{_v(tag)} — список изменений"


def _listed(body: str, tag: str, repo: str, taken: int) -> list[str]:
    return changelog_lines(body, TEXT_MAX - taken - _ROOM, tag, repo) or [changelog_link(tag, repo)]


def release(body: str, tag: str, repo: str, taken: int) -> str:
    """Список изменений доступного выпуска — раскрыт и целиком: за ним сюда и пришли; длину держит предел сообщения
    (`taken`, как у `changes`)."""
    return rich.fold(_title(tag), rich.para(*_listed(body, tag, repo, taken)), opened=True)


def changes(body: str, tag: str, repo: str, taken: int) -> str:
    """Список изменений раскрываемым блоком, обрезанный так, чтобы весь экран (`taken` — видимые знаки остального)
    влез в предел сообщения; у выпуска списка нет — ссылка на страницу выпуска. Внутри — раскрываемая цитата: длинный
    список не растягивает раскрытый блок на несколько экранов."""
    return rich.fold(_title(tag), rich.quote(*_listed(body, tag, repo, taken), more=True))


# ── срок проверки ────────────────────────────────────────────────────────────
def every(word: str) -> str:
    return EVERY.get(word, _e(word))


def schedule_said(word: str) -> str:
    return f"Проверка выпусков: {every(word)}"


def schedule_layer(word: str) -> str:
    return rich.para(f"📅 <b>Проверка выпусков</b> · сейчас {every(word)}")


__all__ = ["CHECKING", "EVERY", "FAILED", "INSTALL", "LAST", "MORE", "MOVING", "NEVER", "NOTIFY", "NOTIFY_SAID", "OK",
           "ORDER", "ORDER_LATE", "PICKS", "RELEASE", "ROLLBACK_FAILED", "SCHEDULE", "SKIPPED_SHOWN", "UNKNOWN", "arrow", "available", "available_after", "back",
           "blocked", "changes", "every", "gateway", "late", "more", "other_build", "release", "running", "schedule_layer",
           "schedule_said", "skipped", "start", "unknown", "version", "visible"]
