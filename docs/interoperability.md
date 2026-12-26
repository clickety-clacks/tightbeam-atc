# Scratch gateway interoperability

Run the existing mock suite and an opt-in real-response test through the same
canonical wrapper:

```sh
./scripts/test-interop.sh /absolute/path/to/gateway-package <source-sha> <build> <version>
```

Use an isolated test machine or VM with Python, Git, Node, the pinned
`requirements.txt` dependencies and a runnable supported harness CLI for gateway
preflight. The package must be built from the exact gateway source under test.
Confirm its provenance and digest before running; the test checks the running
version, build and source stamp. The runner calls `scripts/test.sh` unchanged.
Without the opt-in package setting, the regular suite skips the real-response test.

The test creates a fresh temporary home and gateway base, selects a loopback port,
starts the packaged gateway, and pairs a fresh scratch-only client to bootstrap
its first user and main chat session. The fixture bearer stays in memory, is
used only on that temporary chat connection, and is never passed to ATC.
It uses the ATC adapter's existing operator-login consumer with `asUser`, never a
device token for ATC reads. Work items and a deferred session wake are seeded
with public CLI commands. No existing base or provider credentials are used. The process and temporary data
are removed on exit, including the private boot log. Only version and count
summaries are emitted; raw command output and auth frames stay local.

Coverage includes complete REST and CLI inventories, work-item and session detail
reads, per-session turns/wakes/messages, protocol-2 org-wide feed authentication
and subscription, and delivery of newly created work items and a session wake.
The wake is scheduled in the future so no provider turn runs; the turns endpoint
is exercised as a complete empty history. Browser behavior, live organizations,
throughput, recovery under load and provider execution remain outside this
focused test.

## Draft release verification

Create the GitHub draft with the existing source-only release assets. Pin its
target to the full integrated commit, attach the versioned Git source archive
with its release directory prefix, and include `SOURCE_COMMIT` and `SHA256SUMS`.

Run **ATC release** from `main` with the draft release ID and publication
disabled. The workflow tests the exact draft source against the current and
preceding stable Tightbeam packages. It reports the generated compatibility
line, the draft notes, detectable removals from the documented endpoint surface,
and the release review token. A completed run leaves the draft unpublished.

The independent release reviewer checks the generated notes, compatibility
evidence, and breaking changes, including behavior beyond the endpoint detector.
The reviewer is a session that did not produce the release. It posts the exact
review token as a comment on the merged candidate pull request, and may use the
same GitHub account that produced the release. Changes to the candidate, notes, evidence identities or
breaking-change signals require a fresh confirmation.

After the usual release approval, use the same workflow with publication
enabled, the candidate pull request number, and the login that posted the confirmation. The workflow reruns compatibility
and verifies the reviewer comment for the exact result before publishing the
existing draft. Use this workflow for the publication step.

## Pull request journeys

The tests workflow builds a fresh Linux harness on every pull request and push
to main. The journeys job runs these paths from the checked-out revision:

| Component | Journey |
| --- | --- |
| Browser viewer and HTTP service | Chromium opens the served page, saves a search, reloads and reopens the card, then deletes it and checks the HTTP inventory. |
| Service, model and upstream adapter | The current stable gateway package runs in a scratch base. The existing interop wrapper exercises inventories, history and feed delivery and runs the full native suite. |
| Source package and operator skill | Unpack the committed Git archive, install its skill in scratch, follow the documented help and state reads against loopback, then open the packaged viewer. The example systemd unit is deployment documentation. |
| Release tooling | Native release-gate tests exercise evidence and review checks. Draft verification runs both supported gateway versions through the same package verifier. |

For a shared Linux guest, run `./org-e2e/run`. The launcher uses the controller
path in `ORG_E2E_RUNNER` when set. Otherwise it finds the `org-e2e` executable
on `PATH`. It initializes the shared scaffold in a fresh staging directory, archives committed HEAD
and stages the source checksum, exact gateway package and its release identity before submission. The guest supplies
Node, Chromium, Python and a supported harness CLI. The guest needs outbound access
for Python dependencies. The submission client fetches public release assets. The job logs the ATC and
gateway revisions and journey results. The allocator removes the guest overlay
and staged inputs. CI uses the same journey with a fresh checkout.

For each code change, the independent modifier identifies the changed behavior
and its journey on the PR, adds assertions where coverage is missing, and
reports the tested revision, results and any skipped legs.
