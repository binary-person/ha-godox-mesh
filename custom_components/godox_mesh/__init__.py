"""The Godox Bluetooth Mesh integration."""

from __future__ import annotations

import logging

from homeassistant.components import bluetooth
from homeassistant.const import CONF_ADDRESS, EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import Event, HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .const import CONF_MAC, CONF_MESH, CONF_NODE_ADDRESS, CONF_NODES, DOMAIN
from .gateway import async_find_network_gateways
from .mesh import GodoxMeshLink
from .mesh_state_input import mesh_state_from_dict
from .entry_options import migrated_options, nodes_from_entry, options_without
from .models import GodoxConfigEntry, GodoxNode, GodoxRuntimeData
from .store import GodoxSequenceStore

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.LIGHT,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]


async def async_migrate_entry(hass: HomeAssistant, entry: GodoxConfigEntry) -> bool:
    """Move settings from the entry into each light (minor version 2)."""
    if entry.version > 1:
        return False
    if entry.minor_version < 2:
        hass.config_entries.async_update_entry(
            entry, options=migrated_options(entry), minor_version=2
        )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: GodoxConfigEntry) -> bool:
    """Set up Godox Bluetooth Mesh from a config entry."""
    address: str = entry.data[CONF_ADDRESS]
    state = mesh_state_from_dict(entry.data[CONF_MESH])

    # Addresses of every node we know is on this mesh: the configured light,
    # plus any node we captured an address for when provisioning it. Gateway
    # failover connects through whichever of these is reachable.
    known_macs = list(
        dict.fromkeys(
            [address]
            + [
                node[CONF_MAC]
                for node in (entry.options.get(CONF_NODES) or [])
                if node.get(CONF_MAC)
            ]
        )
    )

    # Reachable when *any* node of this mesh is in range -- a known address, or
    # anything advertising this network's Network ID. The mesh is entered
    # through whichever node answers, so the configured light being off must not
    # block setup while another node can gateway in.
    reachable = any(
        bluetooth.async_ble_device_from_address(hass, mac, connectable=True) is not None
        for mac in known_macs
    ) or bool(async_find_network_gateways(hass, state.network_key))
    if not reachable:
        raise ConfigEntryNotReady(
            "No light on this Godox mesh is currently reachable. Every node may "
            "be powered off or out of range of every Bluetooth adapter and proxy."
        )

    store = GodoxSequenceStore(hass, entry.entry_id)
    sequence_number = await store.async_load(state.sequence_number)

    link = GodoxMeshLink(
        hass,
        address=address,
        name=entry.title,
        state=state,
        store=store,
        sequence_number=sequence_number,
        known_macs=tuple(known_macs),
    )

    nodes = nodes_from_entry(entry)
    # A one-line inventory of what this entry drives -- the first thing worth
    # seeing in a bug report, since the light entities never confirm state back.
    _LOGGER.debug(
        "setting up %s at %s with %d node(s): %s",
        entry.title,
        address,
        len(nodes),
        ", ".join(
            f"0x{node.address:04x} {node.name} (model {node.radio_id or '?'})"
            for node in nodes
        ),
    )
    entry.runtime_data = GodoxRuntimeData(link=link, store=store, nodes=nodes)
    _async_prune_devices(hass, entry, nodes)

    async def _async_stop(_event: Event) -> None:
        """Close the proxy connection cleanly on Home Assistant shutdown."""
        await link.async_shutdown()

    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    entry.async_on_unload(
        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _async_stop)
    )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    _async_prune_entities(hass, entry)
    return True


def _async_prune_entities(hass: HomeAssistant, entry: GodoxConfigEntry) -> None:
    """Drop registry entries for entities this setup no longer creates.

    A model change, or turning off x/y or battery reading, removes a control;
    without this its entity stays behind as "no longer provided".
    """
    registry = er.async_get(hass)
    provided = entry.runtime_data.provided
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if entity.unique_id not in provided:
            _LOGGER.debug("removing entity no longer provided: %s", entity.entity_id)
            registry.async_remove(entity.entity_id)


async def async_unload_entry(hass: HomeAssistant, entry: GodoxConfigEntry) -> bool:
    """Unload a config entry."""
    if unload_ok := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.link.async_shutdown()
    return unload_ok


async def async_remove_entry(hass: HomeAssistant, entry: GodoxConfigEntry) -> None:
    """Clean up storage and allow every light on it to be discovered again."""
    await GodoxSequenceStore(hass, entry.entry_id).async_remove()
    # A provisioned light keeps advertising the proxy service, but HA holds each
    # address in its discovery match history, so a removed light would not be
    # offered again until a restart. Clear the primary and every provisioned
    # node so all of them can be rediscovered at once.
    addresses = {entry.data[CONF_ADDRESS]}
    addresses |= {
        node[CONF_MAC]
        for node in entry.options.get(CONF_NODES, [])
        if node.get(CONF_MAC)
    }
    for address in addresses:
        bluetooth.async_rediscover_address(hass, address)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: GodoxConfigEntry, device: dr.DeviceEntry
) -> bool:
    """Allow a light to be deleted from its device page.

    Deleting the device is only half the job: the node would come back on the
    next reload unless it is dropped from the options too.
    """
    removed = {
        int(identifier.rsplit("_", 1)[1], 16)
        for domain, identifier in device.identifiers
        if domain == DOMAIN and "_" in identifier
    }
    nodes = entry.options.get(CONF_NODES, [])
    removed_nodes = [node for node in nodes if node[CONF_NODE_ADDRESS] in removed]
    remaining = [node for node in nodes if node[CONF_NODE_ADDRESS] not in removed]
    if not remaining:
        # As in the options flow: an entry with no lights is a connection to
        # nothing, and deleting the integration is how the last one goes.
        return False
    if removed_nodes:
        hass.config_entries.async_update_entry(
            entry, options=options_without(entry, removed_nodes, remaining)
        )
    # Deleting a light leaves its address in HA's discovery match history, so it
    # would not be offered again until a restart even though it keeps
    # advertising. Clear each removed light so it can be rediscovered right away.
    addresses = {node[CONF_MAC] for node in removed_nodes if node.get(CONF_MAC)}
    for address in addresses:
        bluetooth.async_rediscover_address(hass, address)
    return True


def _async_prune_devices(
    hass: HomeAssistant, entry: GodoxConfigEntry, nodes: list[GodoxNode]
) -> None:
    """Drop devices for nodes that are no longer configured.

    Without this, removing a light leaves an unavailable entity and an orphaned
    device behind, which look like a broken integration rather than a removal.
    """
    registry = dr.async_get(hass)
    current = {_node_device_id(entry, node.address) for node in nodes}
    for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
        if any(
            domain == DOMAIN and identifier in current
            for domain, identifier in device.identifiers
        ):
            continue
        _LOGGER.debug("removing device for unconfigured node: %s", device.name)
        registry.async_remove_device(device.id)


def _node_device_id(entry: GodoxConfigEntry, node_address: int) -> str:
    """Return the device registry identifier for one node."""
    return f"{entry.unique_id or entry.data[CONF_ADDRESS]}_{node_address:04x}"


async def _async_update_listener(hass: HomeAssistant, entry: GodoxConfigEntry) -> None:
    """Reload when the node list changes so entities match the options."""
    await hass.config_entries.async_reload(entry.entry_id)
