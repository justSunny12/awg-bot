"""Блокировки прежнего процесса поверх core (infra/awg/blocks.py → core/fw).

`block_ip`, `unblock_ip`, `blocked_ip_counts`, `blocked_ips`, `is_blocked` —
прежние функции по одному адресу. Теперь это «прочитать принятый список —
поправить — отдать следующим поколением» к core, который ставит список
набором nft. Здесь core настоящий, в том же процессе, над подставным ядром
(`tests/corekit.py`, фикстура `core_inproc` из conftest).

Цена ошибки: адрес, потерянный между чтением и записью (два потока, другой
клиент сдвинул список), — заблокированное устройство ходит в сеть, а
разблокированное, «воскресшее» из прежнего списка, — нет. Отказ core,
просочившийся наружу не `AwgError`, роняет сверку блокировок и обработчик
истечения: они ловят только `AwgError`. Проверка «заблокирован ли» по
принятому списку, а не по ядру, прятала бы снесённую таблицу от сверки.
"""
import threading

import pytest

from awgbot.core.os.host import Done
from awgbot.infra import awg, coreclient
from awgbot.proto.errors import RemoteError
from awgbot.proto.transport.inproc import InProc
from tests.corekit import NFT_LOAD, Kernel, LocalCore, legacy_rule

pytestmark = pytest.mark.unit


def _image():
    got = coreclient.fw().drop_get()
    return got.gen, tuple(str(a) for a in got.addrs)


class _Meddler:
    """Вызывающая сторона, за спиной которой другой клиент core (второй процесс)
    правит список между нашим чтением и записью: после каждого из первых
    `times` ответов на `fw.drop_get` он кладёт свой список следующим поколением."""

    def __init__(self, local, times):
        self.local = local
        self.times = times
        self.n = 0
        self.other = InProc(local.core.dispatcher, client="agent", part="agent", via="core")
        self.other.hello()

    @property
    def via(self):
        return "core"

    def call(self, method, params=None, **kw):
        out = self.local.call(method, params, **kw)
        if method == "fw.drop_get" and self.n < self.times:
            self.n += 1
            gen, addrs = out[0]["gen"], out[0]["addrs"]
            self.other.call("fw.drop_put", {"addrs": sorted({*addrs, f"10.8.9.{self.n}"}),
                                            "gen": gen + 1})
        return out


class _Refusing:
    """Core, отказывающий любой операцией одним и тем же отказом."""

    def __init__(self, name, data):
        self.error = (name, data)
        self.calls = []

    @property
    def via(self):
        return "core"

    def call(self, method, params=None, **kw):
        self.calls.append(method)
        raise RemoteError(*self.error, via="core")


# ── норма ────────────────────────────────────────────────────────────────────
def test_block_puts_the_address_into_the_kernel_set_as_next_generation(core_inproc):
    awg.block_ip("10.8.0.9")
    assert _image() == (1, ("10.8.0.9",)), _image()
    assert core_inproc.kernel.set == ["10.8.0.9"], core_inproc.kernel.set
    awg.block_ip("10.8.0.3")
    assert _image() == (2, ("10.8.0.3", "10.8.0.9")), _image()


def test_unblock_removes_only_that_address(core_inproc):
    awg.block_ip("10.8.0.9")
    awg.block_ip("10.8.0.3")
    awg.unblock_ip("10.8.0.9")
    assert _image() == (3, ("10.8.0.3",)), _image()
    assert core_inproc.kernel.set == ["10.8.0.3"]


def test_block_and_unblock_are_idempotent_and_do_not_bump_the_generation(core_inproc):
    """Повтор не идёт на хост и не двигает поколение: сверка зовёт блокировку
    на каждый заблокированный адрес каждый раз."""
    awg.block_ip("10.8.0.9")
    loads = core_inproc.host.commands().count(NFT_LOAD)
    awg.block_ip("10.8.0.9")
    assert _image() == (1, ("10.8.0.9",)), _image()
    assert "fw.drop_put" not in core_inproc.calls[2:], core_inproc.calls
    awg.unblock_ip("10.8.0.7")                                   # не был заблокирован
    assert _image() == (1, ("10.8.0.9",)), _image()
    assert core_inproc.host.commands().count(NFT_LOAD) == loads, "повтор дошёл до ядра"


def test_unblock_before_any_accepted_list_still_asks_core_once(core_inproc):
    """Принятого списка у core ещё нет (поколение 0) — снятие блокировки всё
    равно идёт к core командой: только так core принимает прежние правила
    iptables, если старт их не принял (см. следующий тест). Прежних правил нет —
    одна команда, принятый список пуст, поколение 1, никто не заблокирован."""
    awg.unblock_ip("10.8.0.9")
    assert core_inproc.calls == ["fw.drop_get", "fw.drop_put"], core_inproc.calls
    assert _image() == (1, ())
    assert core_inproc.kernel.set == [], core_inproc.kernel.set
    n = len(core_inproc.calls)
    awg.unblock_ip("10.8.0.9")
    assert core_inproc.calls[n:] == ["fw.drop_get"], f"повтор при принятом списке снова пошёл к core: {core_inproc.calls}"


def test_unblock_of_a_legacy_address_before_core_adopted_it_frees_the_address(core_inproc):
    """Первый старт после обновления, а прежние правила iptables старт core не
    принял (замок xtables занят дольше срока): у core поколение 0 и пустой
    список. Снятие блокировки адреса из прежнего правила раньше выходило, ничего
    не сделав (`было == стало == пусто`), — адрес оставался закрытым правилом,
    а потом его принимали в набор. Теперь команда идёт: core принимает прежние
    правила (`stale`), второй круг снимает адрес из принятого списка, и прежнее
    правило уходит уборкой ближайшего такта core (команда уборку не ведёт);
    чужие прежние адреса остаются заблокированными."""
    core_inproc.kernel.forward = [legacy_rule("10.8.0.9"), legacy_rule("10.8.0.5")]
    awg.unblock_ip("10.8.0.9")
    assert _image() == (2, ("10.8.0.5",)), _image()
    assert core_inproc.kernel.set == ["10.8.0.5"], core_inproc.kernel.set
    core_inproc.core.check()
    assert core_inproc.kernel.forward == [], f"прежнее правило осталось держать адрес: {core_inproc.kernel.forward}"
    assert awg.is_blocked("10.8.0.9") is False and awg.is_blocked("10.8.0.5") is True


def test_counts_and_sets_come_from_the_kernel(core_inproc):
    awg.block_ip("10.8.0.9")
    awg.block_ip("10.8.0.3")
    assert awg.blocked_ip_counts() == {"10.8.0.3": 1, "10.8.0.9": 1}
    assert awg.blocked_ips() == {"10.8.0.3", "10.8.0.9"}
    assert awg.is_blocked("10.8.0.9") is True
    assert awg.is_blocked("10.8.0.4") is False


def test_is_blocked_and_blocked_ips_look_at_the_kernel_not_the_accepted_list(core_inproc):
    """Таблицу в ядре снесли (или набор правили руками): принятый список
    прежний, а проверка обязана видеть ядро — по ней сверка накладывает
    блокировку заново."""
    awg.block_ip("10.8.0.9")
    awg.block_ip("10.8.0.3")
    core_inproc.kernel.set = ["10.8.0.3", "10.8.0.77"]
    assert awg.is_blocked("10.8.0.9") is False, "проверка смотрит в принятый список, а не в ядро"
    assert awg.is_blocked("10.8.0.77") is True
    assert awg.blocked_ips() == {"10.8.0.3", "10.8.0.77"}
    core_inproc.kernel.set = None                               # таблицы нет вовсе
    assert awg.blocked_ips() == set()
    assert _image() == (2, ("10.8.0.3", "10.8.0.9")), "чтение ядра тронуло принятый список"


# ── первая команда после обновления ──────────────────────────────────────────
def test_first_block_after_update_keeps_every_legacy_address(core_inproc):
    """Прежние правила iptables стоят, принятого списка нет, старт core их не
    принял (команда пришла первой): `stale` на первом шаге, перечитанный
    список — прежние адреса, и новый адрес добавляется к ним, а не вместо."""
    core_inproc.kernel.forward = [legacy_rule("10.8.0.5"), legacy_rule("10.8.0.6")]
    awg.block_ip("10.8.0.9")
    assert core_inproc.calls == ["fw.drop_get", "fw.drop_put", "fw.drop_get", "fw.drop_put"], core_inproc.calls
    assert _image() == (2, ("10.8.0.5", "10.8.0.6", "10.8.0.9")), _image()
    assert core_inproc.kernel.set == ["10.8.0.5", "10.8.0.6", "10.8.0.9"], core_inproc.kernel.set
    core_inproc.core.check()                                 # уборку ведёт такт core, не команда
    assert core_inproc.kernel.forward == [], "прежние правила не сняты"


def test_after_restore_legacy_addresses_are_already_the_list(core_inproc):
    core_inproc.kernel.forward = [legacy_rule("10.8.0.5"), legacy_rule("10.8.0.5")]
    core_inproc.core.restore()
    assert awg.blocked_ips() == {"10.8.0.5"}
    awg.unblock_ip("10.8.0.5")
    assert awg.is_blocked("10.8.0.5") is False
    assert _image() == (2, ())


# ── гонки и повторы ──────────────────────────────────────────────────────────
def test_list_moved_by_another_client_is_reread_and_no_address_is_lost(core_inproc):
    """Другой клиент core положил свой список между нашим чтением и записью:
    наша запись — `stale`, шаг повторяется с перечитанным списком, в итоге в
    списке и его адрес, и наш."""
    meddler = _Meddler(core_inproc, times=1)
    coreclient.use(meddler)
    awg.block_ip("10.8.0.9")
    gen, addrs = _image()
    assert set(addrs) == {"10.8.9.1", "10.8.0.9"}, f"адрес потерян: {addrs}"
    assert gen == 2, gen
    assert set(core_inproc.kernel.set) == {"10.8.9.1", "10.8.0.9"}


def test_unblock_after_a_moved_list_keeps_the_other_clients_address(core_inproc):
    awg.block_ip("10.8.0.9")
    coreclient.use(_Meddler(core_inproc, times=1))
    awg.unblock_ip("10.8.0.9")
    assert _image() == (3, ("10.8.9.1",)), _image()


def test_three_stale_in_a_row_is_awg_error_and_our_address_is_not_written(core_inproc):
    """Список сдвигают на каждом шаге: после трёх попыток — `AwgError`, а не
    бесконечный цикл и не `RemoteError` наружу."""
    meddler = _Meddler(core_inproc, times=10)
    coreclient.use(meddler)
    with pytest.raises(awg.AwgError) as ei:
        awg.block_ip("10.8.0.9")
    assert "10.8.0.9" in str(ei.value), ei.value
    assert meddler.n == 3, f"попыток не три: {meddler.n}"
    assert "10.8.0.9" not in _image()[1]


def test_two_stale_then_success_passes(core_inproc):
    coreclient.use(_Meddler(core_inproc, times=2))
    awg.block_ip("10.8.0.9")
    assert "10.8.0.9" in _image()[1], _image()


def test_thirty_threads_lose_no_address(core_inproc):
    """Тридцать потоков блокируют каждый свой адрес, десять из них сразу
    снимают: в списке и в ядре ровно оставшиеся двадцать."""
    gate = threading.Barrier(30, timeout=10)
    errors = []

    def one(i):
        try:
            gate.wait()
            awg.block_ip(f"10.8.3.{i + 1}")
            if i % 3 == 0:
                awg.unblock_ip(f"10.8.3.{i + 1}")
        except Exception as e:  # noqa: BLE001 — любой отказ потока — провал теста
            errors.append(e)

    ts = [threading.Thread(target=one, args=(i,), daemon=True) for i in range(30)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(20)
    assert not any(t.is_alive() for t in ts), "потоки повисли"
    assert errors == [], errors
    want = {f"10.8.3.{i + 1}" for i in range(30) if i % 3 != 0}
    assert set(_image()[1]) == want, f"потеряно: {want - set(_image()[1])}, лишнее: {set(_image()[1]) - want}"
    assert set(core_inproc.kernel.set) == want
    assert _image()[0] == 40, f"поколений не столько, сколько изменений: {_image()[0]}"


# ── отказы ───────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("bad", ["999.1.1.1", "10.8.0", "abc", "10.8.0.9/32", "1.2.3.4; flush ruleset", ""])
@pytest.mark.parametrize("fn", ["block_ip", "unblock_ip", "is_blocked"])
def test_bad_address_is_refused_before_core(core_inproc, fn, bad):
    with pytest.raises(awg.AwgError):
        getattr(awg, fn)(bad)
    assert core_inproc.calls == [], f"{fn}({bad!r}) дошло до core: {core_inproc.calls}"


@pytest.mark.parametrize("name, data, words", [
    ("unavailable", {"why": "absent"}, ("unavailable", "absent")),
    ("unavailable", {"why": "connect", "os": "No such file"}, ("unavailable", "connect")),
    ("timeout", {"op": "fw.drop_get"}, ("timeout",)),
    ("failed", {"cmd": "nft", "code": 1, "tail": "syntax"}, ("failed",)),
    ("busy", {"why": "pool"}, ("служба хоста занята", "pool")),
])
@pytest.mark.parametrize("fn, args", [("block_ip", ("10.8.0.9",)), ("unblock_ip", ("10.8.0.9",)),
                                      ("blocked_ip_counts", ()), ("blocked_ips", ()), ("is_blocked", ("10.8.0.9",))])
def test_any_core_refusal_is_awg_error_naming_it(fn, args, name, data, words):
    """Сверка блокировок и истечение ловят `AwgError`: отказ core любого вида
    приходит им так, с именем отказа в тексте — по журналу видно, что случилось."""
    coreclient.use(_Refusing(name, data))
    with pytest.raises(awg.AwgError) as ei:
        getattr(awg, fn)(*args)
    for w in words:
        assert w in str(ei.value), f"в тексте отказа нет {w!r}: {ei.value}"


def test_nft_failure_in_core_is_awg_error_and_the_list_is_unchanged(core_inproc):
    awg.block_ip("10.8.0.3")
    core_inproc.host.on(NFT_LOAD, Done(1, "", "Error: Could not process rule"))
    with pytest.raises(awg.AwgError) as ei:
        awg.block_ip("10.8.0.9")
    assert "failed" in str(ei.value), ei.value
    assert _image() == (1, ("10.8.0.3",)), "не вставший список записан принятым"


def test_stale_from_a_non_put_is_not_retried_forever(core_inproc):
    """`stale` повторяется только у записи; у чтения это обычный отказ."""
    coreclient.use(_Refusing("stale", {"gen": 3}))
    with pytest.raises(awg.AwgError):
        awg.block_ip("10.8.0.9")


def test_fresh_local_core_fixture_per_test(core_inproc):
    """Сторож фикстуры: каждому тесту — свой core, без списка соседа."""
    assert _image() == (0, ())
    assert isinstance(core_inproc, LocalCore) and isinstance(core_inproc.kernel, Kernel)
