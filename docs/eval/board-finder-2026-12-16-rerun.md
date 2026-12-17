# Board finder measurement, second run, 2026-12-16

The same command and pages as the first run (`board-finder-2026-12-16.md`), after the follow-ups in
D-096 (PR #23): `employmentmaxxing find-board --file docs/eval/careers-pages.txt --steps` with Claude
Opus 5.5, run with the owner's OK. Totals and the reading of these results are in PROGRESS.md ("Board
finder, second run"). The first run's table stays the answer key for detection; this one is the
answer key for the finder from now on.

- Found by detection alone: 23 (the same 23; Peloton's wrong board is now flagged)
- Claude asked: 48 (the first run's 31, plus 17 pages that refused the check, were gone or linked a
  dead board)
- Found by Claude, a board with open jobs: 32 (21 of the 31, and 11 of the 17 new)
- A board with no open jobs: 7 (only 3 are real boards; see P-041, since fixed in D-097)
- Claude found no supported board: 9
- Cost: $1.93 for 48 runs by the app's count (about 4 cents a company, at most 11 cents)

"By" is who found the board; "Change" compares with the first run ("named": the same board, now with
its name; "new": a page the first run didn't try). Detection rows give the board's address from the
first run, since `find-board` prints only the message for them. "Notes" says how a result was checked
where it isn't simply the board's own name.

| Careers page | By | Result | Board | Change | Notes |
|---|---|---|---|---|---|
| https://www.cyera.com/careers | Claude | no supported board ($0.05) |  |  | uses Comeet (not supported) |
| https://www.chainguard.dev/careers | Claude | Greenhouse: Chainguard, 96 jobs (guessed from the name; $0.04) | https://boards.greenhouse.io/chainguard |  | matches the hand-found board |
| https://abnormal.ai/careers | Claude | no supported board ($0.11) |  | lost | lost: the first run found the live Ashby board through a job page's code; this time Claude didn't open a job page |
| https://www.anthropic.com/careers | Claude | Greenhouse: Anthropic, 720 jobs (linked from the company's pages; $0.07) | https://boards.greenhouse.io/anthropic |  | matches the hand-found board |
| https://openrouter.ai/careers | detection | Ashby: OpenRouter, 30 jobs | https://jobs.ashbyhq.com/openrouter | named | matches the hand-found board |
| https://careers.datadoghq.com/ | Claude | Greenhouse: Datadog, 400 jobs (guessed from the name; $0.04) | https://boards.greenhouse.io/datadog |  |  |
| https://ramp.com/careers | detection | Ashby: Ramp, 185 jobs | https://jobs.ashbyhq.com/ramp |  | matches the hand-found board |
| https://www.zenity.io/careers | Claude | no supported board ($0.08) |  |  | uses Comeet (not supported) |
| https://www.harvey.ai/careers | Claude | Ashby: Harvey, 334 jobs (guessed from the name; $0.04) | https://jobs.ashbyhq.com/harvey | named | matches the hand-found board |
| https://cognition.ai/careers | detection | Ashby: Cognition, 176 jobs | https://jobs.ashbyhq.com/cognition |  | matches the hand-found board |
| https://www.vanta.com/careers | detection | Ashby: Vanta, 41 jobs | https://jobs.ashbyhq.com/vanta |  | matches the hand-found board |
| https://drata.com/careers | Claude | Ashby: Drata, 5 jobs (guessed from the name; $0.02) | https://jobs.ashbyhq.com/drata | new: found |  |
| https://www.dataminr.com/careers | Claude | no open jobs: SmartRecruiters: no name given, 0 jobs (guessed from the name; $0.03) | https://jobs.smartrecruiters.com/Dataminr | new: no open jobs | no such board: SmartRecruiters answers 0 jobs for any name (P-041) |
| https://www.hebbia.com/careers | detection | Ashby: Hebbia AI, 25 jobs | https://jobs.ashbyhq.com/hebbia-ai | named | matches the hand-found board |
| https://www.perplexity.ai/careers | Claude | Ashby: Perplexity, 146 jobs (guessed from the name; $0.04) | https://jobs.ashbyhq.com/perplexity | named | board page titled "Perplexity Jobs" |
| https://modal.com/careers | Claude | Ashby: Modal, 65 jobs (guessed from the name; $0.02) | https://jobs.ashbyhq.com/modal | named | board page titled "Modal Jobs" |
| https://runwayml.com/careers | detection | Ashby: Runway, 31 jobs | https://jobs.ashbyhq.com/runway-ml | named | matches the hand-found board |
| https://semgrep.dev/about/careers | detection | Ashby: Semgrep, 17 jobs | https://jobs.ashbyhq.com/semgrep |  | matches the hand-found board |
| https://socket.dev/careers | detection | Ashby: Socket, 24 jobs | https://jobs.ashbyhq.com/socket |  | matches the hand-found board |
| https://1password.com/careers | detection | Ashby: 1Password, 60 jobs | https://jobs.ashbyhq.com/1password |  | matches the hand-found board |
| https://www.huntress.com/careers | detection | Greenhouse: Huntress Labs, 55 jobs | https://boards.greenhouse.io/huntress |  | matches the hand-found board |
| https://www.island.io/careers | Claude | Greenhouse: Island, 25 jobs (guessed from the name; $0.05) | https://boards.greenhouse.io/island |  |  |
| https://material.security/careers | detection | Ashby: Material Security, 7 jobs | https://jobs.ashbyhq.com/materialsecurity | named | matches the hand-found board |
| https://www.coalitioninc.com/careers | Claude | Greenhouse: Coalition, Inc., 33 jobs (guessed from the name; $0.07) | https://boards.greenhouse.io/coalition |  |  |
| https://fireworks.ai/careers | detection | Ashby: Fireworks, 104 jobs | https://jobs.ashbyhq.com/fireworks |  | matches the hand-found board |
| https://decagon.ai/careers | detection | Ashby: Decagon, 90 jobs | https://jobs.ashbyhq.com/decagon |  | matches the hand-found board |
| https://sierra.ai/careers | detection | Ashby: Sierra, 199 jobs | https://jobs.ashbyhq.com/Sierra |  | matches the hand-found board |
| https://elevenlabs.io/careers | Claude | Ashby: ElevenLabs, 90 jobs (guessed from the name; $0.09) | https://jobs.ashbyhq.com/elevenlabs | named | matches the hand-found board |
| https://www.tryprofound.com/careers | Claude | Ashby: Profound, 115 jobs (guessed from the name; $0.06) | https://jobs.ashbyhq.com/profound | named | matches the hand-found board |
| https://www.fora.travel/careers | Claude | Greenhouse: Fora, 19 jobs (guessed from the name; $0.03) | https://boards.greenhouse.io/foratravel | new: found | jobs link to foratravel.com |
| https://www.joinmidi.com/careers | detection | Greenhouse: Midi Health, 50 jobs | https://boards.greenhouse.io/midihealth |  | matches the hand-found board |
| https://www.functionhealth.com/careers | Claude | no open jobs: Ashby: Function Health, 0 jobs (guessed from the name; $0.04) | https://jobs.ashbyhq.com/function-health | changed | still uses Gem; an Ashby board named Function Health exists with no jobs |
| https://www.thefarmersdog.com/careers | Claude | Greenhouse: The Farmer's Dog, 21 jobs (guessed from the name; $0.03) | https://boards.greenhouse.io/thefarmersdog |  | matches the hand-found board |
| https://careers.duolingo.com/ | detection | Greenhouse: Duolingo, 60 jobs | https://boards.greenhouse.io/duolingo |  | matches the hand-found board |
| https://vaynermedia.com/careers | Claude | Greenhouse: VaynerMedia LLC, 85 jobs (guessed from the name; $0.02) | https://boards.greenhouse.io/vaynermedia | new: found | jobs link to vaynermedia.com |
| https://www.mavenclinic.com/careers | Claude | Greenhouse: Maven Clinic, 30 jobs (guessed from the name; $0.04) | https://boards.greenhouse.io/mavenclinic |  | matches the hand-found board |
| https://www.kraken.com/careers | Claude | Ashby: Kraken, 45 jobs (linked from the company's pages; $0.06) | https://jobs.ashbyhq.com/kraken.com | named | matches the hand-found board |
| https://safetywing.com/careers | Claude | no supported board ($0.04) |  | new: nothing found |  |
| https://www.notion.com/careers | detection | Ashby: Notion, 171 jobs | https://jobs.ashbyhq.com/notion |  | matches the hand-found board |
| https://www.figma.com/careers | detection | Greenhouse: Figma, 154 jobs | https://boards.greenhouse.io/figma |  | matches the hand-found board |
| https://www.grammarly.com/jobs | Claude | no supported board ($0.07) |  | new: nothing found | the page now redirects to Superhuman |
| https://www.oscarhealth.com/careers | Claude | Greenhouse: Oscar Health, 165 jobs (guessed from the name; $0.03) | https://boards.greenhouse.io/oscar |  |  |
| https://www.zocdoc.com/about/careers | Claude | Greenhouse: Zocdoc, 63 jobs (guessed from the name; $0.02) | https://boards.greenhouse.io/zocdoc | new: found |  |
| https://www.ro.co/careers | detection | Lever: Ro, 54 jobs | https://jobs.lever.co/ro |  | matches the hand-found board |
| https://www.nytco.com/careers/ | Claude | Greenhouse: The New York Times, 121 jobs (guessed from the name; $0.07) | https://boards.greenhouse.io/thenewyorktimes |  |  |
| https://www.etsy.com/careers | Claude | no open jobs: SmartRecruiters: no name given, 0 jobs (guessed from the name; $0.07) | https://jobs.smartrecruiters.com/Etsy | changed | wrong company: SmartRecruiters' "Etsy" is titled "Careers at desm" (P-041) |
| https://www.bluefishai.com/careers | detection | Greenhouse: Bluefish AI, 19 jobs | https://boards.greenhouse.io/bluefishai |  | matches the hand-found board |
| https://www.onyx.security/careers | Claude | no supported board ($0.04) |  |  |  |
| https://www.codeandtheory.com/careers | Claude | Greenhouse: Code and Theory, 49 jobs (guessed from the name; $0.02) | https://boards.greenhouse.io/codeandtheory | new: found | jobs link to codeandtheory.com |
| https://www.vml.com/careers | Claude | no open jobs: SmartRecruiters: no name given, 0 jobs (guessed from the name; $0.03) | https://jobs.smartrecruiters.com/vml | new: no open jobs | a real VML board on SmartRecruiters, with no jobs |
| https://www.72andsunny.com/careers | Claude | no open jobs: SmartRecruiters: no name given, 0 jobs (guessed from the name; $0.03) | https://jobs.smartrecruiters.com/72andSunny | changed | no such board: SmartRecruiters answers 0 jobs for any name (P-041) |
| https://www.momentumww.com/careers | Claude | Greenhouse: Momentum, 2 jobs (guessed from the name; $0.03) | https://boards.greenhouse.io/momentumww | new: found | jobs link to momentumww.com (2 "pipeline" postings) |
| https://www.biltrewards.com/careers | Claude | no supported board ($0.06) |  |  |  |
| https://www.tenex.ai/careers | Claude | Ashby: TENEX.AI, 44 jobs (linked from the company's pages; $0.05) | https://jobs.ashbyhq.com/tenex | named | board page titled "TENEX.AI Jobs" |
| https://www.wiz.io/careers | Claude | Greenhouse: Wiz, Inc., 84 jobs (guessed from the name; $0.04) | https://boards.greenhouse.io/wizinc |  |  |
| https://www.mischiefusa.com/ | Claude | no supported board ($0.05) |  |  |  |
| https://www.squarespace.com/about/careers | Claude | Greenhouse: Squarespace, 24 jobs (guessed from the name; $0.04) | https://boards.greenhouse.io/squarespace |  |  |
| https://www.spotifyjobs.com/ | Claude | no supported board ($0.06) |  | lost | Claude turned down the 0-job Lever board this time (P-039 counted it as found before) |
| https://www.warbyparker.com/careers | Claude | no open jobs: SmartRecruiters: no name given, 0 jobs (guessed from the name; $0.04) | https://jobs.smartrecruiters.com/warbyparker | new: no open jobs | a real Warby Parker board on SmartRecruiters, with no jobs |
| https://www.hims.com/careers-professional | Claude | Ashby: Hims & Hers, 141 jobs (guessed from the name; $0.02) | https://jobs.ashbyhq.com/hims-and-hers | new: found |  |
| https://www.nerdwallet.com/careers | Claude | Ashby: NerdWallet, 19 jobs (guessed from the name; $0.06) | https://jobs.ashbyhq.com/nerdwallet | named | board page titled "NerdWallet Jobs" |
| https://www.betterment.com/careers | Claude | Greenhouse: Betterment, 19 jobs (guessed from the name; $0.04) | https://boards.greenhouse.io/betterment |  |  |
| https://www.chime.com/careers | Claude | Greenhouse: Chime Financial, Inc, 77 jobs (guessed from the name; $0.02) | https://boards.greenhouse.io/chime | new: found |  |
| https://www.robinhood.com/us/en/careers/ | Claude | Greenhouse: Robinhood, 212 jobs (guessed from the name; $0.05) | https://boards.greenhouse.io/robinhood | new: found |  |
| https://www.coinbase.com/careers | Claude | Greenhouse: Coinbase, 225 jobs (guessed from the name; $0.02) | https://boards.greenhouse.io/coinbase | new: found |  |
| https://www.headspace.com/careers | Claude | no open jobs: SmartRecruiters: no name given, 0 jobs (guessed from the name; $0.03) | https://jobs.smartrecruiters.com/Headspace | new: no open jobs | no such board: SmartRecruiters answers 0 jobs for any name (P-041) |
| https://www.calm.com/careers | detection | Greenhouse: Calm.com, 1 job | https://boards.greenhouse.io/calm |  | matches the hand-found board |
| https://www.instacart.careers/ | Claude | Greenhouse: Instacart, 101 jobs (guessed from the name; $0.07) | https://boards.greenhouse.io/instacart |  |  |
| https://www.peloton.com/careers | detection | BambooHR: Pelotonwellfocused, 1 job; name warning | https://pelotonwellfocused.bamboohr.com/careers |  | now flagged: "doesn't look like peloton.com" (P-038) |
| https://www.away.com/careers | Claude | Ashby: Away, 13 jobs (guessed from the name; $0.02) | https://jobs.ashbyhq.com/away | new: found | store and luggage-quality jobs (Away) |
| https://www.liquiddeath.com/pages/careers | detection | Greenhouse: Liquid Death, 2 jobs | https://boards.greenhouse.io/liquiddeath |  | matches the hand-found board |
