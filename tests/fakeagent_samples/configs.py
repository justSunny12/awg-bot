"""Образцы модуля configs: конфигурация устройства (ключи — заглушки)."""
from __future__ import annotations

from awgbot.agent.configs import model as m
from tests.fakeagent_samples import DEVICE

CONF = m.Config(device=DEVICE, conf="[Interface]\nPrivateKey = DUMMY\nAddress = 192.0.2.11/32\n", vpn="vpn://DUMMY")

SAMPLES = {
    "of_device": CONF,
    "of_gateway": CONF,
}
