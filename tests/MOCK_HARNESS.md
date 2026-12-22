# Mock PINE Test Harness (T-003)

This document describes the deterministic test harness for testing
B3Context, B3Client, and B3Interface without PCSX2.

## Overview

The mock infrastructure provides two main components:

1. **MockPine** (`mock_pine.py`) - Simulates the PINE protocol's memory
   read/write operations
2. **MockAPTransport** (`mock_ap_transport.py`) - Simulates Archipelago
   server network operations

## Usage

```python
from tests.mock_pine import MockPine, MockPineGH, MockPineBL
from tests.mock_ap_transport import MockAPTransport, MockAPConfig

# Create a mock PINE instance for Greatest Hits
pine = MockPineGH()
pine.connect()

# Pre-populate memory for test scenario
pine.set_memory(0x0046A5B0, 0x0108, size=2)  # Screen = world map

# Use it like real PINE
screen = pine.read16(0x0046A5B0)

# Verify operations
traces = pine.get_traces()
```

## MockPine Features

### Memory Operations
- `read8`, `read16`, `read32` - Little-endian memory reads
- `write8`, `write16`, `write32` - Little-endian memory writes
- `read32_many`, `write32_many` - Batched operations
- `set_memory` - Pre-populate memory without tracing

### Game Detection
- `get_game_crc()` - Returns configured CRC (GH or BL)
- `get_game_id()` - Returns configured game ID

### Tracing
- `get_traces()` - All operations as MemoryTrace objects
- `get_writes_to(address)` - Writes to specific address
- `get_reads_from(address)` - Reads from specific address

### Error Injection
- `inject_error_at(address)` - Make operations at address fail
- `inject_disconnect()` - Force a disconnect
- `config.fail_connect_count` - Number of connect() failures
- `config.disconnect_after_ops` - Auto-disconnect after N operations

### Hooks
- `set_read_hook(func)` - Custom read behavior
- `set_write_hook(func)` - Veto or modify writes

## MockAPTransport Features

### Connection
- `connect()` / `authenticate()` - Simulated server connection
- `disconnect()` - Disconnect from mock server

### Check Sending
- `send_check(location_name)` - Send a location check
- `get_send_journal()` - All sent messages
- `get_sent_checks()` - Location names of sent checks

### ACK Control
- `config.ack_delay_checks` - Checks that need manual ACK
- `config.ack_never_checks` - Checks that never ACK
- `ack_check(name)` - Manually ACK a delayed check
- `process_pending()` - Process ACKs and trigger callbacks

### Item Receiving
- `receive_item(item_name)` - Simulate receiving an item
- `trigger_deathlink(source, cause)` - Simulate incoming death

## Limitations vs Real PCSX2

The mock infrastructure has fundamental limitations compared to actual
PCSX2 emulation:

### 1. No MIPS Code Execution
Caves are written to memory but never executed. In real PCSX2, the game
jumps to the cave code and runs it. With MockPine, the bytes are stored
but nothing interprets them as MIPS instructions.

**Impact**: Cannot test that caves actually change game behavior. Can
only verify that cave bytes are written correctly.

### 2. No Automatic Screen Transitions
Memory changes do not trigger game state transitions. In real PCSX2,
winning a fight changes the screen address. With MockPine, tests must
manually set the screen.

**Impact**: Tests must simulate screen transitions explicitly. Cannot
test reactive behavior that depends on game-driven transitions.

### 3. Instantaneous Memory Changes
Real PCSX2 has timing where reads might see stale data or writes might
not be visible for a few frames. MockPine changes are always instant.

**Impact**: Race conditions or timing-sensitive bugs cannot be caught.

### 4. No Save State Interaction
MockPine memory is volatile and independent. Real PCSX2 save states
capture and restore memory.

**Impact**: Cannot test save/load behavior or persistence.

### 5. No Game Logic
The mock doesn't understand game rules. It doesn't know that buying a
capsule should deduct Zenie or that winning a fight should award EXP.

**Impact**: Game logic must be tested by verifying the client writes
correct values, not by observing game reactions.

## T-004 Fixtures

The harness prepares fixtures for T-004 scenarios:

| Scenario | Function | Description |
|----------|----------|-------------|
| Loss/Dedup | `create_loss_dedup_scenario()` | Duplicate check detection |
| Late ACK | `create_late_ack_scenario()` | Delayed server confirmation |
| Transient Failure | `create_transient_failure_scenario()` | Shutdown flush behavior |
| DeathLink | `create_deathlink_scenario()` | Incoming death handling |
| Shop | `create_shop_scenario()` | Shop interaction testing |

## Real client tests

`tests/test_real_context_harness.py` imports the production `B3Context`,
`B3Interface`, and `pcsx2_sync_task` from the installed apworld. It needs
`ARCHIPELAGO_ROOT` set to the pinned 0.6.8 checkout. The Archipelago CI job
runs this module and treats a skip as a failure of that job.

Those tests call the real shutdown path, the real PINE interface, and
`CommonClient.process_server_cmd`. The mutation proof edits `B3Client.py`
for the duration of one subprocess, checks that the shutdown-order test
fails, then restores the file.

## T-004 real-client regressions

`tests/test_real_client_regressions.py` reuses the same real-client harness.
It covers PINE/AP reconnect, offline and quarantined checks, ACK identity,
shutdown with a blocked producer, shop purchase, DeathLink, and GH/BL CRC
address selection. Shutdown waits until `pcsx2_sync_task` has actually
finished before the final flush.

## Running Tests

```bash
# Run mock harness tests
python3 -m unittest tests.test_mock_pine_harness -v

# Run all offline tests
python3 -m unittest tests.test_pending_checks tests.test_historical_ids \
  tests.test_seed_contract tests.test_client_progress \
  tests.test_mock_pine_harness -v

# Real client paths (pinned Archipelago 0.6.8)
ARCHIPELAGO_ROOT=/path/to/Archipelago-0.6.8 \
  python3 -m unittest tests.test_real_context_harness \
  tests.test_real_client_regressions -v
```
