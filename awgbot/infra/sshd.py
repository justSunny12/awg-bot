"""
sshd.py — порт sshd хоста из чата (README §6b, «Изменить порт»).

Порт живёт в двух местах, и они обязаны совпадать: `network.ssh_port` в
conf/app.yaml (его фильтрует таблица nftguard) и сам sshd. Раньше второе
правили руками; теперь — обе стороны одним действием, с проверками до
рестарта и откатом файлов, если sshd новый конфиг не принял.

На хосте всё делает core (`host.*`): чтения по факту (кто слушает порт, что
слушает sshd, что он применит из конфига, чей это конфиг) и смена порта
заданием — правка файлов, проверки, перезапуск, откат. Здесь — просьба,
опрос итога задания и слова для человека; процессов и правки файлов у
агента нет.

Отказ core (недоступна, занята, программа не ответила) у чтений —
`SshdError`, а не пустой ответ: «не узнать» вызывающий не должен принять за
«sshd ничего не слушает» или «владельца у конфига нет». Гостевой экземпляр
sshd хоста не трогает и core не зовёт — тот же `SshdError`.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, TypeVar

from awgbot.common import config
from awgbot.core.host.model import OUR_HEAD, PORT_PUT_HOWS, PORT_PUT_S
from awgbot.proto.errors import RemoteError

T = TypeVar("T")

GUEST_REFUSED = "гостевой экземпляр SSH-доступом хоста не управляет"
JOB_POLL_S = 50                  # один опрос задания core (предел `job.wait`)
JOB_SLACK_S = 60                 # запас к потолку задания у core: шаг опроса, запись файлов

__all__ = ["OUR_HEAD", "GUEST_REFUSED", "SshdError", "SshdOwner", "valid_port", "port_busy", "effective_ports",
           "listening_ports", "owner", "omv_firewall_rules", "set_port"]


class SshdError(Exception):
    pass


def valid_port(port: int) -> bool:
    return 1 <= int(port) <= 65535


def _host() -> Any:
    from awgbot.infra import coreclient
    return coreclient.host()


def _refusal(what: str, e: RemoteError) -> str:
    """Отказ core словами: общее начало и, если отказала программа, её имя и хвост вывода."""
    from awgbot.infra import corewords
    text = corewords.refusal(what, e)
    cmd, tail = e.data.get("cmd"), e.data.get("tail")
    if cmd:
        text += f" — {cmd}" + (f": {tail}" if tail else "")
    return text


def _core(what: str, call: Callable[[], T]) -> T:
    """Чтение у core; отказ — `SshdError` словами. Ветка гостя — у вызывающих, до обращения."""
    try:
        return call()
    except RemoteError as e:
        raise SshdError(_refusal(what, e)) from None
    except ValueError as e:                              # аргумент не по договору — до соединения
        raise SshdError(f"{what}: {e}") from None


def port_busy(port: int) -> str:
    """Имя процесса, который слушает порт (TCP или UDP, любой адрес); сокет
    есть, а имени не видно (сокет ядра) — «?»; пусто — порт свободен. sshd на
    своём текущем порту тоже «занято»: менять на него нечего."""
    if config.GUEST:
        raise SshdError(GUEST_REFUSED)
    return str(_core("проверка порта", lambda: _host().port_busy(int(port))))


def effective_ports() -> list[int]:
    """Порты из `sshd -T` — то, что sshd реально применит из конфига."""
    if config.GUEST:
        raise SshdError(GUEST_REFUSED)
    return [int(p) for p in _core("порты sshd в конфиге", lambda: _host().sshd_effective())]


def listening_ports() -> list[int]:
    """Порты, которые sshd СЛУШАЕТ сейчас (факт, не конфиг): сокеты настоящего
    sshd (бинарь и uid 0 — имя процесса подделывается). При socket-активации
    слушает systemd — тогда `sshd -T`. Пусто — sshd не запущен; не узнать —
    `SshdError`. Конфиг может быть не применён (OMV записал, sshd не
    перезапущен; правили руками) — фильтр должен совпадать с тем, куда придёт
    пакет, поэтому первичен факт."""
    if config.GUEST:
        raise SshdError(GUEST_REFUSED)
    return [int(p) for p in _core("порты sshd", lambda: _host().sshd_listening())]


@dataclass
class SshdOwner:
    """Кто владеет sshd_config. kind: '' — никто (правит бот), 'omv' —
    openmediavault, 'generator' — иная программа (шапка «managed by / do not
    edit»). where — где менять порт человеку; port — порт по мнению
    владельца (OMV: из его базы), None — не узнать; detail — найденная строка."""
    kind: str = ""
    where: str = ""
    port: int | None = None
    detail: str = ""
    files: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.kind)


def omv_firewall_rules() -> int:
    """Сколько правил файервола задано в OMV (Сеть → Файервол): они живут в
    ip filter рядом с нашей таблицей, и drop там окончателен. Не OMV или его
    база не ответила — 0; не ответила core — `SshdError`."""
    if config.GUEST:
        raise SshdError(GUEST_REFUSED)
    return int(_core("правила файервола OMV", lambda: _host().omv_firewall_rules()))


def owner() -> SshdOwner:
    """Владелец sshd_config. OMV — есть его база и (шапка файла говорит
    «openmediavault» или база отвечает про sshd); иная программа — шапка
    файла или drop-in'а «auto-generated / managed by / do not edit».
    cloud-init (drop-in только про пароли) и пакетный conffile Debian —
    не владельцы: порт там никто не перепишет. Не узнать (core не ответила) —
    `SshdError`: «владельца нет» значило бы «порт можно менять»."""
    if config.GUEST:
        raise SshdError(GUEST_REFUSED)
    got = _core("владелец sshd_config", lambda: _host().sshd_owner())
    return SshdOwner(str(got.kind), str(got.where), None if got.port is None else int(got.port),
                     str(got.detail), [str(f) for f in got.files])


def set_port(port: int) -> list[str]:
    """Перевести sshd на порт — заданием у core: конфиги → `sshd -T` называет
    только его → рестарт → сокет слушает. Любой провал — файлы как были, sshd
    не трогали (или перезапущен обратно), SshdError с причиной. Возвращает
    строки для журнала. Итог ждём опросом `job.wait` (факта `job.done` у агента
    пока нет) не дольше потолка задания с запасом; задание core опросом не
    снимается — не дождались, значит исход неизвестен."""
    port = int(port)
    if not valid_port(port):
        raise SshdError(f"порт {port} вне диапазона 1–65535")
    if config.GUEST:
        raise SshdError(GUEST_REFUSED)
    from awgbot.infra import coreclient
    what = "смена порта sshd"
    try:
        started = _host().sshd_port_put(port)
        deadline = time.monotonic() + PORT_PUT_S + JOB_SLACK_S
        while True:
            job = coreclient.job().wait(started.job, JOB_POLL_S)
            if job.done:
                break
            if time.monotonic() >= deadline:
                raise SshdError(f"{what}: служба хоста не закончила за {PORT_PUT_S + JOB_SLACK_S} с")
    except RemoteError as e:
        if (e.name, e.data.get("why")) == ("busy", "job"):
            raise SshdError("порт sshd уже меняется — повтори позже") from None
        raise SshdError(_refusal(what, e)) from None
    except ValueError as e:                              # аргумент не по договору — до соединения
        raise SshdError(f"{what}: {e}") from None
    how, out = str(job.how), str(job.out)
    if job.ok:
        return [ln for ln in out.splitlines() if ln]
    if how in PORT_PUT_HOWS and out:                     # причина для человека — как есть
        raise SshdError(out)
    raise SshdError(f"{what}: служба хоста отказала ({', '.join(w for w in (how, out) if w)})")
