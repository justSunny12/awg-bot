"""Долгая задача `gw.own.fill`: адреса новых доменов «в туннель» из канона сервера — службе хоста, задания по одному.

Цена ошибки: домен пришёл от другого шлюза, а его адреса в набор не идут — сайт открывается мимо туннеля, пока имя
не спросят заново; один отказ службы хоста останавливает задачу, и набор не пополняется до перезапуска агента.
"""
from __future__ import annotations

import queue
import threading
from typing import Any

import pytest

from awgbot.agent.kernel.host import HostRefused

from ._make import JOB_FILL, Scene, handler, own_set, own_stand, refusal

WAIT_S = 10.0                                    # предел ожидания факта от потока тела (не мера времени)


class Filling:
    """Шлюз с задачей в своём потоке; `asked` — о каких доменах спрошена служба хоста, `refuse` — её отказы по
    порядку."""

    def __init__(self, tmp_path: Any, scene: Scene, refuse: list[HostRefused]) -> None:
        self.asked: queue.Queue[tuple[str, ...]] = queue.Queue()
        self.refuse = refuse
        self.scene = scene
        st, _, self.part = own_stand(tmp_path, scene)
        scene.host.reset("lan.domain_fill").answer_with("lan.domain_fill", self._fill)
        self.ver = 0
        self.items: dict[str, str] = {}
        self.task = next(t for t in st.built.tasks if t.name == "gw.own.fill")
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.task.run, args=(self.stop,), daemon=True)
        self.thread.start()

    def _fill(self, domains: tuple[str, ...]) -> Any:
        self.asked.put(tuple(domains))
        if self.refuse:
            raise self.refuse.pop(0)
        return self.scene._start(JOB_FILL, "lanfill")

    def canon(self, *domains: str, kind: str = "vpn") -> None:
        """Канон сервера с новыми доменами сверх прежних."""
        self.ver += 1
        self.items.update({d: kind for d in domains})
        handler(self.part, "own_set")(own_set(self.items, ver=self.ver, upto=("", 0)))
        assert self.scene.said("own_ack")[-1]["ok"] is True

    def next(self) -> set[str]:
        return set(self.asked.get(timeout=WAIT_S))

    def halt(self) -> None:
        self.stop.set()
        self.task.wake()
        self.thread.join(WAIT_S)
        assert not self.thread.is_alive(), "задача не остановилась"


@pytest.fixture
def filling(tmp_path):
    made: list[Filling] = []

    def _make(*refuse: HostRefused, scene: Scene | None = None) -> Filling:
        made.append(Filling(tmp_path, scene or Scene(), list(refuse)))
        return made[-1]
    yield _make
    for f in made:
        f.halt()


def test_the_new_domains_of_each_canon_reach_the_host(filling):
    f = filling()
    f.canon("a.example.org", "b.example.org")
    f.canon("ru.example.org", kind="ru")
    f.canon("c.example.org")
    assert [f.next(), f.next()] == [{"a.example.org", "b.example.org"}, {"c.example.org"}]


def test_a_refusal_of_the_host_does_not_stop_the_task(filling):
    f = filling(refusal("lan.domain_fill", "unavailable", "connect"))
    f.canon("a.example.org")
    f.canon("b.example.org")
    assert [f.next(), f.next()] == [{"a.example.org"}, {"b.example.org"}], "после отказа набор больше не пополняется"


def test_a_failed_job_does_not_stop_the_task(filling):
    scene = Scene()
    scene.ends["lanfill"] = ("failed", "exit")
    f = filling(scene=scene)
    f.canon("a.example.org")
    f.canon("b.example.org")
    assert [f.next(), f.next()] == [{"a.example.org"}, {"b.example.org"}]
