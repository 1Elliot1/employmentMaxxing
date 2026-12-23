# EmploymentMaxxing: Real Job Score (RJS)

The Real Job Score estimates how likely a posting is to be **a real, currently open role that is worth applying to now**. It is deterministic, explainable and configurable. **The worked examples in §5 are normative:** the scoring tests must reproduce them exactly.

## 1. Formula

```
raw   = 50 + Σ points(signal) for every signal that fires
score = clamp(round(raw), 0, 100)
if disclosure == "not_current_vacancy":  score = min(score, cap_not_current_vacancy)   # default 15
```
- Signals within one **group** marked *exclusive* are mutually exclusive: at most one fires per group.
- Closed jobs (`status=closed`) keep their last score for history, but are excluded from default results.
- Every fired signal is written to `score_breakdown` as `{signal_id, label, points, evidence}`. The UI shows the labels and evidence ("first_published 2026-12-07 on Greenhouse").
- `now` comes from the injected clock. Ages are whole days: `floor((now - best_posted_at) / 1 day)`.

## 2. Signals and default weights (`scoring/default_weights.yaml`)

```yaml
base: 50
cap_not_current_vacancy: 15

freshness:            # exclusive; uses age of best_posted_at
  F1_age_0_3:    15
  F2_age_4_7:    10
  F3_age_8_14:    5
  F4_age_15_30:   0
  F5_age_31_60: -10
  F6_age_61_up: -20
  approx_positive_cap: 5     # if posted_confidence != exact, positive freshness points are capped at this

verification:         # exclusive
  V1_verified:     20        # live tier-1 posting (company ATS or USAJOBS)
  V2_contradicted: -25       # company ATS fetched OK in last 48h and this job is not there

transparency:
  T1_salary_disclosed:       8    # salary_origin in {structured, parsed}; predicted does not count
  T2_fill_by_date:           5    # disclosure == fill_by and fill_by_date >= today
  T3_not_current_vacancy:  -30    # disclosure == not_current_vacancy (the cap also applies)
  T4_evergreen_language:   -15    # a phrase below in title or description, or a title below

reposting:
  R1_per_repost:   -8
  R1_max_total:   -16

quality:
  Q1_short_description: -5   # description_text < 400 chars AND source.provides_full_description
  Q2_mass_posting:      -5   # same company_key + normalized_title open in >= 15 distinct locations

staffing:
  S1_staffing_agency:    0   # flag only by default; users may set e.g. -5

evergreen_phrases:             # whole words, any case and spacing
  - "talent community"
  - "talent pool"
  - "talent network"
  - "join our talent pipeline"
  - "join our talent database"
  - "future opportunities"
  - "future openings"
  - "evergreen requisition"
  - "evergreen req"
  - "evergreen role"
  - "evergreen position"
  - "evergreen posting"
  - "evergreen job"
  - "evergreen opening"
  - "pipeline requisition"
  - "always accepting applications"
  - "submit a general application"
  - "this is a general application"
  - "not currently hiring"

evergreen_titles:              # the whole title, or its part before or after a dash
  - "general application"
  - "general applications"
  - "open application"
  - "spontaneous application"
  - "evergreen"
```

**Disclosure detection** (FR-506) is case-insensitive and whitespace-tolerant. It is modeled on New York's pending S8877 wording and similar proposals:
- `not_current_vacancy`: the text contains "not for a current vacancy", or "no expectation" near "fill"/"filled".
- `fill_by`: the text contains "current vacancy" **and** "intends to fill this position by <DATE>" or "no sooner than <DATE>". Parse the date (US formats, ISO, "Month D, YYYY"). If both a by-date and a no-sooner-than date appear, use the by-date.

## 3. Buckets (labels shown with color; color is never the only cue)

| Score | Label | Meaning |
|---|---|---|
| 75–100 | **Strong** | Recent, verified, transparent. Apply soon. |
| 55–74 | **Good** | Probably real. Normal priority. |
| 35–54 | **Caution** | Old, unverified, or carrying red flags. Check before investing time. |
| 0–34 | **Likely stale/ghost** | Contradicted, very old, or self-declared non-vacancy. |

## 4. Edge rules
1. **Age for a `lower_bound` date** ("Posted 30+ Days Ago" → 31 days): use the lower-bound age as given (31 → F5).
2. **ATS-native jobs** are verified by definition (V1), since their own fetch proves they're live.
3. **V2 needs freshness of evidence:** the company board must have a **successful** fetch within 48 h, and the job must have **no** tier-1 posting. A failed or stale board fetch → neither V1 nor V2. Nor when the board has an open job with the same normalized title: then the two listings only weren't matched (another place, say), and the job isn't missing (D-113).
4. **Reposts:** `points = max(R1_per_repost × repost_count, R1_max_total)`.
5. **Q1** is skipped for sources with `provides_full_description=false` (Adzuna, and feeds that carry snippets only).
6. Rounding happens once, at the end (all default weights are integers; overrides may be decimals).
7. **Rescoring triggers:** any input change, plus a nightly job (ages move buckets). A score change ≥ 10 points writes a `job_event(kind=score_changed)`.
8. **Overrides:** `<data_dir>/scoring.yaml` deep-merges over the defaults. An invalid override → log an error, show a Settings banner, and use the defaults.

## 5. Worked examples (normative: tests `test_scoring_examples.py` must match)
`now = 2026-12-09T12:00:00Z` in every example. A date without a time means `00:00:00Z` that day. Encode each example as a fixture-built job in `tests/unit/scoring/test_scoring_examples.py`, and assert both the score and the exact set of fired `signal_id`s.

| # | Situation | Fired signals | Score | Bucket |
|---|---|---|---|---|
| E1 | Greenhouse job, `first_published` 2026-12-07 (age 2, exact), salary in text "$65,000–$75,000", 1,800-char description, 0 reposts | F1 +15, V1 +20, T1 +8 | **93** | Strong |
| E2 | LinkedIn via JobSpy, `date_posted` 2026-12-08 (age 1, approx), no salary; company's Greenhouse board fetched OK 3 h ago and the job isn't on it | F1 +15→capped +5, V2 −25 | **30** | Likely stale/ghost |
| E3 | Workday job, "Posted 30+ Days Ago" (lower_bound age 31), no salary, 1 repost | F5 −10, V1 +20, R1 −8 | **52** | Caution |
| E4 | Adzuna job, `created` 2026-12-04 (age 5, approx), `salary_is_predicted=1`, company ATS unknown, snippet-only description | F2 +10→capped +5 | **55** | Good |
| E5 | Ashby job, `publishedAt` 2026-12-06 (age 3, exact), compensation structured, description includes "THIS POSTING IS NOT FOR A CURRENT VACANCY, BUT THE EMPLOYER IS SEEKING RESUMES…" | F1 +15, V1 +20, T1 +8, T3 −30 → raw 63 → cap 15 | **15** | Likely stale/ghost |
| E6 | Lever job, `createdAt` 2026-11-29 (age 10, exact), no salary, description says "join our talent community" | F3 +5, V1 +20, T4 −15 | **60** | Good |
| E7 | USAJOBS posting, `PublicationStartDate` 2026-12-07 (age 2, exact), pay range present | F1 +15, V1 +20, T1 +8 | **93** | Strong |
| E8 | WWR RSS job, `pubDate` 2026-10-01 (age 69, approx), 350-char description, no salary, ATS unknown | F6 −20, Q1 −5 | **25** | Likely stale/ghost |
| E9 | Greenhouse job (age 5, exact), salary disclosed, "intends to fill this position by January 31, 2027", 3 reposts | F2 +10, V1 +20, T1 +8, T2 +5, R1 −16 (capped) | **77** | Strong |
| E10 | Same job as E2, but the company board's last fetch **failed** | F1 capped +5 | **55** | Good |

## 6. Validating the score with real outcomes
Insights FR-1002 shows the response rate **by score bucket at the time of applying**. After about 30+ applications, if "Caution" jobs reply as often as "Strong" ones, the weights should be revisited. Users tune `<data_dir>/scoring.yaml` and run `employmentmaxxing rescore`. v1 doesn't auto-tune.
