import numpy as np
import pandas as pd
import pytest

from gridpulse.pitwall.closing import closing_trends


def fixture(gaps=(4.0, 3.5, 3.0, 2.5)):
    rows = []
    for lap, gap in enumerate(gaps, 1):
        for driver, offset in (("AAA", 0), ("BBB", gap)):
            rows.append({"Driver": driver, "LapNumber": float(lap),
                         "Time": pd.Timedelta(seconds=90 * lap + offset),
                         "LapTime": pd.Timedelta(seconds=90),
                         "TrackStatus": "1", "PitInTime": pd.NaT, "PitOutTime": pd.NaT,
                         "IsAccurate": True, "Deleted": False})
    tower = pd.DataFrame({"Driver": ["AAA", "BBB"], "Pos": [1, 2],
                          "Out": [False, False], "LapsDown": [0, 0]})
    laps = pd.DataFrame(rows)
    for column in ("PitInTime", "PitOutTime"):
        laps[column] = pd.Series(pd.NaT, index=laps.index, dtype="timedelta64[ns]")
    laps["IsAccurate"] = laps["IsAccurate"].astype("boolean")
    return laps, tower


def test_closing_rate_and_horizon_use_current_adjacent_pair():
    laps, tower = fixture()
    row = closing_trends(laps, tower, 4, ["BBB"]).iloc[0]
    assert row["Ahead"] == "AAA"
    assert row["Gap"] == 2.5
    assert row["ClosingPerLap"] == 0.5
    assert row["LapsToOneSecond"] == 3


def test_replay_cursor_blocks_future_data_and_future_quality_flags():
    laps, tower = fixture()
    expected = closing_trends(laps, tower, 4, ["BBB"])
    future = laps[laps.LapNumber == 4].copy()
    future["LapNumber"] = 5
    future["TrackStatus"] = "4"
    future["Time"] += pd.Timedelta(seconds=90)
    pd.testing.assert_frame_equal(
        closing_trends(pd.concat([laps, future]), tower, 4, ["BBB"]), expected,
    )
    assert closing_trends(laps, tower, 3, ["BBB"]).empty


@pytest.mark.parametrize("column,value", [
    ("TrackStatus", "2"), ("TrackStatus", "4"), ("TrackStatus", "6"),
    ("TrackStatus", "12"), ("TrackStatus", None),
    ("PitInTime", pd.Timedelta(seconds=200)),
    ("PitOutTime", pd.Timedelta(seconds=200)),
    ("Time", pd.NaT), ("LapTime", pd.NaT),
    ("IsAccurate", False), ("IsAccurate", None), ("Deleted", True),
])
def test_unsafe_sample_suppresses_extrapolation(column, value):
    laps, tower = fixture()
    laps.loc[(laps.Driver == "BBB") & (laps.LapNumber == 2), column] = value
    assert closing_trends(laps, tower, 4, ["BBB"]).empty


def test_missing_and_duplicate_laps_are_not_interpolated():
    laps, tower = fixture()
    assert closing_trends(laps.drop(index=3), tower, 4, ["BBB"]).empty
    duplicate = pd.concat([laps, laps.iloc[[3]]])
    assert closing_trends(duplicate, tower, 4, ["BBB"]).empty


@pytest.mark.parametrize("gaps", [(4, -1, 3, 2), (0, 1, 2, 3)])
def test_order_changes_do_not_produce_a_catch_prediction(gaps):
    laps, tower = fixture(gaps)
    assert closing_trends(laps, tower, 4, ["BBB"]).empty


@pytest.mark.parametrize("gaps,closing,horizon", [
    ((2, 3, 4, 5), -1.0, None),
    ((2, 2, 2, 2), 0.0, None),
    ((1, 0.9, 0.8, 0.7), 0.1, 0),
])
def test_diverging_flat_and_already_within_one_second(gaps, closing, horizon):
    laps, tower = fixture(gaps)
    row = closing_trends(laps, tower, 4, ["BBB"]).iloc[0]
    assert row.ClosingPerLap == pytest.approx(closing)
    if horizon is None:
        assert pd.isna(row.LapsToOneSecond)
    else:
        assert row.LapsToOneSecond == horizon


@pytest.mark.parametrize("column,value", [("Out", True), ("LapsDown", 1)])
def test_lapped_or_retired_cars_are_excluded(column, value):
    laps, tower = fixture()
    tower.loc[0, column] = value
    assert closing_trends(laps, tower, 4, ["BBB"]).empty


def test_focus_and_timing_schema_are_required():
    laps, tower = fixture()
    assert closing_trends(laps, tower, 4, ["AAA"]).empty
    assert closing_trends(laps.drop(columns="PitInTime"), tower, 4, ["BBB"]).empty
    with pytest.raises(ValueError, match="at least one"):
        closing_trends(laps, tower, 4, ["BBB"], window=0)


def test_unsorted_input_and_float_lap_numbers_are_supported_without_mutation():
    laps, tower = fixture()
    original = laps.copy(deep=True)
    result = closing_trends(laps.iloc[::-1], tower.iloc[::-1], 4, ["BBB"])
    assert len(result) == 1
    pd.testing.assert_frame_equal(laps, original)


def test_nonmonotonic_timestamps_are_rejected():
    laps, tower = fixture()
    laps.loc[laps.LapNumber == 2, "Time"] = pd.Timedelta(seconds=1)
    assert closing_trends(laps, tower, 4, ["BBB"]).empty


def test_nonfinite_gap_is_rejected():
    laps, tower = fixture()
    laps.loc[(laps.Driver == "BBB") & (laps.LapNumber == 2), "Time"] = pd.NaT
    assert closing_trends(laps, tower, 4, ["BBB"]).empty


def test_schema_is_stable_for_empty_results():
    laps, tower = fixture()
    result = closing_trends(laps, tower.iloc[:0], 4, ["BBB"])
    assert list(result) == ["Driver", "Ahead", "Gap", "ClosingPerLap", "LapsToOneSecond"]
    assert np.isfinite(closing_trends(laps, tower, 4, ["BBB"]).Gap).all()
