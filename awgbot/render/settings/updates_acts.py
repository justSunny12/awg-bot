"""updates_acts.py — слова действий обновления парка: начать ход, повторить, повторить шлюз, не уведомлять.

Отказ начала и повтора хода говорится строкой в сообщении хода: ответ на нажатие к тому времени уже потрачен. Отказ
повтора одного шлюза — окном. Исход неизвестен — этих слов нет: ни «не вышло», ни «запущено».
"""
from __future__ import annotations

from typing import Final

from awgbot.render.settings import terms

STARTING: Final = "⏳ Запускаю обновление…"
RUNNING: Final = "Обновление уже идёт"
LINKS: Final = "Идёт смена ключей линка или подключение шлюза — применить обновление можно после завершения"
INSTALLING: Final = "Идёт установка или откат выпуска — применить обновление можно после завершения"
NOTHING: Final = "Текущая версия актуальна"
CHANGED: Final = f"Цель обновления изменилась — открой «{terms.UPDATES}» заново"
LINE: Final = f"Выпуск другой линии — на него не обновить, открой «{terms.UPDATES}» заново"
OLDER: Final = "Выпуск старше установленного — обновление идёт только вперёд"
NOT_READY: Final = f"Не все шлюзы готовы к обновлению — открой «{terms.UPDATES}», там сказано, какие и почему"
CHECK: Final = "Не удалось проверить релизы на GitHub — попробуй позже"
AGAIN: Final = "Шлюзы попробую вернуть ещё раз"           # хода нет — повторяется возврат шлюзов вслед за сервером
MUTED: Final = "Уведомления об обновлениях выключены"
GW_AGAIN: Final = "Шлюз попробую вернуть ещё раз"
# повтор одного шлюза: ни отказа, ни команды у шлюза — обновлён, вернулся или его сняли
GW_NOTHING: Final = "Повторять нечего: шлюз уже обновлён, вернулся или снят"

# отказ начала или повтора хода: (класс отказа, `data.why`) → слова
_FLEET: Final = {
    ("busy", "running"): RUNNING, ("busy", "links"): LINKS, ("busy", "installing"): INSTALLING,
    ("failed", "nothing"): NOTHING, ("failed", "changed"): CHANGED, ("failed", "line"): LINE, ("failed", "older"): OLDER,
    ("failed", "not_ready"): NOT_READY,
    ("unavailable", "check"): CHECK,
}
_GATEWAY: Final = {("busy", "running"): RUNNING, ("busy", "installing"): INSTALLING, ("failed", "nothing"): GW_NOTHING}


def refused(name: str, why: object) -> str | None:
    """Отказ начала или повтора хода словами; своих слов нет — `None`."""
    return _FLEET.get((name, str(why)))


def gateway_refused(name: str, why: object) -> str | None:
    """Отказ повтора одного шлюза словами; своих слов нет — `None`."""
    return _GATEWAY.get((name, str(why)))


__all__ = ["AGAIN", "CHANGED", "CHECK", "GW_AGAIN", "GW_NOTHING", "INSTALLING", "LINE", "LINKS", "MUTED", "NOTHING", "NOT_READY",
           "OLDER", "RUNNING", "STARTING", "gateway_refused", "refused"]
