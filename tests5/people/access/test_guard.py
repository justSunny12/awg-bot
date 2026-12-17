"""Проверки диспетчера (`access.Guard`): роль, вход, цель — и порядок причин отказа.

Цена ошибки: человек без роли узнаёт, через какой вход операция открыта; пользователь правит чужой профиль
или устройство; терминал без администратора делает больше, чем нужно установщику.
"""
from __future__ import annotations

import pytest

from awgbot.agent.access.needs import Seen
from awgbot.agent.access.model import HeldRef
from awgbot.proto.errors import ApiError

from ._make import Ports, access_stand, check, guard, toy_rules

ADMIN = Seen(participant=1, roles=["admin"], name="")
USER = Seen(participant=5, roles=[], name="")
ADMIN_USER = Seen(participant=7, roles=["admin"], name="")         # администратор со своим профилем
STRANGER_TG = "telegram:100200999"


def _why(e: pytest.ExceptionInfo[ApiError]) -> tuple[str, object]:
    return e.value.name, e.value.data.get("why")


@pytest.fixture
def world(tmp_path):
    """Стенд access: участники по привязке, профили и владение устройствами — подставными портами."""
    ports = Ports()
    people = {("cli", "root"): ADMIN, ("telegram", "100"): ADMIN, ("telegram", "500"): USER,
              ("telegram", "700"): ADMIN_USER}
    ports.actors.answer_with("of_actor", lambda provider, subject: people.get((provider, subject)))
    ports.actors.answer("unclaimed", False)
    profiles = {1: (None, None, ""), 5: (50, None, "Проба"), 7: (70, None, "")}
    ports.owners.answer_with("profile_of", lambda participant: profiles[participant])
    held = {50: [], 70: [], 60: [HeldRef(device=41, owner=80)]}
    ports.owners.answer_with("held", lambda holder: held.get(holder, []))
    devices = {40: (50, None), 41: (80, 50), 42: (80, None)}
    ports.owners.answer_with("device_owners", lambda device: devices.get(device, (None, None)))
    st, _ = access_stand(tmp_path, ports=ports)
    return guard(st)


def _refused(g, client, actor, op, **kw) -> tuple[str, object]:
    with pytest.raises(ApiError) as e:
        check(g, client, actor, op, **kw)
    return _why(e)


# ── порядок причин ───────────────────────────────────────────────────────────

def test_an_operation_without_a_rule_is_refused_first(tmp_path):
    """Без правила — `no_rule`, даже без актора: таблица роли — единственный источник прав."""
    ports = Ports()
    st, _ = access_stand(tmp_path, rules=toy_rules(drop=("chat_act",)), ports=ports)
    g = guard(st)
    assert _refused(g, "bot", None, "chat_act") == ("denied", "no_rule")
    assert _refused(g, "bot", "telegram:100", "chat_act") == ("denied", "no_rule")


def test_no_actor_is_refused_by_role(world):
    g = world
    assert _refused(g, "bot", None, "chat_act") == ("denied", "role")


def test_an_internal_operation_is_refused_by_role_even_to_the_admin(world):
    g = world
    assert _refused(g, "cli", "cli:root", "internal_act") == ("denied", "role")
    assert _refused(g, "bot", "telegram:100", "internal_act") == ("denied", "role")


def test_without_the_role_the_entry_is_not_told(world):
    """Посторонний на чужом входе слышит «нет роли», а не «не тот вход»: вход слышит только имеющий роль."""
    g = world
    assert _refused(g, "bot", STRANGER_TG, "term_act") == ("denied", "role")
    assert _refused(g, "bot", "telegram:500", "term_act") == ("denied", "role")


def test_with_the_role_and_the_wrong_entry_the_entry_is_told(world):
    g = world
    assert _refused(g, "bot", "telegram:100", "term_act") == ("denied", "via")
    assert _refused(g, "cli", "cli:root", "chat_act") == ("denied", "via")


def test_the_target_is_checked_last(world):
    """Роль и вход прошли — чужая цель отказывает только второй проверкой, после разбора."""
    g = world
    from ._make import toy_ops
    from awgbot.proto.dispatch import Session
    op = toy_ops()["toy.own_profile"]
    g.authorize(Session("bot"), "telegram:500", op)                       # первая проверка пропускает
    with pytest.raises(ApiError) as e:
        g.authorize_args(Session("bot"), "telegram:500", op, {"profile": 99})
    assert _why(e) == ("denied", "owner")


# ── роли и входы ─────────────────────────────────────────────────────────────

def test_the_admin_passes_terminal_actions_from_the_terminal_and_chat_actions_from_the_chat(world):
    g = world
    check(g, "cli", "cli:root", "term_act")
    check(g, "bot", "telegram:100", "chat_act")
    check(g, "bot", "telegram:100", "admin_read")
    check(g, "cli", "cli:root", "admin_read")                             # чтение без входа — любому входу


def test_the_admin_passes_an_action_on_the_host_from_the_terminal(world):
    check(world, "cli", "cli:root", "host_act")


def test_a_user_passes_a_read_open_to_anyone_with_a_participant(world):
    check(world, "bot", "telegram:500", "everyone_read")


def test_a_user_passes_a_chat_action_open_to_users_and_not_a_read_of_the_admin(world):
    g = world
    check(g, "bot", "telegram:500", "chat_act")
    assert _refused(g, "bot", "telegram:500", "admin_read") == ("denied", "role")


def test_a_stranger_passes_only_an_operation_open_to_anyone(world):
    g = world
    check(g, "bot", STRANGER_TG, "anyone_act")
    assert _refused(g, "bot", STRANGER_TG, "everyone_read") == ("denied", "role")


def test_the_adapter_actor_has_the_adapter_role_and_no_human_role(tmp_path):
    """Актор цикла интерфейса привязки не ищет: роль даёт префикс, участника у него нет (порт участников
    здесь не запрограммирован — обращение к нему провалит тест)."""
    ports = Ports()
    st, _ = access_stand(tmp_path, ports=ports)
    g = guard(st)
    check(g, "bot", "adapter:telegram", "adapter_act")
    assert _refused(g, "bot", "adapter:telegram", "admin_read") == ("denied", "role")
    assert _refused(g, "bot", "adapter:telegram", "everyone_read") == ("denied", "role")


def test_a_human_never_gets_the_adapter_role(world):
    g = world
    for actor in ("telegram:100", "telegram:500", "telegram:700", "cli:root"):
        client = "cli" if actor == "cli:root" else "bot"
        assert _refused(g, client, actor, "adapter_act") == ("denied", "role"), f"{actor} прошёл ролью адаптера"


# ── терминал до администратора ───────────────────────────────────────────────

@pytest.fixture
def unclaimed(tmp_path):
    ports = Ports()
    ports.actors.answer("of_actor", None)
    ports.actors.answer("unclaimed", True)
    st, _ = access_stand(tmp_path, ports=ports)
    return guard(st)


def test_before_the_admin_the_terminal_passes_operations_marked_unclaimed(unclaimed):
    g = unclaimed
    check(g, "cli", "cli:root", "unclaimed_act")
    check(g, "cli", "cli:root", "unclaimed_read")


def test_before_the_admin_the_terminal_is_refused_everything_else(unclaimed):
    g = unclaimed
    for op in ("term_act", "admin_read", "everyone_read", "host_act"):
        assert _refused(g, "cli", "cli:root", op) == ("denied", "role"), f"{op} открыта терминалу без администратора"


def test_before_the_admin_the_chat_gets_nothing_of_unclaimed(unclaimed):
    g = unclaimed
    assert _refused(g, "bot", STRANGER_TG, "unclaimed_act") == ("denied", "role")
    assert _refused(g, "bot", STRANGER_TG, "unclaimed_read") == ("denied", "role")


def test_once_someone_is_admin_unclaimed_no_longer_opens_the_terminal(tmp_path):
    """Роль `admin` у кого-то есть, а `cli:root` ничей — терминал больше ничего не получает «до администратора»."""
    ports = Ports()
    ports.actors.answer("of_actor", None)
    ports.actors.answer("unclaimed", False)
    st, _ = access_stand(tmp_path, ports=ports)
    assert _refused(guard(st), "cli", "cli:root", "unclaimed_act") == ("denied", "role")


def test_the_installer_participant_passes_the_terminal_by_its_role(tmp_path):
    """Участник установки: роль `admin` и привязка `cli:root` — терминал проходит ролью, всё, что открыто
    администратору с терминала, остаётся ему."""
    ports = Ports()
    ports.actors.answer_with("of_actor", lambda provider, subject: ADMIN if (provider, subject) == ("cli", "root")
                             else None)
    ports.actors.answer("unclaimed", False)
    ports.owners.answer("profile_of", (None, None, ""))
    ports.owners.answer("held", [])
    st, _ = access_stand(tmp_path, ports=ports)
    g = guard(st)
    for op in ("unclaimed_act", "unclaimed_read", "term_act", "admin_read"):
        check(g, "cli", "cli:root", op)


# ── цель ─────────────────────────────────────────────────────────────────────

def test_profile_target_own_passes_other_is_refused(world):
    g = world
    check(g, "bot", "telegram:500", "own_profile", profile=50)
    assert _refused(g, "bot", "telegram:500", "own_profile", profile=51) == ("denied", "owner")


def test_the_admin_does_not_prove_a_target_of_an_operation_his_role_opens(world):
    g = world
    check(g, "bot", "telegram:100", "own_profile", profile=51)


@pytest.mark.parametrize("value", [None, "50", True], ids=["none", "text", "bool"])
def test_without_a_number_the_target_is_refused_even_to_the_admin(world, value):
    g = world
    assert _refused(g, "bot", "telegram:100", "own_profile", profile=value) == ("denied", "owner")
    assert _refused(g, "bot", "telegram:500", "own_profile", profile=value) == ("denied", "owner")


def test_device_target_own_or_handed_passes_and_foreign_or_missing_is_refused(tmp_path):
    """Правило `device`: своё устройство и переданное профилю-держателю; чужое и несуществующее — одним словом."""
    ports = Ports()
    holder = Seen(participant=6, roles=[], name="")
    ports.actors.answer_with("of_actor", lambda provider, subject: {"500": USER, "600": holder}.get(subject))
    ports.actors.answer("unclaimed", False)
    ports.owners.answer_with("profile_of", lambda participant: {5: (50, None, ""), 6: (None, 60, "")}[participant])
    ports.owners.answer_with("held", lambda holder: {60: [HeldRef(device=41, owner=80)]}.get(holder, []))
    ports.owners.answer_with("device_owners", lambda device: {40: (50, None), 41: (80, 60), 42: (80, None)}
                             .get(device, (None, None)))
    st, _ = access_stand(tmp_path, ports=ports)
    g = guard(st)
    check(g, "bot", "telegram:500", "any_device", device=40)
    check(g, "bot", "telegram:600", "any_device", device=41)
    for actor, device in (("telegram:500", 42), ("telegram:500", 41), ("telegram:600", 40), ("telegram:500", 999)):
        assert _refused(g, "bot", actor, "any_device", device=device) == ("denied", "owner"), (actor, device)


def test_owned_target_is_only_a_device_of_the_own_profile_not_a_handed_one(tmp_path):
    ports = Ports()
    holder = Seen(participant=6, roles=[], name="")
    ports.actors.answer_with("of_actor", lambda provider, subject: {"500": USER, "600": holder}.get(subject))
    ports.actors.answer("unclaimed", False)
    ports.owners.answer_with("profile_of", lambda participant: {5: (50, None, ""), 6: (90, 60, "")}[participant])
    ports.owners.answer_with("held", lambda holder: {60: [HeldRef(device=41, owner=80)]}.get(holder, []))
    ports.owners.answer_with("device_owners", lambda device: {40: (50, None), 41: (80, 60)}.get(device, (None, None)))
    st, _ = access_stand(tmp_path, ports=ports)
    g = guard(st)
    check(g, "bot", "telegram:500", "owned_device", device=40)
    assert _refused(g, "bot", "telegram:600", "owned_device", device=41) == ("denied", "owner"), \
        "держатель правит переданное устройство как своё"


def test_self_and_donor_targets(tmp_path):
    """`self` — свой профиль или свой профиль-держатель; `donor` — ещё и владелец переданного устройства."""
    ports = Ports()
    holder = Seen(participant=6, roles=[], name="")
    ports.actors.answer("of_actor", holder)
    ports.actors.answer("unclaimed", False)
    ports.owners.answer("profile_of", (90, 60, ""))
    ports.owners.answer_with("held", lambda holder: {60: [HeldRef(device=41, owner=80)]}.get(holder, []))
    ports.owners.answer_with("device_owners", lambda device: {41: (80, 60)}.get(device, (None, None)))
    st, _ = access_stand(tmp_path, ports=ports)
    g = guard(st)
    check(g, "bot", "telegram:600", "self_profile", profile=90)
    check(g, "bot", "telegram:600", "self_profile", profile=60)
    assert _refused(g, "bot", "telegram:600", "self_profile", profile=80) == ("denied", "owner")
    for profile in (90, 60, 80):
        check(g, "bot", "telegram:600", "donor_profile", profile=profile)
    assert _refused(g, "bot", "telegram:600", "donor_profile", profile=81) == ("denied", "owner")


def test_the_admin_passing_by_the_user_role_proves_the_target(world):
    """Операцию, закрытую администратору, администратор со своим профилем проходит как пользователь — и цель
    доказывает как пользователь."""
    g = world
    check(g, "bot", "telegram:700", "user_profile", profile=70)
    assert _refused(g, "bot", "telegram:700", "user_profile", profile=50) == ("denied", "owner")


def test_the_admin_with_a_profile_does_not_prove_a_target_his_own_role_opens(world):
    g = world
    check(g, "bot", "telegram:700", "own_profile", profile=50)


# ── цель для журнала действий ────────────────────────────────────────────────

def test_the_target_for_the_action_log(world):
    g = world
    assert g.target_of("toy.own_profile", {"profile": 12}) == "profile:12"
    assert g.target_of("toy.any_device", {"device": 40}) == "device:40"
    assert g.target_of("toy.chat_act", {}) == ""


# ── сверка по названному правилу (запрос с адресатом на сервере) ───────────────

@pytest.mark.parametrize("actor, want", [("telegram:100", None), ("telegram:500", ("denied", "role")),
                                         (STRANGER_TG, ("denied", "role")), (None, ("denied", "role")),
                                         ("cli:root", ("denied", "via"))])
def test_a_named_rule_is_checked_like_the_rule_of_an_operation(world, actor, want):
    """`authorize_rule` — те же отказы, что у `authorize`: администратор из чата проходит, прочие — `role`,
    администратор с терминала — `via` (правило открыто только чату)."""
    from awgbot.agent.access.model import ADMINS, CHAT, Rule
    from awgbot.proto.dispatch import Session
    rule = Rule(roles=ADMINS, via=CHAT)
    if want is None:
        world.authorize_rule(Session("bot"), actor, rule)
        return
    with pytest.raises(ApiError) as e:
        world.authorize_rule(Session("bot"), actor, rule)
    assert _why(e) == want
