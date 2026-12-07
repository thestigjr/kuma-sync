"""kuma-sync core: settings, Folder View reading, and the sync worker.

Adds an Uptime Kuma "Docker Container" monitor for each Docker container
that has no monitor. Target: Uptime Kuma 1.23.x.

Environment variables (cannot change in the web page):
  KUMA_URL, KUMA_USERNAME, KUMA_PASSWORD   Uptime Kuma access (required)
  DOCKER_HOST_NAME   Name of the Docker host in Uptime Kuma. Optional if
                     Uptime Kuma has only one Docker host.
  FOLDER_FILE        Path of the Folder View 3 file. Default: /folderview/docker.json
  CONFIG_DIR         Folder for settings.json. Default: /config

Environment variables that give the first default of a setting
(the web page overrides them after you save):
  SYNC_INTERVAL, MONITOR_INTERVAL, MONITOR_RETRIES, INCLUDE_STOPPED,
  EXCLUDE, FOLDER_GROUPS, UNGROUPED_GROUP, REMOVE_MISSING, DRY_RUN
"""

import json
import logging
import os
import re
import socket
import sys
import threading
import time
from collections import deque

import docker
from uptime_kuma_api import MonitorType, UptimeKumaApi

__version__ = "0.2.1"

# The helper writes this text in the description of each monitor and group
# that it creates. The helper moves or deletes only items with this text.
MARKER = "Managed by kuma-sync"
SELF_NAME = os.environ.get("SELF_NAME", "kuma-sync")

KUMA_URL = os.environ.get("KUMA_URL", "").strip()
KUMA_USERNAME = os.environ.get("KUMA_USERNAME", "")
KUMA_PASSWORD = os.environ.get("KUMA_PASSWORD", "")
DOCKER_HOST_NAME = os.environ.get("DOCKER_HOST_NAME", "").strip()
FOLDER_FILE = os.environ.get("FOLDER_FILE", "/folderview/docker.json")
CONFIG_DIR = os.environ.get("CONFIG_DIR", "/config")
SETTINGS_FILE = os.path.join(CONFIG_DIR, "settings.json")

# ---------------------------------------------------------------- logging

LOG_BUFFER = deque(maxlen=300)
log = logging.getLogger("kuma-sync")


class _BufferHandler(logging.Handler):
    def emit(self, record):
        LOG_BUFFER.append(self.format(record))


def setup_logging():
    if log.handlers:
        return
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S")
    for handler in (logging.StreamHandler(sys.stdout), _BufferHandler()):
        handler.setFormatter(fmt)
        log.addHandler(handler)
    log.setLevel(logging.INFO)
    log.propagate = False  # Do not write each line twice.


# --------------------------------------------------------------- settings

def _env_bool(name, default):
    return os.environ.get(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


def _env_int(name, default):
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def parse_list(value):
    """Turn a comma or line separated text (or a list) into a clean list."""
    if isinstance(value, str):
        value = re.split(r"[,\n]", value)
    seen, result = set(), []
    for item in value or []:
        item = str(item).strip()
        if item and item not in seen:
            seen.add(item)
            result.append(item)
    return result


def env_defaults():
    return {
        "sync_interval": _env_int("SYNC_INTERVAL", 300),
        "monitor_interval": _env_int("MONITOR_INTERVAL", 60),
        "monitor_retries": _env_int("MONITOR_RETRIES", 1),
        "include_stopped": _env_bool("INCLUDE_STOPPED", False),
        "exclude": parse_list(os.environ.get("EXCLUDE", "")),
        "folder_groups": _env_bool("FOLDER_GROUPS", False),
        "ungrouped_group": os.environ.get("UNGROUPED_GROUP", "").strip(),
        "remove_missing": _env_bool("REMOVE_MISSING", False),
        "dry_run": _env_bool("DRY_RUN", True),  # Safe default: change nothing.
    }


# name: (kind, minimum, maximum)
_INT_LIMITS = {
    "sync_interval": (30, 86400),
    "monitor_interval": (20, 86400),
    "monitor_retries": (0, 10),
}
_BOOLS = ("include_stopped", "folder_groups", "remove_missing", "dry_run")


def clean_settings(raw, base):
    """Check the values in raw. Return (settings, errors). Bad values keep the base value."""
    settings, errors = dict(base), []
    for key, (low, high) in _INT_LIMITS.items():
        if key not in raw:
            continue
        try:
            value = int(raw[key])
        except (TypeError, ValueError):
            errors.append(f"{key} must be a whole number.")
            continue
        if not low <= value <= high:
            errors.append(f"{key} must be between {low} and {high}.")
            continue
        settings[key] = value
    for key in _BOOLS:
        if key in raw:
            settings[key] = bool(raw[key])
    if "exclude" in raw:
        settings["exclude"] = parse_list(raw["exclude"])
    if "ungrouped_group" in raw:
        name = str(raw["ungrouped_group"]).strip()
        if len(name) > 100:
            errors.append("ungrouped_group must have 100 characters or fewer.")
        else:
            settings["ungrouped_group"] = name
    return settings, errors


def load_settings():
    base = env_defaults()
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            saved = json.load(f)
    except FileNotFoundError:
        return base
    except (OSError, ValueError) as exc:
        log.warning("Cannot read %s (%s). The helper uses the defaults.", SETTINGS_FILE, exc)
        return base
    settings, errors = clean_settings(saved if isinstance(saved, dict) else {}, base)
    for err in errors:
        log.warning("Saved setting ignored: %s", err)
    return settings


def save_settings(settings):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    tmp = SETTINGS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(settings, f, indent=2)
    os.replace(tmp, SETTINGS_FILE)


# ------------------------------------------------------------ Folder View

def read_folder_map(path, names):
    """Return {container name: folder name} from the Folder View 3 file.

    A container in the "containers" list of a folder goes to that folder.
    A container that is in no list, and that matches the "regex" of a
    folder, goes to that folder (not tested on a real server).
    A container in more than one folder goes to the first folder.
    """
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        raise RuntimeError(
            f"Folder View file not found: {path}. Check the folder path in the container settings."
        )
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"Cannot read the Folder View file {path}: {exc}")
    if not isinstance(data, dict):
        raise RuntimeError(f"The Folder View file {path} has an unknown format.")

    folders = [f for f in data.values() if isinstance(f, dict) and f.get("name")]
    mapping = {}
    for folder in folders:
        for container in folder.get("containers") or []:
            mapping.setdefault(container, folder["name"])
    for folder in folders:
        pattern = folder.get("regex") or ""
        if not pattern:
            continue
        try:
            compiled = re.compile(pattern)
        except re.error:
            log.warning('Folder "%s" has a regex that is not valid. The helper skips it.', folder["name"])
            continue
        for name in names:
            if name not in mapping and compiled.search(name):
                mapping[name] = folder["name"]
    return mapping


# ------------------------------------------------------------------- sync

def select_containers(containers, settings, own_id):
    """Return the set of container names that need a monitor."""
    wanted = set()
    for c in containers:
        if c.id.startswith(own_id) or c.short_id == own_id or c.name == SELF_NAME:
            continue  # Skip this helper.
        if c.name in settings["exclude"]:
            continue
        if not settings["include_stopped"] and c.status != "running":
            continue
        wanted.add(c.name)
    return wanted


def find_docker_host_id(api):
    hosts = api.get_docker_hosts()
    if DOCKER_HOST_NAME:
        for h in hosts:
            if h["name"] == DOCKER_HOST_NAME:
                return h["id"]
        raise RuntimeError(
            f'Docker host "{DOCKER_HOST_NAME}" not found in Uptime Kuma. '
            f"Hosts found: {[h['name'] for h in hosts]}"
        )
    if len(hosts) == 1:
        return hosts[0]["id"]
    raise RuntimeError(
        f"Set DOCKER_HOST_NAME. Uptime Kuma has {len(hosts)} Docker hosts: {[h['name'] for h in hosts]}"
    )


def run_sync(s, progress=None):
    """Do one sync. Return a summary dict. Raise an error if the sync fails.

    progress(stage, percent) is optional. It reports the progress of the sync.
    """
    report = progress or (lambda stage, percent: None)

    def span(stage, low, high, done, total):
        """Report a percent between low and high. total = 0 means that the stage is complete."""
        report(stage, high if not total else low + (high - low) * done / total)

    if not (KUMA_URL and KUMA_USERNAME and KUMA_PASSWORD):
        raise RuntimeError("KUMA_URL, KUMA_USERNAME and KUMA_PASSWORD are required.")

    dry = s["dry_run"]
    summary = {"added": 0, "moved": 0, "deleted": 0, "groups": 0}

    report("Reading Docker containers", 0)
    client = docker.from_env()
    try:
        containers = client.containers.list(all=True)
    finally:
        client.close()
    wanted = select_containers(containers, s, socket.gethostname())
    all_names = {c.name for c in containers}

    # Read the folders before any change. If this fails, nothing changes.
    folder_map = read_folder_map(FOLDER_FILE, wanted) if s["folder_groups"] else {}

    def desired_name(container):
        if not s["folder_groups"]:
            return None
        return folder_map.get(container) or s["ungrouped_group"] or None

    report("Connecting to Uptime Kuma", 10)
    api = UptimeKumaApi(KUMA_URL, timeout=30)
    try:
        api.login(KUMA_USERNAME, KUMA_PASSWORD)
        host_id = find_docker_host_id(api)
        monitors = api.get_monitors()
        report("Connecting to Uptime Kuma", 25)

        group_ids = {m["name"]: m["id"] for m in monitors if m["type"] == MonitorType.GROUP}
        managed_groups = {
            m["id"] for m in monitors
            if m["type"] == MonitorType.GROUP and m.get("description") == MARKER
        }
        existing = {
            m["docker_container"]: m for m in monitors
            if m["type"] == MonitorType.DOCKER and m.get("docker_host") == host_id
        }
        planned_groups = set()

        def ensure_group(name):
            """Return the group ID. Create the group if needed. None in a dry run."""
            if not name:
                return None
            if name in group_ids:
                return group_ids[name]
            if dry:
                if name not in planned_groups:
                    planned_groups.add(name)
                    log.info('[dry run] Would create group "%s".', name)
                return None
            result = api.add_monitor(type=MonitorType.GROUP, name=name, description=MARKER)
            group_ids[name] = result["monitorID"]
            managed_groups.add(result["monitorID"])
            summary["groups"] += 1
            log.info('Created group "%s".', name)
            return group_ids[name]

        # 1. Add the missing monitors.
        to_add = sorted(wanted - existing.keys())
        span("Adding monitors", 25, 60, 0, len(to_add))
        for i, name in enumerate(to_add, 1):
            gname = desired_name(name)
            gid = ensure_group(gname)
            where = f' in group "{gname}"' if gname else ""
            if dry:
                log.info('[dry run] Would add monitor for "%s"%s.', name, where)
            else:
                kwargs = dict(
                    type=MonitorType.DOCKER,
                    name=name,
                    docker_container=name,
                    docker_host=host_id,
                    interval=s["monitor_interval"],
                    maxretries=s["monitor_retries"],
                    description=MARKER,
                )
                if gid is not None:
                    kwargs["parent"] = gid
                api.add_monitor(**kwargs)
                log.info('Added monitor for "%s"%s.', name, where)
            summary["added"] += 1
            span("Adding monitors", 25, 60, i, len(to_add))

        # 2. Move monitors that the helper created to the correct group.
        candidates = [
            (name, m) for name, m in sorted(existing.items())
            if s["folder_groups"] and name in wanted and m.get("description") == MARKER
        ]
        span("Moving monitors", 60, 80, 0, len(candidates))
        for i, (name, m) in enumerate(candidates, 1):
            gname = desired_name(name)
            current = m.get("parent")
            # Do not touch a group that the helper did not create.
            if not (gname is None and current not in managed_groups):
                gid = ensure_group(gname)
                if not (current == gid and not (dry and gname and gid is None)):
                    where = f'group "{gname}"' if gname else "no group"
                    if dry:
                        log.info('[dry run] Would move monitor "%s" to %s.', name, where)
                    else:
                        api.edit_monitor(m["id"], parent=gid)
                        log.info('Moved monitor "%s" to %s.', name, where)
                    summary["moved"] += 1
            span("Moving monitors", 60, 80, i, len(candidates))

        # 3. Optional: delete monitors of containers that no longer exist.
        doomed = [
            (name, m) for name, m in sorted(existing.items())
            if s["remove_missing"] and name not in all_names and m.get("description") == MARKER
        ]
        span("Deleting monitors", 80, 95, 0, len(doomed))
        for i, (name, m) in enumerate(doomed, 1):
            if dry:
                log.info('[dry run] Would delete monitor for "%s".', name)
            else:
                api.delete_monitor(m["id"])
                log.info('Deleted monitor for removed container "%s".', name)
            summary["deleted"] += 1
            span("Deleting monitors", 80, 95, i, len(doomed))
    finally:
        api.disconnect()

    if not any(summary.values()):
        log.info("All %d containers have a monitor in the correct place.", len(wanted))
    return summary


class Worker:
    """Runs the sync in a background thread, at an interval or on request."""

    def __init__(self):
        self.trigger = threading.Event()
        self.lock = threading.Lock()
        self.interval = load_settings()["sync_interval"]
        self.state = {
            "running": False, "last_run": None, "finished_at": None, "ok": None,
            "message": "No sync yet.", "stage": "", "percent": 0,
        }

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="sync-worker").start()

    def run_now(self):
        self.trigger.set()

    def set_interval(self, seconds):
        self.interval = seconds

    def _loop(self):
        last = 0.0
        while True:
            requested = self.trigger.wait(timeout=1)
            if requested or time.time() - last >= self.interval:
                self.trigger.clear()
                self._run()
                last = time.time()

    def _progress(self, stage, percent):
        self.state.update(stage=stage, percent=int(percent))

    def _run(self):
        if not self.lock.acquire(blocking=False):
            return
        self.state.update(running=True, ok=None, stage="Starting", percent=0, message="Sync is running.")
        try:
            settings = load_settings()
            self.interval = settings["sync_interval"]
            summary = run_sync(settings, self._progress)
            self.state.update(
                ok=True, stage="Done", percent=100,
                message="{added} added, {moved} moved, {deleted} deleted, {groups} groups created.".format(**summary)
                + (" (dry run)" if settings["dry_run"] else ""),
            )
        except Exception as exc:  # Keep the loop alive. Try again at the next interval.
            log.error("Sync failed: %s", exc)
            self.state.update(ok=False, stage="Failed", message=f"Sync failed: {exc}")
        finally:
            self.state.update(
                running=False,
                last_run=time.strftime("%Y-%m-%d %H:%M:%S"),
                finished_at=time.time(),
            )
            self.lock.release()
