"""Production server settings (gunicorn, threaded worker).

* One worker process: negotiation sessions, the evaluation thread pool and the Agent Mode supervisor live in process
  memory. Concurrency comes from threads. Each open Deepgram WebSocket holds one thread (flask-sock runs on gunicorn's
  threaded worker), so GUNICORN_THREADS bounds simultaneous live negotiations plus ordinary requests.
* No `preload_app`: the app (and its supervisor thread) is created inside the worker, never in the master process.
  If gunicorn restarts the worker, the new worker starts one new supervisor; the MongoDB supervisor lease makes sure
  two processes never sweep at the same time.
* `timeout` is the worker heartbeat limit. With the gthread worker, long requests and WebSockets run in threads and do
  not trip it.
"""
import os

bind = f"0.0.0.0:{os.getenv('PORT', '8080')}"
workers = int(os.getenv("WEB_CONCURRENCY", "1"))
worker_class = "gthread"
threads = int(os.getenv("GUNICORN_THREADS", "32"))
timeout = int(os.getenv("GUNICORN_TIMEOUT", "120"))
graceful_timeout = int(os.getenv("GUNICORN_GRACEFUL_TIMEOUT", "30"))
keepalive = 75  # longer than typical proxy idle timeouts, avoids races on reused connections
preload_app = False
forwarded_allow_ips = "*"  # the platform proxy is the only route in; X-Forwarded-Proto marks HTTPS
accesslog = "-"
errorlog = "-"
loglevel = os.getenv("LOG_LEVEL", "info").lower()
# %(U)s is the path without the query string, so ?access_token= values never reach the logs.
access_log_format = '%({x-forwarded-for}i)s "%(m)s %(U)s" %(s)s %(b)s %(M)sms'
limit_request_line = 8190


def worker_exit(server, worker):
    # Give up the supervisor lease promptly so a replacement process can take over without waiting for it to expire.
    try:
        import agent
        agent.stop_supervisor()
    except Exception:  # noqa: BLE001
        pass
