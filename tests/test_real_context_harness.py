"""Real B3Context / B3Interface tests with mocks only at the boundaries (T-003).

Requires ARCHIPELAGO_ROOT pointing at the pinned Archipelago 0.6.8 checkout.
The Archipelago CI job must run this module; a skip there is a failure.

Production paths exercised:
- B3Context.shutdown and B3Context._flush_pending_on_shutdown
- B3Client.pcsx2_sync_task (producer stop via exit_event)
- B3Interface.connect / get_screen / write_zenie / in_du through MockPine
- CommonClient.process_server_cmd -> B3Context.on_package
- B3Context._send_check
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
    FakeEndpoint,
    IsolatedSession,
    archipelago_available,
    attach_mock_pine,
    connected_packet,
    decoded_sends,
    deliver,
    gh_world_map,
    load_real_client,
)
from tests.mock_pine import MockPineGH

SKIP_REASON = (
    "ARCHIPELAGO_ROOT must point at the pinned Archipelago 0.6.8 checkout. "
    "The Archipelago CI job sets it and must not skip these tests."
)

CLIENT_SOURCE = WORLD_ROOT / "B3Client.py"
FLUSH_LINE = "        self._flush_pending_on_shutdown()\n"
SHUTDOWN_PAIR = (
    "        await self._await_producer_stop()\n"
    "        self._flush_pending_on_shutdown()\n"
    "        await super().shutdown()\n"
)
SWAPPED_PAIR = (
    "        await self._await_producer_stop()\n"
    "        await super().shutdown()\n"
    "        self._flush_pending_on_shutdown()\n"
)


def _require_archipelago() -> None:
    if archipelago_available():
        return
    if os.environ.get("ARCHIPELAGO_ROOT", "").strip():
        raise RuntimeError(
            "ARCHIPELAGO_ROOT is set but does not point at a usable "
            "Archipelago 0.6.8 checkout with Generate.py and worlds/."
        )
    raise unittest.SkipTest(SKIP_REASON)


class RealHarnessTestCase(unittest.IsolatedAsyncioTestCase):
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


class RealB3ContextShutdownTests(RealHarnessTestCase):
    async def test_real_shutdown_stops_producer_then_flushes_then_calls_parent(self):
        """Real order: producer actually stops, shutdown flushes, parent runs."""
        from tests import client_harness as harness

        order: list[str] = []
        pine = MockPineGH()
        pine.connect()
        gh_world_map(pine)
        attach_mock_pine(self.ctx, pine)

        original_flush = self.ctx._flush_pending_on_shutdown
        original_parent = harness.CommonContext.shutdown

        def tracked_flush():
            if producer.done():
                order.append("producer_stopped")
            order.append("flush")
            if self.ctx.exit_event.is_set():
                order.append("producer_stop_signaled")
            original_flush()

        async def tracked_parent(ctx_self):
            order.append("parent_shutdown")
            await original_parent(ctx_self)

        self.ctx._flush_pending_on_shutdown = tracked_flush

        producer = asyncio.create_task(
            harness.b3client.pcsx2_sync_task(self.ctx), name="PCSX2 Sync"
        )
        self.ctx.pcsx2_sync_task = producer

        # Let the real producer poll MockPine at least once.
        for _ in range(30):
            if pine.get_reads_from(harness.constants.VERSIONS["c97ef0a4"]["addr_screen"]):
                break
            await asyncio.sleep(0)
        self.assertTrue(
            pine.get_reads_from(harness.constants.VERSIONS["c97ef0a4"]["addr_screen"]),
            "producer never read the screen through the real interface",
        )

        # Same sequence as B3Client.main: wait is already satisfied by setting the event.
        self.ctx.exit_event.set()
        order.append("exit_event_set")
        with patch.object(harness.CommonContext, "shutdown", tracked_parent):
            await self.ctx.shutdown()
        await producer

        self.assertTrue(producer.done())
        self.assertEqual(
            order,
            ["exit_event_set", "producer_stopped", "flush", "producer_stop_signaled", "parent_shutdown"],
        )
        # Parent CommonContext.shutdown cancels the keep-alive task.
        self.assertTrue(self.ctx.keep_alive_task.cancelled() or self.ctx.keep_alive_task.done())

    async def test_real_shutdown_restores_queue_after_transient_save_failure(self):
        from tests import client_harness as harness

        await deliver(self.ctx, connected_packet())
        self.assertIsNotNone(self.ctx._pending_checks_mgr)
        mgr = self.ctx._pending_checks_mgr
        mgr.add("Harness Check 1")

        real_save = harness.pending_checks.atomic_save_pending_checks
        calls = {"n": 0}

        def flaky_save(path, pending):
            calls["n"] += 1
            if calls["n"] == 1:
                raise OSError("transient disk error")
            return real_save(path, pending)

        with patch.object(harness.pending_checks, "atomic_save_pending_checks", side_effect=flaky_save):
            mgr.add("Harness Check 2")

        self.assertIn("Harness Check 2", mgr.pending)
        self.assertTrue(mgr._save_pending_on_error)
        on_disk = harness.pending_checks.load_pending_checks(mgr.path)
        self.assertNotIn("Harness Check 2", on_disk)

        self.ctx.exit_event.set()
        await self.ctx.shutdown()

        self.assertFalse(mgr._save_pending_on_error)
        restored = harness.pending_checks.load_pending_checks(mgr.path)
        self.assertEqual(restored, {"Harness Check 1", "Harness Check 2"})

    async def test_real_shutdown_logs_persistent_flush_failure(self):
        from tests import client_harness as harness

        await deliver(self.ctx, connected_packet())
        mgr = self.ctx._pending_checks_mgr
        mgr.add("Harness Check 1")
        mgr.pending.add("Harness Check 2")
        mgr._save_pending_on_error = {"Harness Check 1", "Harness Check 2"}

        def always_fail(path, pending):
            raise OSError("persistent disk error")

        with patch.object(harness.pending_checks, "atomic_save_pending_checks", side_effect=always_fail), \
             patch.object(harness.b3client.logger, "error") as log_error:
            self.ctx.exit_event.set()
            await self.ctx.shutdown()

        self.assertTrue(mgr._save_pending_on_error)
        self.assertIn("Harness Check 2", mgr.pending)
        logged = " ".join(str(call.args[0]) for call in log_error.call_args_list)
        self.assertIn("SHUTDOWN FLUSH FAILED", logged)


class RealB3InterfacePineTests(RealHarnessTestCase):
    async def test_real_interface_reads_and_writes_through_mock_pine(self):
        from tests import client_harness as harness

        pine = MockPineGH()
        pine.connect()
        gh_world_map(pine)
        ver = harness.constants.VERSIONS["c97ef0a4"]
        pine.set_memory(ver["addr_zenie_rt"], 10000, size=4)
        pine.set_memory(ver["addr_zenie_du"], 10000, size=4)
        pine.set_memory(ver["addr_zenie_saved"], 10000, size=4)
        attach_mock_pine(self.ctx, pine)

        self.assertTrue(self.ctx.iface.connect())
        self.assertEqual(self.ctx.iface.get_screen(), harness.constants.SCREEN_WORLD_MAP)
        self.assertTrue(self.ctx.iface.in_du())
        self.ctx.iface.write_zenie(500)
        self.assertEqual(pine.get_memory(ver["addr_zenie_rt"], 4), 10500)

        traces = pine.get_traces()
        self.assertTrue(any(t.operation == "get_game_crc" for t in traces))
        self.assertTrue(any(
            t.operation == "read16" and t.address == ver["addr_screen"] for t in traces
        ))
        self.assertTrue(any(
            t.operation == "write32" and t.address == ver["addr_zenie_rt"] for t in traces
        ))

    async def test_real_interface_black_label_crc_loads_bl_addresses(self):
        from tests import client_harness as harness
        from tests.mock_pine import MockPineBL

        pine = MockPineBL()
        pine.connect()
        ver = harness.constants.VERSIONS["2a4b60eb"]
        pine.set_memory(ver["addr_screen"], harness.constants.SCREEN_WORLD_MAP, size=2)
        pine.set_memory(ver["addr_mode"], 0x01, size=1)
        attach_mock_pine(self.ctx, pine)

        self.assertTrue(self.ctx.iface.connect())
        self.assertEqual(self.ctx.iface.get_screen(), harness.constants.SCREEN_WORLD_MAP)
        self.assertTrue(any(
            t.operation == "read16" and t.address == ver["addr_screen"]
            for t in pine.get_traces()
        ))


class RealB3ContextPacketTests(RealHarnessTestCase):
    async def test_real_process_server_cmd_connected_and_received_items(self):
        from tests import client_harness as harness

        packet = connected_packet()
        location_id = harness.locations.location_table["Goku DU - Saiyan Saga - Ch.1 - Raditz"]
        packet["missing_locations"] = [location_id]
        await deliver(self.ctx, packet)

        self.assertEqual(self.ctx.slot, 1)
        self.assertEqual(self.ctx.slot_data["seed"], "harness_seed")
        self.assertTrue(self.ctx._identity_known)
        self.assertIsNotNone(self.ctx._pending_checks_mgr)
        self.assertIn(location_id, self.ctx.missing_locations)

        item_id = next(iter(self.ctx.item_names.item_names.values())) if hasattr(
            self.ctx.item_names, "item_names"
        ) else None
        # ReceivedItems uses the real CommonClient path, which builds NetworkItem tuples.
        await deliver(self.ctx, {
            "cmd": "ReceivedItems",
            "index": 0,
            "items": [],
        })
        self.assertTrue(self.ctx._received_items_ready)
        self.assertEqual(self.ctx._last_received_index, 0)
        self.assertEqual(self.ctx.items_received, [])
        del item_id

    async def test_real_send_check_then_roomupdate_ack(self):
        from tests import client_harness as harness

        location_name = "Goku DU - Saiyan Saga - Ch.1 - Raditz"
        location_id = harness.locations.location_table[location_name]
        packet = connected_packet(missing_locations=[location_id])
        await deliver(self.ctx, packet)

        await self.ctx._send_check(location_name)
        sends = decoded_sends(self.ctx)
        location_checks = [
            msg for msg in sends
            if msg.get("cmd") == "LocationChecks" and location_id in msg.get("locations", [])
        ]
        self.assertTrue(location_checks, f"real _send_check did not emit LocationChecks: {sends}")
        self.assertIn(location_name, self.ctx._pending_checks_mgr.pending)

        await deliver(self.ctx, {
            "cmd": "RoomUpdate",
            "checked_locations": [location_id],
        })
        # Let the goal task scheduled by on_package finish.
        for _ in range(10):
            await asyncio.sleep(0)

        self.assertIn(location_id, self.ctx.checked_locations)
        self.assertNotIn(location_name, self.ctx._pending_checks_mgr.pending)

    async def test_real_deathlink_packet_sets_pending_death(self):
        await deliver(self.ctx, connected_packet(slot_data={"death_link": 1}))
        self.ctx.death_link = True
        await deliver(self.ctx, {
            "cmd": "Bounced",
            "tags": ["DeathLink"],
            "data": {"time": 42, "source": "Other", "cause": "fell"},
        })
        self.assertTrue(self.ctx._dl_pending_death)


class ProductionMutationProofTests(unittest.TestCase):
    """Temporarily mutate real B3Client.shutdown, prove the order test fails, restore."""

    @classmethod
    def setUpClass(cls) -> None:
        _require_archipelago()

    def _run_order_test(self) -> subprocess.CompletedProcess:
        env = os.environ.copy()
        env["ARCHIPELAGO_ROOT"] = os.environ["ARCHIPELAGO_ROOT"]
        env["SKIP_REQUIREMENTS_UPDATE"] = "1"
        return subprocess.run(
            [
                sys.executable, "-m", "unittest",
                "tests.test_real_context_harness.RealB3ContextShutdownTests."
                "test_real_shutdown_stops_producer_then_flushes_then_calls_parent",
            ],
            cwd=str(WORLD_ROOT),
            env=env,
            capture_output=True,
            text=True,
        )

    def _mutate_and_expect_failure(self, mutated: str) -> None:
        original = CLIENT_SOURCE.read_text(encoding="utf-8")
        self.assertIn(SHUTDOWN_PAIR, original)
        try:
            CLIENT_SOURCE.write_text(original.replace(SHUTDOWN_PAIR, mutated, 1), encoding="utf-8")
            result = self._run_order_test()
            self.assertNotEqual(
                result.returncode, 0,
                "mutated production shutdown should fail the order test\n"
                f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}",
            )
        finally:
            CLIENT_SOURCE.write_text(original, encoding="utf-8")
        restored = CLIENT_SOURCE.read_text(encoding="utf-8")
        self.assertEqual(restored, original)

    def test_removing_real_flush_fails_order_test(self):
        baseline = self._run_order_test()
        self.assertEqual(
            baseline.returncode, 0,
            f"baseline order test failed\n{baseline.stdout}\n{baseline.stderr}",
        )
        self._mutate_and_expect_failure(
            "        await self._await_producer_stop()\n"
            "        await super().shutdown()\n"
        )

    def test_moving_real_flush_after_parent_fails_order_test(self):
        self._mutate_and_expect_failure(SWAPPED_PAIR)


if __name__ == "__main__":
    unittest.main()
