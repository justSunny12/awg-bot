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
from awgbot.render import firewall as _render

CONFIRM_BUTTON = "✅ Подтвердить"
ROLLBACK_BUTTON = "↩️ Откатить сейчас"
HIDE_BUTTON = "Скрыть"
CONFIRM_COMMAND = "awg-bot firewall confirm"
# Слова проверки входа — render/firewall (общие с шаблонами событий); здесь —
# прежние имена над записью пробы.
CHANNELS = _render.CHANNELS
span = _render.span


def _channel(by: dict | None) -> tuple[str, str] | None:
    """Слова канала из `by` записи. Ключ ищется без учёта регистра: в записях
    прежних выпусков канал терминала написан как «SSH». Канала нет в таблице — None."""
    return _render.channel_words((by or {}).get("channel"))


def off_outcome(rec: dict) -> str:
    """Итог проверки входа, которую сняло выключение фильтра: вход после него
    открыт со всех адресов, каким бы ни был прежний список."""
    return trial_outcome(fwtrial.ROLLED, {**rec, "was": None, "now": None})


def _by(rec: dict) -> str:
    """Кто начал: «(SSH, user: root)»."""
    by = rec.get("by") or {}
    return _render.by_words(by.get("channel"), by.get("user"))


def _changes(rec: dict) -> str:
    """Что меняется: добавленные и удалённые адреса; фильтр включается впервые —
    список, которым доступ ограничивается."""
    return _render.changes(list(rec.get("allow") or []), rec.get("was"))


def _returned(rec: dict) -> str:
    """К чему вернулись: прежний список или доступ со всех адресов."""
    return _render.returned(rec["now"] if "now" in rec else rec.get("was"))     # `now` — факт на конец пробы


def _cancelled(rec: dict) -> str:
    """Откуда пришла отмена: «отмена из бота»."""
    return _render.cancelled((rec.get("ended_by") or {}).get("channel"))


def trial_started(rec: dict) -> str:
    """Сообщение о начале проверки входа: под ним — «Подтвердить», «Откатить сейчас» и «Скрыть»."""
    return _render.trial_started(_by(rec), rec.get("seconds") or 0, _changes(rec))


def trial_outcome(outcome: str, rec: dict) -> str:
    """Итог проверки входа (под ним — «Скрыть»)."""
    if outcome == fwtrial.CONFIRMED:
        return _render.trial_confirmed(_by(rec), _changes(rec))
    if outcome == fwtrial.ROLLED:
        return _render.trial_rolled(_cancelled(rec), _returned(rec))
    if outcome == fwtrial.EXPIRED:
        return _render.trial_expired(_returned(rec))
    if outcome == fwtrial.CUT:
        return _render.trial_cut(_returned(rec))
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
