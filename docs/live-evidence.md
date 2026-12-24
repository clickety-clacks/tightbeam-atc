# Live evidence inventory

Implementation audit for Tightbeam **0.1.9 build 2908**, source
[`8433d22fdf86027d62a34e9923501775225813ad`](https://github.com/clickety-clacks/tightbeam/tree/8433d22fdf86027d62a34e9923501775225813ad).
Before the operator-login adapter change, the combined service/viewer candidate
passed all **83 mock tests** through the
unchanged `./scripts/test.sh` wrapper in an isolated VM. The source audit below
is separate from runtime gateway evidence. Live-feed, browser, representative-scale,
real bootstrap and read-load evidence remain unproved pending the later approved
live read-only step.

## Read, payload, and recovery paths

| Resource | Published inventory reads | Notice path | Reason |
|---|---|---|---|
| Work items | All pages of `/api/work-items` | Full payload by strict version; `/api/work-items/:id` on field/version gaps | Transactional metadata versions order supported mutations. Equal-version disagreements use reads. |
| Assignments | Packaged CLI `assignments --state all` | Packaged CLI `assignment-get` for the named assignment; read newly introduced attest scopes and holder histories | Corrections are included in both CLI reads. Reopen transitions cannot be ordered safely by assuming timestamp-based versions are monotonic. |
| Attests | Packaged CLI `attests <assignmentId>` for every assignment | Full immutable payload; named history on gaps and named assignments for completion/review effects | Append-only insertion and closed shared evidence fields are source-qualified. Original authors and notes remain intact. |
| Sessions | All pages of `/api/sessions` | Full payload by strict version; `/api/sessions/:key` on gaps and missing visible-session histories | Public mutations and topology use a strict per-session stamp. Interval reads still recover unannounced changes. |
| Turns | All pages of `/api/sessions/:key/turns` for visible sessions | `/api/turns/:seq` | Started and ended timestamps establish actual running/queued state. A pending wake cannot substitute for a turn. |
| Wakes | All pages of `/api/sessions/:key/wakes` for visible sessions | `/api/wakes/:id` | Mutable state; targeted read preserves the current row. |
| Messages | All pages of `/api/sessions/:key/messages` for visible sessions | `/api/sessions/:key/messages/:id` | The source contains message rewrites. The feed registry's append-only label alone is insufficient. |
| Roles | Complete `roles` array from packaged CLI `list` | Repeat that read on role notices | The packaged CLI has no `role-list` verb. `list` maps to the published inspect read, which includes all roles. Only the roles array enters this inventory. |
| Decision requests | All pages of `/api/decision-requests` | Full statute/agent/effort payloads by strict version; `/api/decision-requests/:id` for other shapes/gaps | Stored trigger covers the closed R7 projection; operator projection is separate. |
| Artifacts | Head-to-end paged `/api/artifacts`, folded into per-item activity as each page arrives | A complete inventory refresh resolves changes once individual rows have been released | One inventory read at a time. An incomplete read preserves prior activity. Artifact contents remain outside the evidence model. |
| Canonical merges | Explicit repository identities, Git-confirmed checkout-path candidates, shipping-line refs, ancestry and patch equivalence | Recheck changed commit references asynchronously; expire resolver caches | A first Git failure is unknown; an inconclusive recheck retains the last definite same-ref result as stale evidence. A removed checkout can use its longest known public repository slug only as a candidate; Git must establish commit containment. Inconclusive candidates retain the positive-only registered-repository fallback. |
| Annotations and saved cards | ATC-owned JSON persistence | Existing annotation APIs with author attribution | Rebuilding upstream evidence does not replace authored marks. |

The payload policies apply across Gateway builds; the exact
`("0.1.9", 2908, "8433d22f")` identity remains the source audit behind their
field and ordering assumptions, not a runtime allowlist. A different or unknown
build produces a visible compatibility warning while payload processing
continues. All policies still require the expected class, operation, primary
identity and complete field set; missing or conflicting facts use targeted reads,
and no payload permits direct deletion. These authored policies are based on
published source, **not real-feed acceptance evidence**. Their behavior on other
Gateway builds remains unverified.

All gateway reads use the existing operator login and the configured user.
At runtime, the service consumes `cliToken` in place from the target base
`gateway.json`, matching the packaged CLI provisioned-login route. HTTP reads
carry `asUser` in the query; change-feed authentication carries `asUser` in its
auth frame and subscribes with `filters: {}`. CLI inventory reads retain
`--as-user` and the explicit target base. No device token is required or used,
and credentials are not copied into environment/unit files, command arguments,
logs or viewer data. Failed reads remain incomplete, including refusals from
gateways predating the 0.1.11 operator-read change. There is no alternate auth path.

The credential-consumer source is the packaged CLI
[`endpoint_from_gateway_file`](https://github.com/clickety-clacks/tightbeam/blob/8433d22fdf86027d62a34e9923501775225813ad/cli/src/dispatch.rs#L1743).
The payload policies above are no longer gated by their audited source version;
the warning preserves the remaining uncertainty while per-payload checks remain
active. Operator-login real-response acceptance remains unproved until the
gateway read change is merged and exercised with a fresh scratch base and scratch
login.

The CLI source exposes every required inventory above, including commit-reference
corrections. This is a source finding; an exact-package execution remains pending.
Bootstrap and feed-gap recovery still cover every required scope. Normal intervals
refresh the six base inventories and at most 32 terminal history scopes in a fair
rotation; newly discovered scopes are additional actual gaps. Active histories
are scheduled independently with a 15-minute refresh target and a 30-minute
maximum confirmation age. Each pass queues at most 32 active reads. Reads run on a
bounded worker pool, leaving feed application on the model worker. A notice
received during a read invalidates that read's epoch; the stale response is
discarded and reread instead of replacing newer evidence. Targeted reads normally
go first, with every fourth dispatch reserved for waiting reconciliation. Due
active scopes precede terminal history, including during initial recovery.

The exact CLI exposes `attests <assignmentId>` with a complete history, but no
bulk or incremental attest read. Therefore the scope budget bounds scheduled
history reads, not response bytes, history length, or pages inside one scope.
Complete inventories are never replaced with a recent-history approximation.
Base inventories also have no fixed row-count bound. Actual cost remains unmeasured.
With 16,000 terminal history scopes, 32 per 300-second interval implies a nominal 41.7-hour
rotation, potentially longer with slow or failed reads. Feed notices still take
the targeted path immediately. This is a visible freshness tradeoff, not evidence
of five-minute recovery for every unannounced historical change. It is not active
freshness and is not a measured cold-start time. The model exposes `active` and
`history` groups with scope counts, unknown confirmation counts and oldest complete
confirmation timestamps. Active over-budget scopes become stale at their deadline;
the status transition is published, while the viewer ticks ages locally.
`historyScopes` remains the total maintained scope count; `estimatedSweepMs` now
describes only terminal rotation. See the [metadata contract](../README.md).
No scheduling estimate proves achieved freshness or acceptable read load.

The service subscribes before reading initial state. It processes incoming
changes while published reads execute in the background.
Immutable identities deduplicate; strict versions prevent older buffered rows
from replacing newer reads. Incomplete payload projections use the targeted
read path, even when their resource policy is enabled.

All pages must succeed before a collection replaces its inventory. An
incomplete read retains previous rows, records stale evidence, and cannot
prove absence. A successful detail read establishes that row only, never the
completeness of its collection. A failed or conflicting detail read marks its
collection stale; during a bootstrap, recovery or interval cycle, that
collection is read again before the cycle settles. Unknown schema versions fail the read.

Disconnects, missing sequence numbers, protocol errors and stalled heartbeat
delivery mark evidence stale. Reconnection starts a fresh subscription and
resumes recovery. The resumed recovery rereads only missing, incomplete or
stale scopes. Completely confirmed history keeps its completion credit, marked
unconfirmed since the outage until its next complete read. This includes closed
history that was compacted and then restored by a membership read; such
restoration does not add rereads to recovery or to the interval budget.
Rolling interval reconciliation recovers unannounced corrections,
topology changes, repairs and lost notices. An unfinished reconciliation does not
overlap another interval. Normal interval reads do not invalidate the entire map;
failed scopes retain their rows as stale or unknown. A disconnected feed still
invalidates all evidence, and successful reads cannot make it live while offline. A heartbeat sequence can include frames allocated but still queued,
so an ahead watermark alone does not establish loss.

Viewer publication compares derived model content and evidence state before
advancing the revision. Raw attest rows/notes stay internal; snapshots carry
actual evidence kinds, nullable counts, commit references and corrections.
Changes stream as ordered stable-ID upsert/remove deltas with full replacement
metadata. A new subscriber or one outside the retained history receives a full
model snapshot; otherwise it receives the missed delta frames in order. The
service retains up to 64 deltas, bounded to 16 MiB of encoded event data. Full
encoding is lazy and shared across subscribers.
Partial inventories cannot remove entities from uncertain projections. Timed
recent-mark expiry removes a visual mark, not its underlying source record.
Original notes and correction reasons are available through revision-pinned
on-demand evidence pages. Detail-only edits advance the model revision; mismatched
pagination returns HTTP 409 instead of mixing source versions. Idle age is
derived in the viewer from `idleSince`; recent mark expiry and reconciliation
have explicit deadlines. The five-minute clean-review rule compares recorded
attest timestamps, so it has no wall-clock expiry.

## Primary sources

- [Canonical public serializers and natural row versions](https://github.com/clickety-clacks/tightbeam/blob/8433d22fdf86027d62a34e9923501775225813ad/lib/tightbeam/state_resources.ex).
- [Read routes, page cursors and envelopes](https://github.com/clickety-clacks/tightbeam/blob/8433d22fdf86027d62a34e9923501775225813ad/lib/tightbeam/wire/router.ex).
- [Packaged CLI verb arguments](https://github.com/clickety-clacks/tightbeam/blob/8433d22fdf86027d62a34e9923501775225813ad/cli/src/args.rs),
  [dispatch and endpoint discovery](https://github.com/clickety-clacks/tightbeam/blob/8433d22fdf86027d62a34e9923501775225813ad/cli/src/dispatch.rs),
  [assignment and correction inventories](https://github.com/clickety-clacks/tightbeam/blob/8433d22fdf86027d62a34e9923501775225813ad/lib/tightbeam/assignments.ex),
  and [inspect's roles array](https://github.com/clickety-clacks/tightbeam/blob/8433d22fdf86027d62a34e9923501775225813ad/lib/tightbeam/gateway.ex).
- [Feed resource registry](https://github.com/clickety-clacks/tightbeam/blob/8433d22fdf86027d62a34e9923501775225813ad/lib/tightbeam/firehose/registry.ex)
  and [publisher projections](https://github.com/clickety-clacks/tightbeam/blob/8433d22fdf86027d62a34e9923501775225813ad/lib/tightbeam/firehose/publisher.ex).
- [Work-item transactional row-version increments](https://github.com/clickety-clacks/tightbeam/blob/8433d22fdf86027d62a34e9923501775225813ad/lib/tightbeam/work_items.ex).
- [Message rewrite during credential-failure settlement](https://github.com/clickety-clacks/tightbeam/blob/8433d22fdf86027d62a34e9923501775225813ad/lib/tightbeam/terminal_credential_failure.ex).
- [Change socket protocol](https://github.com/clickety-clacks/tightbeam/blob/8433d22fdf86027d62a34e9923501775225813ad/lib/tightbeam/wire/change_socket.ex).
- [Published package and checksums](https://github.com/clickety-clacks/tightbeam/releases/tag/v0.1.9%2B2908).

The downloaded macOS ARM64 package has SHA-256
`97f2960da8daf67ec316bdab0f246b1d304a52165ed5366500b8aced731fab1b`,
matching the release's `SHA256SUMS`. Both the external and bundled provenance
records identify the source commit above. These checks establish package
identity; they do not establish runtime correctness.

## Verification status and remaining evidence

The 83 passing mock tests provide synthetic service/viewer behavior evidence.
They do not prove actual browser interaction or retention, live-feed behavior,
representative-scale performance, real bootstrap completeness or read load.
The package checksum and source audit above establish identity and source
properties, not successful runtime operation.

Live read-only verification remains a later, separately approved post-merge
step. It should observe bootstrap completeness, ordinary payload application,
targeted reads, client reconnect/rebuild, and unannounced interval recovery.
Record the source and runtime versions, request and payload counts, bootstrap
time, event-to-model latency, realistic active-scope count, achieved active
reconfirmation time and read load. Actual browser rendering, interaction and
state retention also remain to be observed. A missed 30-minute active budget
at acceptable load remains an unresolved limit, not grounds to extend the
budget silently. The passing mock result does not substitute for these
observations or authorize live access.

### Event and publication cost

History summaries are cached by each inventory's data revision. Classification
and model projection reuse unchanged summaries; a read or applied payload
invalidates only its own scope. Summary contents preserve stage timestamps,
counts, authorship, commit references, live turns and recent marks. Raw notes
remain available only through the existing version-pinned detail endpoint.

The worker handles at most 128 queued events before checking maintenance, and
coalesces model publication to a 250 ms cadence. Bootstrap and recovery read
completions use that same cadence. Active confirmation and expiry deadlines
still run when the feed is idle. Building and encoding a candidate delta does
not hold the condition used to serve already committed snapshots and events.
During an uncommitted batch, evidence pagination returns the existing revision
mismatch response so clients retry against a committed revision.

This bounds repeated projection frequency, not total model size or upstream
latency. Projection still traverses compact scope summaries and visible rows;
a changed history may require rescanning that scope. The event queue remains
in memory. Real feed throughput, active sweep load and integrated rendering
measurements are separate from synthetic behavior verification.
