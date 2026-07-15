# TNI Analysis

TNI Analysis is a Django-based operations dashboard for managing employees, training records, attendance, uploads, reports, notifications, and audit activity in a single internal portal.

## Project Overview

This project is designed to run locally with SQLite and can be cloned and started on Windows, Ubuntu, or Linux without additional manual fixes. The setup is intentionally simple: create a virtual environment, install the pinned requirements, run migrations, and start Django.

## Features

- Employee CRUD and bulk import workflows
- Training assignment, tracking, and reporting
- Attendance upload, review, and reporting
- Dashboard analytics and report generation
- File upload history and downloadable Excel/PDF/CSV output
- Activity log and security logging
- User authentication and admin access
- Email center and notification workflows

## Folder Structure

- dashboard/ – core app logic, models, views, services, analytics, and tests
- users/ – authentication and user-related functionality
- templates/ – Django HTML templates
- static/ – CSS, JavaScript, and other frontend assets
- media/ – upload and report storage (with placeholder directories)
- TNI_project/ – project settings and URL configuration
- scripts/ – maintenance and data-processing utilities

## Technology Stack

- Python 3.12
- Django 6.0.5
- SQLite (default database)
- pandas, openpyxl, reportlab, Pillow, numpy

## Virtual Environment Setup

### Windows

```powershell
python -m venv venv
venv\Scripts\activate
```

### Ubuntu/Linux

```bash
python3 -m venv venv
source venv/bin/activate
```

## Requirements Installation

```bash
pip install -r requirements.txt
```

## Installation (Windows)

```powershell
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

## Installation (Ubuntu/Linux)

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

## Database Setup

The project uses SQLite by default. After cloning, create the database schema with:

```bash
python manage.py migrate
```

## Running the Server

```bash
python manage.py runserver
```

Open http://127.0.0.1:8000/ in your browser.

## Creating an Admin User

```bash
python manage.py createsuperuser
```

## Project Screenshots

Add screenshots to a screenshots/ folder or replace this section with your own captured images.

## GitHub Clone Instructions

```bash
git clone https://github.com/kanchanpandore/TNI_ANALYSIS-main.git
cd TNI_ANALYSIS-main
python -m venv venv
source venv/bin/activate  # Linux/macOS
# or venv\Scripts\activate  # Windows
pip install -r requirements.txt
python manage.py migrate
python manage.py runserver
```

## Common Errors & Solutions

- ModuleNotFoundError: install the dependencies with pip install -r requirements.txt
- TemplateDoesNotExist: confirm the template file exists and the app is included in the project configuration
- Database errors: run python manage.py migrate
- Static files missing: run python manage.py collectstatic
- Login issues: ensure you created a superuser with python manage.py createsuperuser

## Future Improvements

- Add Docker support for simpler deployment
- Add production-ready deployment settings
- Improve automated coverage for analytics and report flows
