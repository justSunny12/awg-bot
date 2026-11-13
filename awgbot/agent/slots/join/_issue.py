"""_issue.py — команда подключения шлюза.

Слот — новый (номер, которого нет ни в `gateways`, ни у другого живого
сопряжения) или слот замены. Линк слота сразу переходит на ключи токена
(`routing-link-setup.sh --join-stage`: ключи и Jc…H4 без PSK и без I1,
штамп «сопряжение» — карантин в файерволе); при замене прежние ключи — в
`.join-prev`. Устройство слота и строка `gateways` — только после верного
кода (`_accept`). Новая команда того же слота убивает прежнюю: её сообщение —
«Не актуально».
"""
from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any, Final

from awgbot.agent.kernel.clock import STORE_TZ
from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.slots.join import _accept
from awgbot.agent.slots.join._ports import Gw, PolicyError
from awgbot.agent.slots.join.live import (JOIN_TTL, OPEN_OR_CLOSING, _LOCK, live_set, log, new_device_name, refuse,
                                          slot_ns, slot_of)
from awgbot.agent.slots.model import DEVICE, FLEET, LIMIT, LINK, NO_ADMIN, NO_SLOT
from awgbot.render.slots import gateways_full

if TYPE_CHECKING:
    from awgbot.agent.slots.join.ops import Join

JOIN_FLEET_BUSY: Final = "Идёт обновление сервера и шлюзов — подключение и замена шлюзов после его итога"
REPO: Final = "justSunny12/awg-bot"                     # выпуски, если в настройках другого не названо


def next_slot(j: "Join") -> tuple[int, str, int, str]:
    """(номер, интерфейс, порт, /30) нового слота: как у пометки слота, но мимо
    слотов, занятых другими живыми сопряжениями (строки у них нет)."""
    c = j.p.conf()
    slots = j.p.slots.gateways()
    # новые слоты в сопряжении — без строки до кода; после кода строка есть,
    # и запись (accepted / linked) не должна занимать номер второй раз
    pending = [st for st in j.hook_all() if st.get("kind") == "new"
               and st.get("state") in OPEN_OR_CLOSING
               and not j.p.slots.gateway(int(st["slot"]))]
    if len(slots) + len(pending) >= c.gateways_max:
        raise refuse(gateways_full(len(slots), c.gateways_max), LIMIT)
    used_ids = {g.id for g in slots} | {int(st["slot"]) for st in pending}
    used_if = {g.link_if for g in slots} | {st["link_if"] for st in pending}
    used_port = {g.link_port for g in slots} | {int(st["port"]) for st in pending}
    used_cidr = {g.link_cidr for g in slots} | {st["cidr"] for st in pending}
    for n in range(1, c.gateways_max + 1):
        if n in used_ids:
            continue
        if n > c.lan_slots:
            raise refuse(f"Шлюзов не больше {c.lan_slots}: на каждый — свои адреса в туннеле", LIMIT)
        iface = (c.gw_interface or "awglink") if n == 1 else f"awglink{n}"
        if n > len(c.link_ports) or n > len(c.link_cidrs):
            raise refuse(f"Для шлюза {n} нет порта или подсети линка в <code>routing.link_ports</code> / "
                         "<code>link_cidrs</code>", LIMIT, html=True)
        port, cidr = c.link_ports[n - 1], c.link_cidrs[n - 1]
        if iface in used_if or port in used_port or cidr in used_cidr:
            continue
        return n, iface, port, cidr
    raise refuse("Свободного слота нет", LIMIT)


def version(j: "Join") -> str:
    """Выпуск для шлюза: версия агента в выпуске набора; набора нет
    (сервер не на сборке из выпуска) — версия сервера."""
    try:
        want = j.p.fleet.gw_target()
    except Exception:                                     # noqa: BLE001
        want = None
    if want is not None:
        return str(want.tag).lstrip("v")
    return str(j.p.conf().installed_version).lstrip("v")


def kit(j: "Join") -> bool:
    """Выпуска токена на GitHub нет: сервер не на сборке из
    выпуска (своя сборка будущего выпуска) — шлюз ставится только китом.
    Выпуски не проверялись — неизвестно: как обычно."""
    try:
        if j.p.fleet.releases() is None:
            return False
        return not j.p.fleet.server_release_build() and j.p.fleet.gw_target() is None
    except Exception:                                     # noqa: BLE001
        return False


def command(j: "Join", token: str) -> str:
    repo = str(j.p.conf().updates_repo or REPO)
    return (f"curl -fsSL https://raw.githubusercontent.com/{repo}/main/install/awg-bot-install.sh "
            f"| sudo bash -s -- --join {token}")


def check_device(j: "Join", device_id: int | None, slot_id: int | None) -> None:
    if device_id is None:
        return
    admin = j.p.identity.admin()
    dev = j.p.devices.get(device_id)
    if admin is None or dev is None:
        raise refuse("Устройство не найдено", DEVICE, device="foreign")
    if dev.client_id != admin.id:
        raise refuse("Шлюзом может быть только устройство профиля администратора", DEVICE, device="foreign")
    if not dev.private_key:
        raise refuse("Это устройство создавал не бот — шлюзом его не сделать", DEVICE, device="no_key")
    other = j.p.slots.by_device(dev.id)
    if other is not None and other.id != slot_id:
        raise refuse("Это устройство уже шлюз", DEVICE, device="busy")


def check_fleet(j: "Join") -> None:
    """Ход набора обновлений идёт (или откатывается): устройство слота в
    это время не меняется — иначе новое устройство унаследовало бы шаг хода
    прежнего, а откат ждал бы ответа, которого не будет."""
    if j.p.fleet.running():
        raise refuse(JOIN_FLEET_BUSY, FLEET)


def issue(j: "Join", *, device_id: int | None = None, slot_id: int | None = None, same: bool = False,
          no_bot: bool = False) -> dict[str, Any]:
    """«🛰 Подключить шлюз» (slot_id нет: новый слот; device_id — своё
    устройство, None — новое «Шлюз N») или замена в слоте slot_id
    (device_id — своё / None — новое; same — «🔁 Настроить заново»: то же
    устройство). `no_bot` — администратор выбрал «без бота»: решение пишется
    слоту с верным кодом. {"state", "token", "command", "stale": сообщение прежней
    команды слота или None}."""
    if j.p.identity.admin() is None:
        raise refuse("Профиль администратора ещё не создан", NO_ADMIN)
    check_fleet(j)
    with _LOCK:
        gw = j.p.slots.gateway(slot_id) if slot_id else None
        if slot_id and gw is None:
            raise refuse("Такого шлюза нет", NO_SLOT)
        if same and gw is not None:
            device_id = gw.device_id
        check_device(j, device_id, slot_id)
        if gw is None:
            n, iface, port, cidr = j.hook_next_slot()
            kind = "new"
        else:
            n, iface, port, cidr = gw.id, gw.link_if, gw.link_port, gw.link_cidr
            kind = "same" if same else "replace"
        old = j.get(n)
        stale = old.get("msg") if old.get("msg") else None
        jid = j.hook_new_id()
        slot: Any = gw if gw is not None else slot_ns(n, iface, port, cidr)
        env = {**j.p.slots.env(slot), "JOIN_ID": jid}
        if kind != "new":
            assert gw is not None
            env["JOIN_PREV"] = "1"
            j.p.slots.rekey_abort(gw)                    # смена ключей каналом, если шла, — снята
            try:
                j.p.host.drop_policy(gw.id, gw.link_if)  # слот в замене трафика не несёт
            except PolicyError as e:
                log.warning("сопряжение: политика слота %s не снята: %s", gw.id, e)
        live_set(n, None)                                # сессия прежней команды больше ничего не значит
        try:
            j.p.host.link_script("--join-stage", env)
        except ServiceError as e:
            # скрипт отказал на полпути — линк назад, как при отмене
            unstage(j, kind, slot)
            _tag(e, LINK)
            raise
        now = j.clock.now()
        st: dict[str, Any] = {
            "id": jid, "kind": kind, "slot": n, "link_if": iface, "port": int(port), "cidr": cidr,
            "device": device_id if device_id is not None else "new",
            "prev_device": gw.device_id if gw is not None else 0,
            "name": name(j, n, gw, device_id), "version": version(j),
            "kit": j.hook_kit(),
            "issued": j.clock.moment(now), "expires": j.clock.moment(_shift(now, JOIN_TTL)),
            "sessions": 0, "attempts": 0, "endpoints": [], "hosts": {}, "msg": [], "state": "waiting"}
        if no_bot:
            st["bot"] = "off"                         # шлюз без бота — решение администратора при подключении
        # выпуск в токене — тот же, что в записи (его покажет и сообщение подключения)
        try:
            token = j.p.host.token(slot, jid, version=st["version"], expires=st["expires"])
        except ServiceError as e:
            _tag(e, LINK)
            raise
        j.save(n, st)
    try:
        j.p.slots.firewall_refresh(strict=True)          # карантин линка и порт канала — сразу
    except ServiceError as e:
        # без карантина команду не выдаём: интерфейс под токен — прочь
        _accept.revert(j, n, "firewall")
        # слова отказа — целиком, с «Команда не выдана»: их показывает экран (`data.detail` операции)
        raise refuse(f"Команда не выдана — {e}", LINK) from None
    if kind != "new":
        j.p.slots.channel_touch()                        # подсети слота уходят из PEER_LAN_NETS соседей
    log.info("сопряжение: слот %s — команда выпущена (%s, id %s…)", n, kind, jid[:4])
    return {"state": st, "token": token, "command": command(j, token), "stale": stale}


def peek_slot(j: "Join") -> int:
    """Номер слота, который получит следующая команда «🛰 Подключить шлюз»."""
    check_fleet(j)
    return j.hook_next_slot()[0]


def command_for(j: "Join", st: dict[str, Any]) -> str:
    """Та же команда для сообщения подключения (правка по событию хода):
    токен собирается заново из конфигов линка и записи — совпадает с
    выданным; не собрался — пусто."""
    try:
        slot = slot_of(st)
        return command(j, j.p.host.token(slot, st["id"], version=str(st.get("version") or ""),
                                         expires=str(st.get("expires") or "")))
    except (ServiceError, KeyError, ValueError, TypeError):
        return ""


def unstage(j: "Join", kind: str, slot: Any) -> None:
    """Линк слота — назад после отказа --join-stage: замена — прежние ключи
    (.join-prev), новый первый слот — новые случайные, новый следующий —
    снят. Отказ и здесь — в журнал: запись не заводилась, повтора нет."""
    mode = "--join-revert" if kind != "new" else ("--rekey" if int(slot.id) == 1 else "--rollback")
    try:
        j.p.host.link_script(mode, j.p.slots.env(slot))
    except ServiceError as e:
        log.warning("сопряжение: слот %s — линк после отказа не возвращён (%s): %s", slot.id, mode, e)
    if kind != "new":
        try:
            j.p.slots.ensure_policy()
        except PolicyError as e:
            log.warning("сопряжение: политика слота %s не вернулась: %s", slot.id, e)


def name(j: "Join", slot: int, gw: Gw | None, device_id: int | None) -> str:
    if gw is not None:
        return j.p.slots.name(gw)
    if device_id is not None:
        dev = j.p.devices.get(device_id)
        if dev is not None:
            return dev.name
    return new_device_name(slot)


def _shift(at: datetime, seconds: int) -> datetime:
    """Момент через `seconds` настоящих секунд — по абсолютному времени: через переход
    на летнее время стенные часы врут на час."""
    return datetime.fromtimestamp(at.timestamp() + seconds, STORE_TZ)


def _tag(e: ServiceError, why: str) -> None:
    """Отказ соседа без причины договора — причиной `why`, слова — его."""
    if not hasattr(e, "why"):
        setattr(e, "why", why)
        setattr(e, "data", {"detail": str(e)})
