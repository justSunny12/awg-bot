"""restore.py — слова восстановления из присланной копии в чате: вопрос с планом слоем над «💾 Бэкапы», отказ на файл,
ход запуска и всплывашки кнопки «♻️ Восстановить».

План, причины отказа осмотра и запуска — `render/restore.py`: один текст с терминалом; здесь из него собирается слой
(первая строка плана — заголовком, длинный перечень шлюзов — раскрываемой цитатой) и строка «Файл не принят»."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any, Final

from awgbot.proto.types import Moment
from awgbot.render import restore as plan_words
from awgbot.render.clock import Clock
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.base import _e

RESTORE: Final = "♻️ Восстановить"
LAUNCHING: Final = "♻️ Восстанавливаю из резервной копии — бот перезапустится и через несколько секунд пришлёт отчёт"
RUNNING: Final = "♻️ Уже восстанавливаю — бот перезапустится и пришлёт отчёт"
OLD_BUTTON: Final = "Эта кнопка — от прежнего файла: восстанавливай из последнего вопроса"
GONE: Final = "Файл уже не у меня — пришли его заново"
NOT_STARTED: Final = "Восстановление не запущено: идёт обновление или откат. Пришли файл ещё раз через несколько минут"
NOT_TAKEN: Final = "Файл не принят"
# скачивание из Telegram сорвалось (сеть, срок, отказ Bot API): осмотра не было, файл в чате тот же
NOT_FETCHED: Final = "не скачался из Telegram — пришли его ещё раз"
# строк перечня шлюзов, которые видны сразу; длиннее — весь перечень раскрываемой цитатой под первой строкой
SLOTS_SHOWN: Final = 3


def not_taken(why: str) -> str:
    """«Файл не принят: …» простым текстом — знак отказа и экранирование ставит отправка отказа сообщением; причина —
    из общего текста с терминалом, данные отказа в ней уже подставлены."""
    return f"{NOT_TAKEN}: {why}"


def when(created_at: str, clock: Clock) -> str:
    """Момент копии датой богатого экрана: пояса в его тексте нет — дату рисует Telegram в поясе смотрящего, а тому,
    чей пояс бот знает, она написана в поясе показа без метки. Метка копии чужая и формы не обещает — не разобрать,
    показан как записан."""
    try:
        return clock.tg_dt(Moment(created_at))
    except (TypeError, ValueError):
        return _e(created_at)


def _block(text: str, first: bool) -> str:
    lines = text.split("\n")
    if first:
        return rich.para(f"<b>{lines[0]}</b>", *lines[1:])
    if len(lines) > SLOTS_SHOWN + 1:
        return rich.para(lines[0]) + rich.quote(*lines[1:], more=True)
    return rich.para(*lines)


def ask(plan: Any, shown: str, gateway: Callable[[Any, str], str], answers: str) -> tuple[str, ...]:
    """Слой вопроса: план тем же текстом, что у терминала, — `shown` момент копии готовыми словами, `gateway` —
    шлюз дверью на карточку; `answers` — ряд «♻️ Восстановить» и «Отмена»."""
    paras = plan_words.plan_lines(plan, shown, quote=_e, gateway=gateway)
    return (*(_block(p, n == 0) for n, p in enumerate(paras)), answers)


__all__ = ["GONE", "LAUNCHING", "NOT_FETCHED", "NOT_STARTED", "NOT_TAKEN", "OLD_BUTTON", "RESTORE", "RUNNING",
           "SLOTS_SHOWN", "ask", "not_taken", "when"]
