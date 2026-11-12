"""firewall.py — часть пакета notices (см. __init__): проверка входа при правке
списка адресов SSH-доступа — сообщение о начале и итоги.

Проверка входа — событие с двумя действиями: «подтвердить» и «откатить». Их
принимает любой канал, который это событие показывает: чат бота (кнопки под
сообщением) и терминал (`awg-bot firewall confirm|rollback`); бота нет — остаётся
терминал. Тексты и действия здесь от канала не зависят — новый канал (этап
событий 5.0.0) подписывается на то же событие с теми же двумя действиями.

Каждое сообщение говорит, что именно меняется и кто это начал (канал и
пользователь): администратор, увидевший его в чате, должен понять, его ли это
действие, не открывая терминал. Все сообщения — со звуком.
"""

from __future__ import annotations

from awgbot.core.fw.model import TRY_MAX, TRY_MIN
from awgbot.domain import fwtrial
from awgbot.util.textfmt import _e

CONFIRM_BUTTON = "✅ Подтвердить"
ROLLBACK_BUTTON = "↩️ Откатить сейчас"
HIDE_BUTTON = "Скрыть"
CONFIRM_COMMAND = "awg-bot firewall confirm"
_WHAT = "список адресов, которым разрешён SSH-доступ к серверу"
_WHAT_IN = "списке адресов, которым разрешён SSH-доступ к серверу"

# Канал действия словами: ключ → (именительный — «(SSH, user: …)», родительный — «отмена из …»).
# Единственное место, где канал превращается в слово; новый канал — одна строка.
CHANNELS: dict[str, tuple[str, str]] = {
    fwtrial.SSH: ("SSH", "SSH"),
    fwtrial.BOT: ("бот", "бота"),
}


def _channel(by: dict | None) -> tuple[str, str] | None:
    """Слова канала из `by` записи. Ключ ищется без учёта регистра: в записях
    прежних выпусков канал терминала написан как «SSH». Канала нет в таблице — None."""
    return CHANNELS.get(str((by or {}).get("channel") or "").strip().lower())


def _plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return one
    return few if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else many


def span(seconds: int) -> str:
    """Срок словами в винительном падеже («через …»): «3 минуты»; не целое число
    минут — секундами, без округления («90 секунд»). Один счёт для чата и терминала."""
    s = max(1, int(seconds))
    if s % 60:
        return f"{s} {_plural(s, 'секунду', 'секунды', 'секунд')}"
    n = s // 60
    return f"{n} {_plural(n, 'минуту', 'минуты', 'минут')}"


def off_outcome(rec: dict) -> str:
    """Итог проверки входа, которую сняло выключение фильтра: вход после него
    открыт со всех адресов, каким бы ни был прежний список."""
    return trial_outcome(fwtrial.ROLLED, {**rec, "was": None, "now": None})


def _by(rec: dict) -> str:
    """Кто начал: «(SSH, user: root)»."""
    by = rec.get("by") or {}
    words = _channel(by)
    # канал не из таблицы — как записан: заголовок не теряет, кто начал
    channel, user = words[0] if words else str(by.get("channel") or ""), str(by.get("user") or "")
    inside = ", ".join(x for x in (_e(channel), f"user: {_e(user)}" if user else "") if x)
    return f" ({inside})" if inside else ""


def _lines(addrs) -> str:
    return "\n".join(f"<code>{_e(str(a))}</code>" for a in addrs)


def _changes(rec: dict) -> str:
    """Что меняется: добавленные и удалённые адреса; фильтр включается впервые —
    список, которым доступ ограничивается."""
    new = list(rec.get("allow") or [])
    was = rec.get("was")
    if was is None:                                   # фильтра не было: вход был открыт со всех адресов
        return "Доступ ограничен адресами:\n" + _lines(new) if new else "Доступ открыт со всех адресов"
    added = [a for a in new if a not in was]
    removed = [a for a in was if a not in new]
    parts = []
    if added:
        parts.append("Добавлены адреса:\n" + _lines(added))
    if removed:
        parts.append("Удалены адреса:\n" + _lines(removed))
    return "\n\n".join(parts) or "Список адресов прежний"


def _returned(rec: dict) -> str:
    """К чему вернулись: прежний список или доступ со всех адресов."""
    was = rec["now"] if "now" in rec else rec.get("was")     # `now` — факт на конец пробы
    if not was:
        return "Возвращён доступ со всех адресов"
    return "Возвращён список адресов:\n" + _lines(was)


def _cancelled(rec: dict) -> str:
    """Откуда пришла отмена: «отмена из бота». Кто отменил, в записи не назван
    (итог записан прежним выпуском) или канал не из таблицы — просто «отмена»."""
    words = _channel(rec.get("ended_by"))
    return f"отмена из {words[1]}" if words else "отмена"


def trial_started(rec: dict) -> str:
    """Сообщение о начале проверки входа: под ним — «Подтвердить», «Откатить сейчас» и «Скрыть»."""
    return (f"<b>Внесены изменения в {_WHAT}{_by(rec)}</b>\n"
            f"Проверь вход новым подключением и подтверди изменения, или они будут отменены через "
            f"{span(rec.get('seconds') or 0)}.\n\n"
            f"{_changes(rec)}")


def trial_outcome(outcome: str, rec: dict) -> str:
    """Итог проверки входа (под ним — «Скрыть»)."""
    if outcome == fwtrial.CONFIRMED:
        return f"<b>Изменён {_WHAT}{_by(rec)}</b>\n\n{_changes(rec)}"
    if outcome == fwtrial.ROLLED:
        return f"Изменения в {_WHAT_IN}, <b>не применены</b> — {_cancelled(rec)}\n\n{_returned(rec)}"
    if outcome == fwtrial.EXPIRED:
        return (f"Изменения в {_WHAT_IN}, <b>не применены</b> — не получено подтверждение\n\n"
                f"{_returned(rec)}")
    if outcome == fwtrial.CUT:
        return (f"Изменения в {_WHAT_IN}, <b>не применены</b> — прервано другим действием, попробуй снова\n\n"
                f"{_returned(rec)}")
    return "Проверки входа нет — она уже завершена"


def confirm_toast(outcome: str) -> str:
    """Всплывашка на нажатие «Подтвердить»."""
    if outcome == fwtrial.CONFIRMED:
        return "Изменения подтверждены"
    if outcome in (fwtrial.EXPIRED, fwtrial.CUT):
        return "Изменения не применены"
    return "Проверка входа уже завершена"


def rollback_toast(outcome: str) -> str:
    """Всплывашка на нажатие «Откатить сейчас»."""
    if outcome == fwtrial.ROLLED:
        return "Изменения отменены"
    return "Проверка входа уже завершена"


# Отказы службы хоста — словами: до человека (чат, терминал) имена её кодов не доходят.
_WHY = {
    ("unavailable", None): "служба хоста не отвечает",
    ("busy", None): "служба хоста занята",
    ("invalid", "no_accepted"): "принятой таблицы ещё нет — её ставит бот при запуске",
    ("invalid", "range"): f"срок проверки — от {TRY_MIN} до {TRY_MAX} секунд",
    ("invalid", "shape"): "значение настроек файервола не по форме (подробности — в журнале awg-core)",
    ("invalid", "unknown"): "такого набора в таблице нет",
}
ARGUMENT = "argument"            # причина: аргумент не по договору — до службы хоста не дошёл


def core_refusal(what: str, name: str, why: str = "", detail: str = "") -> str:
    """Отказ службы хоста словами: что не вышло и почему. `name` — вид отказа,
    `why` — причина, если названа, `detail` — её слова (команда и хвост вывода).
    Аргумент не по договору (`why` = `argument`) — «что: текст» без слов службы:
    до неё вызов не дошёл. Единственное место, где отказ файервола становится
    фразой: чат и терминал говорят одно и то же."""
    if why == ARGUMENT:
        return f"{what}: {detail}"
    said = _WHY.get((name, why or None)) or _WHY.get((name, None))
    if said:
        text = f"{what}: {said}"
    else:
        text = f"{what}: служба хоста отказала ({name}{', ' + why if why else ''})"
    if detail:
        text += f" — {detail}"
    return text
