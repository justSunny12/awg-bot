"""service.py — тексты событий службы: смена аккаунтов администратора, значения
файла настроек не приняты.

Слова смены доступа те же, что у прежних функций текста (`domain/notices/adminaccess`):
там они теперь берутся отсюда. Аккаунт — из привязки `account` события. Аккаунтам,
снятым кодом «заменить», пишет интерфейс по ответу операции (`DROPPED`), а не
событие.
"""
from __future__ import annotations

from typing import Final

from awgbot.proto import events as ev
from awgbot.render.events import Shown, template
from awgbot.render.words import esc_q, items


def account(subject: object, name: str = "", handle: str = "") -> str:
    """Как назвать аккаунт Telegram в уведомлении: имя и короткое имя, иначе номер."""
    if handle:
        return f"«{esc_q(name)}» (@{esc_q(handle)})" if name else f"@{esc_q(handle)}"
    return f"«{esc_q(name)}»" if name else f"<code>{esc_q(subject)}</code>"


DROPPED = ("🔐 Этот аккаунт больше не администратор сервера: доступ переведён на другой аккаунт кодом, "
           "выпущенным на сервере")


def replaced(who: str) -> str:
    return f"🔐 Аккаунт {who} теперь единственный аккаунт администратора сервера"


def added(who: str) -> str:
    return (f"🔐 Администратору сервера добавлен ещё один аккаунт Telegram: {who}.\n"
            "Если это не ты — оставь только свой аккаунт: на сервере <code>sudo awg-bot admin code --replace</code>")


def _who(s: Shown) -> str:
    bound = s.get("account")
    got = bound if isinstance(bound, dict) else {}
    return account(got.get("subject") or 0, str(got.get("name") or ""), str(got.get("handle") or ""))


@template(ev.evt_service_admin_access_changed, variants=["added"])
def _added(s: Shown) -> str:
    return added(_who(s))


@template(ev.evt_service_admin_access_changed, variants=["replaced"])
def _replaced(s: Shown) -> str:
    return replaced(_who(s))


# ── файл настроек: значения не приняты ───────────────────────────────────────

# почему значение не принято (`settings.model.FlawWhy`) словами
FLAW: Final = {
    "unknown": "такого ключа нет",
    "format": "значение не разбирается",
    "range": "число вне допустимых пределов",
    "choice": "значения нет среди допустимых",
    "long": "значение длиннее допустимого",
    "form": "значение не по форме",
    "owner": "значение не прошло проверку",
    "file": "файл не разобран целиком",
}
SETTINGS_START: Final = "⚠️ Файл настроек: значения не приняты"
SETTINGS_EDIT: Final = "⚠️ Файл настроек: правка не принята — действуют прежние значения"


SETTINGS_FIXED: Final = "✅ Файлы настроек в порядке — действуют записанные в них значения"
# что действует вместо непринятого — при старте у каждой строки своё: (ключ, файл целиком)
KEPT: Final = (" — действует прежнее значение", " — действуют последние принятые значения")
FELL: Final = (" — действует умолчание", " — действуют умолчания")


def acting(key: str, why: str, kept: bool) -> str:
    """Хвост строки: на чём работает хост; у незнакомого ключа действовать нечему."""
    return "" if why == "unknown" else (KEPT if kept else FELL)[0 if key else 1]


def flaw_line(file: str, key: str, why: str, value: str) -> str:
    """Строка непринятого значения; у неразобранного файла ключа нет — строка о файле с местом ошибки разбора
    (`value` — «строка:столбец» через запятую): сообщение о смещённой ошибке иначе повторяло бы прежнее слово в слово."""
    words = FLAW.get(why) or f"<code>{esc_q(why)}</code>"
    if not key:
        return f"• <code>{esc_q(file)}</code>: {words}{place_words(value)}"
    shown = f" = <code>{esc_q(value)}</code>" if value else ""
    return f"• <code>{esc_q(key)}</code>{shown} в <code>{esc_q(file)}</code>: {words}"


def place_words(value: str) -> str:
    """Место ошибки разбора словами; не узнать — ничего."""
    places = [p.split(":") for p in value.split(",") if p.count(":") == 1]
    shown = [f"строка {line}, столбец {col}" for line, col in places if line.isdecimal() and col.isdecimal()]
    return f" ({'; '.join(shown)})" if shown else ""


FLAWS_SHOWN: Final = 20                # строк в сообщении: файл от другой версии не принят десятками ключей, а длинное не уйдёт


def settings_refused(head: str, flaws: list[dict[str, object]], *, start: bool) -> str:
    """`start` — сверка при старте: что действует, говорит каждая строка; у правки руками это сказано заголовком."""
    lines = []
    for f in flaws[:FLAWS_SHOWN]:
        file, key, why, value = (str(f.get(k) or "") for k in ("file", "key", "why", "value"))
        lines.append(flaw_line(file, key, why, value) + (acting(key, why, bool(f.get("kept"))) if start else ""))
    if len(flaws) > FLAWS_SHOWN:
        lines.append(f"… и ещё {len(flaws) - FLAWS_SHOWN} — в журнале службы")
    return "\n".join([head, *lines])


def _flaws(s: Shown) -> list[dict[str, object]]:
    return [f for f in items(s, "items") if isinstance(f, dict)]


@template(ev.evt_service_settings_refused, variants=["start"])
def _refused_start(s: Shown) -> str:
    return settings_refused(SETTINGS_START, _flaws(s), start=True)


@template(ev.evt_service_settings_refused, variants=["fixed"])
def _refused_fixed(_s: Shown) -> str:
    return SETTINGS_FIXED


@template(ev.evt_service_settings_refused, variants=["edit"])
def _refused_edit(s: Shown) -> str:
    return settings_refused(SETTINGS_EDIT, _flaws(s), start=False)
