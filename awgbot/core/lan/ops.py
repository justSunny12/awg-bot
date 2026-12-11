"""ops.py — исполнение операций модуля lan: помощники локальной сети шлюза заданиями.

Помощник называется полным путём из перечня хоста (`core/os/programs.py`); аргументы — только
команда, домены по форме и пути файлов самой службы хоста. Окружение — хоста (свой `PATH`,
локаль `C`) и то, что названо здесь (`AWG_LAN_FROM`). Входные файлы помощника (полный список,
домены для набора, записи сервисов) служба хоста пишет сама из данных вызова — внутри задания:
идущий прогон того же вида свой файл уже читает. Исход — `result.py`, чтения хоста — `state.py`.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from typing import Any, Callable, Final, Mapping, cast

from awgbot.core.dns import model as dns
from awgbot.core.job.model import JobHow, JobId, Started
from awgbot.core.lan import bind, result
from awgbot.core.lan._res import (FEED_DIR, LAN_DOMAIN, LAN_LISTS, LAN_SERVICES, OWN_FILL_NEW, OWN_LISTS_NEW,
                                  SERVICES_NEW, SERVICES_OWNER, VAR_DIR)
from awgbot.core.lan.model import (DOMAIN_S, DOMAINS, FEED_MAX, FILL_S, LISTS_S, DomainCmd, DomainEdit, FeedName,
                                   ListsState, OwnFiles, OwnLists, ResolverBind, ServiceNets, Services)
from awgbot.core.lan.state import LanState, own_of
from awgbot.core.model import Ran
from awgbot.core.os import scriptout
from awgbot.core.os.host import Done, Host, write_failed
from awgbot.core.os.jobs import Jobs, Outcome
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.transport.fds import close_all
from awgbot.proto.types import Fd

LIST_S: Final = 30.0                                  # `list` — без замка, два файла
JOB_LISTS: Final = "lanlists"
JOB_DOMAIN: Final = "landomain"                       # правка и полный список — один вид: разом не идут
JOB_FILL: Final = "lanfill"
JOB_SERVICES: Final = "lansvc"
# знаки домена; не с дефиса — аргумент не должен читаться опцией. Правило домена (зона, длина
# меток) применяет сам помощник: чужое он называет строкой итога, а не отказом вызова
_DOMAIN: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}")
_ANY: Final = range(256)


def _domains(path: str, domains: tuple[str, ...]) -> list[str]:
    for d in domains:
        if type(d) is not str or _DOMAIN.fullmatch(d) is None:
            raise invalid(path, "shape")
    return list(domains)


class Lan:
    def __init__(self, host: Host, jobs: Jobs, *, clock: Callable[[], float] = time.monotonic) -> None:
        """`clock` — монотонные часы хоста для срока, сколько юнит своего резолвера запущен."""
        self._host: Final = host
        self._jobs: Final = jobs
        self._clock: Final = clock
        self._state: Final = LanState(host)

    # ── списки VPN-транзита ─────────────────────────────────────────────────
    def lists_state(self) -> ListsState:
        return self._state.lists()

    def resolver_bind(self) -> ResolverBind:
        return bind.resolver_bind(self._host, clock=self._clock)

    def lists_refresh(self, from_feed: bool) -> Started:
        self._present(LAN_LISTS)
        env = {"AWG_LAN_FROM": FEED_DIR} if from_feed else {}

        def work() -> Outcome[None]:
            return Outcome(_job(result.lists_ran(self._run([LAN_LISTS], env, LISTS_S), where="awg-lan-lists.sh")))
        return Started(self._jobs.start(JOB_LISTS, work))

    def feed_put(self, name: FeedName, data: Fd) -> None:
        try:                                          # принятым дескриптором владеет метод: закрыть при любом исходе
            if name not in ("domains.lst", "nets.lst"):
                raise invalid("name", "enum")
            try:
                self._host.mkdir(VAR_DIR, mode=0o700)
                self._host.mkdir(FEED_DIR, mode=0o700)
                self._host.place(FEED_DIR, name, int(data), mode=0o600, owner=None, limit=FEED_MAX)
            except OSError as e:
                raise write_failed(f"{FEED_DIR}/{name}", e) from None
        finally:
            close_all((int(data),))

    # ── свои списки ─────────────────────────────────────────────────────────
    def domain_edit(self, cmd: DomainCmd, domains: tuple[str, ...]) -> Started:
        if cmd not in ("add", "ru", "del"):
            raise invalid("cmd", "enum")
        names = _domains("domains", domains)
        if not names:
            raise invalid("domains", "empty")
        self._present(LAN_DOMAIN)
        return Started(self._jobs.start(JOB_DOMAIN, lambda: self._edit([LAN_DOMAIN, cmd, *names], None, edit=True)))

    def domain_sync(self, vpn: tuple[str, ...], ru: tuple[str, ...]) -> Started:
        vpn_names, ru_names = _domains("vpn", vpn), _domains("ru", ru)
        if len(vpn_names) + len(ru_names) > DOMAINS:
            raise ApiError("limit", {"why": "domains", "max": DOMAINS})
        if set(d.lower() for d in vpn_names) & set(d.lower() for d in ru_names):
            raise invalid("ru", "duplicate")
        self._present(LAN_DOMAIN)
        text = "".join(f"vpn {d}\n" for d in vpn_names) + "".join(f"ru {d}\n" for d in ru_names)
        return Started(self._jobs.start(JOB_DOMAIN, lambda: self._edit([LAN_DOMAIN, "sync", OWN_LISTS_NEW],
                                                                       (OWN_LISTS_NEW, text))))

    def domain_result(self, job: JobId) -> DomainEdit:
        got = self._jobs.result(job, JOB_DOMAIN).data
        if not isinstance(got, DomainEdit):
            raise invalid("job", "unknown")
        return got

    def domain_print(self) -> OwnFiles:
        return self._state.print()

    def domain_list(self) -> OwnLists:
        self._present(LAN_DOMAIN)
        done = self._host.run([LAN_DOMAIN, "list"], timeout=LIST_S)
        return own_of(done.out)

    def domain_fill(self, domains: tuple[str, ...]) -> Started:
        names = _domains("domains", domains)
        if not names:
            raise invalid("domains", "empty")
        self._present(LAN_DOMAIN)
        text = "\n".join(names) + "\n"

        def work() -> Outcome[None]:
            failed = self._input(OWN_FILL_NEW, text)
            if failed is not None:
                return Outcome(_job(failed))
            return Outcome(_job(result.lists_ran(self._run([LAN_DOMAIN, "fill", OWN_FILL_NEW], {}, FILL_S),
                                                 where="awg-lan-domain.sh")))
        return Started(self._jobs.start(JOB_FILL, work))

    def _edit(self, argv: list[str], file: tuple[str, str] | None, *, edit: bool = False) -> Outcome[DomainEdit]:
        if file is not None:
            failed = self._input(*file)
            if failed is not None:
                return Outcome(_job(failed))
        done = self._run(argv, {}, DOMAIN_S)
        ran = result.domain_ran(done, result.SAME_LISTS, where="awg-lan-domain.sh", edit=edit)
        return Outcome(_job(ran), result.edit_of(done, ran, self._state.own_counts()))

    # ── записи сервисов соседних сетей ──────────────────────────────────────
    def services_put(self, services: Services, nets: ServiceNets) -> Started:
        # второй рубеж после агента, той же формой записи: данные пришли от второй стороны канала
        items: list[dict[str, object]] = []
        seen: set[tuple[str, int]] = set()
        for s in services:
            if not dns.shaped(s.name, s.host, str(s.addr), int(s.port)):
                raise invalid("services", "shape")
            key = (str(s.addr), int(s.port))
            if key in seen:
                raise invalid("services", "duplicate")
            seen.add(key)
            items.append({"t": dns.SERVICE_TYPES[0], "n": s.name, "h": s.host, "p": int(s.port), "a": str(s.addr)})
        self._present(LAN_SERVICES)
        if not items:
            return Started(self._jobs.start(JOB_SERVICES, lambda: self._services([LAN_SERVICES], None)))
        items.sort(key=lambda r: (str(r["a"]), int(str(r["p"]))))
        digest = hashlib.sha256(json.dumps(items, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        text = dns.render_records(items, dns.zones_of(str(n) for n in nets), SERVICES_OWNER, digest)
        return Started(self._jobs.start(JOB_SERVICES, lambda: self._services([LAN_SERVICES, SERVICES_NEW],
                                                                             (SERVICES_NEW, text))))

    def _services(self, argv: list[str], file: tuple[str, str] | None) -> Outcome[None]:
        if file is not None:
            failed = self._input(*file)
            if failed is not None:
                return Outcome(_job(failed))
        return Outcome(_job(result.domain_ran(self._run(argv, {}, DOMAIN_S), result.SAME_SERVICES,
                                              where="awg-lan-services.sh")))

    # ── хост ────────────────────────────────────────────────────────────────
    def _present(self, path: str) -> None:
        """Помощника нет на диске (обвязка выставлена не целиком, режим выключен) — отказ до
        задания: вызывающий чинит обвязку, а не ждёт итог."""
        if not self._host.exists(path):
            raise ApiError("unavailable", {"why": "script"})

    def _input(self, path: str, text: str) -> Ran[JobHow] | None:
        """Входной файл помощника (каталог 0700, файл 0600); не записался — исход `input_write`."""
        try:
            self._host.mkdir(VAR_DIR, mode=0o700)
            self._host.write(path, text.encode("utf-8"), mode=0o600)
        except OSError as e:
            return scriptout.refused("input_write", text=str(write_failed(path, e).data.get("detail") or ""))
        return None

    def _run(self, argv: list[str], env: Mapping[str, str], timeout: float) -> Done | None:
        """Прогон помощника; снят по сроку — `None` (исход `timeout`)."""
        try:
            return self._host.run(argv, timeout=timeout, env=env, ok=_ANY)
        except ApiError as e:
            if e.name == "failed" and e.data.get("why") == "timeout":
                return None
            raise


def _job(ran: Ran[Any]) -> Ran[JobHow]:
    """Исход помощника — исходом задания: варианты `how` модуля входят в перечень заданий."""
    return cast(Ran[JobHow], ran)


__all__ = ["Lan"]
