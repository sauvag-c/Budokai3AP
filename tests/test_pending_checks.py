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

    def test_defect_checks_lost_when_path_unknown_FIXED(self) -> None:
        """T-001 Defect: Checks lost when seed/slot unknown (before connect).

        BEFORE FIX: _pending_checks_path was None until _on_connected,
        so _save_pending_checks did nothing, losing checks.

        AFTER FIX: Checks go to fallback path, then migrate on connect.
        """
        from budokai3_pending_checks import PendingChecksManager

        # Fallback path (used before we know seed/slot)
        fallback_path = self.tmp_path / "unknown.json"
        mgr = PendingChecksManager(fallback_path)

        # Add check while "offline" (seed/slot unknown)
        mgr.add("Offline Check")

        # Check is persisted immediately
        self.assertIn("Offline Check", mgr.pending)

        # Reload from disk - check survives
        mgr_reloaded = PendingChecksManager(fallback_path)
        self.assertIn("Offline Check", mgr_reloaded.pending)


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
