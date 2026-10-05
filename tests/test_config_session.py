"""Tests for ConfigSession post-provisioning configuration."""
import pytest
from unittest.mock import AsyncMock, MagicMock, patch


def make_mock_state(
    device_key="00" * 16,
    node_address=0x0002,
    net_key="00" * 16,
    app_key="00" * 16,
    sequence_number=1,
    provisioner_address=0x0001,
    iv_index=0,
):
    from godox_mesh_bt.state import MeshState
    return MeshState(
        network_key=net_key,
        app_key=app_key,
        device_key=device_key,
        provisioner_address=provisioner_address,
        node_address=node_address,
        sequence_number=sequence_number,
        iv_index=iv_index,
    )


class TestConfigSessionBasic:
    def test_creates_with_address_and_state(self):
        from godox_mesh_bt.config_session import ConfigSession
        state = make_mock_state()
        cs = ConfigSession(address="AA:BB:CC:DD:EE:FF", state=state)
        assert cs.address == "AA:BB:CC:DD:EE:FF"


class TestConfigSessionRun:
    @pytest.mark.asyncio
    async def test_run_connects_and_disconnects(self):
        from godox_mesh_bt.config_session import ConfigSession
        state = make_mock_state()

        mock_client = MagicMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock()
        mock_client.start_notify = AsyncMock()
        mock_client.stop_notify = AsyncMock()
        mock_client.write_gatt_char = AsyncMock()
        mock_client.disconnect = AsyncMock()

        with patch("godox_mesh_bt.config_session.BleakClient", return_value=mock_client):
            cs = ConfigSession(address="AA:BB:CC:DD:EE:FF", state=state)
            await cs.run()

        mock_client.__aenter__.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_run_sends_two_config_messages(self):
        from godox_mesh_bt.config_session import ConfigSession
        state = make_mock_state()

        mock_client = MagicMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock()
        mock_client.start_notify = AsyncMock()
        mock_client.stop_notify = AsyncMock()
        mock_client.write_gatt_char = AsyncMock()
        mock_client.disconnect = AsyncMock()

        with patch("godox_mesh_bt.config_session.BleakClient", return_value=mock_client):
            cs = ConfigSession(address="AA:BB:CC:DD:EE:FF", state=state)
            await cs.run()

        # Should write at least twice: App Key Add + Model App Bind
        assert mock_client.write_gatt_char.await_count >= 2


def _client_answering(answers):
    """A mock proxy client that notifies each (after_n_writes, pdu) answer in turn."""
    mock_client = MagicMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)
    callbacks = []

    async def start_notify(_uuid, callback):
        callbacks.append(callback)

    written = []
    pending = list(answers)

    async def write(_uuid, data, response=False):
        written.append(bytes(data))
        # Answer once the given number of PDUs is out (a message's last segment).
        if pending and len(written) >= pending[0][0]:
            callbacks[0](None, bytearray(pending.pop(0)[1]))

    mock_client.start_notify = AsyncMock(side_effect=start_notify)
    mock_client.stop_notify = AsyncMock()
    mock_client.write_gatt_char = AsyncMock(side_effect=write)
    return mock_client, written


def _status_pdu(state, access: bytes, seq: int) -> bytes:
    from godox_mesh_bt.crypto import pack_proxy_device_key_pdu

    return pack_proxy_device_key_pdu(
        access,
        bytes.fromhex(state.network_key),
        bytes.fromhex(state.device_key),
        state.iv_index,
        seq,
        state.node_address,
        state.provisioner_address,
    )


class TestConfigSessionTransport:
    @pytest.mark.asyncio
    async def test_app_key_add_is_segmented_and_counts_a_sequence_number_per_segment(self):
        from godox_mesh_bt.config import build_config_app_key_add
        from godox_mesh_bt.config_session import ConfigSession
        from godox_mesh_bt.crypto import pack_proxy_device_key_pdus

        state = make_mock_state(device_key="aa" * 16, app_key="11" * 16, sequence_number=50)
        mock_client, written = _client_answering([])
        with patch("godox_mesh_bt.config_session.BleakClient", return_value=mock_client), \
             patch("godox_mesh_bt.config_session.STATUS_TIMEOUT", 0.01):
            final = await ConfigSession("AA:BB", state).run()

        app_key_add = build_config_app_key_add(0, 0, bytes.fromhex("11" * 16))
        assert len(app_key_add) == 20
        expected = pack_proxy_device_key_pdus(
            app_key_add, bytes(16), bytes.fromhex("aa" * 16), 0, 50, 1, 2
        )
        assert written[:2] == expected
        assert len(written) == 3  # two segments, then the 11-byte bind in one PDU
        assert final.sequence_number == 53

    @pytest.mark.asyncio
    async def test_the_session_keeps_the_element_count(self):
        import dataclasses

        from godox_mesh_bt.config_session import ConfigSession

        state = dataclasses.replace(make_mock_state(device_key="aa" * 16), num_elements=3)
        mock_client, _ = _client_answering([])
        with patch("godox_mesh_bt.config_session.BleakClient", return_value=mock_client), \
             patch("godox_mesh_bt.config_session.STATUS_TIMEOUT", 0.01):
            final = await ConfigSession("AA:BB", state).run()
        assert final.num_elements == 3

    @pytest.mark.asyncio
    async def test_a_rejected_app_key_add_raises(self):
        from godox_mesh_bt.config_session import ConfigFailed, ConfigSession

        state = make_mock_state(device_key="aa" * 16, sequence_number=50)
        # AppKey Status 0x8003: status 0x05 (Insufficient Resources), key indexes.
        rejected = _status_pdu(state, bytes.fromhex("8003") + bytes([0x05, 0, 0, 0]), 9)
        mock_client, _ = _client_answering([(2, rejected)])
        with patch("godox_mesh_bt.config_session.BleakClient", return_value=mock_client), \
             patch("godox_mesh_bt.config_session.STATUS_TIMEOUT", 0.5), \
             pytest.raises(ConfigFailed, match="0x05"):
            await ConfigSession("AA:BB", state).run()

    @pytest.mark.asyncio
    async def test_accepted_statuses_let_the_session_finish(self):
        from godox_mesh_bt.config_session import ConfigSession

        state = make_mock_state(device_key="aa" * 16, sequence_number=50)
        app_ok = _status_pdu(state, bytes.fromhex("8003") + bytes([0x00, 0, 0, 0]), 9)
        bind_ok = _status_pdu(
            state, bytes.fromhex("803e") + bytes([0x00, 0x02, 0x00, 0, 0, 0x11, 0x02, 0, 0]), 10
        )
        mock_client, written = _client_answering([(2, app_ok), (3, bind_ok)])
        with patch("godox_mesh_bt.config_session.BleakClient", return_value=mock_client), \
             patch("godox_mesh_bt.config_session.STATUS_TIMEOUT", 0.5):
            final = await ConfigSession("AA:BB", state).run()
        assert len(written) == 3
        assert final.sequence_number == 53
