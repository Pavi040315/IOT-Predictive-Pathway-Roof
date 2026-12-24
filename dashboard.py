
import pandas as pd
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
import streamlit as st
from pymongo import MongoClient

MY_TZ = ZoneInfo("Asia/Kuala_Lumpur")

st.set_page_config(page_title = "Predictive Pathway Roof", layout = "wide")

st.title("Predictive Pathway Roof")
st.subheader("An automated walkway roof that predicts and closes before rain!!!")



@st.cache_resource
def get_db():
  client = MongoClient("mongodb://localhost:27017/")
  return client["roof"]


db = get_db()


WINDOWS = {
    "15 minutes": timedelta(minutes=15),
    "1 hour": timedelta(hours=1),
    "6 hours": timedelta(hours=6),
    "24 hours": timedelta(hours=24),
}




st.sidebar.header("View")
st.sidebar.radio("Show the last", list(WINDOWS), index=1, key="window")



@st.fragment(run_every = "5s")
def live_status():
  since = datetime.now(timezone.utc) - WINDOWS[st.session_state.window]
  latest = db.telemetry.find_one(sort=[("ts", -1)])

  if latest is None:
    st.warning("No sensor data yet. Check whether the decision engine running!!!")
    return

  saved_at = latest["ts"].replace(tzinfo=timezone.utc)
  age = (datetime.now(timezone.utc) - saved_at).total_seconds()
  online = age < 15



  
  if latest["rain"] == 1:
    rain_status = "Wet"
  else:
    rain_status = "Dry"

  if latest["prepare"] == 1:
    prepare_status = "On"
  else:
    prepare_status = "Off"

  if online == True:
    esp32 = "Online"
  else:
    esp32 = "Offline" 

  col1, col2, col3, col4 = st.columns(4)
  col1.metric("Roof", latest["roof"])
  col2.metric("Rain sensor", rain_status)
  col3.metric("Warning (prepare)", prepare_status)
  col4.metric("ESP32", esp32)

  st.caption(
    f"Last reading: {saved_at.astimezone(MY_TZ):%I:%M:%S %p} ({age:.0f} s ago) · "
    f"page updated {datetime.now(MY_TZ):%I:%M:%S %p}"
  )

  st.divider()




  predict = db.predictions.find_one(sort=[("ts", -1)])
  if predict is None:
    st.info("No prediction yet, the decision engine makes one every min in demo mode.")
  else:
    om = predict.get("openmeteo_prob")
    c1, c2, c3 = st.columns(3)
    c1.metric("Trained Model: rain in next 2h", f"{predict['prob']:.0%}")
    c2.metric("Open-Meteo Model (comparison purpose)", "=" if om is None else f"{om:.0%}")
    c3.metric("Rain expected?", "Yes" if predict["rain_expected"] else "No")
    predict_time = predict["ts"].replace(tzinfo=timezone.utc).astimezone(MY_TZ)
    st.caption(f"Alert threshold {predict['threshold']:.0%}. predicted at {predict_time:%I:%M %p}")

    last = db.decisions.find_one(sort=[("ts", -1)])
    if last is not None:
      t = last["ts"].replace(tzinfo=timezone.utc).astimezone(MY_TZ)
      st.info(f"Last decision at {t:%I:%M:%S %p}: **{last['action']}**, {last['reason']}")
      if last.get("override", "auto") != "auto":
        st.warning(f"Forecast is forced to **{last['override']}** for testing. Set it back to auto when done.")





    st.subheader("Chance of rain in the next 2 hours")
    pdocs = list(db.predictions.find({"ts": {"$gte": since}}).sort("ts", 1))    
    if not pdocs:
      st.caption("No predictions in this time window.")
    else:
      p = pd.DataFrame(pdocs)

      chart = pd.DataFrame({
          "Open-Meteo": pd.to_numeric(p["openmeteo_prob"], errors="coerce") * 100,
          "Our model": p["prob"] * 100,
          "Threshold": p["threshold"] * 100,
      })
      chart.index = pd.to_datetime(p["ts"], utc=True).dt.tz_convert("Asia/Kuala_Lumpur")
      chart.index.name = "Timestamp"
      chart = chart.round(1)
      st.line_chart(chart, y_label="Chance of rain (%)", color=["#f47230", "#257de0", "#999999"])
      st.caption("Above the grey threshold line, the roof prepares or closes.")



    


      st.divider()
      st.subheader("How many times the roof closed (last 7 days)")

      week_ago = datetime.now(timezone.utc) - timedelta(days=7)
      closes = list(db.decisions.find({"action": "CLOSE", "ts": {"$gte": week_ago}}, {"_id": 0, "ts": 1}))

      today = datetime.now(MY_TZ).date()
      last_7_days = [today - timedelta(days=i) for i in range(6, -1, -1)]
      counts = {day: 0 for day in last_7_days}          # start every day at 0

      for close in closes:
         day = close["ts"].replace(tzinfo=timezone.utc).astimezone(MY_TZ).date()
         if day in counts:
           counts[day] += 1                           # add one for that day

      chart = pd.DataFrame({"Times closed": list(counts.values())},
                     index=[day.strftime("%a %d %b") for day in counts])
      st.bar_chart(chart, y_label="Times closed", sort=False, color="#257de0")










    st.subheader("Decisions and why")
    docs = list(db.decisions.find({"ts": {"$gte": since}}).sort("ts", -1).limit(100))

    if not docs:
        st.caption("No decisions in this time window.")
    else:
        df = pd.DataFrame(docs)

        counts = df["action"].value_counts()
        k1, k2, k3, k4 = st.columns(4)
        k1.metric("Closed", int(counts.get("CLOSE", 0)))
        k2.metric("Reopened", int(counts.get("OPEN", 0)))
        k3.metric("Warnings", int(counts.get("PREPARE", 0)))
        k4.metric("False triggers ignored", int(counts.get("IGNORED", 0)))

        df["Time"] = (pd.to_datetime(df["ts"], utc=True)
                        .dt.tz_convert("Asia/Kuala_Lumpur")
                        .dt.strftime("%d %b %I:%M:%S %p"))
        table = df[["Time", "action", "reason"]].rename(columns={"action": "Action", "reason": "Reason"})
        st.dataframe(table, hide_index=True, width="stretch")

live_status()  
