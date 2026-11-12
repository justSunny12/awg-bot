"""pair.py — часть пакета reserve (см. __init__): уведомления пары серверов —
связь с резервом (Т-РУ8), совместимость направлений (Т-РУ9), смена админа
второго сервера, удаление пары второй стороной."""
from __future__ import annotations

from datetime import tzinfo

from .fmt import _e, _n, _when


def peer_down(peer: str, since: str = "", *, tz: tzinfo) -> str:
    """Т-РУ8: линк пары молчит."""
    at = _when(since, tz=tz)
    return f"🔴 Нет связи с резервом {_n(peer)}" + (f" с {at}" if at else "") + " — пока её нет, пользователи к нему не переедут"


def peer_up(peer: str) -> str:
    return f"🟢 Связь с резервом {_n(peer)} восстановлена"


def zone_tools_failed(reason: str) -> str:
    """Пакеты гостевой зоны (dnsmasq, conntrack) не поставились сами."""
    return (f"⚠️ Для гостевой зоны резерва не поставились пакеты: {_e(reason)} — поставь руками "
            "<code>apt-get install dnsmasq conntrack</code>, иначе пользователей второго сервера не принять")


def pair_unconfirmed(peer: str) -> str:
    """Сопряжение разошлось: пара записана, а сессии на новых ключах не было."""
    return (f"⚠️ Сопряжение с {_n(peer)} не подтвердилось: линк на новых ключах не заработал за 10 минут — "
            "пара снята с этой стороны. Пригласи заново")


def peer_unpaired(peer: str) -> str:
    return f"ℹ️ {_n(peer)} удалил пару: резерва больше нет, его данные с этого сервера сняты"


def direction_off(peer: str, why: str) -> str:
    """Т-РУ9: направление выключилось (версия, возможности)."""
    return f"⚠️ Резерв {_n(peer)}: {_e(why)}"


def direction_on(peer: str) -> str:
    return f"🟢 Резерв {_n(peer)} снова совместим"


def peer_admin_changed(peer: str) -> str:
    return f"ℹ️ У {_n(peer)} сменился администратор — его прежний аккаунт потерял доступ к экрану резерва в этом боте"
