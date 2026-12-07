# Yotoqxona — Dormitory & Payroll Management Web App (Flask)

A Flask web application for running a company dormitory and its staff payroll. Rooms, residents,
rent payments, salary advances, cash operations and monthly salaries are kept in one place instead
of several Excel spreadsheets.

![Dashboard](docs/screenshots/Yotoqxona_1_dashboard.png)

## Features

- **Rooms & residents** — check-in, move between rooms, check-out, custom rent per person,
  colour-coded payment status
- **Rent payments** (cash, card, deducted from advance)
- **Salary advances** with department limits and an approval flow
- **Cash book** with income/expense categories and a running balance
- **Monthly payroll** — per-employee rates, linking cash expenses to salaries
- **Workers & departments** — archive, transfer, merge duplicates, rent exemptions
- **Monthly report** with month-over-month comparison, print view and Excel export
- **Excel import** of timesheets and historical months
- **Multi-user login** with roles, hashed passwords and CSRF protection
- **Automatic daily database backups** and twice-daily Excel snapshots

| Rooms | Monthly report |
|---|---|
| ![Rooms](docs/screenshots/Yotoqxona_2_rooms.png) | ![Report](docs/screenshots/Yotoqxona_3_monthly_report.png) |

## Tech stack

Python · Flask · SQLite · Jinja2 · HTML/CSS/JS · openpyxl · Waitress (optional)

## Getting started

```bash
pip install -r requirements.txt
python app.py
```

Open http://localhost:8090 — on the first visit the setup page creates the admin account.
On Windows you can run `START_YOTOQXONA.bat`.

Data (database, secret key, backups) is stored in the `data/` folder, which is not tracked by git.

## Note

All names and figures in the screenshots are fictional demo data.
