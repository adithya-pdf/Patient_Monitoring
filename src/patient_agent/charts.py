"""Replay charts use the original sample times, including irregular gaps."""
from html import escape
import math

import plotly.graph_objects as go
import streamlit as st

from monitor import GAP, RULES, clock, label

def metrics(visible, signals, cutoff):
    for offset in range(0, len(signals), 4):
        row = signals[offset:offset + 4]
        for col, signal in zip(st.columns(4), row):
            samples = visible[visible.signal == signal]
            rule = RULES[signal]
            amount, state, detail = "—", "stale", "Awaiting first reading"
            if not samples.empty:
                last = samples.iloc[-1]
                amount = f"{last.value:g}"
                state = last.state if cutoff - last.time <= GAP else "stale"
                detail = f"{rule.low:g}–{rule.high:g} {rule.unit} &nbsp; · &nbsp; {clock(last.time)}"
            badge = {"within": "In range", "stale": "No recent data"}.get(state, state.title())
            col.html(f"""
                <div class="reading">
                  <div class="measure">{escape(label(signal))}
                    <span class="pill {state}">{badge}</span></div>
                  <div class="value">{amount} <span class="unit">{rule.unit}</span></div>
                  <div class="muted">{detail}</div>
                </div>""")


def plot(data, signal, end, selected=None, focus=None):
    rule = RULES[signal]
    start = max(0, end - 600)
    if focus is not None:
        start, end = max(0, focus - 300), min(end, focus + 90)
    rows = data[(data.signal == signal) & data.time.between(start, end)]
    if rows.empty:
        st.info("No samples in this window.")
        return
    fig = go.Figure()
    fig.add_hrect(y0=rule.low, y1=rule.high, fillcolor="#edf8f5", line_width=0, layer="below")
    for bound in [rule.low, rule.high]:
        fig.add_hline(y=bound, line_dash="dot", line_color="#74b4af", line_width=1)
    xs, ys = [], []
    last = None
    for row in rows.itertuples():
        if last is not None and row.time - last > GAP:
            xs.append(None)
            ys.append(None)
        xs.append(row.time)
        ys.append(row.value)
        last = row.time
    hover = "%{text}   <b>%{y}</b> " + rule.unit + "<extra></extra>"
    fig.add_trace(go.Scatter(x=xs, y=ys, mode="lines" if len(rows) > 1 else "markers",
                             text=[clock(x) if x is not None else "" for x in xs],
                             line=dict(width=2.3, color="#097f79"), hovertemplate=hover))
    flags = rows[rows.state != "within"]
    fig.add_trace(go.Scatter(x=flags.time.tolist(), y=flags.value.tolist(), mode="markers",
                             text=[clock(t) for t in flags.time], hovertemplate=hover,
                             marker=dict(color="#dc781e", size=6)))
    marker = focus if focus is not None else selected
    if marker is not None and start <= marker <= end:
        fig.add_vline(x=marker, line_dash="dash", line_color="#415d78", line_width=1.5)
    step = max(1, math.ceil((end - start) / 6))
    ticks = list(range(math.floor(start), math.ceil(end) + 1, step))
    fig.update_layout(height=260, margin=dict(l=34, r=34, t=15, b=32), showlegend=False,
                      plot_bgcolor="white", paper_bgcolor="white",
                      font=dict(color="#607288", size=12), hovermode="closest",
                      xaxis=dict(tickvals=ticks, ticktext=[clock(t) for t in ticks],
                                 range=[start, max(start + 1, end)], showgrid=False, automargin=True),
                      yaxis=dict(gridcolor="#eaf0f3", zeroline=False, automargin=True))
    st.plotly_chart(fig, theme=None, config={"displayModeBar": False}, width="stretch")
