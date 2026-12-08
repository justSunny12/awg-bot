"""Доводка прерванного восстановления на загрузке и юниты интерфейсов; сторож стенда.

Свойства: доводка идёт из ExecStartPre= службы хоста (срок её запуска — 15 минут) и юнит интерфейса, который уже
запускается сам, не ждёт — ни блокирующего запуска, ни блокирующего перезапуска; конфиг вернулся другим —
перезапуск ставится в очередь. Стенд роняет прогон, в котором оболочка не нашла команду: функция, которой он
не собрал, отвечала бы пустым и вела прогон по чужой ветке молча.
"""
from __future__ import annotations

import shutil

import pytest

from tests5.scripts.restore._stand import CONF_NEW, CONF_OLD, Stand

pytestmark = pytest.mark.unit

QUICK = "awg-quick@awg0.service"
_ONCE = '_once() { [[ -e "$T/hit" ]] && return 1; touch "$T/hit"; }'
_MID_SWAP = 'mv() { [[ "${@: -1}" == */display.yaml ]] && _once && kill -KILL $$; command mv "$@"; }'
# `show -p ActiveState -p Job`: юнит интерфейса запускается сам; прочее — как у стенда
_STARTING = "\n".join([
    'eval "$(declare -f systemctl | sed \'1s/^systemctl/systemctl_stand/\')"',
    'systemctl() { if [[ "$1" == show && " $* " == *" -p Job "* ]]; then J "systemctl $*";',
    f'  if [[ "${{@: -1}}" == {QUICK} ]]; then printf "ActiveState=activating\\nJob=7\\n";',
    '  else printf "ActiveState=inactive\\nJob=\\n"; fi; return 0; fi',
    '  systemctl_stand "$@"; }',
])


@pytest.fixture()
def st(tmp_path):
    return Stand(tmp_path)


def test_a_boot_rollback_does_not_wait_for_an_interface_unit_that_is_starting(st):
    r = st.run(extra="\n".join([_ONCE, _MID_SWAP]))
    assert r.returncode == -9 and st.journal.exists(), r.stdout + r.stderr
    assert (st.awg / "awg0.conf").read_text() == CONF_NEW
    shutil.rmtree(st.work)
    (st.t / "active" / QUICK).unlink(missing_ok=True)
    st.run(call="restore_settle_start", extra=_STARTING)
    assert (st.awg / "awg0.conf").read_text() == CONF_OLD
    assert f"systemctl start {QUICK}" not in st.calls and f"systemctl restart {QUICK}" not in st.calls, st.calls
    assert f"systemctl --no-block restart {QUICK}" in st.calls, "конфиг вернулся другим, а перезапуска в очереди нет"
    assert not st.journal.exists()


def test_a_command_the_stand_did_not_build_fails_the_run(st):
    with pytest.raises(AssertionError, match="command not found"):
        st.run(call="DUMMY_not_built || true")
