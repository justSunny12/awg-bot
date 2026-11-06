"""base.py — журнал, замки перестроек и переключения слотов, ошибки, запуск команд на хосте, имена наборов, интерфейс активного линка."""

from __future__ import annotations

import logging
import subprocess
import threading
from typing import Optional

from awgbot.common import config
from awgbot.core.route import table as route_table

log = logging.getLogger("awgbot.routing")

# Сериализация перестроек: реконсиляция из планировщика и правка списка из
# хендлера могут прийти одновременно, а пересборка цепочки — read-modify-write.
mutation_lock = threading.RLock()

# Сериализация переключения трафика между слотами: автомат (такт живости) и
# рука (кнопка карточки, снятие активного слота) приходят из разных потоков,
# а переключение — решение по прочитанному активному, маршрут линка и запись
# активного в state одной парой; вразнобой state называл бы один слот, а
# маршрут вёл в другой. Отдельно от mutation_lock: тот держат долгие
# пересборки цепочек, и такт за ними ждать не должен.
switch_lock = threading.RLock()

# Адрес перехвата DNS прежней схемы — dummy-интерфейс awgdns0, куда обвязка
# хоста ведёт DNAT :53 пользователей без резолвера бота: умолчание DNS_ADDR в
# install/routing-host-setup.sh (скрипт берёт его не из конфига бота, поэтому
# здесь — зеркало; расхождение ловит тест). Нужен проверке служебного
# пространства адресов в туннеле (util/lanspace.space_problem).
DNS_INTERCEPT_ADDR = "10.255.53.1"


class RoutingError(Exception):
    """Ошибка условной маршрутизации: отказ core, nft или ip."""


class RoutingUnavailable(RoutingError):
    """Инструментов или обвяза нет — фича неработоспособна. Не ошибка бизнес-
    операции: UI её прячет, планировщик пропускает, VPN работает как обычно."""


# ─────────────────────────────────────────────────────────────────────────────
# Запуск команд на хосте
# ─────────────────────────────────────────────────────────────────────────────

def _host(args: list[str], *, check: bool = True,
          input_data: Optional[bytes] = None, timeout: int = 20):
    try:
        proc = subprocess.run(args, input=input_data, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=timeout)
    except FileNotFoundError as e:
        raise RoutingUnavailable(f"Команда не найдена на хосте: {args[0]} ({e})")
    except subprocess.TimeoutExpired:
        raise RoutingError(f"Таймаут команды: {' '.join(args[:4])}...")
    if check and proc.returncode != 0:
        err = proc.stderr.decode(errors="replace").strip()
        raise RoutingError(f"Ошибка {' '.join(args[:4])}: {err}")
    return proc


# Проверки «есть ли правило/маршрут/набор» — только чтение: их зовут тик и
# рендер экранов, и ждать 20 с ответа netlink там нечего — дольше 5 с это уже
# «не смог посмотреть» (третье состояние), а не отказ.
_PROBE_TIMEOUT = 5


def _host_ok(args: list[str]) -> bool:
    """Код возврата 0? Для проверок существования правил (iptables -C и т.п.)."""
    return _host(args, check=False, timeout=_PROBE_TIMEOUT).returncode == 0


# ─────────────────────────────────────────────────────────────────────────────
# Имена наборов
# ─────────────────────────────────────────────────────────────────────────────

# Раскладка наборов. Общий список доменов учится в ОДИН набор (`vpn_base`), и
# метится по нему трафик устройств всех включённых профилей (`rt_src`). Свой
# набор назначений (`vpn_u<N>`) и свой набор устройств (`rt_src_u<N>`) есть
# только у профиля с личным списком. Прежде набор был у каждого профиля свой и
# вмещал общий список вместе с личным: строка домена в конфиге резолвера
# перечисляла наборы всех профилей, а резолвер отвергает конфиг целиком, если
# строка длиннее ~1024 байт, — число профилей упиралось в длину строки.
BASE_SET = "vpn_base"
SRC_ALL = "rt_src"


def base_set() -> str:
    """Набор адресов назначений общего списка."""
    return BASE_SET


def src_all() -> str:
    """Набор адресов устройств всех включённых профилей."""
    return SRC_ALL


def user_set(client_id: int) -> str:
    """Набор личных доменов пользователя."""
    return f"{config.ROUTING_SET_USER_PREFIX}{int(client_id)}"


def src_set(client_id: int) -> str:
    """Набор адресов устройств пользователя (для правила на его личный список)."""
    return f"{config.ROUTING_SET_SRC_PREFIX}{int(client_id)}"


def set_ref(name: str) -> str:
    """Ссылка на набор таблицы транзита в конфиге резолвера (`nftset=`)."""
    return f"4#{route_table.FAMILY}#{route_table.TABLE}#{name}"


def _active_if() -> str:
    """Интерфейс активного линка по умолчанию — из конфига: без слотов (одна
    машина, как до v2.24.0) это и есть единственный линк."""
    return config.ROUTING_GW_INTERFACE
