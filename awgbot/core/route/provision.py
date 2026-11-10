"""provision.py — развёртывание обвязки условной маршрутизации одним заданием.

Шаги идут подряд, как прежде шли у агента, и каждый — со своим сроком:

    unit   есть ли у systemd юнит резолвера (`systemctl list-unit-files dnsmasq.service`)
    apt    юнита нет — пакет резолвера (`apt-get install`): пакет dnsmasq-base даёт
           только программу, а обвязке нужен юнит
    host   обвязка хоста (`routing-host-setup.sh --apply`)
    pin    её закрепление от перезагрузки (`--install-unit`)
    link   линк до шлюза (`routing-link-setup.sh --apply`)

Вместе это до сорока минут — в класс операции не укладывается: задание
(`routeprov`), итог — чтением `job.wait`. Шаг отказал — следующие не идут:
обвязка, развёрнутая наполовину, выглядит рабочей. Итог отказа называет шаг
(`how`: «<шаг> rc N», «<шаг> timeout», «<шаг> <имя отказа хоста> <причина>») и
несёт последние строки его вывода; итог успеха — вывод последнего шага.

Скрипты читают настройки установки сами; окружение — только хоста (свой
`PATH`, локаль `C`): от запускающего им ничего не достаётся. Вывод чистится от
ключей — скрипт линка печатает строки конфига, когда программа их не приняла.
"""
from __future__ import annotations

from typing import Final, Mapping, Sequence

from awgbot.core.job.model import Started
from awgbot.core.link.model import OUT_MAX, Script
from awgbot.core.os.host import Done, Host, scrub
from awgbot.core.os.jobs import Jobs
from awgbot.proto.errors import ApiError

JOB: Final = "routeprov"
HOST_SCRIPT: Final = "routing-host-setup.sh"
LINK_SCRIPT: Final = "routing-link-setup.sh"
RESOLVER_UNIT: Final = "dnsmasq.service"
RESOLVER_PACKAGE: Final = "dnsmasq"
UNIT_S: Final = 30.0                     # вопрос systemd о файле юнита
STEP_S: Final = 600.0                    # пакет и каждый прогон скрипта — прежние сроки агента
TOTAL_S: Final = UNIT_S + 4 * STEP_S     # все шаги подряд: столько (и запас) ждёт итога вызывающий
TAIL_LINES: Final = 6                    # строк вывода отказавшего шага в итоге
APT_ENV: Final = {"DEBIAN_FRONTEND": "noninteractive"}   # без терминала вопрос пакета повесил бы шаг до срока


class Provision:
    def __init__(self, host: Host, jobs: Jobs, scripts: str | None) -> None:
        """`scripts` — каталог скриптов поставки (с косой чертой на конце); нет —
        развёртывать нечем."""
        self._host: Final = host
        self._jobs: Final = jobs
        self._scripts: Final = scripts

    def start(self) -> Started:
        if self._scripts is None:
            raise ApiError("unavailable", {"why": "scripts"})
        folder = self._scripts
        return Started(self._jobs.start(JOB, lambda: self._work(folder)))

    def _work(self, folder: str) -> Script:
        listed = self._step("unit", ["systemctl", "list-unit-files", RESOLVER_UNIT], UNIT_S)
        if isinstance(listed, Script):
            return listed
        steps: list[tuple[str, list[str], Mapping[str, str]]] = []
        # код 0 и имя в выводе — юнит есть; иной код — systemd такого не знает
        if listed.code != 0 or RESOLVER_UNIT not in listed.out:
            steps.append(("apt", ["apt-get", "install", "-y", "--no-install-recommends", RESOLVER_PACKAGE], APT_ENV))
        steps += [("host", [folder + HOST_SCRIPT, "--apply"], {}),
                  ("pin", [folder + HOST_SCRIPT, "--install-unit"], {}),
                  ("link", [folder + LINK_SCRIPT, "--apply"], {})]
        out = ""
        for name, argv, env in steps:
            done = self._step(name, argv, STEP_S, env)
            if isinstance(done, Script):
                return done
            # чистка — до обрезки: кусок ключа на границе хвоста уже не узнать
            out = scrub((done.out + done.err).strip())
            if done.code != 0:
                return Script(False, f"{name} rc {done.code}", _tail(out))
        return Script(True, "", out[-OUT_MAX:])

    def _step(self, name: str, argv: Sequence[str], timeout: float, env: Mapping[str, str] | None = None) -> Done | Script:
        """Запуск шага: итог программы (код — любой, судит вызывающий) либо готовый
        итог отказа — не уложилась в срок, нет на хосте, не запустилась."""
        try:
            return self._host.run(list(argv), timeout=timeout, env=env or {}, ok=range(256))
        except ApiError as e:
            if e.name == "failed" and e.data.get("why") == "timeout":
                return Script(False, f"{name} timeout", _tail(scrub(str(e.data.get("tail") or ""))))
            # слово errno, если хост его назвал: текст ОС несёт путь, а путям в итоге не место
            word = str(e.data.get("os") or e.data.get("why") or "")
            return Script(False, " ".join(w for w in (name, e.name, word) if w)[:64], "")


def _tail(text: str) -> str:
    return "\n".join(text.strip().splitlines()[-TAIL_LINES:])[-OUT_MAX:]
