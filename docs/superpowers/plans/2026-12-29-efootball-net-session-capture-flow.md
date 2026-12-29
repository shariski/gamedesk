# eFootball Net Seamless Session and Capture Flow Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Keep packet capture alive across eFootball Net session splits and automatically prompt for macOS administrator permission once for each new game process.

**Architecture:** Move capture ownership from sessions to the game PID. `end_session()` stops closing the capture; discovery stops it when the game disappears or its PID changes, and `close()` stops it on app exit. Capture state tracks the PID and whether auto-start, admin prompt, or explicit disable applies. Auto flow tries direct capture, then raises one admin prompt on permission failure; session splits preserve all capture state.

**Tech Stack:** Python 3 stdlib monitor engine (`efootball_net/monitor.py`), existing `system.Capture` tcpdump wrapper, SwiftUI app reads status only, `unittest` tests.

**Spec:** `docs/superpowers/specs/2026-12-29-efootball-net-session-capture-flow-design.md`

## Global Constraints

- Keep the live PKTAP filter `pid=<pid> or epid=<pid>`; do not switch to `wine` / process-name filtering.
- No persistent privileged helper, stored password, BPF permission changes, payload capture, or savefiles.
- Only Apple `/usr/sbin/tcpdump` runs elevated; `-Z` still drops privileges to the user.
- All new UI, docs, and comments are in English.
- Do not regress mobile capture: `MobileMonitor` shares `Monitor.end_session()` / `close()`.
- Session-upload behavior (`close_session`, `record merge`, watcher) is unchanged.
- The worktree already contains uncommitted close-session work (including `monitor.py` `close_session` handling and its test). Keep and build on it; do not revert it. Stage only the files listed in each task.

## Review Focus

- Direct non-admin capture succeeds → no administrator prompt is raised.
- The administrator prompt is cancelled → no automatic retry loop, but clicking **Enable packet details…** retries.
- Packet details are explicitly disabled → auto-prompt stays suppressed across session splits, then resets for a new game PID.
- The game exits and later returns with a new PID → old capture stops, new session starts, and a fresh automatic prompt occurs once.
- App/mobile monitor closes → capture stops; ending a session alone does not stop capture.

---

### Task 1: Bind capture lifecycle to the game process, not the session

**Files:**
- Modify: `efootball_net/monitor.py`
- Test: `tests/test_efootball_net.py`
- Test: `tests/test_efootball_mobile.py`

**Interfaces:**
- Produces on `Monitor`: fields `capture_pid: int | None`, `capture_attempted: bool`, `capture_admin_requested: bool`, `capture_disabled: bool`.
- Produces behavior: `Monitor.end_session()` no longer calls `capture.stop()`; `Monitor.discover(now)` stops and resets capture state when the game disappears or its PID changes; `Monitor.close()` calls `capture.stop()`.
- Consumes: existing `self.capture.stop()` and `system.find_game`.

- [ ] **Step 1: Add failing lifecycle tests**

In `tests/test_efootball_net.py`:

Update `test_close_session_command_ends_current_session_and_starts_a_new_one` to set:
```python
monitor.capture_pid = game['pid']
monitor.capture_attempted = True
monitor.capture_admin_requested = True
monitor.capture_disabled = True
with patch.object(monitor.capture, 'stop') as stop:
    monitor.commands.put({'action': 'close_session'})
    monitor.handle_commands()
    stop.assert_not_called()
self.assertEqual(monitor.capture_pid, game['pid'])
self.assertTrue(monitor.capture_attempted)
self.assertTrue(monitor.capture_admin_requested)
self.assertTrue(monitor.capture_disabled)
monitor.close()
```

Add to `SystemBoundaryTests`:

```python
@patch('efootball_net.system.local_network', return_value={
    'interface': 'en0', 'gateway': '192.168.1.1', 'addresses': ['192.168.1.16']})
def test_discover_stops_and_resets_capture_when_game_changes_or_exits(self, _):
    with tempfile.TemporaryDirectory() as folder:
        monitor = Monitor(folder)
        old = {'pid': 123, 'name': 'eFootball.exe'}
        monitor.game = old
        monitor.new_session(old)
        monitor.capture_pid = 123
        monitor.capture_attempted = True
        monitor.capture_admin_requested = True
        monitor.capture_disabled = True
        new = {'pid': 456, 'name': 'eFootball.exe'}
        now = time.monotonic() + 10
        monitor.last_discovery = now - 10
        with patch.object(monitor.capture, 'stop') as stop, \
             patch('efootball_net.monitor.system.find_game', return_value=new):
            monitor.discover(now)
            stop.assert_called_once()
        self.assertEqual(monitor.game, new)
        self.assertEqual(monitor.session['game'], new)
        self.assertIsNone(monitor.capture_pid)
        self.assertFalse(monitor.capture_attempted)
        self.assertFalse(monitor.capture_admin_requested)
        self.assertFalse(monitor.capture_disabled)
        now += 10
        monitor.last_discovery = now - 10
        with patch.object(monitor.capture, 'stop') as stop, \
             patch('efootball_net.monitor.system.find_game', return_value=None):
            monitor.discover(now)
            stop.assert_called()
        self.assertIsNone(monitor.game)
        self.assertIsNone(monitor.session)
        monitor.close()

@patch('efootball_net.system.local_network', return_value={
    'interface': 'en0', 'gateway': '192.168.1.1', 'addresses': ['192.168.1.16']})
def test_close_stops_capture(self, _):
    with tempfile.TemporaryDirectory() as folder:
        monitor = Monitor(folder)
        with patch.object(monitor.capture, 'stop') as stop:
            monitor.close()
            stop.assert_called_once()
```

In `tests/test_efootball_mobile.py` `MobileSessionTests`, add:

```python
def test_ending_mobile_session_keeps_capture_and_close_stops_it(self):
    self.monitor.end_session()
    self.monitor.capture.stop.assert_not_called()
    self.monitor.close()
    self.monitor.capture.stop.assert_called()
```

- [ ] **Step 2: Run the failing tests**

Run: `python3 -m unittest discover -s tests -p 'test_efootball_net.py' -v`
Expected: FAIL — `end_session` still calls `capture.stop()`, capture fields are missing, and `discover` does not reset capture.

Run: `python3 -m unittest discover -s tests -p 'test_efootball_mobile.py' -v`
Expected: FAIL — `ending_mobile_session` sees `end_session` stop capture.

- [ ] **Step 3: Implement capture-to-game lifecycle in `efootball_net/monitor.py`**

In `Monitor.__init__` (near `self.capture = system.Capture(...)`), define the four state fields once:
```python
self.capture_pid = None
self.capture_attempted = False
self.capture_admin_requested = False
self.capture_disabled = False
```
Remove the old duplicate `self.capture_attempted = False` later in `__init__`.

In `end_session()`, remove `self.capture.stop()`. Keep all session file/state cleanup.

In `new_session()`, remove `self.capture_attempted = False`. Keep resetting per-session header counters (`packet_headers_seen`, `packet_headers_parsed`, `packet_headers_truncated`) and session/tracker state.

In `close()`, call `self.capture.stop()` immediately after `self.end_session()` and before saving the final status snapshot.

In `discover(now)`, when `game != self.game`, stop and reset capture only when the game disappears or the PID changes:
```python
if self.game and (not game or game['pid'] != self.game['pid']):
    self.capture.stop()
    self.capture_pid = None
    self.capture_attempted = False
    self.capture_admin_requested = False
    self.capture_disabled = False
```
Keep the existing `new_session` / `end_session` and `self.game = game` flow after it.

- [ ] **Step 4: Run the passing lifecycle tests**

Run: `python3 -m unittest discover -s tests -p 'test_efootball_net.py' -v`
Expected: PASS.

Run: `python3 -m unittest discover -s tests -p 'test_efootball_mobile.py' -v`
Expected: PASS.

- [ ] **Step 5: Commit Task 1**

```bash
git add efootball_net/monitor.py tests/test_efootball_net.py tests/test_efootball_mobile.py
git commit -m "Keep capture running across eFootball Net session splits"
```

---

### Task 2: Automatically request macOS capture permission per game PID

**Files:**
- Modify: `efootball_net/monitor.py`
- Test: `tests/test_efootball_net.py`
- Modify: `efootball_net/README.md`

**Interfaces:**
- Consumes Task 1 fields: `capture_pid`, `capture_attempted`, `capture_admin_requested`, `capture_disabled`.
- Produces module function `capture_permission_denied(error: str | None) -> bool` in `efootball_net/monitor.py`.
- Produces `Monitor.update_capture()` behavior: bind capture to current game PID, try direct capture once, then automatically start one admin capture when direct fails with a permission error.
- Produces command behavior: `capture` manually retries admin capture and clears disabled state; `capture_off` stops capture and disables auto-start for the current game PID.

- [ ] **Step 1: Add failing auto-permission tests**

Add this scripted fake at module scope in `tests/test_efootball_net.py`:

```python
class ScriptedCapture:
    def __init__(self, direct_succeeds=False):
        self.calls = []
        self.status = 'off'
        self.error = None
        self.direct_succeeds = direct_succeeds
        self.pending = None

    def start(self, pid, admin=False):
        if self.status in ('starting', 'running'):
            return
        self.calls.append((pid, admin))
        self.error = None
        self.status = 'starting'
        self.pending = admin

    def poll(self):
        if self.pending is None:
            return []
        admin = self.pending
        self.pending = None
        if not admin and self.direct_succeeds:
            self.status = 'running'
        elif admin:
            self.status = 'unavailable'
            self.error = 'Packet capture permission was canceled.'
        else:
            self.status = 'unavailable'
            self.error = 'tcpdump: BIOCSETIF: Operation not permitted'
        return []

    def stop(self):
        self.pending = None
        self.status = 'off'
        self.error = None
```

Add to `SystemBoundaryTests`:

```python
@patch('efootball_net.system.local_network', return_value={
    'interface': 'en0', 'gateway': '192.168.1.1', 'addresses': ['192.168.1.16']})
def test_new_game_auto_prompts_once_then_manual_retry(self, _):
    with tempfile.TemporaryDirectory() as folder:
        monitor = Monitor(folder)
        monitor.capture = ScriptedCapture()
        game = {'pid': 123, 'name': 'eFootball.exe'}
        monitor.game = game
        monitor.new_session(game)
        monitor.update_capture()
        self.assertEqual(monitor.capture.calls, [(123, False), (123, True)])
        self.assertTrue(monitor.capture_admin_requested)
        monitor.commands.put({'action': 'capture'})
        monitor.handle_commands()
        self.assertEqual(monitor.capture.calls, [(123, False), (123, True)])
        monitor.update_capture()
        self.assertEqual(monitor.capture.calls, [(123, False), (123, True)])
        monitor.commands.put({'action': 'capture'})
        monitor.handle_commands()
        self.assertEqual(monitor.capture.calls[-1], (123, True))
        self.assertEqual(len(monitor.capture.calls), 3)
        monitor.close()

@patch('efootball_net.system.local_network', return_value={
    'interface': 'en0', 'gateway': '192.168.1.1', 'addresses': ['192.168.1.16']})
def test_direct_capture_success_does_not_request_admin(self, _):
    with tempfile.TemporaryDirectory() as folder:
        monitor = Monitor(folder)
        monitor.capture = ScriptedCapture(direct_succeeds=True)
        game = {'pid': 123, 'name': 'eFootball.exe'}
        monitor.game = game
        monitor.new_session(game)
        monitor.update_capture()
        self.assertEqual(monitor.capture.calls, [(123, False)])
        self.assertEqual(monitor.capture.status, 'running')
        monitor.close()

@patch('efootball_net.system.local_network', return_value={
    'interface': 'en0', 'gateway': '192.168.1.1', 'addresses': ['192.168.1.16']})
def test_disabled_capture_survives_session_split_and_resets_for_new_game(self, _):
    with tempfile.TemporaryDirectory() as folder:
        monitor = Monitor(folder)
        monitor.capture = ScriptedCapture()
        game = {'pid': 123, 'name': 'eFootball.exe'}
        monitor.game = game
        monitor.new_session(game)
        monitor.commands.put({'action': 'capture_off'})
        monitor.handle_commands()
        self.assertTrue(monitor.capture_disabled)
        monitor.update_capture()
        self.assertEqual(monitor.capture.calls, [])
        monitor.commands.put({'action': 'close_session'})
        monitor.handle_commands()
        monitor.update_capture()
        self.assertEqual(monitor.capture.calls, [])
        new_game = {'pid': 456, 'name': 'eFootball.exe'}
        now = time.monotonic() + 10
        monitor.last_discovery = now - 10
        with patch('efootball_net.monitor.system.find_game', return_value=new_game):
            monitor.discover(now)
        monitor.update_capture()
        self.assertEqual(monitor.capture.calls, [(456, False), (456, True)])
        monitor.close()
```

- [ ] **Step 2: Run the failing auto-permission tests**

Run: `python3 -m unittest discover -s tests -p 'test_efootball_net.py' -v`
Expected: FAIL — auto admin prompt not implemented, `capture_off` does not set disabled, and admin prompt does not retry on manual command.

- [ ] **Step 3: Implement permission prompt and command state in `efootball_net/monitor.py`**

Add module-level helper near `save_json`:
```python
def capture_permission_denied(error):
    text = (error or '').lower()
    return 'permission' in text or 'permitted' in text
```
Use it in `snapshot()` in place of the inline `'permission' ... or 'permitted' ...` check so the friendly error stays identical.

Rewrite `Monitor.update_capture()` to:
1. Return if `self.game` is missing.
2. Compare current `self.game['pid']` to `self.capture_pid`; when different, stop any old capture (`self.capture.stop()`), set `self.capture_pid = pid`, and reset `capture_attempted`, `capture_admin_requested`, `capture_disabled` to `False`.
3. If `not self.capture_attempted and not self.capture_disabled`: set `capture_attempted = True` and call `self.capture.start(pid, admin=False)`.
4. Call `self.capture.poll()` and process returned lines as before (header counters + `parse_packet` + `tracker.observe`).
5. If `not self.capture_disabled and not self.capture_admin_requested and self.capture.status == 'unavailable' and capture_permission_denied(self.capture.error)`: set `capture_admin_requested = True` and call `self.capture.start(pid, admin=True)`.

In `handle_commands()`:
```python
elif action == 'capture' and self.game:
    pid = self.game['pid']
    if self.capture_pid != pid:
        self.capture.stop()
        self.capture_pid = pid
    self.capture_disabled = False
    self.capture_attempted = True
    self.capture_admin_requested = True
    self.capture.start(pid, admin=True)
    self.log('capture_requested')
elif action == 'capture_off':
    self.capture.stop()
    self.capture_attempted = True
    self.capture_disabled = True
```

- [ ] **Step 4: Run the passing auto-permission and lifecycle tests**

Run: `python3 -m unittest discover -s tests -p 'test_efootball_net.py' -v`
Expected: PASS.

Run: `python3 -m unittest discover -s tests -p 'test_efootball_mobile.py' -v`
Expected: PASS.

- [ ] **Step 5: Update eFootball Net documentation**

In `efootball_net/README.md` **Start** section (the paragraphs describing **Enable packet details…** and capture permission), replace the manual-only description with:
- when a game process is detected, the app automatically attempts packet-details capture; if macOS denies BPF access, it shows the administrator password prompt once for that game process;
- cancelling leaves basic statistics available without looping, and **Enable packet details…** retries; **Disable packet details** suppresses auto-prompt for that game PID;
- closing and starting a session while the game runs keeps capture running and asks for no new permission;
- quitting and reopening the game while the app stays open requires one new permission prompt for the new PID (no stored password, persistent helper, or BPF permission changes).

Keep the existing notes that permission is scoped to the current game process and that basic statistics remain available without capture.

- [ ] **Step 6: Run full verification**

Run:
```bash
python3 -m unittest discover -s tests -p 'test_efootball_net.py' -v
python3 -m unittest discover -s tests -p 'test_efootball_mobile.py' -v
python3 -m unittest discover -s tests -p 'test_session_upload.py' -v
```
Expected: all PASS.

- [ ] **Step 7: Commit Task 2**

```bash
git add efootball_net/monitor.py tests/test_efootball_net.py efootball_net/README.md
git commit -m "Auto-request packet capture permission for each new game process"
```
