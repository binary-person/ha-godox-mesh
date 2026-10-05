"""Tests for status readback and the wider command set on the controller."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from godox_mesh_bt.client import ProxyClient
from godox_mesh_bt.controller import (
    RESPONSE_OPCODE,
    StatusTimeout,
    GodoxController,
)
from godox_mesh_bt.crypto import build_vendor_access_payload, pack_proxy_network_pdu
from godox_mesh_bt.protocol import SUB_STATUS_CCT
from godox_mesh_bt.state import MeshState


@pytest.fixture
def mesh_state() -> MeshState:
    return MeshState(
        network_key="125b33087af5d8f300114c2d4891378b",
        app_key="414bf26e7af1eb6a0f642628470ebf8d",
        provisioner_address=0x0001,
        node_address=0x0002,
        sequence_number=1,
        iv_index=0,
        device_key="aa" * 16,
    )


def connected(mesh_state: MeshState):
    client = MagicMock()
    client.connect = AsyncMock()
    client.write_gatt_char = AsyncMock()
    client.start_notify = AsyncMock()
    client.stop_notify = AsyncMock()
    client.is_connected = True
    controller = GodoxController(
        "AA:BB:CC:DD:EE:FF", state=mesh_state, client_factory=lambda a: client
    )
    controller._client._client = client
    return controller, client


def status_pdu(state: MeshState, payload: bytes, *, src: int = 0x0002) -> bytes:
    """Build the proxy PDU a light would send in reply to a status request."""
    return pack_proxy_network_pdu(
        build_vendor_access_payload(RESPONSE_OPCODE, payload),
        bytes.fromhex(state.network_key),
        bytes.fromhex(state.app_key),
        iv_index=state.iv_index,
        seq=500,
        src=src,
        dst=state.provisioner_address,
        ttl=10,
    )


def test_response_opcode_is_the_request_opcode_plus_one() -> None:
    """The light answers on 0xF1 where commands go out on 0xF0."""
    from godox_mesh_bt.controller import REQUEST_OPCODE

    assert RESPONSE_OPCODE == REQUEST_OPCODE + 1
    assert build_vendor_access_payload(RESPONSE_OPCODE, b"")[:3].hex() == "f11102"


@pytest.mark.asyncio
async def test_request_status_sends_the_status_request_frame(mesh_state) -> None:
    controller, client = connected(mesh_state)
    reply = bytes.fromhex("a00a1b32ffff01f9")

    async def answer() -> None:
        await asyncio.sleep(0)
        controller._handle_response(status_pdu(mesh_state, reply))

    task = asyncio.create_task(answer())
    status = await controller.request_status(timeout=1.0)
    await task

    assert status.sub_command == SUB_STATUS_CCT
    assert (status.brightness, status.cct) == (10, 2700)
    sent = client.write_gatt_char.await_args_list[0].args[1]
    assert sent[0] == 0x00  # proxy network PDU


@pytest.mark.asyncio
async def test_request_status_times_out_without_a_reply(mesh_state) -> None:
    """A light whose status is unwired must fail loudly, not hang."""
    controller, _ = connected(mesh_state)

    with pytest.raises(StatusTimeout):
        await controller.request_status(timeout=0.05)


@pytest.mark.asyncio
async def test_stale_replies_do_not_satisfy_a_later_request(mesh_state) -> None:
    """A reply that arrived before the request must not be returned for it."""
    controller, _ = connected(mesh_state)
    controller._handle_response(status_pdu(mesh_state, bytes.fromhex("a00a1b32ffff01f9")))

    with pytest.raises(StatusTimeout):
        await controller.request_status(timeout=0.05)


@pytest.mark.asyncio
async def test_unrelated_notifications_are_ignored(mesh_state) -> None:
    controller, _ = connected(mesh_state)

    controller._handle_response(b"")
    controller._handle_response(b"\x01beacon")
    controller._handle_response(b"\x00garbage-that-will-not-decrypt")

    with pytest.raises(StatusTimeout):
        await controller.request_status(timeout=0.05)


@pytest.mark.asyncio
async def test_set_effect_sends_the_older_effect_frame(mesh_state) -> None:
    controller, _ = connected(mesh_state)
    sent: list = []
    controller.send_payload = AsyncMock(
        side_effect=lambda *a, **k: sent.append((a, k)) or None
    )

    await controller.set_effect(4, brightness=80, dst=0x0003)

    (payload,), kwargs = sent[0]
    assert payload[0] == 0xF3
    assert payload[1] == 80 and payload[2] == 4
    assert kwargs["dst"] == 0x0003


@pytest.mark.asyncio
async def test_set_effect_sends_the_newer_frame_for_version_1(mesh_state) -> None:
    """122 of the 177 models with effects take this frame, not the 0xF3 one.

    The third data byte is the V3 selector, which is deliberately *not* the
    symbol: Candle is symbol 10 but selector 5.
    """
    controller, _ = connected(mesh_state)
    sent: list = []
    controller.send_payload = AsyncMock(
        side_effect=lambda *a, **k: sent.append((a, k)) or None
    )

    await controller.set_effect(
        10, brightness=80, speed=60, effect_version=1, dst=0x0003
    )

    (payload,), kwargs = sent[0]
    assert payload[0] == 0xF7
    assert payload[2:6] == bytes([80, 0, 5, 60])
    assert kwargs["dst"] == 0x0003


@pytest.mark.asyncio
async def test_set_fan_mode_sends_the_fan_frame(mesh_state) -> None:
    controller, _ = connected(mesh_state)
    sent: list = []
    controller.send_v2_command = AsyncMock(
        side_effect=lambda *a, **k: sent.append((a, k)) or None
    )

    await controller.set_fan_mode(2)

    (model, _end, data), _kwargs = sent[0]
    assert model == 0xF5
    assert data[0] == 2


@pytest.mark.asyncio
async def test_invalid_effect_and_fan_values_are_rejected(mesh_state) -> None:
    controller, _ = connected(mesh_state)

    with pytest.raises(ValueError):
        await controller.set_effect(256, brightness=50)
    with pytest.raises(ValueError):
        await controller.set_fan_mode(9)


# The controller keeps working when a listener, the link or a caller misbehaves.

REPLY = bytes.fromhex("a00a1b32ffff01f9")


async def _answered(controller: GodoxController, state: MeshState):
    async def answer() -> None:
        await asyncio.sleep(0)
        controller._handle_response(status_pdu(state, REPLY))

    task = asyncio.create_task(answer())
    status = await controller.request_status(timeout=1.0)
    await task
    return status


async def test_a_heard_listener_that_raises_does_not_lose_the_reply(mesh_state) -> None:
    controller, _ = connected(mesh_state)

    def broken(_src: int) -> None:
        raise RuntimeError("listener bug")

    controller.add_heard_listener(broken)
    assert (await _answered(controller, mesh_state)).brightness == 10


async def test_a_status_listener_that_raises_does_not_lose_the_reply(mesh_state) -> None:
    controller, _ = connected(mesh_state)

    def broken(_src: int, _record: object) -> None:
        raise RuntimeError("listener bug")

    controller.add_status_listener(broken)
    assert (await _answered(controller, mesh_state)).brightness == 10


async def test_listeners_can_be_removed_more_than_once(mesh_state) -> None:
    controller, _ = connected(mesh_state)
    heard: list[int] = []
    remove_heard = controller.add_heard_listener(heard.append)
    remove_status = controller.add_status_listener(lambda _s, _r: None)
    remove_heard()
    remove_heard()
    remove_status()
    remove_status()
    controller._handle_response(status_pdu(mesh_state, REPLY))
    assert heard == []


def test_one_failing_notification_callback_does_not_starve_the_others() -> None:
    seen: list[bytes] = []
    callbacks: list = []
    fake = MagicMock()
    fake.is_connected = True
    fake.connect = AsyncMock()

    async def start_notify(_uuid, callback) -> None:
        callbacks.append(callback)

    fake.start_notify = AsyncMock(side_effect=start_notify)
    proxy = ProxyClient("AA:BB", client_factory=lambda _a: fake)

    def broken(_pdu: bytes) -> None:
        raise RuntimeError("callback bug")

    async def run() -> None:
        await proxy.connect()
        await proxy.start_notify(broken)
        await proxy.start_notify(seen.append)

    asyncio.run(run())
    callbacks[0](None, bytearray(b"\x01"))
    assert seen == [b"\x01"]


async def test_disconnect_after_a_dropped_link_still_releases_the_client(mesh_state) -> None:
    controller, client = connected(mesh_state)
    client.disconnect = AsyncMock()
    client.is_connected = False  # the link dropped
    await controller.disconnect()
    client.disconnect.assert_awaited_once()


async def test_a_failed_connect_closes_the_link(mesh_state) -> None:
    client = MagicMock()
    client.is_connected = False

    async def do_connect() -> None:
        client.is_connected = True

    client.connect = AsyncMock(side_effect=do_connect)
    client.start_notify = AsyncMock()
    client.stop_notify = AsyncMock()
    client.disconnect = AsyncMock()
    client.write_gatt_char = AsyncMock(side_effect=OSError("write failed"))
    controller = GodoxController(
        "AA:BB", state=mesh_state, client_factory=lambda _a: client, beacon_wait_timeout=0.01
    )
    with pytest.raises(OSError):
        await controller.connect()
    client.disconnect.assert_awaited_once()


async def test_connecting_twice_does_not_handle_each_pdu_twice(mesh_state) -> None:
    client = MagicMock()
    client.is_connected = False
    callbacks: list = []

    async def do_connect() -> None:
        client.is_connected = True

    async def start_notify(_uuid, callback) -> None:
        callbacks.append(callback)

    client.connect = AsyncMock(side_effect=do_connect)
    client.start_notify = AsyncMock(side_effect=start_notify)
    client.write_gatt_char = AsyncMock()
    controller = GodoxController(
        "AA:BB",
        state=mesh_state,
        client_factory=lambda _a: client,
        beacon_wait_timeout=0.01,
        proxy_config_ack_timeout=0.01,
    )
    await controller.connect()
    writes = client.write_gatt_char.await_count
    await controller.connect()
    assert client.write_gatt_char.await_count == writes
    assert len(controller._client._callbacks) == 1
