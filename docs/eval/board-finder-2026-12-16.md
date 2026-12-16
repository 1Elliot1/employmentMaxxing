# Board finder measurement, 2026-12-16

`employmentmaxxing find-board --file docs/eval/careers-pages.txt` with Claude Opus 5.5, on the careers
pages of the P-021 test. Totals and the reading of these results are in PROGRESS.md ("Board finder,
first real run"). Use this table as the answer key when the finder or detection changes: re-run the
command (it needs the owner's key and OK, and costs about $1.50), and compare page by page.

- Found by detection alone: 23
- Found by Claude where detection failed: 23
- Claude found no supported board: 8
- Not tried (the page refused the check, is gone, or links a dead board): 17

"Board" is the board's address as the app stores it; for detection rows it comes from the 2026-12-11
test. "Notes" says how a result was checked where it isn't simply the board's own name.

| Careers page | By | Result | Board | Notes |
|---|---|---|---|---|
| https://www.cyera.com/careers | Claude | no supported board ($0.05) |  | uses Comeet (not supported) |
| https://www.chainguard.dev/careers | Claude | Greenhouse: Chainguard, 97 jobs (guessed from the name; $0.04) | https://boards.greenhouse.io/chainguard | matches the hand-found board |
| https://abnormal.ai/careers | Claude | Ashby: no name given, 72 jobs (linked from the company's pages; $0.13) | https://jobs.ashbyhq.com/Abnormal.ai | linked from a job page's code; the hand-found Greenhouse board doesn't exist |
| https://www.anthropic.com/careers | Claude | Greenhouse: Anthropic, 719 jobs (linked from the company's pages; $0.07) | https://boards.greenhouse.io/anthropic | matches the hand-found board |
| https://openrouter.ai/careers | detection | Ashby: Openrouter, 30 jobs | https://jobs.ashbyhq.com/openrouter | matches the hand-found board |
| https://careers.datadoghq.com/ | Claude | Greenhouse: Datadog, 400 jobs (guessed from the name; $0.04) | https://boards.greenhouse.io/datadog |  |
| https://ramp.com/careers | detection | Ashby: Ramp, 184 jobs | https://jobs.ashbyhq.com/ramp | matches the hand-found board |
| https://www.zenity.io/careers | Claude | no supported board ($0.08) |  | uses Comeet (not supported) |
| https://www.harvey.ai/careers | Claude | Ashby: no name given, 338 jobs (guessed from the name; $0.04) | https://jobs.ashbyhq.com/harvey | matches the hand-found board |
| https://cognition.ai/careers | detection | Ashby: Cognition, 178 jobs | https://jobs.ashbyhq.com/cognition | matches the hand-found board |
| https://www.vanta.com/careers | detection | Ashby: Vanta, 41 jobs | https://jobs.ashbyhq.com/vanta | matches the hand-found board |
| https://drata.com/careers | not tried | That page answered with an error (HTTP 403). |  |  |
| https://www.dataminr.com/careers | not tried | That page answered with an error (HTTP 403). |  |  |
| https://www.hebbia.com/careers | detection | Ashby: Hebbia Ai, 25 jobs | https://jobs.ashbyhq.com/hebbia-ai | matches the hand-found board |
| https://www.perplexity.ai/careers | Claude | Ashby: no name given, 145 jobs (guessed from the name; $0.04) | https://jobs.ashbyhq.com/perplexity | board page titled "Perplexity Jobs" |
| https://modal.com/careers | Claude | Ashby: no name given, 65 jobs (guessed from the name; $0.02) | https://jobs.ashbyhq.com/modal | board page titled "Modal Jobs" |
| https://runwayml.com/careers | detection | Ashby: Runway Ml, 31 jobs | https://jobs.ashbyhq.com/runway-ml | matches the hand-found board |
| https://semgrep.dev/about/careers | detection | Ashby: Semgrep, 17 jobs | https://jobs.ashbyhq.com/semgrep | matches the hand-found board |
| https://socket.dev/careers | detection | Ashby: Socket, 24 jobs | https://jobs.ashbyhq.com/socket | matches the hand-found board |
| https://1password.com/careers | detection | Ashby: 1Password, 60 jobs | https://jobs.ashbyhq.com/1password | matches the hand-found board |
| https://www.huntress.com/careers | detection | Greenhouse: Huntress Labs, 55 jobs | https://boards.greenhouse.io/huntress | matches the hand-found board |
| https://www.island.io/careers | Claude | Greenhouse: Island, 25 jobs (guessed from the name; $0.05) | https://boards.greenhouse.io/island |  |
| https://material.security/careers | detection | Ashby: Materialsecurity, 7 jobs | https://jobs.ashbyhq.com/materialsecurity | matches the hand-found board |
| https://www.coalitioninc.com/careers | Claude | Greenhouse: Coalition, Inc., 34 jobs (guessed from the name; $0.07) | https://boards.greenhouse.io/coalition |  |
| https://fireworks.ai/careers | detection | Ashby: Fireworks, 104 jobs | https://jobs.ashbyhq.com/fireworks | matches the hand-found board |
| https://decagon.ai/careers | detection | Ashby: Decagon, 88 jobs | https://jobs.ashbyhq.com/decagon | matches the hand-found board |
| https://sierra.ai/careers | detection | Ashby: Sierra, 199 jobs | https://jobs.ashbyhq.com/Sierra | matches the hand-found board |
| https://elevenlabs.io/careers | Claude | Ashby: no name given, 90 jobs (guessed from the name; $0.09) | https://jobs.ashbyhq.com/elevenlabs | matches the hand-found board |
| https://www.tryprofound.com/careers | Claude | Ashby: no name given, 114 jobs (guessed from the name; $0.06) | https://jobs.ashbyhq.com/profound | matches the hand-found board |
| https://www.fora.travel/careers | not tried | That page answered with an error (HTTP 429). |  |  |
| https://www.joinmidi.com/careers | detection | Greenhouse: Midi Health, 50 jobs | https://boards.greenhouse.io/midihealth | matches the hand-found board |
| https://www.functionhealth.com/careers | Claude | no supported board ($0.04) |  | uses Gem (not supported) |
| https://www.thefarmersdog.com/careers | Claude | Greenhouse: The Farmer's Dog, 21 jobs (guessed from the name; $0.03) | https://boards.greenhouse.io/thefarmersdog | matches the hand-found board |
| https://careers.duolingo.com/ | detection | Greenhouse: Duolingo, 60 jobs | https://boards.greenhouse.io/duolingo | matches the hand-found board |
| https://vaynermedia.com/careers | not tried | That page answered with an error (HTTP 403). |  |  |
| https://www.mavenclinic.com/careers | Claude | Greenhouse: Maven Clinic, 31 jobs (guessed from the name; $0.04) | https://boards.greenhouse.io/mavenclinic | matches the hand-found board |
| https://www.kraken.com/careers | Claude | Ashby: no name given, 45 jobs (linked from the company's pages; $0.06) | https://jobs.ashbyhq.com/kraken.com | matches the hand-found board |
| https://safetywing.com/careers | not tried | That page answered with an error (HTTP 404). |  |  |
| https://www.notion.com/careers | detection | Ashby: Notion, 169 jobs | https://jobs.ashbyhq.com/notion | matches the hand-found board |
| https://www.figma.com/careers | detection | Greenhouse: Figma, 154 jobs | https://boards.greenhouse.io/figma | matches the hand-found board |
| https://www.grammarly.com/jobs | not tried | Greenhouse has no job board at that address. Check the link and try again. |  |  |
| https://www.oscarhealth.com/careers | Claude | Greenhouse: Oscar Health, 165 jobs (guessed from the name; $0.03) | https://boards.greenhouse.io/oscar |  |
| https://www.zocdoc.com/about/careers | not tried | That page answered with an error (HTTP 403). |  |  |
| https://www.ro.co/careers | detection | Lever: Ro, 54 jobs | https://jobs.lever.co/ro | matches the hand-found board |
| https://www.nytco.com/careers/ | Claude | Greenhouse: The New York Times, 121 jobs (guessed from the name; $0.07) | https://boards.greenhouse.io/thenewyorktimes |  |
| https://www.etsy.com/careers | Claude | no supported board ($0.07) |  |  |
| https://www.bluefishai.com/careers | detection | Greenhouse: Bluefish AI, 19 jobs | https://boards.greenhouse.io/bluefishai | matches the hand-found board |
| https://www.onyx.security/careers | Claude | no supported board ($0.04) |  |  |
| https://www.codeandtheory.com/careers | not tried | That page answered with an error (HTTP 429). |  |  |
| https://www.vml.com/careers | not tried | That page answered with an error (HTTP 403). |  |  |
| https://www.72andsunny.com/careers | Claude | no supported board ($0.03) |  |  |
| https://www.momentumww.com/careers | not tried | That page answered with an error (HTTP 403). |  |  |
| https://www.biltrewards.com/careers | Claude | no supported board ($0.05) |  |  |
| https://www.tenex.ai/careers | Claude | Ashby: no name given, 44 jobs (linked from the company's pages; $0.05) | https://jobs.ashbyhq.com/tenex | board page titled "TENEX.AI Jobs" |
| https://www.wiz.io/careers | Claude | Greenhouse: Wiz, Inc., 84 jobs (guessed from the name; $0.04) | https://boards.greenhouse.io/wizinc |  |
| https://www.mischiefusa.com/ | Claude | no supported board ($0.03) |  |  |
| https://www.squarespace.com/about/careers | Claude | Greenhouse: Squarespace, 24 jobs (guessed from the name; $0.04) | https://boards.greenhouse.io/squarespace |  |
| https://www.spotifyjobs.com/ | Claude | Lever: no name given, 0 jobs (guessed from the name; $0.05) | https://jobs.lever.co/spotify | Spotify's board, but no open jobs (P-039) |
| https://www.warbyparker.com/careers | not tried | That page answered with an error (HTTP 403). |  |  |
| https://www.hims.com/careers-professional | not tried | That page answered with an error (HTTP 403). |  |  |
| https://www.nerdwallet.com/careers | Claude | Ashby: no name given, 22 jobs (guessed from the name; $0.07) | https://jobs.ashbyhq.com/nerdwallet | board page titled "NerdWallet Jobs" |
| https://www.betterment.com/careers | Claude | Greenhouse: Betterment, 19 jobs (guessed from the name; $0.04) | https://boards.greenhouse.io/betterment |  |
| https://www.chime.com/careers | not tried | That page answered with an error (HTTP 403). |  |  |
| https://www.robinhood.com/us/en/careers/ | not tried | That page answered with an error (HTTP 404). |  |  |
| https://www.coinbase.com/careers | not tried | That page answered with an error (HTTP 403). |  |  |
| https://www.headspace.com/careers | not tried | That page answered with an error (HTTP 429). |  |  |
| https://www.calm.com/careers | detection | Greenhouse: Calm.com, 1 job | https://boards.greenhouse.io/calm | matches the hand-found board |
| https://www.instacart.careers/ | Claude | Greenhouse: Instacart, 102 jobs (guessed from the name; $0.07) | https://boards.greenhouse.io/instacart |  |
| https://www.peloton.com/careers | detection | BambooHR: Pelotonwellfocused, 1 job | https://pelotonwellfocused.bamboohr.com/careers | wrong: an unrelated BambooHR board (P-038) |
| https://www.away.com/careers | not tried | Couldn't open that address: couldn't look up www.away.com. |  |  |
| https://www.liquiddeath.com/pages/careers | detection | Greenhouse: Liquid Death, 2 jobs | https://boards.greenhouse.io/liquiddeath | matches the hand-found board |
