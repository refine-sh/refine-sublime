"""Exercise opt-in user key dispatch and package resources against a live Session fixture."""
import json
from pathlib import Path
import re
import unittest
import test_editor as fixtures
from refine.shortcuts import V2, Shortcuts, normalize_sublime_key


def load_jsonc(path):
    text = path.read_text(encoding='utf-8')
    cleaned = re.sub(r'"(?:\\.|[^"\\])*"|//[^\n]*', lambda m: m.group(0) if m.group(0).startswith('"') else '', text)
    return json.loads(cleaned)


def make_binding(key):
    return {
        'keys': [key],
        'command': 'refine_shortcut',
        'args': {'key': key},
        'context': [
            {'key': 'refine_shortcut', 'operand': key},
            {'key': 'auto_complete_visible', 'operand': False},
            {'key': 'overlay_visible', 'operand': False},
            {'key': 'panel_has_focus', 'operand': False},
            {'key': 'is_recording_macro', 'operand': False},
            {'key': 'has_next_field', 'operand': False},
        ],
    }


class KeyboardTests(unittest.TestCase):
    def setUp(self):
        fixtures.EditorTests.setUp(self)
        root = Path(__file__).resolve().parents[1]
        example = load_jsonc(root / 'Example.sublime-keymap')
        self.set_user_keymap(example + [make_binding('alt+right')])

    def set_user_keymap(self, entries):
        if entries is None:
            fixtures.sublime.user_resources.pop('Packages/User/Default (OSX).sublime-keymap', None)
        else:
            fixtures.sublime.user_resources['Packages/User/Default (OSX).sublime-keymap'] = json.dumps(entries)
        self.session.shortcuts = Shortcuts(
            self.content['interaction']['quickApply'],
            self.session.capabilities,
            bound_keys=self.session.bound_shortcut_keys(),
        )
        self.session.render()

    def dispatch(self, key):
        raw = fixtures.sublime.user_resources.get('Packages/User/Default (OSX).sublime-keymap')
        bindings = json.loads(raw) if raw else []
        target = normalize_sublime_key(key)
        for binding in reversed(bindings):
            keys = binding.get('keys')
            if not isinstance(keys, list) or len(keys) != 1 or normalize_sublime_key(keys[0]) != target:
                continue
            context = binding.get('context') or []
            matched = True
            for clause in context:
                if clause.get('key') == 'refine_shortcut':
                    if not self.session.shortcut_action(clause.get('operand')):
                        matched = False
                        break
            if not matched:
                continue
            if binding.get('command') == 'refine_shortcut':
                self.session.perform_shortcut(binding['args']['key'])
                return True
            return False
        return False

    def test_configured_tab_applies_current_suggestion(self):
        self.session.transport.commands.clear()
        self.assertTrue(self.dispatch('tab'), 'Configured Apply shortcut has no active editor binding')
        self.assertEqual(self.session.transport.commands[-1]['kind'], 'apply')

    def test_configured_escape_dismisses_current_suggestion(self):
        self.session.show(self.content['suggestions'][0]['id'])
        self.session.transport.commands.clear()
        self.assertTrue(self.dispatch('escape'), 'Configured Dismiss shortcut has no active editor binding')
        self.assertEqual(self.session.transport.commands[-1]['kind'], 'dismiss')

    def configure(self, apply, dismiss, capabilities, bound_keys=None):
        self.session.capabilities = capabilities
        quick = self.content['interaction']['quickApply']
        quick['applyShortcut'], quick['dismissShortcut'] = apply, dismiss
        keys = self.session.bound_shortcut_keys() if bound_keys is None else bound_keys
        self.session.shortcuts = Shortcuts(quick, capabilities, bound_keys=keys)

    def test_standalone_shift_unavailable_without_disabling_other_actions(self):
        self.configure({'kind': 'keyCombination', 'code': 'ShiftLeft', 'key': 'ShiftLeft', 'modifiers': [], 'label': 'Left Shift'},
                       {'kind': 'keyCombination', 'code': 'Escape', 'key': 'Escape', 'modifiers': [], 'label': 'Esc'}, [V2])
        self.assertIsNone(self.session.shortcuts.keys['apply'])
        self.assertIn('Left Shift', self.session.shortcuts.messages[0])
        self.assertFalse(self.dispatch('tab'))
        self.session.show(self.content['suggestions'][0]['id'])
        self.assertTrue(self.dispatch('escape'))
        self.assertEqual(self.session.transport.commands[-1]['kind'], 'dismiss')
        self.session.action('apply', self.content['suggestions'][0]['id'])
        self.assertEqual(self.session.transport.commands[-1]['kind'], 'apply')

    def test_custom_combination_exact_modifiers_and_no_legacy_fallback(self):
        self.configure({'kind': 'keyCombination', 'code': 'ArrowRight', 'key': 'ArrowRight', 'modifiers': ['option'], 'label': '⌥→'},
                       {'kind': 'keyCombination', 'code': 'Escape', 'key': 'Escape', 'modifiers': [], 'label': 'Esc'}, [V2])
        self.assertFalse(self.dispatch('tab'))
        self.assertFalse(self.dispatch('right'))
        self.assertFalse(self.dispatch('alt+shift+right'))
        self.assertTrue(self.dispatch('alt+right'))
        self.assertEqual(self.session.transport.commands[-1]['kind'], 'apply')

    def test_cursor_escape_cancels_activation_without_dismissing_suggestion(self):
        self.session.transport.commands.clear()
        self.assertTrue(self.dispatch('escape'))
        self.assertFalse(self.session.transport.commands)
        self.assertFalse(self.dispatch('tab'))
        self.assertIsNotNone(self.session.content)
        self.session.event({'type': 'presentationContentReplaced', 'checkId': 'check', 'content': self.content})
        self.assertFalse(self.dispatch('tab'))
        self.session.event({'type': 'presentationContentReplaced', 'checkId': 'new-check', 'content': self.content})
        self.assertTrue(self.dispatch('tab'))

    def test_caret_move_rearms_after_escape_but_selection_does_not(self):
        self.dispatch('escape')
        self.view.selection = fixtures.Selection([fixtures.Region(7)])
        self.session.selection_modified()
        self.assertTrue(self.session.shortcut_action('tab'))
        self.view.selection = fixtures.Selection([fixtures.Region(6, 8)])
        self.session.selection_modified()
        self.assertFalse(self.session.shortcut_action('tab'))

    def test_disabled_quick_apply_still_allows_open_card_actions(self):
        self.content['interaction']['quickApply']['enabled'] = False
        self.session.update_activation()
        self.assertFalse(self.dispatch('tab'))
        self.session.show(self.content['suggestions'][0]['id'])
        self.assertTrue(self.dispatch('tab'))

    def test_busy_shortcut_is_consumed_without_duplicate_request(self):
        self.session.transport.commands.clear()
        self.assertTrue(self.dispatch('tab'))
        self.assertTrue(self.dispatch('tab'))
        self.assertEqual(sum(c['type'] == 'performAction' for c in self.session.transport.commands), 1)

    def test_stale_disconnected_unfocused_and_autocomplete_keys_propagate(self):
        self.session.has_focus = False
        self.assertFalse(self.dispatch('tab'))
        self.session.has_focus = True
        self.view.is_auto_complete_visible = lambda: True
        self.assertFalse(self.dispatch('tab'))
        self.view.is_auto_complete_visible = lambda: False
        self.session.connected = False
        self.assertFalse(self.dispatch('tab'))
        self.session.connected = True
        self.view.count += 1
        self.assertFalse(self.dispatch('tab'))

    def test_shortcut_conflict_disables_keys_but_not_pointer_action(self):
        binding = {'kind': 'keyCombination', 'code': 'ArrowRight', 'key': 'ArrowRight', 'modifiers': ['option'], 'label': '⌥→'}
        self.configure(binding, binding, [V2])
        self.assertFalse(self.dispatch('alt+right'))
        self.assertTrue(self.session.shortcuts.messages)
        self.session.action('apply', self.content['suggestions'][0]['id'])
        self.assertEqual(self.session.transport.commands[-1]['kind'], 'apply')

    def test_unsupported_gesture_warns_and_never_falls_back(self):
        self.configure({'kind': 'modifierDoubleTap', 'key': 'AltRight', 'label': 'Double-tap Right Option'},
                       {'kind': 'keyCombination', 'code': 'Escape', 'key': 'Escape', 'modifiers': [], 'label': 'Esc'}, [V2])
        self.assertFalse(self.dispatch('tab'))
        self.assertTrue(self.session.shortcuts.messages)

    def test_caret_activation_renders_and_clears_visible_feedback(self):
        self.view.selection = fixtures.Selection([fixtures.Region(0)])
        self.session.selection_modified()
        self.view.selection = fixtures.Selection([fixtures.Region(7)])
        self.session.selection_modified()
        self.assertTrue(self.view.regions.get('refine.active'))
        self.assertTrue(self.view.regions.get('refine.tip'))
        self.assertIn('to apply', self.view.statuses['refine'])
        self.assertIsNone(self.session.open_suggestion)
        self.session.perform_shortcut('escape')
        self.assertFalse(self.view.regions.get('refine.active'))
        self.assertFalse(self.view.regions.get('refine.tip'))
        self.view.selection = fixtures.Selection([fixtures.Region(8)])
        self.session.selection_modified()
        self.assertTrue(self.view.regions.get('refine.active'))
        self.view.selection = fixtures.Selection([fixtures.Region(0)])
        self.session.selection_modified()
        self.assertFalse(self.view.regions.get('refine.active'))
        self.assertNotIn('to apply', self.view.statuses['refine'])

    def test_highlight_only_and_open_card_suppress_cursor_tip(self):
        self.content['interaction']['quickApply']['activationStyle'] = 'highlightChanges'
        self.session.render()
        self.assertTrue(self.view.regions.get('refine.active'))
        self.assertFalse(self.view.regions.get('refine.tip'))
        self.session.show(self.content['suggestions'][0]['id'])
        self.assertFalse(self.view.regions.get('refine.active'))
        self.assertFalse(self.view.regions.get('refine.tip'))

    def test_active_highlight_replaces_underline_and_focus_loss_restores_it(self):
        import copy
        suggestion = self.content['suggestions'][0]
        other = copy.deepcopy(suggestion)
        other['id'] = 'other'
        other['highlightRanges'] = [{'location': 10, 'length': 4}]
        self.content['suggestions'].append(other)
        key = 'refine.' + suggestion['kind']
        for style in ('underline', 'dashedUnderline'):
            self.content['appearance']['highlight']['style'] = style
            self.session.has_focus = True
            self.session.render()
            self.assertTrue(self.view.regions['refine.active'])
            self.assertEqual(len(self.view.regions[key]), 1)
            self.assertEqual(self.view.regions[key][0].begin(), 9)
            self.session.has_focus = False
            self.session.render_activation()
            self.assertFalse(self.view.regions.get('refine.active'))
            self.assertEqual(len(self.view.regions[key]), 2)

    def test_default_install_without_user_keymap_never_intercepts_or_warns(self):
        fixtures.sublime.user_resources.clear()
        self.session.set_focus(True)
        self.assertFalse(self.dispatch('tab'))
        self.assertFalse(self.dispatch('escape'))
        self.assertIsNone(self.session.shortcut_action('tab'))
        self.assertNotIn('refine.tip', self.view.regions)
        self.assertEqual(self.session.shortcuts.messages, [])

    def test_user_keymap_normalizes_modifier_order_and_respects_unbound_override(self):
        self.configure(
            {'kind': 'keyCombination', 'code': 'ArrowRight', 'key': 'ArrowRight', 'modifiers': ['option', 'command'], 'label': '⌥⌘→'},
            {'kind': 'keyCombination', 'code': 'Escape', 'key': 'Escape', 'modifiers': [], 'label': 'Esc'},
            [V2],
            bound_keys=(),
        )
        for alias in ('super+alt+right', 'primary+alt+right'):
            with self.subTest(alias=alias):
                fixtures.sublime.user_resources['Packages/User/Default (OSX).sublime-keymap'] = json.dumps([
                    make_binding(alias),
                    make_binding('escape'),
                ])
                self.session.set_focus(True)
                self.assertEqual(self.session.shortcuts.keys['apply'], 'alt+super+right')
                self.assertEqual(self.session.shortcut_action(alias), 'apply')
                self.session.transport.commands.clear()
                self.assertTrue(self.dispatch(alias))
                self.assertEqual(self.session.transport.commands[-1]['kind'], 'apply')
                self.session.actions.clear()
        fixtures.sublime.user_resources['Packages/User/Default (OSX).sublime-keymap'] = json.dumps([
            make_binding('tab'),
            {'keys': ['tab'], 'command': 'unbound', 'context': [{'key': 'refine_shortcut', 'operand': 'tab'}]},
        ])
        self.configure(
            {'kind': 'keyCombination', 'code': 'Tab', 'key': 'Tab', 'modifiers': [], 'label': 'Tab'},
            {'kind': 'keyCombination', 'code': 'Escape', 'key': 'Escape', 'modifiers': [], 'label': 'Esc'},
            [V2],
        )
        self.assertIsNone(self.session.shortcuts.keys['apply'])
        self.assertFalse(self.dispatch('tab'))

    def test_package_ships_no_default_keymap_or_context_menu_and_valid_resources(self):
        root = Path(__file__).resolve().parents[1]
        for forbidden in ('Default.sublime-keymap', 'Default (OSX).sublime-keymap',
                          'Context.sublime-menu', 'scripts/generate_keymap.py'):
            self.assertFalse((root / forbidden).exists(), forbidden + ' must not exist')
        settings = load_jsonc(root / 'Refine.sublime-settings')
        self.assertIs(settings.get('refine_enabled'), True)
        example = load_jsonc(root / 'Example.sublime-keymap')
        self.assertIsInstance(example, list)
        self.assertTrue(example and all(isinstance(item, dict) for item in example))
        menu = load_jsonc(root / 'Main.sublime-menu')
        pkg_settings = menu[0]['children'][0]
        self.assertEqual(pkg_settings['id'], 'package-settings')
        refine_items = {item['caption']: item for item in pkg_settings['children'][0]['children']}
        self.assertEqual(refine_items['Settings']['command'], 'edit_settings')
        self.assertEqual(refine_items['Settings']['args']['base_file'], '${packages}/Refine/Refine.sublime-settings')
        self.assertTrue(refine_items['Settings']['args'].get('default'))
        self.assertEqual(refine_items['Example Key Bindings']['command'], 'edit_settings')
        self.assertEqual(refine_items['Example Key Bindings']['args']['base_file'], '${packages}/Refine/Example.sublime-keymap')
        self.assertEqual(refine_items['Example Key Bindings']['args']['user_file'], '${packages}/User/Default (${platform}).sublime-keymap')
        commands = {item['caption']: item for item in load_jsonc(root / 'Default.sublime-commands')}
        self.assertEqual(commands['Preferences: Refine Settings']['args']['base_file'], '${packages}/Refine/Refine.sublime-settings')
        self.assertTrue(commands['Preferences: Refine Settings']['args'].get('default'))
        self.assertEqual(commands['Preferences: Refine Example Key Bindings']['args']['base_file'], '${packages}/Refine/Example.sublime-keymap')
        self.assertEqual(commands['Preferences: Refine Example Key Bindings']['args']['user_file'], '${packages}/User/Default (${platform}).sublime-keymap')
