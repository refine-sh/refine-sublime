"""Editor-owned state. Every method runs on Sublime's main thread."""
import sublime
from copy import deepcopy
from dataclasses import dataclass
from html import escape
import json
from typing import Optional

from .document import Document
from .protocol import EDITOR_FOCUS, identifier
from .transport import Transport
from .validation import ConformanceError
from .presentation import card
from .shortcuts import (STANDALONE, Shortcuts, QuickActivation,
                        normalize_sublime_key, parse_user_keymap_keys)
from .modifier_bridge import ModifierBridge
from .colors import FALLBACK_SCOPES, scopes_for, fill_scope

REGION_KEYS = ('refine.grammar', 'refine.fluency', 'refine.mixed', 'refine.active', 'refine.tip')


@dataclass(frozen=True)
class Claim:
    visit_id: str
    revision: str


@dataclass(frozen=True)
class Confirmation(Claim):
    challenge_id: str


@dataclass(frozen=True)
class Grant:
    visit_id: str
    grant_id: str


@dataclass(frozen=True)
class DocumentAck:
    command_id: str
    revision: str
    command: str


@dataclass
class ManualCheck:
    request: dict
    editor_visit: object
    reservation: Optional[str] = None
    submitted: Optional[str] = None
    check_id: Optional[str] = None


@dataclass
class Palette:
    revision: str
    selection: tuple
    targets: dict
    command: Optional[str] = None


def is_widget(view):
    return bool(view.settings().get('is_widget') or getattr(view, 'element', lambda: None)())


def is_enabled(view):
    override = view.settings().get('refine_enabled')
    if override is not None:
        return override is not False
    load_settings = getattr(sublime, 'load_settings', None)
    if load_settings:
        settings = load_settings('Refine.sublime-settings')
        if settings is not None:
            return settings.get('refine_enabled', True) is not False
    return True


def syntax_for(view):
    if is_widget(view) or not is_enabled(view):
        return None
    if view.match_selector(0, 'text.html.markdown'):
        return 'markdownDocumentHardLineBreaks'
    if view.match_selector(0, 'text.plain'):
        return 'plainText'
    return None


class Session:
    def __init__(self, view, store, transport_factory=Transport):
        self.view = view
        self.document = Document()
        self.transport = transport_factory(store, lambda fn: sublime.set_timeout(fn, 0), self.receive)
        self.connected = False
        self.closed = False
        self.content = None
        self.color_scopes = FALLBACK_SCOPES
        self.capabilities = []
        self.shortcuts = None
        self.activation = QuickActivation()
        self.check_id = None
        self.input_epoch = 0
        self.has_focus = True
        self.editor_visit = object()
        self.modifier_input_blocks = set()
        self.modifier_bridge = ModifierBridge(self)
        self.open_suggestion = None
        self.popup_owner = None
        self.palette = None
        self.explanation = ''
        self.explanation_attribution = None
        self.feedback = {}
        self.actions = {}
        self.receipts = {}
        self.awaiting_receipts = {}
        self.pending_check = None
        self.visit = None
        self.waiting = None
        self.idle = False
        self.monitor_started = False
        self.retired_checks = set()
        self.retired_requests = set()
        self.pending_apply = None
        self.applying = False
        self.serial = 0
        self.attention_serial = 0
        self.sent_revision = None
        self.status = 'Refine: connecting…'
        self.refresh()
        self.view.set_status('refine', self.status)
        self.transport.start()

    def refresh(self, force=False):
        if self.closed or not self.view.is_valid():
            return False
        syntax = syntax_for(self.view)
        if not syntax:
            return False
        text = self.view.substr(sublime.Region(0, self.view.size()))
        changed = self.document.observe(text, syntax, self.view.change_count(), force)
        if changed:
            self.palette = None
            self.retired_checks.clear()
            self.retired_requests.clear()
            self.check_id = None
            self.clear_presentation()
            if self.pending_check and self.pending_check.request['revision'] != self.document.snapshot['revision']:
                self.cancel_check()
        return changed

    @property
    def requires_focus(self):
        return EDITOR_FOCUS in self.capabilities

    def editor_focused(self):
        if self.closed or not self.has_focus or not self.view.is_valid() or not syntax_for(self.view):
            return False
        window = self.view.window()
        panel = window.active_panel() if window else None
        return bool(window and window == sublime.active_window() and window.active_view() == self.view
                    and (not panel or panel.startswith('output.')) and 'overlay' not in self.modifier_input_blocks
                    and not self.view.is_auto_complete_visible()
                    and (not self.view.is_popup_visible() or self.open_suggestion))

    def current_grant(self):
        if isinstance(self.visit, Grant) and self.editor_focused():
            return self.visit.grant_id
        return None

    def set_focus(self, focused):
        if not focused:
            self.editor_visit = object()
            if 'overlay' not in self.modifier_input_blocks:
                self.palette = None
        self.has_focus = focused
        self.input_epoch += 1
        self.modifier_bridge.invalidate()
        if not focused:
            self.activation.cancel()
            self.render_activation()
        elif self.content and self.view.change_count() == self.document.stamp:
            self.update_activation()
            self.render()
        self.reconcile_focus()

    def monitor_focus(self):
        if self.closed:
            return
        self.reconcile_focus()
        sublime.set_timeout(self.monitor_focus, 250)

    def reconcile_focus(self):
        if not self.requires_focus or self.closed:
            return
        if not self.editor_focused():
            if not self.idle and 'overlay' not in self.modifier_input_blocks:
                self.palette = None
            if self.visit or self.pending_check or self.content:
                self.release()
            if not self.applying and not self.awaiting_receipts and not self.idle:
                self.pause_display()
                self.idle = True
                self.connected = False
                self.transport.pause()
        elif self.idle:
            self.idle = False
            self.transport.resume()
            if self.palette and not self.palette.command:
                self.expire_palette()
        elif self.connected and not self.visit and not self.waiting and not self.applying:
            self.sync()

    def release(self):
        visit = self.visit
        self.visit = None
        self.pending_check = None
        if visit:
            self.send({'type': 'editorFocus', 'phase': 'release', 'visitId': visit.visit_id})
        if self.applying or self.awaiting_receipts:
            self.pause_display()

    def pause_display(self, status='Refine: paused — focus the document editor to check writing'):
        self.clear_presentation()
        self.actions.clear()
        self.check_id = None
        self.status = status
        self.view.set_status('refine', self.status)

    def cancel_check(self):
        pending = self.pending_check
        self.pending_check = None
        if pending and pending.reservation and self.visit:
            self.send({'type': 'editorFocus', 'phase': 'withdraw', 'visitId': self.visit.visit_id,
                       'reservedCommandId': pending.reservation})

    def selection_matches(self):
        selection = self.pending_check.request.get('intent', {}).get('selection')
        if not selection:
            return True
        ranges = self.view.sel()
        return (len(ranges) == 1 and self.view.change_count() == self.document.stamp
                and selection['range'] == self.document.coordinates.range(ranges[0].begin(), ranges[0].end()))

    def focus_event(self, event):
        visit = self.visit
        if not visit or visit.visit_id != event['visitId']:
            return
        phase = event['phase']
        pending = self.pending_check
        if phase in ('interrupted', 'revoked'):
            if isinstance(visit, Grant) and event.get('grantId', visit.grant_id) != visit.grant_id:
                return
            if phase == 'revoked':
                self.palette = None
                self.visit = Claim(visit.visit_id, self.sent_revision)
                if pending and (pending.submitted or pending.reservation):
                    self.pending_check = None
                self.pause_display()
                return
            request_id, check_id = event.get('requestId'), event.get('checkId')
            if request_id:
                self.retired_requests.add(request_id)
                if pending and request_id == pending.submitted and not check_id:
                    check_id = pending.check_id
            if check_id:
                self.retired_checks.add(check_id)
            matches = pending and ((request_id and request_id in (pending.submitted, pending.reservation))
                                  or (check_id and check_id == pending.check_id))
            if matches:
                self.pending_check = None
            if check_id and check_id == self.check_id:
                self.pause_display('Refine: check interrupted')
            elif matches:
                if self.content:
                    self.render()
                else:
                    self.status = 'Refine: check interrupted'
                    self.view.set_status('refine', self.status)
            return
        if not self.editor_focused():
            self.reconcile_focus()
            return
        self.refresh()
        revision = self.document.snapshot['revision']
        if self.waiting or revision != self.sent_revision:
            self.sync()
            return
        if event['revision'] != revision:
            return
        if phase == 'challenge':
            confirmation = Confirmation(visit.visit_id, revision, event['challengeId'])
            if visit == confirmation:
                return
            command = {'type': 'editorFocus', 'phase': 'confirm', 'visitId': visit.visit_id,
                       'revision': revision, 'challengeId': event['challengeId']}
            if not isinstance(visit, Grant):
                self.visit = confirmation
                if self.pending_check and self.selection_matches():
                    self.pending_check.reservation = identifier()
                    command['reservedCommandId'] = self.pending_check.reservation
            self.send(command, identifier())
        elif phase == 'granted' and isinstance(visit, Confirmation) and visit.revision == revision:
            self.visit = Grant(visit.visit_id, event['grantId'])
            self.submit_check()

    def clear_presentation(self):
        self.input_epoch += 1
        self.modifier_bridge.invalidate()
        self.activation.cancel()
        self.shortcuts = None
        for key in REGION_KEYS:
            self.view.erase_regions(key)
        self.content = None
        if self.open_suggestion:
            self.view.hide_popup()
        self.open_suggestion = None
        self.explanation = ''
        self.explanation_attribution = None
        self.feedback.clear()
        # Apply requests can still arrive for a stale revision: reject them explicitly.
        self.actions = {key: value for key, value in self.actions.items() if value[0] == 'apply'}

    def close(self):
        self.palette = None
        if self.requires_focus and self.visit:
            self.release()
        self.closed = True
        self.modifier_bridge.stop()
        self.clear_presentation()
        self.view.erase_status('refine')
        self.transport.stop()

    def attach_view(self, view):
        if self.view.id() != view.id():
            self.palette = None
            if self.requires_focus:
                self.set_focus(False)
            for key in REGION_KEYS:
                self.view.erase_regions(key)
            if self.open_suggestion:
                self.view.hide_popup()
            self.open_suggestion = None
            self.view.erase_status('refine')
            self.view = view
            self.view.set_status('refine', self.status)
        self.modified()
        if self.content:
            self.render()

    def modified(self):
        if self.applying or self.closed:
            return
        try:
            self.refresh()
        except (ValueError, UnicodeError):
            self.close()
            self.view.set_status('refine', 'Refine: buffer exceeds 1 MiB or contains invalid Unicode')
            return
        self.serial += 1
        serial = self.serial
        def publish():
            if not self.closed and serial == self.serial:
                self.sync()
        # Coalesce source observation; checking/debounce policy belongs to Refine.
        sublime.set_timeout(publish, 150)

    def send(self, command, command_id=None):
        if self.connected and self.transport.send(command, command_id):
            return True
        self.connected = False
        return False

    def sync(self, resumed=False):
        if not self.connected or self.closed or self.waiting:
            return
        if self.requires_focus and not self.editor_focused() and not self.awaiting_receipts:
            self.reconcile_focus()
            return
        self.refresh()
        snapshot = self.document.snapshot
        if self.sent_revision != snapshot['revision']:
            command_type = 'replaceDocument' if self.sent_revision is not None or resumed else 'openDocument'
            command_id = identifier()
            if not self.send({'type': command_type, 'snapshot': snapshot}, command_id):
                return
            self.sent_revision = snapshot['revision']
            if self.requires_focus:
                ack = DocumentAck(command_id, self.sent_revision, command_type)
                self.waiting = ack
                def timeout():
                    if self.connected and not self.closed and self.waiting == ack:
                        self.transport.disconnect()
                sublime.set_timeout(timeout, 5000)
                return
        if self.requires_focus and not self.editor_focused():
            return
        self.attention()
        if self.requires_focus and not isinstance(self.visit, Grant):
            if not self.visit or self.visit.revision != self.sent_revision:
                self.visit = Claim(self.visit.visit_id if self.visit else identifier(), self.sent_revision)
                self.send({'type': 'editorFocus', 'phase': 'claim', 'visitId': self.visit.visit_id,
                           'revision': self.sent_revision})
            return
        self.submit_check()

    def submit_check(self):
        pending = self.pending_check
        if not pending or pending.submitted or pending.request['revision'] != self.sent_revision:
            return
        command = pending.request
        if self.requires_focus:
            grant_id = self.current_grant()
            if not grant_id or self.waiting:
                return
            if not self.selection_matches():
                self.cancel_check()
                return
            command = dict(command, grantId=grant_id)
        command_id = pending.reservation or identifier()
        if self.send(command, command_id):
            pending.reservation = None
            pending.submitted = command_id
            self.status = 'Refine: checking…'
            self.view.set_status('refine', self.status)

    def attention(self):
        if not self.connected or not self.document.snapshot:
            return
        if self.requires_focus and (self.waiting or not self.editor_focused()
                                    or self.sent_revision != self.document.snapshot['revision']):
            return
        if self.view.change_count() != self.document.stamp:
            return
        coords = self.document.coordinates
        visible = self.view.visible_region()
        selections = self.view.sel()
        attention = {'sourceId': 'document', 'visibleRanges': []}
        if not visible.empty():
            attention['visibleRanges'] = [coords.range(visible.begin(), visible.end())]
        if selections:
            attention['caretOffset'] = coords.offsets[selections[0].b]
        self.send({'type': 'updateAttention', 'revision': self.document.snapshot['revision'], 'attention': attention})

    def selection_modified(self):
        if self.palette and self.palette.selection != self.selection_signature():
            self.palette = None
        if self.requires_focus and self.pending_check and not self.pending_check.submitted and not self.selection_matches():
            self.cancel_check()
        self.input_epoch += 1
        self.update_activation(explicit=True)
        if self.content and self.view.change_count() == self.document.stamp:
            self.render()
        else:
            self.render_activation()
        self.attention_serial += 1
        serial = self.attention_serial
        sublime.set_timeout(lambda: self.attention() if not self.closed and serial == self.attention_serial else None, 100)

    def check(self):
        self.palette = None
        if self.requires_focus and not self.editor_focused():
            self.reconcile_focus()
            return
        self.refresh()
        self.cancel_check()
        request = {'type': 'requestCheck', 'revision': self.document.snapshot['revision']}
        selections = self.view.sel()
        if len(selections) == 1 and not selections[0].empty():
            selection = selections[0]
            request['intent'] = {'selection': {'sourceId': 'document',
                'range': self.document.coordinates.range(selection.begin(), selection.end())}}
        elif len(selections) > 1:
            sublime.status_message('Refine: select one range, or clear selections to check the document')
            return
        self.pending_check = ManualCheck(request, self.editor_visit)
        self.sync()

    def receive(self, kind, payload):
        if self.closed:
            return
        try:
            if kind == 'connected':
                capabilities = payload.get('capabilities', [])
                if self.requires_focus and EDITOR_FOCUS not in capabilities:
                    raise ConformanceError('handshake', 'Refine dropped editor focus on reconnect')
                self.connected = True
                self.capabilities = capabilities
                self.visit = None
                self.waiting = None
                self.idle = False
                self.sent_revision = None
                self.refresh()
                if self.requires_focus and self.pending_check and self.pending_check.editor_visit is not self.editor_visit:
                    self.pending_check = None
                if self.requires_focus and not self.monitor_started:
                    self.monitor_started = True
                    sublime.set_timeout(self.monitor_focus, 250)
                if not payload['runResumed']:
                    self.receipts.clear()
                    self.awaiting_receipts.clear()
                    self.actions.clear()
                else:
                    if self.awaiting_receipts and not self.send([
                            {'type': 'completeApply', 'transactionId': tx, 'outcome': self.receipts[tx]}
                            for tx in self.awaiting_receipts.values()]):
                        return
                self.status = 'Refine: connected'
                self.view.set_status('refine', self.status)
                self.sync(resumed=payload['runResumed'])
                self.modifier_bridge.start()
            elif kind == 'disconnected':
                if self.connected:
                    self.palette = None
                self.connected = False
                self.modifier_bridge.stop()
                self.waiting = None
                self.visit = None
                self.retired_checks.clear()
                self.retired_requests.clear()
                if self.pending_check:
                    if self.requires_focus and (self.pending_check.submitted or not self.editor_focused()):
                        self.pending_check = None
                    else:
                        self.pending_check = ManualCheck(self.pending_check.request, self.pending_check.editor_visit)
                self.sent_revision = None
                self.clear_presentation()
                self.actions.clear()
                if self.requires_focus and not self.editor_focused():
                    self.pause_display()
                    self.reconcile_focus()
                else:
                    self.status = payload
                    self.view.set_status('refine', payload)
            elif kind == 'frame':
                self.event(payload['event'], payload.get('causeCommandId'))
            elif kind == 'event':
                self.event(payload)
        except (ConformanceError, ValueError, KeyError, IndexError, UnicodeError):
            self.connected = False
            self.clear_presentation()
            self.view.set_status('refine', 'Refine: invalid or stale server data; reconnecting')
            self.transport.disconnect()

    def event(self, event, cause=None):
        kind = event['type']
        if kind == 'documentAccepted':
            if self.waiting and cause in (None, self.waiting.command_id) and event['revision'] == self.waiting.revision:
                self.waiting = None
                self.sync()
        elif kind == 'checkFocus':
            self.focus_event(event)
        elif kind in ('modifierShortcutAvailability', 'modifierShortcutPressed'):
            self.modifier_bridge.receive(event)
        elif kind == 'presentationContentReplaced':
            if self.requires_focus and (not event.get('grantId') or self.current_grant() != event['grantId']
                                        or event['checkId'] in self.retired_checks or cause in self.retired_requests):
                return
            if (self.requires_focus and self.content and self.check_id == event['checkId']
                    and event['content']['status'] == 'pending' and self.content['status'] != 'pending'):
                return
            self.refresh()
            content = event['content']
            if content['documentRevision'] != self.document.snapshot['revision']:
                return
            ids = set()
            for suggestion in content['suggestions']:
                if suggestion['sourceId'] != 'document' or suggestion['id'] in ids:
                    raise ValueError('Invalid suggestion identity')
                ids.add(suggestion['id'])
                for span in [suggestion['activationRange']] + suggestion['highlightRanges']:
                    self.document.coordinates.region(span)
            self.input_epoch += 1
            self.modifier_bridge.invalidate()
            if self.requires_focus and self.check_id and self.check_id != event['checkId']:
                self.retired_checks.add(self.check_id)
            self.check_id = event['checkId']
            self.content = content
            self.shortcuts = Shortcuts(content['interaction']['quickApply'], self.capabilities,
                                       native_monitor_available=self.modifier_bridge.monitor_available,
                                       bound_keys=self.bound_shortcut_keys())
            self.update_activation()
            if self.requires_focus:
                pending = self.pending_check
                if pending and cause and cause == pending.submitted:
                    if pending.check_id and pending.check_id != self.check_id:
                        raise ValueError('Request bound to multiple checks')
                    pending.check_id = self.check_id
                if pending and pending.check_id == self.check_id and content['status'] in ('complete', 'unavailable', 'closed'):
                    self.pending_check = None
            elif content['status'] in ('checking', 'complete', 'unavailable'):
                self.pending_check = None
            self.render()
            self.resume_palette()
        elif kind == 'applyRequested':
            transaction = event['transactionId']
            if transaction in self.receipts:
                self.send({'type': 'completeApply', 'transactionId': transaction, 'outcome': self.receipts[transaction]})
                return
            self.awaiting_receipts[event['actionId']] = transaction
            action = self.actions.pop(event['actionId'], None)
            if self.requires_focus and (not self.current_grant() or not action):
                self.refresh()
                self.finish_apply(transaction, {'status': 'rejected', 'reason': 'staleRevision',
                                               'snapshot': self.document.snapshot})
                return
            if not action or action[0] != 'apply' or action[1] != event['request']['expectedRevision']:
                self.finish_apply(transaction, {'status': 'unavailable'})
                return
            self.pending_apply = event
            # Only this command owns a valid Edit token. No source travels in command args.
            self.view.run_command('refine_commit', {'transaction': transaction})
            if self.pending_apply:
                self.pending_apply = None
                self.finish_apply(transaction, {'status': 'unavailable'})
            outcome = self.receipts.get(transaction, {})
            if outcome.get('status') == 'applied':
                self.set_feedback(action, 'success', 'Suggestion applied.')
            else:
                self.set_feedback(action, 'error', 'Could not apply this suggestion. Check writing again.')
                if self.open_suggestion == action[2]:
                    self.show(action[2], update=True)
        elif kind == 'explanationReplaced':
            action = self.actions.get(event['actionId'])
            if not action or action[0] != 'explain' or not self.content or action[1] != self.content['documentRevision']:
                return
            update = event['update']
            terminal = update['status'] in ('completed', 'stale', 'unavailable')
            if terminal:
                self.actions.pop(event['actionId'], None)
                state = 'success' if update['status'] == 'completed' else 'error'
                self.set_feedback(action, state, '' if state == 'success' else
                                  'Explanation unavailable. Try again.' if update['status'] == 'unavailable' else
                                  'This suggestion is stale. Check writing again.')
            if action[2] != self.open_suggestion:
                return
            if update['status'] == 'started':
                self.explanation_attribution = update['attribution']
            if 'text' in update:
                self.explanation = update['text']
            elif update['status'] == 'started':
                self.explanation = 'Explaining…'
            elif update['status'] in ('stale', 'unavailable') and self.explanation == 'Explaining…':
                self.explanation = ''
            self.show(self.open_suggestion, update=True)
        elif kind in ('actionCompleted', 'actionRejected'):
            if self.awaiting_receipts.pop(event['actionId'], None) and self.requires_focus:
                self.reconcile_focus()
            action = self.actions.pop(event['actionId'], None)
            if action:
                if kind == 'actionCompleted':
                    self.set_feedback(action, 'success', {'report': 'Report sent.', 'dismiss': 'Suggestion dismissed.',
                                                         'apply': 'Suggestion applied.'}.get(action[0], ''))
                else:
                    reasons = {'stale': 'This suggestion is stale. Check writing again.',
                               'disconnected': 'Refine disconnected. Reconnect and try again.',
                               'engineUnavailable': 'Refine could not complete this action. Try again.'}
                    self.set_feedback(action, 'error', reasons.get(event['reason'], 'Action unavailable. Try again.'))
                if self.open_suggestion == action[2]:
                    if kind == 'actionRejected' and action[0] == 'explain' and self.explanation == 'Explaining…':
                        self.explanation = ''
                    self.show(action[2], update=True)
        elif kind == 'resyncRequired':
            if self.requires_focus:
                if not self.waiting or cause not in (None, self.waiting.command_id):
                    return
                if event['reason'] == 'documentNotOpen' and self.waiting.command == 'replaceDocument':
                    self.waiting = None
                    self.sent_revision = None
                    self.sync()
                    return
                raise ValueError('Authoritative snapshot rejected')
            self.refresh(force=True)
            self.sent_revision = None if event['reason'] == 'documentNotOpen' else 'resync'
            self.sync()
        elif kind == 'fault':
            self.clear_presentation()
            self.view.set_status('refine', 'Refine: ' + event['code'])
            if event['fatal']:
                self.connected = False

    def render(self):
        content = self.content
        highlight = content['appearance']['highlight']
        self.color_scopes = scopes_for(self.view, highlight)
        self.render_activation()
        progress = content.get('progress')
        if progress:
            self.status = 'Refine: {}/{}'.format(progress['completedUnitCount'], progress['totalUnitCount'])
        elif content['status'] == 'complete':
            self.status = 'Refine: {} suggestion(s){}'.format(len(content['suggestions']), ' · selection' if content['coverage'] == 'partial' else '')
        elif content['status'] == 'unavailable':
            self.status = 'Refine: ' + content['unavailableReason']
        else:
            self.status = 'Refine: ' + content['status']
        if self.shortcuts and self.shortcuts.messages:
            self.status += ' · ' + ' '.join(self.shortcuts.messages)
        elif self.shortcuts and self.shortcuts.keys['apply'] and self.activation.active and content['interaction']['quickApply']['activationStyle'] == 'showTipAndHighlight':
            self.status += ' · ' + self.shortcuts.labels['apply'] + ' to apply'
        self.view.set_status('refine', self.status)
        if self.open_suggestion:
            if self.suggestion(self.open_suggestion):
                self.show(self.open_suggestion, update=True)
            else:
                self.view.hide_popup()
                self.open_suggestion = None

    def render_marks(self, highlighted_id=None):
        if not self.content or self.view.change_count() != self.document.stamp:
            for kind in self.color_scopes:
                self.view.erase_regions('refine.' + kind)
            return
        style = self.content['appearance']['highlight']['style']
        flags = sublime.DRAW_NO_OUTLINE
        if style != 'highlight':
            flags |= sublime.DRAW_NO_FILL
            flags |= {'dashedUnderline': sublime.DRAW_STIPPLED_UNDERLINE,
                      'wavyUnderline': sublime.DRAW_SQUIGGLY_UNDERLINE}.get(style, sublime.DRAW_SOLID_UNDERLINE)
        for kind, scope in self.color_scopes.items():
            if style == 'highlight':
                scope = fill_scope(scope)
            regions = [sublime.Region(*self.document.coordinates.region(span))
                       for suggestion in self.content['suggestions']
                       if suggestion['kind'] == kind and suggestion['id'] != highlighted_id
                       for span in suggestion['highlightRanges']]
            self.view.add_regions('refine.' + kind, regions, scope, '', flags | sublime.DRAW_EMPTY)

    def render_activation(self):
        self.modifier_bridge.poll(render=False)
        for key in ('refine.active', 'refine.tip'):
            self.view.erase_regions(key)
        visible = (self.connected and self.has_focus and not self.open_suggestion
                   and self.view.change_count() == self.document.stamp)
        suggestion = self.suggestion(self.activation.active) if visible else None
        self.render_marks(suggestion['id'] if suggestion else None)
        if not suggestion:
            return
        regions = [sublime.Region(*self.document.coordinates.region(span))
                   for span in suggestion['highlightRanges']]
        self.view.add_regions('refine.active', regions, fill_scope(self.color_scopes[suggestion['kind']]), '',
                              sublime.DRAW_NO_OUTLINE | sublime.DRAW_EMPTY)
        if self.content['interaction']['quickApply']['activationStyle'] != 'showTipAndHighlight':
            return
        if self.shortcuts.messages:
            tip = ' '.join(self.shortcuts.messages)
        elif self.shortcuts.pending:
            return
        else:
            parts = []
            if self.shortcuts.keys['apply']:
                parts.append('{} to apply'.format(self.shortcuts.labels['apply']))
            if self.shortcuts.keys['dismiss']:
                parts.append('{} to cancel'.format(self.shortcuts.labels['dismiss']))
            if not parts:
                return
            tip = ' · '.join(parts)
        end = self.document.coordinates.region(suggestion['activationRange'])[1]
        self.view.add_regions('refine.tip', [sublime.Region(end)], '', '', 0,
                              annotations=['<body>' + escape(tip) + '</body>'])

    def suggestion(self, suggestion_id):
        if not self.content:
            return None
        return next((s for s in self.content['suggestions'] if s['id'] == suggestion_id), None)

    def at(self, point):
        if not self.content:
            return None
        for suggestion in self.content['suggestions']:
            start, end = self.document.coordinates.region(suggestion['activationRange'])
            if start <= point < end or start == end == point:
                return suggestion['id']
        return None

    def show_clicked_suggestion(self):
        # A click opens immediately without changing keyboard Quick Apply behavior.
        selections = self.view.sel()
        if (self.closed or not self.connected or not self.has_focus or not self.content
                or len(selections) != 1 or not selections[0].empty()
                or self.view.is_auto_complete_visible()
                or (self.view.is_popup_visible() and not self.open_suggestion)):
            return
        self.show()

    def show(self, suggestion_id=None, update=False, hover=False):
        self.refresh()
        if suggestion_id is None and self.defer_palette('show'):
            return
        if suggestion_id is None and self.view.sel():
            suggestion_id = self.at(self.view.sel()[0].b)
        suggestion = self.suggestion(suggestion_id)
        if not suggestion:
            return
        same_popup = (self.open_suggestion == suggestion_id and self.view.is_popup_visible()
                      and (not self.requires_focus or self.popup_owner == (self.visit, self.check_id, suggestion)))
        if not same_popup and self.view.is_popup_visible():
            # Sublime invokes the previous on_hide when replacing a popup.
            # Finish that lifecycle before assigning the new suggestion owner.
            self.view.hide_popup()
        if self.open_suggestion != suggestion_id:
            self.explanation = ''
            self.explanation_attribution = None
            self.input_epoch += 1
        self.open_suggestion = suggestion_id
        self.activation.cancel()
        self.render_activation()
        html = card(suggestion, self.content, self.explanation, self.shortcuts,
                    self.feedback.get(suggestion_id, {}), self.explanation_attribution)
        if same_popup:
            self.view.update_popup(html)
        else:
            revision = self.content['documentRevision']
            owner = (self.visit, self.check_id, deepcopy(suggestion))
            self.popup_owner = owner
            def navigate(action):
                if self.popup_owner is owner and self.open_suggestion == suggestion_id:
                    self.action(action, suggestion_id, revision)
            self.view.show_popup(html, location=self.document.coordinates.region(suggestion['activationRange'])[0],
                flags=sublime.HIDE_ON_MOUSE_MOVE_AWAY if hover else 0,
                max_width=560, max_height=480,
                on_navigate=navigate,
                on_hide=lambda: self.popup_hidden(owner))

    def popup_hidden(self, owner):
        if self.popup_owner is not owner:
            return
        self.popup_owner = None
        self.input_epoch += 1
        self.open_suggestion = None
        self.modifier_bridge.poll(render=False)

    def action(self, kind, suggestion_id=None, revision=None):
        self.refresh()
        if suggestion_id is None and revision is None and self.defer_palette(kind):
            return
        if not self.connected or not self.content or (self.requires_focus and not self.current_grant()):
            return
        if revision and revision != self.content['documentRevision']:
            return
        suggestion_id = suggestion_id or self.open_suggestion or (self.at(self.view.sel()[0].b) if self.view.sel() else None)
        suggestion = self.suggestion(suggestion_id)
        if not self.can_act(kind, suggestion):
            return
        if kind == 'explain':
            self.show(suggestion_id)
            self.explanation = 'Explaining…'
            self.explanation_attribution = None
            self.show(suggestion_id, update=True)
        action_id = identifier()
        revision = self.content['documentRevision']
        self.actions[action_id] = (kind, revision, suggestion_id)
        self.set_feedback(self.actions[action_id], 'busy', '')
        command = {'type': 'performAction', 'actionId': action_id, 'kind': kind,
                   'suggestion': {'id': suggestion_id, 'documentRevision': revision}}
        if self.requires_focus:
            command['grantId'] = self.visit.grant_id
        if not self.send(command):
            action = self.actions.pop(action_id, None)
            self.set_feedback(action, 'error', 'Refine disconnected. Reconnect and try again.')
            if kind == 'explain':
                self.explanation = ''
        if self.open_suggestion == suggestion_id:
            self.show(suggestion_id, update=True)

    def set_feedback(self, action, state, message):
        if not action or not self.content or action[1] != self.content['documentRevision']:
            return
        self.feedback.setdefault(action[2], {})[action[0]] = {'state': state, 'message': message}

    def update_activation(self, explicit=False):
        if not self.content or self.view.change_count() != self.document.stamp:
            self.activation.cancel()
            return
        selections = self.view.sel()
        selection = None
        if len(selections) == 1:
            region = selections[0]
            offsets = self.document.coordinates.offsets
            selection = (offsets[region.a], offsets[region.b])
        self.activation.update(self.content, self.check_id, selection,
                               card=bool(self.open_suggestion), explicit=explicit)

    def can_act(self, kind, suggestion):
        if not suggestion or kind not in suggestion['availableActions']:
            return False
        if any(a[0] == kind and (kind == 'apply' or a[2] == suggestion['id']) for a in self.actions.values()):
            return False
        feedback = self.feedback.get(suggestion['id'], {}).get(kind, {})
        return kind != 'report' or feedback.get('state') != 'success'

    def selection_signature(self):
        return tuple((region.a, region.b) for region in self.view.sel())

    def capture_palette(self):
        if not self.current_grant() or not self.content or self.view.change_count() != self.document.stamp:
            return None
        selection = self.selection_signature()
        caret = self.at(selection[0][1]) if selection else None
        suggestion = self.suggestion(self.open_suggestion or caret)
        targets = {'show': self.suggestion(caret), 'next': self.navigation_target(True),
                   'previous': self.navigation_target(False)}
        for kind in ('apply', 'dismiss', 'explain', 'report'):
            if self.can_act(kind, suggestion):
                targets[kind] = suggestion
        return Palette(self.content['documentRevision'], selection, deepcopy(targets))

    def expire_palette(self):
        palette = self.palette
        command = palette.command
        def expire():
            if self.palette is palette and palette.command == command:
                self.palette = None
        # Sublime can dispatch the command on either side of the overlay closing.
        sublime.set_timeout(expire, 5000 if command else 250)

    def defer_palette(self, command):
        palette = self.palette
        if not palette:
            return False
        if not palette.command:
            if not palette.targets.get(command):
                self.palette = None
                return True
            palette.command = command
            self.expire_palette()
            self.resume_palette()
        return True

    def resume_palette(self):
        palette = self.palette
        if not palette or not palette.command or not self.content or not self.current_grant():
            return
        target = palette.targets[palette.command]
        suggestion = self.suggestion(target['id'])
        if not suggestion and self.content['status'] in ('pending', 'checking'):
            return
        self.palette = None
        if (palette.revision != self.content['documentRevision'] or palette.selection != self.selection_signature()
                or suggestion != target):
            return
        if palette.command == 'show':
            self.show(target['id'])
        elif palette.command in ('next', 'previous'):
            self.move_to_suggestion(target)
        else:
            self.action(palette.command, target['id'], palette.revision)

    def modifier_input_command(self, command, overlay='command_palette'):
        blocks = self.modifier_input_blocks
        before = set(blocks)
        if command == 'show_overlay':
            self.palette = self.capture_palette() if overlay == 'command_palette' and self.requires_focus else None
            self.editor_visit = object()
            blocks.add('overlay')
        elif command == 'hide_overlay':
            blocks.discard('overlay')
        elif command == 'insert_snippet':
            blocks.add('snippet')
        elif command == 'clear_fields':
            blocks.discard('snippet')
        elif command == 'toggle_record_macro':
            blocks.symmetric_difference_update({'macro'})
        if blocks != before:
            self.input_epoch += 1
            self.modifier_bridge.invalidate()
            self.modifier_bridge.poll()
            self.reconcile_focus()

    def shortcut_suggestion(self):
        if self.requires_focus and not self.current_grant():
            return None
        if (self.closed or not self.has_focus or not self.connected or not self.content or not self.shortcuts
                or self.view.change_count() != self.document.stamp):
            return None
        if self.view.is_auto_complete_visible() or self.view.settings().get('is_widget'):
            return None
        window = self.view.window()
        if not window or window.active_view() != self.view:
            return None
        # The card owns its actions independently of Quick Apply enablement.
        suggestion_id = self.open_suggestion or self.activation.active
        suggestion = self.suggestion(suggestion_id)
        if not suggestion:
            return None
        return suggestion

    def bound_shortcut_keys(self):
        load_resource = getattr(sublime, 'load_resource', None)
        decode_value = getattr(sublime, 'decode_value', json.loads)
        if not load_resource:
            return ()
        entries = []
        for resource in ('Packages/User/Default.sublime-keymap',
                         'Packages/User/Default (OSX).sublime-keymap'):
            try:
                decoded = decode_value(load_resource(resource))
            except Exception:
                continue
            if isinstance(decoded, list):
                entries.extend(decoded)
        return parse_user_keymap_keys(entries)

    def shortcut_action(self, key):
        suggestion = self.shortcut_suggestion()
        if not suggestion:
            return None
        if key not in STANDALONE:
            key = normalize_sublime_key(key)
            if key is None:
                return None
        for action in ('apply', 'dismiss'):
            if self.shortcuts.keys[action] != key:
                continue
            if action == 'apply' and self.view.is_read_only():
                return None
            if self.open_suggestion:
                if action in suggestion['availableActions']:
                    return action
            elif action == 'dismiss' or 'apply' in suggestion['availableActions']:
                return action
        return None

    def perform_shortcut(self, key):
        self.refresh()
        action = self.shortcut_action(key)
        if action is None:
            return
        suggestion_id = self.open_suggestion or self.activation.active
        if action == 'dismiss' and not self.open_suggestion:
            self.activation.cancel()
            self.render()
            return
        # A busy owner still consumes its matching key but never reissues it.
        if any(item[0] == action and item[2] == suggestion_id for item in self.actions.values()):
            return
        self.action(action, suggestion_id)

    def navigate(self, forward=True):
        self.refresh()
        if self.defer_palette('next' if forward else 'previous'):
            return
        suggestion = self.navigation_target(forward)
        if suggestion:
            self.move_to_suggestion(suggestion)

    def navigation_target(self, forward):
        if not self.content or not self.content['suggestions']:
            return None
        entries = sorted((self.document.coordinates.region(s['activationRange'])[0], s['id']) for s in self.content['suggestions'])
        point = self.view.sel()[0].b if self.view.sel() else 0
        candidates = [entry for entry in entries if (entry[0] > point if forward else entry[0] < point)]
        _, suggestion_id = (candidates or entries)[0 if forward else -1]
        return self.suggestion(suggestion_id)

    def move_to_suggestion(self, suggestion):
        position = self.document.coordinates.region(suggestion['activationRange'])[0]
        self.view.sel().clear()
        self.view.sel().add(sublime.Region(position))
        self.view.show(position)
        self.show(suggestion['id'])

    def commit(self, edit, transaction):
        event = self.pending_apply
        if not event or transaction != event['transactionId']:
            return
        self.pending_apply = None
        outcome = {'status': 'unavailable'}
        self.applying = True
        mutation_started = False
        try:
            self.refresh()
            if self.requires_focus and not self.current_grant():
                outcome = {'status': 'rejected', 'reason': 'staleRevision', 'snapshot': self.document.snapshot}
            elif self.view.is_read_only():
                outcome = {'status': 'unsupported', 'reason': 'readOnly', 'snapshot': self.document.snapshot}
            else:
                plan, reason = self.document.plan(event['request'])
                if reason:
                    outcome = {'status': 'rejected', 'reason': reason, 'snapshot': self.document.snapshot}
                else:
                    spans, result = plan
                    start = spans[-1][0]
                    end = spans[0][1]
                    replacement = result[start:end + len(result) - len(self.document.text)]
                    # One native buffer operation, inside one TextCommand: atomic and undoable.
                    outcome = {'status': 'indeterminate'}
                    mutation_started = True
                    self.view.replace(edit, sublime.Region(start, end), replacement)
                    self.refresh()
                    outcome = {'status': 'applied' if self.document.text == result else 'indeterminate',
                               'snapshot': self.document.snapshot}
        except (ValueError, ConformanceError, UnicodeError):
            outcome = {'status': 'indeterminate' if mutation_started else 'unavailable'}
        except Exception:
            # A native exception may have happened after mutation. Never retry it.
            outcome = {'status': 'indeterminate'}
        finally:
            self.applying = False
            self.finish_apply(transaction, outcome)

    def finish_apply(self, transaction, outcome):
        self.receipts[transaction] = outcome
        self.send({'type': 'completeApply', 'transactionId': transaction, 'outcome': outcome})
        if 'snapshot' in outcome and not self.waiting:
            self.sent_revision = outcome['snapshot']['revision']
        self.attention()
