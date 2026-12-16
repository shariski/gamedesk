"""Optional, asynchronous bridge to the installed local video recorder."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import time
import uuid


ACTIVE = ('starting', 'recording', 'stopping')


def read_json(path):
    try:
        data = json.loads(path.read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_json(path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(data) + '\n')
    temporary.chmod(0o600)
    temporary.replace(path)


def configure(directory, enabled):
    save_json(Path(directory) / 'video-recording.json', {'enabled': bool(enabled)})


class VideoRecorder:
    def __init__(self, directory):
        self.settings = Path(directory) / 'video-recording.json'
        self.state_path = Path(directory) / 'video-recording-state.json'
        self.command = Path.home() / '.local/bin/gamedesk'
        self.session = None
        self.capture_state = Path.home() / '.config/gamedesk/recording-state.json'
        self.suppressed_state = self.capture_state.with_name('recording-suppressed.json')
        previous = read_json(self.state_path)
        identifier = previous.get('recording_id', '')
        self.owned = identifier if (isinstance(identifier, str) and len(identifier) == 32 and
                                     all(c in '0123456789abcdef' for c in identifier)) else None
        self.owned_activity = previous.get('activity')
        # After a monitor crash, close only our previous capture before accepting
        # new traffic. Its saved ID never authorizes stopping a manual capture.
        self.cleanup = bool(self.owned)
        self.enabled = read_json(self.settings).get('enabled') is True
        self.attempted = None
        self.future = None
        self.operation = None
        self.phase = 'waiting' if self.enabled else 'off'
        self.error = None
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='video-recording')
        self.last_poll = 0
        self.retry_at = 0
        self.recovery = None
        self.recovery_attempts = 0

    def persist(self):
        save_json(self.state_path, {'recording_id': self.owned, 'activity': self.owned_activity})

    def run(self, operation, identifier, resume_of=None):
        if not self.command.is_file():
            raise RuntimeError('The local video recorder is not installed (~/.local/bin/gamedesk).')
        command = [str(self.command), 'record', '_network', operation, identifier]
        if operation == 'start' and resume_of:
            command += ['--resume-of', resume_of]
        if operation == 'start' and self.session:
            command += ['--session', self.session]
        result = subprocess.run(command,
                                stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                timeout=60 if operation == 'start' else 40)
        if result.returncode:
            raise RuntimeError(result.stderr.strip()[-1000:] or 'The video recorder command failed.')
        state = json.loads(result.stdout)
        if not isinstance(state, dict):
            raise ValueError('Invalid video recorder response.')
        return state

    def submit(self, operation, resume_of=None):
        self.operation = operation
        self.phase = 'starting' if operation == 'start' else 'stopping'
        arguments = (operation, self.owned, resume_of) if resume_of else (operation, self.owned)
        self.future = self.executor.submit(self.run, *arguments)

    def complete(self):
        if self.future is None or not self.future.done():
            return
        try:
            state = self.future.result()
            if self.operation == 'start':
                if state.get('id') == self.owned and state.get('phase') in ACTIVE:
                    self.phase = 'recording'
                else:
                    self.owned = self.owned_activity = None
                    self.phase = 'external' if state.get('phase') in ACTIVE else 'stopped'
            elif state.get('id') == self.owned and state.get('phase') in ACTIVE:
                raise RuntimeError('The video recorder is still closing its file.')
            else:
                self.owned = self.owned_activity = None
                self.cleanup = False
                self.phase = 'error' if self.error else ('waiting' if self.enabled else 'off')
            self.persist()
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            self.error = str(error)
            self.phase = 'error'
            self.cleanup = True
            self.retry_at = time.monotonic() + (15 if self.operation == 'stop' else 0)
        finally:
            self.future = None

    def tick(self, session_id, activity, *, force=False):
        now = time.monotonic()
        if not force and now - self.last_poll < 1:
            return
        self.last_poll = now
        self.session = session_id
        self.enabled = read_json(self.settings).get('enabled') is True
        desired = f"{session_id}:{activity['id']}" if self.enabled and activity and session_id else None
        self.complete()
        if self.future is not None:
            return
        if self.owned and (self.cleanup or desired != self.owned_activity):
            if now >= self.retry_at:
                self.submit('stop')
            return
        if self.owned:
            state = read_json(self.capture_state)
            if state.get('id') != self.owned or state.get('phase') not in ACTIVE:
                ours = state.get('id') == self.owned
                self.error = (state.get('capture_error') or state.get('error')) if ours else None
                self.phase = 'error' if self.error else 'stopped'
                manual_stop = read_json(self.suppressed_state).get('recording_id') == self.owned
                # Retry only an established stream that failed unexpectedly.
                # Manual stop, storage/duration limits and startup errors keep
                # the one-attempt policy for this activity.
                if (ours and state.get('capture_started') and state.get('stop_reason') == 'capture_error'
                        and not manual_stop and self.recovery_attempts < 3):
                    self.recovery_attempts += 1
                    self.recovery = {'activity': desired, 'previous_id': self.owned, 'at': now + 3}
                    self.phase = 'recovering'
                self.owned = self.owned_activity = None
                self.persist()
            return
        if desired is None:
            self.attempted = None
            self.recovery = None
            self.recovery_attempts = 0
            if not self.error:
                self.phase = 'waiting' if self.enabled else 'off'
        elif desired != self.attempted or (self.recovery and now >= self.recovery['at']):
            resume_of = None
            if desired != self.attempted:
                self.recovery_attempts = 0
            elif self.recovery and self.recovery['activity'] == desired:
                resume_of = self.recovery['previous_id']
            self.recovery = None
            self.attempted = self.owned_activity = desired
            self.owned = uuid.uuid4().hex
            self.error = None
            self.cleanup = False
            self.persist()  # Retain ownership even if the monitor dies during start.
            self.submit('start', resume_of)

    def snapshot(self):
        return {'enabled': self.enabled, 'phase': self.phase,
                'recording_id': self.owned, 'session': self.session, 'error': self.error,
                'recovery_attempts': self.recovery_attempts}

    def close(self):
        try:
            if self.owned:
                # Serialized behind any in-flight start; quitting during startup
                # must not leave a detached recording running.
                state = self.executor.submit(self.run, 'stop', self.owned).result()
                if state.get('id') == self.owned and state.get('phase') in ACTIVE:
                    raise RuntimeError('The video recorder is still closing its file.')
                self.owned = self.owned_activity = None
                self.persist()
            self.phase = 'off'
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            self.error = str(error)
            self.phase = 'error'
        finally:
            self.executor.shutdown(wait=True, cancel_futures=True)
