"""Модуль блокировок: договор — `api`, `model`; маски причин в базе — `masks`.

Имена масок отдаются и от пакета: прежние места берут их отсюда, пока не
перешли на договор.
"""
from awgbot.agent.blocks.masks import (CLIENT_MANUAL, DEVICE_MANUAL, DEVICE_TRAFFIC_ANY, ClientBlock, DeviceBlock, add,
                                       blocked_marker_device, clear, client_reasons_ru, device_reasons_ru, has,
                                       visible_to_user_client, visible_to_user_device)

__all__ = ["DeviceBlock", "ClientBlock", "DEVICE_MANUAL", "CLIENT_MANUAL", "DEVICE_TRAFFIC_ANY", "has", "add", "clear",
           "visible_to_user_device", "visible_to_user_client", "device_reasons_ru", "client_reasons_ru",
           "blocked_marker_device"]
