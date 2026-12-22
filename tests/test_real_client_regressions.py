"""T-004 real-client regressions with mocks only at PINE / AP / time boundaries.

Requires ARCHIPELAGO_ROOT pointing at the pinned Archipelago 0.6.8 checkout.
The Archipelago CI job must run this module; a skip there is a failure.

These tests import production B3Context, B3Interface, and pcsx2_sync_task.
They do not reimplement client logic.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS_DIR = Path(__file__).resolve().parent
WORLD_ROOT = TESTS_DIR.parent
if str(WORLD_ROOT) not in sys.path:
    sys.path.insert(0, str(WORLD_ROOT))
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from tests.client_harness import (
    IsolatedSession,
    archipelago_available,
    attach_mock_pine,
    connected_packet,
    decoded_sends,
    deliver,
    gh_world_map,
    load_real_client,
)
from tests.mock_pine import MockPine, MockPineBL, MockPineConfig, MockPineGH

SKIP_REASON = (
    "ARCHIPELAGO_ROOT must point at the pinned Archipelago 0.6.8 checkout. "
    "The Archipelago CI job sets it and must not skip these tests."
)

RADITZ = "Goku DU - Saiyan Saga - Ch.1 - Raditz"
NAPPA = "Goku DU - Saiyan Saga - Ch.2 - Nappa"
VEGETA_FIGHT = "Goku DU - Saiyan Saga - Ch.3 - Vegeta"
LATE_CHECK = RADITZ
SHOP_SIG_ADDR = 0x0088D000
CLIENT_SOURCE = WORLD_ROOT / "B3Client.py"
SHUTDOWN_WAIT_AND_FLUSH = (
    "        await self._await_producer_stop()\n"
    "        self._flush_pending_on_shutdown()\n"
)
SHUTDOWN_FLUSH_ONLY = "        self._flush_pending_on_shutdown()\n"


def _require_archipelago() -> None:
    if archipelago_available():
        return
    if os.environ.get("ARCHIPELAGO_ROOT", "").strip():
        raise RuntimeError(
            "ARCHIPELAGO_ROOT is set but does not point at a usable "
            "Archipelago 0.6.8 checkout with Generate.py and worlds/."
        )
    raise unittest.SkipTest(SKIP_REASON)


def _item_id(name: str) -> int:
    from tests import client_harness as harness

    items = __import__(
        f"worlds.{harness.b3client.__package__.split('.')[-1]}.Items",
        fromlist=["item_table"],
    )
    return items.item_table[name]


def received_items_packet(names: list[str], *, index: int = 0, player: int = 1) -> dict:
    items = []
    for offset, name in enumerate(names):
        items.append([_item_id(name), -1 - offset, player, 0])
    return {"cmd": "ReceivedItems", "index": index, "items": items}


def location_id(name: str) -> int:
    from tests import client_harness as harness

    return harness.locations.location_table[name]


def sent_location_checks(ctx) -> list[int]:
    ids: list[int] = []
    for msg in decoded_sends(ctx):
        if msg.get("cmd") == "LocationChecks":
            ids.extend(msg.get("locations") or [])
    return ids


def sent_bounces(ctx) -> list[dict]:
    return [
        msg for msg in decoded_sends(ctx)
        if msg.get("cmd") == "Bounce" and "DeathLink" in (msg.get("tags") or [])
    ]


async def wait_until(predicate, *, loops: int = 80) -> None:
    for _ in range(loops):
        if predicate():
            return
        await asyncio.sleep(0)
    raise AssertionError("condition not reached")


def plant_shop(pine, crc: str) -> int:
    from tests import client_harness as harness

    ver = harness.constants.VERSIONS[crc]
    pine.set_memory(ver["addr_screen"], harness.constants.SCREEN_SHOP, size=2)
    pine.set_memory(ver["addr_mode"], 0x01, size=1)
    pine.set_memory(SHOP_SIG_ADDR, harness.constants.SHOP_SIG0, size=4)
    pine.set_memory(SHOP_SIG_ADDR + 4, harness.constants.SHOP_SIG1, size=4)
    pine.set_memory(ver["addr_zenie_rt"], 10000, size=4)
    pine.set_memory(ver["addr_zenie_du"], 10000, size=4)
    pine.set_memory(ver["addr_zenie_saved"], 10000, size=4)
    return SHOP_SIG_ADDR


def plant_du_battle(pine, crc: str, *, hp: int = 1000) -> None:
    from tests import client_harness as harness

    ver = harness.constants.VERSIONS[crc]
    pine.set_memory(ver["addr_screen"], harness.constants.SCREEN_DU_BATTLE, size=2)
    pine.set_memory(ver["addr_mode"], 0x01, size=1)
    pine.set_memory(ver["addr_fight_end_hp"], hp, size=4)
    for addr in ver["addr_p1_hp"]:
        pine.set_memory(addr, hp, size=4)


async def connect_game(ctx, pine) -> None:
    pine.connect()
    attach_mock_pine(ctx, pine)
    if not ctx.iface.connect():
        raise AssertionError("real B3Interface.connect failed against MockPine")
    ctx.connected_to_game = True


async def connect_ap(ctx, packet: dict) -> None:
    await deliver(ctx, packet)
    await wait_until(lambda: ctx._identity_known and ctx._pending_checks_mgr is not None)


async def apply_received(ctx, names: list[str], *, index: int = 0) -> None:
    await deliver(ctx, received_items_packet(names, index=index, player=ctx.slot or 1))
    ctx._process_received_items()


class RealClientRegressionCase(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _require_archipelago()
        load_real_client()

    async def asyncSetUp(self) -> None:
        self.session = IsolatedSession()
        await self.session.__aenter__()
        self.ctx = self.session.ctx

    async def asyncTearDown(self) -> None:
        await self.session.__aexit__(None, None, None)

    def gh_pine(self) -> MockPineGH:
        pine = MockPineGH()
        pine.connect()
        gh_world_map(pine)
        return pine


class ReconnectRegressionTests(RealClientRegressionCase):
    async def test_pine_reconnect_keeps_du_unlock_and_zenie(self):
        from tests import client_harness as harness

        pine = self.gh_pine()
        ver = harness.constants.VERSIONS["c97ef0a4"]
        pine.set_memory(ver["addr_zenie_rt"], 1000, size=4)
        pine.set_memory(ver["addr_zenie_du"], 1000, size=4)
        pine.set_memory(ver["addr_zenie_saved"], 1000, size=4)
        await connect_game(self.ctx, pine)
        packet = connected_packet(missing_locations=[location_id(RADITZ)])
        await connect_ap(self.ctx, packet)
        await apply_received(self.ctx, ["Vegeta DU", "Zenie x500"])

        self.assertIn("Vegeta", self.ctx.unlocked_characters)
        self.assertEqual(pine.get_memory(ver["addr_zenie_rt"], 4), 1500)
        vegeta_addr = ver["du_char_capsules"]["Vegeta"]
        self.assertEqual(pine.get_memory(vegeta_addr, 1), 1)

        producer = asyncio.create_task(
            harness.b3client.pcsx2_sync_task(self.ctx), name="PCSX2 Sync"
        )
        self.ctx.pcsx2_sync_task = producer
        pine.disconnect()
        await wait_until(lambda: not self.ctx.iface.is_connected())
        pine.connect()
        await wait_until(lambda: self.ctx.connected_to_game and self.ctx.iface.is_connected())
        self.ctx._process_received_items()

        self.assertIn("Vegeta", self.ctx.unlocked_characters)
        self.assertEqual(pine.get_memory(ver["addr_zenie_rt"], 4), 1500)
        self.assertEqual(pine.get_memory(vegeta_addr, 1), 1)
        self.ctx.exit_event.set()
        await producer

    async def test_ap_reconnect_same_slot_replays_without_double_effect(self):
        from tests import client_harness as harness

        pine = self.gh_pine()
        ver = harness.constants.VERSIONS["c97ef0a4"]
        pine.set_memory(ver["addr_zenie_rt"], 2000, size=4)
        pine.set_memory(ver["addr_zenie_du"], 2000, size=4)
        pine.set_memory(ver["addr_zenie_saved"], 2000, size=4)
        await connect_game(self.ctx, pine)
        packet = connected_packet(seed="seed_same", slot=1, missing_locations=[location_id(RADITZ)])
        await connect_ap(self.ctx, packet)
        await apply_received(self.ctx, ["Vegeta DU", "Zenie x500"])
        self.assertEqual(pine.get_memory(ver["addr_zenie_rt"], 4), 2500)

        self.ctx.reset_session_state()
        self.ctx.server = harness.FakeEndpoint()
        await connect_ap(self.ctx, packet)
        await apply_received(self.ctx, ["Vegeta DU", "Zenie x500"])

        self.assertIn("Vegeta", self.ctx.unlocked_characters)
        self.assertEqual(pine.get_memory(ver["du_char_capsules"]["Vegeta"], 1), 1)
        self.assertEqual(pine.get_memory(ver["addr_zenie_rt"], 4), 2500)
        self.assertEqual(self.ctx._zenie_applied, 500)

    async def test_ap_reconnect_different_seed_slot_does_not_reuse_queue(self):
        from tests import client_harness as harness

        packet_a = connected_packet(seed="seed_a", slot=1, missing_locations=[location_id(RADITZ)])
        await connect_ap(self.ctx, packet_a)
        await self.ctx._send_check(RADITZ)
        path_a = Path(self.ctx._pending_checks_path)
        self.assertTrue(path_a.exists())
        pending_a = harness.pending_checks.load_pending_checks(path_a)
        self.assertIn(RADITZ, pending_a)

        self.ctx.reset_session_state()
        self.ctx.server = harness.FakeEndpoint()
        packet_b = connected_packet(seed="seed_b", slot=2, missing_locations=[location_id(RADITZ)])
        await connect_ap(self.ctx, packet_b)
        path_b = Path(self.ctx._pending_checks_path)
        self.assertNotEqual(path_a, path_b)
        self.assertEqual(harness.pending_checks.load_pending_checks(path_b), set())
        self.assertIn(RADITZ, harness.pending_checks.load_pending_checks(path_a))
        self.assertNotIn(location_id(RADITZ), sent_location_checks(self.ctx))


class OfflineCheckRegressionTests(RealClientRegressionCase):
    async def test_check_before_first_connection_goes_to_quarantine(self):
        from tests import client_harness as harness

        self.ctx.server = None
        self.ctx.slot = None
        await self.ctx._send_check(RADITZ)
        quarantine = self.ctx._get_quarantine_mgr()
        self.assertIn(RADITZ, quarantine.quarantined)
        self.assertIsNone(self.ctx._get_pending_mgr())

        packet = connected_packet(missing_locations=[location_id(RADITZ)])
        self.ctx.server = harness.FakeEndpoint()
        await connect_ap(self.ctx, packet)
        await self.ctx._flush_pending_checks()
        self.assertIn(RADITZ, quarantine.quarantined)
        self.assertNotIn(location_id(RADITZ), sent_location_checks(self.ctx))
        self.assertNotIn(RADITZ, self.ctx._pending_checks_mgr.pending)

    async def test_offline_check_survives_restart_and_replays_after_connect(self):
        from tests import client_harness as harness
        from tests.client_harness import create_context, close_context

        packet = connected_packet(seed="seed_restart", slot=1, missing_locations=[location_id(RADITZ)])
        await connect_ap(self.ctx, packet)
        self.ctx.server = None
        self.ctx.slot = None
        await self.ctx._send_check(RADITZ)
        path = Path(self.ctx._pending_checks_path)
        self.assertIn(RADITZ, harness.pending_checks.load_pending_checks(path))

        await close_context(self.ctx)
        restarted = await create_context()
        try:
            restarted.server = harness.FakeEndpoint()
            await connect_ap(restarted, packet)
            await restarted._flush_pending_checks()
            self.assertIn(location_id(RADITZ), sent_location_checks(restarted))
            self.assertIn(RADITZ, restarted._pending_checks_mgr.pending)
            await deliver(restarted, {"cmd": "RoomUpdate", "checked_locations": [location_id(RADITZ)]})
            for _ in range(10):
                await asyncio.sleep(0)
            self.assertNotIn(RADITZ, restarted._pending_checks_mgr.pending)
        finally:
            await close_context(restarted)
            self.ctx = None

    async def test_delayed_absent_and_wrong_context_acks(self):
        from tests import client_harness as harness

        packet = connected_packet(seed="seed_ack", slot=1, missing_locations=[location_id(RADITZ)])
        await connect_ap(self.ctx, packet)
        raditz_id = location_id(RADITZ)
        sends_before = sent_location_checks(self.ctx).count(raditz_id)
        await self.ctx._send_check(RADITZ)
        self.assertIn(RADITZ, self.ctx._pending_checks_mgr.pending)
        self.assertEqual(sent_location_checks(self.ctx).count(raditz_id), sends_before + 1)

        # Absent ACK: the check stays pending. A flush must actually resend it.
        sends_before_flush = sent_location_checks(self.ctx).count(raditz_id)
        await self.ctx._flush_pending_checks()
        sends_after_flush = sent_location_checks(self.ctx).count(raditz_id)
        self.assertEqual(sends_after_flush, sends_before_flush + 1)
        self.assertIn(RADITZ, self.ctx._pending_checks_mgr.pending)

        # Stop the live transport before any later session can receive packets.
        old_socket = self.ctx.server.socket
        await old_socket.close()
        self.assertTrue(old_socket.closed)
        self.ctx.reset_session_state()
        self.ctx.server = None
        await deliver(self.ctx, {"cmd": "RoomUpdate", "checked_locations": [raditz_id]})
        self.assertIn(RADITZ, harness.pending_checks.load_pending_checks(self.ctx._pending_checks_path))

        # Reconnect: replay must emit a new LocationChecks on the new transport.
        self.ctx.server = harness.FakeEndpoint()
        sends_before_reconnect = sent_location_checks(self.ctx).count(raditz_id)
        self.assertEqual(sends_before_reconnect, 0)
        await connect_ap(self.ctx, packet)
        await self.ctx._flush_pending_checks()
        sends_after_reconnect = sent_location_checks(self.ctx).count(raditz_id)
        self.assertGreater(sends_after_reconnect, sends_before_reconnect)
        self.assertIn(RADITZ, self.ctx._pending_checks_mgr.pending)

        await deliver(self.ctx, {"cmd": "RoomUpdate", "checked_locations": [raditz_id]})
        for _ in range(10):
            await asyncio.sleep(0)
        self.assertNotIn(RADITZ, self.ctx._pending_checks_mgr.pending)

        # After confirmation, another flush must not send the check again.
        sends_after_ack = sent_location_checks(self.ctx).count(raditz_id)
        await self.ctx._flush_pending_checks()
        self.assertEqual(sent_location_checks(self.ctx).count(raditz_id), sends_after_ack)

    async def test_wrong_seed_ack_does_not_clear_other_identity_queue(self):
        from tests import client_harness as harness

        raditz_id = location_id(RADITZ)
        packet_a = connected_packet(seed="seed_ack_a", slot=1, missing_locations=[raditz_id])
        await connect_ap(self.ctx, packet_a)
        await self.ctx._send_check(RADITZ)
        path_a = Path(self.ctx._pending_checks_path)
        self.assertIn(RADITZ, harness.pending_checks.load_pending_checks(path_a))

        # Old transport A must be stopped before session B starts.
        transport_a = self.ctx.server
        await transport_a.socket.close()
        self.assertTrue(transport_a.socket.closed)
        self.ctx.reset_session_state()
        self.ctx.server = None
        await deliver(self.ctx, {"cmd": "RoomUpdate", "checked_locations": [raditz_id]})
        self.assertIn(RADITZ, harness.pending_checks.load_pending_checks(path_a))

        self.ctx.server = harness.FakeEndpoint()
        self.assertIsNot(self.ctx.server, transport_a)
        self.assertTrue(transport_a.socket.closed)
        packet_b = connected_packet(seed="seed_ack_b", slot=2, missing_locations=[raditz_id])
        await connect_ap(self.ctx, packet_b)
        path_b = Path(self.ctx._pending_checks_path)
        self.assertNotEqual(path_a, path_b)
        await self.ctx._send_check(RADITZ)
        self.assertIn(RADITZ, self.ctx._pending_checks_mgr.pending)
        self.assertIn(RADITZ, harness.pending_checks.load_pending_checks(path_b))
        self.assertIn(RADITZ, harness.pending_checks.load_pending_checks(path_a))
        self.assertEqual(sent_location_checks(self.ctx).count(raditz_id), 1)

        # A legitimate B ACK confirms B only. A's queue stays pending.
        await deliver(self.ctx, {"cmd": "RoomUpdate", "checked_locations": [raditz_id]})
        for _ in range(10):
            await asyncio.sleep(0)
        self.assertNotIn(RADITZ, self.ctx._pending_checks_mgr.pending)
        self.assertNotIn(RADITZ, harness.pending_checks.load_pending_checks(path_b))
        self.assertIn(RADITZ, harness.pending_checks.load_pending_checks(path_a))


class ShutdownProducerRegressionTests(RealClientRegressionCase):
    async def test_blocked_producer_finishes_before_final_flush(self):
        """A stop signal is not termination: flush waits until the producer exits."""
        from tests import client_harness as harness

        pine = self.gh_pine()
        await connect_game(self.ctx, pine)
        packet = connected_packet(
            missing_locations=[location_id(RADITZ), location_id(NAPPA), location_id(VEGETA_FIGHT)]
        )
        await connect_ap(self.ctx, packet)

        mgr = self.ctx._pending_checks_mgr
        mgr.add(NAPPA)
        real_save = harness.pending_checks.atomic_save_pending_checks
        calls = {"n": 0}

        def flaky_save(path, pending):
            calls["n"] += 1
            if calls["n"] <= 2:
                raise OSError("transient disk error")
            return real_save(path, pending)

        with patch.object(harness.pending_checks, "atomic_save_pending_checks", side_effect=flaky_save):
            mgr.add(VEGETA_FIGHT)
        self.assertTrue(mgr._save_pending_on_error)

        entered = asyncio.Event()
        release = asyncio.Event()
        real_send = self.ctx._send_check

        async def gated_send(location_name: str):
            if location_name == LATE_CHECK and not entered.is_set():
                entered.set()
                await release.wait()
            await real_send(location_name)

        self.ctx._send_check = gated_send
        original_poll = self.ctx.iface.poll_completed_fights
        poll_state = {"armed": False}

        def poll_late_check():
            if poll_state["armed"]:
                poll_state["armed"] = False
                return [LATE_CHECK]
            return original_poll()

        self.ctx.iface.poll_completed_fights = poll_late_check

        producer = asyncio.create_task(
            harness.b3client.pcsx2_sync_task(self.ctx), name="PCSX2 Sync"
        )
        self.ctx.pcsx2_sync_task = producer
        await wait_until(lambda: pine.get_reads_from(harness.constants.VERSIONS["c97ef0a4"]["addr_screen"]))
        poll_state["armed"] = True
        await asyncio.wait_for(entered.wait(), timeout=2)

        flush_saw_producer_done = {"value": None}
        original_flush = self.ctx._flush_pending_on_shutdown

        def tracked_flush():
            flush_saw_producer_done["value"] = producer.done()
            original_flush()

        self.ctx._flush_pending_on_shutdown = tracked_flush
        self.ctx.exit_event.set()
        shutdown_task = asyncio.create_task(self.ctx.shutdown())
        for _ in range(20):
            await asyncio.sleep(0)
        self.assertFalse(producer.done(), "producer should still be blocked during shutdown")
        self.assertFalse(shutdown_task.done(), "shutdown must wait for the blocked producer")
        self.assertIsNone(flush_saw_producer_done["value"])

        with patch.object(harness.pending_checks, "atomic_save_pending_checks", side_effect=flaky_save):
            release.set()
            await asyncio.wait_for(shutdown_task, timeout=2)

        self.assertTrue(producer.done())
        self.assertTrue(flush_saw_producer_done["value"])
        restored = harness.pending_checks.load_pending_checks(mgr.path)
        self.assertIn(NAPPA, restored)
        self.assertIn(VEGETA_FIGHT, restored)
        self.assertIn(LATE_CHECK, restored)

    async def test_persistent_flush_failure_stays_visible_after_producer_stop(self):
        from tests import client_harness as harness

        await connect_ap(
            self.ctx,
            connected_packet(missing_locations=[location_id(NAPPA), location_id(VEGETA_FIGHT)]),
        )
        mgr = self.ctx._pending_checks_mgr
        mgr.add(NAPPA)
        mgr.pending.add(VEGETA_FIGHT)
        mgr._save_pending_on_error = {NAPPA, VEGETA_FIGHT}

        producer = asyncio.create_task(
            harness.b3client.pcsx2_sync_task(self.ctx), name="PCSX2 Sync"
        )
        self.ctx.pcsx2_sync_task = producer
        pine = self.gh_pine()
        await connect_game(self.ctx, pine)
        await wait_until(lambda: pine.get_reads_from(harness.constants.VERSIONS["c97ef0a4"]["addr_screen"]))

        def always_fail(path, pending):
            raise OSError("persistent disk error")

        with patch.object(harness.pending_checks, "atomic_save_pending_checks", side_effect=always_fail), \
             patch.object(harness.b3client.logger, "error") as log_error:
            self.ctx.exit_event.set()
            await self.ctx.shutdown()

        self.assertTrue(producer.done())
        self.assertTrue(mgr._save_pending_on_error)
        logged = " ".join(str(call.args[0]) for call in log_error.call_args_list)
        self.assertIn("SHUTDOWN FLUSH FAILED", logged)


class ShopDeathLinkCrcRegressionTests(RealClientRegressionCase):
    async def _open_shop(self, pine, crc: str, packet: dict) -> None:
        plant_shop(pine, crc)
        await connect_game(self.ctx, pine)
        await connect_ap(self.ctx, packet)
        self.ctx._build_shop_pool()
        self.ctx._handle_shop()
        self.ctx._handle_shop()

    async def test_shop_purchase_sends_one_check_without_double_debit(self):
        from tests import client_harness as harness

        pine = self.gh_pine()
        shop_name = harness.constants.SHOP_CAPSULE_POOL[0][2]
        loc_name = f"Shop: {shop_name}"
        packet = connected_packet(
            missing_locations=[location_id(loc_name)],
            slot_data={"shop_slots": 10},
        )
        await self._open_shop(pine, "c97ef0a4", packet)
        own_idx = harness.constants.SHOP_CAPSULE_POOL[0][1]
        purchase_base = harness.constants.VERSIONS["c97ef0a4"]["shop_purchase_base"]
        zenie_before = pine.get_memory(harness.constants.VERSIONS["c97ef0a4"]["addr_zenie_rt"], 4)

        pine.set_memory(purchase_base + own_idx, 1, size=1)
        pine.set_memory(harness.constants.VERSIONS["c97ef0a4"]["addr_zenie_rt"], zenie_before - 100, size=4)
        self.ctx._handle_shop()
        for _ in range(10):
            await asyncio.sleep(0)

        self.assertEqual(sent_location_checks(self.ctx).count(location_id(loc_name)), 1)
        self.assertEqual(
            pine.get_memory(harness.constants.VERSIONS["c97ef0a4"]["addr_zenie_rt"], 4),
            zenie_before - 100,
        )

        self.ctx._handle_shop()
        for _ in range(10):
            await asyncio.sleep(0)
        self.assertEqual(sent_location_checks(self.ctx).count(location_id(loc_name)), 1)

        # Cache / reconnect: a bought capsule stays bought and is not charged again.
        self.ctx._shop_was_open = False
        self.ctx.reset_session_state()
        self.ctx.server = harness.FakeEndpoint()
        packet_checked = connected_packet(
            checked_locations=[location_id(loc_name)],
            slot_data={"shop_slots": 10},
        )
        await connect_ap(self.ctx, packet_checked)
        self.ctx._build_shop_pool()
        pine.set_memory(purchase_base + own_idx, 1, size=1)
        pine.set_memory(harness.constants.VERSIONS["c97ef0a4"]["addr_zenie_rt"], zenie_before - 200, size=4)
        self.ctx._handle_shop()
        self.ctx._handle_shop()
        for _ in range(10):
            await asyncio.sleep(0)
        self.assertEqual(sent_location_checks(self.ctx), [])
        self.assertEqual(
            pine.get_memory(harness.constants.VERSIONS["c97ef0a4"]["addr_zenie_rt"], 4),
            zenie_before - 200,
        )

    async def test_deathlink_receive_send_and_no_echo_or_duplicate(self):
        from tests import client_harness as harness

        pine = self.gh_pine()
        plant_du_battle(pine, "c97ef0a4", hp=1200)
        await connect_game(self.ctx, pine)
        await connect_ap(self.ctx, connected_packet(slot_data={"death_link": 1}))
        self.ctx.death_link = True

        await deliver(self.ctx, {
            "cmd": "Bounced",
            "tags": ["DeathLink"],
            "data": {"time": 11, "source": "Other", "cause": "fell"},
        })
        self.assertTrue(self.ctx._dl_pending_death)
        await deliver(self.ctx, {
            "cmd": "Bounced",
            "tags": ["DeathLink"],
            "data": {"time": 11, "source": "Other", "cause": "fell"},
        })
        self.ctx._handle_deathlink()
        self.assertTrue(self.ctx._dl_killing)
        self.assertTrue(self.ctx._dl_caused)
        hp_addr = harness.constants.VERSIONS["c97ef0a4"]["addr_p1_hp"][0]
        self.assertEqual(pine.get_memory(hp_addr, 4), harness.constants.HP_KILL_VALUE)

        pine.set_memory(harness.constants.VERSIONS["c97ef0a4"]["addr_fight_end_hp"], 0, size=4)
        self.ctx._handle_deathlink()
        self.ctx._dl_loss_deadline = 0
        self.ctx._handle_deathlink()
        for _ in range(10):
            await asyncio.sleep(0)
        self.assertEqual(sent_bounces(self.ctx), [])

        # A later genuine loss sends exactly one death.
        plant_du_battle(pine, "c97ef0a4", hp=1200)
        self.ctx._handle_deathlink()
        pine.set_memory(harness.constants.VERSIONS["c97ef0a4"]["addr_fight_end_hp"], 0, size=4)
        self.ctx._handle_deathlink()
        self.ctx._dl_loss_deadline = 0
        self.ctx._handle_deathlink()
        self.ctx._handle_deathlink()
        for _ in range(10):
            await asyncio.sleep(0)
        self.assertEqual(len(sent_bounces(self.ctx)), 1)

    async def test_crc_selects_gh_and_bl_addresses(self):
        from tests import client_harness as harness

        gh = MockPineGH()
        gh.connect()
        gh_world_map(gh)
        attach_mock_pine(self.ctx, gh)
        self.assertTrue(self.ctx.iface.connect())
        gh_screen = harness.constants.VERSIONS["c97ef0a4"]["addr_screen"]
        bl_screen = harness.constants.VERSIONS["2a4b60eb"]["addr_screen"]
        self.assertEqual(self.ctx.iface.get_screen(), harness.constants.SCREEN_WORLD_MAP)
        self.assertTrue(any(t.address == gh_screen for t in gh.get_reads_from(gh_screen)))
        self.assertFalse(any(t.address == bl_screen for t in gh.get_traces() if t.operation.startswith("read")))

        self.ctx.iface.disconnect()
        bl = MockPineBL()
        bl.connect()
        bl_ver = harness.constants.VERSIONS["2a4b60eb"]
        bl.set_memory(bl_ver["addr_screen"], harness.constants.SCREEN_WORLD_MAP, size=2)
        bl.set_memory(bl_ver["addr_mode"], 0x01, size=1)
        attach_mock_pine(self.ctx, bl)
        self.assertTrue(self.ctx.iface.connect())
        self.assertEqual(self.ctx.iface.get_screen(), harness.constants.SCREEN_WORLD_MAP)
        self.assertTrue(any(t.address == bl_screen for t in bl.get_reads_from(bl_screen)))
        self.assertNotEqual(gh_screen, bl_screen)

        unknown = MockPine(MockPineConfig(game_crc="deadbeef"))
        unknown.connect()
        attach_mock_pine(self.ctx, unknown)
        self.assertFalse(self.ctx.iface.connect())


class ShutdownMutationProofTests(unittest.TestCase):
    """Temporarily drop the producer wait, prove the regression test fails, restore."""

    @classmethod
    def setUpClass(cls) -> None:
        _require_archipelago()

    def _run_blocked_producer_test(self) -> subprocess.CompletedProcess:
        env = os.environ.copy()
        env["ARCHIPELAGO_ROOT"] = os.environ["ARCHIPELAGO_ROOT"]
        env["SKIP_REQUIREMENTS_UPDATE"] = "1"
        return subprocess.run(
            [
                sys.executable, "-m", "unittest",
                "tests.test_real_client_regressions.ShutdownProducerRegressionTests."
                "test_blocked_producer_finishes_before_final_flush",
            ],
            cwd=str(WORLD_ROOT),
            env=env,
            capture_output=True,
            text=True,
        )

    def test_flushing_before_producer_stop_fails_blocked_producer_test(self):
        original = CLIENT_SOURCE.read_text(encoding="utf-8")
        self.assertIn(SHUTDOWN_WAIT_AND_FLUSH, original)
        baseline = self._run_blocked_producer_test()
        self.assertEqual(
            baseline.returncode, 0,
            f"baseline blocked-producer test failed\n{baseline.stdout}\n{baseline.stderr}",
        )
        try:
            CLIENT_SOURCE.write_text(
                original.replace(SHUTDOWN_WAIT_AND_FLUSH, SHUTDOWN_FLUSH_ONLY, 1),
                encoding="utf-8",
            )
            result = self._run_blocked_producer_test()
            self.assertNotEqual(
                result.returncode, 0,
                "flushing before the producer stops should fail the T-004 shutdown test\n"
                f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}",
            )
        finally:
            CLIENT_SOURCE.write_text(original, encoding="utf-8")
        self.assertEqual(CLIENT_SOURCE.read_text(encoding="utf-8"), original)


if __name__ == "__main__":
    unittest.main()
