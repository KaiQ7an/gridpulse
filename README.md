<div align="center">

# GridPulse

**Motorsport, lap by lap.**

A motorsport workbench: replay a Formula 1 race, compare laps and test a pit window;<br>
follow DTM championships, race weekends, drivers, teams and circuits.

Current data coverage is **Formula 1** and **DTM (2023–2026)**. GT World Challenge
and other championships are planned additions.

[![Tests](https://github.com/KaiQ7an/gridpulse/actions/workflows/test.yml/badge.svg)](https://github.com/KaiQ7an/gridpulse/actions/workflows/test.yml)
![Python](https://img.shields.io/badge/python-3.12%2B-3776AB?logo=python&logoColor=white)
![FastF1](https://img.shields.io/badge/data-FastF1-E10600)
![Streamlit](https://img.shields.io/badge/dashboard-Streamlit-FF4B4B?logo=streamlit&logoColor=white)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

[Open GridPulse · no account required](https://gridpulse-racing.streamlit.app/) · [Quick start](#quick-start) · [macOS / Homebrew](#macos-with-homebrew) · [Pit wall](#pit-wall) · [Onboard](#onboard) · [Pit stops](#pit-stops) · [Strategy](#strategy) · [Tyre analysis](#tyre-analysis) · [How it works](#how-it-works) · [Roadmap](ROADMAP.md)

</div>

## Strategy lab

### Safety car risk and tyre crossover

Open **Race replay → Strategy → Safety car risk & tyre crossover**. On a green
lap, the panel estimates the chance that the next lap is labelled SC or VSC.
It uses the latest rain and track temperature sample at or before the leader’s
crossing, ignoring observations over three minutes old. For race third, circuit,
rain sensor and track temperature band (below 25 °C, 25 to under 40 °C, or hotter),
each available group gets 100 pseudo-observations at the prior seasons’ overall
frequency. The estimates are averaged. These are timing flags, not accident reports.
The optional full-field switch holds the current estimates constant over remaining
laps. Manual inputs are the default.

The tyre tool compares holding the current tyre with changing at the end of a lap
and optionally switching back. Select the dry, intermediate or wet transition
and specify the window and assumed pace differences. The tyre names label scenarios.
A rain sensor alone cannot determine surface water or predict the fastest tyre.

**About → Safety car risk** scores the combined SC/VSC forecast against the
prior-season frequency on 3,669 eligible laps in 2024–2026. There are only 54
positive labels. The Brier differences are very small and the baseline wins in
2024. Rebuild the bundled report from local 2023–2026 snapshots with
`python -m gridpulse.undercut.conditions`.

### Full-field finish simulation

Open **Race replay → Strategy → Full-field simulation** at the **2026 Japanese GP, lap 9**
for 22 running cars, or the **2025 Bahrain GP, lap 23** for 20. Pick a driver and a
final compound. Compare the next stop with waiting three or five additional laps,
staying out when eligible, and the quickest dry plan on the fitted clock. Select
a strategy below the histogram to see all runners’ mean finish and shares of wins,
podiums and top-ten finishes.

In the default mode each plan gets 5,000 paired runs. Rivals minimise green-flag elapsed time over zero
or one more stop, respecting the two-compound rule unless wet tyres were used.
**Fixed** keeps these plans. **Dynamic** can move a stop forward when a simulated
SC/VSC discount covers the estimated extra tyre cost. A chaser stopping within two
seconds can trigger a cover from the closest eligible car ahead on the next lap.
The defender must already have a later stop planned and give up at most one second
of projected clean-air time. An earlier stop uses the fastest allowed compound for
the new stint. The selected driver follows the chosen plan. The same flag timeline
and lap and service shocks apply across policies and plans.
The field controls use the current green pit loss independently of the pit-window
what-if selector. One-lap SC and VSC events freeze relative pace and discount stops.
The engine sums independent Gaussian lap noise over green laps, with one service
shock per car. Equal projected times retain the current order.

Every running car must have dry pace, a known tyre age and a timed gap. Completed
lap gaps already capture lapped cars’ time deficits. Retired cars drop out. A pending
stop, missing data or a non-green lap pauses projections. The simulator compares
clocks at equal distance. It omits passing constraints, traffic, future retirements,
exceptional event rules, tyre inventory, and uncertainty in fitted parameters.
The full-field shares are conditional simulation outputs. The two-car temperature
adjustment below applies only to the undercut checkpoint.

### Multi-stop, traffic and overtaking

Turn on **Multi-stop · traffic & overtaking** in the full-field panel. Each plan uses
1,000 paired draws. The planner enumerates the remaining dry stint lengths and
compounds for up to two further stops. It compares the quickest clear-air schedule
for each feasible stop count ending on the selected compound, pitting next lap,
and the quickest schedule across compounds. Duplicate plans appear once.
Dynamic rivals may bring a planned stop forward by up to four laps under SC/VSC,
or up to two laps on the lap after a chaser pits within two seconds. Their tyre
choices stay fixed. The projected driver follows the selected schedule.

On green laps, the car behind loses up to 0.25 s by default, tapering linearly to
zero at a one-second gap. An adjacent challenger must first erase the gap. The
chance of converting a positive projected advantage is passing ease times
(0.5 + advantage in seconds), capped at 100%. Conflicting passes are settled
front to back, with one move per driver per lap. Blocked cars queue at least
0.05 s apart. **Traffic (s)** sums dirty-air and queue delays. **Passes** counts
successful on-track moves before pit entry. Pit cycles can change position
without adding a pass. Neutralised laps freeze track gaps but permit pit stops.

These are adjustable lap-level assumptions. The model does not resolve individual
corners, blue flags, tyre stock, new retirements or circuit-specific passing rates.

### Circuit passing history

Enable **Use circuit history** under **Multi-stop · traffic & overtaking** to compare
with the manual 65% setting. For each venue, only earlier seasons contribute.
The [profile](gridpulse/undercut/passing.json) uses 93 saved GPs from 2023–2026.
It counts adjacent cars separated by up to one second at a lap crossing, then
checks whether the order reverses by the next crossing. Both cars must have timed,
accurate dry laps under green with no pit entry, pit exit or stint change. The
opening lap is excluded. This proxy can include team orders or mistakes and
cannot see moves reversed before the line.

We add 150 observations at the earlier global reversal rate to shrink small samples
towards the field. Passing ease is 0.65 times the smoothed local rate divided by
the global rate, bounded to 0.15–0.95. Missing history falls back to 0.65.
This heuristic changes the chance of converting a simulated overlap. It does
not estimate the probability of passing directly. Rebuild the profile first
with `python -m gridpulse.undercut.passing`.

### Full-field historical check

Open **About → Full-field backtest** to filter by year and race distance.
Rebuild the [report](gridpulse/undercut/field_scores.json) with
`python -m gridpulse.undercut.field_backtest` from the project environment.
The offline run checks 33%, 50% and 75% of scheduled distance in 71 saved
2024–2026 Grands Prix. At each checkpoint, the forecast uses only lap rows up to
that lap, scheduled distance and the circuit reference. Every car with a crossing
at that distance participates. Final positions are used only for scoring.
All drivers can react in the historical dynamic run. Fixed and Dynamic share 1,000
draws per checkpoint. Traffic uses 1,000 separate lap-by-lap draws with all drivers
eligible to react, 0.25 s maximum drag and 65% passing ease. Each simulation assumes
SC and VSC chances of 1% each per lap.

| Policy | Finish MAE (places) | RMSE (places) | Podium Brier |
| --- | ---: | ---: | ---: |
| Hold running order | 1.766 | 2.740 | 0.05826 |
| Fixed | 1.595 | 2.515 | 0.04348 |
| Dynamic | 1.588 | 2.506 | 0.04288 |
| Traffic | 1.557 | 2.472 | 0.04144 |
| Circuit | 1.553 | 2.465 | 0.04165 |

Circuit repeats Traffic with the same draws and prior-season passing estimates.
Three checkpoints used the fallback. The change in finish error is small and
podium Brier worsens slightly, so the circuit setting remains opt-in.

Of 213 checkpoints, 109 from 59 races qualified. We skipped 68 with pit entries,
26 with non-green or unknown flags, 9 with unsuitable tyre data and 1 without
pit loss. We scored 1,974 driver observations, excluding 81 without numeric
finishing positions. MAE and RMSE compare mean simulated rank to recorded rank.
Brier compares podium share to top-three membership. Each scored observation
has equal weight. The dynamic improvement is small, checkpoints within a race
are correlated, and the eligible subset favours dry, uninterrupted running.
This comparison cannot establish that reacting would have improved actual results.

### Two-car undercuts

Try the **2025 Bahrain GP, lap 23** in Race replay. Open **Strategy → Advanced strategy**
and select a battle. The Monte Carlo panel compares pitting next lap with waiting three or
five more laps when distance permits. Each plan uses the same 5,000 random draws. The
opponent's stop stays fixed. The common finish line is eight laps ahead or the race end,
whichever comes first. A positive margin means the chasing car leads on elapsed time.

Open **Pit stops → Pit crew intelligence** at lap 50 for service distributions and a
counterfactual. Reduce the first car's stationary time while holding every other clock
fixed. A flip only describes the order at the end of the rival's out-lap. Same-lap
teammate stops flag possible stacking. Lane excess includes transit variation and cannot
isolate queue time or assign fault. Missing service measurements stay missing.

**About → Model evaluation** compares 2024–2026. Rebuild the
[scorecard](gridpulse/undercut/evaluation.json) from the 71 saved Grands Prix with
`GRIDPULSE_OFFLINE=1 python -m gridpulse.undercut.evaluation` from the project environment.

| Season | Next clean lap MAE vs last lap (s) | Pit lap MAE vs even split (laps) | Undercuts | Brier raw → adjusted |
| --- | --- | --- | --- | --- |
| 2024 | 0.459 vs 0.413 | 4.366 vs 4.700 | 82 | 0.205 → 0.178 |
| 2025 | 0.454 vs 0.356 | 5.339 vs 5.292 | 66 | 0.268 → 0.224 |
| 2026 | 0.519 vs 0.440 | 6.051 vs 5.146 | 50 | 0.231 → 0.196 |

A constant 50% forecast scores 0.250. A single temperature (2.457) minimises log loss
on 2024 exchanges. Its 2024 score is in-sample. Both later seasons use that frozen
temperature. Each raw share is clipped to [0.0001, 0.9999] before scaling its log odds.
The adjustment appears only after 2024 under default green conditions, for a chaser
stopping next lap at the rival’s out-lap checkpoint. Longer-horizon strategy tables
keep the raw simulation shares. The historical evaluation uses actual fresh compounds
and response delays. The replay panel assumes both drivers take the selected compound.

Lower is better. In 2025, the highest probability bin averaged 95% (83.5% after adjustment) but only 11 of 17
first stoppers emerged ahead. Treat simulated shares as sensitivity checks. The replay
fits use laps available before the decision. The offline undercut check conditions on
actual compounds and stop schedules, compares clocks just after the second out-lap and
excludes non-green exchanges. P95 measures one 5,000-draw plan, excluding fitting, data
loading and rendering. Timings vary by machine.

### Assumptions

The simulator uses fixed fitted tyre parameters and independent Gaussian lap and service
shocks. Common track evolution cancels. Optional quadratic wear, dirty-air loss inside
one second and uniform out-lap traffic are scenario inputs. Each simulated lap draws
one shared flag state. SC and VSC freeze relative pace and scale green loss to 55% and
70% respectively for that lap. Real deployments can last longer and compress gaps.
There is no full-field passing, tyre inventory or retirement model.

## What GridPulse adds to timing data

| Question | Implementation | Evidence and limits |
|---|---|---|
| **When would a stop make sense at this replay lap?** | Fits tyre wear and a shared fuel/track trend using only laps already completed; compares stop laps and compounds. | [Replay-boundary tests](tests/test_replay_boundaries.py) and a [reproduced 625-stop backtest](docs/data-validation.md#the-same-idea-for-the-pit-window). This tyre/pit-loss model does not predict traffic or future safety cars. |
| **Can the reconstructed finish be trusted?** | Checks the final timing tower against the saved official classification: winner, top ten order and finishers’ laps down. | [89 bundled Grands Prix + 24 sprints rechecked](docs/data-validation.md#reproduced-snapshot-check-17-october-2026), with a reproducible `gridpulse check` command. This checks classification consistency, not every mid-race gap or pixel. |
| **Are two telemetry samples at the same place on track?** | Projects X/Y samples onto a shared reference path with a local search window, reducing drift from separately integrated distances. | [Alignment implementation](gridpulse/onboard/compare.py) and [synthetic geometry tests](tests/test_compare.py). Resolution remains limited by the source GPS and telemetry. |

**Two series, one workbench.** Formula 1 has lap replay, telemetry and strategy tools. DTM has
sourced championship tables, weekend summaries and driver/team/circuit exploration. Use the
**Racing series** switcher; each series keeps its own selections.

**Try it immediately:** [open the home page](https://gridpulse-racing.streamlit.app/), choose Formula 1 or DTM,
or jump into a recent weekend. Formula 1's **Strategy** and **Tyres** tools sit inside the replay.
New to racing? The [two-minute race guide](https://gridpulse-racing.streamlit.app/learn) introduces the drivers,
lets you compare a next-lap stop with waiting two more laps, and explains the model's time difference and limits.
Home summaries and the first replay use bundled snapshots, without an online schedule or timing download. **Check latest races**
loads the full calendar when you want a newer session. An idle Community Cloud app may still
need to wake up; no fixed startup-time guarantee is implied.

<p align="center">
  <a href="https://gridpulse-racing.streamlit.app/">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="docs/images/home_dark.png">
      <img src="docs/images/home_light.png" alt="GridPulse home: Formula 1 and DTM, with direct strategy moments" width="900">
    </picture>
  </a>
  <br><sub>Choose a series or open a strategy moment at its selected lap</sub>
</p>

## Features

First visit? [Try the two-minute guide](https://gridpulse-racing.streamlit.app/learn):
meet the drivers, change a stop timing and compare two tyre-use timelines. The feedback
uses the same current-lap model as the replay, with its assumptions shown alongside it.
Pinned weekends, the last replay, followed DTM entries and radar preferences can be remembered
on this browser without an account. Home’s **Saved on this browser** panel can forget them and
disable memory; explicit links take priority and returning replays keep results hidden.


Both series use the same sidebar design, full-name driver selectors and season-specific teams.

**Home** (`/`)

- A skippable **Race guide** (`/learn`) starts with the people and situation at Hungary 2025 lap 18.
  One timing choice changes at a time; feedback uses the same tyre model as the workbench, fitted only
  through that lap. It reveals no eventual result and preserves an existing replay's saved selections.
- Equally sized Formula 1 and DTM entries with attributed team photography and direct feature links.
  Local car silhouettes remain visible if an external photo cannot load.
- Featured strategy moments open Hungary 2025 L18, Baku 2026 L18 or Bahrain 2025 L23 with
  the chosen drivers, lap and Strategy view already selected; future events stay hidden.
- Continue the last F1 replay at its selected lap, drivers, view and spoiler setting, or reopen the last DTM view.
- Filter recent weekends by series, season and venue. Podiums stay hidden until **Show results** is enabled.
  Pin up to four weekends to a shortlist, retained for the browser session, and load more results on demand.
- Explore F1 on a world globe or regional maps; DTM opens directly on Europe. Zoom and select a venue to open its circuit file.
- The landing page reads saved summaries without fetching a live calendar or building race telemetry.
  Replay has a dedicated `/replay` route; existing `/?year=…&round=…` links open it with their selections intact.

**`pitwall`: race-day dashboard** (available now)

- Any race from 2018 to the latest Grand Prix, picked from the sidebar, and on sprint weekends the
  sprint as well.
- **Replay**: a player bar under the header. Press Play and the whole dashboard advances a lap at a
  time (1×, 2× or 4×), drag the slider, or type a lap number to jump straight to it. A status strip shows the lap,
  leader and track status. Fastest lap, best sectors and weather share a compact two-row strip.
- A plain-language situation and conditional strategy summary appear above the workbench. Timing/tyre
  definitions open beside that summary; driver selectors and the animated timing tower display full names.
  Compact timing columns drop away on narrow cards to preserve readable names and leader gaps.
- **Event timeline** (collapsed by default): hover or focus a pit stop, pass, fastest lap, retirement or track-status
  change; click to pause and jump to that lap. Filter by event type; numbered markers open all events on
  crowded laps without a separate dropdown. Spoiler-free mode only sends events through the current replay lap to the browser.
- **Timing tower**: running order with a green ▲ or red ▼ for places gained or lost on the lap
  (against the starting grid on lap 1), gap to the leader, interval (green when within a second), last
  lap, tyre compound and age, stops, lapped cars and retirements, with a pit flag on the lap a car
  boxes and your focus drivers highlighted. Under a safety car, VSC or red flag a banner slides in
  above it with the number of laps run so far. During a replay rows
  slide into place on overtakes and the gaps count smoothly from lap to lap.
- **Gaps** (the race trace): seconds behind the leader for every car, focus drivers in team colours.
- **Positions**, **tyre stints** in running order, **degradation so far** for the focus drivers,
  **clean-lap pace** by compound, and race control **messages** up to the current lap.
- Track status, fastest lap and fastest sectors so far (in purple, with team colours; hover a sector
  for P2 and P3 and their gaps), track temperature and rainfall in mm/h at the current lap; safety car
  and VSC laps shaded. F1's feed only says whether the track sensor sees rain, so the millimetres
  come from Open-Meteo's hourly weather-model estimate for the circuit.
- **Race feed**: what happened lap by lap (pit stops, passes on track, new fastest laps, safety
  cars, retirements, the finish) with a one-line state of the race on top. While the replay moves
  forward, new fastest laps, retirements, race control (safety car, VSC, red flag, green flag) and
  the winner at the chequered flag also pop up as in-page notifications styled like the broadcast
  graphics.
- **Circuit map**: the track drawn from the race's fastest lap as actually driven (or the circuit
  outline before 2023), with the start/finish line, and the fastest S1/S2/S3 so far beside it.
- **Pit stops**: every stop so far, newest first, with how long it took (pit entry to exit, and
  the time stood still in the box where the timing feed has it), tyres off and on, the time it
  cost against the cars that stayed out and the places lost; the quickest stops and the quickest
  crews by team; and what each stop cost lap by lap. Drives through the pit lane on the same tyres
  (a penalty, or the field sent through behind the safety car) aren't counted as stops.
- **Strategy**: the typical pit loss, where each car would rejoin if it pitted at the end of this
  lap and how many laps on new tyres it would take to close on the car ahead, a **pit window**
  (the best lap to stop and what stopping earlier or later costs, from a tyre model fitted on the
  race's laps so far) with approximate model ranges, and every undercut and overcut so far with its outcome.
  The **Undercut radar** lets you vary fresh tyres, a rival's response delay and extra stop cost for
  adjacent cars within 3.5 s. Hover a point for its assumptions and evidence; click it to select the
  chaser's pit window. It uses only the replay's known laps and distinguishes measured edges,
  uncertain comparisons and prior-led estimates.
- **Radio**: team radio clips up to the current lap, playable in the page, with a microphone in
  the timing tower when a driver's clip comes in. Prepared transcripts and Chinese translations are read from cache; transcribed radio also appears as
  quotes in the race feed. Run `gridpulse radio --transcribe --translate` locally to prepare missing text;
  the web page never downloads or runs speech/translation models.

**Qualifying** (a page in the pit wall)

- The knockout classification: Q1, Q2 and Q3 times with the fastest of each part in purple,
  dashed lines where cars went out, gap to pole, and each driver's ideal lap (their best three
  sectors added up) with the time they left on the table.
- Where the time went: every driver's best sector against the fastest of the session.
- Every push lap through the session, showing the track getting quicker as it rubbers in.
- Sprint qualifying on sprint weekends. Deleted laps are left out (from race control's
  "TIME ... DELETED" messages when the data comes from OpenF1).

**Teams** (a page in the pit wall)

- A season team by team, from the saved races: constructors' points, wins, podiums, poles, both
  cars in the points and retirements, and each driver's numbers, tied to a team race by race so
  mid-season swaps land in the right place.
- The teammate battle: who finished ahead and who out-qualified whom, and the median qualifying
  gap in the last part both set a time in.
- Every Grand Prix finish for both drivers, the constructors' table, and the pit crew's median
  stationary time against every other team's.
- Headquarters, founding background, sourced history and dated constructors’ titles for the
  2023–2026 entrants. Only the selected season’s teams appear; predecessor titles stay separate.
  Links open a team directly: `/teams?year=2025&team=McLaren`.

**Season** (a page in the pit wall)

- The championship from the saved races: drivers' and constructors' standings with the gap to
  the leader, the points race through the year, and who led the championship after which rounds.
- Every Grand Prix finish in one grid, drivers in championship order and rounds across, coloured
  for the podium, points and retirements, with pole and fastest lap marked.
- Round by round: pole, winner, fastest lap and sprint winner, each opening its replay.

**Drivers** (a page in the pit wall)

- One driver's season: points, wins, podiums, poles, fastest laps, laps led and retirements, the
  average grid slot and finish, places gained a race, and the teammate battle.
- Grid to flag at every Grand Prix, points through the year against the teammate and the leader,
  and every weekend's qualifying, grid, finish, sprint and points.
- Highlights picked from the season: best comeback, the win from furthest back, poles turned into
  wins, hat-tricks (pole, win and fastest lap), the longest run in the points.

**Circuits** (a page in the pit wall)

- An interactive world globe with circuit markers, rotation, zoom and four regional maps:
  Europe & Caucasus, the Americas, Asia-Pacific and the Middle East. Select a marker, browse
  a region or search by circuit, city or country; circuit facts work without saved race data.
- Filter circuit cards by permanent, street or hybrid layouts; sort by name, length or first
  Grand Prix. A result count and Clear filters action make it easy to recover an empty search.
- Hover or focus a circuit card to rotate the globe toward it and preview its facts; map markers
  highlight the corresponding card and country without a page reload.
- **Corner guide**: hover the racing line or numbered turns, pin a corner, step with the arrow
  buttons/keys, or play a lap tour. Drag the progress bar, pause and resume, and choose 0.5×,
  1× or 2× preview speed. Copy a pinned corner link to restore it on another visit, for example
  `/circuits?region=asia-pacific&circuit=suzuka&corner=T15`.
  Speed, gear and approximate brake-on approach distance come
  from an explicitly labelled reference lap. Missing telemetry or numbered geometry stays unavailable;
  the tour animation is a visual guide, not a real-time replay. Reference tours are bundled offline;
  rebuild them with `.venv/bin/python tools/update_corner_tours.py` using saved races and source caches.
- **Compare circuits**: select up to three venues and switch between length, median reference pit
  loss, the percentage of saved races with a full safety car, and stops per classified finisher.
  Each venue's saved years and sample size remain visible. Export all metrics and coverage as
  CSV; shared links retain the selected metric, for example
  `/circuits?compare=monza,suzuka&metric=safety-cars`.
- Each circuit has layout length, race laps, first Grand Prix, a track outline and an introduction,
  plus F1's published race lap record and the drivers with the most wins and pole starts at that
  venue. Historical records include tied leaders, years, source links and a reference date;
  they are separate from the locally saved race statistics below.
- One track across the saved years, matched by circuit rather than name (Monaco and Monte Carlo
  are the same place): winner and where they started, pole and fastest race lap times, safety
  cars, VSCs, red flags and rain, and the winner's tyres.
- Pole and fastest lap year on year, how many times the finishers stopped, the most used tyre
  run, and the circuit's pit stop cost.
- Pages open from links: `/season?year=2025`, `/drivers?year=2025&driver=NOR`,
  `/circuits?circuit=monza`.
- Open the atlas at `/circuits`, or a regional map at `/circuits?region=asia-pacific`.
  Facts and records are bundled for offline use. Refresh the reference data from the repository
  root with `.venv/bin/python tools/update_circuit_atlas.py --as-of YYYY-MM-DD`.
  The updater caches source responses in `cache/atlas`; add `--refresh` when updating the reference.
  Map geometry is public-domain [Natural Earth](https://www.naturalearthdata.com/),
  rendered with the bundled [D3](https://d3js.org/) library (ISC license in the component directory).

**`onboard`: telemetry lap comparison** (available now)

- Any two drivers in any session, defaulting to the fastest driver and their teammate.
- In the dashboard, switch to **Choose laps** for any two valid timed laps, including two laps from
  the same driver. The lap pickers show time, compound and tyre age; deleted laps are excluded.
  Blue/orange comparison colours distinguish teammates or two laps from the same driver, with continuous traces for both.
  Links preserve both choices: `/onboard?year=2025&round=4&session=R&drivers=HAM,HAM&mode=laps&lap_a=10&lap_b=20`.
- A plain-English summary of where the lap was won: sectors, and the corners with the biggest gains.
- Speed, throttle, brake and gear against distance, with a gap trace shaded in the colour of
  whoever is ahead, corner numbers and sector lines, and a zoom into each sector.
- A track map coloured by who was faster in each of 25 mini-sectors, and a chart of the time
  gained in every corner.
- A page in the pit wall, or an HTML report from the command line.

**`undercut`: pit stops and strategy** (available now)

- Every stop with its pit lane time, tyres and the time it really cost, measured against the cars
  that stayed out on the same laps, so stops under a safety car or VSC are judged fairly.
- The circuit's typical green-flag pit loss.
- Undercut and overcut battles: two cars within 3.5 s, one pits and the other answers within six
  laps. The gap before and after both stops says whether it worked.
- A rejoin projection: if a car pits now, which position it comes out in and who it's next to.
  It starts from the circuit's reference pit loss (green, VSC and safety car figures), switches to
  this race's own median once three green-flag stops have happened, and uses the cheaper figure
  while the race is neutralised.

**`radio`: team radio** (available now)

- Every clip in a session from the F1 archive, placed on the lap its driver was on, playable in
  the pit wall or listed (and optionally downloaded) from the command line.

**`stints`: race pace and tyre degradation report** (available now)

- Filters each driver's race to representative laps: no lap 1, no pit in/out laps, green flag
  only, FastF1's accuracy check, and a 107% outlier cut.
- Fuel correction (default 0.06 s per lap of fuel burned, adjustable or switchable off).
- A straight-line fit of lap time against tyre age for every stint gives the degradation rate in
  seconds per lap. Charts and CSVs are saved for further work.

**DTM** (`/dtm`)

- Use the **Racing series** switcher at the top left to move between Formula 1 and DTM.
  Both championships use the same sidebar menu style and retain their selections when you switch away.
- Official 2023–2026 driver, team and manufacturer standings, retaining published order,
  race points and qualifying points. Interactive cumulative points charts with hover details
  and selectable entries; manufacturer colours and distinct line patterns.
- A clickable calendar opens a weekend overview: Race 1 and Race 2 podiums, plus the top
  three from both qualifying sessions (groups stay separate). Each card opens its full
  classification with one click. Practice and full results retain lap times, gaps,
  pit-stop counts and DNF/DNS/DSQ statuses.
- Compare up to four drivers: points, wins, podiums and classified finishes through the season.
  Share links retain the season, view, weekend, session and compared drivers. Export tables as CSV.
- **Teams**: introductions for the selected season’s participating teams, including guests.
  Headquarters, founding background, team history, dated honours, sponsored entrant names,
  season drivers, first points, first win and results. GT3 models and attributed photographs sit inside each team profile;
  model reference photos are labelled when they do not show that team’s season livery.
- **Drivers**: biographical introductions, birthday, nationality, DTM debut, season portrait,
  official profile links, first-points/first-win milestones and race-by-race results. F1's Drivers page has the same profile card.
- **Circuits**: the selected season’s eight venues on a Europe map (with an optional world view), official DTM layout diagrams,
  sourced venue histories, length comparisons and links back to the race weekend. Covered records (fastest race lap,
  most wins and qualifying P1s) use 2023 through the selected season; qualifying groups stay separate from combined P1s.
- Driver menus show full names on the left and their session/season teams on the right; multi-select tags keep names only.
- Official data from [dtm.com](https://www.dtm.com/en/results). Bundled official snapshots open
  first without waiting for the network. Refresh data checks any supported year; refreshed data
  is cached for 30 minutes. Snapshots also keep the section usable during an upstream failure. The fetched time
  and provisional status are shown. This section provides classifications, not telemetry replay.
- Refresh a checked-in snapshot with `python -m gridpulse.dtm.refresh --year 2026`.
  See [DTM data coverage](docs/dtm-data.md) for adapter boundaries and verification.

**Planned** (see the [roadmap](ROADMAP.md))

- A live mode for the pit wall on race day.

## Quick start

You need Python 3.12 or newer.

```bash
git clone https://github.com/KaiQ7an/gridpulse
cd gridpulse
python3 -m venv .venv
.venv/bin/pip install -e .
```

Then, from the project folder:

```bash
.venv/bin/python -m gridpulse pitwall
```

The pit wall opens in your browser at <http://localhost:8501>. Press **Ctrl+C** in the terminal to
stop it. Bundled races load from `snapshots/`. A race outside that collection downloads its timing
data into `cache/` (gitignored); the first download can take up to a minute.

With the virtual environment activated (`source .venv/bin/activate`) the shorter `gridpulse pitwall`
works too.

For a MAMP PRO local hostname and HTTPS entry, see the [local reverse-proxy setup](docs/local-mamp.md).

### macOS with Homebrew

Install [Homebrew](https://brew.sh/) first if `brew` is not available. Then install Git and
[Python 3.12](https://formulae.brew.sh/formula/python@3.12), and create a separate environment for GridPulse:

```bash
brew install git python@3.12
git clone https://github.com/KaiQ7an/gridpulse.git
cd gridpulse
"$(brew --prefix python@3.12)/bin/python3.12" -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -e .
.venv/bin/python -m gridpulse pitwall
```

The `brew --prefix` command locates Python on both Apple Silicon and Intel Macs. Homebrew installs
the prerequisites; GridPulse is installed from this repository into `.venv`. There is no published
GridPulse Homebrew formula or tap at present.

On later runs, open a terminal in the `gridpulse` folder and run `.venv/bin/python -m gridpulse pitwall`.
To update, stop the server, run `git pull --ff-only` and `.venv/bin/python -m pip install -e .`, then
start it again. Local source changes should be committed or stashed before pulling an update.

## Pit wall

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/pitwall_dark.png">
    <img src="docs/images/pitwall_light.png" alt="Bahrain 2025 lap 23: compact timing status and a theme-aware event timeline" width="900">
  </picture>
</p>

Any race opens from a link: `?year=2026&round=15` (add `&session=sprint` for a sprint). The address
bar also preserves the current lap, focus drivers and view, for example
`?year=2026&round=17&lap=24&drivers=HAM,ANT&view=Strategy`.

Turn on **No spoilers** to start on lap 1 with the first three cars on the grid selected (driver
codes in alphabetical order when the grid is unavailable). Future
pit-stop overlays are hidden in that mode. Lap, leader, track status and fastest lap share a compact
two-row status strip with sector bests and weather. The timing-tower driver names open their season.
With two focus drivers selected, **Compare these drivers** opens Onboard at the same event and session.

**Live** reads versioned SQLite snapshots published by a separate collector; page refreshes do not
download timing data. Start one collector in a separate terminal on the same macOS/Linux host.
Set `OPENF1_API_KEY` in that process's environment, and set the variables below to a confirmed
session's year, round, UTC start and scheduled laps (omit `--laps` if the distance is unknown):

```bash
.venv/bin/python -m gridpulse collect-live \
  --year "$RACE_YEAR" --round "$RACE_ROUND" --session R \
  --start "$RACE_START_UTC" --laps "$CONFIRMED_LAPS"
```

The default database is `cache/live.sqlite3`; `GRIDPULSE_LIVE_DB` selects another path shared by
the collector and web process. A file lock prevents duplicate collectors for the same session/store.
SQLite WAL provides atomic reads; snapshots use JSON and Parquet, not executable object serialization.
The collector prints collection duration and snapshot bytes. The frontend needs no API token when
fresh worker metadata exists. Run `collect-live --help` for `--once` and polling interval options.

The **Broadcast display delay (s)** slider adds 0–60 seconds after receipt. Timing, messages, radio
and strategy use the same stored snapshot, including when a visitor opens the page after collection
began. Up to 32 snapshots are retained within five minutes; missing history shows a buffering state.
Collection runs no faster than once per 10 seconds after the preceding collection finishes. A slow
provider can increase that interval; snapshot age and a stale-data warning expose this. Source latency
is additional. The collector still downloads full dynamic endpoint histories; incremental fetching,
cross-host storage and active-weekend/load validation remain outstanding.

| Option | Default | Meaning |
|---|---|---|
| `--port` | `8501` | Port for the local web server |
| `--no-browser` | off | Start the server without opening a browser tab |

The server only listens on this computer (`localhost`).

## Onboard

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/onboard_dark.png">
    <img src="docs/images/onboard_light.png" alt="Onboard comparison of Verstappen and Leclerc in 2026 Singapore qualifying" width="900">
  </picture>
</p>

In the pit wall, open **Onboard** in the sidebar.

For 2026 sessions, **2026 energy context · observed driving phases** compares full-throttle,
braking, lifted/no-brake and partial/transition time for the selected laps. Coverage shows how
much of each official lap has usable adjacent control samples; gaps over one second and invalid
samples are excluded. Peak-to-end full-throttle speed-loss windows are observations, not ERS
diagnoses. The loaded public channels contain no battery state of charge, MGU-K power or
harvested energy, so the panel never invents battery percentages or recovered MJ.
See [OpenF1's field list](https://openf1.org/docs/#car-data) and the dated
[FIA energy-management announcement](https://www.fia.com/news/refinements-2026-fia-formula-1-regulations-agreed-all-stakeholders).
No single numerical power/recharge limit is assumed across the entire 2026 season.

In the web Onboard duel, use the previous and next sample buttons or press `,` and `.` to pause
and step through the replay. These are resampled playback points, so the interval can differ
from the original sensor sampling rate. Left and right arrows jump 0.5 seconds, or 2 seconds
with Shift. Click the player first to give it keyboard focus. Switching tabs suspends the
clock, and returning resumes playback only if it was running.

The command below generates the existing telemetry report; the energy panel is in the web Onboard page.

If a lap has sampling gaps or unmatched positions, web Onboard keeps available controls on an elapsed-time
chart with gaps left disconnected. GPS delta, mini-sector winners and corner-point comparisons are
withheld for that selection. OpenF1 car/location matches must be within 0.5 s; adjacent duplicate car
timestamps are deduplicated and control gaps over 1 s are reported. These are quality thresholds,
not a guarantee of metre-level position accuracy. The CLI spatial report stops with an explanation.

```bash
.venv/bin/python -m gridpulse onboard --year 2025 --event Hungary --session Q --drivers LEC HAM --open
```

| Option | Default | Meaning |
|---|---|---|
| `--year`, `--event` | `2025`, `Hungary` | Which weekend |
| `--session` | `Q` | `Q`, `R`, `SQ`, `S`, `FP1`, `FP2` or `FP3` |
| `--drivers` | fastest and teammate | One or two driver codes |
| `--open` | off | Open the HTML report when done (macOS) |

The report is a self-contained HTML file in `outputs/onboard/`, plus the corner table as CSV.
Driver titles, telemetry, delta shading and mini-sector maps use the same comparison palette.
Different teams retain the session's team colours. Teammates, two laps from the same driver,
or matching source colours use blue for the reference lap and orange for the comparison lap,
with continuous lines for both and hatching on the second driver's corner gains as an extra cue.

## Pit stops

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/pitstops_dark.png">
    <img src="docs/images/pitstops_light.png" alt="Pit stops view: every stop with pit lane and stationary time, cost and places" width="560">
  </picture>
</p>

In the pit wall, pick **Pit stops** above the charts. Every stop up to the current lap, newest
first: how long it took from pit entry to pit exit and, where F1 publishes it, how long the car
stood still in its box; the tyres off and on; the time it cost against the cars that stayed out;
and the places lost or gained. Stops under a safety car or VSC are tagged, the quickest times are
purple, and below them are the quickest stops and the quickest crews by team. In the 2026
Barcelona Grand Prix Albon's crew turned him round in 2.1 s on lap 29.

## Strategy

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/strategy_dark.png">
    <img src="docs/images/strategy_light.png" alt="Bahrain 2025 lap 23: Hamilton's estimated pit window and relative stopping costs" width="900">
  </picture>
</p>

In the pit wall, pick **Strategy** above the charts. From the command line:

```bash
.venv/bin/python -m gridpulse undercut --year 2025 --event Hungary --open
```

In the 2025 Hungarian Grand Prix the typical stop cost 20.2 s. Piastri pitted on lap 18, 2.5 s
behind Leclerc, and Leclerc answered a lap later: Piastri gained 1.3 s but stayed behind, so the
undercut failed.

| Option | Default | Meaning |
|---|---|---|
| `--year`, `--event` | `2025`, `Hungary` | Which race |
| `--max-gap` | `3.5` | Cars within this many seconds count as a battle |
| `--open` | off | Open the HTML report when done (macOS) |

### Pit window

The pit window comes from a tyre model fitted on the race's clean laps up to the lap being shown:
each lap is driver pace + compound offset + wear × tyre age + a trend for fuel and track that is
the same for every car. Fresh tyres after a stop are what separate wear from that trend, and
typical figures act as weak priors, so a compound nobody has run yet still gets sensible numbers.
On slicks before the first clean lap, the dashboard explicitly labels a **Pre-race prior window**:
typical compound pace and wear produce relative plan costs without assuming observed driver pace.
Catch predictions wait for pace observations from both drivers. The fit updates as clean laps
arrive; wear counts as measured after five clean laps in a stint, not simply at race lap five.
Wet tyres remain unsupported. The Tyres view also labels its early typical-wear reference as unmeasured.
For every lap a car could stop on and every compound it could fit, it adds up the time to the
flag; the lowest is the best plan, and laps within a second of it are the window.

Optional shading propagates the fit's full parameter covariance into approximate central 90%
model ranges. Each plan is compared with the selected point-estimate reference plan, so that
reference has zero relative range and alternatives may extend below zero. The within-1-second
stopping window remains a separate rule; these ranges are not calibrated race-outcome probabilities.

The window optimizes tyres and pit loss, without traffic, rival responses, safety cars or tyre-life
limits. A separate **Undercut radar** explores a short green-flag response scenario: the chaser
stops next lap and the car ahead responds one to three laps later, both fitting the chosen fresh
compound. Equal total pit costs cancel; you can add an extra cost for the first stopper. Its ranges
also include lap noise. The radar waits for observed driver pace, excludes pit/out-laps and lapped
cars, and labels limited evidence explicitly. It does not know tyre inventory or predict actual stops.
See [the scenario, equations and validation](docs/strategy-radar.md).

The point-estimate window was backtested on every last green-flag stop of 2024 and 2025
(625 stops), deciding ten laps ahead, its best lap was within five laps of the team's choice 59 to
66% of the time and the real stop fell inside its window 51 to 54% of the time, a little better
than splitting the remaining laps evenly between the two stints (57 to 62%). This measures
agreement with teams' actual choices, not proof that either choice was optimal. Run it yourself:

```bash
.venv/bin/python -m gridpulse pitwindow --year 2025
```

## Team radio

```bash
.venv/bin/python -m gridpulse radio --year 2025 --event Hungary --drivers NOR PIA
```

Lists each clip with its lap and audio link. Add `--download` to save the mp3s into
`outputs/radio/`, or `--session Q` for qualifying.

To turn radio into text, install the optional speech model once, then add `--transcribe`:

```bash
.venv/bin/pip install -e ".[transcribe]"
.venv/bin/python -m gridpulse radio --year 2026 --event Singapore --drivers VER --transcribe
```

Transcription runs [faster-whisper](https://github.com/SYSTRAN/faster-whisper) (`small.en`) on your
own computer: about a second per clip, no account or API key, and every transcript is cached.
The prompt names the driver on the clip plus F1 jargon, which fixes most names ("Lando", not
"Landa"). Radio is noisy, so expect the odd misheard word.

Add `--translate` for a Chinese line under each transcript. Two engines:

```bash
.venv/bin/pip install -e ".[translate]"   # offline: Argos Translate's model via CTranslate2 (~70 MB)
.venv/bin/python -m gridpulse radio --year 2026 --event Singapore --translate

.venv/bin/pip install -e ".[claude]"      # Claude: needs ANTHROPIC_API_KEY, far better on noisy radio
.venv/bin/python -m gridpulse radio --year 2026 --event Singapore --translate --engine claude
```

Small offline models don't know F1, so before translating, the jargon is swapped for placeholders
that the model copies through and afterwards for the term a Chinese broadcast would use: "Box,
box" becomes 进站，进站 rather than 盒子, "stay out" 留在赛道上, "P3" 第3位, "turn one" 1号弯. The
Claude engine (`claude-opus-5-5`, low effort, server-side fallback if a request is declined) gets
the same glossary in its instructions. Translations are cached per engine next to the transcript.

## Tyre analysis

```bash
.venv/bin/python -m gridpulse stints --year 2025 --event Hungary --open
```

| Option | Default | Meaning |
|---|---|---|
| `--year` | `2025` | Season |
| `--event` | `Hungary` | Event name, location or round number |
| `--top` | `10` | Analyse the top N finishers |
| `--fuel-effect` | `0.06` | Seconds gained per lap from fuel burn (`0` to disable) |
| `--open` | off | Open the charts when the report is done (macOS) |

Charts and CSVs land in `outputs/<year>_<event>/`.

<table align="center">
<tr>
<td align="center"><img src="docs/images/pace_by_driver.png" alt="Race pace of the top 10" width="560"><br><sub><b>Race pace</b> · every clean lap of the top 10, by compound</sub></td>
<td align="center"><img src="docs/images/stint_degradation.png" alt="Tyre degradation per stint" width="300"><br><sub><b>Degradation</b> · fuel-corrected s/lap per stint</sub></td>
</tr>
</table>

Sample: the 2025 Hungarian Grand Prix (70 laps), top 10 finishers, 661 clean laps, 24 stints.

- **The medium was the race tyre to start on.** Opening medium stints lost about 0.02 s per lap
  on average after fuel correction; several were flat or even got quicker as the track rubbered in.
- **The hard fell away harder than its name suggests.** Hard stints averaged about 0.07 s per lap,
  and the final stints of Verstappen, Leclerc, Piastri and Russell were the worst in the field at
  0.10 to 0.15 s per lap.
- **That is the one-stop versus two-stop story.** Norris went medium to lap 30, then hard to the
  flag; Piastri stopped twice. On fresh hards Piastri was about 0.65 s a lap quicker than Norris
  between laps 48 and 60, but his final stint also degraded fastest of the two, and Norris held on
  to win.

These are first-order numbers: the fit doesn't separate tyre wear from track evolution or
traffic, and the fuel effect is a rule of thumb. The roadmap lists how to tighten them.

## How it works

```
gridpulse/
├── session.py         load a FastF1 session with the local cache; remember archive refusals
├── style.py           compound colours and symbols shared by every chart
├── stints/
│   ├── pace.py        clean laps, fuel correction, per-stint degradation fit
│   ├── plots.py       static matplotlib charts
│   └── report.py      the `stints` command
├── onboard/
│   ├── compare.py     align two laps on track, mini-sectors, corner speeds
│   ├── data.py        fastest laps with telemetry and circuit info
│   ├── charts.py      telemetry stack and track dominance map
│   └── report.py      the `onboard` command (HTML report)
├── undercut/
│   ├── analysis.py    pit stops, pit loss, undercut battles, rejoin projection
│   ├── window.py      tyre model and pit window, with its backtest (`pitwindow` command)
│   ├── charts.py      battle gap chart and pit-loss chart
│   └── report.py      the `undercut` command (HTML report)
├── radio/
│   ├── clips.py       team radio from the F1 archive, matched to laps
│   ├── transcribe.py  local Whisper transcription with an F1 prompt, cached
│   ├── translate.py   transcripts into Chinese: offline model + F1 glossary, or Claude
│   └── report.py      the `radio` command
├── quali/
│   └── data.py        one qualifying session: Q1/Q2/Q3, knockouts, ideal laps, deleted laps
├── sources/
│   ├── openf1.py      OpenF1 fallback, reshaped into FastF1's columns; circuit outline
│   └── weather.py     hourly rainfall (mm) at the circuit from Open-Meteo
├── checks.py          the `check` command: replayed finishes against the official results
├── snapshots.py       races saved ahead of time (`snapshot` command), so they open offline
├── season/
│   ├── data.py        a season from the saved races: standings, teammate battles, pit crews, drivers
│   ├── circuits.py    every saved Grand Prix at a circuit, year by year
│   └── facts.py       base, power unit and history for each team
├── deploy.py          what a hosted copy switches off
├── htmlreport.py      self-contained HTML reports shared by the commands
├── plotstyle.py       one look for every plotly chart, light and dark
├── pitwall/
│   ├── data.py        one race as plain DataFrames (laps, results, weather, messages)
│   ├── timing.py      timing tower, gaps, track status and stints at any lap; official finish
│   ├── events.py      the race feed: pits, passes, fastest laps, safety cars
│   ├── charts.py      interactive plotly charts
│   ├── tower/         animated timing tower (a small HTML/JS Streamlit component)
│   ├── ui.py          design primitives: header, status strip, sidebar, small marks
│   ├── tables.py      race, qualifying and season table renderers
│   ├── styles.py      load packaged CSS with the public Streamlit HTML API
│   ├── assets/        pitwall.css, atlas.css and home.css
│   ├── driver_picker.py  native driver-picker decoration, isolated from data and tables
│   ├── app.py         routing, session state and the race replay page
│   ├── home_page.py   series hub, saved weekends, pinned links and circuit map
│   ├── home_data.py   offline series covers, saved weekends and homepage links
│   ├── featured.py    curated strategy moments with lap, driver and view deep links
│   ├── views.py       its views: tyres, pit stops, strategy, radio, race control
│   ├── quali_page.py  the Qualifying page
│   ├── about_page.py  the About page, sharing curated strategy moments with Home
│   ├── season_page.py the Season page
│   ├── teams_page.py  the Teams page
│   ├── drivers_page.py  the Drivers page
│   ├── circuits_page.py the Circuits page
│   ├── onboard_page.py  the Onboard page
│   └── serve.py       the `pitwall` command
└── cli.py             `gridpulse <module>`
tests/                 unit tests on synthetic races, and every page rendered on the snapshots, run in CI
snapshots/             saved races and qualifying sessions
```

The [UI module boundaries](docs/ui-architecture.md) describe the shared styling and rendering layers.
The [screenshot notes](docs/images/README.md) record the views used for the current UI previews.

- **Tyre degradation.** `clean_race_laps` keeps representative laps,
  `add_fuel_corrected_time` subtracts `laps remaining × fuel effect` so every lap is compared as if
  it carried end-of-race fuel, and `stint_degradation` fits lap time against tyre age for each
  stint with at least five clean laps; the slope is the degradation rate.
- **Timing tower.** FastF1 records the session time at which every car completed every lap.
  `timing_tower` orders cars by when they crossed the line on a given lap (cars within half a
  second of each other by the timing feed's running position), takes gaps from those times, and
  counts laps down by how many laps the leader had finished when a car crossed. Cars that never
  complete the lap are lapped or, if their result says so, out. The last lap shows the official
  classification and its gaps, which is what counts after penalties and disqualifications.
- **Replay.** The dashboard body is a Streamlit fragment that reruns every 0.5 to 2 seconds while
  playing, moving the lap forward and recomputing everything from laps up to that point. Only the
  chart on screen is redrawn, and the timing tower is a small custom component whose iframe stays
  mounted, so rows can slide and gaps can count between laps instead of the table being replaced.
  The functions don't care whether the laps came from a finished race or a live feed, which is the
  plan for live mode.
- **Comparing two laps.** Each car's distance is integrated from its own speed, so over a lap it
  drifts by tens of metres, which at a slow corner looks like half a second of gap that isn't
  there. `align` instead places the second car on the first car's distance scale by matching GPS
  positions to the nearest point of the first car's path within a local progress window, smoothing
  the correction because single GPS points are only good to a few metres. NumPy searches batches
  of sliding windows, keeping temporary memory bounded as telemetry grows. The gap trace then
  agrees with the official sector splits. [Projection checks and a reproducible benchmark](docs/telemetry-projection.md)
  record output parity and local timings.
- **Pit loss.** A stop's cost is its in-lap plus out-lap minus the same two laps for the cars that
  stayed out, corrected by how much faster or slower this car was than them on the laps before.
  Comparing with the field on the same laps cancels out safety cars, VSCs and the track getting
  quicker, which a comparison with the car's own earlier laps would not.

Run the tests with `.venv/bin/pip install -r requirements-dev.txt && .venv/bin/python -m pytest`.

## Hosting

The public deployment is [GridPulse](https://gridpulse-racing.streamlit.app/). It follows this
repository's `main` branch on Streamlit Community Cloud, uses Python 3.12, and updates when
changes are pushed to GitHub. The package and the command are called `gridpulse` as well.
Public, searchable access was verified in the deployment settings and in a fresh Chrome
Incognito window on 18 October 2026; visitors can open the home page without signing in.

The pit wall runs on [Streamlit Community Cloud](https://share.streamlit.io) as it is: create an
app from this repository with `gridpulse/pitwall/app.py` as the main file and Python 3.12 in the
advanced settings. No secrets are needed. It installs from `requirements.txt`.

The current deployment dates from when the package was called `pitlens`, and Community Cloud can't
change an app's main file, so it still points at `pitlens/pitwall/app.py`. That file only starts
`gridpulse/pitwall/app.py`. The bound path was confirmed in the deployment panel on
18 October 2026. Keep this wrapper until a replacement deployment uses the new path and has
passed anonymous-access and navigation checks; deleting it first would stop the current app.

A fresh server has none of the cache a local copy builds up, so the recent races ship with the
repository as snapshots in `snapshots/` (laps, results, race control, weather, radio and its
transcripts, about 100 KB a race). They load locally and don't depend on F1's archive or
OpenF1 answering; anything else loads from the sources as usual. After a race weekend, add it
and commit:

```bash
.venv/bin/python -m gridpulse snapshot --year 2026 --round 18
```

Each saved race is loaded straight back and checked against the official result before it's
kept. The web UI reads prepared radio transcripts and translations only, locally and when hosted.
Prepare missing text with `gridpulse radio --transcribe --translate`, then rebuild its snapshot
before publishing. On a hosted copy (Streamlit Cloud, or `GRIDPULSE_HOSTED=1`), Onboard takes its
two laps from OpenF1 rather than downloading a whole session's telemetry.

## Troubleshooting

**`No module named 'gridpulse'` when running `gridpulse ...`.** On macOS, if the project sits in an
iCloud-synced folder (Desktop or Documents with iCloud Drive), iCloud marks files inside `.venv`
as hidden, and Python 3.13+ then skips the file that makes the editable install importable. Run
`.venv/bin/python -m gridpulse ...` from the project folder instead, which always works, or keep the
project outside iCloud Drive (for example `~/Developer`).

**"F1's live-timing archive didn't return timing data".** FastF1 downloads each session from F1's
public archive the first time you open it. When the archive refuses a request (it has been
answering HTTP 401), GridPulse switches to OpenF1 automatically; you only see this message if
neither source has the session.

## Data

Timing data comes from the public F1 live-timing archive via [FastF1](https://github.com/theOehrly/Fast-F1).
When the archive won't serve a session, GridPulse falls back to [OpenF1](https://openf1.org)'s free
historical API (laps, stints, pit stops, results, race control, weather, team radio and car
telemetry) with corner positions from the MultiViewer circuit API, reshaped into the same tables
so every page and command works the same. The page header says which source a race came from.

Checked against the archive on the 2026 Singapore Grand Prix, OpenF1 gives the same laps, pit
stops, undercut battles, finishing order and retirements; gaps agree to within about 0.2 s and
pit loss to 0.1 s. Its car telemetry is sampled about half as often, so onboard traces are a
little coarser. Track status (safety car, VSC, red flag, yellows) is rebuilt per lap from race
control messages.

Earlier archive-wide runs checked every Grand Prix from 2021 to the 2026 Singapore Grand Prix (131 races)
and every sprint since 2023 (24) against the official result: the replay's final timing tower had the same
winner, the same top ten in the same order and every finisher the same number of laps down. The
2023, 2024 and 2025 championship tables added up from the saved races match the official final
standings point for point. How, and what it caught along the way:
[docs/data-validation.md](docs/data-validation.md). To run the check yourself:

```bash
.venv/bin/python -m gridpulse check --year 2025
```

Add `--sprint` for the sprints, or `--round 15` for one race.
The 17 October 2026 offline rerun covers the **89 Grands Prix and 24 sprints actually bundled** in this
checkout; 2021 and 2022 contain one saved race each. The validation document separates both scopes.

Lap end times are only good to a few tenths, which matters in a photo finish: in the 2026
Azerbaijan Grand Prix OpenF1's lap times put Verstappen 0.003 s ahead at the flag, but Russell
won by 0.196 s. So the final lap shows the official classification and its gaps, and cars
crossing the line within half a second of each other mid-race are ordered by the timing feed's
running position. Where a penalty after the flag changed the result, the race feed says so
("COL classified P10, crossed the line P8") rather than inventing a last-lap pass, and
disqualified cars drop to the bottom of the tower marked DSQ. When OpenF1 has no time for the
last lap (it had none in the 2026 Australian Grand Prix), the finish is rebuilt from the result.

OpenF1 records a pit stop on the lap it was made. That's the in-lap where the pit boxes come
before the timing line, but the out-lap where the pit lane crosses it (Montreal, Melbourne);
the tyre stints tell the two apart. A new "stint" on the same set of tyres (a drive-through
or stop-and-go penalty, or the field sent through the pit lane behind the safety car) is
folded back into the one before. Stationary times come from OpenF1 as well (F1's archive
doesn't carry them); F1 only started publishing them in 2024 and they're patchy since, so
some races have none.

This project is unofficial and not associated with Formula 1 or any team.

## License

[MIT](LICENSE)
