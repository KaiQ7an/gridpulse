import numpy as np
import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from gridpulse.onboard.charts import raw_telemetry_figure, telemetry_figure
from gridpulse.onboard.compare import align
from gridpulse.onboard.data import DriverLap, OnboardData
from gridpulse.onboard.energy import driving_phases, energy_zones, speed_loss_windows


def trace(speed=(300, 298, 295, 290), throttle=100, brake=False):
    return pd.DataFrame({"Time": pd.to_timedelta(np.arange(len(speed)) * 0.5, unit="s"),
                         "Distance": np.arange(len(speed)) * 40.0, "Speed": speed,
                         "Throttle": throttle, "Brake": brake})


@pytest.mark.parametrize("throttle,brake,phase", [
    (100, False, "Full throttle"), (0, False, "Lifted, no brake"),
    (0, True, "Braking"), (30, False, "Partial / transition"),
])
def test_measured_phases_partition_observed_time(throttle, brake, phase):
    result = driving_phases(trace(throttle=throttle, brake=brake))
    assert set(result.Phase) == {phase}
    assert result.Seconds.sum() == 1.5


def test_full_throttle_loss_can_follow_acceleration():
    phases = driving_phases(trace((200, 250, 300, 298, 295, 290)))
    row = speed_loss_windows(phases).iloc[0]
    assert row.StartM == 80 and row.SpeedLossKmh == 10 and row.Seconds == 1.5
    assert "Charge" not in row.index and "Energy" not in row.index


def test_short_or_small_speed_loss_is_not_reported():
    assert speed_loss_windows(driving_phases(trace((300, 290)))).empty
    assert speed_loss_windows(driving_phases(trace((300, 299, 298, 297)))).empty
    assert speed_loss_windows(driving_phases(trace((200, 250, 300, 320)))).empty


@pytest.mark.parametrize("column,value", [("Throttle", np.nan), ("Throttle", 101),
                                         ("Brake", None), ("Brake", "false"), ("Speed", np.inf)])
def test_bad_controls_never_become_coasting_or_full_throttle(column, value):
    telemetry = trace()
    telemetry[column] = telemetry[column].astype(object)
    telemetry.loc[1, column] = value
    phases = driving_phases(telemetry)
    assert phases.Seconds.sum() == 0.5
    assert speed_loss_windows(phases).empty


def test_gaps_time_resets_and_distance_resets_are_not_bridged():
    for column, value in (("Time", pd.Timedelta(seconds=5)), ("Distance", -1)):
        telemetry = trace()
        telemetry.loc[1, column] = value
        assert speed_loss_windows(driving_phases(telemetry)).empty
    assert driving_phases(trace().drop(columns="Brake")).empty


def test_empty_telemetry_and_low_speed_lift_are_not_mislabeled():
    assert driving_phases(pd.DataFrame()).empty
    phases = driving_phases(trace((60, 55, 50), throttle=0))
    assert set(phases.Phase) == {"Partial / transition"}


@pytest.mark.parametrize("column", ["Distance", "Speed", "Throttle"])
def test_nullable_numeric_samples_are_excluded(column):
    telemetry = trace()
    telemetry[column] = telemetry[column].astype("Float64")
    telemetry.loc[1, column] = pd.NA
    assert driving_phases(telemetry).Seconds.sum() == 0.5


def test_energy_panel_renders_measurements_and_explicit_unknowns():
    def panel(telemetry):
        from types import SimpleNamespace

        import pandas as pd

        from gridpulse.pitwall import energy_view

        lap = SimpleNamespace(telemetry=telemetry, lap_time=pd.Timedelta(seconds=2))
        energy_view.render(SimpleNamespace(ref=lap, other=lap), ("AAA L4", "AAA L8"))

    at = AppTest.from_function(panel, args=(trace(),)).run()
    assert not at.exception
    assert len(at.get("plotly_chart")) == 1
    assert len(at.dataframe) == 2
    markup = "".join(h.proto.body for h in at.get("html"))
    assert "not a battery estimate" in markup and "does not confirm ERS clipping" in markup
    assert at.dataframe[0].value["Coverage (%)"].tolist() == [75.0, 75.0]


def test_energy_zones_merge_coasting_and_map_distances():
    telemetry = pd.DataFrame({
        "Time": pd.to_timedelta(np.arange(8) * 0.5, unit="s"),
        "Distance": np.arange(8) * 40.0,
        "Speed": [250, 300, 297, 293, 288, 250, 240, 230],
        "Throttle": [100, 100, 100, 100, 100, 0, 0, 0],
        "Brake": [False] * 8,
        "nGear": [7, 8, 8, 8, 8, 7, 7, 6],
        "X": np.arange(8) * 40.0,
        "Y": np.zeros(8),
    })
    zones = energy_zones(telemetry, distance_map=(telemetry["Distance"].to_numpy(), telemetry["Distance"].to_numpy() * 1.1))
    assert len(zones["speed_loss"]) == 1
    assert zones["speed_loss"].iloc[0]["StartM"] == pytest.approx(44.0)
    assert len(zones["coasting"]) == 1
    assert zones["coasting"].iloc[0]["StartM"] == pytest.approx(220.0)
    assert zones["coasting"].iloc[0]["EndM"] == pytest.approx(308.0)


def test_gear_traces_use_discrete_steps_and_energy_overlays_annotate_charts():
    tel = pd.DataFrame({
        "Time": pd.to_timedelta(np.arange(8) * 0.5, unit="s"),
        "Distance": np.arange(8) * 40.0,
        "Speed": [250, 300, 297, 293, 288, 250, 240, 230],
        "Throttle": [100, 100, 100, 100, 100, 0, 0, 0],
        "Brake": [False] * 8,
        "nGear": [7, 8, 8, 8, 8, 7, 7, 6],
        "X": np.arange(8) * 40.0,
        "Y": np.zeros(8),
    })
    tel["Brake"] = pd.Series([False] * 8, dtype="boolean")
    lap = DriverLap("VER", "Red Bull", pd.Timedelta(seconds=3.5),
                    (pd.Timedelta(seconds=1), pd.Timedelta(seconds=1), pd.Timedelta(seconds=1.5)),
                    "SOFT", 1, 1, tel, "#3671C6")
    other = DriverLap("NOR", "McLaren", pd.Timedelta(seconds=3.6),
                      (pd.Timedelta(seconds=1.1), pd.Timedelta(seconds=1), pd.Timedelta(seconds=1.5)),
                      "SOFT", 1, 2, tel, "#FF8000")
    data = OnboardData("2026 Test", "Qualifying", lap, other,
                       pd.DataFrame(columns=["Number", "Letter", "Distance", "X", "Y", "Angle"]), 0.0)
    aligned = align(tel, tel, step=10.0)
    main_fig = telemetry_figure(data, aligned, energy_overlays=True)
    raw_fig = raw_telemetry_figure(data, energy_overlays=True)
    for fig in (main_fig, raw_fig):
        gear_lines = [trace.line for trace in fig.data if trace.hovertemplate and "gear " in trace.hovertemplate]
        assert gear_lines and {line.shape for line in gear_lines} == {"spline"}
        assert {line.smoothing for line in gear_lines} == {1.3}
        brake_traces = [trace for trace in fig.data if trace.hovertemplate and trace.yaxis in ("y3", "y4")
                        and "%" in trace.hovertemplate]
        assert not any(trace.type == "bar" for trace in fig.data)
        assert len(brake_traces) >= 2
        y_titles = [getattr(getattr(fig.layout[k], "title", None), "text", "") or ""
                    for k in fig.layout if str(k).startswith("yaxis")]
        assert any("Brake" in t and "%" in t for t in y_titles)
        names = {trace.name for trace in fig.data}
        assert {"Speed loss (full throttle)", "Lifted, no brake"} <= names
        assert len(fig.layout.shapes) >= 2

    tel_na = tel.copy()
    tel_na["Brake"] = pd.Series([False, True, pd.NA, True, False, False, False, False], dtype="boolean")
    raw_na = raw_telemetry_figure(OnboardData("2026 Test", "Qualifying",
                                              DriverLap("VER", "Red Bull", pd.Timedelta(seconds=3.5),
                                                        lap.sectors, "SOFT", 1, 1, tel_na, "#3671C6"),
                                              other, data.corners, 0.0))
    assert any(trace.type == "scatter" for trace in raw_na.data)
