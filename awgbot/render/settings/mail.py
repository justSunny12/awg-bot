"""mail.py — слова «✉️ E-mail»: ящик и его вход, выход из паузы письмом, слои выбора и вопрос «отключить почту?».

Причина неудачного входа — ответ почтового сервера как есть; сервер промолчал — слова по коду причины, те же, что у
замечания при запуске (`remarks.mail_failed`).
"""
from __future__ import annotations

from typing import Final

from awgbot.proto.types import Moment
from awgbot.render.clock import Clock
from awgbot.render.remarks import mail_failed
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.atoms import toast_cap
from awgbot.render.textfmt.base import _e
from awgbot.render.textfmt.rich import NEST
from awgbot.render.units import plural_ru

NONE: Final = "Ящик не подключён"
BOX: Final = "✉️ Ящик"
LOGIN: Final = f"{NEST}вход"
IMAP: Final = f"{NEST}IMAP"
SMTP: Final = f"{NEST}SMTP"
RESUME: Final = "🆘 Выход из паузы"
RESUME_SAID: Final = "Выход из паузы письмом"
ADDRESS: Final = f"{NEST}адрес для кода"
POLL: Final = f"{NEST}опрос ящика"
CODE: Final = f"{NEST}длина кода"
CHECK: Final = "проверить"
TEST: Final = "📨 Тест-письмо"
FORGET: Final = "🗑 Отключить"
SELF: Final = "↩️ Сам ящик"

OK: Final = "🟢 проверен"
NEW: Final = "🟡 ещё не проверялся"
CHECKED: Final = "Вход по IMAP и SMTP прошёл"
SENT: Final = "Письмо ушло — проверь входящие"
FORGOTTEN: Final = "✅ Почта отключена"
SELF_ALREADY: Final = "Код и так приходит на сам ящик"
SELF_DONE: Final = "Адрес для кода — сам ящик"

ADDRESS_ASK: Final = "Адрес для кода"
ADDRESS_HINT: Final = "Пришли адрес почты. Обычно это сам ящик или его второй адрес: письма с кодом бот читает из ящика"
ADDRESS_LONG: Final = "Адрес"             # переспрос о длине: чем названо введённое
# переспрос — простым текстом: слой отказа экранирует свои слова
NOT_MAIL: Final = "Не похоже на адрес почты — нужен вида box@example.com"

NOTE: Final = ("С ящика уходят резервные копии и письма об авариях, когда Telegram недоступен. Портов на сервере бот не "
               "открывает — сам ходит на почтовый сервер.\n"
               "Выход из паузы письмом: пользователь, оставшийся без Telegram, присылает на адрес для кода письмо с кодом — "
               "и доступ возвращается")


def entered(clock: Clock, state: str, at: Moment | None, said: str) -> str:
    """Строка «вход»: итог последней проверки (`ok`, `fail`, иначе не проверялся); удалась, а момента нет — без
    давности."""
    if state == "ok":
        return f"{OK} {clock.tg_r(at)}" if at is not None else OK
    if state == "fail":
        return f"🔴 {_e(mail_failed(said))}"
    return NEW


def server(host: str, port: int) -> str:
    return f"<code>{_e(host)}:{int(port)}</code>"


def every(seconds: int) -> str:
    """Частота опроса: минутами, а записанное руками не кратно минуте — секундами, чтобы не округлять."""
    return f"раз в {seconds // 60} мин" if seconds % 60 == 0 else f"раз в {seconds} с"


def minutes(seconds: int) -> str:
    """Подпись кнопки выбора опроса."""
    return f"{seconds // 60} мин"


def symbols(n: int) -> str:
    return f"{n} {plural_ru(n, 'символ', 'символа', 'символов')}"


def _number(word: str) -> int | None:
    try:
        return int(word)
    except ValueError:
        return None


def poll_said(was: str, now: str) -> str:
    """Всплывашка выбора опроса — по прежнему и новому слову ключа (секунды)."""
    before, after = _number(was), _number(now)
    return (f"Опрос ящика: {every(before) if before is not None else was} → "
            f"{every(after) if after is not None else now}")


def code_said(was: str, now: str) -> str:
    return f"Длина кода: {was} → {now}"


def poll_ask(seconds: int) -> tuple[str, ...]:
    return (rich.para(f"⏱ <b>Опрос ящика</b> · сейчас {every(seconds)}"),)


def code_ask(n: int) -> tuple[str, ...]:
    return (rich.para(f"🔢 <b>Длина кода</b> · сейчас {symbols(n)}"),)


def check_failed(said: str, why: str) -> str:
    """Всплывашка неудачной проверки — простой текст: ответ сервера в ней не экранируется."""
    return toast_cap(f"⚠️ Вход не прошёл: {mail_failed(said, why)}")


def test_failed(said: str, why: str) -> str:
    """Отказ тест-письма — простым текстом: знак и экранирование ставит показ отказа."""
    return f"Тест-письмо не ушло: {mail_failed(said, why)}"


def forget_ask() -> tuple[str, ...]:
    return (rich.para("🗑 <b>Отключить почту?</b>"),
            rich.para("Логин, пароль и серверы будут стёрты. Выход из паузы письмом перестанет работать, аварии и копии на "
                      "e-mail уходить не будут"))


__all__ = ["ADDRESS", "ADDRESS_ASK", "ADDRESS_HINT", "ADDRESS_LONG", "BOX", "CHECK", "CHECKED", "CODE", "FORGET",
           "FORGOTTEN", "IMAP", "LOGIN", "NEW", "NONE", "NOTE", "NOT_MAIL", "OK", "POLL", "RESUME", "RESUME_SAID", "SELF",
           "SELF_ALREADY", "SELF_DONE", "SENT", "SMTP", "TEST", "check_failed", "code_ask", "code_said", "entered", "every",
           "forget_ask", "minutes", "poll_ask", "poll_said", "server", "symbols", "test_failed"]
