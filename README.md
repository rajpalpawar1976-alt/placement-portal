# Placement Portal (Flask + SQLite)

A simple placement portal web app built with Flask and SQLite.

## Features

- Role-based login:
  - Admin
  - Company
  - Student
- Company registration requires admin approval
- Companies can create placement drives (admin approves/rejects)
- Students can apply to approved drives and view application history
- Resume upload/download (PDF/DOC/DOCX, max 5 MB)

## Tech

- Python
- Flask
- SQLite (local file DB)

## Local Setup

1. Create and activate a virtual environment.

2. Install dependencies:

   ```bash
   pip install -r requirements.txt
   ```

3. Run the app:

   ```bash
   python app.py
   ```

4. Open:

   - http://127.0.0.1:5000

## Production Run (Gunicorn)

```bash
gunicorn -w 4 -b 0.0.0.0:8000 app:app
```

## Default Admin Credentials

On first startup, the app auto-creates an admin user if none exists:

- Username: `admin`
- Email: `admin@example.com`
- Password: `admin123`

The login form accepts either email or username.

## Data / Storage

- SQLite database file: `placement_portal.db` (created in the project root)
- Uploads directory: `uploads/` (created in the project root when needed)

## Notes

- The Flask `secret_key` is hardcoded in `app.py`. Change it before deploying.
- The app initializes/migrates some DB columns at startup.
