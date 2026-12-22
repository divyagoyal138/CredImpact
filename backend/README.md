# CredImpact Backend API & Security Guide

## Overview

The CredImpact backend is a lightweight Python Flask server providing RESTful endpoints for student management, task tracking, application processing, CreditCoin allocations, portfolio summaries, and chat messaging.

---

## Setup Instructions

1. Prerequisites: Python 3.10+ & PostgreSQL 13+

2. Create and activate a virtual environment:
   ```bash
   cd backend
   python -m venv venv
   # Windows (PowerShell)
   .\venv\Scripts\activate
   # macOS/Linux
   source venv/bin/activate
   ```

3. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```

4. Configure Environment Variables (`backend/.env`):
   ```env
   DATABASE_URL=postgresql://USER:PASSWORD@HOST/DBNAME?sslmode=require
   JWT_SECRET=your_jwt_secret
   TWOFACTOR_API_KEY=your_2factor_api_key
   FRONTEND_URL=http://localhost:3000
   ALLOW_SCHEMA_INIT=false
   ```

   On Render, set `DATABASE_URL` to your Neon connection string. Do not run `schema.sql` against Neon if it already has live data. The app does not apply schema or seed data on startup.

5. Local-only schema setup (empty database only — never against Neon production):
   ```bash
   psql "$DATABASE_URL" -f schema.sql
   ```

6. Start Flask Development Server:
   ```bash
   python app.py
   ```
   Backend listens at `http://localhost:5000`.

   Render start command (from `backend/`):
   ```bash
   gunicorn app:app --bind 0.0.0.0:$PORT --workers 1 --timeout 120
   ```

---

## Key Security Practices

- **Hashed Passwords**: Passwords stored using `werkzeug.security` scrypt hashes.
- **JWT Authorization**: Issued upon login (`/api/admin/login` & `/api/student/login/verify-otp`) and validated via `Authorization: Bearer <token>` headers.
- **Database Transactions**: Atomic multi-table updates (`conn.commit()` / `conn.rollback()`).
- **Word-Count Enforcement**: Chat messages validated to maximum 50 words per message.
