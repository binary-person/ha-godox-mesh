"""Each light's device shows its Bluetooth and MCU versions.

Both are answered by the Bluetooth chip (VR-01, VR-02, on every Bluetooth
image), so the MCU need not answer, and they are read for every light, not only
models known to fill them in. The
MCU block is shown the way the vendor app shows it (the app's `AF 30` parse); a block the MCU
never filled is shown as not reported rather than as a made-up number.
"""

# derives-from: VR-01 @9eb521c451
# derives-from: VR-02 @5250beb4f3
# derives-from: docs/apk/commands.md#af-30-product-and-mcu-version @fa0aacba45

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from custom_components.godox_mesh._lib.protocol import parse_mcu_version_response
from custom_components.godox_mesh.const import (
    CONF_MESH,
    CONF_NODE_ADDRESS,
    CONF_NODES,
    CONF_RADIO_ID,
    DOMAIN,
    FAILED_POLLS_BEFORE_UNAVAILABLE,
)
from custom_components.godox_mesh.mesh import GodoxMeshLink
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr

from pytest_homeassistant_custom_component.common import MockConfigEntry

from tests_ha.conftest import ADDRESS, MESH_STATE

BLE_PATH = "custom_components.godox_mesh.bluetooth.async_ble_device_from_address"


async def _setup(hass: HomeAssistant, mcu_reply: str) -> dr.DeviceEntry:
    entry = MockConfigEntry(
        domain=DOMAIN, title="Key", unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, CONF_MESH: dict(MESH_STATE)},
        options={CONF_NODES: [{CONF_NODE_ADDRESS: 2, CONF_NAME: "Key", CONF_RADIO_ID: "003A"}]},
    )
    entry.add_to_hass(hass)
    with patch(BLE_PATH, return_value=object()), \
         patch.object(GodoxMeshLink, "async_request_version", AsyncMock(return_value=0x66)), \
         patch.object(GodoxMeshLink, "async_request_mcu_version",
                      AsyncMock(return_value=parse_mcu_version_response(bytes.fromhex(mcu_reply)))):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert len(devices) == 1
    return devices[0]


@pytest.mark.usefixtures("fake_ble")
async def test_versions_are_shown(hass: HomeAssistant) -> None:
    device = await _setup(hass, "af300105030000")
    assert device.sw_version == "Bluetooth 0x66, MCU 1.05 (MCU 3)"


@pytest.mark.usefixtures("fake_ble")
async def test_an_unset_mcu_block_is_shown_as_such(hass: HomeAssistant) -> None:
    """An SL60II Bi answers ff ff ff: shown, not hidden and not invented."""
    device = await _setup(hass, "af30ffffffffff93")
    assert device.sw_version == "Bluetooth 0x66, MCU not reported (ff ff ff)"


@pytest.mark.usefixtures("fake_ble")
async def test_an_echoed_request_is_shown_as_unset(hass: HomeAssistant) -> None:
    """An SL RF light's block copies the request (00 ff ff, VR-02): not a version."""
    device = await _setup(hass, "af3000ffffffff")
    assert device.sw_version == "Bluetooth 0x66, MCU not reported (00 ff ff)"


@pytest.mark.usefixtures("fake_ble")
async def test_an_unanswered_mcu_read_still_shows_the_bluetooth_version(
    hass: HomeAssistant,
) -> None:
    """One failed read does not drop the other one's answer."""
    entry = MockConfigEntry(
        domain=DOMAIN, title="Key", unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, CONF_MESH: dict(MESH_STATE)},
        options={CONF_NODES: [{CONF_NODE_ADDRESS: 2, CONF_NAME: "Key", CONF_RADIO_ID: "003A"}]},
    )
    entry.add_to_hass(hass)
    with patch(BLE_PATH, return_value=object()), \
         patch.object(GodoxMeshLink, "async_request_version", AsyncMock(return_value=0x66)), \
         patch.object(GodoxMeshLink, "async_request_mcu_version",
                      AsyncMock(side_effect=HomeAssistantError("no reply"))):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert device.sw_version == "Bluetooth 0x66, MCU not answered"


@pytest.mark.usefixtures("fake_ble")
async def test_versions_are_read_again_when_the_light_comes_back(
    hass: HomeAssistant,
) -> None:
    """A light unreachable at start-up gets its versions when it answers again."""
    entry = MockConfigEntry(
        domain=DOMAIN, title="Key", unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, CONF_MESH: dict(MESH_STATE)},
        options={CONF_NODES: [{CONF_NODE_ADDRESS: 2, CONF_NAME: "Key", CONF_RADIO_ID: "003A"}]},
    )
    entry.add_to_hass(hass)
    version = AsyncMock(side_effect=HomeAssistantError("no reply"))
    mcu = AsyncMock(side_effect=HomeAssistantError("no reply"))
    with patch(BLE_PATH, return_value=object()), \
         patch.object(GodoxMeshLink, "async_request_version", version), \
         patch.object(GodoxMeshLink, "async_request_mcu_version", mcu):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
        assert device.sw_version is None

        version.side_effect = None
        version.return_value = 0x66
        mcu.side_effect = None
        mcu.return_value = parse_mcu_version_response(bytes.fromhex("af300105030000"))
        data = entry.runtime_data
        for _ in range(FAILED_POLLS_BEFORE_UNAVAILABLE):
            data.note_poll(hass, f"{ADDRESS}_0002", 2, answered=False)
        data.note_poll(hass, f"{ADDRESS}_0002", 2, answered=True)
        await hass.async_block_till_done(wait_background_tasks=True)
    device = dr.async_get(hass).async_get(device.id)
    assert device.sw_version == "Bluetooth 0x66, MCU 1.05 (MCU 3)"
