@echo off
rem SlideBook: the server runs under StudioMate's PM2 (service "slidebook"); this opens its page in the browser.
rem If the service is down, start the StudioMate stack (start.ps1) — or, for a one-off, run app\server.py.
start "" "http://127.0.0.1:8780/"
