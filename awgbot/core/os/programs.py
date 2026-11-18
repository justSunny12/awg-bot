"""programs.py — что служба хоста вправе запускать и как это сверяется.

Программа называется именем без пути и ищется только в системных каталогах
(`PATH_ENV`); имени нет в перечне — запуск отказан до обращения к системе.
Программу, которую запускает сама `ip` в сетевом пространстве (`ip netns exec`),
хост сверяет с тем же перечнем. Скрипт поставки называется полным путём и обязан
лежать в одном из каталогов, названных при сборке хоста, либо быть одним из
помощников, названных там же полным путём (`LAN_HELPERS`). Новая программа — новая
строка здесь, а не аргумент в чужом модуле.
"""
from __future__ import annotations

import os
import re
from typing import Collection, Final, Mapping, Sequence

from awgbot.core.os.ipexec import netns_inner

# где ищутся программы: окружение запускающего на поиск не влияет
PATH_ENV: Final = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"

PROGRAMS: Final = frozenset({
    "apt-get",      # только пакеты гостевой зоны резерва (dnsmasq, conntrack) и резолвер обвязки маршрутизации — заданием
    "awg",          # состояние и пиры интерфейсов AWG
    "awg-quick",    # только подъём и опускание интерфейса: директивы awg-quick из конфига срезает код
    "avahi-browse", # обзор mDNS в локальной сети шлюза (сервисы SMB соседям)
    "dig",          # только вопросы своему резолверу (127.0.0.1): записи соседей, статистика апстримов
    "dnsmasq",      # только проверка конфига списков резолвера (`--test`) и версия
    "ip",           # адреса, маршруты, состояние ссылок
    "iptables",     # только чтение разрешений цепочки FORWARD на шлюзе (`-S FORWARD`)
    "modinfo",      # только модуль amneziawg: версия и srcversion сборки на диске
    "modprobe",     # только модуль amneziawg перед подъёмом зонда кворума
    "nft",          # таблицы файервола, блокировок и транзита
    "omv-confdbadm",  # только чтение базы OMV: порт его sshd и число правил его файервола
    "openssl",      # только сертификат вебхука гостя резерва (самоподписанный, `req -x509`)
    "ping",         # пинг шлюза по линку (ICMP требует прав)
    "smartctl",     # только вердикт SMART диска (`-H`)
    "ss",           # слушающие сокеты: кто держит порт, что слушает sshd
    "sysctl",       # только пересылка выключена в пространстве зондов кворума (`ip netns exec`)
    "sshd",         # только проверка конфига (`-t`) и порты, которые он применит (`-T`)
    "systemctl",    # состояние и перезапуск юнитов из реестра службы хоста, sshd и его сокета
    "systemd-run",  # только установщик временным юнитом (обновление, восстановление: они останавливают и саму
                    # службу хоста) и процесс открытия резерва — временным юнитом с песочницей
    "vcgencmd",     # только слово питания платы (`get_throttled`), когда его нет в sysfs
})

# Помощники локальной сети шлюза: их кладёт скрипт обвязки (`routing-gw-setup.sh`) в общий
# каталог программ администратора. Каталог целиком скриптам поставки не открыт — там лежит
# и чужое; запускаются ровно эти три файла, и настоящий хост получает их перечнем.
LAN_LISTS: Final = "/usr/local/sbin/awg-lan-lists.sh"         # фиды списков VPN-транзита
LAN_DOMAIN: Final = "/usr/local/sbin/awg-lan-domain.sh"       # свои списки доменов
LAN_SERVICES: Final = "/usr/local/sbin/awg-lan-services.sh"   # записи сервисов соседних сетей
LAN_HELPERS: Final = (LAN_LISTS, LAN_DOMAIN, LAN_SERVICES)

# Установщик поставки: общая команда `awg-bot` в каталоге программ администратора. Запускается
# ровно этот файл (помощником, полным путём) и только с командами обновления и восстановления
# из резервной копии (`core/update`) и командой процесса открытия резерва (`core/zone`).
AWG_BOT: Final = "/usr/local/bin/awg-bot"


def program_of(argv: Sequence[str], programs: Collection[str], scripts: Sequence[str],
               helpers: Collection[str] = ()) -> str:
    """Имя запускаемого — для журнала и отказа. Программа не из перечня или
    скрипт не из каталогов поставки и не из названных помощников (`helpers` —
    полные пути, сверка точная) — ошибка вызывающего кода (`ValueError`),
    до обращения к системе. Подставной хост в тестах проверяет тем же."""
    if not argv or any(type(arg) is not str or "\0" in arg for arg in argv):
        raise ValueError("команда — непустой список строк")
    head = argv[0]
    if "/" not in head:
        if head not in programs:
            raise ValueError(f"программы {head!r} нет в перечне core/os/programs.py")
        inner = netns_inner(argv) if head == "ip" else None
        if inner is not None:
            program_of(argv[inner:], programs, ())
        return head
    if os.path.normpath(head) != head or not (head in helpers or any(head.startswith(folder) for folder in scripts)):
        raise ValueError(f"скрипт {head!r} не из каталогов поставки")
    return os.path.basename(head)


_ENV_NAME: Final = re.compile(r"[A-Z_][A-Z0-9_]{0,63}")
_ENV_OWN: Final = frozenset({"PATH", "LANG", "LC_ALL"})


def checked_env(env: Mapping[str, str] | None) -> dict[str, str]:
    """Окружение, названное вызывающим, — сверх своего: где искать программы и
    как ей говорить, решает хост, а не вызывающий."""
    out = dict(env or {})
    for key, value in out.items():
        if type(key) is not str or _ENV_NAME.fullmatch(key) is None or key in _ENV_OWN:
            raise ValueError(f"переменная окружения {key!r}: имя не по форме или задаётся хостом")
        if type(value) is not str or "\0" in value:
            raise ValueError(f"переменная окружения {key}: значение — строка без NUL")
    return out
