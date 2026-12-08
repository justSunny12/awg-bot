"""main.py — процесс службы хоста: `python -m awgbot core` (юнит `awg-core.service`, root).

Где что лежит, говорит юнит окружением — конфигурацию других частей служба хоста не
читает:
    AWG_CORE_SOCK          сокет операций                         /run/awg-core/core.sock
    AWG_CORE_STATE         каталог состояния службы хоста         /var/lib/awg-core
    AWG_CORE_SCRIPTS       каталог скриптов поставки              /opt/awg-bot/install/
    AWG_CORE_AWG_DIR       каталог конфигов AWG                   /etc/amnezia/amneziawg
    AWG_CORE_DNSMASQ_CONF  файл списков доменов резолвера пользователей  /etc/dnsmasq.d/awgbot-routing.conf
    AWG_CORE_DNSMASQ_UNIT  служба резолвера пользователей         dnsmasq
    AWG_CORE_AWG_BOT       установщик поставки                    /usr/local/bin/awg-bot
    AWG_CORE_AGENT_CONF    каталог настроек части агента          /etc/awg-bot/agent
    AWG_CORE_AGENT_DATA    каталог данных части агента            /var/lib/awg-bot
    AWG_CORE_BOT_CONF      каталог части бота                     /etc/awg-bot/bot
    AWG_CORE_AGENT_UID     пользователь агента                    uid пользователя awg-agent
    AWG_CORE_SOCK_GID      группа файла сокета и его каталога     основная группа пользователя агента
    AWG_CORE_ROLE          роль хоста: server | gateway           (обязательна)
    AWG_CORE_ROOT          корень хоста (стенды и тесты)          /
    AWG_CORE_TIME_SCALE    множитель сроков (стенды и тесты)      1
    AWG_CORE_KEYS          ключи подписи выпусков (стенды и тесты, только при подставном корне)
                                                                  ключи поставки, `awgbot/core/keys/`
Пользователь агента — не root: root на сокете — терминал (класс `cli`). Пользователя агента
на хосте нет и uid не назван — класса `agent` нет, служба хоста отвечает только терминалу.
Файл сокета и его каталог — в основной группе пользователя агента (как сокет агента — в группе
бота): без неё агент до сокета не дотянется; пользователя агента нет в учётных записях и группа
не названа — группа процесса.
Роль хоста умолчания не имеет: служба хоста сервера ведёт конфиг интерфейса сервера своей
моделью и пересобирает его, а у шлюза в том же каталоге — аплинк, который так пересобирать
нельзя; роль, угаданная неверно, переписала бы конфиг шлюза, поэтому без неё служба хоста
не поднимается (код 2). Роль решает и перечень операций: у службы хоста шлюза операций
сервера нет вовсе, и наоборот (`dispatch.assemble`).

`AWG_CORE_ROOT`, `AWG_CORE_TIME_SCALE` и `AWG_CORE_KEYS` — для стендов и тестов, юнит
установки их не задаёт. Корень хоста — каталог, под которым служба хоста видит хост: файлы,
`/proc`, `/sys`, `/etc`, `/lib/modules` и системные каталоги программ (программа ищется только
в них, под корнем, а не по `PATH`); все пути окружения выше — пути хоста под этим корнем.
Множитель сроков (от 0.01 до 1) укорачивает сроки программ и ожидания модулей: стенд
проверяет срок, не прождав его целиком. Ключи подписи выпусков на настоящем хосте — только
ключи самой поставки: каталог ключей, названный окружением при корне `/` (и при корне, который
есть `/` под другим именем), дал бы тому, кто
пишет окружение юнита, ставить выпуски своей подписью, — такая настройка — отказ старта
(код 2); при подставном корне каталог — путь хоста под ним (тестовые ключи стенда). Все три
читаются один раз — здесь.

Порядок старта: отпечаток поставки (до всего — по нему сверяется привет), каталог
принятого состояния, ограждающие ресурсы из него на хост, сокет, отложенные шаги модулей,
такт сверки. Остановка по SIGTERM и SIGINT: сначала длинные чтения (ожидание правки конфига,
ожидание итога задания) отвечают сразу, как по истечении срока, и приём заданий закрыт — у
остановленного агента такое чтение висит всегда, и ждать его срок на каждом обновлении незачем;
затем закрыт приём (новому соединению — отказ транспорта), начатые операции дожидаются своего срока (не дольше самого длинного вызова и
`STOP_GRACE_S` сверх него), идущие задания — своего конца (у каждого свой предел; строка журнала
раз в 30 с), затем модули сохраняют напоследок. Задание, оборванное посреди шага (пакет, скрипт
поставки), оставило бы хост наполовину переделанным; поэтому юнит шлёт сигнал только главному
процессу (`KillMode=mixed`: программы заданий его не получают) и ждёт остановки до 45 минут.

Коды выхода: 0 — остановлен по сигналу; 1 — не поднялся (причина строкой в журнале);
2 — окружение задано неверно.
"""
from __future__ import annotations

import asyncio
import functools
import logging
import math
import os
import pwd
import re
import signal
import stat
import sys
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Mapping

from awgbot.common import log as reqlog
from awgbot.common import timeouts
from awgbot.core import dispatch, server, tick
from awgbot.core.desired import Desired
from awgbot.core.os import applylock
from awgbot.core.os.base import ROLES, Base, Paths, Role
from awgbot.core.os.fileops import under
from awgbot.core.os.host import LinuxHost
from awgbot.core.os.jobs import Jobs
from awgbot.core.os.programs import LAN_HELPERS
from awgbot.proto import hello
from awgbot.proto.errors import ApiError
from awgbot.proto.transport.local import UnixServer

log = logging.getLogger("awgbot.core")
_UNIT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.@-]{0,63}")       # имя службы systemd
AGENT_USER = "awg-agent"
SCALE_MIN = 0.01                                                  # множитель сроков: не меньше, иначе сроки — доли мс
# с сверх самого длинного вызова: начатое исполнение доходит до конца (ответа не будет — канал уже закрыт)
STOP_GRACE_S = 5.0


@dataclass(frozen=True)
class Settings:
    sock: str
    agent_uid: int | None
    sock_gid: int | None
    paths: Paths
    role: Role
    root: str = "/"
    scale: float = 1.0


def _full(key: str, value: str) -> str:
    if not value.startswith("/") or os.path.normpath(value) != value.rstrip("/") or "\0" in value:
        raise ValueError(f"{key}: нужен полный путь, а не {value!r}")
    return value


def settings(env: Mapping[str, str]) -> Settings:
    """Окружение юнита → настройки процесса; негодное значение — `ValueError`."""
    d = Paths()

    def path(key: str, default: str) -> str:
        return _full(key, env.get(key, default))

    def number(key: str) -> int | None:
        raw = env.get(key)
        if raw is None:
            return None
        if not (raw.isascii() and raw.isdigit()) or len(raw) > 10:
            raise ValueError(f"{key}: нужно число, а не {raw!r}")
        return int(raw)

    def name(key: str, default: str, form: re.Pattern[str], what: str) -> str:
        value = env.get(key, default)
        if form.fullmatch(value) is None:
            raise ValueError(f"{key}: нужно имя {what}, а не {value!r}")
        return value

    root = _root(env.get("AWG_CORE_ROOT", "/"))
    scripts = path("AWG_CORE_SCRIPTS", d.scripts or "/opt/awg-bot/install/")
    uid, agent_gid = _agent(number("AWG_CORE_AGENT_UID"))
    if uid == 0:
        raise ValueError("AWG_CORE_AGENT_UID: агент не работает от root — root на сокете службы хоста терминал")
    paths = Paths(state=Path(path("AWG_CORE_STATE", str(d.state))),
                  scripts=scripts if scripts.endswith("/") else scripts + "/",
                  awg_dir=path("AWG_CORE_AWG_DIR", d.awg_dir),
                  dnsmasq_conf=path("AWG_CORE_DNSMASQ_CONF", d.dnsmasq_conf),
                  dnsmasq_unit=name("AWG_CORE_DNSMASQ_UNIT", d.dnsmasq_unit, _UNIT_NAME, "службы"),
                  awg_bot=path("AWG_CORE_AWG_BOT", d.awg_bot).rstrip("/"),
                  agent_conf=path("AWG_CORE_AGENT_CONF", d.agent_conf).rstrip("/"),
                  agent_data=path("AWG_CORE_AGENT_DATA", d.agent_data).rstrip("/"),
                  bot_conf=path("AWG_CORE_BOT_CONF", d.bot_conf).rstrip("/"))
    sock = path("AWG_CORE_SOCK", "/run/awg-core/core.sock")
    paths = replace(paths, keys_dir=_keys(env.get("AWG_CORE_KEYS"), root))
    gid = number("AWG_CORE_SOCK_GID")
    return Settings(sock=sock, agent_uid=uid, sock_gid=agent_gid if gid is None else gid, paths=paths,
                    role=_role(env.get("AWG_CORE_ROLE")), root=root, scale=_scale(env.get("AWG_CORE_TIME_SCALE")))


def _role(raw: str | None) -> Role:
    for role in ROLES:
        if raw == role:
            return role
    if raw is None:
        raise ValueError(f"AWG_CORE_ROLE: нужна роль хоста ({' или '.join(ROLES)}), а она не задана")
    raise ValueError(f"AWG_CORE_ROLE: нужна роль хоста ({' или '.join(ROLES)}), а не {raw!r}")


def _keys(raw: str | None, root: str) -> Path | None:
    """Каталог ключей подписи выпусков (путь хоста) — только при подставном корне; при
    корне `/` ключи — только поставки, а названный каталог — `ValueError`."""
    if raw is None:
        return None
    if root == "/":
        raise ValueError("AWG_CORE_KEYS: ключи подписи на хосте — только ключи поставки, каталог задают только "
                         "стенду с подставным корнем (AWG_CORE_ROOT)")
    return Path(_full("AWG_CORE_KEYS", raw).rstrip("/") or "/")


def _root(value: str) -> str:
    """Корень хоста: `/` либо полный путь существующего каталога (без косой черты на конце).
    Каталог, который и есть `/` под другим именем (ссылка на него, его привязка), — это `/`:
    сравнивается устройство и узел, а не строка, иначе настоящий хост прошёл бы за стенд и
    принял бы настройки стенда (каталог ключей подписи)."""
    if value == "/":
        return value
    _full("AWG_CORE_ROOT", value)
    root = value.rstrip("/")
    if not os.path.isdir(root):
        raise ValueError(f"AWG_CORE_ROOT: каталога {root!r} нет")
    here, top = os.stat(root), os.stat("/")
    if (here.st_dev, here.st_ino) == (top.st_dev, top.st_ino):
        return "/"
    return root


def _scale(raw: str | None) -> float:
    if raw is None:
        return 1.0
    try:
        value = float(raw)
    except ValueError:
        value = math.nan
    if not SCALE_MIN <= value <= 1:                              # NaN сюда тоже не проходит
        raise ValueError(f"AWG_CORE_TIME_SCALE: нужно число от {SCALE_MIN} до 1, а не {raw!r}")
    return value


def _agent(uid: int | None) -> tuple[int | None, int | None]:
    """Пользователь агента: uid (названный или найденный по имени) и его основная группа; нет в
    учётных записях — `None`."""
    try:
        entry = pwd.getpwnam(AGENT_USER) if uid is None else pwd.getpwuid(uid)
    except KeyError:
        return uid, None
    return entry.pw_uid, entry.pw_gid


def configured(env: Mapping[str, str]) -> Settings:
    """Настройки процесса по окружению и проверенные каталоги, содержимому которых служба
    хоста доверяет как своему (`trusted_dir`): конфиги AWG (их директивы исполняются при
    подъёме), скрипты поставки (их она запускает от root), каталог состояния (принятые образы
    и модели с ключами), каталог ключей подписи стенда. Дальше служба хоста работает по их
    настоящим путям. Негодное — `ValueError`."""
    conf = settings(env)
    p, root = conf.paths, conf.root
    scripts = trusted_dir(p.scripts, root=root).rstrip("/") + "/" if p.scripts is not None else None
    state = Path(trusted_dir(str(p.state), root=root)) if p.state is not None else None
    keys = Path(trusted_dir(str(p.keys_dir), root=root)) if p.keys_dir is not None else None
    return replace(conf, paths=replace(p, awg_dir=trusted_dir(p.awg_dir, root=root), scripts=scripts, state=state,
                                       keys_dir=keys))


def trusted_dir(path: str, *, root: str = "/") -> str:
    """Каталог, содержимому которого служба хоста доверяет как своему (конфиги
    интерфейсов: их директивы исполняются при подъёме), обязан принадлежать
    самому процессу или root и не быть доступным на запись группе и остальным —
    как и все каталоги над ним. Иначе тот, кто может в него писать, получает
    права службы хоста. Каталога ещё нет — проверять нечего: появится — проверит
    следующий старт. Не так — `ValueError`.

    Проверяется каждое звено и названного пути, и настоящего: ссылку, лежащую в
    каталоге, куда пишет кто-то ещё, после проверки перенаправили бы. Отдаётся
    настоящий путь — по нему служба хоста и работает, а не по ссылкам; при корне хоста
    `root` — путь хоста под ним (ссылка, уводящая за корень, — `ValueError`)."""
    named = under(root, os.path.normpath(path))
    real = os.path.realpath(named)
    for start in dict.fromkeys((os.path.abspath(named), real)):
        _trusted_chain(start, leaf=start)
    if root == "/":
        return real
    top = os.path.realpath(root)
    if real != top and not real.startswith(top + "/"):
        raise ValueError(f"каталог {path}: ведёт за корень хоста")
    return real[len(top):] or "/"


def _trusted_chain(path: str, *, leaf: str) -> None:
    here = path
    while True:
        try:
            st = os.lstat(here)                  # само звено, а не то, на что оно указывает: у ссылки свой владелец
        except FileNotFoundError:
            pass
        else:
            if st.st_uid not in (0, os.geteuid()):
                raise ValueError(f"каталог {here}: чужой владелец (uid {st.st_uid})")
            # Липкий бит (/tmp) не даёт чужим менять имена, которые уже есть, — этого хватает
            # каталогам НАД нашим, но не ему самому: в нём любой завёл бы новый конфиг.
            sticky = bool(st.st_mode & 0o1000) and here != leaf
            if not stat.S_ISLNK(st.st_mode) and st.st_mode & 0o022 and not sticky:
                raise ValueError(f"каталог {here}: доступен на запись группе или остальным")
        parent = os.path.dirname(here)
        if parent == here:
            return
        here = parent


def base_of(conf: Settings) -> Base:
    """Общее модулей службы хоста сервера: хост под корнем, реестр заданий, принятые образы в
    каталоге состояния, замок обвязки шлюза."""
    paths = conf.paths
    assert paths.state is not None
    desired = Desired(Path(under(conf.root, str(paths.state))) / "desired")
    desired.open()
    host = LinuxHost(root=conf.root, scale=conf.scale, scripts=(paths.scripts,) if paths.scripts else (),
                     helpers=(*LAN_HELPERS, paths.awg_bot))
    return Base(host, Jobs(), desired, applylock.ApplyLock(under(conf.root, applylock.PATH)), paths,
                scale=conf.scale, role=conf.role, root=conf.root)


def core_of(conf: Settings) -> dispatch.Core:
    """Служба хоста по настройкам процесса: все модули над общим, без сокета."""
    return server.build(base_of(conf))


def assemble(env: Mapping[str, str]) -> dispatch.Core:
    """Служба хоста по окружению — та же сборка, что у процесса, только без сокета, шагов
    старта и такта: вход стендов и тестов (диспетчер — `Core.dispatcher`). Негодное
    окружение — `ValueError`."""
    return core_of(configured(env))


async def serve(conf: Settings, stop: asyncio.Event) -> None:
    """Поднять службу хоста и держать до `stop`."""
    await asyncio.to_thread(hello.fingerprint)                   # до первого соединения и не в цикле событий
    base = await asyncio.to_thread(base_of, conf)
    core = await asyncio.to_thread(server.build, base)
    try:
        await asyncio.to_thread(core.restore)                    # ограждающие ресурсы — до первой операции
    except ApiError as e:                                        # отказ хоста — строкой: трасса о нём ничего не скажет
        log.error("принятое состояние на хост не встало (%s %r) — вернёт такт", e.name, e.data)
    except Exception:                                            # noqa: BLE001 — служба хоста нужна и без них: такт вернёт
        log.exception("принятое состояние на хост не встало — вернёт такт")
    if conf.agent_uid is None:
        log.warning("пользователя агента %s нет: операции открыты только терминалу и процессу открытия", AGENT_USER)
    unit = functools.partial(dispatch.unit_of, root=conf.root)
    listener = UnixServer(under(conf.root, conf.sock), core.dispatcher, part="core",
                          classify=dispatch.classify(conf.agent_uid, unit=unit), shares=dispatch.SHARES,
                          mode=0o660, group=conf.sock_gid)
    await listener.start()
    log.info("служба хоста слушает %s", conf.sock)
    ticking = asyncio.ensure_future(_then_tick(core, stop))
    try:
        await stop.wait()
    finally:
        # до закрытия приёма: закрытие ждёт начатые исполнения, а длинное чтение без побудки
        # держало бы его до своего срока; приём заданий — не в цикле событий: замок реестра может
        # держать вход задания, который ждёт замок установщика до `LOCK_WAIT_S`
        base.halt.set()
        await asyncio.to_thread(base.jobs.close)
        await listener.close(timeouts.LOCAL_CALL_MAX + STOP_GRACE_S)
        await asyncio.gather(ticking, return_exceptions=True)
        await asyncio.to_thread(base.jobs.drain)                 # своего срока нет: предел — у каждого задания
        try:
            await asyncio.to_thread(core.stop)                   # что модули сохраняют напоследок
        except Exception:                                        # noqa: BLE001 — остановку это не держит
            log.exception("сохранение при остановке не удалось")
        log.info("служба хоста остановлена")


async def _then_tick(core: dispatch.Core, stop: asyncio.Event) -> None:
    """Сначала — то, что отложено до открытия сокета (уборка, долгие шаги модулей), затем
    такт сверки. Отказ отложенного такту не мешает: такт повторит."""
    try:
        await asyncio.to_thread(core.settle)
    except ApiError as e:
        log.error("после старта: отказ (%s %r) — вернёт такт", e.name, e.data)
    except Exception:                                            # noqa: BLE001 — такт обязан пойти
        log.exception("после старта: сбой")
    await tick.run(core.check, stop)


async def _run(conf: Settings) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    await serve(conf, stop)


def main() -> int:
    handler = logging.StreamHandler(sys.stderr)
    handler.addFilter(reqlog.RequestFilter())
    handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s%(req)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    try:
        conf = configured(os.environ)
    except ValueError as e:
        print(f"[awg-core] {e}", file=sys.stderr)
        return 2
    try:
        asyncio.run(_run(conf))
    except OSError as e:
        print(f"[awg-core] не поднялся: {e}", file=sys.stderr)
        return 1
    return 0
