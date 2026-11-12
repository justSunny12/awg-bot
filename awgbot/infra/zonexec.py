"""zonexec.py — команды гостевого экземпляра в его сетевой зоне: один исполнитель
с закрытым перечнем программ.

Гостевой экземпляр (резерв: приложение второй стороны в гостевой зоне) исполняет
свои команды сам — внутри сетевого пространства зоны, с двумя сетевыми
привилегиями (CAP_NET_ADMIN, CAP_NET_RAW) и в песочнице своего юнита. В службу
хоста он не ходит намеренно: он несёт чужие данные и токен, и канал из зоны к
процессу с правами root на хосте ослабил бы изоляцию зоны сильнее, чем его
собственные команды в ней. Поэтому здесь граница, а не временный долг: всё, что
гость запускает, проходит через `run` — и только программы перечня `PROGRAMS`, и
только в гостевом экземпляре. На хосте эти пути не исполняются (там программы
запускает служба хоста), и случайный вызов отказывает, а не запускает программу.

Гость работает не от root: программы перечня обходятся двумя сетевыми
привилегиями, а то, что требует root (`awg-quick strip` перезапускает себя
через sudo), делается кодом — срез конфига клона (`infra/awg/quickstrip.py`).
Чтение и запись файлов зоны идут кодом, без программ (`infra/awg/seam.py`);
перезапуск резолвера зоны делает сам systemd по изменению файла списков (юнит
наблюдения за путём, `install/reserve-zone-setup.sh`) — `systemctl` гостю не
нужен, и сокеты systemd его юниту закрыты.

Кто зовёт `run` — закрытый перечень модулей (сторож `tests/unit/test_arch_processes.py`):
новый вызывающий — правка перечня, а не ещё один запуск в стороне.
"""
from __future__ import annotations

import subprocess
from dataclasses import dataclass
from typing import Callable, Optional, Sequence

from awgbot.common import config


def _awg(args: list[str]) -> bool:
    return bool(args) and args[0] in ("show", "set", "setconf", "syncconf", "pubkey")


def _iptables(args: list[str]) -> bool:
    # только `-w <секунды> -S FORWARD` и `-w <секунды> -D FORWARD …`: прочесть цепочку и снять своё прежнее
    return len(args) >= 4 and args[0] == "-w" and args[2] in ("-S", "-D") and args[3] == "FORWARD"


def _dnsmasq(args: list[str]) -> bool:
    return (len(args) == 1 and args[0] == "--version") or (
        len(args) == 2 and args[0] == "--test" and args[1].startswith("--conf-file="))


def _any(args: list[str]) -> bool:
    return True


# программа → (зачем она гостю, какие аргументы ей можно)
PROGRAMS: dict[str, tuple[str, Callable[[list[str]], bool]]] = {
    "awg": ("пиры и состояние своих клонов: show, set, setconf, syncconf; pubkey — ключ из закрытого через stdin",
            _awg),
    "ip": ("адреса, ссылки, правила и маршруты в пространстве зоны (политика транзита, второй адрес клона, "
           "его перезапуск, факты обвязки)", _any),
    "nft": ("таблицы зоны: блокировки, транзит, адреса в туннеле, учёт РФ-трафика", _any),
    "iptables": ("только снятие прежних правил блокировок зоны (чтение цепочки FORWARD и -D)", _iptables),
    "ping": ("пинг шлюза по линку (ICMP требует CAP_NET_RAW)", _any),
    "dnsmasq": ("только --version (факты обвязки) и --test конфига списков резолвера зоны", _dnsmasq),
}


class Refused(RuntimeError):
    """Запуск отказан до обращения к системе: процесс — не гостевой экземпляр,
    программы нет в перечне или ей не те аргументы. Не ловится вызывающими
    как отказ программы — это ошибка кода, а не состояние зоны."""


class Timeout(Exception):
    """Программа не уложилась в срок (процесс остановлен)."""


@dataclass(frozen=True)
class Errors:
    """Перевод отказов в ошибки слоя вызывающего: программы нет, срок вышел,
    код возврата не 0 при `check` (слова — его прежние)."""
    missing: Callable[[list[str], OSError], Exception]
    timeout: Callable[[list[str]], Exception]
    failed: Callable[[list[str], str], Exception]


def _prog(args: list[str]) -> str:
    """Имя программы для строки отказа (перечня аргументов нет — «—»)."""
    return str(args[0]) if args else "—"


def _admit(args: list[str]) -> None:
    if not config.GUEST:
        raise Refused(f"команды зоны исполняет только гостевой экземпляр: {_prog(args)}")
    entry = PROGRAMS.get(args[0]) if args else None
    if entry is None:
        raise Refused(f"программы нет в перечне зоны: {_prog(args)}")
    if not entry[1](args[1:]):
        raise Refused(f"{args[0]}: аргументы вне перечня зоны")


def _spawn(args: list[str], *, input: Optional[bytes], timeout: float) -> subprocess.CompletedProcess[bytes]:
    """Запуск — единственное место гостя, где создаётся процесс."""
    return subprocess.run(args, input=input, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)


def run(argv: Sequence[str], *, timeout: float, stdin: Optional[bytes] = None, check: bool = False,
        errors: Optional[Errors] = None) -> subprocess.CompletedProcess[bytes]:
    """Программа зоны: вывод и код возврата. Без `errors` отказы — как есть:
    `FileNotFoundError` (программы нет) и `Timeout`; с `errors` — ошибки слоя
    вызывающего, и при `check` ненулевой код — тоже (со словами stderr)."""
    args = list(argv)
    _admit(args)
    try:
        proc = _spawn(args, input=stdin, timeout=timeout)
    except FileNotFoundError as e:
        if errors is None:
            raise
        raise errors.missing(args, e) from None
    except subprocess.TimeoutExpired:
        if errors is None:
            raise Timeout(f"{args[0]}: не уложилась в {timeout} с") from None
        raise errors.timeout(args) from None
    if check and errors is not None and proc.returncode != 0:
        raise errors.failed(args, proc.stderr.decode(errors="replace").strip())
    return proc
