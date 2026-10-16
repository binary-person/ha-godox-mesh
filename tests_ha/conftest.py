"""Fixtures for the Home Assistant integration tests."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

# The integration is imported as a top-level ``custom_components`` package, the
# same way Home Assistant loads it from a config directory.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from custom_components.godox_mesh._lib import MeshState  # noqa: E402
from custom_components.godox_mesh.const import (  # noqa: E402
    CONF_MESH,
    CONF_MODEL,
    CONF_NODE_ADDRESS,
    CONF_NODES,
    DOMAIN,
)

ADDRESS = "AA:BB:CC:DD:EE:FF"

# Synthetic keys. Never put real mesh state in the repository: these are
# live crypto material for a physical light, which is why .gitignore
# excludes mesh_state.json.
MESH_STATE = {
    "network_key": "00112233445566778899aabbccddeeff",
    "app_key": "0f0e0d0c0b0a09080706050403020100",
    "device_key": "deadbeefdeadbeefdeadbeefdeadbeef",
    "device_address": ADDRESS,
    "provisioner_address": 1,
    "node_address": 2,
    "sequence_number": 300000,
    "iv_index": 0,
}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Load integrations from custom_components/ in every test."""
    return enable_custom_integrations


@pytest.fixture(autouse=True)
def mock_bluetooth_history():
    """Stub the DBus advertisement history the adapter fixture leaves live.

    pytest-homeassistant-custom-component patches the Linux adapter's refresh
    and adapters, but the bluetooth component also reads history at setup,
    which reaches for a real DBus connection.
    """
    with patch("bluetooth_adapters.systems.linux.LinuxAdapters.history", {}):
        yield


@pytest.fixture(autouse=True)
def auto_enable_bluetooth(mock_bluetooth_history, enable_bluetooth):
    """Set up the bluetooth component with a mocked adapter.

    The integration declares bluetooth_adapters as a dependency, so without
    this every setup would fail trying to reach a real DBus/BlueZ stack.
    """
    return enable_bluetooth


@pytest.fixture
def mock_config_entry() -> MockConfigEntry:
    """Return a config entry for a single-node mesh network."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Key Light",
        unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, CONF_MESH: dict(MESH_STATE)},
        options={
            CONF_NODES: [
                {CONF_NODE_ADDRESS: 2, CONF_NAME: "Key Light", CONF_MODEL: "SL200III Bi"}
            ]
        },
    )


class FakeBleakClient:
    """Stand-in for the BLE transport, recording what the library writes."""

    def __init__(self, *args, **_kwargs) -> None:
        # (hass, address, name) as built by the mesh link's client factory.
        self.target = args[1] if len(args) > 1 else None
        self.is_connected = False
        self.mtu_size = 247
        self.writes: list[tuple[str, bytes]] = []
        self._notify = None

    async def connect(self, **_kwargs) -> None:
        self.is_connected = True

    async def disconnect(self) -> None:
        self.is_connected = False

    async def write_gatt_char(self, characteristic, data, response=False) -> None:
        self.writes.append((characteristic, bytes(data)))

    async def start_notify(self, _characteristic, callback) -> None:
        self._notify = callback

    async def stop_notify(self, _characteristic) -> None:
        self._notify = None


@pytest.fixture(autouse=True)
def _instant_discovery_model_wait():
    """Resolve the config flow's model-id wait instantly.

    On a Bluetooth discovery the flow waits for an advert carrying the model id
    (``async_process_advertisements``), which would otherwise block on the real
    Bluetooth manager that the tests do not set up. Default to "none arrived" so
    discovery falls back to the advertised name at once; the tests that exercise
    the wait re-patch these two names for their own scope.
    """
    with (
        patch(
            "custom_components.godox_mesh.config_flow.async_process_advertisements",
            AsyncMock(side_effect=TimeoutError),
        ),
        patch(
            "custom_components.godox_mesh.config_flow.async_last_service_info",
            return_value=None,
        ),
    ):
        yield


@pytest.fixture
def fake_ble(monkeypatch):
    """Replace the integration's BLE client with an in-memory fake."""
    clients: list[FakeBleakClient] = []

    def factory(_hass, _address, _name, **_kwargs):
        client = FakeBleakClient(_hass, _address, _name)
        clients.append(client)
        return client

    monkeypatch.setattr(
        "custom_components.godox_mesh.mesh.HomeAssistantBleakClient", factory
    )
    # The fake transport never emits a Secure Network Beacon, so without this
    # every connect would burn the full real-world wait.
    monkeypatch.setattr("custom_components.godox_mesh.mesh.BEACON_WAIT_TIMEOUT", 0.01)
    monkeypatch.setattr(
        "custom_components.godox_mesh.mesh.PROXY_CONFIG_ACK_TIMEOUT", 0.01
    )
    return clients


@pytest.fixture
async def setup_entry(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_ble
) -> ConfigEntry:
    """Set up the integration with a fake BLE transport."""
    mock_config_entry.add_to_hass(hass)
    with patch(
        "custom_components.godox_mesh.bluetooth.async_ble_device_from_address",
        return_value=object(),
    ):
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
    return mock_config_entry


@pytest.fixture(autouse=True)
def unanswered_version_reads(monkeypatch):
    """Every light reads its versions at setup, in the background.

    Against the fake transport nothing answers, so each read would wait out the
    full status timeout. Fail them at once instead; tests of the version display
    patch these methods themselves.
    """
    from homeassistant.exceptions import HomeAssistantError

    from custom_components.godox_mesh.mesh import GodoxMeshLink

    async def unanswered(*_args, **_kwargs):
        raise HomeAssistantError("no version reply in tests")

    monkeypatch.setattr(GodoxMeshLink, "async_request_version", unanswered)
    monkeypatch.setattr(GodoxMeshLink, "async_request_mcu_version", unanswered)


class ProbeAnswers:
    """Stand-in for the light end of a status probe.

    ``reply`` is what the light sends back to each probe: a status record, a
    callable of the record asked for, or ``None`` for silence. The reply goes
    through the link's real handler, so its drop rules are exercised too.
    """

    def __init__(self, reply=None) -> None:
        self.reply = reply
        self.records: list[int] = []

    def patch(self):
        import time

        from custom_components.godox_mesh.mesh import GodoxMeshLink

        answers = self

        async def probe(link, node_address, record=0x03):
            link._probed[node_address] = time.monotonic()
            answers.records.append(record)
            reply = answers.reply(record) if callable(answers.reply) else answers.reply
            if reply is not None:
                link._on_status(node_address, reply)

        return patch.object(GodoxMeshLink, "async_probe_status", probe)


def answer_probes(reply=None):
    """Patch the link's probe to answer with ``reply``; returns the context manager."""
    return ProbeAnswers(reply).patch()


NEW_DEVICE_KEY = "bb" * 16


@pytest.fixture
def capture_sessions():
    """Record what the provisioning and binding sessions were given."""
    seen: dict = {"provision": None, "bind": None, "order": []}

    async def fake_provision(self):
        seen["provision"] = {
            "address": self.address,
            "net_key": self.net_key.hex(),
            "unicast_address": self.unicast_address,
            "iv_index": self.iv_index,
            "provisioner_address": self.provisioner_address,
        }
        seen["order"].append("provision")
        return MeshState(
            network_key=self.net_key.hex(),
            app_key="00" * 16,
            device_key=NEW_DEVICE_KEY,
            provisioner_address=self.provisioner_address,
            node_address=self.unicast_address,
            sequence_number=1,
            iv_index=self.iv_index,
        )

    async def fake_bind(self):
        seen["bind"] = {
            "address": self.address,
            "app_key": self._state.app_key,
            "device_key": self._state.device_key,
            "node_address": self._state.node_address,
            "sequence_number": self._state.sequence_number,
        }
        seen["order"].append("bind")
        return self._state.next_sequence(2)

    with (
        patch(
            "custom_components.godox_mesh.mesh.ProvisioningSession.run",
            fake_provision,
        ),
        patch("custom_components.godox_mesh.mesh.ConfigSession.run", fake_bind),
    ):
        yield seen


async def through_progress(hass, result):
    """Step a flow past its progress screens to the next screen that waits for the user."""
    from homeassistant.data_entry_flow import FlowResultType

    manager = (
        hass.config_entries.options
        if result.get("handler") not in (None, "godox_mesh")
        else hass.config_entries.flow
    )
    while result["type"] in (FlowResultType.SHOW_PROGRESS, FlowResultType.SHOW_PROGRESS_DONE):
        await hass.async_block_till_done()
        result = await manager.async_configure(result["flow_id"])
    return result
