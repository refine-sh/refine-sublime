import json
from pathlib import Path
import unittest
from unittest.mock import patch

import test_editor
from test_editor import Region, Selection, sublime
import test_modifier_protocol

FOCUS = 'com.runjuu.refine.editor-focus.v1'


class EditorFocusTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_editor.EditorTests()
        self.fixture.setUp()
        self.view = self.fixture.view
        self.session = self.fixture.session
        self.transport = self.session.transport
        active = patch.object(sublime, 'active_window', return_value=self.view, create=True)
        self.window = active.start()
        self.addCleanup(active.stop)
        self.view.active_panel = lambda: None
        self.session.receive('disconnected', 'offline')
        self.connect(False)

    def connect(self, resumed=True):
        self.commands = self.transport.commands
        self.commands.clear()
        self.transport.command_ids.clear()
        self.session.receive('connected', {'runResumed': resumed, 'capabilities': [FOCUS]})

    def accept(self):
        document = self.commands[-1]
        self.revision = document['snapshot']['revision']
        self.session.receive('frame', {'causeCommandId': self.transport.command_ids[-1],
                             'event': {'type': 'documentAccepted', 'revision': self.revision}})
        self.assertEqual([c['type'] for c in self.commands[-2:]], ['updateAttention', 'editorFocus'])
        self.visit = self.commands[-1]['visitId']

    def focus(self, phase, **kwargs):
        self.session.event(dict(type='checkFocus', phase=phase, visitId=self.visit, **kwargs))

    def grant(self, grant='grant'):
        self.focus('challenge', revision=self.revision, challengeId='challenge')
        self.assertEqual(self.commands[-1]['phase'], 'confirm')
        self.focus('granted', revision=self.revision, grantId=grant)

    def present(self, grant='grant', check='check'):
        self.session.event({'type': 'presentationContentReplaced', 'grantId': grant,
                            'checkId': check, 'content': self.fixture.content})

    def test_reserves_exact_selection_once_and_stops_replay_after_transport_handoff(self):
        self.view.selection = Selection([Region(0, 1)])
        self.session.check()
        self.assertEqual([c['type'] for c in self.commands], ['openDocument'])
        self.accept()
        self.focus('challenge', revision=self.revision, challengeId='challenge')
        reservation = self.commands[-1]['reservedCommandId']
        self.assertNotEqual(reservation, self.transport.command_ids[-1])
        self.focus('granted', revision=self.revision, grantId='grant')
        self.assertEqual(self.transport.command_ids[-1], reservation)
        self.assertEqual(self.commands[-1], {'type': 'requestCheck', 'revision': self.revision,
                         'grantId': 'grant', 'intent': {'selection': {'sourceId': 'document',
                         'range': {'location': 0, 'length': 2}}}})
        self.session.receive('disconnected', 'offline')
        self.connect()
        self.assertEqual(self.commands[-1]['type'], 'replaceDocument')
        self.accept()
        self.grant('new')
        self.assertFalse(any(c['type'] == 'requestCheck' or 'reservedCommandId' in c for c in self.commands))

    def test_unsent_reservation_gets_fresh_id_after_reconnect_and_old_interruption_cannot_cancel_it(self):
        self.session.check()
        self.accept()
        self.focus('challenge', revision=self.revision, challengeId='first')
        previous = self.commands[-1]['reservedCommandId']
        self.session.receive('disconnected', 'offline')
        self.connect()
        self.session.receive('frame', {'causeCommandId': self.transport.command_ids[-1],
                             'event': {'type': 'resyncRequired', 'reason': 'documentNotOpen'}})
        self.assertEqual(self.commands[-1]['type'], 'openDocument')
        self.accept()
        self.focus('challenge', revision=self.revision, challengeId='next')
        reserved = self.commands[-1]['reservedCommandId']
        self.assertNotEqual(previous, reserved)
        self.focus('interrupted', requestId=previous)
        self.focus('granted', revision=self.revision, grantId='grant')
        self.assertEqual(self.commands[-1]['type'], 'requestCheck')
        self.assertEqual(self.transport.command_ids[-1], reserved)

    def test_reconnect_rejects_focus_downgrade_before_sending_text(self):
        self.session.receive('disconnected', 'offline')
        for resumed in (False, True):
            with self.subTest(resumed=resumed):
                self.commands.clear()
                self.transport.disconnected = False
                self.session.receive('connected', {'runResumed': resumed, 'capabilities': []})
                self.assertEqual(self.commands, [])
                self.assertTrue(self.transport.disconnected)
                self.session.receive('disconnected', 'offline')
        self.connect()
        self.accept()
        self.grant()
        self.session.check()
        self.assertEqual(self.commands[-1]['grantId'], 'grant')

    def test_changed_selection_withdraws_instead_of_broadening_scope(self):
        self.view.selection = Selection([Region(0, 1)])
        self.session.check()
        self.accept()
        self.focus('challenge', revision=self.revision, challengeId='challenge')
        reserved = self.commands[-1]['reservedCommandId']
        self.view.selection = Selection([Region(4)])
        self.session.selection_modified()
        self.focus('granted', revision=self.revision, grantId='grant')
        self.assertIn({'type': 'editorFocus', 'phase': 'withdraw', 'visitId': self.visit,
                       'reservedCommandId': reserved}, self.commands)
        self.assertFalse(any(c['type'] == 'requestCheck' for c in self.commands))

    def test_blur_pauses_socket_and_rejects_old_popup_even_on_same_revision(self):
        self.accept()
        self.grant()
        self.present()
        self.session.show(self.fixture.content['suggestions'][0]['id'])
        stale = self.view.popup_options['on_navigate']
        self.session.modifier_input_command('show_overlay')
        self.assertEqual(self.commands[-1], {'type': 'editorFocus', 'phase': 'release', 'visitId': self.visit})
        self.assertTrue(self.transport.paused)
        self.assertFalse(self.view.regions)
        self.assertFalse(self.view.popup)
        self.session.receive('disconnected', 'offline')
        self.session.modifier_input_command('hide_overlay')
        self.assertFalse(self.transport.paused)
        old_visit = self.visit
        self.connect()
        self.accept()
        self.assertNotEqual(self.visit, old_visit)
        self.grant('new')
        self.present()
        self.assertFalse(self.view.regions)
        self.present('new')
        self.assertTrue(self.view.regions)
        stale('apply')
        self.assertFalse(any(c['type'] == 'performAction' for c in self.commands))
        event = self.fixture.apply_event()
        self.assertEqual(self.commands[-1]['grantId'], 'new')
        self.session.set_focus(False)
        self.session.event(event)
        self.assertEqual(self.view.replace_count, 0)

    def test_changed_window_or_search_panel_prevents_confirmation(self):
        self.accept()
        self.view.active_panel = lambda: 'find'
        self.focus('challenge', revision=self.revision, challengeId='find')
        self.assertEqual(self.commands[-1]['phase'], 'release')
        self.assertTrue(self.transport.paused)
        self.session.receive('disconnected', 'offline')
        self.view.text += ' Hidden edit.'
        self.view.count += 1
        self.session.modified()
        self.session.sync()
        self.assertTrue(self.transport.paused)
        self.view.active_panel = lambda: None
        self.session.set_focus(True)
        self.connect()
        self.assertEqual(self.commands[-1]['snapshot']['sources'][0]['text'], self.view.text)
        self.accept()
        self.window.return_value = object()
        self.focus('challenge', revision=self.revision, challengeId='wrong-window')
        self.assertEqual(self.commands[-1]['phase'], 'release')

    def test_widget_focus_after_check_before_handshake_must_not_replay_the_selection(self):
        self.session.receive('disconnected', 'offline')
        self.session.capabilities = []
        self.view.selection = Selection([Region(0, 1)])
        self.session.check()
        self.session.set_focus(False)
        self.session.set_focus(True)
        self.connect(False)
        self.accept()
        self.grant()
        self.assertFalse(any(c['type'] == 'requestCheck' or 'reservedCommandId' in c for c in self.commands))

    def test_palette_input_cannot_claim_even_if_window_keeps_it_selected(self):
        self.accept()
        self.view.element = lambda: 'command_palette:input'
        self.focus('challenge', revision=self.revision, challengeId='palette')
        self.assertEqual(self.commands[-1]['phase'], 'release')
        self.assertTrue(self.transport.paused)

    def test_interrupted_reservation_clears_waiting_status_and_never_sends_after_grant(self):
        self.session.check()
        self.accept()
        self.focus('challenge', revision=self.revision, challengeId='first')
        reserved = self.commands[-1]['reservedCommandId']
        self.focus('interrupted', requestId=reserved)
        self.assertIn('interrupted', self.session.status)
        self.focus('granted', revision=self.revision, grantId='grant')
        self.assertFalse(any(c['type'] == 'requestCheck' for c in self.commands))
        self.session.check()
        self.assertNotEqual(self.transport.command_ids[-1], reserved)

    def test_interruption_rejects_late_check_and_renewal_preserves_new_work(self):
        self.accept()
        self.grant()
        self.session.check()
        manual = self.transport.command_ids[-1]
        self.present()
        self.focus('interrupted', checkId='check', requestId=manual, grantId='grant')
        self.assertFalse(self.view.regions)
        self.present()
        self.assertFalse(self.view.regions)
        self.session.check()
        self.assertNotEqual(manual, self.transport.command_ids[-1])
        self.present(check='fresh')
        self.focus('challenge', revision=self.revision, challengeId='renewal')
        self.focus('granted', revision=self.revision, grantId='grant')
        self.assertTrue(self.view.regions)
        self.assertEqual(sum(c['type'] == 'requestCheck' for c in self.commands), 2)
        self.focus('revoked', grantId='grant')
        self.assertFalse(self.view.regions)

    def test_recovery_replaces_again_before_claim_after_edit_and_ignores_old_ack(self):
        self.view.text += ' New.'
        self.view.count += 1
        self.session.modified()
        self.session.sync()
        stale = {'causeCommandId': self.transport.command_ids[0], 'event': {
            'type': 'documentAccepted', 'revision': self.commands[0]['snapshot']['revision']}}
        self.session.receive('frame', stale)
        self.session.receive('frame', stale)
        self.assertEqual([c['type'] for c in self.commands], ['openDocument', 'replaceDocument'])
        self.accept()
        self.assertEqual(self.commands[-1]['revision'], self.revision)

    def test_apply_receipt_precedes_new_snapshot_on_resume_without_duplicate_mutation(self):
        self.accept()
        self.grant()
        self.present()
        event = self.fixture.apply_event()
        self.session.event(event)
        self.session.receive('disconnected', 'offline')
        self.connect()
        self.assertEqual([c['type'] for c in self.commands], ['completeApply', 'replaceDocument'])
        self.assertEqual(self.commands[0]['transactionId'], 'tx')
        self.session.event(event)
        self.assertEqual(self.view.replace_count, 1)
        self.assertEqual(self.commands[-1]['outcome'], self.commands[0]['outcome'])

    def test_blur_mid_mutation_releases_immediately_and_closes_after_ack(self):
        self.accept()
        self.grant()
        self.present()
        event = self.fixture.apply_event()
        replace = self.view.replace
        def blur(*args):
            replace(*args)
            self.session.set_focus(False)
        self.view.replace = blur
        self.session.event(event)
        self.assertEqual(self.view.replace_count, 1)
        self.assertEqual(self.commands[-2]['phase'], 'release')
        self.assertEqual(self.commands[-1]['outcome']['status'], 'applied')
        self.assertFalse(self.transport.paused)
        self.session.event({'type': 'actionCompleted', 'actionId': event['actionId']})
        self.assertTrue(self.transport.paused)
        self.assertFalse(self.view.regions)

    def test_edit_while_confirming_reclaims_latest_revision_in_same_visit(self):
        self.accept()
        visit = self.visit
        self.session.check()
        self.focus('challenge', revision=self.revision, challengeId='first')
        self.view.text += ' More.'
        self.view.count += 1
        self.session.modified()
        self.session.sync()
        self.focus('granted', revision=self.revision, grantId='late')
        self.assertEqual(self.commands[-1]['type'], 'replaceDocument')
        self.accept()
        self.assertEqual(self.visit, visit)
        self.grant('new')
        self.assertFalse(any(c['type'] == 'requestCheck' for c in self.commands))
        self.session.check()
        self.assertEqual(self.commands[-1]['grantId'], 'new')


class FocusWireTests(unittest.TestCase):
    def test_pinned_focus_vectors_through_connection(self):
        from refine.validation import ConformanceError
        path = Path(__file__).resolve().parents[1] / 'vendor/protocol/vectors/editor-focus/messages.json'
        for case in json.loads(path.read_text())['cases']:
            with self.subTest(case=case['id']):
                message = case['message']
                connection = test_modifier_protocol.ModifierProtocolTests().connection(False, message.get('event'))
                if case['activated']:
                    connection.capabilities.add(FOCUS)
                check = connection.receive if 'event' in message else lambda: connection.send_envelope(message)
                if case['valid']:
                    check()
                else:
                    with self.assertRaises(ConformanceError):
                        check()

    def test_focus_and_grant_fields_require_negotiation_and_protocol_identifiers(self):
        event = {'type': 'checkFocus', 'phase': 'challenge', 'visitId': 'v', 'revision': 'r', 'challengeId': 'c'}
        command = {'type': 'editorFocus', 'phase': 'confirm', 'visitId': 'v', 'revision': 'r',
                   'challengeId': 'c', 'reservedCommandId': 'future'}
        from refine.validation import ConformanceError
        connection = test_modifier_protocol.ModifierProtocolTests().connection(False, event)
        with self.assertRaises(ConformanceError):
            connection.send(command)
        with self.assertRaises(ConformanceError):
            connection.receive()
        connection = test_modifier_protocol.ModifierProtocolTests().connection(False, event)
        connection.capabilities.add(FOCUS)
        self.assertEqual(connection.receive()['event'], event)
        connection.send(command)
        with self.assertRaises(ConformanceError):
            connection.send(dict(command, reservedCommandId='bad id'))
        with self.assertRaises(ConformanceError):
            connection.send({'type': 'requestCheck', 'revision': 'r'})
        connection.send({'type': 'requestCheck', 'revision': 'r', 'grantId': 'g'}, 'future')
