# Agent Consilium operations

The new controller uses only official subscription CLIs and its own SQLite database. It never imports the legacy OpenRouter backend. A discussion produces a candidate; applying it requires a separate instruction. No hosted monitoring or paid fallback is included.

## Install and access

Run the CI checks on the reviewed commit. Create an archive from that exact merged commit; add a `SOURCE_SHA` file containing the full commit hash and the locally built `frontend/dist`. Transfer over an existing authorized administrative channel, unpack privately, and run `sudo bash ops/install.sh <sha>`. The installer creates only dedicated service accounts, units and paths. Dependencies are hash-pinned. There is no public listener, DNS, shared database, existing-worker restart, token copy or `.env` edit.

The controller listens on `/run/agent-consilium/api.sock` (mode 0600, controller UID). Use an existing authorized admin SSH connection to run curl as the service user, or an admin-authenticated Unix-socket tunnel. `python ops/tunnel.py <existing-admin-ssh-host>` exposes the private panel at `http://127.0.0.1:8765` through an owner-authorized SSH pipe and fixed sudo-to-service-user relay. It creates no remote TCP listener and stops with Ctrl-C. Never chmod the socket to world-accessible or bind the API on public TCP. A single operator is authenticated by Unix socket DAC and SSH, not by a client-controlled owner header. Multi-tenant hosting is unsupported and must not be inferred from the internal owner column.

CLI, as controller user from the installed checkout:

```
venv/bin/python -m consilium.cli --db /var/lib/agent-consilium/runs.sqlite start /private/intake.json
venv/bin/python -m consilium.cli --db /var/lib/agent-consilium/runs.sqlite resume <run_id>
venv/bin/python -m consilium.cli --db /var/lib/agent-consilium/runs.sqlite status <run_id>
```

`start` seals and executes the intake; `create` only seals, and `resume` continues an existing run. API `POST /api/runs` starts asynchronously. API mutations require `X-Consilium-Client: 1` and a matching allowed local Origin. Never supply arbitrary executables, source file paths or URLs: source text and revision/hash manifests are imported by the authorized initiating client.

## Narrow MCP interface

The official MCP SDK stdio bridge exposes only `consilium_start`, `consilium_status`, `consilium_cancel`, `consilium_result` and `consilium_resume`. The static resource `consilium://intake-schema` describes the immutable request contract. It calls the same private API over its fixed Unix socket; there is no caller-selected host, file path, database, shell or arbitrary MCP proxy. Jobs remain owned by the API when a client disconnects. Result retrieval does not automatically acknowledge delivery or acceptance.

For an already authorized administrative stdio/SSH client, launch the bridge as the controller account through the existing admin channel:

```
ssh -T <existing-admin-ssh-host> sudo -n -u consilium env -i HOME=/var/lib/consilium PATH=/usr/bin:/bin PYTHONPATH=/opt/agent-consilium/current /opt/agent-consilium/current/venv/bin/python -m consilium.mcp_bridge
```

This is not a new sudo grant or public endpoint. A client without that existing authority must not use it as an access workaround. Web-only clients still require a separately supported authenticated transport/client capability; installing this bridge does not add a ChatGPT/Claude connector, OAuth scope, callback or cross-platform delivery guarantee. Do not edit global connector credentials or expose the private socket to make a client appear connected.

## Official worker authentication

Both workers have separate UIDs, private homes and provider credentials. Use the vendor-supported owner login for each dedicated worker. Do not copy another runtime's tokens or mount its home. Each worker needs its own official subscription login and an administrator-reviewed `worker.json` in its dedicated home containing `model` (an exact supported model ID), `auth_kind: "subscription"` and `extra_usage_disabled: true` after the owner has actually checked that policy. Actual model identity must be confirmed by provider reply metadata; the configured/requested model is not silently treated as observed identity. Missing identity metadata produces MODEL_IDENTITY_UNVERIFIED and requires a supported provider receipt adapter. Authentication must be proven with a bounded real call; file existence and CLI version are not proof of entitlement. Claude extra usage must remain off; the operator must confirm the subscription's extra-usage policy before enabling unattended calls. Existing API-key/cloud-provider environments are not inherited and API-key auth is rejected.

CLI executables live under `/opt/agent-consilium/vendor`. The installer may link the existing pinned Codex executable, never its credentials. Install Claude from the official native package, verifying its registry integrity. Record version and binary hash privately, do not commit vendor binaries or credentials. Verify the supported CLI flags with the installed version before activation.

Workers have private network namespaces. A local bridge can only reach the egress Unix socket; the egress service accepts HTTPS CONNECT only for explicit provider hosts on port 443, rejects private destinations and exposes no arbitrary shell/proxy API. New provider hostnames require a reviewed allowlist change; never disable the network namespace to fix connectivity. DNS IPs are resolved and checked before connecting. Vendor TLS verification stays intact. Built-in execution tools and inherited MCP servers are disabled; all phase context arrives over the fixed local socket.

## State, safety and recovery

Codex uses the official local App Server stdio protocol for each fresh ephemeral turn. Its receipt is labelled `cli_runtime_reported`: the runtime's resolved OpenAI model must match the pinned ID, the completed turn must belong to that thread, and any service model reroute fails closed. This is a CLI runtime receipt, distinct from Claude's provider `modelUsage` receipt and from model-authored text. No raw reasoning is retained. The parent still bounds the complete process group and kills it on disconnect or deadline. See https://developers.openai.com/codex/app-server/ for the protocol; installed generated schemas are the compatibility check.

Use status/list, cancel, pause, resume and result. The input, source baseline, original questions, crosswalk rationale, author answers/reviews, verdicts and events remain in the private SQLite journal. Hashes are validated before publication. A barrier opens only after both sealed outputs. Disputed merges remain separate. Both final verdicts are retained; consensus is never treated as factual verification. Unverified recorded decisions are demoted to VERIFY. Review mode is explicitly abbreviated: it skips debate rounds but retains question coverage, independent answers, reciprocal reviews, the automated discrepancy check and both final verdicts. The result labels this shortened cycle and keeps unresolved issues visible. Other modes use the full protocol.

Cancellation increments the fence, revokes the lease and closes the worker connection. A disconnected worker terminates its inference process group. A crashed controller preserves committed output; an inference dispatched without a committed output is explicitly uncertain and is never automatically replayed. Inspect the provider receipt first. If it is absent, only a new explicit owner decision may authorize continuation of the same missing slot as described below; otherwise keep the original partial or explicitly create a child. Do not delete the attempt to make resume green. Budget exhaustion never resets expenditure. Authentication/quota refusals proven before dispatch preserve checkpoints and can resume the same run after capability returns. Provider errors after dispatch remain uncertain even when their text mentions auth or quota.

### Owner reconciliation of a missing receipt

Before mutation, take the encrypted backup/isolated restore and preserve the run's source/intake/artifact manifest. Verify the old provider process group has exited, the socket has no active connection for it, no controller lease is live, and no completed reply exists in the journal or retained provider evidence. If a completed receipt exists, use normal explicit resume and its validator; replacement is rejected.

Only the existing owner administrative CLI supports `reconcile-missing <run> <stage> <author> --decision-id <stable-neutral-ID> --expected-fence <current> --expected-calls <current> --expected-attempt-fence <old> --confirm-worker-stopped --confirm-no-receipt`. This does not start inference. A separate normal resume is required. Do not expose it as an unconfirmed model retry tool. The current direct owner instruction must authorize this specific continuation. Preserve a lost/uncertain inference as possibly executed, not as zero usage.

The transaction checks the owned partial checkpoint, exact counters and missing slot, preserves the full prior attempt/error and artifact manifest hash in an immutable `recovery_decided` event, revokes the old fence, and authorizes one new attempt generation only for that slot. Before replacing the current attempt row, `attempt_archived` retains it in the immutable event journal. Existing source/accepted artifacts and intake remain immutable. Duplicate decision IDs return the same decision; changed arguments conflict. Late workers fail the lease/fence guard. New calls increment the original counter and stay under the original max_calls.

When explicitly authorized, `--extend-seconds 1..3600` records one bounded operational extension with old/new deadlines. It does not change immutable intake/deadline_seconds. A second deadline extension is refused. No SQL editing, receipt fabrication, wholesale retryable reset, or budget reset is part of recovery. The journal remains schema-v1, readable by the previous code; code rollback must retain all newer database writes and events.

If a later NEW direct owner repair instruction arrives after that operational window, the same owner CLI may explicitly add `--renewal-decision-id <new-human-instruction-ID>` with a bounded extension. Each fresh authority ID is consumed once and preserved in the immutable recovery decision; omission, repeated authority, changed decision parameters and exhausted original budget fail closed. This is not an automatic model renewal, a reset of earlier decisions, or an increase of max_calls. Record the human instruction in authenticated project knowledge before exercising this narrow administrative path.

Socket dispatchers acquire a separate private advisory lock per provider before connecting, so concurrent runs/processes do not collide with the socket's single-connection limit. Waiting remains cancellable and deadline-bounded; it sends no payload and never retries a payload that may have been sent. A dead dispatcher releases its lock. An uncertain old worker still requires shutdown/socket checks before explicit owner recovery.

EOF diagnostics also retain the child App Server exit status when known and an allowlisted stderr marker class. Marker classification is a hint, not proof of root cause or permission to replay. Arbitrary stderr still stays ephemeral and is never copied into shared logs or Git.

A negative child exit of SIGXFSZ identifies the OS per-file size limit, not a provider quota or memory failure. Official CLI local state/WAL on long structured turns can exceed the old 4MiB ceiling. Dedicated workers now have a bounded 16MiB per-file ceiling; IPC input/output remain separately capped at 2MiB, and existing memory/CPU/runtime/network/identity controls remain unchanged. Safe diagnostics record only size/count/limit metadata, never file paths, names, contents or symlink targets. Preserve the uncertain attempt and require owner reconciliation before a replacement generation after this fix.

Worker diagnostics persist only allowlisted metadata (stage, context hash, times, PID/exit, fixed protocol code) under each existing private worker home `diagnostics/worker-events.jsonl` mode0600, max1MiB; full journals stop appending without deleting older evidence. Failure metadata also travels to the controller's immutable inference_error event. No raw stderr, prompts, arbitrary provider messages or hidden reasoning are persisted. App Server stderr is ephemeral under the worker's existing file/resource limits, while the parent keeps timeout/process-group isolation. An old failure whose stderr was discarded stays unattributed; a later successful continuation does not prove its original cause.

Source snapshots are immutable. There is no live unrestricted SU-search adapter. The initiating client uses its own authorized read tools and records ref/revision/hash/date/classification. Before relying on the result, the client must compare current critical source revisions against the baseline. Changed sources require a new child run or explicit delta review; never overwrite the existing source body or promote stale results silently.

The durable outbox binds completion to the original client/conversation and result hash. `GET result` is retrieval, not delivery acknowledgement. POST `ack` only after observing the result at that exact origin. Duplicate ACK is idempotent. CLI/panel pull works without a background watcher; no undocumented ChatGPT/Claude private API, webhook or new visible chat is used. Platforms without a verified delivery adapter must report DELIVERY_UNAVAILABLE. A final message from an interactive implementation agent does not prove unattended platform callback delivery.

## Backup, restore and rollback

Synthesis preserves original answers as historical proposals and displays each latest review amendment separately with reviewer, target author and hash. An amended row cannot be labelled compatible, and `accepted_wording` remains null before operator acceptance. Compatible proposals do not approve their policy assumptions. Late objections remain in reviews and final verdicts.

For a finalized candidate requiring a controller-only synthesis repair, the owner CLI supports `resynthesize <parent_run> <new_request_id>`, followed by explicit resume of the returned child. It clones the immutable intake, records contamination/reuse provenance, validates and copies sealed pre-synthesis research with exact hashes, retains the parent's final objections and requests two new verdicts on the new candidate hash. It does not claim a new blind pass, mutate its parent or replay research. This fixed local operation is not an arbitrary artifact-import API.

COMPLEMENTARY reviews may explain the useful addition in `reason` without a replacement in `amendment`: compatible synthesis retains both original answers. DISCUSS still requires an exact proposed amendment. This distinction avoids inventing disagreement or forcing edits merely to satisfy the wire contract.

Explicit resume revalidates an existing completed private receipt before considering a new dispatch. If it passes the current validator, only the accepted artifact is committed; if it fails, the run stops again without inference. This permits an audited validator repair to recover completed work. Missing receipts remain uncertain and cannot be replayed. OPEN/NONE explanations belong in answer text; they need not invent assumptions. A minimum explanatory length is only a syntactic guard, not semantic or factual verification.

Completed worker replies are first sealed as private `receipt:<stage>` artifacts after secret-pattern rejection. If semantic/schema validation fails, the receipt remains available for owner reconciliation while the accepted stage stays absent. These receipts are never phase inputs, never bypass validation and never authorize automatic replay. Coverage confirmation explicitly enumerates the whole final catalogue, including the other author's questions; objections remain separate.

`sudo <release>/venv/bin/python <release>/ops/backup.py /var/lib/agent-consilium/runs.sqlite /var/backups/agent-consilium` takes a SQLite online snapshot, encrypts it using the root-only key, decrypts into an isolated temporary directory and compares every table plus all immutable artifact hashes. It never restores over production. Retain the encryption key separately from encrypted archives under existing private backup policy; an encrypted archive without that key is not recoverable. This service does not silently alter global backup jobs.

Before upgrading, require a successful encrypted backup/isolated restore and a working previous release. Run `sudo bash <release>/ops/rollback.sh` to switch the code pointer back while retaining the same compatible schema-v1 journal. The first-install rollback stops only the dedicated service and sockets, preserving code/data. Test stop/start and compare the journal before handover. Never restore an old database over new writes. Future schema changes need an explicit migration/rollback contract and compatible reader.

Inspect `systemctl status agent-consilium consilium-egress consilium-codex.socket consilium-claude.socket`, the private status endpoint and run receipts. Health reports the controller, not subscription readiness or a successful real council. No schedules are installed. A bounded service awaiting authentication is not an accepted production product.

## Extension contract

Add a fixed provider adapter with a distinct UID/home, fresh session, no tools/MCP, explicit egress hosts, bounded timeout, strict `Reply` and phase schemas. Preserve source/author identity and never change the controller state from a worker. Add synthetic barrier/recovery/ACL tests and a real bounded provider capability test. More providers cannot decide truth by majority. A client adapter must prove origin binding, duplicate suppression and acknowledgement; never proxy arbitrary MCP calls.

## Attribution and license scope

The historical Council files retain their original attribution and history. No upstream LICENSE was present in the inspected repository; no blanket upstream license is inferred. Newly authored `consilium/`, `ops/` and `tests/` code is separately licensed in `LICENSE-CONSILIUM`. Do not describe that license as licensing historical upstream files or third-party CLI distributions.
# Native completion gateway

Optional `bash ops/install-native.sh <installed-SHA>` installs a fixed AF_UNIX
socket under the existing runtime directory. The remote OAuth MCP container can
reach it through its existing `/runtime` mount. The socket is mode 0600 for the
existing runtime UID 1000; each accepted connection executes as `consilium`, in a
private network, without worker credentials. It accepts only start, status,
result, resume and cancel operations against the private local API. It does not
accept caller URLs, paths or shell commands.

Native clients own completion tracking in the originating conversation: ChatGPT
uses the `consilium.completed` exact-run event; clients negotiating the modern
MCP Tasks extension use `consilium_wait`. Legacy clients retain explicit reads.
Tracking cancellation does not cancel inference. Neither transport grants
implementation or human acceptance. Completion evidence requires an observed
native response, not only a successful webhook or task handle.

Rollback: stop `consilium-native.socket` before reverting to a release without
the gateway module. Preserve the run journal, OAuth grants and all worker homes.

