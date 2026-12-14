# Roadmap

The goal is a race-day companion: something you can have open during a Grand Prix that shows
pace, tyres and strategy as the race unfolds. It is built in layers, each useful on its own.

## 1. `stints`: race pace and tyre degradation (done)

- [x] Clean-lap filter (pit laps, SC/VSC/yellow, inaccurate laps, 107% outliers)
- [x] Fuel correction and per-stint degradation fit
- [x] Pace and degradation charts, CSV export, unit tests, CI
- [x] Separate track evolution from tyre wear (compare drivers on different tyre ages in the same laps)
- [x] Run across a whole season and compare circuits (season-wide dry-tyre degradation & track-evolution comparison across circuits in CLI and on the Circuits page)

## 2. `onboard`: teammate telemetry comparison (done)

- [x] Speed, throttle, brake and gear against distance on each driver's fastest lap
- [x] Delta-time trace (laps aligned by GPS position, not integrated distance) and a track map
      coloured by who was faster in each mini-sector
- [x] Corner-by-corner table: minimum speed, braking points, throttle application and time gained
- [x] Compare explicitly chosen laps, including the same driver's laps across a stint;
      FastF1/OpenF1 adapters, tyre-age labels and shareable selections

## 3. `undercut`: pit-stop strategy explorer (done)

- [x] Every stop with pit lane time, tyres and its cost against the cars that stayed out
- [x] Typical green-flag pit loss per race
- [x] Undercut and overcut battles with before/after gaps and a verdict
- [x] Rejoin projection: where a car comes out if it pits now
- [x] Circuit reference pit loss (green, VSC, SC) until this race has three green-flag stops of its own
- [x] Stationary time per stop (from OpenF1, where F1 publishes it), places lost, quickest stops and crews
- [x] Leave out drives through the pit lane on the same tyres (penalties, field sent through under SC)
- [x] Tyre model and pit window: best lap to stop, the window, and when a fresher tyre catches the car
      ahead; backtested against every last stop of 2024 and 2025 (`gridpulse pitwindow`)
- [x] Approximate parameter ranges for stop plans, retaining covariance and separating them from
      the within-one-second stopping window
- [x] Replay-aware undercut radar: adjacent-car response scenarios, fresh compound/delay/cost
      controls, evidence labels and ranges with future lap noise (not calibrated overtake odds)

## 4. `pitwall`: race-day dashboard with replay (done)

- [x] Pick a season, event and focus drivers in the browser
- [x] Replay mode: step through a past race lap by lap as if it were live, with every chart
      updating, so the whole live pipeline can be built and tested on any weekend
- [x] Timing tower, race trace, positions, tyre stints, degradation so far and clean-lap pace
- [x] Lap-end closing trends for selected drivers against the car ahead, with clean-window guards
      and a constant-rate estimate to a one-second interval (not live intervals or DRS status)
- [x] Race-control messages, track status and weather alongside the charts
- [x] Mark safety car and VSC periods on the race trace
- [x] Replay sprints as well as Grands Prix
- [x] Qualifying page: knockout classification, ideal laps, sector gaps and the session's evolution
- [x] Teams page: a season per team, its drivers, the teammate battle and the pit crew
- [x] Season page: standings, the points race, who led when, every result in one grid
- [x] Drivers page: a driver's season weekend by weekend, against the teammate, with highlights
- [x] Circuits page: one track across the saved years (winners, pole and fastest lap, neutralisations,
      pit stops and tyres)

## 5. `radio` (done)

- [x] Team radio clips from the F1 archive, placed on the lap they were sent
- [x] Radio view in the pit wall and a microphone in the timing tower
- [x] Transcribe clips locally with Whisper, shown under each clip and in the race feed
- [x] Translate transcripts into Chinese (offline with an F1 glossary, or Claude)

## 6. Data sources

- [x] OpenF1 fallback for races and onboard laps when F1's archive refuses requests
- [x] Use MultiViewer's per-circuit pit loss (normal, SC, VSC) for the rejoin projection
- [x] Final lap follows the official classification (penalties, disqualifications, missing last laps);
      near-ties mid-race follow the running position
- [x] OpenF1 quirks handled: stops placed on their in-lap where the pit lane crosses the timing line,
      drive-throughs folded into the stint, extra laps capped at the classified count
- [x] Every race from 2021 to 2026 checked against the official winner, top ten and laps down
      (`gridpulse check`, sprints included)
- [x] Warn when a race's source is missing laps (2025 Miami); radio and stationary times from OpenF1
      when F1's archive won't serve them

## 7. `pitwall` live mode

- [x] Live polling foundation: uncached OpenF1 bearer-token polling (`OPENF1_API_KEY`),
      shared 10-second server TTL cache, unfinished-race `build_live_race` pipeline, and
      `Live sim` causal replay mode with MultiViewer-style race-control ticker
- [x] Raw-live contract: completed laps only, normalized radio lap assignments, no inferred
      chequered flag, unknown-distance strategy guards and unknown Race Control handling
- [ ] Real-time live event integration during an active 2027 Grand Prix weekend (requires an
      F1 TV subscription login for FastF1's `SignalRClient` or a paid OpenF1 real-time API plan)
- [x] Broadcast delay control with a shared timestamped buffer and one display cursor for timing,
      race control, radio, tyres and derived models; show a warm-up state when history is insufficient
- [x] Separate ingestion from Streamlit sessions: independent CLI collector, versioned JSON/Parquet
      snapshots in SQLite WAL, one writer per session/store, bounded history and read-only web access
- [ ] Incremental dynamic endpoint fetching, upstream-request/memory/load benchmarks and cross-host storage
- [x] Public deployment on Streamlit Community Cloud (https://gridpulse-racing.streamlit.app/)

## 8. Multi-series: DTM (first release)

- [x] Independent adapter for DTM's public classifications and official standings, 2023–2026
- [x] Driver, team and manufacturer standings; interactive points progress and CSV export
- [x] Clickable calendar with practice, grouped qualifying and both weekend races
- [x] Driver comparisons, shareable selections and saved snapshots for offline use
- [ ] Lap-by-lap DTM replay, once a reliable public timing source is available
- [ ] GT World Challenge and other ADAC series adapters

## 9. First visit, return visits and readable analysis

- [x] Skippable three-step newcomer guide using the replay's current-lap tyre model
- [x] Interactive same-compound stop comparison, tyre-use timelines and plain-language feedback
- [x] Plain-language race situation and strategy summary before the full workbench
- [x] Advanced rival scenarios and optional chart overlays behind native disclosures
- [x] Full driver names in replay charts, feed, radar, timing sectors and Onboard presentation;
      raw driver IDs retained for model calculations and links
- [x] Browser-local weekend pins, replay/DTM resume, followed DTM entries and radar preferences;
      validated allowlist, spoiler-safe restore and a forget/disable control
- [x] Phone layout: selected analysis before timing tower, touch-readable timing help,
      primary standings keep names and points together
- [x] DTM weekend points impact, points-only rank movement and before/after lead comparison;
      missing allocations suppress incomplete cumulative claims
- [ ] Broader real-device and screen-reader usability sessions (current checks use responsive browser widths)

## 10. Optimisation sequence

1. **Closing trends (implemented):** open Gaps → Closing trends. Only current and earlier laps
   contribute. Four consecutive valid green-flag laps are required for a three-transition mean;
   pit entry/exit, passes between the pair, missing timing and inaccurate laps suppress the result.
   A positive rate means gaining. The one-second horizon assumes constant pace and is neither
   DRS eligibility nor an overtake prediction; estimates beyond the remaining distance are labelled.
2. **Broadcast sync (implemented, active-weekend validation pending):** 0–60 s display delay
   with bounded, process-shared snapshots stamped at receipt. Every race panel uses one delayed
   snapshot; buffering/failed polls/session changes never fall back to fresh timing. Tests cover
   delay changes, message/radio consistency, concurrent readers and producer/reader isolation.
3. **Shared ingestion (implemented on one host):** CLI worker publishes immutable versioned SQLite
   snapshots; the web process reads without timing API requests. Collection duration and payload size
   are measured. Incremental fetching and load/cross-host validation remain open.
4. **Model depth:** separate track evolution from tyre age using same-lap observations across
   cars, with identifiability checks and out-of-sample validation. Add live intervals/location
   only after access and timestamp quality are verified.

Onboard already supports chosen laps and same-driver comparisons. Improve those paths rather
than duplicating the picker. Live polling exists locally, but active-weekend validation remains open.

## 11. 2026 energy context

- [x] Onboard driving-phase time comparison and data coverage from observed controls
- [x] Peak-to-end full-throttle speed-loss windows, explicitly not a diagnosis of ERS clipping
- [x] Source-linked season context; no fabricated SoC, MGU-K power or recovered MJ
- [ ] Add measured battery/ERS fields only when a documented, accessible source supplies them
- [ ] Version regulatory parameters by event/session before adding a numerical energy scenario model

The current OpenF1/FastF1 adapter exposes speed, throttle and brake, not the powertrain's internal
energy flows. A lifted pedal does not prove charging, and speed loss does not prove an empty battery.
The FIA's 20 April 2026 announcement describes in-season energy-management refinements, so the
first release avoids treating an early published limit as valid for every 2026 session.

## 12. Reliability review

See [the 2026-12-09 review](docs/review-2026-12-09.md) for reproduced failures, fixes and remaining gaps.
Local hot reload now detects uncommitted Python edits and migrates old race-cache instances.
The next reliability priorities are independent collection, telemetry alignment quality and model
identifiability; adding more dashboard panels does not resolve those gaps.

### Follow-up implementation

- [x] Time-bounded car/location matching, timestamp deduplication, and raw control-trace fallback
      when gaps/positions prevent spatial comparison; missing brake samples remain unknown
- [x] Conditional wear-design information versus its prior; sample counts alone no longer give the
      radar a data-supported edge label. This is a sensitivity diagnostic, not calibrated certainty
- [x] Independent collection and atomic cross-process reads, with worker-held history for display delay
- [ ] Validate quality thresholds and the collector on an active weekend; separate track evolution
      physically and calibrate the statistical intervals out of sample
