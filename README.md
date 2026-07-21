# AI Job Assistant — Working MVP

This app is designed for a US-based job search focused on remote, low-code, technical/client-facing roles.

## What works now

- Collects published jobs from configured **Greenhouse** and **Lever** public job boards.
- Stores jobs in SQLite and removes duplicates.
- Scores jobs deterministically against your target roles and networking/QA background.
- Clearly labels unknown posting dates instead of inventing them.
- Detects remote wording and possible restrictions such as “US citizen only” or “no sponsorship.”
- Provides an application dashboard and CSV export.
- Opens the official application link and lets you mark the role Applied in one workflow.
- Supports hourly GitHub Actions checks and email alerts.

## Important application-safety design

The app does **assisted one-click apply**, not blind auto-submit.

It opens the employer’s official application page, while you review and submit. Automatic mass submission is deliberately excluded because application questions vary, incorrect answers can create legal or employment problems, and many portals use anti-bot controls or prohibit automated submission.

## Setup

1. Install Python 3.11 or later.
2. Extract this folder.
3. Open a terminal in the folder.
4. Run:

```bash
python -m venv .venv
```

Windows:

```bash
.venv\Scripts\activate
```

macOS/Linux:

```bash
source .venv/bin/activate
```

5. Install dependencies:

```bash
pip install -r requirements.txt
```

6. Copy the configuration:

Windows:

```bash
copy config.example.json config.json
```

macOS/Linux:

```bash
cp config.example.json config.json
```

7. Add public board identifiers to `config.json`.

Greenhouse example format:

```json
"greenhouse_boards": [
  {"token": "company-board-token", "company": "Company Name"}
]
```

The token is normally visible in a Greenhouse careers URL such as:
`boards.greenhouse.io/<token>`.

Lever example format:

```json
"lever_sites": [
  {"site": "company-site-name", "company": "Company Name"}
]
```

The site name is normally visible in:
`jobs.lever.co/<site>`.

8. Start the dashboard:

```bash
streamlit run app.py
```

## Email alerts with GitHub Actions

1. Create a private GitHub repository.
2. Upload this project.
3. Commit `config.json` with the board identifiers, but never commit passwords.
4. In repository Settings → Secrets and variables → Actions, add:
   - `SMTP_PASSWORD`
   - `SMTP_SENDER`
   - `ALERT_RECIPIENT`
5. Set `"enabled": true` under `email` in `config.json`.
6. Run the workflow manually once from Actions.

The workflow then checks hourly. GitHub schedules can be delayed during high-load periods and are not guaranteed to run at the exact minute.

## Anti-hallucination controls

- Job title, company, location, description, and URL come directly from the public ATS response.
- Missing values are recorded as “Not stated.”
- Match scores use visible keyword rules.
- AI is not allowed to invent eligibility, sponsorship, salary, posting date, or remote status.
- Always verify immigration and work-authorization requirements on the official application.

## Optional future upgrades

- Resume upload and evidence-linked gap analysis.
- Browser form autofill for repeated personal data, with mandatory review before submission.
- Additional connectors for Ashby and employer-specific APIs.
- Telegram or SMS alerts.
- Multiple resume profiles for TPM, TAM, Solutions Engineer, and Product Operations.


## CPT/OPT and citizenship filtering

The app now applies a strict work-authorization gate before scoring or displaying jobs:

- Excludes explicit U.S.-citizen-only roles.
- Excludes explicit permanent-resident or green-card-only roles.
- Excludes roles requiring active or obtainable security clearances.
- Excludes roles stating no current or future sponsorship.
- Excludes roles stating CPT, OPT, F-1, or student-visa candidates are ineligible.
- Marks jobs mentioning CPT, OPT, STEM OPT, F-1, or available sponsorship as **Potentially eligible**.
- Marks all other jobs as **Authorization unclear** and requires manual verification.

This is a text-based safeguard, not legal advice. Employers may place authorization questions only inside the application form, so the app cannot guarantee CPT/OPT eligibility unless the posting states it explicitly.
