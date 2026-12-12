# Milestone 8, Stage 2 — `web_fetch` — Final Report

**Prepared for owner review.** Stage 2 is ready for your approval. Stage 3 has not
been started.

Date: 2026-12-13
Branch: `main`
Remote: `origin/main` = `95bf8d302bbb19b82cf6bcb603aefa8d2d5a5b2b`

---

## 1. What was built

A `web_fetch` tool that turns a URL into readable page text, with the network
path hardened against SSRF and against a server that lies about the size of what
it sends.

It is exposed through the existing tool system: its own permission tier, scope,
input validation, execution limits, audit logging, and tests for both allowed and
denied operations. The CLI registers `read_file` (Milestone 7), `web_search`
(Stage 1, only when a search provider is configured) and `web_fetch`.

**Security controls**

| Control | Behaviour |
|---|---|
| Scheme | Only `https:`. Plain HTTP, `file:`, `data:`, `ftp:` and `javascript:` are refused. There is no switch that turns plain HTTP on. |
| Address check | Every resolved address is checked against a blocklist: loopback, private, link-local, cloud-metadata (169.254.169.254 and the IPv6 equivalent), CGNAT, TEST-NET, multicast, broadcast, IPv6 unique-local, IPv4-mapped, 6to4, NAT64 and v4-compatible addresses. |
| DNS pinning | The URL is rewritten to the validated IP address; the hostname is resolved exactly once. A second DNS answer cannot redirect the request. |
| Host header | Carries the hostname, not the address, so the right virtual host is served and the certificate is checked against the right name. |
| Redirects | Automatic redirect following is off. CASPER follows them itself, at most five, and each destination is resolved, checked and pinned again before it is requested. |
| Body size | The body is streamed and stopped at 512 KiB of **wire** bytes — the cap counts what arrives over the connection, not what it decodes to, so a server cannot make CASPER pull an unbounded body by compressing it or by padding it with blocks that inflate to nothing. |
| Output size | Extracted text is capped at 20,000 characters. |
| Timeouts | 10 s connect, 30 s read, both bounded from above regardless of what the caller asks for. |
| Untrusted content | Extracted text is fenced by the existing `UNTRUSTED_NOTICE` boundary. A page cannot change what CASPER does. |
| Internationalised names | The resolver gets the name as written; the `Host` header and the TLS server name get the IDNA form, because a header is bytes and a non-ASCII name is not. Both name the same site. |
| Trust roots | The verifying context is the machine's own (truststore on Windows) and ignores `SSL_CERT_FILE` / `SSL_CERT_DIR`, so a stray environment variable cannot quietly replace the trust roots. |

## 2. TLS, SNI and certificate verification

Your clarification asked for three things to be confirmed in the actual
HTTPX/httpcore implementation, and for a local TLS test where possible. All
three hold, and are backed by tests.

1. **SNI uses the original hostname.** `httpcore2` reads
   `request.extensions["sni_hostname"]` and passes it as `server_hostname` to
   `start_tls()`. The tool sets that extension to the hostname while the URL
   itself carries the pinned IP.
2. **Certificate verification uses the original hostname.** AnyIO's
   `TLSStream.wrap(..., hostname=server_hostname)` passes it to
   `ssl_context.wrap_bio(server_hostname=...)`, so Python matches the
   certificate against the hostname — not the address.
3. **Verification cannot be bypassed.** The client is built in one place
   (`_build_client`), with the verifying context asked for explicitly. A test
   asserts on the context that client *actually holds*.

The local TLS tests use five throwaway certificates (a test CA, a cert for
`good.example.com`, one for `wrong.example.com`, one for the pinned IP, and one
from an untrusted authority) against a local TLS server. Cases covered: the
right name accepted; a wrong hostname refused; a certificate issued for the
pinned address refused; an untrusted authority refused — each run on both the
OpenSSL path and the production truststore path.

The truststore path needed care: it reports an identical message and Windows
error code for *every* refusal, so "it was refused" cannot distinguish "the name
was checked" from "the chain happened to be rejected". The test therefore uses a
**positive/negative control pair** — the same certificate, signed by the same
trusted authority, is *accepted* when the request asks for the address it names
and *refused* when it asks for the hostname.

## 3. Test results

```
901 passed, 1 skipped
```

The one skip is pre-existing and unrelated. Nothing in the suite touches the
network or spends a credit.

**The new tests are not vacuous.** Each was checked by mutation — the code was
deliberately broken and the test was required to fail:

| Mutation | Result |
|---|---|
| Drop the `sni_hostname` extension | 9 of 12 TLS-class tests fail (2 IP-mismatch, 2 truststore chain, 5 "server never saw the expected server name") |
| Point SNI at the pinned IP instead of the hostname | the same 9 fail |
| `verify=False` on the tool's client | 1 fails — **before the fix this passed all 898 tests** |
| Remove `verify=` entirely | 900 pass — correct, httpx's own default also verifies |
| `aiter_raw` → `aiter_bytes` | 3 limit tests fail |
| `>=` → `>` on the cap | 1 fails |
| `check_hostname = False` on the production context | 3 fail |
| Percent-decode the host header | 1 fails — **before the fix this passed all 12 TLS tests** |
| Revert the trust context to the environment-reading one | 1 fails |

## 4. The independent review

The reviewer was read-only throughout: no source file modified, no Git write
command run, no `.claude/crew/` scaffolding created, no credential or `.env`
accessed, no live network call, no Stage 3 work. It inspected the source and
the tests directly rather than relying on the builder's report, and re-ran the
full suite itself.

### Round 2 — REQUEST CHANGES

One blocking item and four low items.

- **F7 (HIGH, blocking)** — the tool's own client construction was never
  exercised. Every test supplied its own transport, so `verify=False` on the
  tool's client passed the whole suite.
- **F8 (LOW)** — a body that could not be decoded was reported as an empty
  page on the eager path.
- **N1 (LOW)** — the truststore refusal test could not tell "the name was
  checked" from "the chain was rejected".
- **N2 (LOW)** — the doc counted failing tests imprecisely.
- **N3 (LOW)** — the percent-encoded-CRLF test used a URL that did not survive
  parsing.
- **N4 (INFO)** — a body of exactly the cap was reported as cut off.

All six were addressed and sent back.

### Round 3 (final) — APPROVE FOR OWNER REVIEW

The reviewer confirmed F7 closed **by its own mutation** (`verify=False` now
fails the suite, where before it passed all 898 tests), and confirmed F8, N1,
N2, N3 and N4 resolved, each by mutation. It re-ran the full suite (900 passed,
1 skipped — matching my claim) and ran a regression sweep over the SSRF
blocklist (27/27 blocked), redirect re-validation, the redirect/URL/timeout
caps, SNI and Host handling, the wire-byte cap, the IDN path, the untrusted
fence and the Stage 3 boundary. No regressions.

It raised three new items. All three are now fixed:

- **X1 (LOW)** — the explicit TLS context honoured `SSL_CERT_FILE` /
  `SSL_CERT_DIR`. A variable pointing at a missing file raised a raw
  `FileNotFoundError` out of `fetch()` instead of a `WebFetchError`, and a valid
  one silently replaced the machine's trust roots. **Fixed:** the context now
  ignores the environment, as the client does. Mutation-checked.
- **X3 (LOW)** — the percent-encoded-CRLF test asserted on a `Host` header the
  TLS handshake never sent, so it could not fail. The reviewer confirmed the
  underlying property is genuinely safe (raw CR/LF/NUL rejected by the URL
  parser; percent-encoded CRLF stays literal on the wire with one `Host`
  header; h11 rejects illegal header values as defence in depth) but that the
  *test* was weak. **Fixed:** the test now asserts on the header the request
  actually carries, where the property is decided. Mutation-checked — the
  reviewer's Mutation D previously left all 12 TLS tests passing; the same
  mutation now fails.
- **X2 (INFO)** — the decode-error branch in `_read_raw` was unreachable, since
  httpx decodes an eager response while constructing it. **Fixed:** the branch
  is removed; the top-level handler was already the one doing the work.

### Unresolved findings

**None.** No finding remains open at LOW severity or above.

## 5. Git handoff

Pushed to `origin/main` as a clean fast-forward from `4c9c119`. No reset, no
force-push, nothing overwritten or discarded.

| Commit | Subject |
|---|---|
| `d5d0b08` | Implement the agent ecosystem, memory and conversation subsystems |
| `4c3ab2c` | Add the Tavily search backend and the web_search tool |
| `c77cf08` | Add the web_fetch tool with its SSRF protection |
| `6288e5d` | Address the Stage 2 review findings in the web fetch tool |
| `d3874e8` | Report a body that could not be fully decoded instead of returning an empty page |
| `86c50d9` | Close the gaps the independent Stage 2 review found |
| `95bf8d3` | Keep the trust roots and the header test honest |

Push result: `4c9c119..95bf8d3  HEAD -> main`. Remote `refs/heads/main` now
points at `95bf8d3`.

**Scope.** 80 files. Stage 1 and Stage 2 only, plus the Milestone 4/6/7
modules they depend on — Stage 1 and Stage 2 physically cannot build without
them, and Milestone 7 is not Stage 3. **No Stage 3 or later work is included:**
no desktop automation, no summarizer, no file-write tool. `casper/cli.py`
registers only `read_file`, `web_search` and `web_fetch`.

**Secrets.** No `.env`, credentials file, `*.pem` or `*.key` file is in the
pushed set. No live-looking provider key appears in it. The only key-shaped
literals are test fixtures that assert redaction (`sk-supersecretvalue`,
`SECRET-CONTENT-1234`, and similar). The five embedded certificates are
throwaway self-signed test material (`CN=CASPER Stage 2 Test CA`,
`CN=good.example.com`, `CN=wrong.example.com`, `CN=93.184.216.34`) and the
four embedded EC private keys are their matching test keys.

**Files intentionally excluded:** nothing from the pushed set. The scratch
push worktree under `%TEMP%` was removed and its registration pruned.

**Local working tree.** The uncommitted work was reconciled to the remote
after the push: the working tree content was hash-verified identical to
`origin/main` across all 95 files, then stashed, fast-forwarded and the stash
left in place as a safety net. `git status` is clean and `HEAD` is `95bf8d3`.

## 6. Known limitations and things not tested

- **Live Tavily verification is BLOCKED.** It needs a Tavily API key in the OS
  keychain under the name `tavily`, which only you can add. No key was
  accessed or requested, and nothing in the suite touches the network or spends
  a credit. **Stage 1 therefore has no live confirmation.**
- **Linux and macOS were not exercised.** All TLS work was verified on Windows
  with truststore; the OpenSSL path was exercised directly, but the
  non-Windows default context was not run on its own platform.
- **HTTP/2 and proxy paths were not tested.** The client sets `trust_env=False`,
  so no proxy is used.
- **Performance under adversarial load beyond the cap behaviour was not tested.**
- **The test certificates expire in December 2036** and would need replacing
  after that date.
- **The reviewer did not test a live DNS rebinding attack** — it verified the
  pinning mechanism and the absence of a second resolution, which is the
  property that attack depends on.

## 7. Readiness

**Stage 2 is ready for owner approval.** The independent reviewer returned
APPROVE FOR OWNER REVIEW, every finding it raised is fixed and mutation-checked,
the full suite is green at 901 passed / 1 skipped, and the work is on
`origin/main` for you to review.

Stage 3 has not been started, no Stage 3 or later-stage file was modified, and
no live Tavily verification was performed.

**The approval decision is yours.**
