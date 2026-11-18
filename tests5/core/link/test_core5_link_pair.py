"""`link`: линк пары серверов — `pair_stage`, `pair_join`, `pair_peer_put`, `pair_endpoint_put`,
`pair_rekey_stage`, `pair_rekey`, `pair_rollback`, `pair_state`, `pair_keys`.

Ключи второй стороны — только у удавшегося прогона и только типом (`PairKeys`); закрытый ключ
своей стороны агенту не отдаётся; ключи идут скрипту окружением, не аргументами; вывод
чистится от ключей до обрезки.

Цена ошибки: ключи второй стороны из сорвавшегося прогона — приглашение везёт ключи линка,
который не встал, и пара не сопрягается; свой закрытый ключ в ответе — он в базе агента и в
журнале; ключ в аргументах скрипта — виден любому `ps` на сервере; адрес второй стороны,
записанный поверх идущей смены ключей, — новые ключи ложатся с прежним адресом, пара рвётся.
"""
from __future__ import annotations

import pytest

from tests5.core.iface import _make as kernel
from tests5.core.link import _make as mk
from tests5.kit.core import outcome


@pytest.fixture()
def scripts(core_system):
    mk.install(core_system)
    return core_system


# ── pair_stage, pair_rekey_stage ─────────────────────────────────────────────
def test_stage_answers_the_keys_of_the_other_side_and_never_its_own_private_key(scripts, core_as):
    mk.answer(scripts, mk.PAIR, out=mk.pair_out(psk=False) + "stage: ok\n")
    got = core_as("agent").call("link.pair_stage", link=mk.pair())
    outcome.assert_ran(got.ran, "ok", how="staged")
    k = got.keys
    assert k is not None and (k.self_pub, k.peer_pub, k.peer_priv, k.psk) == (mk.PUB, mk.PEER_PUB, mk.PEER_PRIV,
                                                                             None), k
    assert k.obf == mk.OBF, k.obf
    assert mk.PRIV not in repr(got), "закрытый ключ своей стороны ушёл агенту"
    assert mk.PEER_PRIV not in got.ran.text and mk.PRIV not in got.ran.text, "ключи в тексте исхода"


def test_rekey_stage_hands_the_shared_key_too(scripts, core_as):
    mk.answer(scripts, mk.PAIR, out=mk.pair_out(psk=True) + "rekey: staged\n")
    got = core_as("agent").call("link.pair_rekey_stage", link=mk.pair(pair_id=None))
    outcome.assert_ran(got.ran, "ok", how="staged")
    assert got.keys is not None and got.keys.psk == mk.PSK


@pytest.mark.parametrize("why", ["arg_missing", "tool_missing", "link_down", "self_install"])
def test_a_failed_stage_hands_no_keys_even_if_it_printed_them(scripts, core_as, why):
    mk.answer(scripts, mk.PAIR, out=mk.pair_out(psk=False), err=f"ОШИБКА[{why}]: слова\n", code=1)
    got = core_as("agent").call("link.pair_stage", link=mk.pair())
    outcome.assert_ran(got.ran, "refused", why=why)
    assert got.keys is None
    mk.secrets_absent(got)


def test_stage_without_its_pair_id_is_invalid_before_the_script(scripts, core_as):
    assert core_as("agent").refused("link.pair_stage", link=mk.pair(pair_id=None)).name == "invalid"
    assert scripts.calls(mk.PAIR) == []


def test_rekey_stage_of_a_missing_link_is_no_conf(scripts, core_as):
    mk.answer(scripts, mk.PAIR, err="ОШИБКА[no_conf]: конфига линка пары нет\n", code=1)
    got = core_as("agent").call("link.pair_rekey_stage", link=mk.pair(pair_id=None))
    outcome.assert_ran(got.ran, "refused", why="no_conf")
    assert got.keys is None


# ── pair_join, pair_peer_put, pair_endpoint_put ──────────────────────────────
def test_join_gives_the_keys_to_the_script_by_the_environment_only(scripts, core_as):
    mk.answer(scripts, mk.PAIR, out="join: ok\n")
    ran = core_as("agent").call("link.pair_join", link=mk.pair(), priv=mk.PRIV, peer_pub=mk.PEER_PUB,
                                endpoint="203.0.113.20:51010", obf=mk.OBF)
    outcome.assert_ran(ran, "ok", how="joined")
    [call] = scripts.calls(mk.PAIR)
    assert mk.PRIV in mk.env_values(call), "закрытый ключ не дошёл до скрипта окружением"
    mk.no_secret_in_args(scripts)
    mk.secrets_absent(ran)


@pytest.mark.parametrize("why", ["arg_missing", "arg_shape", "link_down", "self_install"])
def test_a_refusal_of_the_join_is_its_code(scripts, core_as, why):
    mk.answer(scripts, mk.PAIR, err=f"ОШИБКА[{why}]: слова\n", code=1)
    ran = core_as("agent").call("link.pair_join", link=mk.pair(), priv=mk.PRIV, peer_pub=mk.PEER_PUB,
                                endpoint="203.0.113.20:51010", obf=mk.OBF)
    outcome.assert_ran(ran, "refused", why=why)


@pytest.mark.parametrize("endpoint", ["203.0.113.20", "-o:1", "203.0.113.20:99999", "a b:1"])
def test_an_endpoint_out_of_shape_is_invalid_before_the_script(scripts, core_as, endpoint):
    err = core_as("agent").refused("link.pair_join", link=mk.pair(), priv=mk.PRIV, peer_pub=mk.PEER_PUB,
                                   endpoint=endpoint, obf=mk.OBF)
    assert err.name == "invalid", err
    assert scripts.calls(mk.PAIR) == []
    mk.secrets_absent(err.data)


@pytest.mark.parametrize("why", ["link_down_reverted", "arg_shape", "no_conf"])
def test_peer_put_reports_its_code(scripts, core_as, why):
    mk.answer(scripts, mk.PAIR, err=f"ОШИБКА[{why}]: слова\n", code=1)
    ran = core_as("agent").call("link.pair_peer_put", link=mk.pair(pair_id=None), priv=mk.PRIV,
                                peer_pub=mk.PEER_PUB, psk=mk.PSK, obf=mk.OBF)
    outcome.assert_ran(ran, "refused", why=why)
    mk.no_secret_in_args(scripts)


def test_peer_put_is_set(scripts, core_as):
    mk.answer(scripts, mk.PAIR, out="peer: set\n")
    ran = core_as("agent").call("link.pair_peer_put", link=mk.pair(pair_id=None), priv=mk.PRIV,
                                peer_pub=mk.PEER_PUB, psk=None, obf=mk.OBF)
    outcome.assert_ran(ran, "ok", how="set")


@pytest.mark.parametrize("out, err, code, end, word", [
    ("endpoint: set\n", "", 0, "ok", "set"),
    ("", "ОШИБКА[rekey_running]: идёт смена ключей\n", 1, "refused", "rekey_running"),
    ("", "ОШИБКА[write]: конфиг линка пары не записался\n", 1, "refused", "write")])
def test_endpoint_put_is_set_or_refused_during_a_rekey(scripts, core_as, out, err, code, end, word):
    mk.answer(scripts, mk.PAIR, out=out, err=err, code=code)
    ran = core_as("agent").call("link.pair_endpoint_put", link=mk.pair(pair_id=None), endpoint="203.0.113.21:51010")
    if end == "ok":
        outcome.assert_ran(ran, "ok", how=word)
    else:
        outcome.assert_ran(ran, "refused", why=word)


# ── pair_rekey, pair_rollback ────────────────────────────────────────────────
@pytest.mark.parametrize("step, word", [("commit", "committed"), ("drop", "dropped")])
def test_rekey_answers_its_word(scripts, core_as, step, word):
    mk.answer(scripts, mk.PAIR, out=f"rekey: {word}\n")
    outcome.assert_ran(core_as("agent").call("link.pair_rekey", link=mk.pair(pair_id=None), step=step), "ok",
                       how=word)


@pytest.mark.parametrize("why", ["no_next", "link_down_reverted"])
def test_rekey_commit_refusals(scripts, core_as, why):
    mk.answer(scripts, mk.PAIR, err=f"ОШИБКА[{why}]: слова\n", code=1)
    outcome.assert_ran(core_as("agent").call("link.pair_rekey", link=mk.pair(pair_id=None), step="commit"),
                       "refused", why=why)


def test_rollback_is_done_and_twice_is_harmless(scripts, core_as):
    mk.answer(scripts, mk.PAIR, out="rollback: ok\n")
    for _ in range(2):
        outcome.assert_ran(core_as("agent").call("link.pair_rollback", link=mk.pair(pair_id=None)), "ok", how="done")


def test_pair_script_outlives_its_term(scripts, core_as, core_fast):
    mk.answer(scripts, mk.PAIR, hang=True, ignore_term=True)
    got = core_as("agent").call("link.pair_stage", link=mk.pair())
    outcome.assert_ran(got.ran, "timeout")
    assert got.keys is None


# ── pair_state, pair_keys ────────────────────────────────────────────────────
def test_pair_state_tells_the_config_the_interface_the_stamp_the_endpoint_and_a_rekey(core_system, core_as):
    k = kernel.Kernel(core_system)
    k.up("awgpair0", addrs=["198.51.100.5/30"])
    core_system.file(mk.pair_path(), mk.pair_conf(), 0o600)
    core_system.file(mk.pair_path(stage="next"), mk.pair_conf(stamp=False), 0o600)
    got = core_as("agent").call("link.pair_state", iface="awgpair0")
    assert (got.conf, got.up, got.stamp, got.endpoint, got.rekey) == (True, True, mk.JOIN, "203.0.113.20:51010",
                                                                       True), got


def test_pair_state_without_a_link_is_all_no(core_system, core_as):
    kernel.Kernel(core_system)
    got = core_as("agent").call("link.pair_state", iface="awgpair0")
    assert (got.conf, got.up, got.stamp, got.endpoint, got.rekey) == (False, False, None, None, False), got


def test_pair_state_after_a_rekey_has_no_stamp(core_system, core_as):
    kernel.Kernel(core_system)
    core_system.file(mk.pair_path(), mk.pair_conf(stamp=False), 0o600)
    assert core_as("agent").call("link.pair_state", iface="awgpair0").stamp is None


def test_pair_state_of_an_unreadable_config_is_failed_read(core_system, core_as):
    kernel.Kernel(core_system)
    core_system.unreadable(mk.pair_path())
    outcome.assert_refusal(core_as("agent").refused("link.pair_state", iface="awgpair0"), "failed", "read")


def test_pair_state_answers_the_terminal_the_same(core_system, core_as):
    kernel.Kernel(core_system)
    core_system.file(mk.pair_path(), mk.pair_conf(), 0o600)
    assert core_as("cli").call("link.pair_state", iface="awgpair0").conf is True


@pytest.mark.parametrize("psk", [True, False])
def test_pair_keys_are_the_shared_and_private_keys_of_the_config(core_system, core_as, psk):
    core_system.file(mk.pair_path(), mk.pair_conf(psk=psk), 0o600)
    got = core_as("agent").call("link.pair_keys", iface="awgpair0")
    assert (got.psk, got.priv) == ((mk.PSK if psk else None), mk.PRIV), got


def test_pair_keys_without_the_config_is_invalid_unknown(core_system, core_as):
    outcome.assert_refusal(core_as("agent").refused("link.pair_keys", iface="awgpair0"), "invalid", "unknown")


def test_pair_keys_unreadable_is_failed_read(core_system, core_as):
    core_system.unreadable(mk.pair_path())
    outcome.assert_refusal(core_as("agent").refused("link.pair_keys", iface="awgpair0"), "failed", "read")
