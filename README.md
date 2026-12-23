<div align="center">
  <a href="https://refine.sh?utm_source=refine-sublime&utm_medium=referral&utm_campaign=dev_plugin_readme">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://refine.sh/icon-dark.png">
      <img src="https://refine.sh/icon.png" width="128" alt="Refine icon">
    </picture>
  </a>
  <h1>Refine for Sublime Text</h1>
  <p><strong>Grammar and phrasing checks in Sublime Text, powered by <a href="https://refine.sh?utm_source=refine-sublime&utm_medium=referral&utm_campaign=dev_plugin_readme">Refine</a>, an offline AI writing assistant for Mac.</strong></p>
  <p>
    <a href="https://www.sublimetext.com/"><img src="https://img.shields.io/badge/Sublime_Text-4-FF9800?logo=sublimetext&logoColor=white" alt="Sublime Text 4"></a>
    <img src="https://img.shields.io/badge/platform-macOS-111111?logo=apple" alt="macOS">
    <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="MIT license"></a>
  </p>
</div>

Check grammar, spelling, and phrasing in Sublime Text with Refine. Download a
local model to check your writing offline, without leaving your editor. With a
local model, text stays on the Mac.

Features:

- Writing checks with a local model on your Mac, offline once the model is downloaded
- Underlined suggestions with cards that show what will change
- Explanations with formatting, language, and model details
- Undoable corrections and keyboard shortcuts for reviewing suggestions
- Support for Markdown and plain text, including unsaved documents

## Requirements

- Sublime Text 4 on macOS, build 4107 or newer
- [Refine for Mac](https://refine.sh?utm_source=refine-sublime&utm_medium=referral&utm_campaign=dev_plugin_readme), running and configured with Integration Protocol 1.0 support

The plugin uses Sublime's bundled Python. You do not need to install Python,
Node.js, or additional packages to use it.

Basic grammar checks are free. Every feature can be tried free for 7 days with
no account. A one-time license unlocks full features.

## Quick start

### 1. Set up Refine

[Download Refine for Mac](https://refine.sh?utm_source=refine-sublime&utm_medium=referral&utm_campaign=dev_plugin_readme),
open it, and complete setup.

### 2. Install the plugin

Use Package Control, or clone the repository by hand. Pick one install method.

#### Package Control

1. Install [Package Control](https://packagecontrol.io/installation) if it is not already installed.
2. Open the Command Palette and run **Package Control: Install Package**.
3. Search for **Refine** and install it.
4. Restart Sublime Text.

Package Control lists this package as **Refine** after it joins the default channel. It updates the plugin when a new release tag is published.

#### Manual install

Clone the plugin into Sublime's Packages folder:

```sh
git clone https://github.com/refine-sh/refine-sublime.git \
  "$HOME/Library/Application Support/Sublime Text/Packages/Refine"
```

Restart Sublime Text after installing.

To update a manual install, run `git pull` in the `Refine` folder and restart Sublime Text.

### 3. Start writing

Open a Markdown or plain-text document. With **Check Writing Automatically**
enabled in Refine, suggestions appear as you write.

1. Click within underlined text to open its suggestion card immediately, or hover over it.
2. Review the proposed changes, then choose **Apply**, **Dismiss**, or **Explain**.
3. Use Sublime's **Undo** to undo a correction.

Each card shows the suggestion type, language, and proposed changes. Choose
**Explain** for more detail, or use the buttons and shortcuts below the changes.
Hover cards stay open as you move toward them and close when you move away.
Sublime controls the hover delay; clicking opens the card without that wait.

For an immediate check, open the Command Palette and run **Refine: Check
Writing**. Select a single passage to check, or clear the selection to check the
whole document. Multiple selections are not supported.

With editor focus support in Refine, checks pause when you leave the Markdown
or plain-text editor, including when you open Find or the Command Palette.
Return to the editor to resume automatic checks. Run an interrupted manual
check again if you still want it. Older versions can check in the background.
Update both Refine and the plugin to limit checks to the focused editor.

## Keyboard shortcuts

The package ships no default key bindings or context-menu items, so it won't collide with your setup. Out of the box, click or hover an underlined phrase to open its card, or run commands from the Command Palette.

### Enable Tab, Escape, or another key combination

1. Open the Command Palette and run `Preferences: Refine Example Key Bindings` (or go to Preferences > Package Settings > Refine > Example Key Bindings). Sublime opens `Example.sublime-keymap` on the left and your User keymap on the right.
2. Copy the `tab` and `escape` `{ ... }` entries from the left pane into the `[ ... ]` array in your User keymap on the right, then save.
3. Switch back to your Markdown or plain-text tab. When the caret is inside a suggestion, `Tab` applies it and `Escape` cancels the highlight (or dismisses an open card). Outside an active suggestion, `Tab` and `Escape` behave normally.

If you changed Apply or Dismiss in the Refine app, put Sublime's name for that key (such as `"alt+right"` for Option+Right Arrow) in `keys`, `args`, and `operand`:

```json
{
  "keys": ["alt+right"],
  "command": "refine_shortcut",
  "args": { "key": "alt+right" },
  "context": [
    { "key": "refine_shortcut", "operand": "alt+right" },
    { "key": "auto_complete_visible", "operand": false },
    { "key": "overlay_visible", "operand": false },
    { "key": "panel_has_focus", "operand": false },
    { "key": "is_recording_macro", "operand": false },
    { "key": "has_next_field", "operand": false }
  ]
}
```

Inline shortcut tips and card labels only appear once a key is bound in your User keymap (or handled by Refine's standalone-modifier monitor), so Sublime never advertises a shortcut that isn't active.

### Use Shift, Option, or Control on its own

If you set Apply or Dismiss in Refine to Left/Right Shift, Option, or Control on its own, it works in Sublime without editing your User keymap. This requires a compatible Refine version with Input Monitoring permission enabled on macOS.

Standalone modifier keys fire when pressed (including when holding Shift to type a capital letter), not on release. With older Refine versions, use user key bindings or the buttons on the suggestion card. Modifier-only chords, double-taps, and some non-Latin layout keys remain unsupported, and the plugin never substitutes another key.

## Commands

These commands are available in Sublime's Command Palette:

| Command | Action |
| --- | --- |
| **Refine: Check Writing** | Check the current document or selection. |
| **Refine: Show Suggestion** | Open the suggestion at the caret. |
| **Refine: Next Suggestion** / **Previous Suggestion** | Move through suggestions and open their cards. |
| **Refine: Apply Suggestion** | Apply the open suggestion or the suggestion at the caret. |
| **Refine: Dismiss Suggestion** | Dismiss the current suggestion. |
| **Refine: Explain Suggestion** | Show an explanation for the current suggestion. |
| **Refine: Report Suggestion** | Send feedback when Refine offers Report. |
| **Refine: Connection Status** | Show the connection status. |
| **Refine: Reconnect** | Start a fresh connection to Refine. |

Cards indicate when an action is in progress, ask for confirmation before sending
a report, and show errors with retry controls.
Explanations support headings, paragraphs, lists, bold and italic text, and code.
Other Markdown remains plain text; images, raw HTML, and clickable links are not
rendered.

## Appearance and status

Configure automatic checks, models, languages, shortcuts, diff colors, and
highlight style and colors in Refine. Underlines use Refine's grammar and fluency
colors, and background highlights use a light 15% opacity tint of the same color
without overriding the text color.
Mixed suggestions blend the grammar and fluency colors equally.
The plugin writes Refine-only rules into `Packages/Refine Color Overrides`,
leaving your color scheme and preferences intact. Legacy `.tmTheme` schemes
fall back to Sublime's closest theme colors.

Sublime's status bar shows connection state, checking progress, and suggestion
count. A `selection` label indicates that only part of the document was checked.
The plugin reconnects automatically when Refine restarts.

To turn Refine off everywhere in Sublime, run `Preferences: Refine Settings` from the Command Palette (or open Preferences > Package Settings > Refine > Settings) and set `"refine_enabled": false`. You can also set `"refine_enabled"` to `false` or `true` in a project, syntax, or view's settings, then switch away from and back to that document.

## Local AI and privacy

The plugin sends the full active Markdown or plain-text document, including
unsaved text, to the Refine app on your Mac. Checking a selection still sends
the full document; the selection controls what Refine checks.
With a local model, text stays on the Mac. Writing checks work offline once the
model is downloaded.
If you configure a hosted provider, Refine may send your writing to that provider.

The connection uses a local Unix-domain socket and an authentication token that
changes each time Refine launches. The plugin keeps the token in memory. Other
computers and other user accounts on your Mac cannot use this connection. It
does not protect against another process running under your account.

Choosing **Report** sends feedback about a suggestion to Refine's feedback
service. That report may include original and revised excerpts, language, model,
provider, custom instructions,
and Refine and macOS version details. Reports are never automatic.

The plugin makes no direct internet requests, sends no telemetry, and does not
save document text, suggestions, explanations, or credentials to disk. It does
not send filenames or paths to identify documents. Sublime and other installed
plugins may save data separately, including for unsaved-document recovery.
With a local model, Refine still uses the network for the model download,
app updates, license activation, crash reports, and a launch ping. Hosted
checks and Report also need a connection.

Read [How Refine works](https://refine.sh/guides/how-refine-works?utm_source=refine-sublime&utm_medium=referral&utm_campaign=dev_plugin_readme)
and the [privacy policy](https://refine.sh/privacy-policy?utm_source=refine-sublime&utm_medium=referral&utm_campaign=dev_plugin_readme)
for more information.

## Troubleshooting

### No suggestions appear

Confirm that Refine is open and configured, and that Sublime's syntax is
**Markdown** or **Plain Text**. Run **Refine: Check Writing**, then check
**Refine: Connection Status**. Documents over 1 MiB are unsupported.

### Refine is disconnected

Open Refine, then run **Refine: Reconnect** if automatic reconnection has not
restored the session. Refine and the plugin must both support Integration
Protocol 1.0.

### A shortcut is unavailable

To use Shift, Option, or Control on its own, use a Refine version that supports
these shortcuts and grant it Input Monitoring permission. While Refine prepares the
shortcut for the active suggestion, the highlight stays visible and the shortcut
hint is hidden. If Refine cannot monitor key presses, the shortcut appears as
unavailable. Use the buttons on the suggestion card instead, or choose a key combination like Option+Right Arrow in Refine and add a matching entry to your User keymap via `Preferences: Refine Example Key Bindings`.

Autocomplete menus, overlays, editor panels, and snippet editing take precedence.
Standalone modifier shortcuts are disabled while a panel is open.

### A suggestion cannot be applied

The plugin checks each correction against your current text before applying it.
If you edited the text after checking, run another check. You cannot apply
corrections to read-only documents. Each correction can be undone in one step.

### Sublime reports that its plugin host exited

Update the plugin, save your work, and restart Sublime. An earlier development
version's standalone-modifier listener could crash the plugin host; that listener
has been removed.

## Support and development

For bugs and feature requests, [open an issue](https://github.com/refine-sh/refine-sublime/issues).
For help with Refine for Mac, email [support@refine.sh](mailto:support@refine.sh).

- [Contributing](https://github.com/refine-sh/refine-sublime/blob/main/CONTRIBUTING.md): development, tests, packaging, and manual checks
- [Changelog](CHANGELOG.md): user-visible changes
- [Protocol specification](https://github.com/refine-sh/refine-sublime/blob/main/vendor/protocol/spec/protocol.md): the local integration contract

## License

[MIT](LICENSE)
