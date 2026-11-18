"""provision.py — развёртывание обвязки условной маршрутизации одним заданием.

Шаги идут подряд, и каждый — со своим сроком:

    unit   есть ли у systemd юнит резолвера (`systemctl list-unit-files dnsmasq.service`)
    apt    юнита нет — пакет резолвера (`apt-get install`): пакет dnsmasq-base даёт
           только программу, а обвязке нужен юнит
    host   обвязка хоста (`routing-host-setup.sh --apply`)
    pin    её закрепление от перезагрузки (`--install-unit`)
    link   линк до шлюза (`routing-link-setup.sh --apply`)

Вместе это до сорока минут — в класс операции не укладывается: задание
(`routeprov`), исход — чтением `job.wait`, шаг и его исход — `provision_result`.
Шаг отказал — следующие не идут: обвязка, развёрнутая наполовину, выглядит
рабочей. Исход шага — `Ran`: отказ скрипта — кодом его строки `ОШИБКА[…]`, отказ
пакета — `pkg_install`, снятие по сроку — `timeout`; текст — хвост вывода шага без
ключей (скрипт линка печатает строки конфига, когда программа их не приняла).
Прошли все — исход последнего шага.

Скрипты читают настройки установки сами; окружение — только хоста (свой
`PATH`, локаль `C`): от запускающего им ничего не достаётся.
"""
from __future__ import annotations

from typing import Final, Literal, Mapping, Sequence

from awgbot.core.job.model import JobHow, JobId, Started
from awgbot.core.model import Ran, Why
from awgbot.core.os import scriptout
from awgbot.core.os.host import Done, Host
from awgbot.core.os.jobs import Jobs, Outcome
from awgbot.core.route._res import HOST_SCRIPT, LINK_SCRIPT, RESOLVER_PACKAGE, RESOLVER_UNIT
from awgbot.core.route.model import ProvStep, Provisioned
from awgbot.proto.errors import ApiError

JOB: Final = "routeprov"
UNIT_S: Final = 30.0                     # вопрос systemd о файле юнита
STEP_S: Final = 600.0                    # пакет и каждый прогон скрипта
TOTAL_S: Final = UNIT_S + 4 * STEP_S     # все шаги подряд: столько ждёт итога вызывающий (`PROVISION_S` с запасом)
APT_ENV: Final = {"DEBIAN_FRONTEND": "noninteractive"}   # без терминала вопрос пакета повесил бы шаг до срока

Step = Ran[Literal["done"]]                # исход шага: `how` у удачи один — `done`


class Provision:
    def __init__(self, host: Host, jobs: Jobs, scripts: str | None) -> None:
        """`scripts` — каталог скриптов поставки (с косой чертой на конце); нет —
        развёртывать нечем."""
        self._host: Final = host
        self._jobs: Final = jobs
        self._scripts: Final = scripts

    def start(self) -> Started:
        # каталог проверяется до задания: внутри него отказ запуска стал бы исходом шага, а
        # «каталога скриптов нет» — отказ операции (развёртывание не начиналось)
        if self._scripts is None or not self._host.exists(self._scripts.rstrip("/")):
            raise ApiError("unavailable", {"why": "scripts"})
        folder = self._scripts
        return Started(self._jobs.start(JOB, lambda: self._work(folder)))

    def result(self, job: JobId) -> Provisioned:
        done = self._jobs.result(job, JOB)
        if isinstance(done.data, Provisioned):
            return done.data
        # работа не дошла до своего исхода (сбой кода): шаг не назван, исход — задания
        ran = done.ran
        return Provisioned(None, Ran(ran.end, how="done" if ran.end == "ok" else None, why=ran.why, text=ran.text))

    def _work(self, folder: str) -> Outcome[Provisioned]:
        listed = self._step(["systemctl", "list-unit-files", RESOLVER_UNIT], UNIT_S)
        if isinstance(listed, Ran):
            return _end("unit", listed)
        steps: list[tuple[ProvStep, list[str], Mapping[str, str]]] = []
        # код 0 и имя в выводе — юнит есть; иной код — systemd такого не знает
        if listed.code != 0 or RESOLVER_UNIT not in listed.out:
            steps.append(("apt", ["apt-get", "install", "-y", "--no-install-recommends", RESOLVER_PACKAGE], APT_ENV))
        steps += [("host", [folder + HOST_SCRIPT, "--apply"], {}),
                  ("pin", [folder + HOST_SCRIPT, "--install-unit"], {}),
                  ("link", [folder + LINK_SCRIPT, "--apply"], {})]
        last: Step = scriptout.ok("done")
        for name, argv, env in steps:
            done = self._step(argv, STEP_S, env)
            if isinstance(done, Ran):
                return _end(name, done)
            text = (done.out + done.err).strip()
            if done.code != 0:
                why: Why = "pkg_install" if name == "apt" else scriptout.why_of(text, where=argv[0].rsplit("/", 1)[-1])
                return _end(name, scriptout.refused(why, text=text))
            last = scriptout.ok("done", warns=scriptout.warns_of(text, where=argv[0].rsplit("/", 1)[-1]), text=text)
        return Outcome(_job(last), Provisioned(None, last))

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


def _end(step: ProvStep, ran: Step) -> Outcome[Provisioned]:
    """Остановилось на шаге `step` с исходом `ran`."""
    return Outcome(_job(ran), Provisioned(step, ran))


def _job(ran: Step) -> Ran[JobHow]:
    """Исход задания — исход шага, на котором оно кончилось."""
    return Ran(ran.end, how="done" if ran.end == "ok" else None, why=ran.why, warns=ran.warns, text=ran.text)
