"""Файл секретов части агента (`kernel/secretfile.py`): записи владельца, форма значения, права файла.

Цена ошибки: модуль читает или затирает чужой секрет; значение с переводом строки или `=` ломает
разбор файла для всех владельцев; запись теряет строки, которые положили другие владельцы или человек;
файл с токенами ложится читаемым всем; текст отказа уносит значение секрета в журнал.
"""
from __future__ import annotations

import stat

import pytest

from awgbot.agent.kernel.secretfile import EnvFile, valid

TOKEN = "DUMMY:token-value_1"


@pytest.fixture
def path(tmp_path):
    return tmp_path / "secrets.env"


def test_a_value_put_is_read_back_and_a_missing_one_is_none(path):
    f = EnvFile(path, ["GW_BOT_TOKEN_1", "GW_BOT_TOKEN_2"])
    assert f.get("GW_BOT_TOKEN_1") is None, "файла нет — а запись нашлась"
    f.put("GW_BOT_TOKEN_1", TOKEN)
    assert f.get("GW_BOT_TOKEN_1") == TOKEN and f.get("GW_BOT_TOKEN_2") is None


def test_the_file_is_private_to_its_owner(path):
    EnvFile(path, ["GW_BOT_TOKEN_1"]).put("GW_BOT_TOKEN_1", TOKEN)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600, "файл секретов читаем не только владельцу"


def test_a_put_replaces_its_line_and_keeps_others_and_comments(path):
    path.write_text("# токены ботов слотов\nOTHER_OWNER=DUMMY-other\n\nGW_BOT_TOKEN_1=DUMMY-old\n", encoding="utf-8")
    f = EnvFile(path, ["GW_BOT_TOKEN_1"])
    f.put("GW_BOT_TOKEN_1", TOKEN)
    lines = path.read_text(encoding="utf-8").splitlines()
    assert "# токены ботов слотов" in lines and "OTHER_OWNER=DUMMY-other" in lines, \
        "чужая строка или комментарий потеряны"
    assert [ln for ln in lines if ln.startswith("GW_BOT_TOKEN_1=")] == [f"GW_BOT_TOKEN_1={TOKEN}"], \
        "запись не заменена, а продублирована"


def test_drop_says_whether_there_was_a_record_and_leaves_the_rest(path):
    path.write_text("OTHER_OWNER=DUMMY-other\nGW_BOT_TOKEN_1=DUMMY-old\n", encoding="utf-8")
    f = EnvFile(path, ["GW_BOT_TOKEN_1"])
    assert f.drop("GW_BOT_TOKEN_1") is True and f.get("GW_BOT_TOKEN_1") is None
    assert f.drop("GW_BOT_TOKEN_1") is False
    assert path.read_text(encoding="utf-8") == "OTHER_OWNER=DUMMY-other\n"


def test_a_name_of_another_owner_is_refused_for_every_operation(path):
    path.write_text("OTHER_OWNER=DUMMY-other\n", encoding="utf-8")
    f = EnvFile(path, ["GW_BOT_TOKEN_1"])
    for op in (lambda: f.get("OTHER_OWNER"), lambda: f.put("OTHER_OWNER", TOKEN), lambda: f.drop("OTHER_OWNER")):
        with pytest.raises(KeyError):
            op()
    assert path.read_text(encoding="utf-8") == "OTHER_OWNER=DUMMY-other\n", "чужая запись тронута"


@pytest.mark.parametrize("value", ["", "two words", "line\nnext", 'quo"te', "it's", "a=b", "й", "x" * 513])
def test_a_value_out_of_form_is_refused_without_the_value_in_the_text(path, value):
    f = EnvFile(path, ["GW_BOT_TOKEN_1"])
    with pytest.raises(ValueError) as e:
        f.put("GW_BOT_TOKEN_1", value)
    assert not valid(value)
    if value:
        assert value not in str(e.value), "значение секрета попало в текст отказа"
    assert not path.exists(), "файл записан при отказе"


def test_a_name_out_of_form_is_refused_when_the_file_is_made(path):
    with pytest.raises(ValueError):
        EnvFile(path, ["gw_token"])
