from __future__ import annotations

import json
import sqlite3
import webbrowser
from pathlib import Path

import pandas as pd
import streamlit as st

from job_agent import DB_PATH, CONFIG_PATH, collect_all, init_db, load_config, upsert_jobs

st.set_page_config(page_title="AI Job Assistant", page_icon="💼", layout="wide")
init_db()

with sqlite3.connect(DB_PATH) as con:
    existing = {row[1] for row in con.execute("PRAGMA table_info(jobs)").fetchall()}
    if "authorization_status" not in existing:
        con.execute("ALTER TABLE jobs ADD COLUMN authorization_status TEXT DEFAULT 'Authorization unclear'")
    if "authorization_evidence" not in existing:
        con.execute("ALTER TABLE jobs ADD COLUMN authorization_evidence TEXT DEFAULT ''")


st.title("AI Job Assistant")
st.caption("Evidence-first job discovery, matching, and application tracking.")

if not CONFIG_PATH.exists():
    st.error("Create config.json first by copying config.example.json.")
    st.stop()

config = load_config()

with st.sidebar:
    st.header("Controls")
    if st.button("Search now", use_container_width=True):
        with st.spinner("Checking configured official job boards..."):
            jobs = collect_all(config)
            stored = upsert_jobs(jobs, config)
        st.success(f"Processed {stored} postings.")

    minimum_score = st.slider("Minimum match score", 0, 100, 60, 5)
    remote_only = st.checkbox("Remote only", value=True)
    authorization_filter = st.multiselect(
        "Work authorization",
        ["Potentially eligible", "Authorization unclear"],
        default=["Potentially eligible", "Authorization unclear"],
        help="Explicit citizenship, green-card, permanent-residency, clearance, and no-sponsorship roles are hidden."
    )

    status_filter = st.multiselect(
        "Application status",
        ["New", "Saved", "Applied", "Interview", "Rejected", "Offer"],
        default=["New", "Saved"]
    )

with sqlite3.connect(DB_PATH) as con:
    df = pd.read_sql_query("SELECT * FROM jobs ORDER BY match_score DESC, first_seen DESC", con)

if df.empty:
    st.info("No jobs collected yet. Add Greenhouse board tokens or Lever site names in config.json, then select Search now.")
    st.stop()

filtered = df[df["match_score"] >= minimum_score].copy()
if remote_only:
    filtered = filtered[filtered["remote_status"].isin(["Remote", "Hybrid/Remote"])]
filtered = filtered[filtered["authorization_status"] != "Excluded"]
if authorization_filter:
    filtered = filtered[filtered["authorization_status"].isin(authorization_filter)]
if status_filter:
    filtered = filtered[filtered["status"].isin(status_filter)]

c1, c2, c3, c4 = st.columns(4)
c1.metric("Visible roles", len(filtered))
c2.metric("High fit (80+)", int((filtered["match_score"] >= 80).sum()))
c3.metric("Applied", int((df["status"] == "Applied").sum()))
c4.metric("Interviews", int((df["status"] == "Interview").sum()))

st.subheader("Job matches")
for _, row in filtered.head(100).iterrows():
    with st.container(border=True):
        left, right = st.columns([4, 1])
        with left:
            st.markdown(f"### {row['title']}")
            st.write(f"**{row['company']}** · {row['location']} · {row['remote_status']}")
            st.write(f"Match score: **{row['match_score']}%** · Source: {row['source']}")
            if row["posted_at"]:
                st.write(f"Posting timestamp supplied by source: {row['posted_at']}")
            else:
                st.write("Posting date: **Not supplied by source**")
            auth_status = row.get("authorization_status", "Authorization unclear")
            auth_evidence = row.get("authorization_evidence", "")
            if auth_status == "Potentially eligible":
                st.success(f"Work authorization: {auth_status} — {auth_evidence}")
            else:
                st.info(f"Work authorization: {auth_status} — {auth_evidence}")
            st.write("**Why it matched:**", row["match_reasons"] or "No deterministic match reasons.")
            if row["risk_flags"]:
                st.warning(row["risk_flags"])
            st.caption(row["evidence"])
        with right:
            st.link_button("Open official application", row["url"], use_container_width=True)
            new_status = st.selectbox(
                "Status",
                ["New", "Saved", "Applied", "Interview", "Rejected", "Offer"],
                index=["New", "Saved", "Applied", "Interview", "Rejected", "Offer"].index(row["status"]),
                key=f"status_{row['fingerprint']}"
            )
            if new_status != row["status"]:
                with sqlite3.connect(DB_PATH) as con:
                    con.execute(
                        "UPDATE jobs SET status=? WHERE fingerprint=?",
                        (new_status, row["fingerprint"])
                    )
                st.rerun()

st.subheader("Export")
export_cols = [
    "company", "title", "location", "remote_status", "employment_type",
    "posted_at", "authorization_status", "authorization_evidence", "match_score", "match_reasons", "risk_flags", "status", "url", "source"
]
csv = filtered[export_cols].to_csv(index=False).encode("utf-8")
st.download_button("Download filtered jobs as CSV", csv, "job_matches.csv", "text/csv")
