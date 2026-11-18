"""Проверки диспетчера (`access.Guard`): роль, вход, ограждение, цель — и порядок причин отказа.

Цена ошибки: человек без роли узнаёт, через какой вход операция открыта; пользователь правит чужой профиль
или устройство; терминал без администратора делает больше, чем нужно установщику; сервер без кворума
исполняет действие, которое под ограждением запрещено; неотвеченное ограждение превращается в «можно».
"""
from __future__ import annotations

import pytest

from awgbot.agent.access.api import Seen
from awgbot.agent.access.model import HeldRef
from awgbot.proto.errors import ApiError

from ._make import Ports, access_stand, check, guard, no_fence, toy_rules

ADMIN = Seen(participant=1, roles=["admin"], name="")
USER = Seen(participant=5, roles=[], name="")
PEER = Seen(participant=7, roles=["peer_admin"], name="")
STRANGER_TG = "telegram:100200999"


def _why(e: pytest.ExceptionInfo[ApiError]) -> tuple[str, object]:
    return e.value.name, e.value.data.get("why")


@pytest.fixture
def world(tmp_path):
    """Стенд access: участники по привязке, профили и владение устройствами — подставными портами."""
    ports = Ports()
    people = {("cli", "root"): ADMIN, ("telegram", "100"): ADMIN, ("telegram", "500"): USER,
              ("telegram", "700"): PEER}
    ports.actors.answer_with("of_actor", lambda provider, subject: people.get((provider, subject)))
    ports.actors.answer("unclaimed", False)
    profiles = {1: (None, None, ""), 5: (50, None, "Проба"), 7: (70, None, "")}
    ports.owners.answer_with("profile_of", lambda participant: profiles[participant])
    held = {50: [], 70: [], 60: [HeldRef(device=41, owner=80)]}
    ports.owners.answer_with("held", lambda holder: held.get(holder, []))
    devices = {40: (50, None), 41: (80, 50), 42: (80, None)}
    ports.owners.answer_with("device_owners", lambda device: devices.get(device, (None, None)))
    knob = Knob(False)
    ports.fence.answer_with("fenced", knob)
    st, _ = access_stand(tmp_path, ports=ports)
    return guard(st), knob


class Knob:
    """Ответ порта ограждения, который тест меняет по ходу: значение или исключение."""

    def __init__(self, value: object) -> None:
        self.value = value

    def __call__(self) -> bool:
        if isinstance(self.value, BaseException):
            raise self.value
        return bool(self.value)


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
    g, _ = world
    assert _refused(g, "bot", None, "chat_act") == ("denied", "role")


def test_an_internal_operation_is_refused_by_role_even_to_the_admin(world):
    g, _ = world
    assert _refused(g, "cli", "cli:root", "internal_act") == ("denied", "role")
    assert _refused(g, "bot", "telegram:100", "internal_act") == ("denied", "role")


def test_without_the_role_the_entry_is_not_told(world):
    """Посторонний на чужом входе слышит «нет роли», а не «не тот вход»: вход слышит только имеющий роль."""
    g, _ = world
    assert _refused(g, "bot", STRANGER_TG, "term_act") == ("denied", "role")
    assert _refused(g, "bot", "telegram:500", "term_act") == ("denied", "role")


def test_with_the_role_and_the_wrong_entry_the_entry_is_told(world):
    g, _ = world
    assert _refused(g, "bot", "telegram:100", "term_act") == ("denied", "via")
    assert _refused(g, "cli", "cli:root", "chat_act") == ("denied", "via")


def test_the_entry_is_checked_before_the_fence(world):
    g, knob = world
    knob.value = True
    assert _refused(g, "bot", "telegram:100", "term_act") == ("denied", "via")


def test_the_target_is_checked_last(world):
    """Роль, вход и ограждение прошли — чужая цель отказывает только второй проверкой, после разбора."""
    g, _ = world
    from ._make import toy_ops
    from awgbot.proto.dispatch import Session
    op = toy_ops()["toy.own_profile"]
    g.authorize(Session("bot"), "telegram:500", op)                       # первая проверка пропускает
    with pytest.raises(ApiError) as e:
        g.authorize_args(Session("bot"), "telegram:500", op, {"profile": 99})
    assert _why(e) == ("denied", "owner")


# ── роли и входы ─────────────────────────────────────────────────────────────

def test_the_admin_passes_terminal_actions_from_the_terminal_and_chat_actions_from_the_chat(world):
    g, _ = world
    check(g, "cli", "cli:root", "term_act")
    check(g, "bot", "telegram:100", "chat_act")
    check(g, "bot", "telegram:100", "admin_read")
    check(g, "cli", "cli:root", "admin_read")                             # чтение без входа — любому входу


def test_a_user_passes_a_chat_action_open_to_users_and_not_a_read_of_the_admin(world):
    g, _ = world
    check(g, "bot", "telegram:500", "chat_act")
    assert _refused(g, "bot", "telegram:500", "admin_read") == ("denied", "role")


def test_a_stranger_passes_only_an_operation_open_to_anyone(world):
    g, _ = world
    check(g, "bot", STRANGER_TG, "anyone_act")
    assert _refused(g, "bot", STRANGER_TG, "everyone_read") == ("denied", "role")


def test_the_adapter_actor_has_the_adapter_role_and_no_human_role(tmp_path):
    """Актор цикла интерфейса привязки не ищет: роль даёт префикс, участника у него нет (порт участников
    здесь не запрограммирован — обращение к нему провалит тест)."""
    ports = Ports()
    ports.fence.answer("fenced", False)
    st, _ = access_stand(tmp_path, ports=ports)
    g = guard(st)
    check(g, "bot", "adapter:telegram", "adapter_act")
    assert _refused(g, "bot", "adapter:telegram", "admin_read") == ("denied", "role")
    assert _refused(g, "bot", "adapter:telegram", "everyone_read") == ("denied", "role")


def test_a_human_never_gets_the_adapter_role(world):
    g, _ = world
    for actor in ("telegram:100", "telegram:500", "telegram:700", "cli:root"):
        client = "cli" if actor == "cli:root" else "bot"
        assert _refused(g, client, actor, "adapter_act") == ("denied", "role"), f"{actor} прошёл ролью адаптера"


# ── терминал до администратора ───────────────────────────────────────────────

@pytest.fixture
def unclaimed(tmp_path):
    ports = Ports()
    ports.actors.answer("of_actor", None)
    ports.actors.answer("unclaimed", True)
    knob = Knob(False)
    ports.fence.answer_with("fenced", knob)
    st, _ = access_stand(tmp_path, ports=ports)
    return guard(st), knob


def test_before_the_admin_the_terminal_passes_operations_marked_unclaimed(unclaimed):
    g, _ = unclaimed
    check(g, "cli", "cli:root", "unclaimed_act")
    check(g, "cli", "cli:root", "unclaimed_read")


def test_before_the_admin_the_terminal_is_refused_everything_else(unclaimed):
    g, _ = unclaimed
    for op in ("term_act", "admin_read", "everyone_read", "unfenced_act"):
        assert _refused(g, "cli", "cli:root", op) == ("denied", "role"), f"{op} открыта терминалу без администратора"


def test_before_the_admin_the_chat_gets_nothing_of_unclaimed(unclaimed):
    g, _ = unclaimed
    assert _refused(g, "bot", STRANGER_TG, "unclaimed_act") == ("denied", "role")
    assert _refused(g, "bot", STRANGER_TG, "unclaimed_read") == ("denied", "role")


def test_once_someone_is_admin_unclaimed_no_longer_opens_the_terminal(tmp_path):
    """Роль `admin` у кого-то есть, а `cli:root` ничей — терминал больше ничего не получает «до администратора»."""
    ports = Ports()
    ports.actors.answer("of_actor", None)
    ports.actors.answer("unclaimed", False)
    ports.fence.answer("fenced", False)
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
    ports.fence.answer("fenced", False)
    st, _ = access_stand(tmp_path, ports=ports)
    g = guard(st)
    for op in ("unclaimed_act", "unclaimed_read", "term_act", "admin_read"):
        check(g, "cli", "cli:root", op)


# ── ограждение ───────────────────────────────────────────────────────────────

def test_a_fenced_server_refuses_actions_not_marked_fenced(world):
    g, knob = world
    knob.value = True
    assert _refused(g, "cli", "cli:root", "term_act") == ("denied", "fenced")
    assert _refused(g, "bot", "telegram:500", "chat_act") == ("denied", "fenced")


def test_a_fenced_server_runs_actions_marked_fenced_and_every_read(world):
    g, knob = world
    knob.value = True
    check(g, "cli", "cli:root", "fenced_act")
    check(g, "bot", "telegram:100", "admin_read")
    check(g, "bot", "telegram:500", "everyone_read")


@pytest.mark.parametrize("error", [RuntimeError("порт молчит"), TimeoutError(),
                                   ApiError("unavailable", {"why": "timeout"}), ValueError("ответ не разобран")],
                         ids=["runtime", "timeout", "unavailable", "any"])
def test_an_unanswered_fence_leaves_the_action_undone(world, error):
    """«Не узнать ≠ нет»: не ответивший порт ограждения — не «ограждения нет»."""
    g, knob = world
    knob.value = error
    assert _refused(g, "cli", "cli:root", "term_act") == ("unavailable", "fence")


def test_an_unanswered_fence_does_not_close_reads(world):
    g, knob = world
    knob.value = RuntimeError("порт молчит")
    check(g, "bot", "telegram:100", "admin_read")


def test_an_unbound_fence_is_an_assembly_error_not_unavailable(tmp_path):
    """Непоставленный порт ограждения — ошибка сборки: «не узнал» на каждом действии спрятало бы её."""
    from awgbot.agent.access import build as access_build
    from awgbot.agent.kernel.wiring import AssemblyError
    from tests5.kit import bound, stand, unbound
    ports = Ports()
    ports.actors.answer("of_actor", ADMIN)
    ports.actors.answer("unclaimed", False)
    ports.owners.answer("profile_of", (None, None, ""))
    ports.owners.answer("held", [])
    st = stand(access_build.build, "access", tmp_path, rules=toy_rules(),
               actors=bound(ports.actors, "access.actors"), owners=bound(ports.owners, "access.owners"),
               fence=unbound("access.fence"))
    with pytest.raises(AssemblyError):
        check(guard(st), "cli", "cli:root", "term_act")
    check(guard(st), "bot", "telegram:100", "admin_read")           # чтения порт ограждения не спрашивают


def test_without_a_pair_there_is_no_fence(tmp_path):
    ports = Ports(fence=no_fence())
    ports.actors.answer("of_actor", ADMIN)
    ports.actors.answer("unclaimed", False)
    ports.owners.answer("profile_of", (None, None, ""))
    ports.owners.answer("held", [])
    st, _ = access_stand(tmp_path, ports=ports)
    check(guard(st), "cli", "cli:root", "term_act")


# ── цель ─────────────────────────────────────────────────────────────────────

def test_profile_target_own_passes_other_is_refused(world):
    g, _ = world
    check(g, "bot", "telegram:500", "own_profile", profile=50)
    assert _refused(g, "bot", "telegram:500", "own_profile", profile=51) == ("denied", "owner")


def test_the_admin_does_not_prove_a_target_of_an_operation_his_role_opens(world):
    g, _ = world
    check(g, "bot", "telegram:100", "own_profile", profile=51)


@pytest.mark.parametrize("value", [None, "50", True], ids=["none", "text", "bool"])
def test_without_a_number_the_target_is_refused_even_to_the_admin(world, value):
    g, _ = world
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
    ports.fence.answer("fenced", False)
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
    ports.fence.answer("fenced", False)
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
    ports.fence.answer("fenced", False)
    st, _ = access_stand(tmp_path, ports=ports)
    g = guard(st)
    check(g, "bot", "telegram:600", "self_profile", profile=90)
    check(g, "bot", "telegram:600", "self_profile", profile=60)
    assert _refused(g, "bot", "telegram:600", "self_profile", profile=80) == ("denied", "owner")
    for profile in (90, 60, 80):
        check(g, "bot", "telegram:600", "donor_profile", profile=profile)
    assert _refused(g, "bot", "telegram:600", "donor_profile", profile=81) == ("denied", "owner")


def test_the_peer_admin_passing_by_the_user_role_proves_the_target(world):
    """Администратор второго сервера со своим профилем здесь — пользователь: цель доказывает как пользователь."""
    g, _ = world
    check(g, "bot", "telegram:700", "own_profile", profile=70)
    assert _refused(g, "bot", "telegram:700", "own_profile", profile=50) == ("denied", "owner")


def test_the_peer_admin_does_not_prove_a_target_his_own_role_opens(world):
    g, _ = world
    check(g, "bot", "telegram:700", "staff_profile", profile=50)


# ── цель для журнала действий ────────────────────────────────────────────────

def test_the_target_for_the_action_log(world):
    g, _ = world
    assert g.target_of("toy.own_profile", {"profile": 12}) == "profile:12"
    assert g.target_of("toy.any_device", {"device": 40}) == "device:40"
    assert g.target_of("toy.chat_act", {}) == ""
