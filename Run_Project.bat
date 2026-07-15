@echo off
title Tata Motors TNI Analytics Platform

cd /d "%~dp0"

call venv\Scripts\activate

python manage.py makemigrations
python manage.py migrate

start http://127.0.0.1:8000

python manage.py runserver

pause