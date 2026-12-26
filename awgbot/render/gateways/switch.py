"""switch.py — слова вопроса «▶️ Переключить трафик на …?» и его исходов.

Шлюз отвечает или ещё не мерился — вопрос спокойный и говорит, что будет с трафиком и кто останется в резерве (несущего
трафик нет — о резерве ни слова). Шлюз молчит — вопрос предупреждает и называет, сколько он молчит: переключиться на него
— значит оставить российские сервисы без пути, пока он не оживёт.
"""
from __future__ import annotations

import html
from typing import Final

from awgbot.render.gateways.terms import silent
from awgbot.render.textfmt import rich

SWITCH: Final = "▶️ Переключить"
ALREADY: Final = "Трафик уже идёт через этот шлюз"
SWITCHING: Final = "Сейчас идёт автоматическое переключение — повтори через минуту"


def _e(s: str) -> str:
    return html.escape(s, quote=False)


def ask(name: str, carrier: str | None, down: bool, bad_for: int) -> tuple[str, ...]:
    """Вопрос; `name`, `carrier` — простой текст (`carrier` — несущий трафик сейчас, `None` — никто); `down` — шлюз
    не отвечает `bad_for` секунд."""
    shown = _e(name)
    if down:
        return (rich.para(f"⚠️ <b>{shown} {silent(bad_for)} — точно переключить?</b>"),
                rich.para("Российские сервисы у всех перестанут работать, пока он не оживёт"))
    rest = "" if carrier is None else f" {_e(carrier)} останется в резерве; обратно бот сам не переключит"
    return (rich.para(f"▶️ <b>Переключить трафик на {shown}?</b>"),
            rich.para(f"Российские сервисы у всех станут открываться с адреса сети {shown}, приложения могут попросить "
                      f"войти заново.{rest}"))


def switched(name: str) -> str:
    """Всплывашка удачи: простой текст."""
    return f"Трафик идёт через {name}"


__all__ = ["ALREADY", "SWITCH", "SWITCHING", "ask", "switched"]
