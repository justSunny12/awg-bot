"""checks.py — проверки группы обвязки по фактам одного обхода.

Каждая проверка — по уже прочитанному: второго чтения хоста нет. Отказ службы хоста — `ok=None` с пояснением
`unread` у своей проверки («не узнать» — не отказ и не успех). Проверка, которую такт вылечит сам (пересылка
ядра, политика аплинка, маскарад пользователей, маскарад к роутеру, диапазоны Telegram), при расхождении — `heal`: жёлтая,
«🚑 Восстановить» по ней человек нажал бы зря.

Пояснения (`Note`): `off` — пересылка ядра выключена; `absent` — таблицы нет; `subnet_missing` (`names` — подсеть
пользователей) / `subnet_unknown`; `missing` (`names` — чего нет: цепочки; у политики аплинка — части `rule`,
`route`, затем аплинк; у маскарада аплинка — аплинк); `foreign_drop` (`names` — политика); `disabled` (`names` —
юнит); у `guard` — `failed` (`names` — юнит обвязки: её прогон не удался, в том числе идёт прогон после отказа);
`no_uplink`; `other_iface` (`names` — интерфейс маршрута по умолчанию); у линка — `handshake` (`number` —
возраст рукопожатия, с), `down`, `never`.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.gw.host.lock import unit_state
from awgbot.agent.gw.host.model import Link, Table, Uplink
from awgbot.agent.gw.host.probe.reads import CHAINS, set_items, token
from awgbot.agent.gw.model import Check, Note
from awgbot.core.fw.model import Forward
from awgbot.core.link.model import GwEnv
from awgbot.core.route.model import DefaultRoute
from awgbot.core.unit.model import UnitState as CoreUnit

UNIT_NAME: Final = "awg-link-gw.service"
_SWITCHING: Final = frozenset({"reloading", "deactivating"})


def script_failed(unit: CoreUnit | None) -> bool:
    """Последний прогон юнита обвязки не удался (`failed` или неуспешный итог), и нового не идёт: в том числе
    упавший прогон, ждущий перезапуска, — словом `failed` того же правила, что у замка (`lock.unit_state`). Прогон
    после отказа (`retrying`) — тоже «не удался»: обвязка, падающая на каждом прогоне, иначе была бы зелёной на
    каждом такте, заставшем её очередную попытку, и серия тревоги не набиралась бы. Первый прогон идёт или ждёт
    очереди (за юнитом стоит задание systemd), юнит перечитывается или останавливается, systemd не ответил — не
    «не удался»."""
    if unit is None:
        return False
    word = unit_state(unit)
    if word == "retrying":
        return True
    if unit.job or unit.active in _SWITCHING:
        return False
    return word == "failed" or (word in ("active", "inactive") and unit.result not in ("success", ""))


def guard(tab: Table | None, unread: bool, unit: CoreUnit | None) -> Check | None:
    """Вся обвязка — одна таблица nft: маскарад, изоляция, метки Telegram, защита самого устройства от туннеля.
    Стоит, и прогон обвязки не падал, — отдельной строки нет. Стоит, а прогон упал (`failed`, `names` — юнит):
    при старте системы таблицу до сети грузит файл прошлого прогона, и одно её наличие обвязку не доказывает."""
    if unread:
        return Check("guard", None, note=Note("unread"))
    if tab is None:
        return Check("guard", False, note=Note("absent"))
    if script_failed(unit):
        return Check("guard", False, note=Note("failed", names=(token(UNIT_NAME),)))
    return None


def ip_forward(fwd: Forward | None) -> Check:
    """Пересылка IPv4 в ядре: выключена — транзита пользователей нет при любой таблице. Не прочиталась (служба
    хоста не ответила или файл ядра не прочитан) — «не узнать», а не «выключена». Выключенную такт возвращает сам
    перевыставлением обвязки — отсюда `heal`."""
    if fwd is None or fwd.ip_forward is None:
        return Check("ip_forward", None, note=Note("unread"))
    return Check("ip_forward", fwd.ip_forward, heal=not fwd.ip_forward, note=None if fwd.ip_forward else Note("off"))


def isolation(tab: Table, env: GwEnv | None) -> Check:
    if env is None:
        return Check("masq_isolation", None, note=Note("unread"))
    subnet = str(env.client_subnet or "")
    if not subnet:
        # подсеть пользователей приходит документом с сервера; до него проверке не с чем сверять
        return Check("masq_isolation", None, note=Note("subnet_unknown"))
    ok = subnet in set_items(tab, "tunnel_nets4")
    return Check("masq_isolation", ok, note=None if ok else Note("subnet_missing", names=(token(subnet),)))


def chains(tab: Table) -> Check:
    missing = tuple(c for c in CHAINS if c not in tab.chains)
    return Check("chains", not missing, note=Note("missing", names=missing) if missing else None)


def forward_policy(fwd: Forward | None, link_if: str) -> Check:
    """Чужая политика DROP в `ip filter FORWARD` перекрывает транзит, но раздел обвязки открывает транзит своим
    интерфейсам в той же цепочке: наши разрешения для линка в обе стороны есть — транзит идёт, и красная
    проверка была бы ложной тревогой. Политика и разрешения — один ответ службы хоста: не прочитался — вердикта
    нет, какой бы ни вышла политика; цепочки нет (политика `None` при прочитанном ответе) — мешать нечему."""
    if fwd is None:
        return Check("forward_policy", None, note=Note("unread"))
    pol = str(fwd.policy or "")
    if fwd.policy is None or pol.upper() == "ACCEPT":
        return Check("forward_policy", True)
    accepts = {(str(a.dir), str(a.iface)) for a in fwd.accepts}
    ok = {("in", link_if), ("out", link_if)} <= accepts
    return Check("forward_policy", ok, note=None if ok else Note("foreign_drop", names=(token(pol.lower()),)))


def autostart(enabled: bool | None) -> Check:
    """Автозапуск юнита: выключен — перезагрузка сервера не восстановит обвязку."""
    if enabled is None:
        return Check("unit", None, note=Note("unread"))
    return Check("unit", enabled, note=None if enabled else Note("disabled", names=(UNIT_NAME,)))


def uplink_checks(up: Uplink, tab: Table | None) -> list[Check]:
    """Политика «Telegram → аплинк»: без неё метка стоит, а пакеты агента уходят провайдеру локальной сети —
    Telegram недоступен. Маскарад в аплинк: без него локальный пакет уходит в туннель с адресом локальной сети,
    и сервер его отбрасывает."""
    if up.iface is None:
        return [Check("uplink_policy", None, note=Note("no_uplink"))]
    iface = token(up.iface)
    out: list[Check]
    if up.rule is None or up.route is None:
        out = [Check("uplink_policy", None, note=Note("unread"))]
    else:
        lack = tuple(n for n, v in (("rule", up.rule), ("route", up.route)) if not v)
        out = [Check("uplink_policy", not lack, heal=bool(lack),
                     note=Note("missing", names=(*lack, iface)) if lack else None)]
    if tab is not None:
        masq = iface in tab.masq_ifaces
        out.append(Check("uplink_masq", masq, note=None if masq else Note("missing", names=(iface,))))
    return out


def client_masq(tab: Table | None, route: DefaultRoute | None, up: Uplink, link_if: str) -> tuple[Check | None, bool]:
    """Маскарад пользователей привязан к интерфейсу маршрута по умолчанию на момент применения. Переехал маршрут
    (OMV собрал bridge или bond) — правило стоит на прежнем интерфейсе, VPN-транзит у всех молчит, а зонд с
    адреса устройства проходит. Ловим по факту и перевыставляем обвязку: скрипт возьмёт интерфейс заново. Ответ —
    (проверка или `None`, нужен ли перевыставление)."""
    wan = str(route.dev or "") if route is not None else ""
    if tab is None or not wan or wan in (str(up.iface or ""), link_if):
        return None, False
    ok = not tab.masq_ifaces or wan in tab.masq_ifaces
    return Check("client_masq", ok, heal=not ok, note=None if ok else Note("other_iface", names=(token(wan),))), not ok


def link_check(link: Link) -> Check:
    if link.handshake == "unknown":
        return Check("link", None, note=Note("unread"))
    if not link.up:
        return Check("link", False, note=Note("down"))
    if link.handshake_at is None:
        return Check("link", False, note=Note("never"))
    # без возраста рукопожатия: он другой на каждом замере и переписывал бы запись монитора там, где линк тот же
    return Check("link", True)


__all__ = ["UNIT_NAME", "autostart", "chains", "client_masq", "forward_policy", "guard", "ip_forward", "isolation",
           "link_check", "uplink_checks"]
