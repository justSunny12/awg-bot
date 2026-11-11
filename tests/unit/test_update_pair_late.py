"""Предупреждение «пара останется, но резерв работать не будет» при обновлении с
версии, которая его не знает (install/lib/update.sh, reserve_after_late).

Первую половину обновления исполняет установленный код. У 4.2.0 предупреждения
нет — и при обновлении с неё человек его не видел. Вторая половина (уже новый
скрипт) говорит его сама: строкой, без вопроса (служба стоит, код подменён —
спрашивать поздно), и ещё раз в конце вывода. Первая половина этой версии
отмечает себя (AWG_UPDATE_PAIR_SAID=1) — тогда второй раз не звучит.

Цена ошибки: обновление одного сервера пары молча выключает резерв; повтор того
же предупреждения после вопроса — шум, который приучает его не читать.

Скрипт настоящий целиком (обвязка test_update_prev_data), Python установки —
подделка: на `tools.rsvafter` пишет свои аргументы и печатает AFTER.
"""
from __future__ import annotations

import re
import subprocess

import pytest

from tests.botscript import flat
from tests.unit.test_update_guard import _exe
from tests.unit.test_update_prev_data import NEW, OLD, _Cross

pytestmark = pytest.mark.unit

AFTER = ("Пара с сервером «Beta» останется, но резерв работать не будет: выпуски серверов окажутся "
         "несовместимы (здесь v5.0.0, там v4.2.0). Заработает, когда «Beta» обновится до v5.0.0")

_PYTHON = '''#!/bin/sh
[ "$1" = "-m" ] || exit 1
shift
echo "py $*" >> "$CALLS"
[ "$1" = tools.rsvafter ] || exit 1
[ -n "${AFTER:-}" ] && echo "$AFTER"
exit 0
'''


def _second_half(tmp_path, *, after: str = AFTER, said: bool = False) -> tuple[_Cross, subprocess.CompletedProcess]:
    host = _Cross(tmp_path)
    _exe(host.env_new / "bin" / "python", _PYTHON)
    env = {"PATH": f"{host.bin}:/usr/bin:/bin:/usr/sbin:/sbin", "CALLS": str(host.calls), "RUN_RC": "0",
           "TIMER_RC": "3", "CORE_RC": "3", "AWG_UPDATE_PREV": str(host.inst / ".prev-code"), "HOME": str(tmp_path),
           "AFTER": after}
    if said:
        env["AWG_UPDATE_PAIR_SAID"] = "1"
    # stdout и stderr — одним потоком: «в конце вывода» — это порядок строк для человека
    r = subprocess.run(["bash", str(host.script), "__post_update", "0"], stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, text=True, timeout=60, env=env)
    return host, r


def test_after_an_old_first_half_the_new_script_warns_and_repeats_it_at_the_end(tmp_path):
    host, r = _second_half(tmp_path)
    assert r.returncode == 0, r.stdout
    out = r.stdout
    assert out.count(AFTER) == 2, out
    assert "Продолжить обновление?" not in out, "служба уже стоит — вопрос поздний"
    # первый раз — до старта службы, второй — последним, после «Обновление завершено.»
    assert out.index(AFTER) < out.index("перезапущен")
    assert out.index("Обновление завершено.") < out.rindex(AFTER)
    assert out.rstrip().endswith(AFTER), out[-400:]
    # новая версия и её линия, «откуда» — прежняя версия и её линия (из .prev-code), не установленный код
    calls = host.log()
    assert f"py tools.rsvafter {NEW} {NEW} {OLD} 4.0.0" in calls, calls
    assert calls.index(f"py tools.rsvafter {NEW} {NEW} {OLD} 4.0.0") < calls.index("systemctl start awg-bot"), \
        "инструмент позван после старта службы: база уже не прежней схемы, а человек увидел бы строку поздно"


def test_after_a_first_half_that_said_it_there_is_no_second_warning(tmp_path):
    host, r = _second_half(tmp_path, said=True)
    assert r.returncode == 0, r.stdout
    assert AFTER not in r.stdout and not [c for c in host.log() if c.startswith("py tools.rsvafter")]


def test_nothing_to_say_is_silence(tmp_path):
    host, r = _second_half(tmp_path, after="")
    assert r.returncode == 0, r.stdout
    assert "Пара" not in r.stdout and [c for c in host.log() if c.startswith("py tools.rsvafter")]


def test_a_tool_that_fails_is_not_a_hindrance(tmp_path):
    host = _Cross(tmp_path)
    _exe(host.env_new / "bin" / "python", "#!/bin/sh\necho Traceback >&2\nexit 1\n")
    r = host.post_update()
    assert "Traceback" not in r.stderr and "Пара" not in r.stderr and "Обновление завершено." in r.stdout


def test_the_first_half_marks_itself_after_the_question_and_before_the_new_script():
    m = re.search(r"^cmd_update\(\) \{.*?^\}$", flat(), re.S | re.M)
    assert m
    body = m.group(0)
    assert body.index("reserve_after_gate") < body.index("export AWG_UPDATE_PAIR_SAID=1") \
        < body.index('exec "$INSTALL_DIR/awg-bot.sh" __post_update')
