"""mailsetup.py — слова мастера почтового ящика: черновик ответов, вопросы адреса, серверов, портов и пароля, переспросы,
подсказка к паролю по коду провайдера и исход, когда ящик подключён, а второе, ради чего начинали, — нет.

Переспросы и причины — простым текстом: слой отказа экранирует свои слова, и ответ почтового сервера в них идёт как есть.
Подсказки к паролю — слова бота по коду провайдера (у агента слов нет); сверены по официальным страницам провайдеров
09.09.2026, проверяются живой проверкой входа, а не датой.
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from awgbot.render.remarks import mail_failed
from awgbot.render.settings import terms
from awgbot.render.settings.mailbox import server
from awgbot.render.textfmt import rich
from awgbot.render.textfmt.fit import Step

DRAFT: Final = "✉️ Почтовый ящик"
ADDRESS: Final = "✉️ Адрес"
IMAP: Final = "IMAP"
SMTP: Final = "SMTP"
PASSWORD: Final = "Пароль"               # переспрос о длине: чем названо введённое

NOT_SERVER_IMAP: Final = "Нужны сервер и порт от 1 до 65535, например imap.example.com:993"
NOT_SERVER_SMTP: Final = "Нужны сервер и порт от 1 до 65535, например smtp.example.com:587"
NOT_PORT: Final = "Порт — число от 1 до 65535, попробуй ещё раз"
EMPTY: Final = "Пароль пустой — пришли ещё раз"

# у всех трёх обычный пароль для IMAP не работает; у Яндекса для ящиков организаций IMAP ещё и платный
HINTS: Final = {
    "gmail": "нужен «пароль приложения» (Google Account → Security → 2-Step Verification → App passwords); он доступен "
             "только при включённой двухэтапной проверке и не выдаётся аккаунтам Workspace и Advanced Protection. "
             "Обычный пароль Gmail для IMAP не подходит",
    "icloud": "нужен «пароль для приложения» (account.apple.com → Sign-In and Security → App-Specific Passwords); "
              "показывается один раз",
    "yandex": "нужен «пароль приложения» (id.yandex.ru → Безопасность → Пароли приложений → Почта) и включённый доступ по "
              "IMAP (Почта → Настройки → Почтовые программы). Ящикам организаций на своём домене с 29.06.2026 IMAP доступен "
              "только с тарифом Яндекс 360; личных @yandex.ru это не касается",
}


def draft(steps: Sequence[Step], address: str | None, imap: tuple[str, int] | None, smtp: tuple[str, int] | None,
          to_address: str, to_imap: str, to_smtp: str) -> str:
    """Черновик: путь и только данные ответы, у каждого — слово-кнопка «изменить»."""
    facts = []
    if address is not None:
        facts.append((ADDRESS, f"{terms.code(address)} · {to_address}"))
    if imap is not None:
        facts.append((IMAP, f"{server(*imap)} · {to_imap}"))
    if smtp is not None:
        facts.append((SMTP, f"{server(*smtp)} · {to_smtp}"))
    return rich.path(*steps, Step(terms.step(DRAFT))) + rich.facts(facts)


def ask_address(now: str) -> tuple[str, ...]:
    """`now` — подключённый ящик (пусто — ящика нет): он работает, пока новый не прошёл проверку."""
    lines = ["Пришли адрес, например <code>box@icloud.com</code>: с него бот будет слать и читать почту"]
    if now:
        lines.append(f"Сейчас подключён {terms.code(now)} — он работает, пока новый не пройдёт проверку")
    return rich.para("✉️ <b>Адрес ящика</b>"), rich.para(*lines)


def ask_imap() -> tuple[str, ...]:
    return (rich.para("📥 <b>IMAP</b>, сервер и порт"),
            rich.para("Пришли одной строкой, например <code>imap.example.com:993</code>"))


def ask_imap_port() -> tuple[str, ...]:
    return rich.para("📥 <b>Порт IMAP</b>"), rich.para("Пришли порт (SSL/TLS), обычно 993")


def ask_smtp() -> tuple[str, ...]:
    return (rich.para("📤 <b>SMTP</b>, сервер и порт"),
            rich.para("Пришли одной строкой, например <code>smtp.example.com:587</code>"))


def ask_smtp_port() -> tuple[str, ...]:
    return rich.para("📤 <b>Порт SMTP</b>"), rich.para("Пришли порт (STARTTLS), обычно 587")


def ask_password(provider: str) -> tuple[str, ...]:
    """`provider` — код известного провайдера (пусто — домен незнаком): у него своя подсказка."""
    hint = HINTS.get(provider)
    return (rich.para("🔑 <b>Пароль ящика</b>"), *((rich.para(f"⚠️ {hint}"),) if hint else ()),
            rich.para("Пришли пароль — сообщение с ним удалю сразу. Проверю вход и только тогда подключу ящик"))


def failed(said: str, why: str) -> str:
    """Вход не прошёл: ответ почтового сервера как есть, а без него — слова по коду причины."""
    return f"Вход не прошёл: {mail_failed(said, why)}. Пришли пароль ещё раз или поправь ответы выше"


def alerts_off(reason: str, unsure: bool) -> str:
    """Ящик подключён, а аварии на e-mail не включены; `unsure` — включились ли, неизвестно."""
    if unsure:
        return f"Ящик подключён, а включились ли аварии на e-mail — неизвестно. {reason}"
    return f"Ящик подключён, а аварии на e-mail не включились. {reason}"


def copies_off(reason: str, unsure: bool) -> str:
    """Ящик подключён, а копии на e-mail не переведены; `unsure` — переведены ли, неизвестно."""
    if unsure:
        return f"Ящик подключён, а пойдут ли копии на e-mail — неизвестно. {reason}"
    return f"Ящик подключён, а копии на e-mail не переключились. {reason}"


__all__ = ["ADDRESS", "DRAFT", "EMPTY", "HINTS", "IMAP", "NOT_PORT", "NOT_SERVER_IMAP", "NOT_SERVER_SMTP",
           "PASSWORD", "SMTP", "alerts_off", "ask_address", "ask_imap", "ask_imap_port", "ask_password", "ask_smtp",
           "ask_smtp_port", "copies_off", "draft", "failed"]
