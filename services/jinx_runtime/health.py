"""Container health check. A locked database counts as healthy: it only waits for its key.

Every service answers /healthz on its own port: 8000 for the five FastAPI services, 8765 for the
avatar router, which sets HEALTH_PORT in docker-compose.yml.
"""
import os, sys, urllib.request

PORT = os.environ.get("HEALTH_PORT", "8000")

try:
    ok = urllib.request.urlopen(f"http://127.0.0.1:{PORT}/healthz", timeout=2).status == 200
except OSError:
    ok = False
sys.exit(not ok)
