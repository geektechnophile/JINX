"""The things setup must have in place before `docker compose up` will work.

A folder a service mounts is not created by setup but by Docker itself, as root, the moment
compose starts: the service then runs as you, cannot write in it, and crash-loops. That is
exactly how the sync died with sqlite's "unable to open database file". This file is the tripwire:
add a data folder to a service and setup has to make it too.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_setup_makes_every_data_folder_a_service_writes_into():
    compose = (ROOT / "docker-compose.yml").read_text()
    setup = (ROOT / "scripts" / "setup_idempotent.sh").read_text()
    mounted = set(re.findall(r"\./data/([A-Za-z0-9_.-]+):/data/", compose))
    assert mounted, "docker-compose.yml mounts no data folders: the pattern in this test is stale"
    made = next(line for line in setup.splitlines() if "mkdir -p data/{" in line)
    folders = set(re.findall(r"[A-Za-z0-9_.-]+", made.split("{")[1].split("}")[0]))
    assert mounted - folders == set(), f"setup does not create {sorted(mounted - folders)}"


def test_setup_takes_back_a_folder_docker_made_as_root():
    """A machine that ran compose before setup already has a root-owned data/sync. Setup repairs it
    (root inside a container may chown it), and only then stops with the sudo command if that failed."""
    setup = (ROOT / "scripts" / "setup_idempotent.sh").read_text()
    for folder in ("data", "data/agent", "data/sync"):
        assert folder in setup
    assert '--user 0' in setup and "chown -R" in setup, \
        "setup must hand a root-owned data folder back to the user without sudo"
    assert re.search(r"if \[ ! -w \"\$folder\" \]", setup) and "is not writable by" in setup, \
        "setup must check writability, then say what to do when the repair did not work"
