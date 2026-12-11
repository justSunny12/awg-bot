"""Догадки тестов модуля `lan` — всё, чего договор не называет, а тестам нужно, в одном месте.

Договор называет пути помощников, каталог фидов и файлы, которые помощник читает, «закрытым
службы хоста». Тесты поэтому кладут подставных помощников по их нынешним путям и сверяют исход
задания (`job.wait`), отказ операции и данные исхода чтениями модуля.

Догадки (сверить на стыке):
- помощники — `/usr/local/sbin/awg-lan-lists.sh`, `awg-lan-domain.sh`, `awg-lan-services.sh`
  (их кладёт скрипт обвязки шлюза; `routing-gw-setup.sh`, переменные `LAN_LISTS`, `LAN_DOMAIN`,
  `LAN_SERVICES`); помощник отвечает по правилам подставной системы (`prog` — имя файла);
- итог помощника списков — `/var/lib/awg-gw/lists.status` строками `updated_at=`, `domains=`,
  `nets=`, `rc=`, `source=`; каталог фидов — `/var/lib/awg-gw/feed`;
- свои списки — файлы своего резолвера `/etc/awg-gw/dns/conf.d/awg-gw-vpn-user.conf` и `awg-gw-ru-user.conf`
  (отпечаток `domain_print` — sha256 обоих по порядку, разделитель `\0`, «-» на месте нет/не прочитан);
- строки помощника своих списков о доменах — нынешние: `<домен>: добавлен`,
  `убран`, `уже в списке`, `в списках нет`, `не похоже на домен, пропущен`, `это адрес самого
  сервера AWG`; `свои списки: N в туннель, M напрямую`; `  <домен> → N адрес(а) в наборе …`;
  `свои списки без изменений`; список целиком — строки `vpn <домен>` / `ru <домен>`;
- причина отказа помощника — строкой `ОШИБКА[код]: …` в stderr (форма скриптов поставки).
"""
from __future__ import annotations

from typing import Any

SBIN = "/usr/local/sbin"
LISTS = "awg-lan-lists.sh"
DOMAIN = "awg-lan-domain.sh"
SERVICES = "awg-lan-services.sh"
HELPERS = (LISTS, DOMAIN, SERVICES)
STATUS = "/var/lib/awg-gw/lists.status"
FEEDS = "/var/lib/awg-gw/feed"
DNSMASQ_D = "/etc/awg-gw/dns/conf.d"
OWN_VPN = "awg-gw-vpn-user.conf"          # свои списки резолвера: «в туннель» и «напрямую»
OWN_RU = "awg-gw-ru-user.conf"


def install(system: Any, *names: str) -> None:
    """Подставные помощники локальной сети на их местах (без правил — код 0, вывода нет)."""
    for name in names or HELPERS:
        system.program_at(f"{SBIN}/{name}")


def answer(system: Any, name: str, out: str = "", err: str = "", code: int = 0, **kw: Any) -> None:
    system.program(name, out=out, err=err, code=code, install=False, **kw)


def wait_job(agent: Any, job: str, kind: str, ceiling_s: int) -> Any:
    """Исход задания через `job.wait` (по `WAIT_MAX` за вызов, всего — потолок задания)."""
    from awgbot.core.job.model import WAIT_MAX
    for _ in range(ceiling_s // WAIT_MAX + 2):
        got = agent.call("job.wait", id=job, seconds=WAIT_MAX)
        if got.ran is not None:
            assert got.kind == kind and got.id == job, got
            return got.ran
    raise AssertionError(f"задание {job} ({kind}) не кончилось за {ceiling_s} с")
