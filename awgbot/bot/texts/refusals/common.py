"""common.py — слова общих отказов агента и заглушки «агент не отвечает».

Общий код — тот, что значит одно и то же у любой операции:
  • `unavailable` с `via: core` — агент не достучался до службы хоста: действие на
    хосте не применено, повтор через минуту имеет смысл;
  • `denied` по владению, роли или поставщику (`owner`, `role`, `via`) — те же слова,
    что бот говорил, когда сам находил кнопку не своей: «кнопка устарела»;
  • `denied` с `why: fenced` — сервер лишён кворума, действие вне раздела «🛟 Резерв»
    агент не исполняет: те же слова, что у загородки бота. Перечня действий здесь нет —
    какие закрыты, решает агент;
  • `failed` с `why: guest` — операция закрыта гостевому экземпляру (хост, на котором
    он работает, — второго сервера): слова загородки гостевого экземпляра. Область, у
    которой на эту причину свои слова, говорит их (слова операции ищутся первыми).
Прочие коды (`busy`, `timeout`, `failed{why}` без слов области, `invalid`, …) общих
слов не имеют: их называет область операции, иначе человек слышит «внутренняя
ошибка», как прежде.

Заглушки — когда агент не ответил вовсе (`AgentDown`): пользователю — одна строка
без кнопок, администратору — что случилось, куда смотреть и «🔄 Повторить».
"""
from __future__ import annotations

from typing import Final, Mapping

from awgbot.agent.access.model import FENCED, OWNER, ROLE, VIA
from awgbot.bot.texts.refusals.migration import GUEST as GUEST_WORDS
from awgbot.bot.texts.reserve.quorum import ADMIN_FENCED
from awgbot.render.textfmt.atoms import Toast

AGENT_DOWN_USER: Final = "Бот временно недоступен, VPN работает нормально"
AGENT_DOWN_ADMIN: Final = ("⚠️ Бот не получает данные: служба <code>awg-agent</code> не отвечает. "
                           "VPN работает нормально\n"
                           "Проверь: <code>systemctl status awg-agent</code>")
CORE_DOWN: Final = "⚠️ Не применено: служба хоста не отвечает. Повтори через минуту"

# причины `denied`, которые бот прежде проверял сам и отвечал «кнопка устарела»
_STALE: Final = frozenset({OWNER, ROLE, VIA})
# причина `failed` у любой операции, закрытой гостевому экземпляру (слова — те же, что у рычага
# переезда на резерве и у всплывашки загородки гостя)
GUEST: Final = "guest"


def general(name: str, data: Mapping[str, object]) -> str | None:
    """Слова общего кода `name` с данными `data` (простой текст) или `None` — общих слов нет."""
    if name == "unavailable" and data.get("via") == "core":
        return CORE_DOWN
    if name == "denied" and data.get("why") in _STALE:
        return Toast.stale
    if name == "denied" and data.get("why") == FENCED:
        return ADMIN_FENCED
    if name == "failed" and data.get("why") == GUEST:
        return GUEST_WORDS
    return None


__all__ = ["AGENT_DOWN_ADMIN", "AGENT_DOWN_USER", "CORE_DOWN", "GUEST", "GUEST_WORDS", "general"]
