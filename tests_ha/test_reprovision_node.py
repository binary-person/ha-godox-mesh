"""Tests for re-provisioning a factory-reset light back into its own slot.

A light that was factory reset has lost its keys, so the entry can no longer
reach it. Re-provisioning puts it back at the *same* unicast address with the
network's existing keys, so its entities, device, name and settings survive;
only its device key -- which provisioning generates afresh -- is replaced.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from custom_components.godox_mesh.const import (
    CONF_DEVICE_KEY,
    CONF_MAC,
    CONF_MESH,
    CONF_MODEL,
    CONF_NODE_ADDRESS,
    CONF_NODES,
    CONF_NUM_ELEMENTS,
    CONF_RADIO_ID,
    DOMAIN,
)
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from pytest_homeassistant_custom_component.common import MockConfigEntry

from tests_ha.conftest import ADDRESS, MESH_STATE, NEW_DEVICE_KEY
from tests_ha.test_provision_node import BLE_PATH, DISCOVERY_PATH, _unprovisioned

FILL_LIGHT = "22:33:44:55:66:77"
OLD_DEVICE_KEY = "aa" * 16


@pytest.fixture
async def two_light_entry(hass: HomeAssistant, fake_ble) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Key Light",
        unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, CONF_MESH: dict(MESH_STATE)},
        options={
            CONF_NODES: [
                {CONF_NODE_ADDRESS: 2, CONF_NAME: "Key Light", CONF_MODEL: None},
                {
                    CONF_NODE_ADDRESS: 4,
                    CONF_NAME: "Fill Light",
                    CONF_MODEL: None,
                    CONF_RADIO_ID: "003A",
                    CONF_MAC: FILL_LIGHT,
                    CONF_DEVICE_KEY: OLD_DEVICE_KEY,
                    CONF_NUM_ELEMENTS: 2,
                    "poll_interval": 17,
                },
            ]
        },
    )
    entry.add_to_hass(hass)
    with patch(BLE_PATH, return_value=object()):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return entry


async def _open(hass: HomeAssistant, entry: MockConfigEntry):
    result = await hass.config_entries.options.async_init(entry.entry_id)
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "reprovision_node"}
    )


async def _reprovision(
    hass: HomeAssistant, entry: MockConfigEntry, node: int, device: str
):
    result = await _open(hass, entry)
    assert result["step_id"] == "reprovision_node"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_NODES: str(node)}
    )
    assert result["step_id"] == "reprovision_device"
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_ADDRESS: device}
    )


async def test_menu_offers_reprovisioning(
    hass: HomeAssistant, two_light_entry
) -> None:
    result = await hass.config_entries.options.async_init(two_light_entry.entry_id)
    assert "reprovision_node" in result["menu_options"]


async def test_reprovisioning_keeps_the_slot_and_replaces_the_device_key(
    hass: HomeAssistant, two_light_entry, capture_sessions
) -> None:
    with (
        patch(DISCOVERY_PATH, return_value=[_unprovisioned(FILL_LIGHT)]),
        patch(BLE_PATH, return_value=object()),
    ):
        result = await _reprovision(hass, two_light_entry, 4, FILL_LIGHT)
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert capture_sessions["provision"]["unicast_address"] == 4
    assert capture_sessions["provision"]["net_key"] == MESH_STATE["network_key"]
    nodes = two_light_entry.options[CONF_NODES]
    assert len(nodes) == 2
    fill = next(n for n in nodes if n[CONF_NODE_ADDRESS] == 4)
    assert fill[CONF_DEVICE_KEY] == NEW_DEVICE_KEY
    # Everything that identifies and configures the light is kept.
    assert fill[CONF_NAME] == "Fill Light"
    assert fill[CONF_RADIO_ID] == "003A"
    assert fill["poll_interval"] == 17
    assert fill[CONF_MAC] == FILL_LIGHT


async def test_the_light_own_mac_is_suggested(
    hass: HomeAssistant, two_light_entry
) -> None:
    other = "33:44:55:66:77:88"
    with patch(
        DISCOVERY_PATH,
        return_value=[_unprovisioned(other), _unprovisioned(FILL_LIGHT)],
    ):
        result = await _open(hass, two_light_entry)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {CONF_NODES: "4"}
        )
    field = next(k for k in result["data_schema"].schema if k == CONF_ADDRESS)
    assert field.default() == FILL_LIGHT


async def test_reprovisioning_the_primary_updates_the_entry_device_key(
    hass: HomeAssistant, two_light_entry, capture_sessions
) -> None:
    with (
        patch(DISCOVERY_PATH, return_value=[_unprovisioned(ADDRESS)]),
        patch(BLE_PATH, return_value=object()),
    ):
        result = await _reprovision(hass, two_light_entry, 2, ADDRESS)
        await hass.async_block_till_done()

    # Data and options change in one update, so the flow ends without its own.
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reprovisioned"
    assert capture_sessions["provision"]["unicast_address"] == 2
    assert two_light_entry.data[CONF_MESH]["device_key"] == NEW_DEVICE_KEY
    assert two_light_entry.data[CONF_MESH]["node_address"] == 2
    assert [n[CONF_NODE_ADDRESS] for n in two_light_entry.options[CONF_NODES]] == [2, 4]


async def test_a_failed_reprovision_changes_nothing(
    hass: HomeAssistant, two_light_entry
) -> None:
    async def boom(*_args, **_kwargs):
        raise RuntimeError("no answer")

    with (
        patch(DISCOVERY_PATH, return_value=[_unprovisioned(FILL_LIGHT)]),
        patch(
            "custom_components.godox_mesh.mesh.GodoxMeshLink.async_provision_node",
            boom,
        ),
    ):
        result = await _reprovision(hass, two_light_entry, 4, FILL_LIGHT)

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "provision_failed"}
    fill = next(
        n for n in two_light_entry.options[CONF_NODES] if n[CONF_NODE_ADDRESS] == 4
    )
    assert fill[CONF_DEVICE_KEY] == OLD_DEVICE_KEY


async def test_nothing_in_pairing_mode_aborts(
    hass: HomeAssistant, two_light_entry
) -> None:
    with patch(DISCOVERY_PATH, return_value=[]):
        result = await _open(hass, two_light_entry)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {CONF_NODES: "4"}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_unprovisioned_devices"
