# Implementation Milestone Review — Voice & HUD Subsystems

**Date:** 2026-12-17
**Reviewer:** reviewer agent
**Scope:** The current working tree against `.claude/crew/spec.md`,
`.claude/crew/api-contract.md`, `docs/voice-hud-integration-plan.md`,
`docs/hud/hud-architecture-plan.md`, `.claude/crew/decisions.md`,
`ARCHITECTURE.md` and `ROADMAP.md`.

---

## Summary

| Severity | Count |
|----------|-------|
| Must fix | 1 |
| Should fix | 1 |
| Nice to have | 0 |

The security design holds. Voice never bypasses the gate and never approves;
the HUD is loopback-only, token-gated and Host-checked; the token travels in a
URL fragment and is cleared from the address bar; the panel renders the gate's
`detail` string verbatim; a HUD disconnect mid-prompt is a denial; a timeout is
a denial; CRITICAL always asks and names the exact target; one question, one
surface; no duplicated events; no state lives only in the HUD; no test hits the
network.

All three suites pass as reported:
- Python: **1316 passed, 6 skipped**
- HUD Vitest: **9 files, 47 tests passed**
- HUD build: **green**

All ten findings from the previous review are now genuinely fixed and verified
against the code (see *Previously reported, now resolved*).

One **new** defect was found by live probing, in the agent path: two
concurrent turns — a browser turn and a terminal turn — still duplicate the
owner's question in the transcript, and they share one tool-call budget and one
wall clock. D34 fixed the *conversational* path but not the agent path, because
the agent path commits by a **slice** of shared state rather than by
`request_id`. The coordinator's own hypothesis — that this was a defect in the
offline probe harness in `scripts/approval_flow_check.py` — is **not** what I
found: the harness's stub provider is a test fixture and is not implicated.
The defect is in the shipped runtime code.

---

## Must fix

### 1. In the agent path, two concurrent turns duplicate the owner's question and share one run budget
**File:** `casper/intelligence/central.py:379-380` and `:411` (`before = len(self._engine.history)` → `self._orchestrator.set_history(self._engine.history)` → `self._engine.commit(self._orchestrator.history[before:])`); `casper/orchestration/orchestrator.py:133` (`self.limits.reset()`), `:273-281` (`_commit` appends to the shared `self.history`)

**Failure scenario — the duplicated question.** D34 fixed the conversational
path: `ConversationEngine.turn_messages(request_id)`
(`casper/conversation/engine.py:244-257`) reads a turn back by its `request_id`.
But the agent path never uses `turn_messages`. `central.py:379` captures
`before = len(self._engine.history)`, then `central.py:380` copies the whole
history into the orchestrator's **shared** `self.history` field, then
`central.py:411` commits `self._orchestrator.history[before:]` — a **slice of
shared mutable state**, exactly the pattern D34 was written to abolish.

Reproduced live in this review with a per-request provider (no shared-script
artifact) and two turns started concurrently:

```
req1=9924785c (HUD)    req2=b8118692 (terminal)

>>> HUD start
>>> TERM start
  engine.commit(3 msgs): user:'write a.txt from HUD'@9924785c, tool:...@9924785c, assistant:'done from HUD'@9924785c
<<< HUD done
  engine.commit(6 msgs): user:'write a.txt from HUD'@9924785c, tool:...@9924785c, assistant:'done from HUD'@9924785c,
                        user:'write b.txt from terminal'@b8118692, tool:...@b8118692, assistant:'done terminal'@b8118692
<<< TERM done

FINAL engine.history:
  [0] user: 'write a.txt from HUD'         @9924785c
  [1] tool: "write_file(...)"              @9924785c
  [2] assistant: 'done from HUD'           @9924785c
  [3] user: 'write a.txt from HUD'         @9924785c   <-- DUPLICATE
  [4] tool: "write_file(...)"              @9924785c   <-- DUPLICATE
  [5] assistant: 'done from HUD'           @9924785c   <-- DUPLICATE
  [6] user: 'write b.txt from terminal'    @b8118692
  [7] tool: "write_file(...)"              @b8118692
  [8] assistant: 'done terminal'           @b8118692
```

The terminal turn's commit re-commits the HUD turn's three messages, because
the orchestrator's shared `history` grew between the two runs. The duplicated
messages carry the **correct** `request_id`, so `turn_messages()` cannot
filter them out: `turn_messages(req1)` returns **6** messages (two user
messages, two tool messages, two answers). The transcript therefore shows the
owner's question twice — the exact defect the previous review's finding 3
reported, still present on the agent path.

The transcript's own rule is broken: *"the transcript holds questions that were
answered, and nothing else"* (`casper/conversations/manager.py:22`). The HUD's
`fromSnapshot` de-duplication cannot help either, because the duplicate carries
the same request id as the original.

**This is reachable in the shipped system.** `casper/hud/server.py:798` runs
each browser turn as `asyncio.create_task(self._run_request(request))` — a
fire-and-forget task on the **same event loop** where the terminal's turn runs
(`casper/cli.py:1241`, `async for text in intelligence.stream(request)`). D33
made the terminal's *read* non-blocking, which means the terminal now yields to
the event loop between reading a line and streaming the answer — so the two
surfaces overlap *more* readily than before, not less. A browser turn arriving
during a terminal turn is the ordinary case.

Scoped comparison, same probe, agent path vs conversational path:

```
### AGENT path (orchestrator set) — concurrent HUD + terminal
  turn_messages(req1) len : 6  (user msgs: 2)   >>> TRANSCRIPT DUPLICATES THE QUESTION: True
### CONVERSATIONAL path (no orchestrator) — concurrent HUD + terminal
  turn_messages(req1) len : 2  (user msgs: 1)   >>> TRANSCRIPT DUPLICATES THE QUESTION: False
```

The conversational path is clean; only the agent path duplicates.

**Failure scenario — the shared run budget.** `Orchestrator.limits` is a
single `RunLimits` instance (`orchestrator.py:133`, `self.limits.reset()`),
and `RunLimits` holds the tool-call counter and the wall clock
(`casper/orchestration/limits.py:44-46`). Two concurrent runs share it.
Verified directly:

```
  run A after 3 tool calls: tool_calls=3
  run B starts (limits.reset()): tool_calls=0   <- run A's count is GONE
  run A has now spent 6 tool calls total, but the shared counter says 3
  limit tripped after 8 tool calls (not 8 per run, but 8 total for BOTH runs)
  run A elapsed before B starts: 0.80s
  run A elapsed after B starts : 0.00s   <- run A's clock was RESTARTED
```

So D27's per-run limits are not per-run when two turns overlap: the tool-call
budget becomes a **session** budget of 8 across both turns, and one turn's
`reset()` restarts the other's wall clock. The second symptom is a limit
*under*-enforcement; the first (the shared counter being reset mid-run) is a
limit *over*-enforcement that can let one run exceed 8 tool calls.

**Suggested fix (smallest complete change):** give the engine one
`asyncio.Lock` around the agent path, so only one agent run is in flight at a
time — the orchestrator's `history` and `limits` are then genuinely per-run.
The lock belongs in `central.py:_stream_agent` (or in the orchestrator's
`run`), acquired around `set_history` → `run` → `commit`. Two complementary
changes make it correct rather than merely serialised:

1. Make `RunLimits` per-run — construct it inside `Orchestrator.run` instead
   of resetting a shared instance (`orchestrator.py:133`).
2. Replace the slice commit with a `request_id`-keyed commit, so the fix
   survives any future concurrency: have the orchestrator return the messages
   it produced for this run (it already does — `RunResult.messages`,
   `orchestrator.py:233`) and commit exactly those, rather than
   `self._orchestrator.history[before:]`.

The lock alone is the minimum that restores correctness; changes 1 and 2 make
the mechanism match D34's stated principle rather than relying on serialisation
to hide it. **Note for the implementer:** `Orchestrator` is a
`@dataclass` and `set_history`/`_commit` are read-only attributes in this
build, so any fix must go through the existing API or a reviewed change to
the dataclass.

---

## Should fix

### 2. The `permission.decision` event carries no `prompt_id`, so the reducer falls back to matching on the tool name
**File:** `casper/permissions/gate.py:144-154` (the `_emit("permission.decision", {...})` payload has `tool`, `tier`, `decision`, `reason`, `agent` — no `prompt_id`); `hud/src/state/reducer.ts:355-371` (the match)

**Failure scenario:** The reducer removes a pending prompt on
`permission.decision` by `prompt_id` when the event carries one, and
otherwise falls back to `request_id` + `tool`:

```ts
const pending = state.pendingPermissions.filter((p) => {
  if (promptId) return p.prompt_id !== promptId;
  if (requestId && p.request_id && p.request_id !== requestId) {
    return true;
  }
  return p.tool !== tool;
});
```

The gate never emits `prompt_id`, so the fallback always runs. It is correct
today because the fallback also compares `request_id` — but the fallback's
last resort (`p.tool !== tool`) removes **every** pending prompt for that tool
whose `request_id` is missing or matches. Two outstanding questions for the
same tool on the same request — which the composite permits, since it routes
one question at a time but does not serialise the gate's `check()` calls
across turns — would both be removed by one decision, and the second question
would disappear from the panel without ever being answered. The owner's second
question is then answered by a button that is no longer on screen.

This is a latent correctness gap, not a live exploit: the `request_id`
comparison catches the single-question case that the current code produces.

**Suggested fix:** carry the `prompt_id` on the decision. The gate's
`_ask` path already has the prompt in hand (the composite creates it), so the
cleanest route is for `HudApprovalPrompt` to expose the id it used and the
gate to include it in the event payload — one field on `PermissionDecision`
(the integration plan §5.2 already identified this class of gap for
`request_id`) plus one line in `gate.py:146-153`. The reducer's `prompt_id`
branch then becomes the primary match and the tool-name fallback can be
dropped.

---

## Nice to have

**No findings.** The previous review's nice-to-have items (probe scripts and a
committed token file) have been cleaned up: `scripts/` now holds only
`approval_flow_check.py`, `closeout_audit.py`, `demo_m8_stage1.py`,
`hud_asset_check.py`, `live_m7.py` and `live_m7_config.toml`; the four
`_probe_*.py` scripts and the `.tmp_hud_*` files are gone; and `.gitignore`
carries `*.tmp` (line 23) and `.tmp_*` (line 24).

---

## Previously reported, now resolved

All ten findings from the 2026-12-16 review were re-verified against the
current code. Each is fixed.

| # | Finding | Evidence verified |
|---|---------|-------------------|
| 1 | `/memory` commands broken: coroutine not awaited, `_confirm_clear` missing | `casper/cli.py:1148` `await _memory_command(...)`; `cli.py:897-899` reads the confirmation via `_read_line`; `_read_line` (`cli.py:493-505`) uses `asyncio.to_thread(input, prompt)` per D33. `_confirm_clear` no longer exists anywhere in the repo — the grep for it returns only this review file. 13 `TestMemoryCommands` tests pass. |
| 2 | Frontend does not compile: unused `meta` local in reducer | `hud/src/state/reducer.ts:205` — the `meta` line is gone; `npm run build` runs `tsc --noEmit && vite build` and succeeds. |
| 3 | Overlapping HUD + terminal turns duplicate messages under the wrong `request_id` | **Partially fixed — see Must-fix #1.** The conversational path is fixed: `cli.py:1162-1163`, `:1210-1211`, `:1222-1223`, `:1264-1266` and `hud/server.py:874-879` all use `engine.turn_messages(request_id)`, and D34 is recorded at `ARCHITECTURE.md:56`. The *agent* path still commits by a slice (`central.py:411`) and still duplicates — reproduced live. The old report's "wrong `request_id`" symptom is gone (duplicates now carry the correct id); the duplicate itself remains on the agent path. |
| 4 | HUD setting shown as applied then lost | `casper/cli.py:1367` computes `settings_path` as `args.settings` or `default_data_dir() / "settings.json"` — the same path `UserSettings.load` reads (`core/config.py:273-276`); `cli.py:1462` passes it to `_build_hud`; `hud/server.py:533-534` writes it back. |
| 5 | `default_model` settable from the HUD but read by nothing | `casper/cli.py:1424-1428` passes `settings.default_model` into `_build_registry` and `_build_router`; `cli.py:274` `default = default_model or config.provider_model`. The SettingsPanel labels it "takes effect at the next start" (`SettingsPanel.tsx:117-118`), which is accurate — the router is built once at startup. |
| 6 | ROADMAP 7.6, 7.7 and the Phase 7 Definition of Done claim more than the HUD ships | `ROADMAP.md:714` and `:715` now read "**Partly done:**" and name what is missing; `ROADMAP.md:739` is unchecked with the explanation "They can be browsed and read. The HUD has no export and no delete for either — see 7.6 and 7.7." |
| 7 | `subsystem.health` in the vocabulary but never emitted | `casper/core/lifecycle.py:89-98` `_publish_health(name, health)` emits `subsystem.health` on the bus, and it is called at `:121`, `:132`, `:160` and `:166` — on a subsystem failing to start, starting, stopping and stopping. The core owns this event per D32. |
| 8 | Provider-call projection has an endpoint and a client function but no screen | `hud/src/components/agents/ProviderTrace.tsx:18` imports `getProviderCalls` and renders the calls; `hud/src/components/agents/AgentMonitor.tsx:7` imports `ProviderTrace` and renders it at `:58`. Covered by `hud/tests/ProviderTrace.test.tsx` (4 tests, passing). |
| 9 | Probe scripts and a live token file in the working tree | `git status --short --untracked-files=all` returns nothing matching `probe`, `_token` or `.tmp`. `scripts/` holds only the six listed scripts. `.gitignore:23-24` carries `*.tmp` and `.tmp_*`. |
| 10 | The reducer's tool-activity list grows without bound | `hud/src/state/reducer.ts:49` `MAX_ENTRIES = 200`; applied to `tools` (`:304` and `:325`), `permissionHistory` (`:388`) and the local-turn map (`:163`, and `capMap` at `:57-61` used by `store.ts:103`). Regression test present in `hud/tests/reducer.test.ts`. |

**Also verified as fixed since the last review (not previously reported as
findings):**

| Change | Evidence |
|--------|----------|
| D33 — a surface's terminal read must not block the shared event loop | `ARCHITECTURE.md:55` records the decision. `casper/cli.py:493-505` `_read_line` uses `asyncio.to_thread(input, prompt)`. The three terminal reads all go through it: the permission prompt (`cli.py:486`), the memory-clear confirmation (`cli.py:897`), and the main input loop (`cli.py:1079`). No `input()` call remains on the event loop. |
| D34 — a turn is identified by its `request_id` | `ARCHITECTURE.md:56`. `casper/conversation/engine.py:244-257` `turn_messages`; `engine.py:347-350` stamps the `request_id` onto the committed user and assistant messages; `orchestrator.py:273-281` stamps it on the agent path's messages. |
| `HTTPStatus.UNAVAILABLE` (nonexistent) → `SERVICE_UNAVAILABLE` | `casper/hud/server.py:775` and `:908` both use `HTTPStatus.SERVICE_UNAVAILABLE`. |
| The default voice name | `README.md`, `ARCHITECTURE.md` and `hud/tests/fixtures.ts` all use `am_michael`; the removed `deep_male_warm` appears nowhere in the tree. |
| The settings panel labels the startup-only toggles | `hud/src/components/settings/SettingsPanel.tsx:18-24` marks all five booleans restart-required, `:26-29` marks both numbers, and `:114-119` labels `default_model`. The rendered text is "(takes effect at the next start)". |
| The approval flow, verified live in all three states | `scripts/approval_flow_check.py` exercises the HUD panel asking and answering (step 1), a HUD disconnect mid-question resolving as a denial (step 2), and the terminal taking over when there is no HUD (step 3). |

---

## Verified Security Properties (No Findings)

| Property | Status | Evidence |
|----------|--------|----------|
| Voice optional, never bypasses the gate, never approves | Pass | `casper/voice/subsystem.py:12-15` (module docstring) and `:330-338` `announce_permission` — it only speaks a notice and moves to `blocked`. `casper/voice/pipeline.py:312-334` — the same. No answer path exists anywhere in `casper/voice/`. |
| HUD loopback-only, token-gated, exact Host check | Pass | `casper/hud/server.py:111-118` binds `127.0.0.1`; `:321-348` `_check_host` parses the whole value and refuses anything but a loopback name plus a numeric port; `:350-358` `_check_token` compares in constant time. |
| Token in the URL fragment, cleared from the address bar | Pass | `hud/src/state/store.ts:156-181` reads fragment → query → `sessionStorage` and rewrites the location without it. |
| The static bundle carries no data and no power | Pass | `server.py:301-309` serves the bundle without a token, with the rationale spelled out; `:966-1028` has a path-traversal guard; every `/api/` route is token-gated at `:311-316`. |
| No CORS | Pass | No `Access-Control-*` header is written anywhere in `server.py`. |
| A terminal question cannot be answered from the browser | Pass | `casper/permissions/composite.py:321-332` — the terminal announcement carries no `prompt_id`; `hud/src/state/reducer.ts:330-335` ignores a prompt without one. |
| A HUD disconnect mid-prompt is a denial | Pass | `server.py:956-962` — the `finally` calls `set_healthy(False)` and `deny_all()` when the last client goes; `composite.py:202-219` `deny_all` resolves each pending question as `False`. |
| A timeout is a denial | Pass | `casper/permissions/gate.py:206-214` — `asyncio.TimeoutError` → `Decision.TIMED_OUT`. |
| CRITICAL always asks, naming the exact target | Pass | `gate.py:178-190` — stored preferences apply to SENSITIVE only; `gate.py:166` uses the gate's `detail` string, which the panel renders verbatim in a `<pre>`. |
| One question, one surface (never asked in both) | Pass | `composite.py:307-342` — the HUD is preferred when healthy, the terminal otherwise, and the `except` branch on a HUD failure returns `False` without asking the terminal as well. |
| Audit parity between the HUD and the terminal | Pass | Both surfaces go through the one `PermissionGate` (`cli.py:1003-1014`); `casper/permissions/audit.py` records one entry per decision, with the `request_id`. |
| Secrets redacted, message bodies shown | Pass | `casper/core/provider_trace.py` masks secret *values* and credential keys but not `content`; the audit log's `redact` still masks `content` wholesale. |
| No duplicated events | Pass | D32 (`ARCHITECTURE.md:54`): `request.started`/`text.delta`/`request.finished` belong to the intelligence layer; the HUD server drains the stream without re-emitting (`server.py:813-823`, with the comment "the intelligence owns this event"). |
| No state lives only in the HUD | Pass | Every fact is read from the core at request time; the only write path is the approval answer. The reducer's `local` map is explicitly transient and is dropped once the snapshot holds the turn (`reducer.ts:150-181`). |
| The terminal works without the HUD | Pass | `CompositeApprovalPrompt` falls back to the terminal when the HUD is absent or unhealthy (`composite.py:307-342`). |
| No test hits the network | Pass | Every provider boundary in `tests/` is a stub or a `MockTransport`; the HUD's Vitest suite uses jsdom and fetch stubs. |

---

## Test Results

```
cd /c/projects/casper && ./.venv/Scripts/python.exe -m pytest -q
```
- **1316 passed, 6 skipped** in 23.31s — no failures.

```
cd /c/projects/casper/hud && npm test -- --run
```
- **9 test files passed, 47 tests passed** in 12.05s:
  `ProviderTrace.test.tsx` (4), `PermissionPanel.test.tsx` (3),
  `PermissionPrompt.test.tsx` (8), `reducer.test.ts` (16),
  `VoiceIndicator.test.tsx` (3), `MessageItem.test.tsx` (2),
  `client.test.ts` (4), `events.test.ts` (5), `liveFrames.test.ts` (2).

```
cd /c/projects/casper/hud && npm run build
```
- **green** — `tsc --noEmit && vite build` succeeded; 55 modules transformed,
  `dist/assets/index-sCxMZSJF.js` 174.27 kB (gzip 54.83 kB), built in 2.37s.

### Live probing done for this review

The concurrent-turn defect in Must-fix #1 was reproduced with a standalone
probe (a per-request provider so no shared-script artifact could explain the
result), driving two `CentralIntelligence.stream()` calls concurrently against
the same engine, orchestrator, gate and audit log — the same objects the CLI
and the HUD server share. The agent path duplicated the owner's question
(6 messages under one `request_id` instead of 3); the conversational path did
not (2 messages). The shared `RunLimits` behaviour was confirmed separately.
The probe used only in-process fakes — no network, no hardware, no real
provider.

---

## What was skipped / risks

- **`scripts/approval_flow_check.py` was not re-run in this review.** The
  coordinator's hypothesis — that the defect I had found was in that script's
  local stub provider — is **not** what I found. The script's stub provider is
  a deliberate offline test fixture (a `BaseHTTPRequestHandler` on
  `127.0.0.1:8808` that answers with a scripted tool call), it is not a
  runtime code path, and it is not implicated in Must-fix #1: the defect
  reproduces with a purely in-process fake provider and involves no HTTP
  server at all. I read the script and traced the shipped code paths it
  exercises, but did not execute it.
- **The provider-call trace was checked by reading, not by driving the UI.**
  `ProviderTrace` is wired into `AgentMonitor` and its 4 Vitest tests pass; I
  did not open a browser against a live core.
- **Risk the owner must know:** until Must-fix #1 is fixed, a browser turn
  arriving during a terminal agent turn will write the owner's question into
  the transcript twice, and the two overlapping turns will share one tool-call
  budget and one wall clock rather than one each. The conversational path is
  unaffected. No security property is violated by this — the gate still
  decides every call, and the duplicated entries carry the correct
  `request_id` — but the transcript is wrong, which is the thing the
  integration plan's §3.1 "one correlation ID" rule exists to protect.
- **Risk the owner must know:** Should-fix #2 is latent, not live. It becomes
  a real defect only if two questions for the same tool are outstanding on the
  same request at once.
- I did not audit the `docs/voice/` and `docs/hud/` plan documents for
  internal consistency beyond the integration plan and `ARCHITECTURE.md`, and
  I did not review `scripts/live_m7.py` or `scripts/closeout_audit.py` beyond
  confirming they are present in `scripts/`.
