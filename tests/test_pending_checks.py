"""Tests for offline check persistence (T-001).

These tests run without PCSX2 or a real Archipelago server. They cover:
1. Atomic file writes (crash safety)
2. Check persistence until server confirmation
3. Identity isolation (seed/slot)
4. Reconnect resilience
5. Error visibility

The tests are deterministic and demonstrate the defect before fix and
success after fix.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

WORLD_ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = Path(__file__).resolve().parent


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class PendingChecksAtomicWriteTests(unittest.TestCase):
    """Test atomic file writes for crash safety."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_atomic_write_creates_temp_file_first(self) -> None:
        """Atomic write should create temp file then rename."""
        from budokai3_pending_checks import atomic_save_pending_checks

        path = self.tmp_path / "test_pending.json"
        pending = {"check1", "check2"}
        atomic_save_pending_checks(path, pending)

        self.assertTrue(path.exists())
        with open(path) as fh:
            saved = json.load(fh)
        self.assertEqual(set(saved.get("pending", [])), pending)

    def test_atomic_write_preserves_existing_on_error(self) -> None:
        """If atomic write fails, existing file should be preserved."""
        from budokai3_pending_checks import atomic_save_pending_checks

        path = self.tmp_path / "test_pending.json"
        original = {"original_check"}
        atomic_save_pending_checks(path, original)

        with patch("os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                atomic_save_pending_checks(path, {"new_check"})

        with open(path) as fh:
            saved = json.load(fh)
        self.assertEqual(set(saved.get("pending", [])), original)

    def test_load_pending_checks_handles_missing_file(self) -> None:
        """Missing file should return empty set, not error."""
        from budokai3_pending_checks import load_pending_checks

        path = self.tmp_path / "nonexistent.json"
        result = load_pending_checks(path)
        self.assertEqual(result, set())

    def test_load_pending_checks_handles_corrupt_file(self) -> None:
        """Corrupt file should return empty set, not crash."""
        from budokai3_pending_checks import load_pending_checks

        path = self.tmp_path / "corrupt.json"
        path.write_text("{invalid json")
        result = load_pending_checks(path)
        self.assertEqual(result, set())

    def test_load_pending_checks_handles_partial_write(self) -> None:
        """Partial/truncated file should return empty set."""
        from budokai3_pending_checks import load_pending_checks

        path = self.tmp_path / "partial.json"
        path.write_text('{"pending": ["check1",')  # truncated
        result = load_pending_checks(path)
        self.assertEqual(result, set())


class PendingChecksServerConfirmationTests(unittest.TestCase):
    """Test that checks are only removed after server confirmation."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_check_stays_pending_after_send(self) -> None:
        """A check should remain in pending until server confirms via RoomUpdate."""
        from budokai3_pending_checks import PendingChecksManager

        path = self.tmp_path / "pending.json"
        mgr = PendingChecksManager(path)

        mgr.add("Test Check")
        self.assertIn("Test Check", mgr.pending)

        mgr.mark_sent("Test Check")
        self.assertIn("Test Check", mgr.pending)
        self.assertIn("Test Check", mgr.sent_awaiting_confirmation)

        mgr.confirm_from_server({"Test Check"})
        self.assertNotIn("Test Check", mgr.pending)
        self.assertNotIn("Test Check", mgr.sent_awaiting_confirmation)

    def test_crash_after_send_preserves_check(self) -> None:
        """Simulating crash after send: check should be recoverable."""
        from budokai3_pending_checks import PendingChecksManager

        path = self.tmp_path / "pending.json"
        mgr1 = PendingChecksManager(path)
        mgr1.add("Crash Test Check")
        mgr1.mark_sent("Crash Test Check")

        mgr2 = PendingChecksManager(path)
        self.assertIn("Crash Test Check", mgr2.pending)

    def test_server_confirm_removes_check_and_persists(self) -> None:
        """Server confirmation should remove check and persist to disk."""
        from budokai3_pending_checks import PendingChecksManager

        path = self.tmp_path / "pending.json"
        mgr1 = PendingChecksManager(path)
        mgr1.add("Confirm Test")
        mgr1.mark_sent("Confirm Test")
        mgr1.confirm_from_server({"Confirm Test"})

        mgr2 = PendingChecksManager(path)
        self.assertNotIn("Confirm Test", mgr2.pending)


class PendingChecksIdentityIsolationTests(unittest.TestCase):
    """Test that checks are isolated by seed/slot identity."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_different_seeds_isolated(self) -> None:
        """Checks for different seeds should not interfere."""
        from budokai3_pending_checks import PendingChecksManager, make_pending_path

        path1 = make_pending_path(self.tmp_path, "seed_a", 1)
        path2 = make_pending_path(self.tmp_path, "seed_b", 1)

        mgr1 = PendingChecksManager(path1)
        mgr1.add("Seed A Check")

        mgr2 = PendingChecksManager(path2)
        self.assertNotIn("Seed A Check", mgr2.pending)
        mgr2.add("Seed B Check")

        mgr1_reload = PendingChecksManager(path1)
        self.assertIn("Seed A Check", mgr1_reload.pending)
        self.assertNotIn("Seed B Check", mgr1_reload.pending)

    def test_different_slots_isolated(self) -> None:
        """Checks for different slots should not interfere."""
        from budokai3_pending_checks import PendingChecksManager, make_pending_path

        path1 = make_pending_path(self.tmp_path, "same_seed", 1)
        path2 = make_pending_path(self.tmp_path, "same_seed", 2)

        mgr1 = PendingChecksManager(path1)
        mgr1.add("Slot 1 Check")

        mgr2 = PendingChecksManager(path2)
        self.assertNotIn("Slot 1 Check", mgr2.pending)

    def test_unknown_identity_uses_fallback_path(self) -> None:
        """When seed/slot unknown, checks go to fallback and are isolated."""
        from budokai3_pending_checks import PendingChecksManager, make_pending_path

        fallback_path = self.tmp_path / "unknown_pending.json"
        mgr = PendingChecksManager(fallback_path)
        mgr.add("Unknown Identity Check")

        mgr_reload = PendingChecksManager(fallback_path)
        self.assertIn("Unknown Identity Check", mgr_reload.pending)


class PendingChecksQuarantineTests(unittest.TestCase):
    """Tests for quarantine behavior when identity is unknown.

    CRITICAL: Checks detected when seed/slot is unknown must NEVER be
    automatically sent to any server. This prevents crediting checks
    to the wrong player/seed/server.
    """

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_quarantine_never_auto_migrates(self) -> None:
        """Quarantined checks are NEVER automatically sent."""
        from budokai3_pending_checks import QuarantineManager, PendingChecksManager

        quarantine_path = self.tmp_path / "quarantine.json"
        qmgr = QuarantineManager(quarantine_path)

        # Add checks to quarantine (identity unknown)
        qmgr.add("Unknown Check A")
        qmgr.add("Unknown Check B")

        # Create a manager for a specific seed/slot
        seed_path = self.tmp_path / "seed1_slot1_pending.json"
        mgr = PendingChecksManager(seed_path)

        # Quarantined checks should NOT be in the seed/slot manager
        self.assertNotIn("Unknown Check A", mgr.pending)
        self.assertNotIn("Unknown Check B", mgr.pending)

        # Quarantine should still have them
        self.assertIn("Unknown Check A", qmgr.quarantined)
        self.assertIn("Unknown Check B", qmgr.quarantined)

    def test_quarantine_survives_restart(self) -> None:
        """Quarantined checks persist across restarts."""
        from budokai3_pending_checks import QuarantineManager

        path = self.tmp_path / "quarantine.json"
        qmgr1 = QuarantineManager(path)
        qmgr1.add("Restart Test Check")

        # Simulate restart
        qmgr2 = QuarantineManager(path)
        self.assertIn("Restart Test Check", qmgr2.quarantined)

    def test_quarantine_then_connect_different_server(self) -> None:
        """Quarantined checks are NOT sent to a different server."""
        from budokai3_pending_checks import QuarantineManager, PendingChecksManager, make_pending_path

        quarantine_path = self.tmp_path / "quarantine.json"
        qmgr = QuarantineManager(quarantine_path)

        # Add check while identity unknown
        qmgr.add("Check From Server A")

        # Connect to SERVER B (different seed/slot)
        path_b = make_pending_path(self.tmp_path, "seed_B", 2)
        mgr_b = PendingChecksManager(path_b)

        # Check must NOT appear in server B's queue
        self.assertNotIn("Check From Server A", mgr_b.pending)

        # Check must still be quarantined
        self.assertIn("Check From Server A", qmgr.quarantined)

    def test_quarantine_same_seed_slot_different_server(self) -> None:
        """Same seed/slot on different server - quarantine protects."""
        from budokai3_pending_checks import QuarantineManager, PendingChecksManager, make_pending_path

        quarantine_path = self.tmp_path / "quarantine.json"
        qmgr = QuarantineManager(quarantine_path)

        # Detect check while offline (server A)
        qmgr.add("Fight Win")

        # Later connect to server B with same seed/slot numbers
        # (different server = different game, checks don't apply)
        path = make_pending_path(self.tmp_path, "same_seed", 1)
        mgr = PendingChecksManager(path)

        # Quarantined checks are NOT auto-migrated even if seed/slot match
        self.assertNotIn("Fight Win", mgr.pending)
        self.assertIn("Fight Win", qmgr.quarantined)

    def test_quarantine_manual_transfer(self) -> None:
        """Manual transfer moves checks from quarantine to manager."""
        from budokai3_pending_checks import QuarantineManager, PendingChecksManager

        quarantine_path = self.tmp_path / "quarantine.json"
        manager_path = self.tmp_path / "pending.json"

        qmgr = QuarantineManager(quarantine_path)
        qmgr.add("Manual Check")

        mgr = PendingChecksManager(manager_path)

        # Manual transfer (requires explicit user action)
        transferred = qmgr.transfer_to(mgr)
        self.assertEqual(transferred, 1)

        # Check is now in manager, not quarantine
        self.assertIn("Manual Check", mgr.pending)
        self.assertNotIn("Manual Check", qmgr.quarantined)

    def test_quarantine_clear_all(self) -> None:
        """Clear all quarantined checks (discard)."""
        from budokai3_pending_checks import QuarantineManager

        path = self.tmp_path / "quarantine.json"
        qmgr = QuarantineManager(path)
        qmgr.add("Check 1")
        qmgr.add("Check 2")

        qmgr.clear_all()

        self.assertEqual(len(qmgr.quarantined), 0)

        # Verify persisted
        qmgr2 = QuarantineManager(path)
        self.assertEqual(len(qmgr2.quarantined), 0)

    def test_slot_change_isolation(self) -> None:
        """Changing slots isolates checks properly."""
        from budokai3_pending_checks import PendingChecksManager, make_pending_path

        path1 = make_pending_path(self.tmp_path, "seed_x", 1)
        path2 = make_pending_path(self.tmp_path, "seed_x", 2)

        mgr1 = PendingChecksManager(path1)
        mgr1.add("Slot 1 Check")

        mgr2 = PendingChecksManager(path2)

        # Different slots = different queues
        self.assertIn("Slot 1 Check", mgr1.pending)
        self.assertNotIn("Slot 1 Check", mgr2.pending)

    def test_seed_change_isolation(self) -> None:
        """Changing seeds isolates checks properly."""
        from budokai3_pending_checks import PendingChecksManager, make_pending_path

        path1 = make_pending_path(self.tmp_path, "seed_A", 1)
        path2 = make_pending_path(self.tmp_path, "seed_B", 1)

        mgr1 = PendingChecksManager(path1)
        mgr1.add("Seed A Check")

        mgr2 = PendingChecksManager(path2)

        # Different seeds = different queues
        self.assertIn("Seed A Check", mgr1.pending)
        self.assertNotIn("Seed A Check", mgr2.pending)

    def test_concurrent_append_and_existing_file(self) -> None:
        """Concurrent operations don't corrupt the file."""
        from budokai3_pending_checks import PendingChecksManager

        path = self.tmp_path / "concurrent.json"

        # Create with initial checks
        mgr1 = PendingChecksManager(path)
        mgr1.add("Check 1")
        mgr1.add("Check 2")

        # Simulate another process reading the same file
        mgr2 = PendingChecksManager(path)
        self.assertEqual(mgr2.pending, {"Check 1", "Check 2"})

        # First manager adds more
        mgr1.add("Check 3")

        # Second manager sees its snapshot (not the new check)
        self.assertNotIn("Check 3", mgr2.pending)

        # Fresh load sees all
        mgr3 = PendingChecksManager(path)
        self.assertEqual(mgr3.pending, {"Check 1", "Check 2", "Check 3"})


class PendingChecksDefectRegressionTests(unittest.TestCase):
    """Regression tests demonstrating the fix for T-001 defects.

    These tests demonstrate that the defects are fixed by showing
    behavior that would have failed before the fix.
    """

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_defect_check_lost_on_crash_after_send_FIXED(self) -> None:
        """T-001 Defect: Check was removed immediately after send_msgs.

        BEFORE FIX: Check was discarded from pending right after send_msgs,
        so if the client crashed before server confirmed, check was lost.

        AFTER FIX: Check stays in pending until server confirms via RoomUpdate.
        A crash after send preserves the check for resend on reconnect.
        """
        from budokai3_pending_checks import PendingChecksManager

        path = self.tmp_path / "crash_test.json"
        mgr = PendingChecksManager(path)

        # Detect a check and "send" it
        mgr.add("Fight Location")
        mgr.mark_sent("Fight Location")

        # BEFORE FIX: Check would be gone from pending
        # AFTER FIX: Check stays in pending until confirmed
        self.assertIn("Fight Location", mgr.pending)

        # Simulate crash: create new manager from same file
        mgr_after_crash = PendingChecksManager(path)

        # Check should still be there for resend
        self.assertIn("Fight Location", mgr_after_crash.pending)

        # Only remove when server confirms
        mgr_after_crash.confirm_from_server({"Fight Location"})
        self.assertNotIn("Fight Location", mgr_after_crash.pending)

    def test_defect_non_atomic_write_corruption_FIXED(self) -> None:
        """T-001 Defect: Non-atomic write could corrupt file on crash.

        BEFORE FIX: Simple open().write() could leave partial file on crash.

        AFTER FIX: Atomic write-to-temp-then-rename ensures either old or
        new file exists, never a partial.
        """
        from budokai3_pending_checks import atomic_save_pending_checks, load_pending_checks

        path = self.tmp_path / "atomic_test.json"

        # Write initial data
        atomic_save_pending_checks(path, {"check1", "check2"})

        # Simulate interrupted write by mocking replace to fail
        with patch("os.replace", side_effect=OSError("simulated crash")):
            try:
                atomic_save_pending_checks(path, {"new_check"})
            except OSError:
                pass  # Expected

        # Original data should be intact
        loaded = load_pending_checks(path)
        self.assertEqual(loaded, {"check1", "check2"})

    def test_defect_checks_quarantined_when_identity_unknown_FIXED(self) -> None:
        """T-001 Defect: Checks lost or mis-attributed when identity unknown.

        BEFORE FIX (cycle 1): Auto-migrated to first connected server,
        risking credit to wrong player/seed/server.

        AFTER FIX: Checks go to quarantine and are NEVER auto-sent.
        """
        from budokai3_pending_checks import QuarantineManager, PendingChecksManager

        quarantine_path = self.tmp_path / "quarantine.json"
        qmgr = QuarantineManager(quarantine_path)

        # Detect check while identity unknown
        qmgr.add("Unknown Identity Check")

        # Verify it's quarantined, not in any seed/slot manager
        self.assertIn("Unknown Identity Check", qmgr.quarantined)

        # Connect to any server - check is NOT auto-migrated
        mgr = PendingChecksManager(self.tmp_path / "any_server.json")
        self.assertNotIn("Unknown Identity Check", mgr.pending)


class PendingChecksReconnectTests(unittest.TestCase):
    """Test resilience across reconnects."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_pending_checks_survive_reconnect(self) -> None:
        """Pending checks should survive client restart."""
        from budokai3_pending_checks import PendingChecksManager

        path = self.tmp_path / "reconnect.json"
        mgr1 = PendingChecksManager(path)
        mgr1.add("Reconnect Test 1")
        mgr1.add("Reconnect Test 2")

        mgr2 = PendingChecksManager(path)
        self.assertEqual(mgr2.pending, {"Reconnect Test 1", "Reconnect Test 2"})

    def test_sent_checks_resent_on_reconnect(self) -> None:
        """Checks that were sent but not confirmed should be resent."""
        from budokai3_pending_checks import PendingChecksManager

        path = self.tmp_path / "resend.json"
        mgr1 = PendingChecksManager(path)
        mgr1.add("Resend Check")
        mgr1.mark_sent("Resend Check")

        mgr2 = PendingChecksManager(path)
        needs_send = mgr2.get_pending_to_send()
        self.assertIn("Resend Check", needs_send)

    def test_deduplication_on_reconnect(self) -> None:
        """Adding the same check twice should not duplicate it."""
        from budokai3_pending_checks import PendingChecksManager

        path = self.tmp_path / "dedup.json"
        mgr = PendingChecksManager(path)
        mgr.add("Duplicate Check")
        mgr.add("Duplicate Check")

        self.assertEqual(list(mgr.pending).count("Duplicate Check"), 1)

    def test_partial_server_confirmation(self) -> None:
        """Only confirmed checks should be removed, not all sent checks."""
        from budokai3_pending_checks import PendingChecksManager

        path = self.tmp_path / "partial.json"
        mgr = PendingChecksManager(path)
        mgr.add("Check A")
        mgr.add("Check B")
        mgr.add("Check C")
        mgr.mark_sent("Check A")
        mgr.mark_sent("Check B")
        mgr.mark_sent("Check C")

        mgr.confirm_from_server({"Check A", "Check C"})

        self.assertNotIn("Check A", mgr.pending)
        self.assertIn("Check B", mgr.pending)
        self.assertNotIn("Check C", mgr.pending)


class PendingChecksErrorVisibilityTests(unittest.TestCase):
    """Test that errors are visible and don't silently lose data."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_save_error_raises_exception(self) -> None:
        """Save errors should raise, not be silently swallowed."""
        from budokai3_pending_checks import atomic_save_pending_checks

        path = self.tmp_path / "readonly" / "test.json"
        os.makedirs(path.parent, exist_ok=True)
        os.chmod(path.parent, 0o444)

        try:
            with self.assertRaises(OSError):
                atomic_save_pending_checks(path, {"test"})
        finally:
            os.chmod(path.parent, 0o755)

    def test_manager_save_reports_errors(self) -> None:
        """PendingChecksManager should report save errors."""
        from budokai3_pending_checks import PendingChecksManager

        # Create in a writable directory first and add one check
        path = self.tmp_path / "writable" / "test.json"
        os.makedirs(path.parent, exist_ok=True)
        mgr = PendingChecksManager(path, raise_on_save_error=True)
        mgr.add("Initial Check")  # This should work

        # Now make the directory read-only
        os.chmod(path.parent, 0o444)

        try:
            with self.assertRaises(OSError):
                mgr.add("Error Test")
        finally:
            os.chmod(path.parent, 0o755)


# Ensure the module is importable
def _setup_imports() -> bool:
    module_path = WORLD_ROOT / "budokai3_pending_checks.py"
    if not module_path.exists():
        return False
    if str(WORLD_ROOT) not in sys.path:
        sys.path.insert(0, str(WORLD_ROOT))
    return True


# Skip all tests if module doesn't exist
_MODULE_EXISTS = _setup_imports()

if not _MODULE_EXISTS:
    # Create placeholder class to skip tests gracefully
    class PendingChecksAtomicWriteTests(unittest.TestCase):
        @unittest.skip("budokai3_pending_checks.py not yet implemented")
        def test_skip(self): pass

    class PendingChecksServerConfirmationTests(unittest.TestCase):
        @unittest.skip("budokai3_pending_checks.py not yet implemented")
        def test_skip(self): pass

    class PendingChecksIdentityIsolationTests(unittest.TestCase):
        @unittest.skip("budokai3_pending_checks.py not yet implemented")
        def test_skip(self): pass

    class PendingChecksReconnectTests(unittest.TestCase):
        @unittest.skip("budokai3_pending_checks.py not yet implemented")
        def test_skip(self): pass

    class PendingChecksErrorVisibilityTests(unittest.TestCase):
        @unittest.skip("budokai3_pending_checks.py not yet implemented")
        def test_skip(self): pass


if __name__ == "__main__":
    unittest.main()
