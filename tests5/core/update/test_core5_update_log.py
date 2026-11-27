"""`update.apply`: отказ проверки — строкой в журнал службы хоста с кодом причины и версией
из подписи.

Цена ошибки: отказ без причины в журнале — на хосте не видно, почему выпуск не встал;
путь архива или текст подписи в строке — мусор и чужие данные в журнале.
"""
from __future__ import annotations

import logging

import pytest

from tests5.core.update import _make as mk
from tests5.core.update.test_core5_update_apply import _apply, _nothing_left, host  # noqa: F401 — фикстура хоста

CASES = {
    "unknown_key": (lambda d: mk.sign(d, mk.STRANGER_SEED), lambda: mk.newer()),
    "version_mismatch": (lambda d: mk.sign(d, version=mk.newer(mk.newer())), lambda: mk.newer(mk.newer())),
    "no_sig": (lambda d: "", lambda: "?"),
    "sig_shape": (lambda d: "{}", lambda: "?"),
}


def _refusals(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.getMessage().startswith("обновление отклонено")]


@pytest.mark.parametrize("why", sorted(CASES))
def test_a_refusal_is_logged_with_its_reason_and_the_version_of_the_signature(host, core_as, caplog, why):  # noqa: F811
    make, version = CASES[why]
    data = mk.archive()
    sig = make(data)
    with caplog.at_level(logging.WARNING):
        _apply(core_as("agent"), data, sig, refused=True)
    assert _refusals(caplog) == [f"обновление отклонено: {why} (v{version()} по подписи)"], caplog.text
    line = _refusals(caplog)[0]
    assert "/tmp" not in line and (not sig or sig not in line), "в журнал ушли путь или подпись"
    _nothing_left(host, data, sig)


def test_without_keys_another_sha_is_logged_too(core_system, core_env, core_as, caplog):
    mk.installer(core_system)
    mk.delivery(core_system, core_env, roles=())
    data = mk.archive()
    with caplog.at_level(logging.WARNING):
        _apply(core_as("agent"), data, "", sha256="0" * 64, refused=True)
    assert _refusals(caplog) == ["обновление отклонено: sha_mismatch (v? по подписи)"], caplog.text
