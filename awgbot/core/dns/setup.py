"""setup.py — резолверы хоста скриптами поставки: администратора и пользователей.

Резолвер администратора (`awg-admin-dns-setup.sh install <адрес резолвера
пользователей>`) — конфиг экземпляра, юнит, запуск; скрипт идемпотентен и
трогает демон только при изменении конфига или юнита. Свой замок он ждёт до
минуты, поэтому срок программы — почти весь класс «скрипт», а замок core перед
ним ждут секунды: второй вызов получает «занято», а не отказ по сроку.

Резолвер пользователей (`awg-resolver-setup.sh <режим> [адрес]`) идёт до
четырёх минут (пакет, рестарт, проверка ответа на адресе) — это задание
(`usersdns`): два прогона разом не идут, итог — чтением `job.wait`.

Пути (каталог экземпляра администратора, конфиг резолвера пользователей) —
константы core: вызывающий называет только адреса. Окружение скриптов — хоста
и названное здесь. Ключей в их выводе нет — он уходит как есть.
"""
from __future__ import annotations

from typing import Final, Mapping

from awgbot.common import timeouts
from awgbot.core.dns.records import ADMIN_DIR
from awgbot.core.job.model import Started
from awgbot.core.link.model import OUT_MAX, Script
from awgbot.core.os.gate import Gate
from awgbot.core.os.host import Host
from awgbot.core.os.jobs import Jobs
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.types import Addr4

ADMIN_SCRIPT: Final = "awg-admin-dns-setup.sh"
USERS_SCRIPT: Final = "awg-resolver-setup.sh"
USERS_CONF: Final = "/etc/dnsmasq.d/awgbot-resolver.conf"   # как в awg-resolver-setup.sh
ADMIN_S: Final = timeouts.LOCAL_SCRIPT - 10.0         # программе — меньше класса операции: итог успевает уйти ответом
ADMIN_WAIT_S: Final = 5.0                             # замок core перед ней: вместе со сроком программы — в классе
USERS_S: Final = 240.0                                # прежний срок агента
JOB_USERS: Final = "usersdns"
MODES_ADDR: Final = frozenset({"add", "install", "remove"})   # режимы с адресом
MODES: Final = frozenset({"dropin", *MODES_ADDR})


class Setup:
    def __init__(self, host: Host, jobs: Jobs, scripts: str | None) -> None:
        """`scripts` — каталог скриптов поставки (с косой чертой на конце); нет —
        обе операции отказывают `unavailable`."""
        self._host: Final = host
        self._jobs: Final = jobs
        self._scripts: Final = scripts
        self._admin: Final = Gate("dns.admin", ADMIN_WAIT_S)

    def admin_ensure(self, upstream: Addr4, addr: Addr4) -> Script:
        script = self._path(ADMIN_SCRIPT)
        with self._admin:
            return self._run([script, "install", str(upstream)], {"ADMIN_ADDR": str(addr), "ADMIN_DIR": ADMIN_DIR}, ADMIN_S)

    def users_resolver(self, mode: str, addr: Addr4 | None) -> Started:
        if mode not in MODES:
            raise invalid("mode", "enum")
        if mode in MODES_ADDR and addr is None:
            raise invalid("addr", "required")
        if mode not in MODES_ADDR and addr is not None:      # лишний аргумент скрипт принял бы молча — отказ здесь
            raise invalid("addr", "extra")
        argv = [self._path(USERS_SCRIPT), mode] + ([str(addr)] if addr is not None else [])
        return Started(self._jobs.start(JOB_USERS, lambda: self._run(argv, {"RESOLVER_CONF": USERS_CONF}, USERS_S)))

    def _path(self, script: str) -> str:
        if self._scripts is None:
            raise ApiError("unavailable", {"why": "scripts"})
        return self._scripts + script

    def _run(self, argv: list[str], env: Mapping[str, str], timeout: float) -> Script:
        """Итог скрипта: код 0 — удалось; иной — `rc N` и вывод (хвост — слова
        скрипта человеку); не уложился в срок — `timeout`. Скрипта нет на хосте,
        не запустился — отказ хоста как есть."""
        name = argv[0].rsplit("/", 1)[-1]
        try:
            done = self._host.run(argv, timeout=timeout, env=env, ok=range(256))
        except ApiError as e:
            if e.name == "failed" and e.data.get("why") == "timeout":
                return Script(False, "timeout", f"скрипт {name} не отработал за {int(timeout)} с")
            raise
        out = (done.out + done.err).strip()
        return Script(done.code == 0, "" if done.code == 0 else f"rc {done.code}", out[-OUT_MAX:])
