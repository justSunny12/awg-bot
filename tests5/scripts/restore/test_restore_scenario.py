"""Сценарий восстановления `awg-bot restore --yes <копия>` — фазы, откаты, маркеры, порядок шагов.

Свойства: каждая фаза отказа — живое не тронуто, маркер с её кодом, части подняты; отказ на замене и на
запрете закрытым — прежнее из `.restore-old`; удача — база (без спутников прежней), настройки агента, конфиги
заменены, модели интерфейсов с новыми конфигами сняты, запрет закрытым поставлен после старта службы хоста и
до подъёма интерфейсов, маркер — форма `RestoreReport` (разбирает шаг старта агента); файлы агента и бота
переносят их пользователи; вход слияния — временным юнитом в песочнице и с окружением юнита агента при стоящем
агенте, копия и план — дескрипторами; конфиг с хуками awg-quick в любой записи — отказ до замены; каталог копии
службы хоста убран при любом исходе.
"""
from __future__ import annotations

import pytest

from awgbot.agent.backups.model import RestoreMerge
from awgbot.agent.backups.starts import merge_of

from tests5.kit.shell import core_funcs, flat, sh_func
from tests5.scripts.restore._stand import AGENT, AGENT_USER, BOT, BOT_USER, CONF_NEW, CONF_OLD, CORE, KEY, UNIT, Stand, \
    merge_doc

pytestmark = pytest.mark.unit


@pytest.fixture()
def st(tmp_path):
    return Stand(tmp_path)


def _live_untouched(st: Stand) -> None:
    assert (st.data / "bot.db").read_bytes() == b"DUMMY live db"
    assert (st.data / "bot.db-wal").read_bytes() == b"DUMMY live wal"
    assert (st.agent_conf / "network.yaml").read_text() == "DUMMY: live\n"
    assert (st.bot_conf / "display.yaml").read_text() == "DUMMY: live\n"
    assert (st.awg / "awg0.conf").read_text() == CONF_OLD
    assert (st.core_state / "iface/awg0.json").exists(), "модель интерфейса снята, а замены не было"
    assert st.leftovers() == [], st.leftovers()


def _parts_up(st: Stand) -> None:
    for unit in (CORE, AGENT, BOT):
        assert (st.t / "active" / unit).exists(), f"{unit} не поднят: {st.calls}"


# ── удача ────────────────────────────────────────────────────────────────────
def test_success_replaces_data_and_files_and_reports_in_the_contract_form(st):
    r = st.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert (st.data / "bot.db").read_bytes() == b"DUMMY merged db"
    assert not (st.data / "bot.db-wal").exists() and not (st.data / "bot.db-shm").exists(), \
        "рядом с новой базой остались спутники прежней"
    assert (st.agent_conf / "network.yaml").read_text() == "DUMMY: copy\n"
    assert (st.bot_conf / "display.yaml").read_text() == "DUMMY: copy\n"
    assert (st.awg / "awg0.conf").read_text() == CONF_NEW and (st.awg / "awg0.conf").stat().st_mode & 0o777 == 0o600
    assert (st.data / "restore-ui.json").read_text() == '{"DUMMY": "ui"}'
    assert not (st.core_state / "iface/awg0.json").exists(), "модель интерфейса с новым конфигом не снята"
    done = st.marker("restore-done.json")
    assert done is not None and st.marker("restore-failed.json") is None
    assert "source" not in done and done["created_at"] == "2026-11-01T12:00:00+00:00"
    merge = merge_of(done["merge"])
    assert isinstance(merge, RestoreMerge) and merge.line == "same" and [str(a) for a in merge.blocked] == ["10.8.1.3"]
    assert done["merge"]["lost"][0]["profile_id"] == 7
    assert st.leftovers() == [] and not st.work.exists(), "каталог копии службы хоста остался"
    _parts_up(st)


@pytest.mark.parametrize("how", ["ok", "refused", "foreign"])
def test_the_mark_of_the_installer_does_not_outlive_the_restore(st, how):
    """Номер процесса в оставшейся отметке достанется другому, и служба хоста будет считать установку идущей; чужую
    отметку сценарий не трогает."""
    mark = st.core_state / "update-running"
    mark.write_text("1\n")
    if how == "refused":
        st.entry_refuses("bad_copy")
    own = 'UPDATE_RUNNING="$CORE_STATE_DIR/update-running"\n'
    lock = "return 1" if how == "foreign" else 'echo $$ > "$UPDATE_RUNNING"; UPDATE_LOCK_MINE=1'
    r = st.run(extra=own + f"update_lock() {{ {lock}; }}")
    assert (r.returncode == 0) is (how == "ok"), r.stdout + r.stderr
    assert mark.exists() is (how == "foreign")


def test_only_the_product_link_sides_from_the_copy_are_laid_in_root(st):
    """Из /root копии ложатся только выданные стороны линков продукта; файл администратора с похожим именем — нет."""
    st.entry_ok({"awg/awg0.conf": CONF_NEW.encode(), "bot/display.yaml": b"DUMMY: copy\n",
                 "root/gw-awglink.conf": CONF_NEW.encode(), "root/gw-office.conf": CONF_NEW.encode()})
    r = st.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert (st.sides / "gw-awglink.conf").read_text() == CONF_NEW
    assert not (st.sides / "gw-office.conf").exists()


def test_the_entry_runs_as_the_agent_user_with_the_copy_and_plan_on_descriptors(st):
    st.run()
    i = st.index("systemd-run --pipe --wait")
    assert f"--property=User={AGENT_USER} " in st.calls[i] and st.calls[i].endswith("--copy-fd 3 --plan-fd 4"), st.calls[i]
    opened = [w for w in st.calls[i].split() if w.startswith("--property=OpenFile=")]
    assert opened == [f"--property=OpenFile={st.work}/restore-pending.tgz.enc:copy:read-only",
                      f"--property=OpenFile={st.work}/restore-pending.plan.json:plan:read-only"], opened
    py = st.index("python -m awgbot agent restore")
    assert f"data={st.data}" in st.calls[py] and f"etc={st.etc}" in st.calls[py]
    assert (st.t / "seen-copy").read_bytes() == b"AWGBK DUMMY prepared copy"
    assert KEY in (st.t / "seen-plan").read_text()
    stops = [c for c in st.calls[:i] if c.startswith("systemctl stop")]
    assert stops == [f"systemctl stop {BOT}", f"systemctl stop {AGENT}"], "вход слияния пошёл при живом агенте"


def test_the_entry_environment_is_the_environment_of_the_agent_unit(st):
    """Юнит агента пишет настоящая install_unit тем же прогоном: вход восстановления идёт мимо юнита, и
    разойдись окружения — он слил бы копию с базой и настройками не там, где их держит агент."""
    text = flat()
    units = st.t / "units"
    install = "\n".join([
        f'CORE_UNIT_PATH="{units}/core.service"; AGENT_UNIT_PATH="{units}/agent.service"',
        f'TARGET_PATH="{units}/awg-bot.target"; TARGET_UNIT="awg-bot.target"; SELF_LINK="/usr/local/bin/awg-bot"',
        # юнит таблицы защиты сервера install_unit пишет тем же прогоном — тоже под каталогом теста
        f'GUARD_UNIT_PATH="{units}/awg-bot-guard.service"; NFT_D_DIR="{units}/nftables.d"',
        f'NFT_MAIN_CONF="{units}/nftables.conf"',
        core_funcs(text), sh_func(text, "is_gateway_role"), sh_func(text, "install_unit"),
        sh_func(text, "guard_unit"), sh_func(text, "guard_include_drop"),
    ])
    units.mkdir()
    r = st.run(extra=install, call=f'install_unit; cmd_restore_yes "{st.work}/restore-pending.tgz.enc"')
    assert r.returncode == 0, r.stdout + r.stderr
    lines = (units / "agent.service").read_text().splitlines()
    unit = [ln[len("Environment="):].strip('"') for ln in lines if ln.startswith("Environment=")]
    seen = (st.t / "seen-env").read_text().splitlines()
    assert seen == sorted(unit) and len(seen) == 5, (seen, unit)
    # песочница: всё, что юнит агента ставит процессу, кроме запуска, перезапуска, окружения и каталога сокета
    service = lines[lines.index("[Service]") + 1:lines.index("[Install]")]
    own = ("Type=", "Environment=", "RuntimeDirectory", "ExecStart=", "Restart")
    sandbox = [ln for ln in service if ln and not ln.startswith(own)]
    props = (st.t / "seen-props").read_text().splitlines()
    assert props == sandbox and "ProtectSystem=strict" in props and f"User={AGENT_USER}" in props, (props, sandbox)


def test_the_drop_goes_after_the_host_core_starts_and_before_interfaces_take_the_new_config(st):
    st.run()
    stop_core = st.index(f"systemctl stop {CORE}")
    swap = next(i for i, c in enumerate(st.calls) if c.startswith("runuser awg-agent mv") and "bot.db.restore-new" in c)
    start_core = st.index(f"systemctl start {CORE}")
    drop = st.index("cli_tool fwdrop")
    sync = st.index("awg syncconf awg0")
    start_agent = st.index(f"systemctl start {AGENT}")
    assert stop_core < swap < start_core < drop < sync < start_agent, st.calls
    assert st.calls[drop].endswith("core=up") and f"--sock /run/{CORE}/core.sock" in st.calls[drop]


def test_files_of_the_agent_and_the_bot_are_moved_by_their_users(st):
    st.run()
    moved = [c for c in st.calls if " mv " in f" {c} "]
    for path, user in ((st.data / "bot.db", AGENT_USER), (st.data / "bot.db-wal", AGENT_USER),
                       (st.agent_conf / "network.yaml", AGENT_USER), (st.bot_conf / "display.yaml", BOT_USER)):
        mine = [c for c in moved if f" {path}.restore-old" in c or c.endswith(f" {path}")]
        assert mine and all(c.startswith(f"runuser {user} mv") for c in mine), (path, mine)
    assert any(c.startswith(f"runuser {BOT_USER} sh -c") for c in st.calls), "файл бота положил root"


@pytest.mark.parametrize("member", ["awg/awg0.conf", "root/gw-pi4.conf"])
@pytest.mark.parametrize("line", ["PostUp = DUMMY", "  PostUp = DUMMY", "postup = DUMMY", "PostUp\t= DUMMY",
                                  "\tPreDown=DUMMY", "SaveConfig = true"])
def test_a_config_with_hooks_in_any_form_is_refused_before_the_swap(st, member, line):
    """Хуки awg-quick исполняет root: конфиг с ними из копии не ложится вовсе — в любой записи, которую принимает
    разбор awg-quick (края строки, регистр, пробелы и табуляции у «=»)."""
    hooked = CONF_NEW.replace("Address = 10.8.1.1/24\n", f"Address = 10.8.1.1/24\n{line}\n")
    st.entry_ok({member: hooked.encode()})
    assert st.run().returncode == 1
    assert st.marker("restore-failed.json")["code"] == "prepare"
    assert not [c for c in st.calls if c.startswith(("awg syncconf", f"systemctl stop {CORE}"))], st.calls
    assert not (st.sides / "gw-pi4.conf").exists()
    _live_untouched(st)
    _parts_up(st)


# ── отказы ───────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("code", ["decrypt", "label", "newer", "plan", "merge", "stop"])
def test_an_entry_refusal_leaves_the_live_untouched_with_its_code(st, code):
    st.entry_refuses(code)
    r = st.run()
    assert r.returncode == 1
    _live_untouched(st)
    failed = st.marker("restore-failed.json")
    assert failed is not None and failed["code"] == code and failed["detail"] == "DUMMY why", failed
    assert failed["installed"] == "5.0.0" and st.marker("restore-done.json") is None
    assert f"systemctl stop {CORE}" not in st.calls, "служба хоста остановлена ради отказавшего слияния"
    assert not st.work.exists()
    _parts_up(st)


@pytest.mark.parametrize("rc", [2, 137])
def test_an_entry_that_dies_without_a_refusal_line_is_aborted(st, rc):
    st.entry_refuses("decrypt", rc=rc)
    assert st.run().returncode == 1
    assert st.marker("restore-failed.json")["code"] == "aborted"
    _live_untouched(st)
    _parts_up(st)


def test_a_plan_without_the_copy_key_is_refused_before_anything_stops(st):
    st.plan({"signature": "DUMMY"})
    assert st.run().returncode == 1
    assert st.marker("restore-failed.json")["code"] == "plan"
    assert not [c for c in st.calls if c.startswith("systemctl stop") or c.startswith("python")], st.calls
    assert f"systemctl try-restart {AGENT}" in st.calls, "агент не узнает об отказе: его не перезапустили"
    _live_untouched(st)


def test_a_busy_installer_lock_is_busy_and_the_parts_are_left_to_it(st):
    assert st.run(lock_busy=True).returncode == 1
    assert st.marker("restore-failed.json")["code"] == "busy"
    assert not [c for c in st.calls if c.startswith("systemctl")], st.calls
    _live_untouched(st)


@pytest.mark.parametrize("rc", [1, 66], ids=["job", "unknown"])
def test_a_busy_or_unread_jobs_lock_is_busy_and_nobody_is_restarted(st, rc):
    """Задание службы хоста или замок заданий не опрошен — тот же отказ «занято» до остановки частей; агент
    не перезапущен — он узнаёт сам."""
    jobs = st.t / "jobs.lock"
    jobs.write_text("", encoding="utf-8")
    extra = f'JOBS_LOCK="{jobs}"; flock() {{ echo "flock $*" >> "$T/log"; return {rc}; }}'
    assert st.run(extra=extra).returncode == 1
    assert st.marker("restore-failed.json")["code"] == "busy"
    assert [c for c in st.calls if c.startswith("flock")] == [f"flock -n {jobs} true"], st.calls
    assert not [c for c in st.calls if c.startswith("systemctl")], st.calls
    _live_untouched(st)


def test_the_install_lock_is_let_go_only_when_the_busy_marker_is_down(st):
    """Свободный установщик агент судит как «сценарий кончился»: маркер к этому мигу уже лежит."""
    jobs = st.t / "jobs.lock"
    jobs.write_text("", encoding="utf-8")
    extra = (f'JOBS_LOCK="{jobs}"; flock() {{ return 1; }}; '
             'update_unlock() { J "unlock marker=$([[ -e "$DATA_DIR/restore-failed.json" ]] && echo yes || echo no)"; }')
    assert st.run(extra=extra).returncode == 1
    assert [c for c in st.calls if c.startswith("unlock")] == ["unlock marker=yes"], st.calls


def test_an_agent_that_does_not_stop_is_refused_before_the_entry(st):
    assert st.run(sticky=AGENT).returncode == 1
    assert st.marker("restore-failed.json")["code"] == "stop"
    assert not [c for c in st.calls if c.startswith("python")], st.calls
    _live_untouched(st)


def test_a_host_core_that_does_not_stop_is_refused_without_a_swap(st):
    assert st.run(sticky=CORE).returncode == 1
    assert st.marker("restore-failed.json")["code"] == "stop"
    _live_untouched(st)
    _parts_up(st)


def test_a_failed_drop_returns_everything_from_the_duplicates(st):
    r = st.run(drop_rc=1)
    assert r.returncode == 1
    _live_untouched(st)
    assert (st.data / "bot.db-shm").read_bytes() == b"DUMMY live shm"
    assert st.marker("restore-failed.json")["code"] == "blocks" and st.marker("restore-done.json") is None
    drop = st.index("cli_tool fwdrop")
    assert f"systemctl stop {CORE}" in st.calls[drop:], "откат шёл под работающей службой хоста"
    assert not [c for c in st.calls if c.startswith("awg syncconf")]
    assert not st.work.exists()
    _parts_up(st)


def test_a_failed_swap_returns_what_was_already_replaced(st):
    r = st.run(mv_fail="display.yaml")
    assert r.returncode == 1
    _live_untouched(st)
    failed = st.marker("restore-failed.json")
    assert failed["code"] == "swap" and "display.yaml" in failed["detail"], failed
    assert "cli_tool fwdrop" not in " ".join(st.calls)
    _parts_up(st)


def test_a_signal_mid_way_still_raises_the_parts_and_cleans_up(st):
    st._entry('kill -TERM "$PPID" 2>/dev/null; kill -TERM $$; exit 143')
    st.run()
    assert st.marker("restore-failed.json")["code"] == "aborted"
    _live_untouched(st)
    _parts_up(st)
    assert not st.work.exists()


def test_a_copy_outside_the_host_core_directory_is_not_taken(st, tmp_path):
    other = tmp_path / "elsewhere"; other.mkdir()
    (other / "restore-pending.tgz.enc").write_bytes(b"DUMMY")
    st.run(call=f'cmd_restore_yes "{other}/restore-pending.tgz.enc"')
    assert st.marker("restore-failed.json")["code"] == "copy_lost"
    assert (other / "restore-pending.tgz.enc").exists(), "убран чужой каталог"
    _live_untouched(st)


def test_the_result_line_for_the_terminal_names_the_unit(st):
    st.run()
    assert (st.core_state / "restore-result").read_text() == f"{UNIT} ok\n"
    st2 = Stand(st.t / "again")
    st2.entry_refuses("decrypt")
    st2.run()
    assert (st2.core_state / "restore-result").read_text() == f"{UNIT} decrypt\n"


def test_a_fresh_config_is_left_to_a_person_unless_it_is_a_slot_link_or_a_moving_window(st):
    doc = {**merge_doc(), "slots": [{"slot": 1, "case": "added", "name": "gw1", "label": "", "link_if": "awg-gw1"}],
           "windows": ["awg1"]}
    st.entry_ok({"awg/awg0.conf": CONF_NEW.encode(), "awg/awg-gw1.conf": CONF_OLD.encode(),
                 "awg/awg1.conf": CONF_OLD.encode(), "awg/awg7.conf": CONF_OLD.encode()}, merge=doc)
    r = st.run()
    assert r.returncode == 0, r.stdout + r.stderr
    told = [line for line in r.stderr.splitlines() if line.startswith("WARN") and "awg-quick@" in line]
    assert len(told) == 1 and "awg7" in told[0], told
