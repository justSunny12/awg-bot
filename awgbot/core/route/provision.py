"""provision.py — развёртывание обвязки условной маршрутизации одним заданием.

Шаги идут подряд, и каждый — со своим сроком:

    unit   в каком состоянии у dpkg пакет программы резолвера (`dpkg-query`, вторая буква
           статуса: `i` без флага переустановки — на месте; код 1, `n` — пакета нет)
    apt    пакета нет либо он не доустановлен — пакет программы резолвера (`apt-get update`,
           затем `apt-get install`): нужна только программа (`dnsmasq-base`) — резолвер
           пользователей идёт своим экземпляром, системную службу dnsmasq (пакет `dnsmasq`)
           развёртывание не ставит; оба вызова ждут замка dpkg — на свежем хосте его первые минуты держат плановые
           обновления системы, и без ожидания установка отказывала сразу; списки — затем, чтобы
           кандидат нашёлся на свежем образе; оба вызова вместе — в сроке шага. Отказ или срез
           обновления по сроку — не отказ шага (как в скриптах поставки): со старыми списками
           пакет обычно ставится, исход шага — по установке. Пакет на месте — он только
           помечается установленным вручную (`apt-mark manual`; отказ — строка журнала)
    host  обвязка хоста (`routing-host-setup.sh --apply`); ей одной — слово сноса `DNS_TAKEOVER=1`:
           развёртывание — действие администратора, и строка о выключенной системной службе dnsmasq
           доходит до него исходом; закрепление (`--install-unit`) и юнит на загрузке слова не получают
    pin    её закрепление от перезагрузки (`--install-unit`)
    link   линк до шлюза (`routing-link-setup.sh --apply`)

Вместе это до сорока одной минуты (`model.PROVISION_S`) — в класс операции не укладывается: задание
(`routeprov`), исход — чтением `job.wait`, шаг и его исход — `provision_result`.
Шаг отказал — следующие не идут: обвязка, развёрнутая наполовину, выглядит
рабочей. Исход шага — `Ran`: отказ скрипта — кодом его строки `ОШИБКА[…]`, отказ
пакета — `pkg_install`, ответ dpkg не прочитан (код не 0 и не 1, статус не по форме) —
`read` шага `unit`, снятие по сроку — `timeout`; текст — хвост вывода шага без
ключей (скрипт линка печатает строки конфига, когда программа их не приняла).
Прошли все — исход последнего шага. Предупреждения копятся по всем прошедшим шагам
(`Provisioned.warns`, у удачи — и в `ran.warns`): поздний шаг не стирает строку раннего.

Значения скриптам — окружением из принятого `route.host` (подсеть, адреса DNS, резолвер
администратора, интерфейс AWG) и, линку, его имя (`model.LINK`), период поддержания связи и каталог
конфигов AWG;
своих умолчаний у скриптов нет. Остальное окружение — только хоста (свой `PATH`, локаль
`C`): от запускающего ничего не достаётся.
"""
from __future__ import annotations

import logging
import re
from typing import Callable, Final, Literal, Mapping, Sequence

from awgbot.core.job.model import JobHow, JobId, Started
from awgbot.core.model import WARNS, Ran, Warn, Why
from awgbot.core.os import scriptout
from awgbot.core.os.host import Done, Host
from awgbot.core.os.jobs import Jobs, Outcome
from awgbot.core.route._res import HOST_SCRIPT, LINK_SCRIPT, RESOLVER_PACKAGE
from awgbot.core.route.model import LINK, STEP_S, UNIT_S, ProvStep, Provisioned
from awgbot.proto.errors import ApiError, invalid

JOB: Final = "routeprov"
_KEEPALIVE: Final = re.compile(r"[0-9]{1,5}(-[0-9]{1,5})?")
# статус `${db:Status-Abbrev}`: желание, состояние, флаг ошибки (пробел — нет); первая буква —
# только желание (`hi` — придержан, но стоит), судит вторая
_STATUS: Final = re.compile(r"[uihrp][ncHUFWti][ R]?")
TAKEOVER_ENV: Final = {"DNS_TAKEOVER": "1"}   # слово сноса системной службы dnsmasq — шагу host (шапка)
APT_ENV: Final = {"DEBIAN_FRONTEND": "noninteractive"}   # без терминала вопрос пакета повесил бы шаг до срока
# доля срока шага `apt` у обновления списков: ожидание замка и загрузка списков; остальное —
# установке, вместе — не дольше `STEP_S`, и срок развёртывания не растёт
UPDATE_S: Final = 180.0

log = logging.getLogger("awgbot.core")

Step = Ran[Literal["done"]]                # исход шага: `how` у удачи один — `done`


class Provision:
    def __init__(self, host: Host, jobs: Jobs, scripts: str | None, *,
                 values: Callable[[], Mapping[str, str] | None], awg_dir: str) -> None:
        """`scripts` — каталог скриптов поставки (с косой чертой на конце); нет —
        развёртывать нечем. `values` — окружение скриптов из принятых значений обвязки (не
        принимали — `None`); `awg_dir` — каталог конфигов AWG (скрипту линка)."""
        self._host: Final = host
        self._jobs: Final = jobs
        self._scripts: Final = scripts
        self._values: Final = values
        self._awg_dir: Final = awg_dir.rstrip("/")

    def start(self, keepalive: str) -> Started:
        # каталог и значения проверяются до задания: внутри него отказ стал бы исходом шага, а
        # «развёртывать нечем» — отказ операции (развёртывание не начиналось)
        if self._scripts is None or not self._host.exists(self._scripts.rstrip("/")):
            raise ApiError("unavailable", {"why": "scripts"})
        if not isinstance(keepalive, str) or _KEEPALIVE.fullmatch(keepalive) is None:
            raise invalid("keepalive", "shape")
        values = self._values()
        if values is None:
            raise ApiError("unavailable", {"why": "params"})
        host_env = dict(values)
        folder = self._scripts
        return Started(self._jobs.start(JOB, lambda: self._work(folder, host_env, keepalive)))

    def result(self, job: JobId) -> Provisioned:
        done = self._jobs.result(job, JOB)
        if isinstance(done.data, Provisioned):
            return done.data
        # работа не дошла до своего исхода (сбой кода): шаг не назван, исход — задания
        ran = done.ran
        return Provisioned(None, Ran(ran.end, how="done" if ran.end == "ok" else None, why=ran.why, text=ran.text))

    def _link_step(self, folder: str, subnet: str, keepalive: str) -> tuple[ProvStep, list[str], Mapping[str, str]]:
        # подсеть пользователей идёт в AllowedIPs шлюзовой стороны; период и каталог конфигов — как в 4.2.0
        return ("link", [folder + LINK_SCRIPT, "--apply"],
                {"LINK_IF": LINK, "CLIENT_SUBNET": subnet, "LINK_KEEPALIVE": keepalive,
                 "AWG_CONF_DIR": self._awg_dir})

    def _work(self, folder: str, host_env: Mapping[str, str], keepalive: str) -> Outcome[Provisioned]:
        steps: list[tuple[ProvStep, list[str], Mapping[str, str], float]] = []
        need = self._needs_package()
        if isinstance(need, Ran):
            return _end("unit", need)
        if not need:
            self._mark_manual()
        else:
            # ожидание замка — как у скриптов поставки; литералом: его видит сторож вызовов apt.
            # Исход обновления не судится: один сломанный сторонний источник роняет `update`
            # кодом 100, а установка со старыми списками прошла бы — шаг судит она
            self._step(["apt-get", "update", "-q", "-o", "DPkg::Lock::Timeout=120"], UPDATE_S, APT_ENV)
            steps.append(("apt", ["apt-get", "install", "-y", "--no-install-recommends",
                                  "-o", "DPkg::Lock::Timeout=120", RESOLVER_PACKAGE], APT_ENV, STEP_S - UPDATE_S))
        steps += [("host", [folder + HOST_SCRIPT, "--apply"], {**host_env, **TAKEOVER_ENV}, STEP_S),
                  ("pin", [folder + HOST_SCRIPT, "--install-unit"], host_env, STEP_S)]
        steps.append((*self._link_step(folder, host_env["CLIENT_SUBNET"], keepalive), STEP_S))
        last: Step = scriptout.ok("done")
        warns: list[Warn] = []
        for name, argv, env, limit in steps:
            done = self._step(argv, limit, env)
            if isinstance(done, Ran):
                return _end(name, done, warns)
            text = (done.out + done.err).strip()
            if done.code != 0:
                why: Why = "pkg_install" if name == "apt" else scriptout.why_of(text, where=argv[0].rsplit("/", 1)[-1])
                return _end(name, scriptout.refused(why, text=text), warns)
            for w in scriptout.warns_of(text, where=argv[0].rsplit("/", 1)[-1]):
                if w not in warns and len(warns) < WARNS:
                    warns.append(w)
            last = scriptout.ok("done", warns=tuple(warns), text=text)
        return Outcome(_job(last), Provisioned(None, last, tuple(warns)))

    def _needs_package(self) -> bool | Step:
        """Нужен ли шаг пакета программы резолвера — судит dpkg, а не след на диске: программа
        ложится раньше, чем пакет настроен, и `apt`, оборванный посреди, оставил бы обвязку без
        резолвера. Судит вторая буква статуса (состояние), не первая (желание): `i` без флага
        `R` — пакет на месте (`hi` — придержан, но стоит); `n` и код 1 (dpkg пакета не знает) —
        пакета на хосте нет; любое другое (`iF`, `iU`, `rc`, `iiR`, …) — не доустановлен. Ответ не
        по форме или код не 0 и не 1 — исход `read`: шаг `unit` не решён, а не «apt на каждом
        развёртывании». Недоделанные чужие пакеты (`dpkg --configure`) — не дело задания."""
        done = self._step(["dpkg-query", "-W", "--showformat=${db:Status-Abbrev}", RESOLVER_PACKAGE], UNIT_S)
        if isinstance(done, Ran):
            return done
        if done.code == 1:
            return True
        status = done.out.rstrip("\n")          # не `strip()`: пробел — флаг «ошибки нет»
        if done.code != 0 or _STATUS.fullmatch(status) is None:
            return scriptout.refused("read", text=(done.out + done.err).strip())
        return status[1] != "i" or status[2:] == "R"

    def _mark_manual(self) -> None:
        """Пакет на месте — пометить его установленным вручную: на хостах прежних установок он стоит
        зависимостью пакета `dnsmasq`, и `apt purge dnsmasq && apt autoremove` унёс бы программу —
        свой экземпляр резолвера падал бы на первом перезапуске. Отказ пометки — строка журнала:
        программа на месте, развёртывание идёт дальше."""
        done = self._step(["apt-mark", "manual", "-o", "DPkg::Lock::Timeout=120", RESOLVER_PACKAGE], UNIT_S, APT_ENV)
        if isinstance(done, Ran):
            log.warning("развёртывание: %s не помечен установленным вручную (%s)", RESOLVER_PACKAGE, done.why or done.end)
        elif done.code != 0:
            log.warning("развёртывание: %s не помечен установленным вручную: %s", RESOLVER_PACKAGE,
                        (done.out + done.err).strip()[:200])

    def _step(self, argv: Sequence[str], timeout: float, env: Mapping[str, str] | None = None) -> Done | Step:
        """Запуск шага: итог программы (код — любой, судит вызывающий) либо готовый исход
        отказа — не уложилась в срок, нет на хосте, не запустилась."""
        try:
            return self._host.run(list(argv), timeout=timeout, env=env or {}, ok=range(256))
        except ApiError as e:
            why = e.data.get("why")
            detail = str(e.data.get("detail") or "")
            if e.name == "failed" and why == "timeout":
                return scriptout.timed_out(detail)
            code: Why = ("tool_missing" if e.name == "unavailable" and why == "program"
                         else "spawn" if e.name == "failed" and why == "spawn" else "unknown")
            return scriptout.refused(code, text=detail)


def _end(step: ProvStep, ran: Step, warns: Sequence[Warn] = ()) -> Outcome[Provisioned]:
    """Остановилось на шаге `step` с исходом `ran`; `warns` — предупреждения прошедших до него шагов."""
    return Outcome(_job(ran), Provisioned(step, ran, tuple(warns)))


def _job(ran: Step) -> Ran[JobHow]:
    """Исход задания — исход шага, на котором оно кончилось."""
    return Ran(ran.end, how="done" if ran.end == "ok" else None, why=ran.why, warns=ran.warns, text=ran.text)
