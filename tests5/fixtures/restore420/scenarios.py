"""Общее описание сценариев корпуса «до и после» восстановления из копии.

Одно описание читают обе стороны: сценарий тега (scenario_restore_420.py рядом,
исполняется кодом v4.2.0) кладёт его в базы схемы 4.2.0 и снимает эталон, а
сторона текущего кода кладёт то же описание в базы своей схемы и сравнивает
проекцию с эталоном. Поэтому здесь только стандартная библиотека и данные:
ни кода тега, ни кода текущего дерева.

Сторона описания — база одного сервера: профили, устройства, слоты (с ключами
линка для файлов на диске), ключи состояния, фраза копий, администратор
(Telegram профиля администратора этой базы; у 4.2.0 администратор живого —
ADMIN_ID установки). Номера строк заданы явно: на той же линии одна и та же
сущность — тот же номер и то же время создания.

Время сценария — NOW: сроки подписок и месяц счётчиков отсчитываются от него,
обе стороны ставят часы на него.
"""
from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import asdict, dataclass, replace

NOW = "2026-11-20T12:00:00+03:00"
MONTH = "2026-11"
COPY_AT = "2026-11-12T03:00:00+03:00"        # момент копии
AFTER = "2026-11-15T10:00:00+03:00"          # снятие слота после копии
ADMIN = 100000001                            # Telegram администратора живого сервера
OTHER_ADMIN = 424242                         # администратор чужого сервера
LINES = ("same", "clean", "foreign", "unreadable")


def key(n: int) -> str:
    """Ключ WireGuard-вида: 32 байта одного значения в base64."""
    return base64.b64encode(bytes([n % 256]) * 32).decode()


@dataclass(frozen=True)
class Sub:
    start: str | None
    end: str | None
    kind: str                       # day | week | month | year | never
    status: str = "active"          # active | expired
    notified: str = ""              # пороги «скоро истечёт», уже сказанные


@dataclass(frozen=True)
class Profile:
    id: int
    created_at: str
    name: str
    tg: int | None = None
    device_limit: int = 3
    kind: str = "owner"             # owner | guest
    block: int = 0                  # маска причин блокировки профиля
    active: bool = True             # приглашение принято
    invite: str | None = None
    routing: bool = False           # доступ через шлюзы разрешён
    domains: tuple[str, ...] = ()
    sub: Sub = Sub("2026-01-01T00:00:00+03:00", "2027-01-01T00:00:00+03:00", "year")
    traffic_limit: int = 0
    bonus: int = 0
    traffic_notified: str = ""


@dataclass(frozen=True)
class Device:
    id: int
    pub: str
    profile: int                    # номер профиля-владельца
    name: str
    address: str
    created_at: str
    iface: str = "awg0"
    twin: str | None = None         # ключ устройства, двойником которого служит это
    holder: int | None = None       # номер профиля-держателя
    block: int = 0
    routing: bool = False           # доступ через шлюзы включён у устройства
    limit: int = 0
    rx: int = 0                     # счётчики этого месяца
    tx: int = 0


@dataclass(frozen=True)
class Slot:
    n: int
    device: str                     # ключ устройства слота
    link_gw: str                    # ключ шлюзовой стороны линка
    link_vps: str                   # ключ стороны сервера
    label: str = ""
    created_at: str = "2026-06-01T10:00:00+03:00"

    @property
    def link_if(self) -> str:
        return "awglink" if self.n == 1 else f"awglink{self.n}"

    @property
    def port(self) -> int:
        return 442 + self.n

    @property
    def cidr(self) -> str:
        return f"10.99.99.{(self.n - 1) * 4}/30"


@dataclass(frozen=True)
class Side:
    line: str                       # метка линии базы (db_line)
    admin: int | None
    profiles: tuple[Profile, ...]
    devices: tuple[Device, ...]
    slots: tuple[Slot, ...] = ()
    state: tuple[tuple[str, str], ...] = ()
    phrase: str = ""
    removed: tuple[tuple[int, str], ...] = ()      # журнал снятых слотов: (номер, когда)
    # живость слотов: (номер, замеров «жив» подряд, о падении сказано, лежит с — секунды эпохи или "")
    liveness: tuple[tuple[int, int, bool, str], ...] = ()
    unreadable: bool = False        # база на месте, но не читается (слоты — по файлам линков)


@dataclass(frozen=True)
class Scenario:
    name: str
    line: str                       # линия плана: same | clean | foreign | unreadable
    cases: tuple[tuple[int, str], ...]   # случаи слотов плана, (номер, случай) по возрастанию
    copy: Side
    live: Side
    created_at: str = COPY_AT
    note: str = ""

    @property
    def admin_tg(self) -> int:
        """ADMIN_ID установки 4.2.0 — администратор живого сервера."""
        return self.live.admin if self.live.admin is not None else ADMIN


def describe(sc: Scenario) -> dict[str, object]:
    return asdict(sc)


def digest(sc: Scenario) -> str:
    """Отпечаток описания: эталон снят с этого описания, а не с прежнего."""
    raw = json.dumps(describe(sc), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# Факты этого хоста, которые 4.2.0 на другой линии брал из копии: отметки, счётчики и признаки хоста
# (поколение и образец счётчиков учёта через шлюзы, момент опроса трафика, замеры живости службы AWG,
# замер ресурсов, живость линков, расхождение порта SSH и незакрытый вход, интерфейс переезда и нужда
# перезапуска, порт канала шлюзов, туннель общих папок). Обе стороны держат их разными значениями, чтобы
# корпус видел, с какой базы ключ пришёл.
HOST_FACTS = ("rf_acct_gen", "rf_total_sample", "online_polled_at", "last_server_ok", "service_down_since",
              "host_metrics", "routing_link_ok", "ssh_port_drift_seen", "ssh_open_unresolved_seen",
              "awg_promoted_iface", "awg_restart_needed", "gw_chport_cur", "gw_chport_prev", "smb_tunnel_applied")


# ── копия: сервер A на момент копии ─────────────────────────────────────────

_C_ADMIN = Profile(2, "2026-01-10T10:00:00+03:00", "Администратор", ADMIN, device_limit=0,
                   sub=Sub(None, None, "never"))
_IVAN = Profile(3, "2026-02-01T10:00:00+03:00", "Иван", 2001, routing=True,
                domains=("example.org", "example.net"),
                sub=Sub("2026-02-01T10:00:00+03:00", "2027-02-01T10:00:00+03:00", "year"))
# 5 дней до конца к NOW: пороги «скоро» пересечены
_OLGA = Profile(4, "2026-03-01T10:00:00+03:00", "Ольга", 2002,
                sub=Sub("2026-10-25T10:00:00+03:00", "2026-11-25T10:00:00+03:00", "month"))
# истекла между копией и NOW
_PETR = Profile(5, "2026-04-01T10:00:00+03:00", "Пётр", 2003, traffic_limit=1000,
                sub=Sub("2026-10-14T10:00:00+03:00", "2026-11-14T10:00:00+03:00", "month"))
_ANNA = Profile(6, "2026-05-01T10:00:00+03:00", "Анна", None, active=False, invite="DUMMYINVITE1",
                sub=Sub(None, None, "year"))
_GUEST = Profile(7, "2026-05-10T10:00:00+03:00", "Гость", 2005, kind="guest", device_limit=0)

_C_DEVICES = (
    Device(1, key(1), 2, "Телефон администратора", "10.8.1.2", "2026-01-10T10:05:00+03:00"),
    Device(2, key(2), 3, "Телефон", "10.8.1.3", "2026-02-01T10:05:00+03:00", routing=True),
    Device(3, key(3), 3, "Ноутбук", "10.8.1.4", "2026-02-02T10:05:00+03:00", limit=100, rx=150),
    Device(4, key(4), 4, "Телефон Ольги", "10.8.1.5", "2026-03-01T10:05:00+03:00"),
    Device(5, key(5), 3, "Планшет", "10.8.1.7", "2026-05-10T10:05:00+03:00", holder=7),
    Device(6, key(6), 5, "Телефон Петра", "10.8.1.6", "2026-04-01T10:05:00+03:00", rx=600, tx=500),
    Device(10, key(10), 2, "Шлюз 1", "10.8.1.10", "2026-06-01T10:00:00+03:00", iface=""),
)
_C_SLOT = Slot(1, key(10), key(110), key(120), label="Офис")

_C_STATE = (
    ("last_monthly_reset", MONTH),
    ("gwkeep_1", json.dumps({"v": 1, "at": "2026-11-01T00:00:00+03:00", "hash": "copy", "traffic": {"rx": 1}})),
    ("gwcfg_hash_1", "copy-hash"),
    ("gwlink_seen_1", "2026-11-11T00:00:00+03:00"),
    ("gwlink_own_lists", "copy-lists"),
    ("email_login", "box@example.org"),
    ("email_check", "ok"),
    ("private_dns_decision", "copy"),
    ("bot_identity", "copy-bot"),
    ("host_boot_id", "copy-boot"),
    ("fleet_target", "copy-target"),
    ("update_pending", "copy-update"),
    ("gw_join_1", "copy-join"),
    ("res_alert_cpu", "copy"),
) + tuple((k, "copy-" + k) for k in HOST_FACTS)

COPY = Side("a1a1a1a1a1a1a1a1", ADMIN, (_C_ADMIN, _IVAN, _OLGA, _PETR, _ANNA, _GUEST), _C_DEVICES,
            (_C_SLOT,), _C_STATE, phrase="DUMMY copy phrase", liveness=((1, 0, True, "1763400000"),))
# живость слотов живого сервера — другими значениями, чем у копии: корпус видит, с какой базы она пришла
_LIVE_UP = (1, 3, False, "")

_LIVE_STATE = (
    ("last_monthly_reset", MONTH),
    ("gwkeep_1", json.dumps({"v": 1, "at": "2026-11-18T00:00:00+03:00", "hash": "live", "traffic": {"rx": 9}})),
    ("gwcfg_hash_1", "live-hash"),
    ("gwlink_seen_1", "2026-11-19T00:00:00+03:00"),
    ("gwlink_own_lists", "live-lists"),
    ("email_login", ""),
    ("email_check", "ok"),
    ("private_dns_decision", "live"),
    ("bot_identity", "live-bot"),
    ("host_boot_id", "live-boot"),
    ("fleet_target", "live-target"),
    ("update_pending", "live-update"),
    ("gw_join_1", "live-join"),
    ("res_alert_cpu", "live"),
) + tuple((k, "live-" + k) for k in HOST_FACTS)


# ── живой той же линии: тот же сервер после копии ──────────────────────────

def _same_live() -> Side:
    ivan = replace(_IVAN, name="Иван (сейчас)", device_limit=2, routing=False, domains=(), block=4,
                   sub=replace(_IVAN.sub, end="2027-06-01T10:00:00+03:00", notified="43200"), traffic_limit=222)
    maria = Profile(8, "2026-11-14T10:00:00+03:00", "Мария", 2008)
    devs = [d for d in _C_DEVICES if d.id != 3]                    # ноутбук удалён после копии
    devs = [replace(d, name="Телефон (сейчас)", routing=False, block=2, rx=999) if d.id == 2 else d
            for d in devs]
    devs.append(Device(7, key(7), 8, "Телефон Марии", "10.8.1.8", "2026-11-14T10:05:00+03:00"))
    return Side(COPY.line, ADMIN, (_C_ADMIN, ivan, _OLGA, _PETR, _ANNA, _GUEST, maria), tuple(devs),
                (_C_SLOT,), _LIVE_STATE, phrase="DUMMY live phrase", liveness=(_LIVE_UP,))


# ── живой другой линии ──────────────────────────────────────────────────────

_L_ADMIN = Profile(2, "2026-11-18T09:00:00+03:00", "Администратор (новый)", ADMIN, device_limit=0,
                   sub=Sub(None, None, "never"), traffic_limit=777)
_L_ADMIN_DEV = Device(1, key(20), 2, "Телефон администратора (новый)", "10.8.1.20", "2026-11-18T09:05:00+03:00")


def _clean_live() -> Side:
    """Новый сервер: только администратор; слот 1 — тот же шлюз."""
    gw = replace(_C_DEVICES[-1], id=2, profile=2, created_at="2026-11-18T09:10:00+03:00")
    return Side("b2b2b2b2b2b2b2b2", ADMIN, (_L_ADMIN,), (_L_ADMIN_DEV, gw), (_C_SLOT,), _LIVE_STATE,
                liveness=(_LIVE_UP,))


def _foreign_live() -> Side:
    """Сервер со своими людьми; слот 1 — тот же шлюз."""
    serg = Profile(3, "2026-06-01T10:00:00+03:00", "Сергей", 3001)
    sdev = Device(3, key(21), 3, "Телефон Сергея", "10.8.1.3", "2026-06-01T10:05:00+03:00")
    gw = replace(_C_DEVICES[-1], id=2, profile=2, created_at="2026-11-18T09:10:00+03:00")
    return Side("c3c3c3c3c3c3c3c3", ADMIN, (_L_ADMIN, serg), (_L_ADMIN_DEV, gw, sdev), (_C_SLOT,), _LIVE_STATE,
                phrase="DUMMY foreign phrase", liveness=(_LIVE_UP,))


def _unreadable_live() -> Side:
    return Side("", ADMIN, (), (), (_C_SLOT,), (), unreadable=True)


# ── случаи слота: правка живой стороны ──────────────────────────────────────

def _gw_dev(side: Side) -> Device:
    return next(d for d in side.devices if d.pub == key(10))


def _next_id(side: Side) -> int:
    return max([d.id for d in side.devices] + [10]) + 1


def _case(side: Side, case: str) -> Side:
    if case == "same":
        return side
    if case == "rekeyed":
        return replace(side, slots=(replace(_C_SLOT, link_gw=key(111), link_vps=key(121)),))
    if case == "device":                 # в слоте новое устройство; прежнее снято со слотом
        new = Device(_next_id(side), key(11), 2, "Шлюз 1 (новый)", "10.8.1.11", "2026-11-16T10:00:00+03:00",
                     iface="")
        devs = tuple(d for d in side.devices if d.pub != key(10)) + (new,)
        return replace(side, devices=devs, slots=(replace(_C_SLOT, device=key(11)),))
    if case == "twin":                   # у устройства слота появился двойник переезда
        twin = Device(_next_id(side), key(12), 2, "Шлюз 1", "10.8.1.12", "2026-11-16T10:00:00+03:00",
                      iface="", twin=key(10))
        return replace(side, devices=side.devices + (twin,))
    if case == "removed":                # слот снят после копии, устройство осталось
        return replace(side, slots=(), removed=((1, AFTER),), liveness=())
    if case == "removed_added":          # снят после копии и назначен заново другим шлюзом
        devs = tuple(d for d in side.devices if d.pub != key(10))
        new = Device(_next_id(side), key(13), 2, "Шлюз 1 (заново)", "10.8.1.13", "2026-11-16T10:00:00+03:00",
                     iface="")
        return replace(side, devices=devs + (new,), removed=((1, AFTER),),
                       slots=(Slot(1, key(13), key(113), key(123), label="Склад"),), liveness=((1, 1, False, ""),))
    if case == "added":                  # слот 2 заведён после копии
        new = Device(_next_id(side), key(14), 2, "Шлюз 2", "10.8.1.14", "2026-11-16T10:00:00+03:00",
                     iface="")
        return replace(side, devices=side.devices + (new,),
                       slots=side.slots + (Slot(2, key(14), key(114), key(124), label="Дача"),),
                       liveness=side.liveness + ((2, 2, False, ""),))
    if case == "restored":               # пустой сервер: ни слотов, ни журнала снятых
        devs = tuple(d for d in side.devices if d.pub != key(10))
        return replace(side, devices=devs, slots=(), liveness=())
    raise ValueError(case)


_CASES = {
    "same": ((1, "same"),), "rekeyed": ((1, "rekeyed"),), "device": ((1, "device"),), "twin": ((1, "twin"),),
    "removed": ((1, "removed"),), "removed_added": ((1, "added"), (1, "removed")),
    "added": ((1, "same"), (2, "added")), "restored": ((1, "restored"),),
}
_BY_LINE = {
    "same": ("same", "rekeyed", "device", "twin", "removed", "removed_added", "added"),
    "clean": ("same", "rekeyed", "device", "twin", "removed", "removed_added", "added", "restored"),
    "foreign": ("same", "rekeyed", "device", "twin", "removed", "removed_added", "added", "restored"),
    "unreadable": ("same", "rekeyed", "removed"),
}
_LIVE = {"same": _same_live, "clean": _clean_live, "foreign": _foreign_live, "unreadable": _unreadable_live}


def _unreadable_case(case: str) -> Side:
    live = _unreadable_live()
    if case == "rekeyed":
        return replace(live, slots=(replace(_C_SLOT, link_gw=key(111), link_vps=key(121)),))
    if case == "removed":
        return replace(live, slots=())
    return live


def _grid() -> list[Scenario]:
    out = []
    for line, cases in _BY_LINE.items():
        for case in cases:
            live = _unreadable_case(case) if line == "unreadable" else _case(_LIVE[line](), case)
            out.append(Scenario(f"{line}_{case}", line, _CASES[case], COPY, live))
    return out


def _extras() -> list[Scenario]:
    out = []
    # адрес устройства нового шлюза занят устройством копии с другим ключом
    live = _case(_foreign_live(), "device")
    live = replace(live, devices=tuple(replace(d, address="10.8.1.3") if d.pub == key(11) else
                                       replace(d, address="10.8.1.33") if d.pub == key(21) else d
                                       for d in live.devices))
    out.append(Scenario("foreign_address_conflict", "foreign", _CASES["device"], COPY, live,
                        note="устройство копии на адресе шлюза не встаёт"))
    # ключ нового устройства слота уже есть в копии — строкой не слота
    spare = Device(11, key(11), 2, "Запасной шлюз", "10.8.1.40", "2026-09-01T10:00:00+03:00", iface="")
    copy = replace(COPY, devices=COPY.devices + (spare,))
    out.append(Scenario("foreign_same_key", "foreign", _CASES["device"], copy, _case(_foreign_live(), "device"),
                        note="строка копии с тем же ключом обновляется колонками живой"))
    # у копии свой администратор: профиля администратора живого в копии нет
    other = replace(_C_ADMIN, tg=OTHER_ADMIN, name="Администратор копии")
    copy = replace(COPY, admin=OTHER_ADMIN, profiles=(other,) + COPY.profiles[1:])
    out.append(Scenario("clean_admin_not_in_copy", "clean", _CASES["device"], copy, _case(_clean_live(), "device"),
                        note="профиль администратора живого переносится вместе с подпиской и квотой"))
    out.append(Scenario("foreign_admin_not_in_copy", "foreign", _CASES["twin"], copy,
                        _case(_foreign_live(), "twin")))
    # Telegram администратора живого в копии — у пользователя со своим профилем: он и становится администратором
    copy = replace(copy, profiles=tuple(replace(p, tg=ADMIN) if p.id == 3 else p for p in copy.profiles))
    out.append(Scenario("clean_admin_is_user_in_copy", "clean", _CASES["device"], copy,
                        _case(_clean_live(), "device"),
                        note="профиль пользователя становится профилем администратора, профиль копии — обычный"))
    # на живом администратора нет вовсе: новый сервер до первого входа
    live = replace(_case(_clean_live(), "restored"), admin=None, profiles=(),
                   devices=())
    out.append(Scenario("clean_no_live_admin", "clean", _CASES["restored"], COPY, live))
    # фраза: на живом не задана — остаётся фраза копии
    out.append(Scenario("foreign_no_live_phrase", "foreign", _CASES["same"], COPY,
                        replace(_foreign_live(), phrase="")))
    out.append(Scenario("same_no_live_phrase", "same", _CASES["same"], COPY, replace(_same_live(), phrase="")))
    # тот же номер профиля у другой строки: Ольгу удалили, номер достался новой
    live = _same_live()
    nova = Profile(4, "2026-11-13T10:00:00+03:00", "Ольга-2", 2012, device_limit=1)
    live = replace(live, profiles=tuple(nova if p.id == 4 else p for p in live.profiles),
                   devices=tuple(replace(d, name="Телефон Ольги-2", created_at="2026-11-13T10:05:00+03:00")
                                 if d.id == 4 else d for d in live.devices))
    out.append(Scenario("same_reused_number", "same", _CASES["same"], COPY, live,
                        note="другое время создания — другая сущность: значения живой"))
    out += _pairs()
    return out


def _pairs() -> list[Scenario]:
    """Пары переезда и адреса у записей, которые переносит слияние другой линии."""
    out = []
    # в копии у устройства слота двойник; живое — то же устройство без двойника
    twin = Device(12, key(12), 2, "Шлюз 1", "10.8.1.12", "2026-11-01T10:00:00+03:00", iface="", twin=key(10))
    copy = replace(COPY, devices=COPY.devices + (twin,))
    out.append(Scenario("foreign_copy_twin", "foreign", _CASES["twin"], copy, _foreign_live(),
                        note="двойник копии на месте слота не становится парой перенесённого"))
    # в копии двойник один, у живого — другой
    twin = Device(12, key(15), 2, "Шлюз 1", "10.8.1.15", "2026-11-01T10:00:00+03:00", iface="", twin=key(10))
    copy = replace(COPY, devices=COPY.devices + (twin,))
    out.append(Scenario("foreign_copy_twin_other", "foreign", _CASES["twin"], copy,
                        _case(_foreign_live(), "twin"), note="пара — живая, двойник копии отцеплен"))
    # адрес нового шлюза занят двойником устройства пользователя копии
    twin = Device(12, key(16), 3, "Телефон", "10.8.1.11", "2026-11-01T10:00:00+03:00", iface="awg1", twin=key(2))
    copy = replace(COPY, devices=COPY.devices + (twin,))
    out.append(Scenario("foreign_user_twin_address_conflict", "foreign", _CASES["device"], copy,
                        _case(_foreign_live(), "device"),
                        note="не встаёт одна запись — двойник; основная запись пользователя остаётся"))
    # ключ нового устройства слота — у записи копии вне слотов, адрес — прежнего устройства слота
    spare = Device(11, key(11), 2, "Запасной шлюз", "10.8.1.40", "2026-09-01T10:00:00+03:00", iface="")
    copy = replace(COPY, devices=COPY.devices + (spare,))
    live = _case(_foreign_live(), "device")
    live = replace(live, devices=tuple(replace(d, address="10.8.1.10") if d.pub == key(11) else d
                                       for d in live.devices))
    out.append(Scenario("foreign_same_key_on_slot_address", "foreign", _CASES["device"], copy, live,
                        note="перенос занимает запись на адресе, запись копии с тем же ключом снята"))
    # новое устройство слота на адресе прежнего
    live = _case(_clean_live(), "device")
    live = replace(live, devices=tuple(replace(d, address="10.8.1.10") if d.pub == key(11) else d
                                       for d in live.devices))
    out.append(Scenario("clean_device_on_slot_address", "clean", _CASES["device"], COPY, live,
                        note="запись копии своего слота занята переносом"))
    # слот снят после копии, другой заведён после неё; устройство нового — на адресе устройства снятого
    live = _case(_clean_live(), "removed")
    live = replace(live, devices=live.devices + (
        Device(5, key(14), 2, "Шлюз 2", "10.8.1.10", "2026-11-16T10:00:00+03:00", iface=""),),
        slots=(Slot(2, key(14), key(114), key(124), label="Дача"),), liveness=((2, 2, False, ""),))
    live = replace(live, devices=tuple(d for d in live.devices if d.pub != key(10)))
    out.append(Scenario("clean_removed_added_address", "clean", ((1, "removed"), (2, "added")), COPY, live,
                        note="устройство снятого слота копии не встаёт, слот при этом не снимается второй раз"))
    return out


SCENARIOS: tuple[Scenario, ...] = tuple(_grid() + _extras())


def by_name(name: str) -> Scenario:
    return next(s for s in SCENARIOS if s.name == name)
