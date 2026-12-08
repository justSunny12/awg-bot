"""
tools/restore.py — `awg-bot restore <файл>`: восстановление сервера из резервной копии с терминала.

  <файл>   шифрованная резервная копия сервера AWG (.tgz.enc)

Ключевая фраза копии вводится без эха (пусто — фраза, заданная на этом сервере); затем
план восстановления и подтверждение словом restore. Агент осматривает копию и запускает
сценарий восстановления; имя его юнита — единственная строка вывода (слова — в stderr).
Коды: 0 — запущено; 1 — отказ или отменено, ничего не изменилось; 3 — агент не отвечает или
останавливается, ничего не тронуто; 4 — запрос запуска ушёл, а внятного отказа нет: исход неизвестен.
"""
from __future__ import annotations

# Команда базу и файлы агента не открывает: копию она открывает сама (root, без следования ссылке) и
# отдаёт агенту дескриптором, а фразу — параметром вызова; в argv, окружении и выводе фразы нет. Путь
# один с чатом: `backups.inspect` → `restore_ready` → `restore`, терминал агент узнаёт по актору.

import hashlib
import os
import re
import signal
import stat
import sys
from datetime import datetime, tzinfo
from typing import Any, Final, Iterator, cast
from contextlib import contextmanager

from awgbot.agent.backups import api as backups_api
from awgbot.agent.backups.model import COPY_IN_MAX, Inspection
from awgbot.proto.client import remote
from awgbot.proto.errors import RemoteError
from awgbot.proto.transport.base import Caller
from awgbot.proto.types import Fd
from awgbot.render.moment import fmt_dt_ui
from awgbot.render.restore import UNKNOWN_LAUNCH, inspect_why, plan_lines
from tools import adapter, agentcli

USAGE: Final = "usage: awg-bot restore <файл резервной копии>"
WORD: Final = "restore"
NAME_MAX: Final = 255
RC_UNKNOWN: Final = 4                            # запрос запуска ушёл, ответа нет
FP_LEN: Final = 12                               # отпечаток копии — как у агента: начало sha256
_CTRL: Final = re.compile(r"[\x00-\x1f\x7f]+")

ASK_PHRASE: Final = "Ключевая фраза резервной копии (ввод не отображается; пусто — фраза, заданная на этом сервере):"
CONFIRM: Final = f"На время восстановления службы остановятся. Набери {WORD}, чтобы начать:"
NO_TTY: Final = ("восстановление запускается только в терминале — запусти в SSH-сессии: "
                 "sudo awg-bot restore <файл>")
ABSENT: Final = f"агент не принимает команды — подними его: systemctl start {agentcli.SERVICE}"
CANCELLED: Final = "восстановление отменено — ничего не изменилось"
STARTED: Final = "Восстановление запущено — службы остановятся и поднимутся сами"


class Interrupted(Exception):
    """Сигнал завершения (SIGHUP, SIGTERM, SIGINT) посреди команды."""


class Signals:
    """Сигналы завершения команды: исключением `Interrupted` — чтобы отложенная копия не осталась на диске;
    на время запуска (`held`) — запоминаются: от отправки запроса запуска до имени юнита обрыв сделал бы
    исход неизвестным там, где ответ вот-вот придёт."""

    def __init__(self) -> None:
        self.held = False
        self.got: int | None = None

    def stop(self, n: int, _f: object) -> None:
        if self.held:
            self.got = n
            return
        raise Interrupted

    @contextmanager
    def hold(self) -> Iterator[None]:
        self.held = True
        try:
            yield
        finally:
            self.held = False


class NotCopyFile(Exception):
    """Файл копии не открыт как обычный файл: слова — в `args[0]`."""


def open_copy(path: str) -> int:
    """Файл копии на чтение — без следования ссылке и только обычным файлом (канал не держит команду).
    Иначе — `NotCopyFile`: до агента дело не доходит."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except FileNotFoundError:
        raise NotCopyFile(f"{path}: файла нет") from None
    except OSError as e:
        if os.path.islink(path):
            raise NotCopyFile(f"{path}: это ссылка — укажи сам файл резервной копии") from None
        raise NotCopyFile(f"{path}: файл не открылся ({e.strerror or e.errno})") from None
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode):
        os.close(fd)
        raise NotCopyFile(f"{path}: не обычный файл — укажи сам файл резервной копии")
    if st.st_size > COPY_IN_MAX:
        os.close(fd)
        raise NotCopyFile(f"{path}: {inspect_why('too_big')}")
    return fd


def fingerprint(fd: int) -> str:
    """Отпечаток файла, как его считает агент: под ним копия отложена — и убирается при обрыве, даже
    если ответ осмотра не дошёл."""
    h, off = hashlib.sha256(), 0
    while chunk := os.pread(fd, 1 << 20, off):
        h.update(chunk)
        off += len(chunk)
    return h.hexdigest()[:FP_LEN]


def quote(value: str) -> str:
    """Имя и адрес из копии — без управляющих знаков: терминал их исполнил бы."""
    return _CTRL.sub(" ", value)


@contextmanager
def signals() -> Iterator[Signals]:
    """Сигналы завершения — на время команды через `Signals`."""
    sig = Signals()
    kept = {n: signal.signal(n, sig.stop) for n in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT)}
    try:
        yield sig
    finally:
        for n, h in kept.items():
            signal.signal(n, h)


def backups(caller: Caller) -> backups_api.Api:
    """Договор модуля копий у агента — от имени терминала."""
    return cast(backups_api.Api, remote(cast("type[Any]", backups_api.Api), "backups", caller,
                                        actor=lambda: agentcli.ACTOR))


def when(created_at: str) -> str:
    """Момент копии — в поясе хоста с его меткой, год двумя цифрами; не разобран — как пришёл."""
    try:
        at = datetime.fromisoformat(created_at).astimezone()
        return fmt_dt_ui(at, cast(tzinfo, at.tzinfo), None, year=True)     # после astimezone() пояс есть всегда
    except ValueError:
        return quote(created_at) or "?"


def _words(e: RemoteError) -> str:
    """Предметная причина копий словами; не она — пусто. Хост занят (`busy{why}` без `retry`) — предметный отказ;
    `busy{retry}` — прерванный повтор своего же вызова: исход неизвестен, слов нет."""
    if e.name == "busy" and not e.data.get("retry"):
        running = e.data.get("why") == "running"       # своё восстановление уже идёт, а не хост занят
        return inspect_why("running" if running else "busy", terminal=True, quote=quote)
    return inspect_why(str(e.data.get("why") or ""), e.data, terminal=True, quote=quote) if e.name == "failed" else ""


def refused(op: str, e: RemoteError, link: Caller) -> int:
    """Отказ агента: предметная причина копий — словами, прочее — общими словами терминала; данные отказа
    пришли с провода — строка целиком без управляющих знаков."""
    words = _words(e)
    agentcli.say(quote(words or agentcli.refusal(op, e, caller=link)))
    return RC_UNKNOWN if words == UNKNOWN_LAUNCH else agentcli.RC_REFUSED


def declined(e: RemoteError) -> bool:
    """Запуск явно не принят — ничего не встало: предметный отказ копий (кроме запуска, на который служба хоста
    не ответила), хост занят (`busy{why}`), `denied`, `invalid`. Прочее (`unavailable`, срок, прерванный повтор —
    `busy{retry}`) — исход неизвестен."""
    if e.name in ("denied", "invalid"):
        return True
    words = _words(e)
    return bool(words) and words != UNKNOWN_LAUNCH


def unknown() -> int:
    """Запрос запуска ушёл, а ответа нет: «ничего не изменилось» было бы неправдой."""
    agentcli.say(UNKNOWN_LAUNCH)
    return RC_UNKNOWN


def _absent(e: agentcli.Absent) -> str:
    """Запрос к агенту не ушёл: останавливается он — общие слова об этом, иначе — как его поднять."""
    return agentcli.absent_text(e) if e.closing else ABSENT


def _drop(api: backups_api.Api, fp: str) -> None:
    """Отложенная копия с ключами на диске не задерживается; не убралась — уберёт её срок."""
    try:
        api.restore_drop(fp)
    except (agentcli.Absent, RemoteError):
        pass


def _ready(api: backups_api.Api, fp: str) -> str:
    """Что мешает запуску (код причины); пусто — ничего."""
    got = api.restore_ready(fp)
    if got.running:
        return "running"
    if not got.file:
        return "no_file"
    return "busy" if got.busy else ""


def _run(api: backups_api.Api, fd: int, path: str, tty: adapter.Tty, link: Caller, sig: Signals) -> int:
    fp = fingerprint(fd)
    try:
        return _steps(api, fd, fp, path, tty, link, sig)
    except (EOFError, KeyboardInterrupt, Interrupted):
        _drop(api, fp)
        agentcli.say("\n" + CANCELLED)
        return agentcli.RC_REFUSED
    except agentcli.Absent as e:
        _drop(api, fp)
        agentcli.say(agentcli.absent_text(e) if e.sent else _absent(e))
        return agentcli.RC_ABSENT


def _steps(api: backups_api.Api, fd: int, fp: str, path: str, tty: adapter.Tty, link: Caller, sig: Signals) -> int:
    phrase = tty.secret(ASK_PHRASE).strip() or None
    op = "backups.inspect"
    try:
        seen: Inspection = api.inspect(Fd(os.dup(fd)), os.path.basename(path)[:NAME_MAX], phrase)
    except RemoteError as e:
        return refused(op, e, link)
    except agentcli.Absent as e:
        if not e.sent:                                     # осмотр к агенту не ушёл: откладывать было нечего
            agentcli.say(_absent(e))
            return agentcli.RC_ABSENT
        raise
    try:
        # пустая строка отделяет план от вопроса: вопрос пишется в терминал сразу за выводом
        agentcli.say("\n\n".join(plan_lines(seen.plan, when(seen.created_at or seen.plan.created_at), quote=quote))
                     + "\n")
        if tty.line(CONFIRM) != WORD:
            _drop(api, fp)
            agentcli.say(CANCELLED)
            return agentcli.RC_REFUSED
        op = "backups.restore_ready"
        why = _ready(api, fp)
        if why:
            _drop(api, fp)
            agentcli.say(inspect_why(why, terminal=True, quote=quote))
            return agentcli.RC_REFUSED
    except RemoteError as e:
        _drop(api, fp)
        return refused(op, e, link)
    # сигнал между отправкой запуска и именем юнита помнится: исход решает ответ, а не обрыв
    with sig.hold():
        return _launch(api, fp, link)


def _launch(api: backups_api.Api, fp: str, link: Caller) -> int:
    """Запуск: явный отказ — копия убирается, код 1; запрос не ушёл — код 3; ушёл без внятного ответа — код 4,
    копия не трогается (юнит мог встать)."""
    try:
        unit = api.restore(fp)
    except RemoteError as e:
        if not declined(e):
            return unknown()
        _drop(api, fp)
        return refused("backups.restore", e, link)
    except agentcli.Absent as e:
        if e.sent:
            return unknown()
        agentcli.say(_absent(e))
        return agentcli.RC_ABSENT
    except (Interrupted, KeyboardInterrupt):
        return unknown()
    agentcli.say(STARTED)
    print(unit)
    return agentcli.RC_OK


def main(argv: list[str] | None = None, *, caller: agentcli.Keyed | None = None,
         tty: adapter.Tty | None = None) -> int:
    """`caller` — связь с агентом, `tty` — терминал (тесты); не названы — сокет агента и /dev/tty."""
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] in ("-h", "--help", "help"):
        agentcli.say(__doc__.strip())
        return agentcli.RC_OK
    if len(args) != 1 or not args[0] or args[0].startswith("-"):
        agentcli.say(USAGE)
        return agentcli.RC_USAGE
    term = tty if tty is not None else adapter.open_tty()
    if term is None:
        agentcli.say(NO_TTY)
        return agentcli.RC_REFUSED
    try:
        fd = open_copy(args[0])
    except NotCopyFile as e:
        agentcli.say(str(e))
        return agentcli.RC_REFUSED
    try:
        with signals() as sig:
            try:
                link = caller if caller is not None else agentcli.connect()
            except agentcli.Absent:
                agentcli.say(ABSENT)
                return agentcli.RC_ABSENT
            return _run(backups(link), fd, args[0], term, link, sig)
    except (KeyboardInterrupt, Interrupted):
        agentcli.say("\n" + CANCELLED)
        return agentcli.RC_REFUSED
    finally:
        os.close(fd)


if __name__ == "__main__":
    sys.exit(main())
