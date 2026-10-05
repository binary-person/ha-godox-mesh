"""Polling while the mesh link is busy with something else.

Provisioning, or a slow connect, holds the link for tens of seconds. A probe
that is still waiting for it has not been sent, so it is not a miss, and the
timer does not queue more probes behind it.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from unittest.mock import patch

import pytest
from custom_components.godox_mesh._lib import GodoxController
from custom_components.godox_mesh._lib.protocol import parse_status_response
from custom_components.godox_mesh.const import (
    CONF_MESH,
    CONF_NODE_ADDRESS,
    CONF_NODES,
    CONF_POLL_INTERVAL,
    CONF_RADIO_ID,
    CONF_READBACK,
    DOMAIN,
)
from custom_components.godox_mesh.mesh import GodoxMeshLink
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from tests_ha.conftest import ADDRESS, MESH_STATE

BLE_PATH = "custom_components.godox_mesh.bluetooth.async_ble_device_from_address"
#: An SL200III Bi record A0 at 77 %, 5600 K.
REPLY = parse_status_response(bytes.fromhex("a04d3800ffff01f0"))


@pytest.mark.usefixtures("fake_ble")
async def test_a_busy_link_does_not_make_an_answering_light_unavailable(
    hass: HomeAssistant,
) -> None:
    links: list[GodoxMeshLink] = []
    probes: list[int] = []
    init = GodoxMeshLink.__init__

    def keep(self, *args, **kwargs):
        init(self, *args, **kwargs)
        links.append(self)

    async def answer(_self, *, dst: int, record: int = 3) -> None:
        probes.append(dst)
        hass.loop.call_soon(links[0]._on_heard, dst)
        hass.loop.call_soon(links[0]._on_status, dst, REPLY)

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Key",
        unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, CONF_MESH: dict(MESH_STATE)},
        options={
            CONF_NODES: [
                {CONF_NODE_ADDRESS: 2, CONF_NAME: "Key", CONF_RADIO_ID: "003F",
                 CONF_READBACK: True, CONF_POLL_INTERVAL: 10}
            ]
        },
    )
    entry.add_to_hass(hass)
    with (
        patch(BLE_PATH, return_value=object()),
        patch.object(GodoxMeshLink, "__init__", keep),
        patch.object(GodoxController, "send_status_probe", answer),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        link = entry.runtime_data.link

        await link._lock.acquire()
        for tick in range(1, 6):
            async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=11 * tick))
            # Not async_block_till_done: it would wait on the probe held by the lock.
            for _ in range(20):
                await asyncio.sleep(0)
        assert hass.states.get("light.key").state != "unavailable"
        assert len(link._lock._waiters or ()) <= 1

        link._lock.release()
        await hass.async_block_till_done()
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=70))
        await hass.async_block_till_done()

    assert entry.runtime_data.misses.get(2, 0) == 0
