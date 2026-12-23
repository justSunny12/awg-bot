"""draft.py — слова черновика объявления: приглашение прислать текст, превью «так увидят получатели», ответы на черновик
вместо превью (длина, разметка, лишние картинки, пустое сообщение)."""
from __future__ import annotations

from typing import Any, Final, Sequence

from awgbot.render.broadcast.announcement import NAMES_SHOWN, Row, audience, link, names
from awgbot.render.clock import Clock
from awgbot.render.screen import details, head
from awgbot.render.units import plural_ru
from awgbot.render.words import days as days_word

EMPTY: Final = "⚠️ Пустое объявление — пришли текст или картинку"
SEND: Final = "📢 Отправить"
NO_TEXT: Final = "✍️ Текста нет — уйдут только картинки. Нужен текст — пришли его сообщением"


def prompt(rows: Sequence[Row], bot: str, days: int | None, text_max: int, caption_max: int, album: int) -> str:
    """«📢 Текст для профилей: [Ксюша], [Петя]» — адресаты поимённо: к подтверждению легко забыть, кого отметил."""
    out = head(f"📢 Текст для {'профиля' if len(rows) == 1 else 'профилей'}", value=names(rows, bot))
    if days is not None:
        out += f" · продление на {days_word(days)}"
    return (out + "\n\n" + f"Пришли текст или картинки — форматирование Telegram сохранится, картинок до {album}\n"
            + details(f"без картинок — до {text_max} символов, с картинками — до {caption_max}"))


def _who(n: int) -> str:
    return f"{n} {plural_ru(n, 'адресат', 'адресата', 'адресатов')}"


def _plan_line(clock: Clock, row: Row, plan: Any, bot: str) -> str:
    if plan.unlimited or plan.new_end is None:
        return f"• {link(row, bot)}: ∞ — без продления"
    old = clock.date(plan.old_end) if plan.old_end is not None else ""
    return f"• {link(row, bot)}: {'🔴 ' if plan.from_now else ''}{old} → {clock.date(plan.new_end)}"


def _extension(clock: Clock, days: int, plan: Sequence[tuple[Row, Any]], n: int, bot: str) -> str:
    """Подвал превью с продлением: даты каждого, не больше `NAMES_SHOWN` строк — дальше «… и ещё N» своей строкой
    (к датам последнего не клеить: читалось бы как «+N дней»)."""
    lines = [f"{_who(n)} · продление на <b>{days_word(days)}</b>:"]
    lines += [_plan_line(clock, row, p, bot) for row, p in plan[:NAMES_SHOWN]]
    if len(plan) > NAMES_SHOWN:
        lines.append(f"… и ещё {len(plan) - NAMES_SHOWN}")
    return "\n".join(lines)


def preview(clock: Clock, rows: Sequence[Row], n: int, friends: bool, bot: str, *, photos: bool, text: str,
            days: int | None = None, plan: Sequence[tuple[Row, Any]] = ()) -> str:
    """Блок подтверждения: «👇 Так увидят получатели · 2 адресата, владельцы профилей: …» и под ним само объявление;
    с картинками (`photos`) объявление уже стоит альбомом выше — «👆», и текста в блоке нет; без текста — так и
    сказано. С продлением — кому и на сколько вместо имён."""
    foot = (_extension(clock, days, plan, n, bot) if days is not None
            else f"{_who(n)}, {audience(rows, friends, bot)}")
    out = head(("👆" if photos else "👇") + " Так увидят получатели", meta=[foot])
    if photos:
        return out + (f"\n{NO_TEXT}" if not text else "")
    return out + f"\n\n{text}"


def too_many(album: int) -> str:
    return (f"🖼 Больше {album} картинок в одно сообщение Telegram не берёт — лишние не приняты, объявление уйдёт с "
            f"первыми {album}.")


def too_long(actual: int, limit: int, photos: bool) -> str:
    """Отказ по длине: и длина, и предел — «слишком длинно» без цифр заставляет резать наугад."""
    why = " — с картинками текст едет подписью, а у неё лимит жёстче" if photos else ""
    return (f"✂️ Не отправлено: в объявлении <b>{actual}</b> символов при лимите <b>{limit}</b>{why}.\n\n"
            f"Лишних: {actual - limit}. Сократи и пришли заново — картинки и адресаты сохранены.")


def refused(long: bool) -> str:
    """Telegram не принял превью: по длине — своим именем, прочее — разметка: тот же текст провалил бы и рассылку."""
    if long:
        return "⚠️ Превью не отправлено: текст длиннее лимита Telegram. Сократи текст и пришли заново."
    return "⚠️ Разметка бракованная (незакрытый тег?). Проверь текст и пришли заново."


__all__ = ["EMPTY", "NO_TEXT", "SEND", "preview", "prompt", "refused", "too_long", "too_many"]
