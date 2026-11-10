"""ops.py — исполнение команд модуля lan.

Помощник называется полным путём из перечня хоста (`core/os/programs.py`);
аргументы — только команда, домены по форме и пути файлов самого core.
Окружение — хоста (свой `PATH`, локаль `C`) и то, что названо здесь
(`AWG_LAN_FROM`, `AWG_HTML`). Вывод помощника уходит как есть: ключей в нём
нет, а чистка вывода от ключей испортила бы длинные имена доменов.
"""
from __future__ import annotations

import re
from typing import Final, Mapping

from awgbot.common import smbdns
from awgbot.core.job.model import Started
from awgbot.core.lan.model import DOMAINS, OUT_FULL, DomainCmd, Output, Script
from awgbot.core.os.host import Host, errno_word
from awgbot.core.os.jobs import Jobs
from awgbot.core.os.programs import LAN_DOMAIN, LAN_LISTS, LAN_SERVICES
from awgbot.proto.errors import ApiError, invalid

VAR_DIR: Final = "/var/lib/awg-gw"                    # состояние обвязки шлюза: входные файлы помощников
FEED_DIR: Final = f"{VAR_DIR}/feed"                   # фиды, привезённые каналом линка (кладёт агент)
OWN_LISTS_NEW: Final = f"{VAR_DIR}/own-lists.new"     # полный список для `sync`
OWN_FILL_NEW: Final = f"{VAR_DIR}/own-fill.new"       # домены для `fill`
SERVICES_NEW: Final = f"{VAR_DIR}/peer-services.conf.new"
LISTS_S: Final = 600.0                                # фиды: скачивание, проверка, рестарт резолвера
# свои списки и записи ждут общий замок списков до 60 с — срок длиннее на рабочий шаг
# (dig исключений, проверка конфига, рестарт), иначе отказ «занято» не успевал бы дойти
EDIT_S: Final = 150.0
LIST_S: Final = 30.0                                  # `list` — без замка, два файла
FILL_S: Final = 1800.0                                # dig по каждому домену
JOB_LISTS: Final = "lanlists"
JOB_DOMAIN: Final = "landomain"                       # правка и полный список — один вид: разом не идут
JOB_FILL: Final = "lanfill"
JOB_SERVICES: Final = "lansvc"
JOBS: Final = frozenset({JOB_LISTS, JOB_DOMAIN, JOB_FILL, JOB_SERVICES})
# знаки домена; не с дефиса — аргумент не должен читаться опцией. Правило домена (зона, длина
# меток) применяет сам помощник: чужое он называет человеку строкой, а не отказом вызова
_DOMAIN: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}")
_SYNC_LINE: Final = re.compile(r"(?:vpn|ru) [A-Za-z0-9][A-Za-z0-9.-]{0,252}")


def _domains(domains: tuple[str, ...]) -> list[str]:
    for d in domains:
        if type(d) is not str or _DOMAIN.fullmatch(d) is None:
            raise invalid("domains", "shape")
    return list(domains)


class Lan:
    def __init__(self, host: Host, jobs: Jobs) -> None:
        self._host: Final = host
        self._jobs: Final = jobs

    # ── списки VPN-транзита ──────────────────────────────────────────────────
    def lists_refresh(self, from_feed: bool) -> Started:
        self._present(LAN_LISTS)
        env = {"AWG_LAN_FROM": FEED_DIR} if from_feed else {}
        return Started(self._jobs.start(JOB_LISTS, lambda: self._run([LAN_LISTS], env, LISTS_S)))

    # ── свои списки ──────────────────────────────────────────────────────────
    def domain_edit(self, cmd: DomainCmd, domains: tuple[str, ...], html: bool) -> Started:
        if cmd not in ("add", "ru", "del"):
            raise invalid("cmd", "enum")
        names = _domains(domains)
        if not names:
            raise invalid("domains", "empty")
        self._present(LAN_DOMAIN)
        env = {"AWG_HTML": "1"} if html else {}
        return Started(self._jobs.start(JOB_DOMAIN, lambda: self._run([LAN_DOMAIN, cmd, *names], env, EDIT_S)))

    def domain_list(self) -> Output:
        self._present(LAN_DOMAIN)
        got = self._run([LAN_DOMAIN, "list"], {}, LIST_S, limit=OUT_FULL + 1)
        if len(got.out) > OUT_FULL:
            raise ApiError("limit", {"why": "out", "max": OUT_FULL})
        return Output(got.ok, got.out)

    def domain_sync(self, text: str) -> Started:
        lines = text.split("\n")
        if lines.pop() != "":                            # каждая строка кончается переводом; пустой текст — пустой список
            raise invalid("text", "shape")
        if len(lines) > DOMAINS or any(_SYNC_LINE.fullmatch(ln) is None for ln in lines):
            raise invalid("text", "shape")
        self._present(LAN_DOMAIN)
        return Started(self._jobs.start(
            JOB_DOMAIN, lambda: self._with_file(OWN_LISTS_NEW, text, [LAN_DOMAIN, "sync", OWN_LISTS_NEW], EDIT_S)))

    def domain_fill(self, domains: tuple[str, ...]) -> Started:
        names = _domains(domains)
        if not names:
            raise invalid("domains", "empty")
        self._present(LAN_DOMAIN)
        text = "\n".join(names) + "\n"
        return Started(self._jobs.start(
            JOB_FILL, lambda: self._with_file(OWN_FILL_NEW, text, [LAN_DOMAIN, "fill", OWN_FILL_NEW], FILL_S)))

    # ── записи сервисов соседних сетей ───────────────────────────────────────
    def services_put(self, text: str) -> Started:
        # второй рубеж после агента, тем же набором шаблонов: текст собран из данных второй стороны канала
        if "\r" in text or "\0" in text or not smbdns.lines_ok(text):
            raise invalid("text", "shape")
        self._present(LAN_SERVICES)
        if not text:
            return Started(self._jobs.start(JOB_SERVICES, lambda: self._run([LAN_SERVICES], {}, EDIT_S)))
        return Started(self._jobs.start(
            JOB_SERVICES, lambda: self._with_file(SERVICES_NEW, text, [LAN_SERVICES, SERVICES_NEW], EDIT_S)))

    # ── вывод целиком ────────────────────────────────────────────────────────
    def output(self, id: str) -> Output:
        ok, out = self._jobs.output(id, JOBS)
        return Output(ok, out[-OUT_FULL:])

    # ── хост ─────────────────────────────────────────────────────────────────
    def _present(self, path: str) -> None:
        """Помощника нет на диске (обвязка прежнего образца, режим выключен) —
        отказ до задания: вызывающий чинит обвязку, а не ждёт итог."""
        if not self._host.exists(path):
            raise ApiError("unavailable", {"why": "script"})

    def _with_file(self, path: str, text: str, argv: list[str], timeout: float) -> Script:
        """Положить входной файл помощника (каталог 0700, файл 0600) и позвать его.
        Запись — внутри задания: идущий прогон того же вида свой файл уже читает.
        Не записался — итог `write` со словом errno: вызывающий назовёт причину человеку."""
        try:
            self._host.mkdir(VAR_DIR, mode=0o700)
            self._host.write(path, text.encode("utf-8"), mode=0o600)
        except OSError as e:
            return Script(False, f"write {errno_word(e)}", "входной файл помощника не записан")
        return self._run(argv, {}, timeout)

    def _run(self, argv: list[str], env: Mapping[str, str], timeout: float, *, limit: int = OUT_FULL) -> Script:
        name = argv[0].rsplit("/", 1)[-1]
        try:
            done = self._host.run(argv, timeout=timeout, env=env, ok=range(256))
        except ApiError as e:
            if e.name == "failed" and e.data.get("why") == "timeout":
                return Script(False, "timeout", f"скрипт {name} не отработал за {int(timeout)} с")
            if e.name == "unavailable":                  # помощник исчез между проверкой и запуском
                return Script(False, "script", f"скрипта {name} нет")
            raise
        out = (done.out + done.err).strip()
        return Script(done.code == 0, "" if done.code == 0 else f"rc {done.code}", out[-limit:])
