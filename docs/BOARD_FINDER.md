# Claude board finder: design and threat model (D-094)

Adding a company by its careers page failed on most real pages when this was built (P-021: a board was found on 22 of
72; since D-117 the app follows careers links itself and finds 31 of 71, so Claude is needed less often), because the page builds its job list with JavaScript, hides the board one or two links deep, or
names it only inside a script. The board finder is an optional, paid helper for those cases: Claude
reads the careers page through tools the app controls, follows the company's own links, and checks
candidate job-board links against the boards' real APIs. Off by default, it runs only when you click
it for one company.

## How a run works

1. Detection fails on a careers page: the page shows no supported board, answers with an HTTP
   error (403, 429, 404...), can't be reached, or links a board that doesn't exist (D-096). If the
   finder is on and an Anthropic API key is saved, the result offers "Ask Claude to look for the
   board". It isn't offered for private or local addresses, systems the app doesn't support yet, a
   board link you pasted yourself, or a board that is only busy.
2. The app starts one run (one at a time) in the background; the page polls its progress.
3. Claude gets the start address, the app's own note on why detection failed (one of three fixed
   sentences, chosen by a key the app checks), and two tools, and answers in a fixed JSON shape:
   - `open_page(url)`: the app fetches the page (SSRF-guarded) and returns a digest (title, the
     start of its visible text, its links, and any job-board links the scanner found in it).
   - `check_board_link(url)`: the app parses the link with the same parser detection uses and, if
     it is a supported job board, asks that board's own API whether it exists (`detect.confirm`).
4. The final answer names a board only if `check_board_link` confirmed it in this run. You still
   click **Watch** to add it, which confirms it once more. A confirmed board with no open jobs is
   shown as "found a job board, but it lists no open jobs right now", with "Watch it anyway", since
   it is often one the company stopped using (P-039).

The loop is hand-written on the Anthropic Python SDK's Messages API (not the Claude Agent SDK, the
tool runner or Managed Agents), so the app checks the spending caps before every model call and
decides what each tool may do. The Agent SDK brings shell and file tools this feature must never
have; Managed Agents keeps session history on Anthropic's side and bills session time. Here every
tool runs on this computer.

## Threats and controls

| Threat | Control | Test |
|---|---|---|
| Prompt injection: page text tells Claude to open another site, check another board or report a result | The tools are the only capabilities and they only read. `open_page` opens the start address or a link that appeared on a page already opened, exactly; `check_board_link` only parses and confirms; the answer is accepted only for a board confirmed in the run. Page text is sent as data, labelled untrusted. Nothing secret is in the conversation (no key, no data from your jobs, tracker or contacts), so there is nothing to leak | AT-AGENT-02, 05, 06 |
| SSRF through an address Claude picks | Every fetch goes through `ingest/ssrf.safe_fetch` (public addresses only, re-checked on each redirect, http(s) on ports 80/443, 5 MB, 10 s) | AT-AGENT-03 |
| Requests to arbitrary hosts dressed as board checks | `check_board_link` never fetches the address it is given; the connector calls the board's documented API host | AT-AGENT-04 |
| A guessed board belongs to a different company with the same name | The result shows the board's own name and link (Ashby's from its board page, P-040), says when the link was never seen on the company's pages ("guessed"), and nothing is saved until you click Watch | AT-AGENT-05 |
| A careers page links another company's board (detection, without Claude) | When the board's slug and name both look unlike the page's domain and title, the check, bulk add and the CLI say so; it's a hint, never a block (P-038) | `test_board_finder_fixes.py` |
| The reason for a run becomes a way into the prompt | The form sends only a key; the app keeps it only if it is one of its own and sends its own sentence for it, never the form's text | `test_board_finder_fixes.py` |
| Runaway spending | Per run: at most 8 model calls, 4 pages, 6 board checks, 4,096 output tokens and an estimated 60,000 input tokens per call, and a dollar cap (default $0.50). Per month: a dollar cap (default $2.00). Before each call the app reserves that call's worst case (its estimated input at the cache-write rate plus the full output allowance) and stops if the reservation would cross either cap. After each call it prices the reported usage (cache reads and writes, and any fallback attempt at that model's rate; an unknown model at the most expensive rate) and records it at once, so a crash still counts | AT-AGENT-07 |
| Spending you didn't ask for | Off by default; only a click on one company starts a run, never the scheduler or bulk add; one run at a time; the form posts need the CSRF and Origin checks like every other form, so another site can't start one | AT-AGENT-01, 10 |
| Key leakage or misdirection | `ANTHROPIC_API_KEY` lives in `.env` with the other keys, shown masked and never echoed; the log redactor learns it and also masks `sk-ant-…` patterns; the SDK's own loggers are kept at WARNING; the client is built with an explicit key and base URL, so `ANTHROPIC_BASE_URL`, `ANTHROPIC_CUSTOM_HEADERS` or another credential in the environment can't redirect or replace it; the key travels only in the `Authorization` header to `https://api.anthropic.com` | AT-AGENT-08 |
| Model output used as HTML or trusted data | The evidence sentence is cut to 300 characters and shown escaped; addresses shown are ones the app fetched or parsed; refusals, cut-off answers, malformed JSON and API errors end the run with a plain message | AT-AGENT-09 |

Residual risks, accepted for a single-user local app:
- A safety decline that is retried on a fallback model is priced after the fact, so one run can
  pass the monthly cap by at most that one attempt (well under $0.50). Declines on careers pages
  should be very rare. The prepaid credit balance on your Anthropic account is the hard stop.
- The token estimate before a call is a character count, not the API's tokenizer. It errs high.
- A call that times out on the app's side (after 2 minutes) may still be billed. The client makes no
  automatic retries, so the run stops there and at most that one call goes unrecorded.
- Behind a proxy, the proxy looks names up, so an address could change between the SSRF check and the
  connection. Without one, the app connects only to the address it checked (D-119).

## Settings

| Setting (config.toml) | Default | Meaning |
|---|---|---|
| `board_finder_enabled` | `false` | Shows the button; nothing runs without it |
| `board_finder_model` | `claude-opus-5-5` | Also `claude-sonnet-5-5` or `claude-haiku-5-5` |
| `board_finder_monthly_cents` | `200` | Monthly cap, 10 to 5000 cents |
| `board_finder_run_cents` | `50` | Per-run cap, 5 to 500 cents |

The key is saved on the Settings page into `.env` as `ANTHROPIC_API_KEY`. API use is billed to an
Anthropic Console account (platform.claude.com), separate from any claude.ai plan. Buying a small
prepaid amount there and leaving automatic top-up off makes that amount the most it can ever cost.

## What is sent to Anthropic

The careers page address, the pages Claude opens (title, visible text excerpt, links), and the
board-check results. Nothing about you, your jobs, your tracker or your contacts.

## Trying it on real pages

`employmentmaxxing find-board <url> [<url> ...]` (or `--file links.txt`) runs normal detection first
and the finder only where it fails in a way Claude can work around (the same cases as the button),
then prints each result, what it cost, and totals. Boards with no open jobs are counted apart, and a
detected board whose name differs from the site's is marked. It needs the key, spends real money
within the caps, and saves nothing. Results go in PROGRESS.md as measured,
including the wrong-company cases found by reading them.

First real run (2026-12-16, Claude Opus 5.5): on 71 companies' careers pages, detection alone found 23
boards and detection plus Claude 46. Claude found a board on 23 of the 31 pages it was offered, all the
right company, for $1.47 in all (about 5 cents a company). Details in PROGRESS.md; problems it showed are
P-021 (blocked pages never got the finder), P-038 (a wrong board found by detection), P-039 and P-040,
all fixed in D-096.

Second run (2026-12-16, after D-096, same pages): Claude was asked on 48 pages and found a board with
open jobs on 32, 11 of them among the 17 pages it now reaches (blocked, gone or linking a dead board).
Detection plus Claude found 55 of 71 (77%, from 65%), for $1.93 (about 4 cents a company). It showed
P-041: SmartRecruiters answers "0 jobs" for any name, so most "no open jobs" results there prove
nothing (fixed in D-097: an empty SmartRecruiters board now has to prove the company exists, so 3 of
that run's 7 "no open jobs" boards would now be "no board there", and Etsy's would show the name of
the company it belongs to, "desm"). Page by page:
`docs/eval/board-finder-2026-12-16-rerun.md`.
