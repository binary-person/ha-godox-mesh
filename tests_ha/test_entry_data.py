"""What a config entry stores, and what keeps it consistent.

Settings are per light. Entries from before that (v0.1.x) kept them entry-wide,
and the oldest had no node list at all; a migration moves both into the node
list once, so nothing later has to fall back to them. Addresses handed out to
new lights avoid every address the mesh may still use.
"""

from __future__ import annotations

import logging
from unittest.mock import patch

import pytest
from custom_components.godox_mesh import async_remove_config_entry_device
from custom_components.godox_mesh.config_flow import _occupied_addresses
from custom_components.godox_mesh.const import (
    CONF_MESH,
    CONF_NODE_ADDRESS,
    CONF_NODES,
    CONF_POLL_INTERVAL,
    CONF_POWER_COMMANDS,
    CONF_RADIO_ID,
    CONF_READBACK,
    CONF_RETIRED_ADDRESSES,
    DOMAIN,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr

from pytest_homeassistant_custom_component.common import MockConfigEntry

from tests_ha.conftest import ADDRESS, MESH_STATE

BLE_PATH = "custom_components.godox_mesh.bluetooth.async_ble_device_from_address"


def _entry(options: dict, **kwargs) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="Key Light",
        unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, CONF_MESH: dict(MESH_STATE)},
        options=options,
        **kwargs,
    )


@pytest.fixture(autouse=True)
def _in_range():
    """Every light is in range, through the reloads an options step triggers."""
    with patch(BLE_PATH, return_value=object()):
        yield


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


# --- migration -----------------------------------------------------------


@pytest.mark.usefixtures("fake_ble")
async def test_an_entry_without_a_node_list_gets_one(hass: HomeAssistant) -> None:
    """The oldest entries: the light is the mesh state's node, settings entry-wide."""
    entry = _entry({CONF_READBACK: True, CONF_POLL_INTERVAL: 30})
    await _setup(hass, entry)

    assert entry.minor_version == 2
    assert entry.options == {
        CONF_NODES: [
            {
                CONF_NODE_ADDRESS: MESH_STATE["node_address"],
                CONF_NAME: "Key Light",
                CONF_READBACK: True,
                CONF_POLL_INTERVAL: 30,
            }
        ]
    }
    (node,) = entry.runtime_data.nodes
    assert (node.readback, node.poll_interval) == (True, 30)


@pytest.mark.usefixtures("fake_ble")
async def test_entry_wide_settings_move_into_each_light(hass: HomeAssistant) -> None:
    """A light's own value wins; one it lacks is taken from the entry-wide one."""
    entry = _entry(
        {
            CONF_READBACK: True,
            CONF_POWER_COMMANDS: True,
            CONF_NODES: [
                {CONF_NODE_ADDRESS: 2, CONF_NAME: "A", CONF_RADIO_ID: "003F"},
                {CONF_NODE_ADDRESS: 4, CONF_NAME: "B", CONF_RADIO_ID: "003F",
                 CONF_READBACK: False},
            ],
        }
    )
    await _setup(hass, entry)

    assert set(entry.options) == {CONF_NODES}
    a, b = entry.options[CONF_NODES]
    assert (a[CONF_READBACK], a[CONF_POWER_COMMANDS]) == (True, True)
    assert (b[CONF_READBACK], b[CONF_POWER_COMMANDS]) == (False, True)


@pytest.mark.usefixtures("fake_ble")
async def test_removing_one_light_keeps_the_others_settings(hass: HomeAssistant) -> None:
    """Saving an options step once dropped the entry-wide settings of every light."""
    entry = _entry(
        {
            CONF_READBACK: True,
            CONF_POLL_INTERVAL: 30,
            CONF_NODES: [
                {CONF_NODE_ADDRESS: 2, CONF_NAME: "A", CONF_RADIO_ID: "003F"},
                {CONF_NODE_ADDRESS: 4, CONF_NAME: "B", CONF_RADIO_ID: "003F"},
            ],
        }
    )
    await _setup(hass, entry)
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    flow = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"next_step_id": "remove_node"}
    )
    await hass.config_entries.options.async_configure(flow["flow_id"], {CONF_NODES: ["4"]})
    await hass.async_block_till_done()

    (node,) = entry.runtime_data.nodes
    assert (node.readback, node.poll_interval) == (True, 30)


# --- removing lights -----------------------------------------------------


@pytest.mark.usefixtures("fake_ble")
async def test_the_last_light_cannot_be_deleted_from_its_device_page(
    hass: HomeAssistant,
) -> None:
    """As in the options flow: deleting it would bring back a model-less light."""
    entry = _entry({CONF_NODES: [{CONF_NODE_ADDRESS: 2, CONF_NAME: "A", CONF_RADIO_ID: "003F"}]})
    await _setup(hass, entry)
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)

    assert not await async_remove_config_entry_device(hass, entry, device)
    assert len(entry.options[CONF_NODES]) == 1


@pytest.mark.usefixtures("fake_ble")
async def test_removing_a_light_uses_no_deprecated_registry_call(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """HA 2026.9 deprecates removing a config entry from a device by update."""
    entry = _entry(
        {
            CONF_NODES: [
                {CONF_NODE_ADDRESS: 2, CONF_NAME: "A", CONF_RADIO_ID: "003F"},
                {CONF_NODE_ADDRESS: 4, CONF_NAME: "B", CONF_RADIO_ID: "003F"},
            ]
        }
    )
    await _setup(hass, entry)
    caplog.set_level(logging.WARNING)
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    flow = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"next_step_id": "remove_node"}
    )
    await hass.config_entries.options.async_configure(flow["flow_id"], {CONF_NODES: ["4"]})
    await hass.async_block_till_done()

    assert not [r for r in caplog.records if "Detected that custom integration" in r.getMessage()]
    assert len(dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)) == 1


@pytest.mark.usefixtures("fake_ble")
async def test_a_removed_lights_addresses_are_not_handed_out_again(
    hass: HomeAssistant,
) -> None:
    """Removing a light from Home Assistant does not take it off the mesh."""
    entry = _entry(
        {
            CONF_NODES: [
                {CONF_NODE_ADDRESS: 2, CONF_NAME: "A", CONF_RADIO_ID: "003F"},
                {CONF_NODE_ADDRESS: 4, CONF_NAME: "B", CONF_RADIO_ID: "003F"},
            ]
        }
    )
    await _setup(hass, entry)
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    flow = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"next_step_id": "remove_node"}
    )
    await hass.config_entries.options.async_configure(flow["flow_id"], {CONF_NODES: ["4"]})
    await hass.async_block_till_done()

    assert entry.options[CONF_RETIRED_ADDRESSES] == [4, 5]
    assert {4, 5} <= _occupied_addresses(entry)


def test_the_provisioner_address_is_never_handed_out() -> None:
    entry = _entry({CONF_NODES: [{CONF_NODE_ADDRESS: 2, CONF_NAME: "A"}]})
    entry.data[CONF_MESH]["provisioner_address"] = 7
    assert 7 in _occupied_addresses(entry)


# --- options flow while the entry is not loaded --------------------------


@pytest.mark.usefixtures("fake_ble")
async def test_a_light_can_be_configured_while_the_mesh_is_out_of_range(
    hass: HomeAssistant,
) -> None:
    """Lights off at the wall leave the entry retrying; settings must still open."""
    entry = _entry({CONF_NODES: [{CONF_NODE_ADDRESS: 2, CONF_NAME: "A", CONF_RADIO_ID: "003F"}]})
    entry.add_to_hass(hass)
    with patch(BLE_PATH, return_value=None):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY

    flow = await hass.config_entries.options.async_init(entry.entry_id)
    flow = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"next_step_id": "change_model"}
    )
    assert flow["type"] is FlowResultType.FORM
    assert flow["step_id"] == "set_model"
    flow = await hass.config_entries.options.async_configure(
        flow["flow_id"], {CONF_RADIO_ID: "003F"}
    )
    assert flow["type"] is FlowResultType.FORM
    assert flow["step_id"] == "node_settings"


@pytest.mark.usefixtures("fake_ble")
@pytest.mark.parametrize("step", ["provision_node", "reprovision_node"])
async def test_provisioning_needs_the_mesh_connected(hass: HomeAssistant, step: str) -> None:
    """Provisioning goes through the mesh link, which a retrying entry lacks."""
    entry = _entry({CONF_NODES: [{CONF_NODE_ADDRESS: 2, CONF_NAME: "A", CONF_RADIO_ID: "003F"}]})
    entry.add_to_hass(hass)
    with patch(BLE_PATH, return_value=None):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    flow = await hass.config_entries.options.async_init(entry.entry_id)
    flow = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"next_step_id": step}
    )
    assert flow["type"] is FlowResultType.ABORT
    assert flow["reason"] == "not_loaded"


# --- entity naming -------------------------------------------------------


@pytest.mark.usefixtures("fake_ble")
async def test_every_control_is_named_after_its_light(hass: HomeAssistant) -> None:
    """Platforms set up concurrently; each must name the device, not just the light."""
    from homeassistant.helpers import entity_registry as er

    entry = _entry(
        {
            CONF_NODES: [
                {CONF_NODE_ADDRESS: 2, CONF_NAME: "Alpha", CONF_RADIO_ID: "00C2"},
                {CONF_NODE_ADDRESS: 4, CONF_NAME: "Beta", CONF_RADIO_ID: "00C2"},
            ]
        }
    )
    import custom_components.godox_mesh as integration

    # The light platform last: the controls register before it names the device.
    with patch.object(integration, "PLATFORMS", list(reversed(integration.PLATFORMS))):
        await _setup(hass, entry)

    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    for entity in entities:
        light = "alpha" if entity.unique_id.split("_")[1].startswith("0002") else "beta"
        assert entity.entity_id.split(".", 1)[1].startswith(light), entity.entity_id


@pytest.mark.usefixtures("fake_ble")
async def test_a_control_a_setting_removes_leaves_no_entity_behind(
    hass: HomeAssistant,
) -> None:
    """Turning x/y off drops its sliders from the registry, not just from view."""
    from homeassistant.helpers import entity_registry as er

    from custom_components.godox_mesh.const import CONF_USE_XY

    node = {CONF_NODE_ADDRESS: 2, CONF_NAME: "A", CONF_RADIO_ID: "00C2", CONF_USE_XY: True}
    entry = _entry({CONF_NODES: [node]})
    await _setup(hass, entry)
    registry = er.async_get(hass)
    assert registry.async_get("number.a_colour_x") is not None

    hass.config_entries.async_update_entry(
        entry, options={CONF_NODES: [{**node, CONF_USE_XY: False}]}
    )
    await hass.async_block_till_done()

    assert registry.async_get("number.a_colour_x") is None
    assert registry.async_get("light.a") is not None
