"""
Команда `awg-bot firewall …` поверх сокета агента: неинтерактивный мастер,
которым установщик включает фильтр, проверка входа (проба таблицы со сроком),
сообщения о ней в чат — и что без агента.

Команда — клиент модуля файервола агента: базу не открывает, таблицу не
ставит, в Telegram не пишет (сообщения о пробе шлёт процесс службы — исполнитель
договора для терминала на сокете). Агент здесь настоящий: модуль файервола над
базой во временном каталоге за диспетчером сокета, тем же путём провода, что у
живого сокета; служба хоста и Telegram — подставные.

- вывод, коды возврата, сообщения в чат, записи настроек и постановки таблицы —
  те же, что у прежней команды, ходившей в модуль в своём процессе (эталон
  `tests/fixtures/firewall_cli_golden.json` снят с неё на тех же подстановках);
- каждая подкоманда — своими операциями `firewall.*`, от имени терминала, кто под
  sudo — аргументом;
- агента нет — отказ с причиной и кодом 1, ничего не поставлено; перед
  проверкой входа команда агента ждёт (установщик зовёт мастер сразу после
  запуска службы), но не дольше срока; работает без агента только `off` —
  аварийный рычаг, прежним путём;
- принятую таблицу до пробы ставит агент, не команда;
- повтор действия после потерянного ответа — под тем же ключом: одна проба и одно
  сообщение в чате;
- слова отказов службы хоста у команды — те же, что в чате.

Цена ошибки: путь установщика исполняется один раз, на чужом хосте, в момент,
когда человек ограничивает себе SSH; команда, ставящая таблицу мимо агента, —
второй писатель записи пробы; молчащий чат — человек, отрезанный от SSH, не
видит кнопки отката.
"""
from __future__ import annotations

import pytest

from awgbot.proto.errors import RemoteError
from tests import fwcli_scenarios as sc
from tests import fwcliworld as W
from tools import agentcli, firewall_trial

pytestmark = pytest.mark.unit

NO_SOCK = W.NO_SOCK


@pytest.fixture()
def world(monkeypatch, tmp_path):
    make, close = W.maker(monkeypatch, tmp_path)
    yield make
    close()


_run = W.run
_snapshot = W.snapshot


# ── то же, что прежняя команда ───────────────────────────────────────────────

@pytest.mark.parametrize("name", sorted(sc.SCENARIOS))
def test_the_command_says_and_does_what_it_did_before(name, world, monkeypatch, tmp_path, capsys):
    """Вывод, код возврата, сообщения в чат, настройки и постановки таблицы на каждом
    шаге — как у команды, ходившей в модуль в своём процессе."""
    golden = W.golden()[name]
    scen = sc.SCENARIOS[name]
    w = world(**scen["start"])
    got = []
    for step in scen["steps"]:
        if isinstance(step, dict):
            W.step(w, monkeypatch, step)
            continue
        rc, out = _run(w, step, capsys)
        got.append(_snapshot(w, step, rc, out))
    assert len(got) == len(golden)
    for mine, theirs in zip(got, golden):
        assert mine == theirs, mine["argv"]


# ── операции агента ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("argv, start, ops", [
    pytest.param(["status"], {}, ["firewall.state"], id="status"),
    pytest.param(["setup", "--allow", "203.0.113.7", "--yes"], {},
                 ["firewall.trial", "firewall.preview", "firewall.state", "firewall.trial_start"], id="setup"),
    pytest.param(["confirm"], {"enabled": True, "allow": [sc.A]},
                 ["firewall.confirm", "firewall.last", "firewall.state", "firewall.state"], id="confirm"),
    pytest.param(["rollback"], {}, ["firewall.rollback"], id="rollback"),
    pytest.param(["off"], {"enabled": True, "allow": [sc.A]}, ["firewall.disable"], id="off"),
    pytest.param(["allow", "198.51.100.9"], {"enabled": True, "allow": [sc.A]},
                 ["firewall.state", "firewall.allow_add"], id="allow"),
    pytest.param(["deny", "198.51.100.9"], {"enabled": True, "allow": [sc.A, sc.B]},
                 ["firewall.trial", "firewall.state", "firewall.allow_remove"], id="deny-on"),
    pytest.param(["deny", "198.51.100.9"], {"allow": [sc.A, sc.B]},
                 ["firewall.trial", "firewall.state", "firewall.allow_remove"], id="deny-off"),
    pytest.param(["apply"], {"enabled": True, "allow": [sc.A]}, ["firewall.state", "firewall.sync"], id="apply"),
    pytest.param(["setup"], {"allow": [sc.A]},
                 ["firewall.trial", "firewall.state", "firewall.open_ports_put", "firewall.state", "firewall.preview",
                  "firewall.trial_start"], id="setup-wizard"),
])
def test_every_subcommand_goes_through_operations_of_the_firewall(argv, start, ops, world, capsys):
    """Команда ничего не ставит и базу не открывает: всё — операциями модуля у агента."""
    w = world(**start)
    w.answers[:] = ["", "", "", "y"]
    _run(w, argv, capsys)
    assert w.wire.seen == ops


def test_who_is_under_sudo_comes_with_the_act(world, monkeypatch, capsys):
    """Через сокет агент видит только root: кто вошёл под sudo, называет аргумент —
    его имя стоит в сообщении о пробе и в записи, кто её снял (не длиннее 32 знаков)."""
    from awgbot.domain import fwtrial
    w = world()
    monkeypatch.setenv("SUDO_USER", "u" * 40)
    _run(w, ["setup", "--allow", "203.0.113.7", "--yes"], capsys)
    assert fwtrial.current(w.db)["by"] == {"channel": fwtrial.SSH, "user": "u" * 32}
    monkeypatch.delenv("SUDO_USER")
    monkeypatch.setattr(firewall_trial.getpass, "getuser", lambda: "root")
    _run(w, ["rollback"], capsys)
    assert fwtrial.last(w.db)["ended_by"] == {"channel": fwtrial.SSH, "user": "root"}


# ── без агента ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("argv", [["status"], ["setup", "--allow", "203.0.113.7", "--yes"], ["confirm"],
                                  ["rollback"], ["allow", "198.51.100.9"], ["deny", "203.0.113.7"], ["apply"]],
                         ids=lambda v: v[0])
def test_without_the_agent_the_command_refuses_and_puts_nothing(argv, world, capsys):
    """Агент не слушает — отказ с причиной и кодом 1. Таблицу «в обход» команда не
    ставит, настроек не пишет, в чат не идёт."""
    w = world(enabled=True, allow=[sc.A, sc.B])
    w.wire.down = 10 ** 6
    before = dict(w.store)
    rc, out = _run(w, argv, capsys)
    absent = agentcli.absent_text(agentcli.Absent(NO_SOCK, missing=True))
    assert rc == 1 and out.rstrip("\n").endswith(absent), out
    assert w.wire.seen == [] and w.chat.events == [] and w.store == before
    assert (w.core.tries, w.core.applied, w.core.ends, w.core.removed) == ([], [], 0, 0)


def test_before_a_check_the_command_waits_for_the_agent_but_not_forever(world, capsys):
    """Установщик зовёт мастер сразу после запуска службы, а сокет агента поднимается в конце
    её старта: команда ждёт — одной строкой, не дольше срока, — и отказывает."""
    w = world()
    w.wire.down = 10 ** 6
    rc, out = _run(w, ["setup", "--allow", "203.0.113.7", "--yes"], capsys)
    assert rc == 1 and out.count(firewall_trial.waiting()) == 1, out
    assert w.wire.down < 10 ** 6 - 2, "агента не ждали"
    assert w.core.tries == [] and w.chat.events == []


def test_the_wait_ends_as_soon_as_the_agent_answers(world, capsys):
    w = world()
    w.wire.down = 3
    rc, out = _run(w, ["setup", "--allow", "203.0.113.7", "--yes"], capsys)
    assert rc == 0 and out.count(firewall_trial.waiting()) == 1, out
    assert len(w.core.tries) == 1 and w.chat.events[0][0] == "post"


def test_without_a_check_the_command_does_not_wait(world, capsys):
    """Ждёт агента только то, что может начать проверку входа (как прежде ждало базу и таблицу)."""
    w = world(allow=[sc.A, sc.B])
    w.wire.down = 10 ** 6
    for argv in (["status"], ["confirm"], ["allow", "192.0.2.1"], ["apply"], ["rollback"]):
        rc, out = _run(w, argv, capsys)
        assert rc == 1 and firewall_trial.waiting() not in out, argv


@pytest.mark.parametrize("on", [True, False], ids=["filter-on", "filter-off"])
def test_deny_waits_for_the_agent_before_it_knows_whether_a_check_starts(on, world, capsys):
    """Начнёт ли удаление проверку входа, зависит от фильтра, а его знает агент: пока агент
    не ответил, `deny` ждёт его, как перед проверкой, — и при выключенном фильтре тоже."""
    w = world(enabled=on, allow=[sc.A, sc.B])
    w.wire.down = 3
    rc, out = _run(w, ["deny", "198.51.100.9"], capsys)
    assert rc == 0 and out.count(firewall_trial.waiting()) == 1, out
    assert w.store["app.firewall.ssh_allow"] == ([sc.A, sc.B] if on else [sc.A])
    assert len(w.core.tries) == (1 if on else 0)


def test_without_the_agent_only_off_works_by_the_lever(world, capsys):
    """Аварийный рычаг: запертый вход чинят выключением фильтра командой root, и служба для
    этого не нужна. Без агента `off` снимает идущую проверку и фильтр сам — тем же выводом,
    теми же сообщениями в чат и записями, что прежняя команда."""
    golden = W.golden()["off_during_trial"][1]
    w = world()
    _run(w, ["setup", "--allow", "203.0.113.7", "--yes"], capsys)
    w.wire.down = 10 ** 6
    rc, out = _run(w, ["off"], capsys)
    assert _snapshot(w, ["off"], rc, out) == golden
    assert w.wire.seen.count("firewall.disable") == 0


def test_with_the_agent_off_does_not_pull_the_lever(world, monkeypatch, capsys):
    from tools import firewall_lever
    w = world(enabled=True, allow=[sc.A])
    monkeypatch.setattr(firewall_lever, "off", lambda: pytest.fail("рычаг при живом агенте"))
    assert _run(w, ["off"], capsys)[0] == 0 and w.wire.seen == ["firewall.disable"]


def test_off_after_a_lost_answer_does_not_pull_the_lever(world, monkeypatch, capsys):
    """Ответ на выключение потерян, повтор не дошёл — исход неизвестен: команда говорит это,
    а не снимает фильтр второй раз мимо агента."""
    from tools import firewall_lever
    w = world(enabled=True, allow=[sc.A])
    monkeypatch.setattr(firewall_lever, "off", lambda: pytest.fail("рычаг после отправленного действия"))
    w.wire.lose = "firewall.disable"
    real = w.wire.call

    def then_down(method, params=None, **kw):
        if w.wire.seen and w.wire.lose is None:
            w.wire.down = 10 ** 6
        return real(method, params, **kw)
    w.wire.call = then_down
    rc, out = _run(w, ["off"], capsys)
    sent = agentcli.absent_text(agentcli.Absent(NO_SOCK, missing=True, sent=True))
    assert rc == 1 and out.rstrip("\n").endswith(sent), out


# ── агент сам ────────────────────────────────────────────────────────────────

def test_the_accepted_table_before_a_check_is_put_by_the_agent(world, capsys):
    """Принятой таблицы у службы хоста ещё нет (установка) — пробе некуда возвращаться.
    Её ставит агент своей сверкой до пробы; команда не ждёт её и сама не ставит."""
    w = world(accepted=False)
    rc, out = _run(w, ["setup", "--allow", "203.0.113.7", "--yes"], capsys)
    assert rc == 0 and firewall_trial.waiting() not in out
    assert w.core.applied == [[[], False]], "принятая — по настройкам, без пробуемого"
    assert [t[0] for t in w.core.tries] == [[["203.0.113.7/32"], True]], "проба — после принятой"
    assert w.wire.seen == ["firewall.trial", "firewall.preview", "firewall.state", "firewall.trial_start"]


def test_a_repeat_after_a_lost_answer_starts_one_check_and_one_message(world, capsys):
    """Ответ на начало пробы потерян — команда повторяет под тем же ключом: агент отдаёт
    прежний исход, второй пробы и второго сообщения в чате нет."""
    from awgbot.domain import fwtrial
    w = world()
    w.wire.lose = "firewall.trial_start"
    rc, _out = _run(w, ["setup", "--allow", "203.0.113.7", "--yes"], capsys)
    assert rc == 0 and w.wire.seen.count("firewall.trial_start") == 2
    assert len(w.core.tries) == 1 and [e[0] for e in w.chat.events] == ["post"]
    assert fwtrial.current(w.db)["msg"] == w.chat.events[0][3] != 0


# ── слова ────────────────────────────────────────────────────────────────────

_CASES = [("unavailable", ""), ("unavailable", "socket"), ("busy", "executor"), ("invalid", "no_accepted"),
          ("invalid", "range"), ("invalid", "shape"), ("invalid", "unknown"), ("invalid", "other"),
          ("failed", ""), ("failed", "exec"), ("invalid", "argument")]


@pytest.mark.parametrize("op", ["host_put", "host_try", "host_try_end", "host_state", "host_set", "gate", ""])
@pytest.mark.parametrize("code, why", _CASES)
@pytest.mark.parametrize("detail", ["", "nft: Error: syntax error"])
def test_host_refusals_are_said_as_in_the_chat(op, code, why, detail):
    """Слова отказов по кодам строит команда — своей таблицей; говорят они то же, что чат."""
    from awgbot.domain.services import agentports_firewall
    assert firewall_trial.core_words(op, code, why, detail) == agentports_firewall.words(op, code, why, detail)


@pytest.mark.parametrize("err", [
    RemoteError("unavailable", {"via": "core", "op": "host_try", "code": "unavailable", "why": "", "detail": ""},
                via="agent"),
    RemoteError("failed", {"why": "not_accepted", "op": "host_put", "code": "failed", "host_why": "",
                           "detail": "nft: x"}, via="agent"),
])
def test_a_host_refusal_in_the_agent_answer_is_said_as_in_the_chat(err):
    from awgbot.domain.services import agentports_firewall
    from awgbot.proto.errors import ApiError
    assert firewall_trial.words(err) == str(agentports_firewall.guard_error(ApiError(err.name, err.data)))


@pytest.mark.parametrize("seconds", [1, 21, 22, 25, 30, 59, 60, 61, 90, 120, 180, 300, 660, 900, 1260])
def test_the_term_is_counted_as_in_the_chat(seconds):
    from awgbot.domain.notices import firewall as notes
    assert firewall_trial.span(seconds) == notes.span(seconds)


def test_the_default_term_and_the_names_are_the_agents():
    from awgbot.core.fw.host import guard, parts
    from awgbot.domain.services import agentports_firewall
    from awgbot.infra import nftguard
    assert firewall_trial.SECONDS == agentports_firewall.conf().trial_seconds
    assert firewall_trial.TABLE == nftguard.TABLE == f"inet {parts.NAME}"
    assert firewall_trial.RULES_FILE == nftguard.RULES_FILE == guard.RULES_FILE


# ── чем команда не ходит ─────────────────────────────────────────────────────

def test_only_the_lever_reaches_past_the_agent():
    """База, слой базы, настройки, прежний домен, фасады и клиент службы хоста — только у
    рычага; команда и её связь с агентом всё берут из ответов агента."""
    from tests.archkit import ROOT, imports

    def targets(name):
        return {imp.target for imp in imports(ROOT / "tools" / f"{name}.py", root=ROOT)}

    def past(t):
        return t in ("sqlite3", "awgbot.common.settings") or t.startswith(
            ("awgbot.infra", "awgbot.domain", "awgbot.runtime", "awgbot.bot", "awgbot.core"))
    for name in ("firewall", "firewall_trial"):
        assert {t for t in targets(name) if past(t)} == set(), name
    assert not (ROOT / "tools" / "firewall_facts.py").exists()
    lever = {t for t in targets("firewall_lever") if past(t)}
    assert {"awgbot.infra.db", "awgbot.domain.fwtrial", "awgbot.common.settings"} <= lever, lever
