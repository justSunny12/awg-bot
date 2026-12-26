"""Сценарий восстановления на systemd старше 253: отказ с кодом old_os до остановки частей.

Копию и план входу слияния передаёт `OpenFile=` временного юнита, а это свойство есть только с systemd 253.
На более старом (Debian 12 — 252) `systemd-run` отказывал, не запустив вход, и человек получал «слияние
копии не прошло» без причины. Теперь — свой код и слова до того, как что-либо остановлено; версию не
прочитать — не отказ: сценарий идёт дальше, как прежде. Стенд — tests5/scripts/restore/_stand.py;
`systemctl --version` отвечает подставным выводом, прочее — как у стенда.
"""
from __future__ import annotations

import pytest

from tests5.scripts.restore._stand import AGENT, BOT, CONF_OLD, CORE, Stand

pytestmark = pytest.mark.unit


def _version(out: str, rc: int = 0) -> str:
    """Вставка стенда: `systemctl --version` — выводом `out` и кодом `rc`; прочее — прежней подставной."""
    return ('eval "$(declare -f systemctl | sed \'1s/^systemctl/_stand_systemctl/\')"\n'
            f"systemctl() {{ if [[ \"${{1:-}}\" == --version ]]; then J \"systemctl --version\"; printf '%s' '{out}'; "
            f"return {rc}; fi; _stand_systemctl \"$@\"; }}")


@pytest.fixture()
def st(tmp_path):
    return Stand(tmp_path)


@pytest.mark.parametrize("out", ["systemd 252 (252.33-1~deb12u1)\n+PAM +AUDIT -APPARMOR\n",
                                 "systemd 249 (249.11-0ubuntu3)\n"], ids=["debian12", "older"])
def test_an_old_systemd_is_refused_before_any_part_stops(st, out):
    r = st.run(extra=_version(out))
    assert r.returncode == 1, r.stdout + r.stderr
    failed = st.marker("restore-failed.json")
    assert failed is not None and failed["code"] == "old_os", failed
    assert ("DIE восстановлению нужен systemd 253 или новее (Debian 13, Ubuntu 24.04) — ничего не изменилось"
            in r.stderr), r.stderr
    assert "systemctl --version" in st.calls, st.calls
    assert not [c for c in st.calls if c.startswith(("systemctl stop", "systemd-run", "python"))], \
        f"части остановлены или вход запущен до отказа по версии: {st.calls}"
    for unit in (CORE, AGENT, BOT):
        assert (st.t / "active" / unit).exists(), unit
    assert (st.data / "bot.db").read_bytes() == b"DUMMY live db"
    assert (st.awg / "awg0.conf").read_text(encoding="utf-8") == CONF_OLD
    assert st.marker("restore-done.json") is None


@pytest.mark.parametrize("out, rc", [("systemd 253 (253.5-1)\n", 0), ("systemd 257 (257.9-1~deb13u1)\n", 0),
                                     ("", 1), ("DUMMY not a version\n", 0)],
                         ids=["253", "257", "unread", "garbled"])
def test_a_new_or_unread_systemd_goes_on_to_the_restore(st, out, rc):
    """253 и новее — восстановление идёт; версия не прочитана (отказ команды, вывод не по форме) — не отказ:
    «не узнать» не превращается в «старый»."""
    r = st.run(extra=_version(out, rc))
    assert r.returncode == 0, r.stdout + r.stderr
    assert st.marker("restore-failed.json") is None
    assert st.marker("restore-done.json") is not None
    assert (st.data / "bot.db").read_bytes() == b"DUMMY merged db"
