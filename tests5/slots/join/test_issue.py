"""Выдача команды подключения шлюза (`join_issue`, `join_peek`, `join_command`, `joins`, `join`) — до прихода
шлюза: что ставит служба хоста, что несёт токен, какие отказы и что после них остаётся.

Цена ошибки: команда ставит шлюзу не тот выпуск или линк не на те ключи — шлюз не поднимется; команда выдана без
карантина файервола — с линка на ключах токена сервер пускает всё; после отказа на хосте висит линк со штампом
сопряжения, а номер слота занят навсегда; закрытый ключ шлюзовой стороны оказывается в событии или в данных
отказа — то есть в чате и журналах.
"""
from __future__ import annotations

import pytest

from awgbot.agent.slots import model as m
from awgbot.agent.wire import envelope
from awgbot.core.model import Ran
from awgbot.core.update.model import UpdateState
from awgbot.proto.errors import ApiError
from awgbot.proto.release import VERSION
from tests5.kit import refused

from .._make import SERVER_HOST, TOKEN, link_name, link_of, sides, why
from ._make import (JOIN_REPO, JOIN_TTL_S, UNDO_NEW_FIRST, UNDO_NEW_NEXT, expires_moment, expires_unix, fields, link_steps,
                    secrets_in, three_slots, token_of)

PROGRESS = "evt_gateway_join_progress"


# ── норма ────────────────────────────────────────────────────────────────────

def test_a_new_command_stages_the_link_of_the_next_slot_on_token_keys(w):
    issued = w.issue()
    stage = w.trail.of("link.slot_join")[0]
    link, port, cidr = link_of(1)
    assert (str(stage["link"].iface), int(stage["link"].port), str(stage["link"].net)) == (link, port, cidr)
    assert stage["step"] == "stage" and stage["join"] == issued.join.id, "штамп сопряжения — номер заявки"
    assert not stage.get("replace"), "у нового слота откладывать нечего"


def test_the_quarantine_is_put_before_the_command_is_given(w):
    """Порт `Filter.refresh` — после шага линка: таблица файервола видит штамп сопряжения и держит карантин."""
    w.issue()
    assert w.trail.index("link.slot_join") < w.trail.index("filter.refresh"), "карантин раньше линка заявки"


def test_the_join_record_of_a_new_slot(w):
    issued = w.issue()
    j = issued.join
    assert (j.slot, j.kind, j.state, j.row, j.version, j.kit, j.left, j.hosts) == \
        (1, "new", "waiting", False, VERSION, False, m.JOIN_TRIES, [])
    assert j.expires_at == expires_moment(), "заявка живёт час"
    assert len(j.id) == 16 and all(c in "0123456789abcdef" for c in j.id)
    assert issued.replaced is None
    assert w.slots.joins() == [j] and w.slots.join(1) == j


def test_a_new_slot_has_no_row_before_the_code(w):
    """Карантин до кода: строки слота нет, устройство не заведено, слот никому не виден."""
    before = list(w.devices.all())
    w.issue()
    assert w.slots.list() == []
    with pytest.raises(ApiError) as e:
        w.slots.get(1)
    assert why(e) == ("failed", m.NO_SLOT)
    assert list(w.devices.all()) == before, "устройство шлюза заведено до верного кода"


def test_the_token_carries_what_the_gateway_needs_to_raise_the_link(w):
    issued = w.issue()
    tok = token_of(issued)
    link, port, cidr = link_of(1)
    gw = w.gws[1]
    assert (tok.slot, tok.join_id, tok.version) == (1, issued.join.id, VERSION)
    assert tok.expires == expires_unix(), "срок в токене — тот же час"
    assert (tok.host, tok.link_port, tok.channel_port) == (SERVER_HOST, port, m.CHANNEL_PORT.default)
    assert tok.gw_addr == sides(cidr)[1], "адрес шлюза — вторая сторона /30 линка"
    assert tok.gw_priv == gw.priv_bytes(), "закрытый ключ токена — не шлюзовой стороны линка"
    assert envelope.channel_key(gw.priv) == gw.key, "ключ канала сопряжения не выводится из ключа токена"


def test_the_token_names_the_release_the_server_gives(w):
    """Правило 41: команда ставит ровно выпуск, названный сервером; своей сборки нет в открытом доступе — набор."""
    w.up.set("releases.for_join", m.JoinRelease(version="4.9.0.7", kit=True, repo=JOIN_REPO))
    issued = w.issue()
    assert token_of(issued).version == "4.9.0.7"
    assert (issued.join.version, issued.join.kit) == ("4.9.0.7", True)


def test_the_command_takes_the_installer_from_the_repository_the_port_names(w):
    """Репозиторий выпусков — из порта `Releases` (настройка модуля обновлений), а не строка в коде слотов."""
    w.up.set("releases.for_join", m.JoinRelease(version=VERSION, kit=False, repo="example-org/awg-fork"))
    issued = w.issue()
    assert "https://raw.githubusercontent.com/example-org/awg-fork/main/install/" in issued.command
    assert w.slots.join_command(1, issued.join.id) == issued.command, "команда заново — из другого репозитория"


def test_a_release_without_a_repository_gives_no_command(w):
    w.admin_device("Pi1")
    w.up.set("releases.for_join", m.JoinRelease(version=VERSION, kit=False))
    e = _issue_refused(w)
    assert (e.name, e.data.get("why")) == ("failed", m.RELEASE)
    assert w.slots.joins() == [] and "link.slot_join" not in w.trail.names("core")


def test_the_command_again_is_the_same_command(w):
    issued = w.issue()
    assert w.slots.join_command(1, issued.join.id) == issued.command
    assert w.slots.join_command(1, "f" * 16) is None, "команда чужой заявки"
    assert w.slots.join_command(2, issued.join.id) is None


def test_the_issued_step_is_told_once_without_secrets(w):
    issued = w.issue()
    got = w.events("slots").of(PROGRESS)
    assert [e.variant for e in got] == ["issued"]
    f = fields(got[0])
    assert (f["slot"], f["join"], f["state"]) == (1, issued.join.id, "waiting")
    gw = w.gws[1]
    assert secrets_in(w.events("slots").emitted, "AWGJ1", gw.priv, token_of(issued).gw_priv.hex()) == [], \
        "секрет команды подключения попал в событие"


def test_a_second_new_command_takes_the_next_slot(w):
    first = w.issue()
    assert w.slots.join_peek() == 2, "номер открытой заявки выдан второй раз"
    second = w.issue()
    assert (first.join.slot, second.join.slot) == (1, 2)
    assert {j.slot for j in w.slots.joins()} == {1, 2}


def test_a_bot_choice_without_token_is_a_gateway_without_bot(w):
    assert w.issue().join.no_bot is True


def test_a_bot_choice_with_a_token_is_not_botless(w):
    assert w.issue(bot=m.BotChoice(token=TOKEN)).join.no_bot is False


# ── замена устройства и «настроить заново» ───────────────────────────────────

def test_a_replacement_sets_the_old_keys_aside(w):
    w.slot(1)
    w.trail.clear()
    issued = w.issue("replace", 1)
    stage = w.trail.of("link.slot_join")[0]
    assert stage["step"] == "stage" and stage["replace"] is True, "прежние ключи не отложены — отмене нечего вернуть"
    assert (issued.join.kind, issued.join.row) == ("replace", True)
    assert w.slots.get(1).replacing is True


def test_a_new_command_of_the_slot_replaces_the_old_one(w):
    w.slot(1)
    old = w.issue("replace", 1)
    new = w.issue("replace", 1)
    assert new.replaced == old.join.id and new.join.id != old.join.id
    assert [j.id for j in w.slots.joins()] == [new.join.id]
    assert w.slots.join_command(1, old.join.id) is None, "команда прежней заявки ещё действует"
    assert w.slots.join_wait(1, old.join.id) == "gone"


def test_same_device_again(w):
    d = w.admin_device("Pi1")
    w.slot(1, d)
    issued = w.issue("same", 1)
    assert issued.join.kind == "same" and w.slots.get(1).device == d


def test_a_rejoin_of_the_same_device_takes_the_slot_out_of_the_transit(w):
    """Повторное подключение того же устройства — замена ключей: до их фиксации слот не сосед по связи подсетей."""
    d = w.admin_device("Pi1")
    w.slot(1, d, lan=["192.168.1.0/24"], lan_mode=True)
    w.slot(2, lan=["192.168.2.0/24"], lan_mode=True)
    w.slot(3, lan=["192.168.3.0/24"], lan_mode=True)
    assert 1 in [p.slot for p in w.slots.peers(2).peers]
    w.issue("same", 1)
    assert w.slots.get(1).replacing is True, "повторное подключение не названо заменой"
    assert 1 not in [p.slot for p in w.slots.peers(2).peers], "слот в замене ключей остался соседом"


# ── выбор номера ─────────────────────────────────────────────────────────────

def test_peek_names_the_first_free_number(w):
    assert w.slots.join_peek() == 1
    w.slot(1)
    assert w.slots.join_peek() == 2


def test_peek_skips_a_number_with_a_tail(make):
    """Номер с хвостом (токен бота без строки и без заявки) новому слоту не выдаётся."""
    w = make(settings=three_slots())
    w.slot(1)
    w.token_put(2, TOKEN)
    assert w.slots.join_peek() == 3


def test_the_links_tick_takes_a_token_tail_and_frees_the_number(make):
    w = make(settings=three_slots())
    w.slot(1)
    w.token_put(2, TOKEN)
    w.tick("slots.links")
    assert w.secrets().get("GW_BOT_TOKEN_2") is None, "токен без слота пережил такт хвостов"
    assert w.slots.join_peek() == 2


def test_a_token_put_before_the_command_keeps_its_number(make):
    """Токен, записанный `join_bot_put` под ещё не выданную команду, — не хвост: команда встаёт на тот же номер."""
    w = make(settings=three_slots())
    w.slot(1)
    n = w.slots.join_peek()
    with w.acts():
        w.slots.join_bot_put(n, TOKEN)
    assert w.slots.join_peek() == n, "номер с токеном, введённым до команды, ушёл в хвосты"
    w.tick("slots.links")
    assert w.secrets().get(f"GW_BOT_TOKEN_{n}") == TOKEN, "такт хвостов снял токен будущего слота"
    assert w.issue(slot=None).join.slot == n


def test_the_token_put_before_the_command_is_a_tail_after_the_join_term(make):
    w = make(settings=three_slots())
    w.slot(1)
    with w.acts():
        w.slots.join_bot_put(2, TOKEN)
    w.clock.shift(seconds=JOIN_TTL_S + 60)
    assert w.slots.join_peek() == 3, "отметка токена старше срока заявки держит номер"
    w.tick("slots.links")
    assert w.secrets().get("GW_BOT_TOKEN_2") is None


def test_a_cancelled_command_leaves_the_token_its_number_until_the_term(make):
    w = make(settings=three_slots())
    w.slot(1)
    with w.acts():
        w.slots.join_bot_put(2, TOKEN)
    j = w.issue().join
    assert j.slot == 2
    with w.acts():
        w.slots.join_cancel(2, j.id)
    assert w.slots.join_peek() == 2, "после отмены токен, введённый к команде, стал хвостом раньше срока"
    w.clock.shift(seconds=JOIN_TTL_S + 60)
    assert w.slots.join_peek() == 3


def test_peek_and_issue_refuse_at_the_ceiling(make):
    w = make(settings={"app.routing.gateways_max": 1})
    w.slot(1)
    with pytest.raises(ApiError) as e:
        w.slots.join_peek()
    assert why(e) == ("failed", m.LIMIT)
    assert (e.value.data.get("limit"), e.value.data.get("max")) == ("max", 1)
    w.prepare(2)
    with w.acts(), pytest.raises(ApiError) as e:
        w.slots.join_issue("new", None, None, m.BotChoice(token=None))
    assert why(e) == ("failed", m.LIMIT)
    assert "link.slot_join" not in w.trail.names("core")


# ── отказы до шагов хоста ────────────────────────────────────────────────────

def _issue_refused(w, **kw):
    w.prepare(1)
    with w.acts():
        e = refused(w.slots.join_issue, kw.get("kind", "new"), kw.get("slot"), kw.get("device"),
                    m.BotChoice(token=None))
    return e


def test_no_admin_profile_no_command(w):
    e = _issue_refused(w)
    assert (e.name, e.data.get("why")) == ("failed", m.NO_ADMIN)
    assert w.slots.joins() == [] and "link.slot_join" not in w.trail.names("core")


def test_during_the_fleet_no_command_and_no_number(w):
    w.admin_device("Pi1")
    w.up.set("releases.running", True)
    e = _issue_refused(w)
    assert (e.name, e.data.get("why")) == ("failed", m.FLEET)
    with pytest.raises(ApiError) as p:
        w.slots.join_peek()
    assert why(p) == ("failed", m.FLEET)
    assert "link.slot_join" not in w.trail.names("core")


def test_during_an_install_no_command_and_no_number(w):
    """Правило 45: служба хоста отвечает «идёт установка» — `installing`."""
    w.admin_device("Pi1")
    w.host_answer("update.state", UpdateState(busy=True))
    e = _issue_refused(w)
    assert (e.name, e.data.get("why")) == ("failed", m.INSTALLING)
    with pytest.raises(ApiError) as p:
        w.slots.join_peek()
    assert why(p) == ("failed", m.INSTALLING)
    assert "link.slot_join" not in w.trail.names("core")


def test_an_unknown_install_state_is_not_free(w):
    """«Не узнать ≠ нет»: чтение состояния установки отказало — команда не выдаётся, отказ службы хоста."""
    w.admin_device("Pi1")
    w.host_refuse("update.state", "unavailable", why="connect")
    e = _issue_refused(w)
    assert (e.name, e.data.get("op")) == ("unavailable", "update.state")
    assert "link.slot_join" not in w.trail.names("core")


def test_an_unknown_release_gives_no_command(w):
    w.admin_device("Pi1")
    w.up.set("releases.for_join", None)
    e = _issue_refused(w)
    assert (e.name, e.data.get("why")) == ("failed", m.RELEASE)
    assert w.slots.joins() == []


def test_a_device_of_another_slot_is_refused(w):
    d1 = w.admin_device("Pi1")
    w.slot(1, d1)
    w.prepare(2)
    with w.acts(), pytest.raises(ApiError) as e:
        w.slots.join_issue("new", None, d1, m.BotChoice(token=None))
    assert why(e) == ("failed", m.DEVICE) and e.value.data.get("device") == "busy"


def test_a_device_of_a_user_is_refused(w):
    w.admin_device("Pi1")
    user = w.user(5, "Ann")
    with w.acts():
        dev = w.devices.add(user, "phone").id
    w.prepare(1)
    with w.acts(), pytest.raises(ApiError) as e:
        w.slots.join_issue("new", None, dev, m.BotChoice(token=None))
    assert why(e) == ("failed", m.DEVICE) and e.value.data.get("device") == "foreign"


def test_replacing_a_missing_slot_is_refused(w):
    w.admin_device("Pi1")
    w.prepare(2)
    with w.acts(), pytest.raises(ApiError) as e:
        w.slots.join_issue("replace", 2, None, m.BotChoice(token=None))
    assert why(e) == ("failed", m.NO_SLOT)


# ── отказы на шагах ──────────────────────────────────────────────────────────

def test_a_refused_filter_takes_the_link_back_and_gives_no_command(w):
    """Команда без карантина не выдаётся: файервол не обновился — линк назад, `filter`."""
    w.admin_device("Pi1")
    w.up.fail("filter.refresh", ApiError("failed", {"why": "DUMMY_table"}))
    e = _issue_refused(w)
    assert (e.name, e.data.get("why")) == ("failed", m.FILTER)
    steps = link_steps(w, link_name(1))
    assert steps[0] == ("link.slot_join", "stage")
    assert UNDO_NEW_FIRST in steps[1:], f"линк на ключах токена остался после отказа файервола: {steps}"
    assert w.slots.joins() == [] and w.slots.list() == []
    assert secrets_in(e.data, "AWGJ1", w.gws[1].priv) == [], "секрет команды — в данных отказа"
    assert w.events("slots").of(PROGRESS) == [], "о выданной команде сказано, хотя её нет"


def test_a_refused_stage_is_a_host_refusal_and_leaves_nothing(w):
    w.admin_device("Pi1")
    w.host_answer("link.slot_join", lambda **a: Ran(end="refused", why="port_taken", text="DUMMY")
                  if a["step"] == "stage" else Ran(end="ok", how="nothing"))
    e = _issue_refused(w)
    assert (e.name, e.data.get("via"), e.data.get("op"), e.data.get("why")) == \
        ("unavailable", "core", "link.slot_join", "port_taken")
    assert "filter.refresh" not in w.trail.names("port"), "карантин ставили линку, который не встал"
    assert w.slots.joins() == []
    assert w.slots.join_peek() == 1, "номер после отказа занят"


def test_a_busy_host_is_a_host_refusal(w):
    w.admin_device("Pi1")
    w.host_refuse("link.slot_join", "busy", why="locked")
    e = _issue_refused(w)
    assert (e.name, e.data.get("code")) == ("unavailable", "busy")
    assert w.slots.joins() == []


def test_a_refused_filter_takes_a_second_link_away(w):
    """Новый не первый слот: линк заявки после отказа файервола снимается (`link.slot_rollback`), а не
    переводится на новые ключи."""
    w.slot(1)
    w.prepare(2)
    w.up.fail("filter.refresh", ApiError("failed", {"why": "DUMMY_table"}))
    with w.acts():
        e = refused(w.slots.join_issue, "new", None, None, m.BotChoice(token=None))
    assert (e.name, e.data.get("why")) == ("failed", m.FILTER)
    assert UNDO_NEW_NEXT in link_steps(w, link_name(2))
    assert ("link.slot_reset", "") not in link_steps(w, link_name(2))


# ── кандидаты ────────────────────────────────────────────────────────────────

def test_candidates_are_admin_devices_without_a_slot(w):
    d1, d2 = w.admin_device("Pi1"), w.admin_device("Pi2")
    w.slot(1, d1)
    user = w.user(5, "Ann")
    with w.acts():
        w.devices.add(user, "phone")
    got = w.slots.candidates()
    dev2 = w.devices.get(d2)
    assert got == [m.Candidate(id=d2, name="Pi2", address=dev2.address)], "кандидат — устройство слота или чужое"


def test_no_devices_no_candidates(w):
    assert w.slots.candidates() == []
