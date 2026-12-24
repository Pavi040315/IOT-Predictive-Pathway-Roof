"""Shared weather features for the Predictive Pathway Roof.

Used by train_model.py (history) and by the decision engine (live prediction),
so the model always sees features built exactly the same way.
"""
import numpy as np
import pandas as pd
import requests

# Location: USM main campus, Penang
LAT, LON = 5.3567, 100.3018
TZ = "Asia/Kuala_Lumpur"

HOURLY = [
    "temperature_2m", "relative_humidity_2m", "dew_point_2m", "pressure_msl",
    "cloud_cover", "wind_speed_10m", "wind_direction_10m", "precipitation",
]
ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"

FEATURES = [
    "temp", "rh", "dew_spread", "pressure", "dp_1h", "dp_3h",
    "drh_1h", "drh_3h", "dtemp_3h", "cloud", "dcloud_3h", "wind",
    "wind_sin", "wind_cos", "hour_sin", "hour_cos", "month_sin", "month_cos",
    "rain_now", "rain_3h",
]


def _to_frame(js):
    df = pd.DataFrame(js["hourly"])
    df["time"] = pd.to_datetime(df["time"])
    return df.set_index("time")


def fetch_history(start, end):
    """Hourly history (ERA5 reanalysis) between two dates, 'YYYY-MM-DD'."""
    r = requests.get(ARCHIVE_URL, params={
        "latitude": LAT, "longitude": LON, "start_date": start, "end_date": end,
        "hourly": ",".join(HOURLY), "timezone": TZ,
    }, timeout=180)
    r.raise_for_status()
    return _to_frame(r.json())


def fetch_recent():
    """The last ~24 hours of conditions up to the current hour."""
    r = requests.get(FORECAST_URL, params={
        "latitude": LAT, "longitude": LON, "hourly": ",".join(HOURLY),
        "past_days": 1, "forecast_days": 1, "timezone": TZ,
    }, timeout=30)
    r.raise_for_status()
    df = _to_frame(r.json())
    now = pd.Timestamp.now(tz=TZ).tz_localize(None).floor("h")
    return df[df.index <= now]


def build_features(df):
    """Turn raw hourly weather into model features (one row per hour)."""
    d = df.sort_index().interpolate(limit=3)
    f = pd.DataFrame(index=d.index)
    f["temp"] = d["temperature_2m"]
    f["rh"] = d["relative_humidity_2m"]
    f["dew_spread"] = d["temperature_2m"] - d["dew_point_2m"]   # small = air close to saturation
    f["pressure"] = d["pressure_msl"]
    f["dp_1h"] = d["pressure_msl"].diff(1)                      # pressure trend
    f["dp_3h"] = d["pressure_msl"].diff(3)
    f["drh_1h"] = d["relative_humidity_2m"].diff(1)             # humidity trend
    f["drh_3h"] = d["relative_humidity_2m"].diff(3)
    f["dtemp_3h"] = d["temperature_2m"].diff(3)                 # sudden cooling before storms
    f["cloud"] = d["cloud_cover"]
    f["dcloud_3h"] = d["cloud_cover"].diff(3)
    f["wind"] = d["wind_speed_10m"]
    rad = np.deg2rad(d["wind_direction_10m"])
    f["wind_sin"], f["wind_cos"] = np.sin(rad), np.cos(rad)
    hour, month = d.index.hour, d.index.month
    f["hour_sin"], f["hour_cos"] = np.sin(2 * np.pi * hour / 24), np.cos(2 * np.pi * hour / 24)
    f["month_sin"], f["month_cos"] = np.sin(2 * np.pi * month / 12), np.cos(2 * np.pi * month / 12)
    f["rain_now"] = d["precipitation"]
    f["rain_3h"] = d["precipitation"].rolling(3).sum()
    return f[FEATURES]


def predict_now(model_path="rain_model.joblib", recent=None):
    """Chance of rain in the next few hours from live conditions.

    Returns a dict the decision engine and dashboard can use directly.
    `recent` lets you pass your own hourly frame (e.g. what-if sliders).
    """
    import joblib
    bundle = joblib.load(model_path)
    recent = fetch_recent() if recent is None else recent
    X = build_features(recent).dropna()
    row = X.iloc[[-1]]
    prob = float(bundle["model"].predict_proba(row[bundle["features"]])[0, 1])
    return {
        "time": row.index[-1].isoformat(),
        "prob": round(prob, 3),
        "rain_expected": prob >= bundle["threshold"],
        "threshold": bundle["threshold"],
        "inputs": {k: round(float(v), 2) for k, v in row.iloc[0].items()},
    }
