"""backups.py — «💾 Бэкапы» сервера AWG над клиентом агента: чтения раздела и ключевая фраза.

Раздел есть только у сервера, а модуль копий на проводе — у сборки с возможностью «backups». Раздел
спрашивает здесь клиента агента текущего события (`agent_of_event`); вне события (обработчик позван
напрямую) — прежний путь.

Обходы агента. Раздел — одна пачка: состояние копий (фраза, шлюзы, строки слотов) и настройки, которые
рисуют текст и клавиатуру (автобэкапы, канал, день и час). Канал — значение из файла настроек, как
его показывал раздел, а не канал доставки модуля (тот без ящика — чат). Строки слотов — прежней формы
(слот, имя, подпись, состояние, «был на связи», «настройки в копии на»): моменты договора — те же
ISO-строки, что лежали в базе, а момента нет — пусто (дата показывается «?», как у битой отметки).

Вопрос о канале «на e-mail» — тоже одна пачка: подключён ли ящик и задана ли фраза.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

from awgbot.agent.backups.model import PHRASE_MIN, BackupsState
from awgbot.bot.screens import bridge
from awgbot.bot.sections import conf

MODULE: Final = "backups"                      # атрибут клиента агента: модуль копий сборки сервера
ENABLED: Final = "app.scheduler.backup_enabled"
CHANNEL: Final = "app.scheduler.backup_channel"
DAY: Final = "app.scheduler.backup_day"
HOUR: Final = "app.scheduler.backup_hour"
KEYS: Final = (ENABLED, CHANNEL, DAY, HOUR)
PASSPHRASE: Final = "passphrase"               # режим шифрования экрана «🔐 Шифрование»: фраза задана

__all__ = ["CHANNEL", "KEYS", "MODULE", "PHRASE_MIN", "Section", "agent_of_event", "channel_gate",
           "encryption_mode", "phrase_set", "rows_of", "section"]


def agent_of_event() -> Any | None:
    """Клиент агента текущего события, если у сборки есть модуль копий; иначе — `None`."""
    agent = bridge.get("agent")
    if agent is None or MODULE not in getattr(agent, "modules", ()):
        return None
    return agent


def rows_of(state: BackupsState) -> list[tuple[int, str, str, str, str, str]]:
    """Строки слотов прежней формы (см. шапку)."""
    return [(r.slot, r.name, r.label, r.state, r.seen or "", r.keep_at or "") for r in state.slots]


@dataclass(frozen=True)
class Section:
    """Что рисует раздел: фраза задана, канал из настроек, есть ли шлюзы, строки слотов прежней
    формы и настройки текста и клавиатуры."""
    encryption: bool
    channel: str
    has_slots: bool
    rows: list[tuple[int, str, str, str, str, str]]
    held: conf.Conf


async def section(agent: Any) -> Section:
    """Раздел одной пачкой (см. шапку)."""
    state, values = await agent.batch(agent.backups.state.call(), agent.settings.get.call(list(KEYS)))
    held = conf.Conf({v.key: conf.decode(v) for v in values})
    return Section(encryption=state.encryption, channel=str(held.get(CHANNEL, "telegram") or ""),
                   has_slots=state.has_slots, rows=rows_of(state), held=held)


async def encryption_mode(agent: Any) -> str:
    """Режим экрана «🔐 Шифрование»: «passphrase» — фраза задана, иначе пусто."""
    state: BackupsState = await agent.backups.state()
    return PASSPHRASE if state.encryption else ""


async def channel_gate(agent: Any) -> tuple[bool, bool]:
    """(ящик подключён, фраза задана) — вопрос о канале «на e-mail», одной пачкой: ящик — у модуля
    почты (подключён — тот, что `box` отдаёт целиком), фраза — у модуля копий."""
    box, state = await agent.batch(agent.mail.box.call(), agent.backups.state.call())
    return box is not None, bool(state.encryption)


async def phrase_set(agent: Any, phrase: str) -> None:
    """Задать ключевую фразу от нажавшего под ключом события (длину бот сверил заранее: `PHRASE_MIN`)."""
    await agent.backups.phrase_set(phrase)
