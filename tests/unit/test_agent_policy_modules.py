"""Политика прав модулей агента users, devices, blocks, configs, peers,
subscription, traffic, notify.mail и slots: кто вправе звать каждую операцию и на
какой цели — таблицей, выписанной здесь руками по договорам модулей, и
проверкой настоящей политики модулем прав со стенда.

Таблица не выводится из записей политики: выведенная, она повторила бы любую
ошибку записи. Ожидание по строке — кто проходит проверку по роли (до
аргументов) и какое правило цели действует после разбора аргументов.

Цена ошибки: операция администратора, открытая пользователю, — он продлевает
себе подписку или снимает предел трафика; правило цели слабее нужного —
пользователь читает и правит чужой профиль или чужое устройство; держатель,
принятый за хозяина, переименовывает переданное ему устройство или отдаёт его
третьему, а снимает — не только своё переданное; операция «модуль — модулю», открытая с провода, — клиент двигает
маску причин, сбрасывает месяц или снимает приостановку мимо модуля, который
за это отвечает; разные отказы на чужое и несуществующее — по ответам
перебираются номера чужих профилей и устройств.
"""
from __future__ import annotations

import importlib
import inspect

import pytest

from awgbot.agent.access.model import OWNER, ROLE
from awgbot.proto.errors import ApiError
from awgbot.proto.ops import ops_of
from tests.accessstand import (FOREIGN_DEVICE, FOREIGN_PROFILE, HELD_DEVICE, HOLDER_PROFILE, OWN_DEVICE, SESSION,
                               USER_PROFILE, AccessStand, op)

pytestmark = pytest.mark.unit

MODULES = {
    "users": "awgbot.agent.users.api", "devices": "awgbot.agent.devices.api", "blocks": "awgbot.agent.blocks.api",
    "configs": "awgbot.agent.configs.api", "peers": "awgbot.agent.peers.api",
    "subscription": "awgbot.agent.subscription.api", "traffic": "awgbot.agent.traffic.api",
    "notify.mail": "awgbot.agent.notify.mail.api", "routing": "awgbot.agent.routing.api",
    "slots": "awgbot.agent.slots.api",
}

KINDS = ("stranger", "user", "holder", "admin_tg", "admin_cli", "peer_admin", "key_user", "key_admin", "guest",
         "nobody")

# Кто проходит проверку по роли — виды участников стенда, выписанные явно.
NOBODY: frozenset[str] = frozenset()                     # только модули агента в своём процессе
ADMIN = frozenset({"admin_tg", "admin_cli", "key_admin"})
OWNER_TOO = ADMIN | {"user", "key_user"}                 # и владелец профиля
HOLDER_TOO = OWNER_TOO | {"holder"}                      # и держатель переданного устройства

# Правило цели: None — цель не проверяется; profile — свой профиль; self — свой профиль или
# свой профиль-держатель; device — своё или переданное устройство; owned — устройство своего
# профиля (переданное — нельзя).
EXPECT: dict[str, tuple[frozenset[str], str | None]] = {
    # users: профилями распоряжается администратор, пользователь видит свой, держатель — свой держатель
    "users.get": (HOLDER_TOO, "self"),
    "users.list": (ADMIN, None),
    "users.recipients": (ADMIN, None),                   # адресаты объявления
    "users.admin": (ADMIN, None),
    "users.of_participant": (NOBODY, None),              # для проверки прав и whoami
    "users.service": (ADMIN, None),                      # номер служебного: «без профиля» на экранах
    "users.create": (ADMIN, None),
    "users.invite": (ADMIN, None),
    "users.name_put": (ADMIN, None),
    "users.limit_put": (ADMIN, None),
    "users.remove": (ADMIN, None),
    "users.admin_ensure": (NOBODY, None),
    "users.holder_ensure": (NOBODY, None),
    "users.mask_put": (NOBODY, None),                    # маску пишет только модуль блокировок
    "users.claimed": (NOBODY, None),                     # достройщик identity.claim
    # devices: своими устройствами — владелец; держателю — смотреть и получать конфиг
    "devices.get": (HOLDER_TOO, "device"),
    "devices.list": (OWNER_TOO, "profile"),
    "devices.held": (OWNER_TOO, "profile"),              # пользователь держит переданное своим профилем
    "devices.count": (OWNER_TOO, "profile"),
    "devices.owners": (NOBODY, None),
    "devices.wire": (NOBODY, None),
    "devices.secret": (NOBODY, None),                    # ключи — только сборке конфига
    "devices.add": (OWNER_TOO, "profile"),
    "devices.add_handover": (OWNER_TOO, "profile"),      # устройство для передачи — как новое устройство
    "devices.remove": (HOLDER_TOO, "device"),           # держатель снимает переданное ему (экран держателя)
    "devices.rename": (OWNER_TOO, "owned"),
    "devices.rekey": (ADMIN, None),
    "devices.move": (ADMIN, None),                       # к другому владельцу
    "devices.handover": (OWNER_TOO, "owned"),            # код передачи выпускает владелец
    "devices.handover_regenerate": (OWNER_TOO, "owned"),  # и выпускает заново
    "devices.parties": (HOLDER_TOO, "device"),           # стороны — тем, кто устройство видит
    "devices.donor": (HOLDER_TOO, "device"),             # подписка владельца — главная держателя
    "devices.mask_put": (NOBODY, None),
    "devices.lost": (NOBODY, None),                      # сверка пиров
    "devices.quarantine": (NOBODY, None),                # сверка пиров
    "devices.claimed": (NOBODY, None),
    # blocks: устройство — владелец, держатель, администратор; профиль — администратор
    "blocks.device_block": (HOLDER_TOO, "device"),
    "blocks.device_unblock": (HOLDER_TOO, "device"),
    "blocks.profile_block": (ADMIN, None),
    "blocks.profile_unblock": (ADMIN, None),
    "blocks.device_put": (NOBODY, None),                 # следствия подписки и трафика
    "blocks.profile_put": (NOBODY, None),
    "blocks.device_inherit": (NOBODY, None),
    "blocks.device_follow": (NOBODY, None),
    # configs: конфиг устройства — человеку, конфиг слота — набору шлюза
    "configs.of_device": (HOLDER_TOO, "device"),
    "configs.of_gateway": (NOBODY, None),
    # peers: сверки — такты агента
    "peers.sweep": (NOBODY, None),
    "peers.blocks_sync": (NOBODY, None),
    # subscription: сроком распоряжается администратор; владелец видит свой срок,
    # берёт отсрочку и приостановку
    "subscription.get": (HOLDER_TOO, "self"),
    "subscription.remaining": (ADMIN, None),
    "subscription.pause_available": (OWNER_TOO, "profile"),
    "subscription.warned": (OWNER_TOO, "profile"),       # «🟡 истекает» — на экранах владельца
    "subscription.expiring": (ADMIN, None),              # перечень для панели
    "subscription.days_plan": (ADMIN, None),
    "subscription.credit_for": (NOBODY, None),
    "subscription.extend_kinds": (ADMIN, None),          # перечень сроков — экрану продления администратора
    "subscription.start": (ADMIN, None),
    "subscription.extend": (ADMIN, None),
    "subscription.dates_put": (ADMIN, None),
    "subscription.days_add": (ADMIN, None),
    "subscription.grace_take": (OWNER_TOO, "profile"),
    "subscription.pause": (OWNER_TOO, "profile"),
    "subscription.resume": (OWNER_TOO, "profile"),
    "subscription.pause_admin": (NOBODY, None),          # вместе с блокировкой профиля
    "subscription.resume_by_code": (NOBODY, None),       # код из письма предъявляет модуль почты
    "subscription.code_live": (NOBODY, None),
    "subscription.expiry_tick": (NOBODY, None),
    "subscription.pause_tick": (NOBODY, None),
    # traffic: пределы — администратор; свой расход — владелец и держатель устройства
    "traffic.month": (HOLDER_TOO, "self"),
    "traffic.of_device": (HOLDER_TOO, "device"),
    "traffic.owner_limit": (HOLDER_TOO, "device"),     # «в пределах лимита профиля» на карточке
    "traffic.of_devices": (OWNER_TOO, "profile"),
    "traffic.month_total": (ADMIN, None),
    "traffic.rf_by_profile": (ADMIN, None),
    "traffic.months": (ADMIN, None),
    "traffic.online": (ADMIN, None),
    "traffic.rf_shown": (ADMIN, None),
    "traffic.bonus": (ADMIN, None),
    "traffic.bonus_parse": (ADMIN, None),
    "traffic.limit_device_put": (OWNER_TOO, "owned"),  # и владелец — своему устройству
    "traffic.limit_profile_put": (ADMIN, None),
    "traffic.period_reset": (NOBODY, None),
    "traffic.poll": (NOBODY, None),
    "traffic.limits_tick": (NOBODY, None),
    "traffic.month_reset": (NOBODY, None),
    # notify.mail: ящик — администратор; куда слать код выхода, видит и владелец
    "notify.mail.box": (ADMIN, None),
    "notify.mail.put": (ADMIN, None),
    "notify.mail.forget": (ADMIN, None),
    "notify.mail.check": (ADMIN, None),
    "notify.mail.last_check": (ADMIN, None),
    "notify.mail.send_test": (ADMIN, None),
    "notify.mail.resume_where": (OWNER_TOO, None),
    "notify.mail.fallback_on": (NOBODY, None),
    "notify.mail.send": (NOBODY, None),
    "notify.mail.resume_tick": (NOBODY, None),
    # routing: включение, разрешение и переключение — администратор; переключатели, раздел и личный
    # список — владелец и держатель на своём (держатель — на профиле-держателе); счёт и строка
    # «работает» отдельным чтением — владелец
    "routing.state": (ADMIN, None),
    "routing.provision": (ADMIN, None),
    "routing.probe": (ADMIN, None),
    "routing.switch": (ADMIN, None),
    "routing.profiles_put": (ADMIN, None),
    "routing.counts": (OWNER_TOO, "profile"),
    "routing.device_put": (HOLDER_TOO, "device"),
    "routing.devices_put": (NOBODY, None),               # пачка без субъекта — прежнему слою в процессе
    "routing.subject_put": (HOLDER_TOO, "self"),         # пачка своего субъекта; устройства — проверяет тело
    "routing.health": (OWNER_TOO, "profile"),
    "routing.shown": (HOLDER_TOO, "self"),
    "routing.panel": (HOLDER_TOO, "self"),
    "routing.grantable": (ADMIN, None),
    "routing.admin_shown": (ADMIN, None),
    "routing.params": (ADMIN, None),
    "routing.domains": (HOLDER_TOO, "self"),
    "routing.domains_add": (HOLDER_TOO, "self"),
    "routing.domain_remove": (HOLDER_TOO, "self"),
    "routing.domains_clear": (HOLDER_TOO, "self"),
    "routing.lists_refresh": (ADMIN, None),
    # slots: слоты шлюзов и их экраны — администратор
    "slots.list": (ADMIN, None),
    "slots.get": (ADMIN, None),
    "slots.channel": (ADMIN, None),
    "slots.card": (ADMIN, None),
    "slots.overview": (ADMIN, None),                     # строки экрана «🛰 Шлюзы»
    "slots.resolver": (ADMIN, None),
    "slots.peers": (ADMIN, None),
    "slots.peer_nets": (ADMIN, None),
    "slots.drift": (ADMIN, None),
    "slots.by_device": (ADMIN, None),
    "slots.rekey_slots": (ADMIN, None),
    "slots.token_slots": (ADMIN, None),
    "slots.old_uplink": (ADMIN, None),
    "slots.smb_tunnel": (ADMIN, None),
    "slots.bot": (ADMIN, None),
    "slots.join": (ADMIN, None),
    "slots.join_wait": (ADMIN, None),
    "slots.join_command": (ADMIN, None),
    "slots.join_peek": (ADMIN, None),
    "slots.candidates": (ADMIN, None),
    "slots.remove": (ADMIN, None),
    "slots.prefer": (ADMIN, None),
    "slots.label": (ADMIN, None),
    "slots.lan_nets": (ADMIN, None),
    "slots.lan_mode": (ADMIN, None),
    "slots.ping": (ADMIN, None),
    "slots.rekey_state": (ADMIN, None),
    "slots.rekey": (ADMIN, None),
    "slots.rekey_cancel": (ADMIN, None),
    "slots.join_issue": (ADMIN, None),
    "slots.join_code": (ADMIN, None),
    "slots.join_cancel": (ADMIN, None),
    "slots.join_message": (ADMIN, None),
    "slots.join_bot_put": (ADMIN, None),
    "slots.bot_put": (ADMIN, None),
    "slots.bot_off": (ADMIN, None),
    "slots.smb_tunnel_put": (ADMIN, None),
}

NOWHERE = 999
PROFILES = {"own": USER_PROFILE, "holder_profile": HOLDER_PROFILE, "foreign": FOREIGN_PROFILE, "nowhere": NOWHERE}
DEVICES = {"own": OWN_DEVICE, "held": HELD_DEVICE, "foreign": FOREIGN_DEVICE, "nowhere": NOWHERE}
# что пропускает правило цели не-администратору: вид участника → какие цели
PASSES = {
    "profile": {"user": {"own"}, "key_user": {"own"}, "holder": set()},
    "self": {"user": {"own"}, "key_user": {"own"}, "holder": {"holder_profile"}},
    "device": {"user": {"own"}, "key_user": {"own"}, "holder": {"held"}},
    "owned": {"user": {"own"}, "key_user": {"own"}, "holder": set()},
}


def _contract_ops() -> dict[str, inspect.Signature]:
    out: dict[str, inspect.Signature] = {}
    for module, path in MODULES.items():
        api = importlib.import_module(path).Api
        out.update({f"{module}.{name}": inspect.signature(fn) for name, fn in ops_of(api, module).items()})
    return out


SIGNATURES = _contract_ops()


@pytest.fixture(scope="module")
def stand(tmp_path_factory):
    s = AccessStand(tmp_path_factory.mktemp("modules") / "a.db")
    yield s
    s.close()


def by_role(stand: AccessStand, name: str, actor: str | None) -> str | None:
    try:
        stand.access.authorize(SESSION, actor, op(name))
    except ApiError as e:
        assert e.name == "denied" and set(e.data) == {"why"}, e
        return str(e.data["why"])
    return None


def by_target(stand: AccessStand, name: str, actor: str | None, kwargs: dict) -> str | None:
    try:
        stand.access.authorize_args(SESSION, actor, op(name), kwargs)
    except ApiError as e:
        assert e.name == "denied" and set(e.data) == {"why"}, e
        return str(e.data["why"])
    return None


def _profile_arg(params) -> str:
    """Аргумент с профилем-целью: `profile`, у перечня переданного — `holder`."""
    return "profile" if "profile" in params or "holder" not in params else "holder"


def targets(name: str) -> list[tuple[str, dict]]:
    """Цели операции, на которых проверяется правило: по аргументу договора."""
    params = SIGNATURES[name].parameters
    rule = EXPECT[name][1]
    arg = "device" if rule in ("device", "owned") else _profile_arg(params) if rule in ("profile", "self") else None
    if arg is None:
        arg = "device" if "device" in params else "profile" if "profile" in params else None
    if arg is None:
        return [("—", {})]
    assert arg in params, f"{name}: правило цели названо, а аргумента {arg} в договоре нет"
    pool = DEVICES if arg == "device" else PROFILES
    return [(label, {arg: value}) for label, value in pool.items()]


def want_target(name: str, kind: str, label: str) -> str | None:
    rule = EXPECT[name][1]
    if rule is None or kind in ADMIN:
        return None
    return None if label in PASSES[rule][kind] else OWNER


ROWS = [(name, kind) for name in sorted(EXPECT) for kind in KINDS]
TARGET_ROWS = [(name, kind, label, kwargs) for name in sorted(EXPECT) for kind in sorted(EXPECT[name][0])
               for label, kwargs in targets(name)]


# ── таблица ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name, kind", ROWS)
def test_the_role_check_lets_through_exactly_who_the_table_names(stand, name, kind):
    """Проверка по роли до аргументов: кого нет в строке — `role`, кто есть — проходит."""
    want = None if kind in EXPECT[name][0] else ROLE
    assert by_role(stand, name, stand.people.actors[kind]) == want, (name, kind)


@pytest.mark.parametrize("name, kind, label, kwargs", TARGET_ROWS)
def test_the_target_check_lets_through_exactly_the_targets_the_table_names(stand, name, kind, label, kwargs):
    """Проверка по цели после аргументов — для тех, кто прошёл проверку по роли."""
    got = by_target(stand, name, stand.people.actors[kind], kwargs)
    assert got == want_target(name, kind, label), (name, kind, label)


def test_every_operation_of_the_nine_contracts_has_a_row_in_the_table():
    """Новая операция без строки — её права никто не проверил."""
    missing = sorted(set(SIGNATURES) - set(EXPECT))
    extra = sorted(set(EXPECT) - set(SIGNATURES))
    assert not missing, f"операции без строки в таблице: {missing}"
    assert not extra, f"строки таблицы без операции в договоре: {extra}"
    assert len(EXPECT) == 152, len(EXPECT)


# ── отдельные случаи ─────────────────────────────────────────────────────────

OWN_OPS = sorted(n for n, (who, _) in EXPECT.items() if not who)
EVERY_SIDE = ("admin_tg", "admin_cli", "key_admin", "key_user", "peer_admin", "user", "holder", "stranger", "guest")


@pytest.mark.parametrize("name", OWN_OPS)
def test_operations_for_the_agent_modules_are_closed_to_everybody_on_the_wire(stand, name):
    """Администратор, терминал сервера, ключ API, гостевая сторона — всем одно `role`."""
    refused = {kind: by_role(stand, name, stand.people.actors[kind]) for kind in EVERY_SIDE}
    refused["guest:other"] = by_role(stand, name, "guest:peer")
    refused["system"] = by_role(stand, name, "system:reserve")
    assert set(refused.values()) == {ROLE}, refused


@pytest.mark.parametrize("name", ["devices.get", "configs.of_device", "traffic.of_device", "blocks.device_block",
                                  "blocks.device_unblock"])
def test_the_holder_sees_and_blocks_the_device_handed_to_him(stand, name):
    holder = stand.people.actors["holder"]
    assert by_role(stand, name, holder) is None, name
    assert by_target(stand, name, holder, {"device": HELD_DEVICE}) is None, name
    for other in (OWN_DEVICE, FOREIGN_DEVICE, NOWHERE):
        assert by_target(stand, name, holder, {"device": other}) == OWNER, (name, other)


def test_the_holder_removes_the_device_handed_to_him_and_no_other(stand):
    """«🗑 Удалить» держателя — снятие переданного ему устройства; устройство пользователя, чужое
    и несуществующее — отказ по цели одним словом."""
    holder = stand.people.actors["holder"]
    assert by_role(stand, "devices.remove", holder) is None
    assert by_target(stand, "devices.remove", holder, {"device": HELD_DEVICE}) is None
    for other in (OWN_DEVICE, FOREIGN_DEVICE, NOWHERE):
        assert by_target(stand, "devices.remove", holder, {"device": other}) == OWNER, other


@pytest.mark.parametrize("name", ["devices.rename", "devices.handover"])
def test_the_holder_neither_renames_nor_hands_on_the_device_handed_to_him(stand, name):
    """Отказ и по роли, и по цели: держатель, у которого появится и свой профиль, хозяином
    переданного не станет."""
    holder = stand.people.actors["holder"]
    assert by_role(stand, name, holder) == ROLE, name
    assert by_target(stand, name, holder, {"device": HELD_DEVICE}) == OWNER, name
    owner_of_nothing = stand.people.actors["user"]
    assert by_target(stand, name, owner_of_nothing, {"device": HELD_DEVICE}) == OWNER, \
        f"{name}: устройство профиля 51 у держателя — не устройство пользователя 50"


TARGETED = sorted(n for n, (_, rule) in EXPECT.items() if rule is not None)


@pytest.mark.parametrize("kind", ["user", "key_user"])
@pytest.mark.parametrize("name", TARGETED)
def test_the_user_is_refused_any_foreign_target_alike_with_a_missing_one(stand, name, kind):
    actor = stand.people.actors[kind]
    arg = "device" if EXPECT[name][1] in ("device", "owned") else _profile_arg(SIGNATURES[name].parameters)
    foreign = FOREIGN_DEVICE if arg == "device" else FOREIGN_PROFILE
    seen = set()
    for target in (foreign, NOWHERE):
        with pytest.raises(ApiError) as e:
            stand.access.authorize_args(SESSION, actor, op(name), {arg: target})
        assert e.value.data["why"] == OWNER, (name, target)
        seen.add((e.value.name, tuple(sorted(e.value.data.items())), str(e.value)))
    assert len(seen) == 1, f"{name}: чужое и несуществующее различимы по отказу: {seen}"


@pytest.mark.parametrize("name", ["subscription.get", "subscription.pause_available",
                                  "subscription.warned", "traffic.month", "traffic.of_devices"])
def test_terms_and_traffic_of_a_profile_are_read_by_its_owner_only(stand, name):
    user = stand.people.actors["user"]
    assert by_role(stand, name, user) is None, name
    assert by_target(stand, name, user, {"profile": USER_PROFILE}) is None, name
    for other in (FOREIGN_PROFILE, HOLDER_PROFILE, NOWHERE):
        assert by_target(stand, name, user, {"profile": other}) == OWNER, (name, other)


def test_terms_and_traffic_of_the_whole_server_are_for_the_administrator(stand):
    """Сводные чтения по всем профилям не берут цели — значит, только администратору."""
    for name in ("subscription.remaining", "subscription.expiring", "subscription.days_plan", "traffic.month_total",
                 "traffic.rf_by_profile"):
        for kind in ("user", "key_user", "holder", "peer_admin", "stranger"):
            assert by_role(stand, name, stand.people.actors[kind]) == ROLE, (name, kind)
        for kind in sorted(ADMIN):
            assert by_role(stand, name, stand.people.actors[kind]) is None, (name, kind)


@pytest.mark.parametrize("name", ["users.get", "subscription.get", "traffic.month"])
def test_the_holder_reads_his_own_holder_profile_and_no_other(stand, name):
    """Держатель видит свой профиль-держатель — без него экран держателя пуст. Профиль владельца
    переданного ему устройства, профиль пользователя и чужой — нет, тем же словом, что несуществующий."""
    holder = stand.people.actors["holder"]
    donor = stand.owners.devices[HELD_DEVICE][0]
    assert by_role(stand, name, holder) is None, name
    assert by_target(stand, name, holder, {"profile": HOLDER_PROFILE}) is None, name
    for other in (donor, USER_PROFILE, FOREIGN_PROFILE, NOWHERE):
        assert by_target(stand, name, holder, {"profile": other}) == OWNER, (name, other)


def test_the_holder_rule_widens_only_the_three_reads_of_the_profile_view(stand):
    """Своё правило держателю — только трём чтениям вида профиля: перечень и счёт устройств по
    профилю, расход по профилю, приостановка и новое устройство ему по-прежнему закрыты ролью."""
    holder = stand.people.actors["holder"]
    for name in ("devices.list", "devices.count", "devices.held", "traffic.of_devices", "subscription.pause",
                 "subscription.pause_available", "devices.add"):
        assert by_role(stand, name, holder) == ROLE, name


def test_the_owner_sets_the_traffic_limit_of_his_device_but_not_of_a_held_or_foreign_one(stand):
    user, holder = stand.people.actors["user"], stand.people.actors["holder"]
    name = "traffic.limit_device_put"
    assert by_target(stand, name, user, {"device": OWN_DEVICE}) is None
    for other in (HELD_DEVICE, FOREIGN_DEVICE, NOWHERE):
        assert by_target(stand, name, user, {"device": other}) == OWNER, other
    assert by_role(stand, name, holder) == ROLE
