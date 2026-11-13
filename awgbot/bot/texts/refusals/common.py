"""common.py — слова общих отказов агента и заглушки «агент не отвечает».

Общий код — тот, что значит одно и то же у любой операции:
  • `unavailable` с `via: core` — агент не достучался до службы хоста: действие на
    хосте не применено, повтор через минуту имеет смысл;
  • `denied` по владению, роли или поставщику (`owner`, `role`, `via`) — те же слова,
    что бот говорил, когда сам находил кнопку не своей: «кнопка устарела».
Прочие коды (`busy`, `timeout`, `failed{why}` без слов области, `invalid`, …) общих
слов не имеют: их называет область операции, иначе человек слышит «внутренняя
ошибка», как прежде.

Заглушки — когда агент не ответил вовсе (`AgentDown`): пользователю — одна строка
без кнопок, администратору — что случилось, куда смотреть и «🔄 Повторить».
"""
from __future__ import annotations

from typing import Final, Mapping

from awgbot.agent.access.model import OWNER, ROLE, VIA
from awgbot.render.textfmt.atoms import Toast

AGENT_DOWN_USER: Final = "Бот временно недоступен, VPN работает нормально"
AGENT_DOWN_ADMIN: Final = ("⚠️ Бот не получает данные: служба <code>awg-agent</code> не отвечает. "
                           "VPN работает нормально\n"
                           "Проверь: <code>systemctl status awg-agent</code>")
CORE_DOWN: Final = "⚠️ Не применено: служба хоста не отвечает. Повтори через минуту"

# причины `denied`, которые бот прежде проверял сам и отвечал «кнопка устарела»
_STALE: Final = frozenset({OWNER, ROLE, VIA})


def general(name: str, data: Mapping[str, object]) -> str | None:
    """Слова общего кода `name` с данными `data` (простой текст) или `None` — общих слов нет."""
    if name == "unavailable" and data.get("via") == "core":
        return CORE_DOWN
    if name == "denied" and data.get("why") in _STALE:
        return Toast.stale
    return None


__all__ = ["AGENT_DOWN_ADMIN", "AGENT_DOWN_USER", "CORE_DOWN", "general"]
