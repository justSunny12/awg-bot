"""unit.py — локальное состояние файервола и юнит обвязки: окружение, переписывание настроек с ВПС, реассерт.

Всё — руками core: `firewall.env` (`fw.gw_env`, `fw.gw_env_put`), строки, состояние
и перезапуск юнита обвязки (`unit.env`, `unit.env_put`, `unit.state`, `unit.restart`);
текст юнита агенту не отдаётся."""
from __future__ import annotations

import ipaddress
import re
from pathlib import Path

from awgbot.common import config
from awgbot.proto.errors import RemoteError
from awgbot.infra.gwguard.common import REFUSED, TIMEOUT, Ran, refused_ran
from awgbot.infra import gwguard as pkg       # имена пакета — через него: их подменяют тесты, и подмена должна видеться везде



def read_env() -> dict[str, str]:
    """Все NAME="…" из файла `firewall.env` — со слов core; нет файла или core
    не ответил — пусто (как прежде при нечитаемом файле)."""
    from awgbot.infra.gwguard import nft as _via
    if config.GUEST:
        return {}
    try:
        return {line.key: line.value for line in _via._core("firewall.env", lambda: _via._fw().gw_env())}
    except pkg.GwGuardError:
        return {}


def _check_env_value(key: str, value: str) -> str:
    """Форма значения — та же, что проверяет core до записи (`core/fw/gw/env.py`):
    файл исполняется sh. Здесь — для отказа словами до обращения к core."""
    from awgbot.core.fw.gw import env as core_env
    return core_env.check_value(key, value)


def write_env(**fields: str) -> dict[str, str]:
    """Обновить указанные ключи через core (остальное он сохраняет, пишет
    целиком и атомарно). Возвращает итоговое содержимое."""
    from awgbot.core.fw.model import EnvLine
    from awgbot.infra.gwguard import nft as _via
    if config.GUEST:
        raise OSError(_via.GUEST_REFUSED)
    for k, v in fields.items():
        if k not in pkg.ENV_KEYS:
            raise ValueError(f"неизвестный ключ {k}")
        pkg._check_env_value(k, v)                         # ValueError наружу — как прежде, до core
    lines = tuple(EnvLine(k, str(v)) for k, v in fields.items())
    try:
        _via._core("firewall.env", lambda: _via._fw().gw_env_put(lines))
    except pkg.GwGuardError as e:
        raise OSError(str(e)) from None                     # отказ записи — `OSError`, как прежде: вызывающие откатывают по нему
    return pkg.read_env()


def read_extra() -> list[str]:
    return [t for t in pkg.read_env().get("ADMIN_IPS_EXTRA", "").split() if t]


def write_extra(entries: list[str]) -> None:
    for e in entries:
        ipaddress.ip_network(e, strict=False)          # ValueError наружу
    pkg.write_env(ADMIN_IPS_EXTRA=" ".join(entries))


def plumbing_installed() -> bool:
    """Юнит обвязки на месте (после --rollback его нет — писать состояние и
    дёргать реассерт некуда)."""
    return pkg.Path(f"/etc/systemd/system/{config.GW_UNIT}").exists()


def lan_nets(iface: str = "") -> list[str]:
    """Подсети локального интерфейса (маршруты scope link) — то, что скрипт
    кладёт в lan4 при старте; агент сверяет по тику (DHCP мог сменить подсеть).
    Пусто — не определить (агент тогда набор не трогает)."""
    if config.GUEST:
        return []
    if not iface:
        iface = pkg.default_route()["dev"]
    if not iface:
        return []
    from awgbot.infra import coreclient
    try:
        return [str(n) for n in coreclient.route().link_routes(iface)]
    except (RemoteError, ValueError):
        return []


def _norm_elem(e: str) -> str:
    """nft отдаёт /32 без маски и подсети с ней; сравниваем в одном виде."""
    try:
        net = ipaddress.ip_network(str(e), strict=False)
    except ValueError:
        return str(e)
    return str(net.network_address) if net.prefixlen == net.max_prefixlen else str(net)


def server_host() -> str:
    """Хост сервера снаружи: живой эндпоинт пира линка, запас — Endpoint из
    конфига линка. IP или имя; пусто — не узнать."""
    host = pkg._endpoint_host(config.GW_LINK_IF)
    if host:
        return host
    try:
        text = pkg.Path(config.GW_LINK_CONF).read_text(encoding="utf-8")
    except OSError:
        return ""
    m = re.search(r"^\s*Endpoint\s*=\s*(\S+)", text, re.M)
    if not m:
        return ""
    return m.group(1).rsplit(":", 1)[0].strip("[]")


_unit_cache = None     # прежний кэш текста юнита; строки окружения теперь читает core каждым вопросом


def _units():
    from awgbot.infra import coreclient
    return coreclient.unit()


def _core(what, call):
    from awgbot.infra.gwguard import nft as _via
    return _via._core(what, call)


def unit_text() -> str:
    """Строки окружения юнита обвязки в виде текста `Environment="K=V"` — для
    тех, кто разбирает их регуляркой (unit_env, unit_admin_ips, server_host);
    файла нет — пусто. Сам текст юнита агенту больше не отдаётся."""
    if config.GUEST:
        return ""
    try:
        lines = _core("юнит обвязки", lambda: _units().env(config.GW_UNIT))
    except pkg.GwGuardError:
        return ""
    return "".join(f'Environment="{ln.key}={ln.value}"\n' for ln in lines)


def unit_env_all() -> dict[str, str]:
    """Все строки окружения юнита обвязки {ключ: значение} — со слов core; нет — пусто."""
    if config.GUEST:
        return {}
    try:
        return {ln.key: ln.value for ln in _core("юнит обвязки", lambda: _units().env(config.GW_UNIT))}
    except pkg.GwGuardError:
        return {}


def unit_env_strict() -> dict[str, str]:
    """То же, что `unit_env_all`, но отказ core — `GwGuardError`, а не «пусто»:
    журнал транзакции аплинка по этим строкам откатывает юнит, и «не прочиталось»
    не должно стать «строк не было»."""
    if config.GUEST:
        raise pkg.GwGuardError("гостевой экземпляр юнитом обвязки шлюза не управляет")
    return {ln.key: ln.value for ln in _core("юнит обвязки", lambda: _units().env(config.GW_UNIT))}


def unit_env_known(key: str) -> str | None:
    """Значение строки юнита или None, если core не ответил: «не узнать» — не «пусто».
    Для мест, где пустое значение ведёт к действию (снять записи, переподнять линк)."""
    if config.GUEST:
        return ""
    try:
        return unit_env_strict().get(key, "").strip()
    except pkg.GwGuardError:
        return None


def unit_admin_ips() -> list[str]:
    """ADMIN_IPS из юнита — что приехало в бандле (устройства админа)."""
    text = pkg.unit_text()
    if not text:
        return []
    m = re.search(r'^Environment="?ADMIN_IPS=([^"\n]*)"?', text, re.M)
    return [t for t in (m.group(1).split() if m else []) if t]


def unit_state() -> dict:
    """Состояние юнита обвязки: ActiveState / UnitFileState / Result. Нужно,
    чтобы отличать «таблицы нет, потому что обвязка старого образца» от «юнит
    не отработал» и «юнит выключен» — лечатся они по-разному."""
    if config.GUEST:
        return {}
    try:
        st = _core("юнит обвязки", lambda: _units().state(config.GW_UNIT))
    except pkg.GwGuardError:
        return {}
    if not (st.active or st.file_state or st.result):
        return {}                                 # systemctl не ответил: состояние не узнано
    out = {}
    for k, v in (("ActiveState", st.active), ("UnitFileState", st.file_state), ("Result", st.result)):
        if v:
            out[k] = v
    return out


def unit_path() -> Path:
    return pkg.Path(f"/etc/systemd/system/{config.GW_UNIT}")


def unit_set_env(values: dict[str, str]) -> dict:
    """Переписать строки `Environment=KEY=…` юнита обвязки для данных ключей и
    перечитать юниты — у core. Возвращает прежние строки тех же ключей
    ({ключ: значение | None — строки не было}) — для `unit_restore`.

    Настройки, пришедшие каналом, кладём ПРЯМО В ЮНИТ, а не отдельным файлом
    рядом: юнит — единственный источник, из которого скрипт обвязки стартует
    при каждой загрузке, и он же переписывает юнит при каждом применении. Файл
    рядом (EnvironmentFile) переживал бы применение старого бандла руками и
    тихо возвращал бы значения, которые человек только что заменил.
    Форму значений проверяет core (кавычек и переводов строк нет — вывести из
    строки нечем); здесь — та же проверка словами до обращения.
    """
    from awgbot.core.unit.model import UnitEnvLine
    if config.GUEST:
        raise pkg.GwGuardError("гостевой экземпляр юнитом обвязки шлюза не управляет")
    for key, val in values.items():
        pattern = r"(?:[A-Za-z0-9+/]{43}=)?" if key in ("GATEWAY_PUBKEY", "GATEWAY_PREV_PUBKEY") else r"[0-9./ ]*"
        if not re.fullmatch(pattern, str(val)):
            raise pkg.GwGuardError(f"{key}: недопустимые символы в значении")
    lines = tuple(UnitEnvLine(k, str(v), True) for k, v in values.items())
    res = _core("юнит обвязки", lambda: _units().env_put(config.GW_UNIT, lines))
    return {ln.key: (ln.value if ln.present else None) for ln in res.prev}


def unit_restore(prev) -> None:
    """Вернуть строки юнита к прежним (откат неудачного применения): `prev` —
    ответ `unit_set_env`. Прежний выпуск хранил в транзакции текст юнита целиком
    — такой откат core не примет: строка в журнал, юнит как есть."""
    from awgbot.core.unit.model import UnitEnvLine
    if config.GUEST:
        raise pkg.GwGuardError("гостевой экземпляр юнитом обвязки шлюза не управляет")
    if not isinstance(prev, dict):
        raise pkg.GwGuardError("откат юнита прежним текстом больше не делается — только строками окружения")
    lines = tuple(UnitEnvLine(k, v or "", v is not None) for k, v in prev.items())
    if lines:
        _core("юнит обвязки", lambda: _units().env_put(config.GW_UNIT, lines))


def _restart_s() -> float:
    from awgbot.core.unit.ops import RESTART_S
    return RESTART_S


def is_timeout(got: object) -> bool:
    """Отказ реассерта по времени: юнит ещё работает, а не отказал — откатывать
    файлы и перезапускать его поверх нельзя. `got` — итог `reassert` как есть:
    срок назван его кодом (`Ran.why`), слова итога не читаются."""
    return getattr(got, "why", "") == TIMEOUT


def reassert() -> Ran:
    """Перевыставить таблицу: рестарт юнита (у core, срок — его `unit.restart`,
    90 с) — тот зовёт скрипт с окружением бандла. Линк скрипт не трогает, если
    конфиг не менялся. Не уложился (отказ core с именем `timeout`) — итог с
    кодом `TIMEOUT` и словами `TIMEOUT_MARK`: юнит ещё работает, вызывающий
    ждёт его, а не откатывает поверх."""
    if config.GUEST:
        return Ran(False, "гостевой экземпляр юнитом обвязки шлюза не управляет", why=REFUSED)
    try:
        _core("юнит обвязки", lambda: _units().restart(config.GW_UNIT))
    except pkg.GwGuardError as e:
        if e.code == TIMEOUT:
            return Ran(False, f"скрипт обвязки {pkg.TIMEOUT_MARK} {int(_restart_s())} с", why=TIMEOUT)
        return Ran(False, str(e)[-300:], why=refused_ran(e).why)
    return Ran(True, "")


def unit_env(key: str) -> str:
    """Значение Environment=KEY=… из юнита обвязки — что приехало в бандле."""
    text = pkg.unit_text()
    if not text:
        return ""
    m = re.search(rf'^Environment="?{re.escape(key)}=([^"\n]*)"?', text, re.M)
    return (m.group(1) if m else "").strip()


def lan_mode() -> bool:
    return pkg.unit_env("LAN_MODE") == "1"
