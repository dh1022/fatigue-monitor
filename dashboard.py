"""Daily dashboard.  Run:  streamlit run dashboard.py

Everything is recomputed from the raw logs with your current baseline, so it works
for any recorded day (even ones where monitor.py wasn't running).
"""
import math

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

import config
from fatigue import fatigue_score, load_baseline, threshold, weights
from features import feature_series, load_day

SERIES = "#2a78d6"      # single-series colour (blue)
ALERT = "#d03b3b"       # status: critical - always paired with a label
BREAK = "#0ca30c"       # status: good
GRID = "rgba(128,128,128,0.18)"

st.set_page_config(page_title="Fatigue monitor", layout="wide")


@st.cache_data(show_spinner="Computing features...")
def compute(day: str, _stamp: tuple):
    d = load_day(day)
    fs = feature_series(d["ecg"], d["face"])
    if fs.empty:
        return d, fs
    try:
        b, w = load_baseline(), weights()
        fs["score"] = [fatigue_score(r, b, w)[0] for r in fs.to_dict("records")]
    except SystemExit:
        fs["score"] = np.nan
    fs["rmssd_ms"] = np.exp(fs["ln_rmssd"])
    return d, fs


def local(ts):
    return pd.to_datetime(ts, unit="s", utc=True).dt.tz_convert(config.LOCAL_TZ)


days = sorted((p.name for p in config.DATA_DIR.iterdir() if p.is_dir()), reverse=True) if config.DATA_DIR.exists() else []
if not days:
    st.info("No recordings yet. Start with `python run.py`.")
    st.stop()

top = st.columns([2, 5])
day = top[0].selectbox("Day", days)
stamp = tuple((p.name, p.stat().st_mtime) for p in (config.DATA_DIR / day).glob("*.csv"))
if top[1].button("Refresh"):
    st.cache_data.clear()
data, fs = compute(day, stamp)
if fs.empty:
    st.warning("Not enough data for this day yet (need at least a few minutes).")
    st.stop()

fs["time"] = local(fs.t)
thr = threshold()
checkins, events = data["checkins"], data["events"]
alerts = events[events.event == "alert"] if not events.empty else pd.DataFrame()
breaks = events[events.event == "popup_break"] if not events.empty else pd.DataFrame()

# ---------- headline numbers ----------
span_h = (fs.t.max() - fs.t.min()) / 3600
fatigued_min = (fs.score > thr).sum() * config.STEP_S / 60
k = st.columns(5)
k[0].metric("Recorded", f"{span_h:.1f} h")
k[1].metric("Time above threshold", f"{fatigued_min:.0f} min")
k[2].metric("Break alerts", len(alerts))
k[3].metric("Breaks taken", f"{len(breaks)} / {len(alerts)}" if len(alerts) else "–")
if not checkins.empty and fs.score.notna().any():
    pts = [fs.score[(fs.t <= c - 5)].iloc[-1] if (fs.t <= c - 5).any() else np.nan for c in checkins.t]
    ok = pd.DataFrame({"s": pts, "kss": checkins.kss}).dropna()
    rho = ok.s.corr(ok.kss, method="spearman") if len(ok) >= 4 else math.nan
    k[4].metric("Score vs KSS (Spearman)", "–" if math.isnan(rho) else f"{rho:+.2f}", help=f"{len(ok)} check-ins")
else:
    k[4].metric("Score vs KSS (Spearman)", "–", help="Do some check-ins: python checkin.py")

# ---------- small multiples, one measure per panel, shared time axis ----------
panels = [
    ("score", "Fatigue score (z, vs baseline)", ".2f"),
    ("hr", "Heart rate (bpm)", ".0f"),
    ("rmssd_ms", "HRV - RMSSD (ms)", ".0f"),
    ("blink_rate", "Blink rate (per min)", ".1f"),
    ("perclos", "PERCLOS (fraction eyes closed)", ".2f"),
]
has_ci = not checkins.empty
has_mf = has_ci and "mental_fatigue" in checkins and checkins.mental_fatigue.notna().any()
ci_titles = ["Sleepiness check-ins (KSS 1-9)"] + (["Mental fatigue check-ins (0-10)"] if has_mf else []) \
    + ["Reaction time (PVT median, ms)"]
titles = [p[1] for p in panels] + (ci_titles if has_ci else [])
n = len(titles)
fig = make_subplots(rows=n, cols=1, shared_xaxes=True, vertical_spacing=0.035, subplot_titles=titles)

for i, (col, title, fmt) in enumerate(panels, 1):
    fig.add_trace(go.Scatter(x=fs.time, y=fs[col], mode="lines", line=dict(color=SERIES, width=2),
                             name=title, hovertemplate=f"%{{x|%H:%M}}  %{{y:{fmt}}}<extra></extra>"), row=i, col=1)

fig.add_hline(y=thr, line=dict(color="gray", width=1, dash="dash"), row=1, col=1,
              annotation_text=f"threshold {thr:.1f}", annotation_position="bottom right")
if not alerts.empty:
    at = local(alerts.t)
    y_top = float(np.nanmax(fs.score)) + 0.6
    fig.add_trace(go.Scatter(x=at, y=[y_top] * len(at), mode="markers+text", text=["break alert"] * len(at),
                             textposition="middle right", textfont=dict(size=10),
                             marker=dict(symbol="triangle-down", size=11, color=ALERT,
                                         line=dict(color="white", width=2)),
                             name="Break alert", customdata=alerts.score, hovertemplate="%{x|%H:%M} break alert, score %{customdata}<extra></extra>"),
                  row=1, col=1)
if not breaks.empty:
    for t in local(breaks.t):
        fig.add_vline(x=t, line=dict(color=BREAK, width=1, dash="dot"))

if has_ci:
    ct = local(checkins.t)
    fig.add_trace(go.Scatter(x=ct, y=checkins.kss, mode="markers+lines", line=dict(color=SERIES, width=1),
                             marker=dict(size=9, color=SERIES, line=dict(color="white", width=2)),
                             name="KSS", hovertemplate="%{x|%H:%M}  KSS %{y}<extra></extra>"),
                  row=len(panels) + 1, col=1)
    fig.update_yaxes(range=[0.5, 9.5], row=len(panels) + 1, col=1)
    if has_mf:
        fig.add_trace(go.Scatter(x=ct, y=checkins.mental_fatigue, mode="markers+lines", line=dict(color=SERIES, width=1),
                                 marker=dict(size=9, color=SERIES, line=dict(color="white", width=2)), name="Mental fatigue",
                                 hovertemplate="%{x|%H:%M}  mental fatigue %{y}/10<extra></extra>"), row=len(panels) + 2, col=1)
        fig.update_yaxes(range=[-0.5, 10.5], row=len(panels) + 2, col=1)
    fig.add_trace(go.Scatter(x=ct, y=checkins.pvt_median_ms, mode="markers+lines", line=dict(color=SERIES, width=1),
                             marker=dict(size=9, color=SERIES, line=dict(color="white", width=2)),
                             name="PVT", customdata=checkins.pvt_lapses,
                             hovertemplate="%{x|%H:%M}  %{y:.0f} ms, %{customdata} lapses<extra></extra>"),
                  row=n, col=1)

fig.update_layout(height=170 * n + 60, showlegend=False, hovermode="x", margin=dict(l=10, r=10, t=40, b=10),
                  plot_bgcolor="rgba(0,0,0,0)", paper_bgcolor="rgba(0,0,0,0)")
fig.update_xaxes(showgrid=False, showspikes=True, spikemode="across", spikethickness=1, spikecolor="gray",
                 tickformat="%H:%M")
fig.update_yaxes(gridcolor=GRID, zeroline=False)
fig.update_annotations(font_size=13, xanchor="left", x=0)
st.caption("▼ break alert  ·  green dotted line = you took the break  ·  dashed = threshold")
st.plotly_chart(fig, width="stretch")

# ---------- what drove the score ----------
with st.expander("Which signals drove the score?"):
    try:
        b = load_baseline()
        rows = []
        for name in config.FEATURES:
            if name in b["features"] and fs[name].notna().any():
                rows.append({"feature": name, "baseline": round(b["features"][name]["mean"], 3),
                             "today mean": round(fs[name].mean(), 3), "today max": round(fs[name].max(), 3),
                             "weight": round(weights()[name], 2)})
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    except SystemExit:
        st.info("No baseline yet - run `python baseline.py` after a rested 15-minute recording.")

with st.expander("Data table"):
    show = fs[["time", "score", "hr", "rmssd_ms", "blink_rate", "perclos", "yawn_rate", "head_pitch"]].copy()
    show["time"] = show.time.dt.strftime("%H:%M:%S")
    st.dataframe(show.round(3), hide_index=True, width="stretch")
    if has_ci:
        st.dataframe(checkins.assign(t=local(checkins.t).dt.strftime("%H:%M")), hide_index=True)
