# UBID Platform — With Full Login Portal

## Quick Start
```bash
pip install flask flask-cors
python run.py
```
Open: http://localhost:8000/login

## Default Accounts
| Email | Password | Role |
|-------|----------|------|
| admin@karnataka.gov.in | Admin@1234 | Admin |
| reviewer@karnataka.gov.in | Review@1234 | Reviewer |
| viewer@karnataka.gov.in | Viewer@1234 | Viewer |

## New Files Added
- auth.py        — JWT auth engine, bcrypt passwords, role decorators
- static/login.html — Login portal UI

## Modified Files
- api.py         — All endpoints now protected with @require_auth
- run.py         — Calls init_auth_db() on startup
- requirements.txt — flask + flask-cors only (no extra auth packages needed)

## Role Permissions
- Admin    — everything: bootstrap, user management, review decisions
- Reviewer — review decisions, add/match business, analytics
- Viewer   — read-only: dashboard, registry, analytics

## Token expires in 8 hours. Change with:
JWT_EXPIRY_HOURS=24 python run.py

## Change JWT secret (production!):
JWT_SECRET=your-random-secret python run.py
