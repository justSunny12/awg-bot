"""setup.py — резолверы хоста скриптами поставки: администратора, пользователей и таблица
перехвата DNS пользователей.

Резолвер администратора (`awg-admin-dns-setup.sh install <адрес резолвера
пользователей>`) — конфиг экземпляра, юнит, запуск; скрипт идемпотентен и
трогает демон только при изменении конфига или юнита. Свой замок он ждёт до
минуты, поэтому срок программы — почти весь класс «скрипт», а замок службы хоста перед
ним ждут секунды: второй вызов получает «занято», а не отказ по сроку. Замок службы хоста —
общий с постановкой записей экземпляра (`records.py`): скрипт проверяет конфиг вместе с
каталогом записей и перезапускает экземпляр, и чужой ход посреди этого видеть не должен.

Резолвер пользователей (`awg-resolver-setup.sh <режим> [адрес]`) идёт до
четырёх минут (пакет, рестарт, проверка ответа на адресе) — это задание
(`usersdns`): два прогона разом не идут, исход — чтением `job.wait`.

Исход прогона — `Ran`: код 0 — `ok` с вариантом режима, иначе — `refused` с кодом
причины строки скрипта `ОШИБКА[…]` (кода нет — `unknown`), снятие по сроку —
`timeout`. Пути (каталоги экземпляров администратора и пользователей) — константы
службы хоста: вызывающий называет только адреса.
Окружение скриптов — хоста и названное здесь.
"""
from __future__ import annotations

import logging
from typing import Final, Mapping, Sequence, TypeVar

from awgbot.common import timeouts
from awgbot.core.dns._res import ADMIN_DIR, ADMIN_SCRIPT, USERS_DIR, USERS_SCRIPT
from awgbot.core.dns.model import USERS_DNS_S, AdminHow, UsersHow
from awgbot.core.job.model import JobHow, Started
from awgbot.core.model import Ran, Warn
from awgbot.core.os import scriptout
from awgbot.core.os.gate import Gate
from awgbot.core.os.host import Host
from awgbot.core.os.jobs import Jobs, Outcome
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Addr4

H = TypeVar("H")

log = logging.getLogger("awgbot.core")

DNSMASQ_OFF: Final[Warn] = "dnsmasq_disabled"         # скрипт резолвера пользователей выключил системный dnsmasq
ADMIN_S: Final = timeouts.LOCAL_SCRIPT - 10.0         # программе — меньше класса операции: исход успевает уйти ответом
ADMIN_WAIT_S: Final = 5.0                             # замок службы хоста перед ней: вместе со сроком программы — в классе
JOB_USERS: Final = "usersdns"


def run_script(host: Host, argv: Sequence[str], how: H, *, env: Mapping[str, str], timeout: float) -> Ran[H]:
    """Прогон скрипта поставки — исходом. Скрипта нет на хосте, не запустился — отказ хоста
    как есть: исполнитель не запускался."""
    where = argv[0].rsplit("/", 1)[-1]
    try:
        done = host.run(list(argv), timeout=timeout, env=env, ok=range(256))
    except ApiError as e:
        if e.name == "failed" and e.data.get("why") == "timeout":
            return scriptout.timed_out(str(e.data.get("detail") or ""))
        raise
    text = "\n".join(x for x in (done.out.strip(), done.err.strip()) if x)
    if done.code == 0:
        return scriptout.ok(how, warns=scriptout.warns_of(text, where=where), text=text)
    return scriptout.refused(scriptout.why_of(text, where=where), text=done.err.strip() or done.out)


class Setup:
    def __init__(self, host: Host, jobs: Jobs, scripts: str | None, *, admin_lock: Gate, scale: float = 1.0) -> None:
        """`scripts` — каталог скриптов поставки (с косой чертой на конце); нет —
        операции отказывают `unavailable{why: scripts}`. `admin_lock` — замок резолвера
        администратора, общий с постановкой его записей; `scale` — множитель ожидания замка."""
        self._host: Final = host
        self._jobs: Final = jobs
        self._scripts: Final = scripts
        self._admin: Final = admin_lock
        self._admin_wait: Final = ADMIN_WAIT_S * scale

    def admin_ensure(self, upstream: Addr4, addr: Addr4) -> Ran[AdminHow]:
        script = self.path(ADMIN_SCRIPT)
        with self._admin.within(self._admin_wait):
            return run_script(self._host, [script, "install", str(upstream)], "done",
                              env={"ADMIN_ADDR": str(addr), "ADMIN_DIR": ADMIN_DIR}, timeout=ADMIN_S)

    def users_install(self, addr: Addr4) -> Started:
        return self._users(["install", str(addr)], "installed")

    def users_add(self, addr: Addr4) -> Started:
        return self._users(["add", str(addr)], "added")

    def users_remove(self, addr: Addr4) -> Started:
        return self._users(["remove", str(addr)], "removed")

    def _users(self, args: list[str], how: UsersHow) -> Started:
        """Прогон скрипта резолвера пользователей с режимом и адресом `args` заданием
        `usersdns`; исход удачи — `how`."""
        argv = [self.path(USERS_SCRIPT), *args]
        job_how: JobHow = how

        def work() -> Outcome[None]:
            ran = run_script(self._host, argv, job_how, env={"RESOLVER_DIR": USERS_DIR}, timeout=float(USERS_DNS_S))
            if DNSMASQ_OFF in ran.warns:
                # чужая служба выключена на этом хосте — след в журнале службы хоста, а не только у агента
                log.warning("резолвер пользователей: системная служба dnsmasq держала порт 53 его адреса — "
                            "скрипт выключил её и убрал из автозагрузки")
            return Outcome(ran)
        return Started(self._jobs.start(JOB_USERS, work))

    def path(self, script: str) -> str:
        # каталог проверяется до задания: внутри него отказ запуска стал бы исходом задания, а
        # «каталога скриптов нет» — отказ операции (исполнитель не запускался)
        if self._scripts is None or not self._host.exists(self._scripts.rstrip("/")):
            raise ApiError("unavailable", {"why": "scripts"})
        return self._scripts + script
