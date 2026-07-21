from __future__ import annotations

import hashlib
import html
import json
import os
import re
import smtplib
import sqlite3
from dataclasses import dataclass, asdict
from datetime import datetime, timezone, timedelta
from email.mime.text import MIMEText
from pathlib import Path
from typing import Iterable, Optional
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup
from dateutil import parser as date_parser

DB_PATH = Path(os.getenv("JOB_AGENT_DB", "data/jobs.db"))
CONFIG_PATH = Path(os.getenv("JOB_AGENT_CONFIG", "config.json"))
USER_AGENT = "AI-Job-Assistant/1.0 (+personal-use; respectful polling)"

@dataclass
class Job:
    source: str
    source_id: str
    company: str
    title: str
    location: str
    remote_status: str
    employment_type: str
    posted_at: Optional[str]
    url: str
    description: str
    collected_at: str
    evidence: str = ""

    @property
    def fingerprint(self) -> str:
        value = f"{self.company}|{self.title}|{self.location}|{self.url}".lower().strip()
        return hashlib.sha256(value.encode("utf-8")).hexdigest()

def load_config() -> dict:
    if not CONFIG_PATH.exists():
        raise FileNotFoundError(
            "config.json not found. Copy config.example.json to config.json and edit it."
        )
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))

def clean_text(value: str) -> str:
    soup = BeautifulSoup(value or "", "html.parser")
    return re.sub(r"\s+", " ", html.unescape(soup.get_text(" ", strip=True))).strip()

def iso_or_none(value) -> Optional[str]:
    if not value:
        return None
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value / 1000, tz=timezone.utc).isoformat()
        return date_parser.parse(str(value)).astimezone(timezone.utc).isoformat()
    except Exception:
        return None

def infer_remote(location: str, description: str) -> str:
    text = f"{location} {description}".lower()
    if re.search(r"\b(remote|work from home|distributed)\b", text):
        if re.search(r"\b(hybrid|remote or hybrid)\b", text):
            return "Hybrid/Remote"
        return "Remote"
    if "hybrid" in text:
        return "Hybrid"
    return "Not stated"

def fetch_greenhouse(board_token: str, company_name: str = "") -> list[Job]:
    url = f"https://boards-api.greenhouse.io/v1/boards/{board_token}/jobs?content=true"
    response = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=30)
    response.raise_for_status()
    payload = response.json()
    jobs = []
    now = datetime.now(timezone.utc).isoformat()
    for item in payload.get("jobs", []):
        description = clean_text(item.get("content", ""))
        location = (item.get("location") or {}).get("name", "Not stated")
        title = item.get("title", "Untitled")
        company = company_name or board_token.replace("-", " ").title()
        posted = iso_or_none(item.get("updated_at"))
        job_url = item.get("absolute_url", "")
        jobs.append(Job(
            source="Greenhouse",
            source_id=str(item.get("id", job_url)),
            company=company,
            title=title,
            location=location,
            remote_status=infer_remote(location, description),
            employment_type="Not stated",
            posted_at=posted,
            url=job_url,
            description=description,
            collected_at=now,
            evidence=f"Greenhouse public job board: {job_url}"
        ))
    return jobs

def fetch_lever(site: str, company_name: str = "") -> list[Job]:
    url = f"https://api.lever.co/v0/postings/{site}?mode=json"
    response = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=30)
    response.raise_for_status()
    payload = response.json()
    jobs = []
    now = datetime.now(timezone.utc).isoformat()
    for item in payload:
        categories = item.get("categories") or {}
        location = categories.get("location", "Not stated")
        commitment = categories.get("commitment", "Not stated")
        description = clean_text(
            " ".join([
                item.get("descriptionPlain", ""),
                item.get("additionalPlain", ""),
            ])
        )
        title = item.get("text", "Untitled")
        company = company_name or site.replace("-", " ").title()
        job_url = item.get("hostedUrl", "")
        jobs.append(Job(
            source="Lever",
            source_id=str(item.get("id", job_url)),
            company=company,
            title=title,
            location=location,
            remote_status=infer_remote(location, description),
            employment_type=commitment or "Not stated",
            posted_at=None,
            url=job_url,
            description=description,
            collected_at=now,
            evidence=f"Lever public posting: {job_url}"
        ))
    return jobs

def init_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(DB_PATH) as con:
        con.execute("""
        CREATE TABLE IF NOT EXISTS jobs (
            fingerprint TEXT PRIMARY KEY,
            source TEXT,
            source_id TEXT,
            company TEXT,
            title TEXT,
            location TEXT,
            remote_status TEXT,
            employment_type TEXT,
            posted_at TEXT,
            url TEXT,
            description TEXT,
            collected_at TEXT,
            evidence TEXT,
            match_score INTEGER DEFAULT 0,
            match_reasons TEXT DEFAULT '',
            risk_flags TEXT DEFAULT '',
            authorization_status TEXT DEFAULT 'Authorization unclear',
            authorization_evidence TEXT DEFAULT '',
            status TEXT DEFAULT 'New',
            first_seen TEXT,
            last_seen TEXT
        )
        """)
        con.execute("""
        CREATE TABLE IF NOT EXISTS alerts (
            fingerprint TEXT PRIMARY KEY,
            alerted_at TEXT
        )
        """)


def classify_work_authorization(text: str) -> tuple[str, str]:
    """Return eligibility classification and exact matched evidence."""
    normalized = re.sub(r"\s+", " ", (text or "").lower())

    hard_exclusions = [
        r"\bu\.?s\.? citizens? only\b",
        r"\bu\.?s\.? citizenship (?:is )?required\b",
        r"\bmust be (?:a )?u\.?s\.? citizen\b",
        r"\bpermanent resident(?:s)? only\b",
        r"\bpermanent residency (?:is )?required\b",
        r"\bgreen card (?:is )?required\b",
        r"\bgreen card holders? only\b",
        r"\bactive (?:secret|top secret|ts\/sci|security) clearance\b",
        r"\bsecurity clearance (?:is )?required\b",
        r"\bmust be eligible (?:to obtain|for) (?:a )?security clearance\b",
        r"\bno (?:current or future )?sponsorship\b",
        r"\b(?:will not|unable to|cannot) sponsor\b",
        r"\bwithout (?:current or future )?(?:visa )?sponsorship\b",
        r"\bmust be authorized to work (?:indefinitely|permanently)\b",
        r"\bunrestricted work authorization\b",
        r"\bcpt(?:\/|\s+or\s+)opt (?:is |are )?not accepted\b",
        r"\bopt (?:is )?not accepted\b",
        r"\bcpt (?:is )?not accepted\b",
        r"\bstudent visa candidates? (?:are )?not eligible\b",
    ]

    positive_signals = [
        r"\bcpt\b",
        r"\bopt\b",
        r"\bstem opt\b",
        r"\bf-?1\b",
        r"\bvisa sponsorship (?:is )?(?:available|provided|offered)\b",
        r"\bwill sponsor\b",
    ]

    for pattern in hard_exclusions:
        match = re.search(pattern, normalized, flags=re.I)
        if match:
            return "Excluded", match.group(0)

    positive = []
    for pattern in positive_signals:
        positive.extend(m.group(0) for m in re.finditer(pattern, normalized, flags=re.I))

    if positive:
        return "Potentially eligible", ", ".join(dict.fromkeys(positive))

    return "Authorization unclear", "No explicit CPT/OPT, sponsorship, citizenship, or permanent-residency statement found"


def score_job(job: Job, config: dict) -> tuple[int, list[str], list[str], str, str]:
    candidate = config["candidate"]
    text = f"{job.title} {job.description} {job.location}".lower()
    title = job.title.lower()
    score = 0
    reasons = []
    risks = []

    target_roles = [x.lower() for x in candidate.get("target_roles", [])]
    skills = [x.lower() for x in candidate.get("skills", [])]

    authorization_status, authorization_evidence = classify_work_authorization(text)
    if authorization_status == "Excluded":
        risks.append(f"Excluded by work-authorization rule: {authorization_evidence}")
        return 0, reasons, risks, authorization_status, authorization_evidence

    role_hits = [r for r in target_roles if r in title or r in text]
    if role_hits:
        score += min(35, 20 + 5 * len(role_hits))
        reasons.append("Target role match: " + ", ".join(role_hits[:3]))

    skill_hits = [s for s in skills if s in text]
    score += min(35, 4 * len(skill_hits))
    if skill_hits:
        reasons.append("Relevant skills: " + ", ".join(skill_hits[:6]))

    if job.remote_status == "Remote":
        score += 20
        reasons.append("Explicitly remote")
    elif job.remote_status == "Hybrid/Remote":
        score += 8
        reasons.append("Remote option mentioned")
    elif candidate.get("remote_only"):
        risks.append("Remote work is not clearly confirmed")

    if re.search(r"\b(intern|internship|associate|entry.level|new grad|coordinator)\b", text):
        score += 10
        reasons.append("Early-career/transition-friendly level")

    if authorization_status == "Potentially eligible":
        score += 10
        reasons.append(f"Work-authorization signal: {authorization_evidence}")
    else:
        risks.append("CPT/OPT eligibility is not stated; verify before applying")

    return max(0, min(100, score)), reasons, risks, authorization_status, authorization_evidence

def upsert_jobs(jobs: Iterable[Job], config: dict) -> int:
    init_db()
    count = 0
    now = datetime.now(timezone.utc).isoformat()
    with sqlite3.connect(DB_PATH) as con:
        for job in jobs:
            score, reasons, risks, authorization_status, authorization_evidence = score_job(job, config)
            con.execute("""
            INSERT INTO jobs (
                fingerprint, source, source_id, company, title, location,
                remote_status, employment_type, posted_at, url, description,
                collected_at, evidence, match_score, match_reasons, risk_flags, authorization_status, authorization_evidence,
                first_seen, last_seen
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(fingerprint) DO UPDATE SET
                posted_at=COALESCE(excluded.posted_at, jobs.posted_at),
                description=excluded.description,
                collected_at=excluded.collected_at,
                evidence=excluded.evidence,
                match_score=excluded.match_score,
                match_reasons=excluded.match_reasons,
                risk_flags=excluded.risk_flags,
                authorization_status=excluded.authorization_status,
                authorization_evidence=excluded.authorization_evidence,
                last_seen=excluded.last_seen
            """, (
                job.fingerprint, job.source, job.source_id, job.company, job.title,
                job.location, job.remote_status, job.employment_type, job.posted_at,
                job.url, job.description, job.collected_at, job.evidence, score,
                " | ".join(reasons), " | ".join(risks), authorization_status, authorization_evidence, now, now
            ))
            count += 1
    return count

def collect_all(config: dict) -> list[Job]:
    collected = []
    errors = []
    for item in config.get("greenhouse_boards", []):
        try:
            if isinstance(item, str):
                collected.extend(fetch_greenhouse(item))
            else:
                collected.extend(fetch_greenhouse(item["token"], item.get("company", "")))
        except Exception as exc:
            errors.append(f"Greenhouse {item}: {exc}")
    for item in config.get("lever_sites", []):
        try:
            if isinstance(item, str):
                collected.extend(fetch_lever(item))
            else:
                collected.extend(fetch_lever(item["site"], item.get("company", "")))
        except Exception as exc:
            errors.append(f"Lever {item}: {exc}")
    if errors:
        print("\n".join(errors))
    return collected

def get_new_matches(hours: int = 24, min_score: int = 65) -> list[dict]:
    init_db()
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    with sqlite3.connect(DB_PATH) as con:
        con.row_factory = sqlite3.Row
        rows = con.execute("""
        SELECT * FROM jobs
        WHERE match_score >= ?
          AND remote_status IN ('Remote', 'Hybrid/Remote')
          AND authorization_status != 'Excluded'
          AND datetime(first_seen) >= datetime(?)
          AND fingerprint NOT IN (SELECT fingerprint FROM alerts)
        ORDER BY match_score DESC, first_seen DESC
        """, (min_score, cutoff.isoformat())).fetchall()
        return [dict(r) for r in rows]

def mark_alerted(rows: list[dict]) -> None:
    now = datetime.now(timezone.utc).isoformat()
    with sqlite3.connect(DB_PATH) as con:
        con.executemany(
            "INSERT OR IGNORE INTO alerts(fingerprint, alerted_at) VALUES (?, ?)",
            [(r["fingerprint"], now) for r in rows]
        )

def send_email(config: dict, jobs: list[dict]) -> None:
    email_cfg = config.get("email", {})
    if not email_cfg.get("enabled") or not jobs:
        return
    password = os.getenv("SMTP_PASSWORD", "")
    sender = os.getenv("SMTP_SENDER", email_cfg.get("sender", ""))
    recipient = os.getenv("ALERT_RECIPIENT", email_cfg.get("recipient", ""))
    if not all([password, sender, recipient]):
        raise RuntimeError("Email enabled but SMTP credentials are incomplete.")

    lines = ["New high-fit remote jobs found:\n"]
    for j in jobs:
        lines.append(
            f'{j["match_score"]}% | {j["company"]} | {j["title"]}\n'
            f'Location: {j["location"]} | Remote: {j["remote_status"]}\n'
            f'Why: {j["match_reasons"] or "No explanation available"}\n'
            f'Risks: {j["risk_flags"] or "None detected"}\n'
            f'Official/apply link: {j["url"]}\n'
        )
    msg = MIMEText("\n".join(lines), "plain", "utf-8")
    msg["Subject"] = f"AI Job Assistant: {len(jobs)} new match(es)"
    msg["From"] = sender
    msg["To"] = recipient

    with smtplib.SMTP(email_cfg.get("smtp_host", "smtp.gmail.com"),
                      int(email_cfg.get("smtp_port", 587))) as server:
        server.starttls()
        server.login(sender, password)
        server.send_message(msg)

def run_pipeline() -> None:
    config = load_config()
    jobs = collect_all(config)
    upsert_jobs(jobs, config)
    matches = get_new_matches(hours=24, min_score=65)
    send_email(config, matches)
    mark_alerted(matches)
    print(f"Collected {len(jobs)} postings; {len(matches)} new high-fit alerts.")

if __name__ == "__main__":
    run_pipeline()
