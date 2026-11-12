"""Образцы модуля sshaccess: sshd слушает порт из своего файла, расхождения нет."""
from __future__ import annotations

from awgbot.agent.sshaccess import model as m
from tests.fakeagent import fill

SAMPLES = {
    "owner": fill(m.SshdOwner, where="/etc/ssh/sshd_config", port=2222),
    "port": fill(m.PortFact, conf=2222, listening=2222, ports=[2222], known=True),
    "port_busy": "",
    "port_change": 2222,
    "tick": [],
}
