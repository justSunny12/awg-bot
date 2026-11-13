"""wg.py — аплинк этого шлюза, политика «Telegram → аплинк», маршрут по умолчанию
(интерфейс и роутер — `via`), файл статуса скрипта обвязки, подсеть пользователей,
хендшейк и состояние линка — со слов ядра через core (`iface.*`, `route.*`).

Прежде агент сам звал `awg show …` и `ip -j …`; теперь процессов у него нет.
Ответы — прежнего вида (словари, пары); отказ core для проверок на тик — не
исключение посреди тика, а значение по умолчанию (пусто, None): у
`handshake_state` это отдельный исход `unknown` («не узнать» — не «мёртв»:
разовый сбой под нагрузкой не должен решать за линк и аплинк), у `link_state` —
«не поднят» (монитор и прежде считал линк неисправным без возраста рукопожатия,
меняется только причина в тексте)."""
from __future__ import annotations

import re
import time
from typing import Callable, TypeVar

from awgbot.common import config
from awgbot.util import kvfile
from awgbot.infra import gwguard as pkg       # имена пакета — через него: их подменяют тесты, и подмена должна видеться везде
from awgbot.proto.errors import RemoteError

T = TypeVar("T")


def _iface():
    from awgbot.infra import coreclient
    return coreclient.iface()


def _route():
    from awgbot.infra import coreclient
    return coreclient.route()


def _quiet(call: Callable[[], T], default: T) -> T:
    """Чтение на тик: отказ core или аргумент не по договору — `default`.
    Ветка гостя — у вызывающих, до обращения."""
    try:
        return call()
    except (RemoteError, ValueError):
        return default


def interfaces() -> list[str]:
    """Имена интерфейсов AWG в ядре; пусто — не узнать."""
    if config.GUEST:
        return []
    return list(_quiet(lambda: _iface().names(), ()))


def _endpoint_host(iface: str) -> str:
    """Хост адреса второй стороны первого пира интерфейса, у которого он есть."""
    if config.GUEST:
        return ""
    for p in _quiet(lambda: _iface().show(iface), ()):
        if p.endpoint:
            return p.endpoint.rsplit(":", 1)[0].strip("[]")
    return ""


def peer_pubkey(iface: str) -> str:
    """Ключ первого пира интерфейса со слов ядра; пусто — пиров нет или не узнать."""
    if config.GUEST:
        return ""
    peers = _quiet(lambda: _iface().show(iface), ())
    return str(peers[0].pub) if peers else ""


def peer_state(iface: str) -> tuple[str, str, int | None] | None:
    """(ключ, адрес второй стороны «адрес:порт», момент последнего рукопожатия) единственного пира
    интерфейса одним чтением ядра; адреса ядро не знает — пусто, рукопожатия не было — нет.
    None — не узнать (интерфейса нет, core не ответил, пиров не один): не «пир мёртв»."""
    if config.GUEST:
        return None
    peers = _quiet(lambda: _iface().show(iface), None)
    if peers is None or len(peers) != 1:
        return None
    p = peers[0]
    return str(p.pub), str(p.endpoint or ""), p.handshake


def set_peer_endpoint(iface: str, pub: str, endpoint: str) -> bool:
    """Адрес второй стороны пира — на живом интерфейсе (`awg set … endpoint`)."""
    if config.GUEST:
        return False
    try:
        _iface().peer_endpoint_live(iface, pub, endpoint)
    except (RemoteError, ValueError):
        return False
    return True


def uplink_interface() -> str:
    """Туннель-аплинк к ВПС. Задан в conf — он; иначе то, что решил
    скрипт обвязки при применении (файл статуса; без лишних вопросов core на тик);
    иначе не-линк интерфейс с тем же хостом Endpoint, что у линка (тот же
    ВПС), иначе единственный не-линк интерфейс."""
    if config.GUEST:
        return ""
    if config.GW_UPLINK_IF:
        return config.GW_UPLINK_IF
    from_script = pkg.script_status().get("UPLINK_IF", "").strip()
    if from_script and re.fullmatch(r"[A-Za-z0-9_.-]{1,15}", from_script):
        return from_script
    names = [n for n in pkg.interfaces() if n not in (config.GW_LINK_IF, "awgrsv")]
    link_host = pkg._endpoint_host(config.GW_LINK_IF)
    same = [n for n in names if link_host and pkg._endpoint_host(n) == link_host]
    if len(same) == 1:
        return same[0]
    if len(names) == 1:
        return names[0]
    return ""


def uplink_pubkey() -> tuple[str, str]:
    """(интерфейс, публичный ключ) аплинка; пусто — не нашли."""
    if config.GUEST:
        return "", ""
    iface = pkg.uplink_interface()
    if not iface:
        return "", ""
    pub = _quiet(lambda: str(_iface().params(iface).pub), "")
    return iface, pub


def script_status() -> dict:
    """Что решил скрипт обвязки при последнем применении: GW_STATUS
    unmarked|confirmed|foreign|unconfirmed и ключ помеченного шлюза."""
    return kvfile.read(pkg.STATUS_FILE)


def default_route() -> dict:
    """Маршрут по умолчанию основной таблицы одним вопросом core:
    {'present': есть ли он вообще, 'dev': интерфейс, 'via': шлюз}. via — как
    VIA4 скрипта обвязки: первый шлюз, в том числе у первого nexthop, только
    IPv4; нет шлюза или он не IPv4 — пусто. Пусто во всём — не узнать."""
    if config.GUEST:
        return {"present": False, "dev": "", "via": ""}
    got = _quiet(lambda: _route().default_route(), None)
    if got is None:
        return {"present": False, "dev": "", "via": ""}
    return {"present": bool(got.present), "dev": str(got.dev or ""), "via": str(got.via or "")}


def default_route_dev() -> str:
    """Интерфейс маршрута по умолчанию основной таблицы; пусто — не узнать."""
    return pkg.default_route()["dev"]


def default_route_via() -> str:
    """Шлюз маршрута по умолчанию (IPv4, как VIA4 скрипта обвязки); пусто — нет."""
    return pkg.default_route()["via"]


def uplink_policy(uplink_if: str) -> dict:
    """{'rule': bool, 'route': bool} — есть ли правило «метка → таблица» и
    маршрут по умолчанию в аплинк в этой таблице."""
    if config.GUEST:
        return {"rule": False, "route": False}
    got = _quiet(lambda: _route().gw_policy(pkg.UPLINK_TABLE, pkg.TG_MARK, uplink_if), None)
    return {"rule": bool(got and got.rule), "route": bool(got and got.route)}


def uplink_policy_ensure(uplink_if: str) -> list[str]:
    """Перевыставить недостающее из политики (core читает ядро сам). Возвращает,
    что было восстановлено."""
    if config.GUEST:
        return []
    got = _quiet(lambda: _route().gw_policy_put(pkg.UPLINK_TABLE, pkg.TG_MARK, uplink_if), None)
    if got is None:
        return []
    return [n for n, v in (("правило по метке", got.rule), ("маршрут в аплинк", got.route)) if v]


def client_subnet() -> str:
    """Подсеть пользователей ВПС: из conf агента, иначе из юнита обвязки, куда её
    вшил бандл. Установщику спрашивать её незачем."""
    if config.GW_CLIENT_SUBNET:
        return config.GW_CLIENT_SUBNET
    return pkg.unit_env("CLIENT_SUBNET")


def handshake_age(iface: str) -> int | None:
    """Секунд с последнего хендшейка пира интерфейса; None — хендшейка не было
    или интерфейса нет."""
    state, age = pkg.handshake_state(iface)
    return age if state == "ok" else None


def handshake_state(iface: str) -> tuple[str, int | None]:
    """("ok", секунд с хендшейка) | ("never", None) — интерфейс есть, пир ни
    разу не отвечал | ("absent", None) — интерфейса нет | ("unknown", None) —
    ядро не ответило. «unknown» — не «мёртв»: разовый сбой команды под
    нагрузкой не должен решать за линк и аплинк."""
    if config.GUEST:
        return "unknown", None
    got = _quiet(lambda: _iface().handshake(iface), None)
    if got is None:
        return "unknown", None
    if not got.present:
        return "absent", None
    if got.at is None:
        return "never", None
    return "ok", max(0, int(time.time()) - int(got.at))


def link_state(iface: str) -> tuple[bool, float | None, int, int]:
    """(интерфейс поднят, возраст хендшейка в сек | None, rx, tx) — одним
    вопросом core: хендшейк и счётчики в нём же."""
    if config.GUEST:
        return False, None, 0, 0
    peers = _quiet(lambda: _iface().show(iface), None)
    if peers is None:
        return False, None, 0, 0
    ts = max((int(p.handshake or 0) for p in peers), default=0)
    age = max(0.0, time.time() - ts) if ts else None
    return True, age, sum(int(p.rx) for p in peers), sum(int(p.tx) for p in peers)


def link_restart(iface: str) -> tuple[bool, str]:
    """Интерфейс вниз и вверх по его конфигу (`iface.restart` у core): (ok, причина)."""
    if config.GUEST:
        return False, "гостевой экземпляр интерфейсами шлюза не управляет"
    try:
        _iface().restart(iface)
    except RemoteError as e:
        why = e.data.get("why") or e.data.get("tail") or ""
        return False, f"не поднялся: {e.name}{' — ' + str(why) if why else ''}"
    except ValueError as e:
        return False, str(e)
    return True, "поднят"


def link_applied_how(got: object) -> str:
    """Что сделал --link-apply: unchanged | syncconf | restarted | пусто. `got` — итог
    `link_apply` как есть: слово строки-итога отдала служба хоста (`Ran.how`), вывод
    заново не разбирается."""
    return str(getattr(got, "how", "") or "")
