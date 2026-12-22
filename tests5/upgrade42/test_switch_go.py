"""Терминал переноса: служба переключения — подставная, с памятью о юнитах; что услышит человек и что останется на диске."""
from __future__ import annotations

import pytest

from tests5.upgrade42.switchbox import ENV, U42, Box

BOT, SWITCH, BACK = "awg-bot.service", "awg-u42-switch.service", "awg-u42-back.service"

# state/<юнит> — слово is-active; state/tick<N> — что случится на N-й секунде ожидания
STUBS = '''
S="{state}"; D="{root}{u42}"
u42_prepare() {{ U42_ROLE=server; U42_AWG=/etc/amnezia; U42_ENV={env}; }}
u42_undo() {{ echo UNDO; }}
_u42_after() {{ echo "AFTER $U42_ROLE"; }}
now() {{ echo "$2" > "$S/$1"; }}
systemctl() {{
    case "$1" in
        is-active) [[ "$2" != --quiet ]] || shift
                   cat "$S/$2"; [[ "$(cat "$S/$2")" == active ]] ;;
        reset-failed) [[ "$(cat "$S/$2")" != failed ]] || now "$2" inactive ;;
    esac
}}
systemd-run() {{
    printf '%s\\n' "$@" > "{root}/run-args"
    if [[ "$(cat "$S/{switch}")" != inactive ]]; then return 1; fi
    now {switch} active; now {bot} inactive
}}
journalctl() {{ :; }}
i=0
sleep() {{ i=$((i + 1)); (( i < 200 )) || {{ echo ENDLESS; exit 9; }}; if [[ -f "$S/tick$i" ]]; then . "$S/tick$i"; fi; }}
U42_BACK_S=5
'''
OVER, FAILED, BOT_UP = f"now {SWITCH} inactive; ", f"now {SWITCH} failed; ", f"now {BOT} active; "
DONE = OVER + 'echo REPORT > "$D/report.txt"; : > "$D/COMMIT"'


class Go:
    def __init__(self, tmp) -> None:
        self.box = Box(tmp)
        self.state = self.box.root / "state"
        self.state.mkdir()
        self.unit(BOT, "active")
        self.unit(SWITCH, "inactive")
        self.unit(BACK, "inactive")

    def unit(self, name: str, word: str) -> None:
        (self.state / name).write_text(word + "\n")

    def tick(self, n: int, body: str) -> None:
        (self.state / f"tick{n}").write_text(body + "\n")

    def run(self, arg: str = "") -> tuple[int, str]:
        code, said = self.box.run(STUBS.format(state=self.state, root=self.box.root, u42=U42, env=ENV, switch=SWITCH, bot=BOT)
                                  + f'u42_go "{arg}"\n')
        assert "ENDLESS" not in said
        return code, said

    def args(self) -> list[str]:
        return (self.box.root / "run-args").read_text().replace(str(self.box.root), "").splitlines()

    def has(self, name: str) -> bool:
        return (self.box.at(U42) / name).exists()


@pytest.fixture
def go(tmp_path) -> Go:
    return Go(tmp_path)


def test_success_is_the_mark_and_its_report(go):
    go.tick(2, DONE)
    code, said = go.run()
    assert code == 0 and "REPORT" in said and "UNDO" not in said and "DIE" not in said


def test_the_service_is_started_with_the_return_behind_it(go):
    go.tick(1, DONE)
    assert go.run()[0] == 0
    args = go.args()
    assert args[:2] == ["--quiet", "--unit=awg-u42-switch"] and f"--property=OnFailure={BACK}" in args
    assert "--property=RuntimeMaxSec=1800" in args
    assert args[-7:] == ["/bin/bash", "/opt/awg-bot/.u42-code/awg-bot.sh", "__u42", "switch", "server", "/etc/amnezia", ENV]


@pytest.mark.parametrize("marks, does", [
    ((), f"systemctl --no-block start {BOT}"), (("armed",), f"systemctl --no-block start {BACK}"),
    (("armed", "COMMIT"), "awg-bot.sh __u42 after server"), (("COMMIT",), "awg-bot.sh __u42 after server")])
def test_the_end_of_the_service_finishes_what_was_torn(go, marks, does):
    """Чистой остановки (`systemctl stop`, SIGTERM) OnFailure= не видит: без своего конца службы хост остался бы наполовину."""
    go.tick(1, OVER + BOT_UP)
    go.run()
    for mark in marks:
        go.box.put(f"{U42}/{mark}", "")
    go.box.put("/opt/awg-bot/awg-bot.sh", f'echo "awg-bot.sh $*" >> "{go.box.log}"\n')
    post = [a for a in (go.box.root / "run-args").read_text().splitlines() if "ExecStopPost=" in a][0].partition("ExecStopPost=")[2]
    go.box.log.write_text("")
    assert go.box.run(post + "\n")[0] == 0
    assert go.box.calls().splitlines() == [does]


@pytest.mark.parametrize("left, again", [("armed", True), ("prev", True), ("why", False)])
def test_the_terminal_does_not_call_a_torn_cleaning_the_end(go, left, again):
    go.tick(1, DONE + f'; : > "$D/{left}"')
    code, said = go.run()
    assert code == 0 and "REPORT" in said and ("AFTER" in said) is again
    assert not again or said.index("AFTER") < said.index("REPORT")


def test_a_refusal_before_the_copy_names_its_own_reason(go):
    go.box.put(f"{U42}/why", "stale")
    go.tick(1, FAILED + BOT_UP + 'echo "fresh words." > "$D/why"')
    code, said = go.run()
    assert code == 1 and "fresh words. " in said and "stale" not in said and "UNDO" in said


def said_by_return(words: str) -> str:
    """Первая строка отчёта — какой её пишет сам возврат (upgrade42-back.sh)."""
    return f"Перенос не удался: {words}.\\nrest\\n"


@pytest.mark.parametrize("name, text", [("report.txt", said_by_return("stale").replace("\\n", "\n")), ("why", "stale\n")])
def test_a_killed_service_does_not_repeat_the_reason_of_the_last_attempt(go, name, text):
    go.box.put(f"{U42}/{name}", text)
    go.tick(1, FAILED + BOT_UP)
    code, said = go.run()
    assert code == 1 and "stale" not in said


def test_the_return_is_waited_for_however_long_it_unpacks(go):
    """Срок — только на запуск прежнего бота: распаковка дубля на медленном диске идёт минуты."""
    go.tick(1, FAILED + f': > "$D/armed"; now {BACK} activating')
    go.tick(60, f'now {BACK} inactive; mv "$D/armed" "$S/went"; printf "{said_by_return("real words")}" > "$D/report.txt"')
    go.tick(63, BOT_UP)
    code, said = go.run()
    assert code == 1 and "real words. " in said and "rest" not in said and "UNDO" in said and U42 not in said


def test_the_bot_that_is_up_before_the_return_is_over_is_not_the_end(go):
    """Конец возврата — снятая отметка: бота мог поднять и человек."""
    go.tick(1, FAILED + BOT_UP + f': > "$D/armed"; now {BACK} activating')
    go.tick(4, f'now {BACK} inactive; mv "$D/armed" "$S/went"; printf "{said_by_return("real words")}" > "$D/report.txt"')
    code, said = go.run()
    assert code == 1 and "real words. " in said and "UNDO" in said


def test_a_bot_that_does_not_come_back_is_told_and_the_copy_is_named(go):
    go.tick(1, FAILED)
    code, said = go.run()
    assert code == 1 and f"{U42}/prev" in said and "UNDO" not in said


def test_a_return_that_failed_is_told_and_nothing_is_dropped(go):
    go.tick(1, FAILED + f': > "$D/armed"; now {BACK} failed; echo words > "$D/why"')
    code, said = go.run()
    assert code == 1 and "words" in said and f"{U42}/prev" in said and "UNDO" not in said and go.has("armed")


def test_a_service_that_did_not_start_changes_nothing(go):
    go.unit(SWITCH, "active")
    code, said = go.run()
    assert code == 1 and said.index("UNDO") < said.index("DIE")


def test_the_failed_service_of_the_last_attempt_is_not_in_the_way(go):
    go.unit(SWITCH, "failed")
    go.tick(1, DONE)
    assert go.run()[0] == 0


@pytest.mark.parametrize("signed", [True, False])
def test_the_delivery_is_kept_for_the_gateways(go, signed):
    go.box.put(f"{U42}/release.tgz.sig", "stale")
    at = go.box.put("/tmp/a.tgz", "BODY")
    if signed:
        go.box.put("/tmp/a.tgz.sig", "SIG")
    go.tick(1, DONE)
    assert go.run(str(at))[0] == 0
    assert (go.box.at(U42) / "release.tgz").read_text() == "BODY"
    assert go.has("release.tgz.sig") is signed and (not signed or (go.box.at(U42) / "release.tgz.sig").read_text() == "SIG")
