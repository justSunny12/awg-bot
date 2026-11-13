"""migration.py — слова отказов модуля переезда профилей: включение, отмена, завершение.

Те же, что говорил прежний слой, когда отказ тела проходил через его обёртку: гостевой экземпляр,
пользователи у второго сервера пары (или его — здесь), рычаг занят другим процессом переезда,
второго интерфейса нет, резолвер нового интерфейса не запустился. Экран переезда подставляет их в
свою запись «⚠️ Переезд не начат» / «⚠️ Действие отклонено» / «⚠️ Не удалось отменить переезд».

Два отказа прежний слой не знал — договор добавил их проверкой до тела: отмену переезда, затеянного
сменой ядра, и завершение, когда переезд уже не идёт. Для них — прежние слова того же условия:
почему переезд сейчас не трогать по кнопке и «экран устарел».
"""
from __future__ import annotations

from typing import Callable, Final, Mapping, Union

GUEST: Final = "На резерве это недоступно — вернётся вместе с пользователями"
AWAY: Final = ("Пользователи и бот сейчас на резерве «{name}» — действия над этим сервером отложены до возврата, "
               "иначе изменения разойдутся с тем, что происходит на резерве")
HOSTING: Final = "Сейчас здесь пользователи и бот «{name}» — сначала их возврат к нему"
NOT_PREPARED: Final = "Переезд не настроен: не заполнены ключи в app.yaml"
NOT_RUNNING: Final = "Переезд сейчас не идёт — экран устарел"


def _away(data: Mapping[str, object]) -> str:
    return AWAY.format(name=data.get("peer") or "")


def _hosting(data: Mapping[str, object]) -> str:
    return HOSTING.format(name=data.get("peer") or "")


def _busy(data: Mapping[str, object]) -> str:
    return f"процесс переезда уже {data.get('doing') or 'меняется'} — дождись окончания операции"


def _generation(data: Mapping[str, object]) -> str:
    return f"идёт переезд на поколение {data.get('generation')}: он начат сменой ядра и обязан завершиться первым"


def _resolver(data: Mapping[str, object]) -> str:
    return f"резолвер пользователей на новом интерфейсе не запущен: {data.get('detail') or ''}"


Entry = Union[str, Callable[[Mapping[str, object]], str]]

# отказы, общие для трёх действий рычага
_LEVER: Final[Mapping[str, Entry]] = {"guest": GUEST, "reserve_away": _away, "reserve_hosting": _hosting,
                                      "busy": _busy}

WORDS: Final[Mapping[tuple[str, str], Entry]] = {
    **{("migration.start", why): entry for why, entry in _LEVER.items()},
    ("migration.start", "not_prepared"): NOT_PREPARED,
    ("migration.start", "resolver"): _resolver,
    **{("migration.cancel", why): entry for why, entry in _LEVER.items()},
    ("migration.cancel", "blocked"): _generation,
    **{("migration.finish", why): entry for why, entry in _LEVER.items()},
    ("migration.finish", "not_running"): NOT_RUNNING,
}

__all__ = ["AWAY", "GUEST", "HOSTING", "NOT_PREPARED", "NOT_RUNNING", "WORDS"]
