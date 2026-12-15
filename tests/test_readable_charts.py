"""Readable chart labels must preserve callback IDs and original timing data."""

import plotly.graph_objects as go

from gridpulse.pitwall import charts, explain


def test_display_expansion_preserves_raw_ids_and_escapes_names():
    names = {'LEC': 'Charles Leclerc', 'PIA': 'Oscar <Piastri>'}
    fig = go.Figure(go.Scatter(x=[1, 2], y=['LEC → PIA', 'LEC → PIA'], name='LEC',
                               customdata=[['LEC'], ['LEC']], hovertemplate='LEC versus PIA'))
    charts.readable(fig, names)
    assert fig.data[0].customdata[0][0] == 'LEC'
    assert fig.data[0].y[0] == 'LEC → PIA' and fig.data[0].name == 'Charles Leclerc'
    assert fig.layout.yaxis.ticktext[0] == 'Charles Leclerc → Oscar &lt;Piastri&gt;'
    assert 'Oscar &lt;Piastri&gt;' in fig.data[0].hovertemplate
    assert explain.expand_codes('LEC passed PIA. SELECT is unchanged.', names) == 'Charles Leclerc passed Oscar <Piastri>. SELECT is unchanged.'


def test_category_hover_gets_a_readable_label_without_shifting_callback_fields():
    fig = go.Figure(go.Bar(x=[12], y=['LEC'], customdata=[['original-id', 4]], hovertemplate='%{y} · %{customdata[1]}'))
    charts.readable(fig, {'LEC': 'Charles Leclerc'})
    assert tuple(fig.data[0].customdata[0]) == ('original-id', 4, 'Charles Leclerc')
    assert fig.data[0].hovertemplate == '%{customdata[2]} · %{customdata[1]}'


def test_driver_lines_preserve_draw_order_and_sort_each_trace():
    import pandas as pd

    laps = pd.DataFrame({"Driver": ["A", "B", "C", "A", "D"], "LapNumber": [2, 1, 1, 1, 1],
                         "Gap": [4, 2, 1, 3, 0]})
    fig = charts._driver_lines(laps, "Gap", ["C", "A", "X"], {"C": "red", "A": "red"}, "gap")
    assert [trace.name for trace in fig.data] == ["B", "D", "C", "A"]
    assert [trace.showlegend for trace in fig.data] == [False, False, True, True]
    assert list(fig.data[-1].x) == [1, 2]
    assert list(fig.data[-1].y) == [3, 4]
    assert fig.data[-1].line.dash == "dash"
    assert [(a.text, a.x) for a in fig.layout.annotations] == [("C", 1), ("A", 2)]


def test_static_circuit_survives_reruns_and_changes_with_geometry():
    from streamlit.testing.v1 import AppTest

    def show_map():
        import streamlit as st

        from gridpulse.pitwall.app import render_circuit

        render_circuit({"x": [0, 1, 1], "y": [0, 0, 1], "rotation": st.session_state.get("angle", 0)})

    at = AppTest.from_function(show_map).run()
    first = at.get("plotly_chart")[0].proto.spec
    assert at.run().get("plotly_chart")[0].proto.spec == first
    at.session_state["angle"] = 90
    assert at.run().get("plotly_chart")[0].proto.spec != first
    assert not at.exception
