"""awg-bot.sh: возврат на прежнюю версию не трогает связь сервера со шлюзами (install/lib/prevlink.sh).

Конфиг линка с хвостами смены ключей и выданная сторона шлюза, у которых есть и нынешний конфиг, и двойник в
снимке, остаются нынешними: юнит линка не перезапускается. Запись связи в базе и настройках нынешний код снимает до
подмены кода (строка `link` журнала возврата), возвращённый — пишет после возврата базы; на шлюзе строки LINK_IF и
LINK_CHANNEL_PORT юнита обвязки — нынешние. Запись не снялась — вся связь из снимка; форма связи прежнего кода
другая — `awg-bot rollback` отказывает до подмены кода. Шлюзы, подключённые после снимка, названы перед словом.
Вход Python (`slots/store/linkkeep.py`) здесь подставной — его правила проверяет tests5/slots/state/test_linkkeep.py.

Цена ошибки: откат после смены ключей линка или порта канала отрезает шлюз от управления (сервер на прежних
ключах, шлюз — на нынешних), а починить его можно только переустановкой на месте; файлы линка нынешние, а база —
на момент снимка (или наоборот): сервер слушает не тот порт; оборванный возврат теряет запись — доводка кладёт базу
снимка без неё.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests5.kit.shell import flat, sh_func
from tests5.scripts.update.test_rollback_host_state import KEY, LINK, LINK_UNIT, SIDE, _after_update, _Net
from tests5.scripts.update.test_update_guard import _exe

pytestmark = pytest.mark.unit

SRC = flat()
TAKEN = '{"conf": {}, "form": 1, "keep": ["awglink"], "rows": {"1": {"link_cidr": "198.51.100.0/30", "link_if": "awglink", "link_port": 51900}}, "state": {}}'
# Python окружений: вход переноса — подставной (журнал вызовов, заготовка), прочее — как у стенда
PY = r'''#!/bin/sh
case "$*" in
    *"awgbot.agent.slots.store.linkkeep take"*)
        echo "linkkeep take" >> "$CALLS"; [ "${LK_TAKE_RC:-0}" = 0 ] || exit 1; printf '%s\n' "$LK_TAKE"; exit 0 ;;
    *"awgbot.agent.slots.store.linkkeep put"*)
        for a; do last="$a"; done; echo "linkkeep put $last" >> "$CALLS"
        [ "${LK_PUT_RC:-0}" = 0 ] || { echo "линки и записи слотов (DbFileError)"; exit "$LK_PUT_RC"; }; exit 0 ;;
    *"awgbot.agent.slots.store.linkkeep after"*)
        shift 4; echo "linkkeep after $*" >> "$CALLS"; echo "слот 2"; exit 0 ;;
esac
'''


def _host(tmp: Path, *, form: str | None = "1") -> _Net:
    host = _Net(tmp)
    if form is not None:
        entry = host.inst / ".prev-code" / "awgbot/agent/slots/store/linkkeep.py"
        entry.parent.mkdir(parents=True, exist_ok=True)
        entry.write_text(f'"""DUMMY entry of the previous code."""\nFORM: Final = {form}\n', encoding="utf-8")
    old = (host.env_old / "bin" / "python").read_text(encoding="utf-8").splitlines()[-1]
    _exe(host.env_old / "bin" / "python", PY + old + "\n")
    _exe(host.env_new / "bin" / "python", PY + "exit 1\n")
    return host


def _rollback(host: _Net, **env: str) -> subprocess.CompletedProcess:
    return host.rollback(env={"LK_TAKE": TAKEN, **env})


def test_the_snapshot_names_the_link_form_of_the_previous_code(tmp_path):
    host = _host(tmp_path)
    host.post_update()
    assert host.meta()["LINKFORM"] == "1"
    bare = _host(tmp_path / "bare", form=None)
    bare.post_update()
    assert "LINKFORM" not in bare.meta(), "у кода без входа переноса форма названа"


def test_rollback_keeps_the_links_and_their_sides_and_carries_the_record(tmp_path):
    host = _host(tmp_path).updated()
    _after_update(host)
    link_now = (host.awg / "awglink.conf").read_text(encoding="utf-8")
    side_now = (host.root / "gw-awglink.conf").read_text(encoding="utf-8")
    r = _rollback(host)
    assert r.returncode == 0, r.stdout + r.stderr
    # линк и сторона, у которых есть двойник в снимке, — нынешние, с хвостом смены ключей
    assert (host.awg / "awglink.conf").read_text(encoding="utf-8") == link_now != LINK
    assert (host.awg / "awglink.conf.next").exists() and (host.root / "gw-awglink.conf.next").exists()
    assert (host.root / "gw-awglink.conf").read_text(encoding="utf-8") == side_now != SIDE
    # шлюз, подключённый после снимка, возвращённая база не знает: его линк и сторона убраны, как прежде
    assert not (host.awg / "awglink2.conf").exists() and not (host.root / "gw-awglink2.conf").exists()
    # интерфейс пользователей — из снимка, как прежде
    assert "awg syncconf awg0" in host.did()
    did = host.did()
    assert not [c for c in did if LINK_UNIT in c and c.startswith(("systemctl restart", "systemctl stop"))], did
    calls = host.log()
    assert calls.count("linkkeep take") == 1 and f"linkkeep put {TAKEN}" in calls, calls
    assert calls.index("linkkeep take") < calls.index(f"linkkeep put {TAKEN}")
    words = "шлюзы, подключённые после обновления (слот 2), возвращённая версия знать не будет"
    assert words in r.stderr and r.stderr.index(words) < r.stderr.index("Для подтверждения"), r.stderr
    assert [c for c in calls if c.startswith("linkkeep after")], calls


def test_a_record_that_was_not_taken_returns_the_whole_link_from_the_snapshot(tmp_path):
    host = _host(tmp_path).updated()
    _after_update(host)
    r = _rollback(host, LK_TAKE_RC="1")
    assert r.returncode == 0, r.stdout + r.stderr
    assert (host.awg / "awglink.conf").read_text(encoding="utf-8") == LINK, "файлы линка нынешние, а запись — снимка"
    assert (host.root / "gw-awglink.conf").read_text(encoding="utf-8") == SIDE
    assert f"systemctl restart {LINK_UNIT}" in host.did()
    assert "связь со шлюзами не прочитана из нынешней базы" in r.stderr
    assert not [c for c in host.log() if c.startswith("linkkeep put")]


def test_a_record_that_did_not_lie_down_returns_the_whole_link_from_the_snapshot(tmp_path):
    """Запись не легла в возвращённую базу (занятый порт линка, упавший код) — файлы линков не остаются нынешними
    над базой снимка: из снимка, как вернувшиеся другими (юнит перезапущен), отметка в журнале — для доводки."""
    host = _host(tmp_path).updated()
    _after_update(host)
    r = _rollback(host, LK_PUT_RC="3")
    assert r.returncode == 0, r.stdout + r.stderr
    assert (host.awg / "awglink.conf").read_text(encoding="utf-8") == LINK, "файлы линка нынешние, а база — снимка"
    assert not (host.awg / "awglink.conf.next").exists(), "хвост нынешней смены ключей остался над снимком"
    assert (host.root / "gw-awglink.conf").read_text(encoding="utf-8") == SIDE
    assert not (host.root / "gw-awglink.conf.next").exists()
    assert f"systemctl restart {LINK_UNIT}" in host.did()
    assert "связь со шлюзами не перенесена в возвращённую базу (линки и записи слотов (DbFileError))" in r.stderr


def test_a_previous_code_without_the_entry_returns_the_link_from_the_snapshot_quietly(tmp_path):
    host = _host(tmp_path, form=None).updated()
    _after_update(host)
    r = _rollback(host)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (host.awg / "awglink.conf").read_text(encoding="utf-8") == LINK
    # слова о шлюзах после снимка говорит нынешний код — от переноса они не зависят
    assert not [c for c in host.log() if c.startswith(("linkkeep take", "linkkeep put"))], "перенос у кода, где его нет"
    assert "связь со шлюзами" not in r.stdout + r.stderr


def test_another_form_refuses_the_rollback_before_anything_is_touched(tmp_path):
    host = _host(tmp_path, form="2").updated()
    _after_update(host)
    before = host.state()
    r = _rollback(host)
    assert r.returncode == 1 and "связь со шлюзами у v" in r.stderr and "ничего не менялось" in r.stderr, r.stderr
    assert host.state() == before and host.snap.exists()


# ── журнал и шлюз ────────────────────────────────────────────────────────────

def _prog(*lines: str) -> str:
    return "\n".join(["set -euo pipefail", "warn() { echo \"WARN $*\" >&2; }", "log() { :; }", *lines])


def test_the_journal_carries_the_record_for_a_return_with_data(tmp_path):
    """Оборванный возврат доводится с записью из журнала: нынешней базы к тому времени уже нет."""
    inst = tmp_path / "inst"; (inst / ".prev-code").mkdir(parents=True)
    journal = tmp_path / "prev-return"
    head = f"WHO=rollback\nVERSION=5.0.1\nPREV=5.0.0\nCODE={inst}/.prev-code\nENV=\nHOW=none\n"
    out = {}
    for data in ("1", "0"):
        journal.write_text(head + f"DATA={data}\nlink {TAKEN}\n", encoding="utf-8")
        r = subprocess.run(["bash", "-c", _prog(
            f'PREV_RETURN="{journal}"; INSTALL_DIR="{inst}"; PREV_DATA="{tmp_path}/pd"; PREV_RETURN_DROP="{inst}/.drop"',
            "tree_version() { echo 5.0.1; }", "venv_path_ok() { :; }",
            sh_func(SRC, "prev_return_load"), 'prev_return_load; printf "%s" "$PD_LINK"')],
            capture_output=True, text=True, timeout=30)
        assert r.returncode == 0, r.stderr
        out[data] = r.stdout
    assert out == {"1": TAKEN, "0": ""}


UNIT = """[Unit]
Description=DUMMY gateway binding

[Service]
Environment=CLIENT_SUBNET=10.8.0.0/24
Environment=LINK_IF=awglinkold
Environment="ADMIN_IPS=10.8.0.2"
Environment=LINK_CHANNEL_PORT=8787
Environment=AWG_GW_UNIT_RUN=1
"""


@pytest.mark.parametrize("gateway, kept", [(True, True), (False, True), (True, False)])
def test_the_gateway_unit_keeps_its_link_and_its_channel_port(tmp_path, gateway, kept):
    """Строки юнита обвязки — нынешние; линк — только если его конфиг остался нынешним (иначе юнит назвал бы линк,
    чей конфиг возврат убрал)."""
    units = tmp_path / "units"; units.mkdir()
    unit = units / "awg-link-gw.service"
    unit.write_text(UNIT, encoding="utf-8"); unit.chmod(0o640)
    rec = '{"form": 1, "state": {}, "unit": {"LINK_CHANNEL_PORT": "8800", "LINK_IF": "awglink"}}'
    r = subprocess.run(["bash", "-c", _prog(
        f'UNIT_PATH="{units}/awg-bot.service"; PD_LINK=\'{rec}\'; PL_GW_UNIT_KEYS="LINK_IF LINK_CHANNEL_PORT"',
        f'PL_KEEP="{" awglink " if kept else " "}"', f"is_gateway_role() {{ return {0 if gateway else 1}; }}",
        *(sh_func(SRC, n) for n in ("pl_gw_unit", "pl_json_unit", "pl_link_of", "pl_kept", "prev_link_unit_put")),
        "prev_link_unit_put")],
        capture_output=True, text=True, timeout=30)
    assert r.returncode == 0 and r.stderr == "", r.stderr
    want = UNIT.replace("PORT=8787", "PORT=8800") if gateway else UNIT
    if gateway and kept:
        want = want.replace("LINK_IF=awglinkold", "LINK_IF=awglink")
    assert unit.read_text(encoding="utf-8") == want
    assert unit.stat().st_mode & 0o777 == 0o640 and not list(units.glob(".*"))


def test_the_key_of_the_link_stays_out_of_the_words(tmp_path):
    """Слова отказа и предупреждений связи не несут ключей: ключи живут только в файлах."""
    host = _host(tmp_path, form="2").updated()
    _after_update(host)
    r = _rollback(host)
    assert KEY not in r.stdout + r.stderr
