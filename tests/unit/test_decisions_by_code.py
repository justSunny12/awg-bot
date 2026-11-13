"""Решение — по коду причины, слова — человеку: фасады обвязки шлюза и скриптов
линков, разбор приглашения, вывод скриптов поставки.

Фасад получает от службы хоста имя и причину отказа и слово итога скрипта, а
человеку отдаёт фразу. Вызывающий, который выбирает ветку по словам этой фразы,
ломается от вычитки: слово поменяли — и «повторить позже» молча стало
окончательным отказом раздела, срок — отказом с откатом поверх работающего
юнита, чужое приглашение — «повреждённым».

Цена ошибки (каждый тест — два направления: код с другими словами ведёт в ту же
ветку, прежние слова без кода — нет):
- занятая обвязка без повтора: документ конфигурации шлюза считается
  отвергнутым и не приходит снова, шлюз остаётся на прежних подсетях;
- срок, принятый за отказ: файлы откатываются, а юнит доработает с новыми —
  тумблер показывает одно, таблица делает другое;
- слова человеку изменились: фразы идут в карточку шлюза и уведомления —
  сверяются байт в байт.
"""
from __future__ import annotations

import pathlib
import re

import pytest

from awgbot.agent.gw.cfg import _uplinkback, _uplinktxn
from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.reserve.pair import pairing
from awgbot.common import pairtoken, scriptout, tokenwire
from awgbot.core.link.model import HOW_TIMEOUT, Script
from awgbot.infra import coreclient, corewords, gwguard, linkscripts
from awgbot.infra.gwguard import common as gwcommon
from awgbot.infra.gwguard import script as gwscript
from tests.unit.test_gwguard_later import _Refusing
from tests.unit.test_wgconf_allowed import LINK

pytestmark = pytest.mark.unit

INSTALL = pathlib.Path(__file__).resolve().parents[2] / "install"


def _link_file(tmp_path):
    p = tmp_path / "link.next"
    p.write_text(LINK, encoding="utf-8")
    return str(p)


@pytest.fixture()
def reworded(monkeypatch):
    """Вычитка поменяла слова отказов службы хоста и занятой обвязки."""
    class Reworded(gwcommon.GwGuardLater):
        def __init__(self, text: str) -> None:
            super().__init__("хост перегружен, зайди попозже")

    monkeypatch.setattr(corewords, "refusal", lambda what, e: f"{what}: хост ответил иначе")
    monkeypatch.setattr(gwcommon, "GwGuardLater", Reworded)


# ── обвязка шлюза: занято ────────────────────────────────────────────────────

BUSY_WORDS = [({"why": "script", "seconds": 0}, "обвязка занята другим прогоном (script)"),
              ({"why": "ours"}, "обвязка занята другим прогоном (ours)"),
              ({"why": "pool"}, "конфиг линка: служба хоста занята (pool)"),
              ({"why": "executor"}, "конфиг линка: служба хоста занята (executor)")]


@pytest.mark.parametrize("data, words", BUSY_WORDS, ids=lambda v: v.get("why") if isinstance(v, dict) else None)
def test_a_busy_link_apply_says_the_former_words_and_carries_the_code(tmp_path, data, words):
    coreclient.use(_Refusing("busy", data))
    got = gwguard.link_apply(_link_file(tmp_path))
    assert got == (False, words), got
    assert got.why == gwguard.BUSY and gwguard.is_busy(got) and not gwguard.is_timeout(got)


@pytest.mark.parametrize("data", [d for d, _ in BUSY_WORDS], ids=lambda v: v.get("why"))
def test_rewording_the_busy_refusal_keeps_it_busy(tmp_path, reworded, data):
    coreclient.use(_Refusing("busy", data))
    got = gwguard.link_apply(_link_file(tmp_path))
    assert "занята" not in got[1], f"слова не подменились — тест ничего не проверяет: {got[1]!r}"
    assert gwguard.is_busy(got), "занятость узнали по словам: после вычитки повтора не будет"


@pytest.mark.parametrize("name, data", [("unavailable", {"why": "absent"}), ("unavailable", {"why": "connect"}),
                                        ("invalid", {"path": "conf", "why": "whitelist"}), ("failed", {"why": "timeout"}),
                                        ("timeout", {"op": "link.gw_link_apply"})],
                         ids=lambda v: v if isinstance(v, str) else v.get("why") or "call")
def test_other_refusals_of_link_apply_are_not_busy(tmp_path, name, data):
    """Повтор документа назначается только занятости. Служба хоста не запущена —
    тоже «позже» для юнита, но конфиг линка при ней и прежде не повторялся."""
    coreclient.use(_Refusing(name, data))
    got = gwguard.link_apply(_link_file(tmp_path))
    assert got[0] is False and not gwguard.is_busy(got), got
    assert got.why == (gwguard.TIMEOUT if name == "timeout" else gwguard.REFUSED), got.why


def test_words_about_busy_without_the_code_are_not_busy(tmp_path, monkeypatch):
    assert not gwguard.is_busy((False, "обвязка занята другим прогоном (script)"))
    assert not gwguard.is_busy(gwguard.Ran(False, "конфиг линка: служба хоста занята (pool)", why=gwguard.REFUSED))
    got = gwguard.link_apply(str(tmp_path / "нет.conf"))
    assert got[0] is False and got.why == gwguard.REFUSED and "не прочитан" in got[1], got
    monkeypatch.setattr(gwscript.config, "GUEST", True)
    guest = gwguard.link_apply(_link_file(tmp_path))
    assert guest == (False, gwscript.GUEST_REFUSED) and guest.why == gwguard.REFUSED


def test_the_result_is_still_the_former_pair():
    got = gwguard.Ran(True, "link: syncconf", how="syncconf")
    ok, out = got
    assert (ok, out) == (True, "link: syncconf") and got == (True, "link: syncconf") and len(got) == 2
    assert (got.how, got.why) == ("syncconf", "")


# ── обвязка шлюза: слово итога скрипта ───────────────────────────────────────

class _Link:
    """Служба хоста, отвечающая готовым итогом скрипта."""

    def __init__(self, script: Script) -> None:
        self._script = script

    def gw_link_apply(self, *a):
        return self._script

    def gw_uplink_begin(self, *a):
        return self._script


@pytest.mark.parametrize("how", ["unchanged", "syncconf", "restarted", ""])
def test_the_link_outcome_word_is_the_one_the_host_service_gave(tmp_path, monkeypatch, how):
    """Вывод говорит одно, поле итога — другое: верят полю, вывод заново не разбирают."""
    monkeypatch.setattr(gwscript, "_link", lambda: _Link(Script(True, how, "link: restarted\nuplink: installed")))
    got = gwguard.link_apply(_link_file(tmp_path))
    assert got == (True, "link: restarted\nuplink: installed") and gwguard.link_applied_how(got) == how
    assert gwguard.link_applied_how((True, "link: restarted")) == "", "слово итога прочитано из вывода"


@pytest.mark.parametrize("ok, how", [(True, "unchanged"), (True, "installed"), (False, "refused"), (False, "")])
def test_the_uplink_outcome_word_is_the_one_the_host_service_gave(tmp_path, monkeypatch, ok, how):
    from tests.unit.test_core_link_gw import UPLINK
    p = tmp_path / "uplink.next"
    p.write_text(UPLINK, encoding="utf-8")
    monkeypatch.setattr(gwscript, "_link", lambda: _Link(Script(ok, how, "ОШИБКА: не тот\nuplink: installed")))
    got = gwguard.uplink_begin(str(p), "awg0", {}, 0)
    assert got[0] is ok and gwguard.uplink_applied_how(got) == how
    assert gwguard.uplink_applied_how((False, "uplink: refused")) == "", "слово итога прочитано из вывода"


# ── обвязка шлюза: срок реассерта ────────────────────────────────────────────

def test_a_reassert_over_the_call_ceiling_is_a_timeout_in_the_former_words():
    coreclient.use(_Refusing("timeout", {"op": "unit.restart"}))
    got = gwguard.reassert()
    assert got == (False, "скрипт обвязки не отработал за 90 с"), got
    assert got.why == gwguard.TIMEOUT and gwguard.is_timeout(got)


def test_rewording_the_refusal_keeps_the_reassert_timeout(reworded):
    coreclient.use(_Refusing("timeout", {"op": "unit.restart"}))
    assert gwguard.is_timeout(gwguard.reassert()), "срок узнали по словам отказа: файлы откатятся поверх идущего юнита"


@pytest.mark.parametrize("name, data", [("failed", {"why": "timeout"}), ("busy", {"why": "pool"}),
                                        ("unavailable", {"why": "absent"}), ("failed", {"cmd": "systemctl", "tail": "(timeout"})],
                         ids=["failed-timeout", "busy", "absent", "words"])
def test_other_refusals_of_the_reassert_are_not_a_timeout(name, data):
    coreclient.use(_Refusing(name, data))
    got = gwguard.reassert()
    assert got[0] is False and not gwguard.is_timeout(got), got
    assert not gwguard.is_timeout(gwguard.Ran(False, f"юнит обвязки {gwguard.TIMEOUT_MARK} 90 с", why=gwguard.REFUSED))


# ── транзакция аплинка: «позже» и причина человеку ───────────────────────────

def test_busy_if_locked_follows_the_later_flag_not_the_words():
    with pytest.raises(_uplinktxn.Busy, match="совсем иные слова"):
        _uplinktxn.busy_if_locked(gwguard.GwGuardLater("совсем иные слова"))
    _uplinktxn.busy_if_locked(gwguard.GwGuardError("обвязка занята другим прогоном (script)"))   # слова без признака


@pytest.mark.parametrize("out, want", [
    ("── Аплинк\nОШИБКА: конфиг аплинка не прошёл проверку — не установлен\nuplink: refused\n",
     "ОШИБКА: конфиг аплинка не прошёл проверку — не установлен"),
    ("  ОШИБКА: аплинк с новым конфигом не поднялся — откатываю на прежний\n  ОШИБКА: прежний конфиг аплинка не вернулся — копия: /x\n",
     "ОШИБКА: прежний конфиг аплинка не вернулся — копия: /x"),
    ("awg-quick: `awg0' already exists\nuplink: refused\n\n", "awg-quick: `awg0' already exists"),
    ("uplink: refused\n", "скрипт отказал"), ("", "скрипт отказал"), (None, "скрипт отказал")])
def test_the_uplink_refusal_reason_is_worded_as_before(out, want):
    assert _uplinkback.reason(out) == want


# ── скрипты линков стороны сервера ───────────────────────────────────────────

def test_a_link_script_over_its_ceiling_is_told_by_the_outcome_code_not_the_words():
    late = Script(False, HOW_TIMEOUT, "служба хоста сказала о сроке иначе")
    with pytest.raises(linkscripts.LinkScriptError) as ei:
        linkscripts._call(linkscripts.SLOT, "--rekey-commit", lambda mode: late)
    assert str(ei.value) == "скрипт линка (--rekey-commit) не уложился в 110 с"


def test_words_about_the_ceiling_in_the_script_output_are_not_a_timeout():
    said = Script(False, "", "скрипт routing-link-setup.sh не отработал за 110 с")
    with pytest.raises(linkscripts.LinkScriptError) as ei:
        linkscripts._call(linkscripts.PAIR, "--join", lambda mode: said)
    assert str(ei.value) == "скрипт линка пары (--join) не отработал: скрипт routing-link-setup.sh не отработал за 110 с"


@pytest.mark.parametrize("out, tail", [
    ("── Стадия\n  ОШИБКА: порт 51821 занят\n  подробности ниже\n", "ОШИБКА: порт 51821 занят"),
    ("ОШИБКА: первая\nОШИБКА: вторая\nrekey: failed\n", "ОШИБКА: вторая"),
    ("routing-link-setup.sh: порт линка (LINK_PORT) не по форме\n", "routing-link-setup.sh: порт линка (LINK_PORT) не по форме"),
    ("", "")])
def test_a_refusing_link_script_is_worded_by_its_error_line_or_tail(out, tail):
    with pytest.raises(linkscripts.LinkScriptError) as ei:
        linkscripts._call(linkscripts.SLOT, "--adopt", lambda mode: Script(False, "failed", out))
    assert str(ei.value) == "скрипт линка (--adopt) не отработал: " + tail


# ── вывод скриптов поставки ──────────────────────────────────────────────────

@pytest.mark.parametrize("out, want", [("ОШИБКА: раз\n", "ОШИБКА: раз"), ("шум\n  ОШИБКА: с отступом\nхвост\n", "ОШИБКА: с отступом"),
                                       ("ОШИБКА: первая\nшум\nОШИБКА: последняя\nitog: x\n", "ОШИБКА: последняя"),
                                       ("ошибка: строчными\nВНИМАНИЕ: не то\n", ""), ("о ОШИБКА посреди строки\n", ""),
                                       ("", ""), (None, "")])
def test_the_error_line_of_a_script_output(out, want):
    assert scriptout.error_line(out) == want


def test_what_a_script_said_skips_its_outcome_lines():
    assert scriptout.said("шум\nlink: restarted\n", "link") == "шум"
    assert scriptout.said("шум\nuplink: refused\n", "link") == "uplink: refused"
    assert scriptout.said("link: unchanged\n\n", "link") == ""
    assert scriptout.said("хвост\nОШИБКА: причина\nlink: x\n", "link") == "ОШИБКА: причина"


def test_a_warning_line_starts_with_the_word():
    assert scriptout.is_warning("ВНИМАНИЕ: NETMAP не встал")
    assert not scriptout.is_warning("  ВНИМАНИЕ: с отступом") and not scriptout.is_warning("зона: ВНИМАНИЕ")


SCRIPTS_RUN_BY_FACADES = ("routing-link-setup.sh", "reserve-pair-setup.sh", "routing-gw-setup.sh", "reserve-zone-setup.sh")


@pytest.mark.parametrize("name", SCRIPTS_RUN_BY_FACADES)
def test_the_scripts_word_their_refusals_with_the_same_prefix(name):
    """Начало строки-причины — одно у скриптов и у того, кто читает их вывод:
    слово в скрипте поменяли — человек вместо причины увидит хвост вывода."""
    text = (INSTALL / name).read_text(encoding="utf-8")
    assert f"{scriptout.ERROR}: " in text, f"{name}: строк «{scriptout.ERROR}: …» нет"
    die = re.search(r"^die\(\) \{(.*)$", text, re.M)
    if die:
        assert scriptout.ERROR in die.group(1), f"{name}: die() пишет причину другими словами: {die.group(0)}"
    wrong = re.findall(r"""(?:say|printf '%s\\n') ["'] *(?:Ошибка|ошибка|ERROR|Error)\b[^\n]*""", text)
    assert not wrong, f"{name}: причина отказа другим началом строки: {wrong[:3]}"


def test_the_zone_script_words_its_warnings_with_the_same_prefix():
    text = (INSTALL / "reserve-zone-setup.sh").read_text(encoding="utf-8")
    assert re.search(rf"""^\s*(?:say|printf|echo|warn\(\)).*["']{scriptout.WARNING}""", text, re.M), \
        "скрипт зоны пишет предупреждения другим началом строки"


def test_no_script_names_its_outcome_with_the_word_kept_for_the_ceiling():
    """`how` итога при снятии по сроку — слово службы хоста; свой итог с тем же
    словом сделал бы отказ скрипта неотличимым от срока."""
    for path in sorted(INSTALL.glob("*.sh")):
        found = re.findall(rf"\b(?:rekey|join|link|uplink|stage|peer|endpoint|rollback): *{HOW_TIMEOUT}\b",
                           path.read_text(encoding="utf-8"))
        assert not found, f"{path.name}: {found}"


# ── приглашение в пару ───────────────────────────────────────────────────────

def _wrapped(first: int) -> str:
    return tokenwire.wrap(pairtoken.PREFIX, bytes([first]) + b"\x00" * 200)


CASES = [("привет, это не то", tokenwire.NOT_OURS, "это не приглашение в пару", "Это не приглашение в резерв"),
         (_wrapped(pairtoken.FORMAT + 1), tokenwire.NEWER, "приглашение другого формата — обнови бот",
          "Приглашение другого формата — обнови бот"),
         (pairtoken.PREFIX + "A" * 60, tokenwire.DAMAGED, "приглашение повреждено",
          "Приглашение повреждено — попроси переслать его заново"),
         (_wrapped(pairtoken.FORMAT), tokenwire.DAMAGED, "приглашение повреждено",
          "Приглашение повреждено — попроси переслать его заново")]


@pytest.mark.parametrize("text, why, said, shown", CASES, ids=["not-ours", "newer", "damaged-sum", "damaged-body"])
def test_a_token_that_does_not_parse_names_the_reason_by_code(text, why, said, shown):
    with pytest.raises(pairtoken.TokenError) as ei:
        pairtoken.decode(text)
    assert (ei.value.why, str(ei.value)) == (why, said)
    with pytest.raises(ServiceError) as shown_as:
        pairing.reserve_accept_parse(None, text)
    assert str(shown_as.value) == shown


@pytest.mark.parametrize("why, shown", [(tokenwire.NOT_OURS, "Это не приглашение в резерв"),
                                        (tokenwire.NEWER, "Приглашение другого формата — обнови бот"),
                                        (tokenwire.DAMAGED, "Приглашение повреждено — попроси переслать его заново")])
def test_rewording_the_token_error_keeps_the_answer(monkeypatch, why, shown):
    def decode(text):
        raise pairtoken.TokenError("вычитанные слова разбора", why)

    monkeypatch.setattr(pairtoken, "decode", decode)
    with pytest.raises(ServiceError) as ei:
        pairing.reserve_accept_parse(None, "AWGP1.x")
    assert str(ei.value) == shown


@pytest.mark.parametrize("words", ["это не приглашение в пару", "приглашение другого формата — обнови бот"])
def test_the_former_words_without_the_code_do_not_choose_the_answer(monkeypatch, words):
    def decode(text):
        raise pairtoken.TokenError(words)

    monkeypatch.setattr(pairtoken, "decode", decode)
    with pytest.raises(ServiceError) as ei:
        pairing.reserve_accept_parse(None, "AWGP1.x")
    assert str(ei.value) == "Приглашение повреждено — попроси переслать его заново"


def test_the_join_token_names_the_reason_by_code_too():
    from awgbot.util import jointoken
    with pytest.raises(jointoken.TokenError) as ei:
        jointoken.decode("не команда")
    assert (ei.value.why, str(ei.value)) == (tokenwire.NOT_OURS, "это не команда подключения")
