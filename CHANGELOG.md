# Changelog

## Unreleased

- Prepare CMake development libraries and declared Python wheels in cached images before running offline tests. See [Workflow v0.32](docs/workflows/v0.32/README.md).

- Discover offline test commands in pinned READMEs, project manifests and GitHub Actions workflows, and record which admission checks each candidate reached. See [Workflow v0.31](docs/workflows/v0.31/README.md).

- Add opt-in repository admission after issue screening and an offline baseline. See [Workflow v0.30](docs/workflows/v0.30/README.md).

- Support bounded functional repairs in C, C++ and Rust, with a pinned native regression and offline compiler verification in both schedulers. See [Workflow v0.29](docs/workflows/v0.29/README.md).

- Run checkout and uv setup on Node.js 24 across all CI jobs. See [CHG-20261204-005](docs/workflows/changes/2026-12-04-005-actions-runtime.md).

- Publish the complete v0.28 source snapshot with one public configuration template, atomic first-time setup and installed-wheel checks. See [CHG-20261204-003](docs/workflows/changes/2026-12-04-003-configuration.md).
- Preserve the single SQLite query for ordered task lists across the scheduler and status views. Share row decoding and test the query count with and without filters. See [CHG-20261204-004](docs/workflows/changes/2026-12-04-004-task-reads.md).

- Configure the per-repository in-flight limit and retry one settled daily repair with an operator-corrected Python regression. See [Workflow v0.28](docs/workflows/v0.28/README.md).

- Mark the hardened optimization checkpoint with annotated Git tag `v0.3.1-opt.1` (target commit `c582060`); retain Python package `0.3.0a1` and Workflow v0.6. See [CHG-20261204-001](docs/workflows/changes/2026-12-04-001-version-marker.md).

- Support bounded JavaScript source repairs with a pinned Node.js regression and independent offline Docker verification. See [Workflow v0.27](docs/workflows/v0.27/README.md).

- Read the daily coordination target from the configured new PR publication limit. See [Workflow v0.26](docs/workflows/v0.26/README.md).

- Verify and publish an explicitly pinned regression update on its existing PR after a maintainer requests changes. See [Workflow v0.25](docs/workflows/v0.25/README.md).

- Recover a retained first-repair patch in the original batch after an installation route change or for upstream-required regression placement. See [Workflow v0.24](docs/workflows/v0.24/README.md).

- Give the Docker installation relay an opt-in route through a trusted HTTP CONNECT proxy on the host. Keep the existing PyPI hostname allowlist and offline tests. See [Workflow v0.23](docs/workflows/v0.23/README.md).

- Recognize a maintainer’s assignment confirmation when GitHub verifies the configured contributor is the sole assignee. Targeted discovery can recheck the corresponding claim-related skip. See [Workflow v0.22](docs/workflows/v0.22/README.md).

- Recover one explicitly authorized, ticket-bound PR revision to move its regression into an existing test class while preserving the prior source patch and existing tests. See [Workflow v0.21](docs/workflows/v0.21/README.md).

- Give pinned GitHub archive downloads a separate retry window and let the Docker dependency install stage use up to ten minutes within its existing task deadline. Allow one explicit retry after a confirmed archive startup failure in the same extra PR batch. See [Workflow v0.20](docs/workflows/v0.20/README.md).

- Keep ingesting GitHub notifications during a native repair and defer detailed PR observation until the repair slot is free. See [Workflow v0.20](docs/workflows/v0.20/README.md).

- Restore PyPI installs when host DNS returns synthetic addresses. The Docker relay uses a verified HTTPS DNS fallback for the two existing PyPI hosts. See [Workflow v0.19](docs/workflows/v0.19/README.md).

- Clarify monitored tool result fields and how native workers build a verified handoff from a workspace snapshot. See [CHG-20261127-004](docs/workflows/changes/2026-11-27-004-worker-handoff-guidance.md).

- Recognize deterministic verdict and artifact-scope statements as product requirements during contribution preflight. See [CHG-20261127-005](docs/workflows/changes/2026-11-27-005-runtime-vs-authorship.md).

- Recognize explicit pull request targets in numbered contribution instructions, including the combined push-and-open step. See [CHG-20261127-003](docs/workflows/changes/2026-11-27-003-numbered-pr-target.md).

- Resume an independently validated assigned issue after a pre-write GitHub permission block using its original ticket, contributor account and extra PR request. See [Workflow v0.18](docs/workflows/v0.18/README.md).

- Treat generic feature-branch and local checkout advice as setup guidance during contribution preflight. See [CHG-20261127-002](docs/workflows/changes/2026-11-27-002-feature-branch-advice.md).

- Observe one existing PR on demand and support a scoped review that moves verified regression methods into an authorized upstream test class. See [Workflow v0.17](docs/workflows/v0.17/README.md).

- Allow one explicit native retry for a settled safe-read failure within the same extra PR request. Retain the original regression and rerun independent verification. See [Workflow v0.16](docs/workflows/v0.16/README.md).

- Allow a native repair to update literal expected values in one operator-authorized upstream test method, with a separate failing regression and independent verification. See [Workflow v0.15](docs/workflows/v0.15/README.md).

- Harden reliability, file permissions and local query performance while preserving Workflow v0.6 contracts: keep verified publications recoverable on `RateLimited` in `desktop.finish()`, bound `WorkerTools._run()` retries by `worker_expires`, avoid misclassifying typed errors such as `RateLimited(404)` as HTTP 404, enforce `before_read`/deadlines on CI log fetches, handle already-exited process groups safely, eliminate SQLite N+1 queries and add indexes, close `0o600` atomic-write permission windows, speed up patch diffing, tolerate Docker CLI warnings in `evaluation.resolve_image()`, and handle DNS/non-blocking errors in the PyPI proxy. See [CHG-20261120-001](docs/workflows/changes/2026-11-20-001-reliability-perf-hardening.md).

- Support an explicitly scoped issue assigned solely to the authenticated contributor, with a fresh ownership check at admission and publication. See [Workflow v0.14](docs/workflows/v0.14/README.md).

- Independently revalidate an unchanged retained source handoff once within its original lease. Treat Grimp cache data produced by pristine checks as test output. See [Workflow v0.13](docs/workflows/v0.13/README.md).

- Measure native safe-read time independently from controller ledger contention while checking the worker lease after accounting. See [CHG-20261113-005](docs/workflows/changes/2026-11-13-005-read-accounting.md).

- Ignore branch deletion flags and threshold-setting terminology when detecting ambiguous PR base instructions. See [CHG-20261113-004](docs/workflows/changes/2026-11-13-004-branch-terms.md).

- Recognize missing model-provider diagnostics in maintainer issue text while retaining independent contribution restrictions. See [CHG-20261113-003](docs/workflows/changes/2026-11-13-003-provider-diagnostics.md).

- Run explicit requests for extra PRs against a per-request publication count, including recovery across days and follow-up revisions. The daily heartbeat retains its own budget. See [Workflow v0.12](docs/workflows/v0.12/README.md) and [CHG-20261113-002](docs/workflows/changes/2026-11-13-002-extra-requests.md).

- Wait for native chat attachment before opening a repair workspace, distinguish read timeouts from lease expiry, and recognize offline test requirements. See [Workflow v0.11](docs/workflows/v0.11/README.md).

- Support scoped discovery, screened native repairs and optional uncapped attempts, model time and open PR capacity. See [Workflow v0.10](docs/workflows/v0.10/README.md).

- Scope periodic autopilot PR observations to configured repositories. See [Workflow v0.9](docs/workflows/v0.9/README.md).

- Let worker bookkeeping wait briefly for a busy controller lock. See [CHG-20261106-002](docs/workflows/changes/2026-11-06-002-tool-lock.md).

- Screen maintainer guidance, requested files and the target branch before reserving new repair attempts in both schedulers. Verify and publish against the admitted upstream branch. See [Workflow v0.8](docs/workflows/v0.8/README.md) and [CHG-20261106-001](docs/workflows/changes/2026-11-06-001-preflight.md).

- Add a Docker-backed, offline `rehearse` command for 10 synthetic autopilot acceptance scenarios, CI acceptance summaries, and a source-backed project/résumé showcase. Preserve Workflow v0.7 and all live runtime contracts. See [CHG-20261102-004](docs/workflows/changes/2026-11-02-004-autopilot-rehearsal.md).

- Add an optional Chinese local UI with overview, task search/details, scoped feedback, explicit first-time configuration and existing pause/resume controls. Ship browser assets with Python and a Finder launcher; preserve original CLI/autonomous paths, budgets and stop confirmation. See [Workflow v0.7](docs/workflows/v0.7/README.md) and [CHG-20261102-003](docs/workflows/changes/2026-11-02-003-local-ui.md).

- Mark the reviewed source checkpoint with annotated Git tag `v0.3`; retain Python package `0.3.0a1` and Workflow v0.6. Record the actual tag target and authorized origin push scope in [CHG-20261102-002](docs/workflows/changes/2026-11-02-002-version-marker.md).

- Record local dependency-complete commit batches and actual Git locators for Workflow v0.3–v0.6, verify exported staged snapshots, and distinguish current checks from prior full-suite/Docker evidence. No runtime contract or package release change. See [CHG-20261102-001](docs/workflows/changes/2026-11-02-001-local-commits.md).

- Keep each budget reservation's local day fixed through usage insertion/update, model accounting, native settlement/refunds and publication metadata, including midnight transitions; refresh native available time after environment preparation. This repairs the existing daily-limit contract without changing limits or runtime scope. See [the November 2 audit](docs/workflows/changes/2026-11-01-006-integrated-audit.md).

- Add Workflow v0.6 memory lifecycle: pinned expiry, supersession, scoped invalidation/deletion/audit, no-content tombstones, active-reference protection and safe derived-report invalidation. Add a frozen synthetic controller corpus with Docker-only candidate evaluation, explicit denominators and paired report checks. Consolidate cross-module validation and document remaining native-platform/model-evidence limits. See [CHG-20261101-004](docs/workflows/changes/2026-11-01-004-memory-governance.md), [CHG-20261101-005](docs/workflows/changes/2026-11-01-005-frozen-evaluation.md) and [CHG-20261101-006](docs/workflows/changes/2026-11-01-006-integrated-audit.md).

- Add Workflow v0.5 finalization time within the existing attempt deadline, cumulative observed-token accounting with unknown/partial coverage, pinned operator-supplied price estimates and per-call prompt/schema/model provenance. Preserve native stop confirmation and reject unverifiable configured usage limits. See [CHG-20261101-003](docs/workflows/changes/2026-11-01-003-finalization-accounting-provenance.md).

- Apply Workflow v0.4 error classification and bounded safe-read retries: pin retry policies, cap attempts/time/shared retry allowance, count monitored retries against tool guards, preserve cancellation and prohibit blind replay of mutations, commands, installs, verification or model sessions. Pause on authentication blockers and escalate known permanent publication failures while retaining verified artifacts. See [CHG-20261101-002](docs/workflows/changes/2026-11-01-002-classified-bounded-retries.md).

- Apply Workflow v0.3 tool guards: cap total attempted calls, repeated canonical requests per workspace, and consecutive calls without novel observed evidence; persist native WorkerTools activity and cancellation without releasing reservations before confirmed stop. Standalone limits abort model sessions and span model stages. Preserve legacy-job compatibility, independent verification and authorization; native host-tool bypass remains a documented limitation. See [CHG-20261101-001](docs/workflows/changes/2026-11-01-001-tool-activity-guards.md).

- Apply Workflow v0.2 controls: bind independent validation to patch/configuration inputs; revalidate legacy or stale source evidence; bound publication recovery with persistent attempts, a time window and capped backoff; persist native cancellation across pause/resume; preserve terminal states around publication. See [CHG-20261031-002](docs/workflows/changes/2026-10-31-002-workflow-controls.md). The full phase-queue design remains a documented proposal.

- Establish Workflow v0.1 as a separate, archived process baseline with diagrams, stage/evidence mapping, default rules, metric definitions, source hashes and a Git locator. Add per-batch change records, an index, a template and contributor/agent documentation conventions.

- Add bug-first discovery with an unlabelled fallback, explainable candidate ranking, configurable issue triage cooldown and assignment deferral. Both native and standalone scheduling retain full eligibility checks and unchanged budgets.
- Record remote PR outcomes independently of review text, preserving GitHub timestamps. Use only a capped prior-merge ordering bonus; do not infer rejection from closure or claim calibrated merge probabilities.
- Add a scope-aware offline HTML dashboard with escaped remote text, no external assets or write controls, current-head CI distinctions, queue reasons, feedback, budgets and job state.
- Add local runner preparation and cached, immutable-image isolation probes before native reservations. Independent validation continues using fresh target environments; no dependency/workspace snapshots are reused.

- Add durable versioned feedback memory, conservative cause hypotheses and preventive checklists for later native/standalone repairs. Archive historical maintainer reviews and late closed-PR feedback without authorizing revisions; expose read-only backfill and offline reports with evidence and local processing outcomes.
- Add scoped GitHub notification ingestion with conditional polling, server interval/rate-limit handling, atomic feed/inbox persistence, immediate state triage, priority review queue and periodic PR sweeps. The observer never invokes models or publishes.
- Add foreground notification monitoring, optional macOS LaunchAgent installation/removal and separately deduplicated local alerts; expose listener health in local desktop status.
- Generate concise PR explanations and validation summaries while retaining command transcripts in local evidence and disclosing Codex assistance.
- Separate description-only feedback from code revisions in native and standalone workflows. Explicit wording requests can update an existing verified PR body without source changes or another commit; ambiguous feedback can escalate for attention.
- Persist description-update intent for recovery, guard observed external edits/head changes/closure and new feedback, and reject CI feedback or file changes in description-only handoffs. Source revisions retain independent validation.

## 0.3.0a1 — 2026-10-30

Automatic operation with enforced runtime scope and confirmed native-chat lifecycle.

- Persist fixed-PR monitor identities or allowlisted autopilot scope. Scope applies to chat tickets, observation, publication recovery, notifications and standalone publication entry points; missing a CLI flag cannot expand a fixed monitor.
- Retain cancelling chats and their model reservations/serial slot until the coordinator records actual native termination. Add `desktop stopped`, late creation reconciliation and conservative 0.2 failed-lease migration; pause/resume cannot bypass confirmation.
- Add read-only `desktop status` for local scope, active jobs, budget/reset time and blockers, with no model/network activity.
- Safely upgrade vendor-managed skills with `install-skill --upgrade`, preserving configuration/extra files and refusing local modifications or linked paths. Interrupted resource upgrades can resume.
- Scope-aware startup prompts, explicit autopilot activation, scoped completion signals and idempotent notification acknowledgement.

Native termination acknowledgement is supplied by the coordinating App session, not independently attested by Python. Long-running unattended App operation and a real remote-CI revision round remain validation goals.

## 0.2.0a1 — 2026-10-30

Desktop-first autonomous contribution: configure once, automatically select issues, create a fresh native repair chat, independently verify and publish, and follow feedback.

- Bundled/installable `oss-contributor` Codex skill and one-time native heartbeat startup instruction; standalone App Server is optional.
- `desktop tick/attach/checkpoint/finish/fail/ack/setup/install-skill` controller interfaces, automatic allowlisted selection and monitor-only operation.
- SQLite native job leases, atomic attempt/model reservations, thread/cursor recovery, expired-job pause, strict assigned-path JSON handoffs and once-only budget settlement.
- Independent clean-container handoff validation and publication recovery without CLI model calls; immutable original regressions and previous-Head checks for revisions.
- Durable notification outbox, acknowledgement handling, quiet pending/approval waits, bounded fresh-chat revisions and no blind duplicate dispatch.
- New controller regression coverage and real Docker native-handoff integration coverage with simulated GitHub publication.

Limits remain explicit: native chats retain host tools; full unattended App longevity and a real remote-CI revision round are not established by fixture tests.

## 0.1.0a1 — 2026-10-30

First experimental public release.

- Typer/Pydantic CLI, empty default allowlist, GitHub discovery and conservative issue screening.
- SQLite task/event/quota persistence, JSONL mirror and interruption-aware publication.
- Codex CLI 0.140.0 App Server adapter with restricted dynamic tools and protocol compatibility checks.
- Non-root Docker runner, file bridge, PyPI-only installation proxy and offline repair/testing.
- Original-baseline and regression red/green verification in an independent clean container; patch limits and protected files.
- GitHub fork/branch/PR publication and current-head CI/maintainer feedback observation, bounded revisions and no automatic merging/comments.
- Mock/local fixture tests, opt-in Docker/live-model tests and package smoke checks.
- Documented native desktop chat workflow and three public submitted PR case studies.

Known limitations: live standalone model access remains blocked in the development account; desktop handoff/scheduling is a documented App-assisted workflow rather than a CLI integration; no independent security audit. See `docs/validation.md`.
