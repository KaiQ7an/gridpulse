import numpy as np
import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from gridpulse.onboard.energy import driving_phases, speed_loss_windows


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
