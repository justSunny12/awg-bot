"""slot.py — линк слота до шлюза на сервере: скрипт `routing-link-setup.sh` под core.

Режимы — закрытый перечень (`SlotMode`): то, что зовёт агент (старт, выдача
команды подключения, смена ключей линка, снятие шлюза). Полную постановку
(`--apply`) и режимы юнита (`--down`) агент этой операцией не зовёт. Параметры
слота — окружением по перечню `FORMS`; файлов скрипту агент не даёт: ключи
обеих сторон скрипт создаёт и кладёт сам. Каталог конфигов — константа core.
"""
from __future__ import annotations

import re
import threading
from typing import Final, Mapping

from awgbot.core.link import run as R
from awgbot.core.link.model import Script, SlotEnvLine
from awgbot.core.os.gate import Gate
from awgbot.core.os.host import Host

SCRIPT: Final = "routing-link-setup.sh"
GATES_MAX: Final = 64                 # замков по линкам держим не больше: дальше — общий (имена линков называет агент)
HOW_RE: Final = re.compile(r"^(rekey|join): (.+)$", re.M)
# что скрипт читает из окружения и что называет агент: ключ → форма значения
FORMS: Final[Mapping[str, R.Form]] = {
    "LINK_IF": R.ifname,              # имя интерфейса линка слота
    "LINK_PORT": R.port,              # ListenPort стороны сервера
    "LINK_CIDR": R.link_net,          # /30 линка
    "ENDPOINT_HOST": R.host,          # собственный адрес сервера — в Endpoint шлюзовой стороны
    "LINK_KEEPALIVE": R.keepalive,    # PersistentKeepalive: число или диапазон
    "PEER_LAN_NETS": R.nets,          # подсети соседей — в AllowedIPs шлюзовой стороны
    "JOIN_ID": R.ident,               # id сопряжения — в штамп конфига (карантин файервола)
    "JOIN_PREV": R.flag,              # замена устройства: прежние конфиги — в .join-prev
    "LINK_I1": R.line,                # строка I1 шлюзовой стороне (только --rekey-stage)
}


class Slot:
    def __init__(self, host: Host, *, scripts: str | None, conf_dir: str) -> None:
        """`scripts` — каталог скриптов поставки (с косой чертой на конце); нет —
        `unavailable`. `conf_dir` — каталог конфигов AWG: скрипту — `CONF_DIR`."""
        self._host: Final = host
        self._scripts: Final = scripts
        self._conf_dir: Final = conf_dir
        # замок — на линк: два прогона по одному линку разом не идут, а разные слоты друг друга не ждут
        # (как и прежде: шаг чужого слота, занявший замок дольше ожидания, сорвал бы шаг, чей итог
        # вызывающий не проверяет, — снятие и возврат ключей при смене)
        self._gates: dict[str, Gate] = {}
        self._guard: Final = threading.Lock()

    def _gate(self, link: str) -> Gate:
        with self._guard:
            key = link if link in self._gates or len(self._gates) < GATES_MAX else ""
            return self._gates.setdefault(key, Gate("link.slot", R.LOCK_WAIT_S))

    def run(self, mode: str, env: tuple[SlotEnvLine, ...]) -> Script:
        named = R.env_of(((ln.key, ln.value) for ln in env), FORMS)
        got, _done = R.run(self._host, self._scripts, SCRIPT, mode, {**named, "CONF_DIR": self._conf_dir},
                           self._gate(named.get("LINK_IF", "")), HOW_RE)
        return got
