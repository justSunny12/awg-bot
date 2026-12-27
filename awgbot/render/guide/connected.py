"""connected.py — «📶 Подключаемся»: последний шаг под выданным содержимым. В гайде из-под кода шага «Настраиваем
устройство» не было — что сделать с кодом выше, говорит первый пункт."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Final

_TITLE: Final = "📶 <b>Подключаемся</b>"
_STEPS: Final = ("Нажми большую кнопку подключения в приложении.", "Проверь: открой любой заблокированный сайт.")
_READY: Final = "Работает — значит всё готово! 🎉"
# что сделать с кодом, который уже выдан выше (`bot.issue.KINDS`)
USE: Final[Mapping[str, str]] = {
    "link": "Скопируй ссылку выше и вставь её в AmneziaVPN.",
    "qr": "В AmneziaVPN нажми «＋» → «Создать из QR-кода» и наведи камеру на код выше.",
    "file": "Открой файл выше в AmneziaVPN.",
}


def _text(*steps: str) -> str:
    return "\n\n".join((_TITLE, "\n".join(f"{n}. {s}" for n, s in enumerate(steps, 1)), _READY))


TEXT: Final = _text(*_STEPS)
TOGGLE: Final = "🎛 VPN в шторку"

def given(kind: str) -> str:
    return _text(USE[kind], *_STEPS)


__all__ = ["TEXT", "TOGGLE", "USE", "given"]
