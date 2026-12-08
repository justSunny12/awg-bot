"""Правило полос: службе хоста модуль называет только свои интерфейсы — основной и окно переезда. Конфиг каталога
AWG, который виден в `heads` (туннель администратора с пиром), в операции не попадает: ни сверкой, ни кругом
слежения, ни чтением параметров.

Цена ошибки: операция над именем делает его интерфейсом сервера у службы хоста — чужой туннель принимается в
модель и пересобирается, его хуки и широкие пиры пропадают.
"""
from __future__ import annotations

from awgbot.core.iface.model import Defined
from awgbot.core.job.model import Job, Started
from awgbot.core.model import Ran

from . import _make
from ._make import MAIN, MOVING, Box, Dev

FOREIGN = "awg5"
JOB = "0123456789abcdef"


def _named(ports) -> list[tuple[str, dict]]:
    return [(op, args) for op, args in ports.scene.journal if FOREIGN in map(str, args.values())]


def test_a_foreign_config_from_heads_is_never_named_to_the_host_service(tmp_path):
    a = Dev(1, "10.8.1.2")
    foreign = Box(name=FOREIGN, addrs=("10.20.0.1/24",), port=51900, file={_make.key(0x70): ("0.0.0.0/0",)},
                  kernel={_make.key(0x70)})
    st, ports = _make.peers_stand(tmp_path, _make.placed(_make.main_box(), a), _make.moving_box(), foreign,
                                  devices=[a])
    host = ports.scene.host
    host.answer("iface.define", Started(job=JOB))
    host.answer("job.wait", Job(id=JOB, kind="ifdefine", ran=Ran(end="ok", how="created")))
    host.answer("iface.define_result", Defined(created=True, port=51821))
    st.api.iface_define(MOVING, "10.8.2", 51821)
    assert FOREIGN in [h.name for h in st.api.heads()], "чужого конфига нет в фактах каталога"

    st.api.sweep()
    _make.watch(st, ports, ("DUMMY-r1", True, False), ("DUMMY-r2", True, True))
    for name in st.api.iface_names():
        st.api.params(name)

    assert [str(n) for n in st.api.iface_names()] == [MAIN, MOVING]
    assert _named(ports) == [], "имя чужого конфига названо службе хоста"
    assert ports.scene.calls("iface.conf_peers") or ports.scene.calls("iface.allowed"), "сверки не было"
