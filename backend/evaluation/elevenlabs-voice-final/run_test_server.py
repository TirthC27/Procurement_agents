"""Local test server for the automated browser runs: the normal Flask app with a higher hourly inference limit.

The spend guard's default (120 requests per client per hour) is sized for a hosted deployment; one automated browser
negotiation uses ~15 counted requests, so a full run of the browser suite exceeds it. Everything else (.env, providers,
checks) is unchanged. Usage (from backend): .venv/Scripts/python.exe evaluation/elevenlabs-voice-final/run_test_server.py
"""
import os
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]
os.chdir(BACKEND)
sys.path.insert(0, str(BACKEND))
os.environ["INFERENCE_HOURLY_LIMIT"] = os.environ.get("TEST_INFERENCE_HOURLY_LIMIT", "400")
from server import app  # noqa: E402

app.run(host="127.0.0.1", port=8000, debug=False, threaded=True)
