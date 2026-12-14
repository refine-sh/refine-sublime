# Active editor checks

The optional capability `com.runjuu.refine.editor-focus.v1` limits writing checks to a verified editor in the frontmost application. Both peers MUST follow this extension only when the welcome activates it. Without activation, Protocol 1.0 still permits background checks. Attention, including the existing browser ownership hint, remains advisory. Client and frontend labels are scheduling hints and confer no trust.

## Acquiring and losing focus

A client opens or replaces the current snapshot and waits for the matching `documentAccepted`. It sends current attention, then an `editorFocus` command. Each command has its own envelope ID. Command and event payloads carry a `phase` and a `visitId`. The client chooses a fresh visit identifier whenever it enters an editor or reconnects. It keeps this identifier across edits in the same editor. All identifiers, including revisions, follow the base identifier grammar.

| Sender and payload | Phase | Additional members |
| --- | --- | --- |
| Client `editorFocus` | `claim` | `revision` |
| Server `checkFocus` | `challenge` | `revision`, `challengeId` |
| Client `editorFocus` | `confirm` | `revision`, `challengeId`, optional `reservedCommandId` |
| Server `checkFocus` | `granted` | `revision`, `grantId` |
| Client `editorFocus` | `release` | None |
| Client `editorFocus` | `withdraw` | `reservedCommandId` |
| Server `checkFocus` | `revoked` | Optional `grantId` |
| Server `checkFocus` | `interrupted` | Optional `grantId`, at least one of `requestId` and `checkId` |

The server matches the frontmost application to the editor host or its actual frontend. It MUST challenge the current visit on activation, including a switch between processes with the same bundle identifier. It MUST accept a confirmation only once, on the same connection, visit, activation, decision and accepted revision. Editing during confirmation replaces the challenge. Each challenge requires a new check of the active editor, including the focused window and selected tab in a browser. A visible document, a helper process or an active terminal application alone is insufficient. If the client cannot verify focus it MUST pause.

The server permits at most one participating editor to check. A competing claim suspends permission until revalidation identifies one active editor. Ambiguity pauses checking. The server renews a grant only through a fresh challenge and confirmation, preserving its ID and any work in progress. Refine requests renewal after five seconds and expires an unconfirmed connection or grant after twelve seconds. The server checks expiry at admission, independently of timers, and reclaims idle connections even before the first grant.

The client MUST release immediately on blur, hide, navigation or loss of the target, even during Apply. The server MUST revoke on focus loss, disconnection, connection replacement or expiry. Release is specific to the visit and independent of the last revision. Both sides ignore stale generations, retire action bindings and stop pending and running checks. Inactive clients release their connection after required transaction recovery.

## Checking and recovery

With activation, `requestCheck`, `performAction` and `presentationContentReplaced` MUST include `grantId` alongside the existing payload fields. Peers reject obsolete grants and ignore obsolete presentations. Checks, prefill, repairs and provider retries require a live grant at execution. The server MUST discard late output. It may reuse a retained result only for a matching document, scope and checking policy. Resumed work uses fresh check and action identifiers. A retained dismissal may finish dependency repair without repeating the original check's completion accounting.

To prioritize a pending manual request over automatic work, the client reserves the future request command ID in its initial confirmation. The reservation is bound to the connection, visit, grant and revision. The client sends the matching request once after grant. Withdrawal, supersession, revision change, revocation or a submission timeout retires the ID. Refine waits up to three seconds from grant. The server consumes a late request's sequence and interrupts it without starting a check. A new request requires a new command ID. Requests made after activation need no reservation.

An interruption settles the identified request or check and clears its progress. The `requestId` is the original or reserved request command ID. One command can start at most one check, even when deferred behind Apply. If no visit has ever been claimed, Refine uses `inactive` for an interrupted request's visit. Never replay a submitted request after disconnection. Preserve only unsent intent that is still valid for the same editor and scope.

Finish Apply bookkeeping independently of focus. After reconnect, send outstanding receipts by original transaction ID on a resumed run, then replace the complete current snapshot. If the document is absent, open it once. On a fresh run discard lost-run receipts and open the newest snapshot. Process receipts and deduplicate requests throughout recovery. Never repeat an uncertain mutation or start an edit from a previous visit. Wait for acceptance of the latest revision before claiming focus again.
