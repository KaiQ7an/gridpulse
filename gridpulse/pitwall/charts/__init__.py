"""Interactive plotly charts for the pit wall dashboard.

Focus drivers are drawn in their team colour (the second driver of a team
dashed); everyone else stays a thin grey line for context.

The charts are grouped by page area in submodules; everything is re-exported here,
so `charts.gap_chart(...)` keeps working.
"""

from gridpulse.pitwall.charts.base import (  # noqa: F401
    CONTEXT_GREY,
    HEIGHT,
    PERIOD_STYLE,
    _bar_layout,
    _driver_lines,
    _fmt_pts,
    _layout,
    _line_styles,
    _minute_ticks,
    _minutes,
    _pos_label,
    _round_ticks,
    _spread_end_labels,
    _teammate_color,
    readable,
    shade_periods,
)
from gridpulse.pitwall.charts.circuits import (  # noqa: F401
    STOP_BANDS,
    circuit_laps_chart,
    circuit_stops_chart,
    season_degradation_chart,
)
from gridpulse.pitwall.charts.pits import (  # noqa: F401
    pit_window_chart,
    pit_window_strip_chart,
    quickest_stops,
    team_stop_times,
    tyre_prior_chart,
    undercut_radar_chart,
)
from gridpulse.pitwall.charts.quali import (  # noqa: F401
    quali_evolution_chart,
    quali_execution_chart,
    quali_progression_chart,
    saturday_sunday_quadrant_chart,
    sector_gaps_chart,
)
from gridpulse.pitwall.charts.race import (  # noqa: F401
    circuit_map,
    degradation_chart,
    gap_chart,
    pace_chart,
    position_chart,
    strategy_chart,
    track_evolution_chart,
    tyre_age_pace_chart,
)
from gridpulse.pitwall.charts.season import (  # noqa: F401
    _team_bars,
    constructors_chart,
    driver_points_by_round_chart,
    driver_results_chart,
    pit_crews_chart,
    points_progress_chart,
    team_points_by_round_chart,
    team_results_chart,
)
from gridpulse.pitwall.charts.weather import (  # noqa: F401
    _rain_lap_spans,
    weather_temp_rain_chart,
    weather_wind_humidity_chart,
)
