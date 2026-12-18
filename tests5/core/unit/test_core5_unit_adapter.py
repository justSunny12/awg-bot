"""`unit.adapter_put`, `adapter_settle`, `adapter_off` — файл и юнит адаптера части бота:
токен — дескриптором, прежний файл отложен до итога, итог называет агент.

Цена ошибки: токен в данных отказа или в журнале — секрет бота в журналах и у бота в чате;
файл, оставшийся новым после отказа `systemctl`, — бот не поднимается ни на новом, ни на
прежнем токене; отказ итога без прежнего файла, не выключивший адаптер, — юнит бота крутится
на непринятом токене; повтор итога, выключивший работающий адаптер, — бот пропадает после
удачной смены токена.
"""
from __future__ import annotations

import os

import pytest

from awgbot.core.unit.model import SECRET_MAX

from tests5.kit.core import contract, outcome

CORE_CONF = "/etc/awg-bot/core"                 # каталог настроек службы хоста: файл адаптера части бота

TOKEN = "123456789:DUMMY_DUMMY_DUMMY_DUMMY_AAAA"
TOKEN2 = "987654321:DUMMY_DUMMY_DUMMY_DUMMY_BBBB"
ENV = f"{CORE_CONF}/bot.env"


def _put(caller, token=TOKEN, raw=None):
    fd = contract.scratch_fd(raw if raw is not None else (token + "\n").encode())
    try:
        return caller.call("unit.adapter_put", adapter="telegram", secret=fd)
    finally:
        os.close(fd)


def _put_refused(caller, raw):
    fd = contract.scratch_fd(raw)
    try:
        return caller.refused("unit.adapter_put", adapter="telegram", secret=fd)
    finally:
        os.close(fd)


def _verbs(system):
    return [next((a for a in c.args if not a.startswith("-")), "") for c in system.calls("systemctl")]


def _no_token(err, *tokens):
    for token in (TOKEN, TOKEN2, *tokens):
        if len(token) >= 8:                     # короткие обрывки встречаются в любом тексте
            assert token not in repr(err.data), f"токен ушёл в данные отказа: {err!r}"


def test_the_first_put_lays_a_private_file_says_no_previous_and_enables_and_restarts(core_system, core_as):
    core_system.install("systemctl")
    got = _put(core_as("agent"))
    assert got.prev is False, got
    assert TOKEN in core_system.read(ENV).decode() and core_system.mode(ENV) == 0o600
    verbs = _verbs(core_system)
    assert "enable" in verbs and "restart" in verbs and verbs.index("enable") < verbs.index("restart"), verbs


@pytest.mark.parametrize("raw", [b"", b"not-a-token\n", b"123:short\n", "١٢٣٤:DUMMY_DUMMY_DUMMY_DUMMY_AAAA".encode(),
                                 b"123456789 DUMMY_DUMMY_DUMMY_DUMMY_AAAA\n", b"x" * (SECRET_MAX + 1)])
def test_a_token_off_the_form_is_refused_and_touches_nothing(core_system, core_as, raw):
    core_system.install("systemctl")
    caller = core_as("agent")
    caller.hello()
    before = (len(core_system.calls()), core_system.tree(CORE_CONF))
    err = _put_refused(caller, raw)
    outcome.assert_refusal(err, "invalid", "shape", path="secret")
    assert (len(core_system.calls()), core_system.tree(CORE_CONF)) == before
    _no_token(err, raw.decode("utf-8", "replace").strip())


def test_spaces_around_the_token_do_not_count(core_system, core_as):
    core_system.install("systemctl")
    _put(core_as("agent"), raw=f"  {TOKEN}\n\n".encode())
    assert TOKEN in core_system.read(ENV).decode()


def test_a_descriptor_that_is_not_a_regular_file_is_refused(core_system, core_as):
    core_system.install("systemctl")
    r, w = os.pipe()
    try:
        os.write(w, (TOKEN + "\n").encode())
        os.close(w)
        err = core_as("agent").refused("unit.adapter_put", adapter="telegram", secret=r)
    finally:
        os.close(r)
    outcome.assert_refusal(err, "invalid", "shape", path="secret")
    assert not core_system.exists(ENV)


def test_a_second_put_keeps_the_previous_aside_and_a_refusal_brings_it_back(core_system, core_as):
    core_system.install("systemctl")
    agent = core_as("agent")
    _put(agent, TOKEN)
    assert agent.call("unit.adapter_settle", adapter="telegram", accepted=True) == "kept"
    assert _put(agent, TOKEN2).prev is True
    assert TOKEN2 in core_system.read(ENV).decode()
    assert agent.call("unit.adapter_settle", adapter="telegram", accepted=False) == "restored"
    assert TOKEN in core_system.read(ENV).decode() and TOKEN2 not in core_system.read(ENV).decode()
    assert _verbs(core_system)[-1] == "restart", "после возврата прежнего файла юнит не перезапущен"


def test_a_second_put_before_the_verdict_counts_the_same_previous(core_system, core_as):
    """Второе включение до итога: прежним остаётся последний принятый."""
    core_system.install("systemctl")
    agent = core_as("agent")
    _put(agent, TOKEN)
    agent.call("unit.adapter_settle", adapter="telegram", accepted=True)
    _put(agent, TOKEN2)
    _put(agent, "555555555:DUMMY_DUMMY_DUMMY_DUMMY_CCCC")
    assert agent.call("unit.adapter_settle", adapter="telegram", accepted=False) == "restored"
    assert TOKEN in core_system.read(ENV).decode()


def test_a_refused_verdict_without_a_previous_turns_the_adapter_off(core_system, core_as):
    core_system.install("systemctl")
    agent = core_as("agent")
    _put(agent, TOKEN)
    assert agent.call("unit.adapter_settle", adapter="telegram", accepted=False) == "off"
    assert not core_system.exists(ENV)
    verbs = _verbs(core_system)
    assert "stop" in verbs and "disable" in verbs, verbs


def test_a_verdict_nobody_waits_for_is_idle_and_touches_nothing(core_system, core_as):
    core_system.install("systemctl")
    agent = core_as("agent")
    _put(agent, TOKEN)
    agent.call("unit.adapter_settle", adapter="telegram", accepted=True)
    before = (len(core_system.calls()), core_system.tree(CORE_CONF))
    assert agent.call("unit.adapter_settle", adapter="telegram", accepted=False) == "idle"
    assert (len(core_system.calls()), core_system.tree(CORE_CONF)) == before, "повтор итога тронул адаптер"


@pytest.mark.parametrize("verb", ["enable", "restart"])
def test_a_refused_enable_or_restart_puts_back_what_was_aside(core_system, core_as, verb):
    core_system.install("systemctl")
    agent = core_as("agent")
    _put(agent, TOKEN)
    agent.call("unit.adapter_settle", adapter="telegram", accepted=True)
    core_system.program("systemctl", code=1, err=f"Failed to {verb} unit\n", has=[verb])
    fd = contract.scratch_fd((TOKEN2 + "\n").encode())
    try:
        err = agent.refused("unit.adapter_put", adapter="telegram", secret=fd)
    finally:
        os.close(fd)
    outcome.assert_refusal(err, "failed", verb)
    _no_token(err)
    assert TOKEN in core_system.read(ENV).decode() and TOKEN2 not in core_system.read(ENV).decode()


def test_a_link_in_place_of_the_directory_is_failed_write_and_nothing_is_written(core_system, core_as, tmp_path):
    core_system.install("systemctl")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    core_system.link(CORE_CONF, str(elsewhere))
    fd = contract.scratch_fd((TOKEN + "\n").encode())
    try:
        err = core_as("agent").refused("unit.adapter_put", adapter="telegram", secret=fd)
    finally:
        os.close(fd)
    outcome.assert_refusal(err, "failed", "write")
    _no_token(err)
    assert list(elsewhere.iterdir()) == [], "запись прошла по ссылке"


def test_a_previous_that_is_not_a_regular_file_fails_the_verdict_and_touches_nothing(core_system, core_as):
    core_system.install("systemctl")
    agent = core_as("agent")
    _put(agent, TOKEN)
    agent.call("unit.adapter_settle", adapter="telegram", accepted=True)
    _put(agent, TOKEN2)
    aside = [p for p in core_system.tree(CORE_CONF) if p != ENV and not p.endswith("display.yaml")]
    assert aside, "прежний файл не отложен рядом"
    for p in aside:
        core_system.remove(p)
        core_system.dir(p)
    before = core_system.read(ENV)
    err = agent.refused("unit.adapter_settle", adapter="telegram", accepted=False)
    outcome.assert_refusal(err, "failed", "prev")
    assert core_system.read(ENV) == before


# ── adapter_off ──────────────────────────────────────────────────────────────
def test_off_stops_disables_and_removes_the_file(core_system, core_as):
    core_system.install("systemctl")
    agent = core_as("agent")
    _put(agent, TOKEN)
    agent.call("unit.adapter_settle", adapter="telegram", accepted=True)
    assert agent.call("unit.adapter_off", adapter="telegram") is True
    assert not core_system.exists(ENV)
    assert {"stop", "disable"} <= set(_verbs(core_system))


def test_off_without_a_file_does_the_same_and_says_false(core_system, core_as):
    core_system.install("systemctl")
    assert core_as("agent").call("unit.adapter_off", adapter="telegram") is False
    assert {"stop", "disable"} <= set(_verbs(core_system))


@pytest.mark.parametrize("verb", ["stop", "disable"])
def test_a_refused_stop_or_disable_keeps_the_file(core_system, core_as, verb):
    core_system.install("systemctl")
    agent = core_as("agent")
    _put(agent, TOKEN)
    agent.call("unit.adapter_settle", adapter="telegram", accepted=True)
    core_system.program("systemctl", code=1, err=f"Failed to {verb} unit\n", has=[verb])
    err = agent.refused("unit.adapter_off", adapter="telegram")
    outcome.assert_refusal(err, "failed", verb)
    assert TOKEN in core_system.read(ENV).decode()


def test_an_adapter_off_the_list_is_refused_by_the_wire(core_as):
    with pytest.raises(Exception) as e:
        core_as("agent").raw("unit.adapter_off", {"adapter": "slack"})
    assert getattr(e.value, "name", None) == "invalid", e.value


def test_the_adapter_file_lies_in_a_root_only_directory_not_in_the_bot_directory(core_system, core_as):
    """Файл окружения юнита части бота systemd читает от root со следованием ссылкам: в каталоге
    бота его пользователь поставил бы на место файла ссылку на секреты агента. Файл — в каталоге
    настроек службы хоста (0700)."""
    core_system.install("systemctl")
    _put(core_as("agent"))
    assert core_system.mode(CORE_CONF) == 0o700 and core_system.mode(ENV) == 0o600
    assert not core_system.exists("/etc/awg-bot/bot/bot.env"), "файл адаптера лёг в каталог части бота"


# ── включение по лежащему файлу (`adapter_on`) ───────────────────────────────

def _on(caller):
    return caller.call("unit.adapter_on", adapter="telegram")


def test_on_with_a_lying_file_enables_and_restarts_and_leaves_the_file_as_it_is(core_system, core_as):
    core_system.install("systemctl")
    core_system.dir(CORE_CONF, mode=0o700)
    core_system.file(ENV, f"BOT_TOKEN={TOKEN}\n", mode=0o600)
    before = core_system.tree(CORE_CONF)
    assert _on(core_as("agent")) is None
    verbs = _verbs(core_system)
    assert verbs.index("enable") < verbs.index("restart"), verbs
    assert core_system.tree(CORE_CONF) == before, "включение без смены тронуло файлы адаптера"


@pytest.mark.parametrize("lay", ["absent", "shape", "two-lines", "link"])
def test_on_without_a_usable_file_is_refused_and_runs_nothing(core_system, core_as, tmp_path, lay):
    core_system.install("systemctl")
    core_system.dir(CORE_CONF, mode=0o700)
    if lay == "shape":
        core_system.file(ENV, "BOT_TOKEN=DUMMY\n", mode=0o600)
    elif lay == "two-lines":
        core_system.file(ENV, f"BOT_TOKEN={TOKEN}\nOTHER=DUMMY\n", mode=0o600)
    elif lay == "link":
        core_system.file("/root/elsewhere", f"BOT_TOKEN={TOKEN}\n", mode=0o600)
        core_system.link(ENV, str(core_system.path("/root/elsewhere")))
    caller = core_as("agent")
    caller.hello()
    before = len(core_system.calls())
    err = caller.refused("unit.adapter_on", adapter="telegram")
    outcome.assert_refusal(err, "failed", "absent")
    assert len(core_system.calls()) == before, "без годного файла запущен systemctl"
    _no_token(err)


BODY = "DUMMY_DUMMY_DUMMY_DU"                   # 20 знаков тела — нижняя граница


@pytest.mark.parametrize("token, ok", [("1" * 20 + ":" + BODY, True), ("1" * 21 + ":" + BODY, False),
                                       ("1234:" + BODY, False), ("12345:" + BODY[:-1], False)])
def test_a_lying_file_is_usable_by_the_one_form_of_the_token(core_system, core_as, token, ok):
    """Годен ли лежащий файл — та же форма токена, что при постановке (`proto.types.bot_token`)."""
    core_system.install("systemctl")
    core_system.dir(CORE_CONF, mode=0o700)
    core_system.file(ENV, f"BOT_TOKEN={token}\n", mode=0o600)
    caller = core_as("agent")
    if ok:
        assert _on(caller) is None
        return
    caller.hello()
    outcome.assert_refusal(caller.refused("unit.adapter_on", adapter="telegram"), "failed", "absent")


def test_on_while_a_put_waits_for_its_verdict_is_refused(core_system, core_as):
    """Не принятый ещё токен — не «лежащий»: включение без смены его не поднимает."""
    core_system.install("systemctl")
    agent = core_as("agent")
    _put(agent, TOKEN)
    before = (len(core_system.calls()), core_system.tree(CORE_CONF))
    err = agent.refused("unit.adapter_on", adapter="telegram")
    outcome.assert_refusal(err, "failed", "absent")
    assert (len(core_system.calls()), core_system.tree(CORE_CONF)) == before


def test_on_after_an_accepted_put_restarts_on_the_same_file(core_system, core_as):
    core_system.install("systemctl")
    agent = core_as("agent")
    _put(agent, TOKEN)
    agent.call("unit.adapter_settle", adapter="telegram", accepted=True)
    _on(agent)
    assert _verbs(core_system)[-2:] == ["enable", "restart"]
    assert TOKEN in core_system.read(ENV).decode()


def test_gateway_refuses_adapter_put(core_gateway, core_system, core_as):
    core_system.install("systemctl")
    caller = core_as("agent")
    caller.hello()
    before = len(core_system.calls()), core_system.tree(CORE_CONF)
    err = _put_refused(caller, TOKEN.encode())
    assert err.name == "unknown_op"
    assert (len(core_system.calls()), core_system.tree(CORE_CONF)) == before
