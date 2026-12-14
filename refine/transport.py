"""One socket worker; editor callbacks are serialized on the editor thread."""
import queue
import select
import threading

from .protocol import CAPABILITIES, EDITOR_FOCUS, Connection, Rejected, discover, identifier, PROTOCOL, MAX_SEQUENCE
from .validation import ConformanceError
from .shortcuts import LEGACY_KEYS


class Transport:
    def __init__(self, store, dispatch, callback):
        self.store = store
        self.dispatch = dispatch
        self.callback = callback
        self.stop_event = threading.Event()
        self.active = threading.Event()
        self.active.set()
        self.outbox = queue.Queue(maxsize=16)
        self.connection = None
        self.run_id = identifier()
        self.epoch = None
        self.generation = 0
        self.thread = threading.Thread(target=self._run, name='Refine Sublime', daemon=True)

    def start(self):
        self.thread.start()

    def send(self, command, command_id=None):
        try:
            self.outbox.put_nowait((command, command_id))
            return True
        except queue.Full:
            self.disconnect()
            return False

    def disconnect(self):
        connection = self.connection
        if connection:
            connection.close()

    def pause(self):
        self.active.clear()
        if self.connection:
            self.send(None)

    def resume(self):
        self.active.set()

    def stop(self):
        self.stop_event.set()
        self.active.set()

    def _notify(self, kind, payload):
        done = threading.Event()
        generation = self.generation
        def deliver():
            try:
                if not self.stop_event.is_set() and generation == self.generation:
                    self.callback(kind, payload)
            finally:
                done.set()
        self.dispatch(deliver)
        while not done.wait(0.1):
            if self.stop_event.is_set():
                return

    def _run(self):
        delay = 1
        while not self.stop_event.is_set():
            self.active.wait()
            if self.stop_event.is_set():
                return
            try:
                disconnected_message = 'Refine disconnected — reconnecting'
                descriptor = discover(self.store)
                if self.epoch != descriptor['serverEpoch']:
                    self.run_id = identifier()
                    self.epoch = descriptor['serverEpoch']
                hello = {'type': 'hello', 'protocol': PROTOCOL,
                         'client': {'id': 'refine-sublime', 'version': '0.2.0', 'host': 'sublime'},
                         'hostCapabilities': {'interceptableSuggestionActionKeys': list(LEGACY_KEYS)},
                         'runId': self.run_id, 'capabilities': CAPABILITIES}
                connection = Connection(self.store, descriptor, hello)
                self.connection = connection
                self.generation += 1
                self._notify('connected', connection.welcome)
                if EDITOR_FOCUS not in connection.capabilities:
                    delay = 1
                while True:
                    for _ in range(16):
                        try:
                            command, command_id = self.outbox.get_nowait()
                        except queue.Empty:
                            break
                        if command is None:
                            raise EOFError('Idle editor')
                        for item in command if isinstance(command, list) else [command]:
                            connection.send(item, command_id)
                    if self.stop_event.is_set():
                        break
                    readable, _, _ = select.select([connection.socket], [], [], 0.05)
                    if readable:
                        envelope = connection.receive()
                        self._notify('frame', envelope)
                        event = envelope['event']
                        if event['type'] == 'checkFocus' and event['phase'] == 'granted':
                            delay = 1
                        if (event['type'] == 'fault' and event['fatal']) or connection.event_sequence > MAX_SEQUENCE:
                            break
                if self.stop_event.is_set():
                    connection.send({'type': 'closeDocument'})
            except Rejected as error:
                if error.message['recovery'] == 'newRun':
                    self.run_id = identifier()
                disconnected_message = 'Refine: ' + error.message['reason']
            except ConformanceError:
                disconnected_message = 'Refine: incompatible or invalid protocol; use a compatible app/plugin pair'
            except (OSError, EOFError, ValueError, RecursionError):
                disconnected_message = 'Refine unavailable — open Refine for Mac'
            finally:
                if self.connection:
                    self.connection.close()
                    self.connection = None
                while True:
                    try:
                        self.outbox.get_nowait()
                    except queue.Empty:
                        break
            if not self.stop_event.is_set():
                self._notify('disconnected', disconnected_message)
                if self.active.is_set():
                    self.stop_event.wait(delay)
                    delay = min(delay * 2, 15)
                else:
                    delay = 1
