"""kuma-sync core: settings, Folder View reading, and the sync worker.

Adds an Uptime Kuma "Docker Container" monitor for each Docker container
that has no monitor. Target: Uptime Kuma 1.23.x.

Modes:
  auto     The helper adds, moves, and deletes by itself.
  manual   The helper only scans. You add each monitor with a button.
  dry_run  The helper only writes to the log what it would do.

Environment variables (cannot change in the web page):
  KUMA_URL, KUMA_USERNAME, KUMA_PASSWORD   Uptime Kuma access (required)
  DOCKER_HOST_NAME   Name of the Docker host in Uptime Kuma. Optional if
                     Uptime Kuma has only one Docker host.
  FOLDER_FILE        Path of the Folder View 3 file. Default: /folderview/docker.json
  CONFIG_DIR         Folder for settings.json. Default: /config

Environment variables that give the first default of a setting
(the web page overrides them after you save):
  MODE (auto, manual, dry_run), DRY_RUN (true = dry_run, else auto),
  SYNC_INTERVAL, INCLUDE_STOPPED, EXCLUDE, REMOVE_MISSING,
  NAME_FORMAT, MONITOR_INTERVAL, MONITOR_RETRIES, RETRY_INTERVAL,
  RESEND_INTERVAL, USE_DEFAULT_NOTIFICATIONS, FOLDER_GROUPS,
  UNGROUPED_GROUP, TAGS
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

__version__ = "0.3.1"

# The helper writes this text in the description of each monitor and group
# that it creates. The helper moves or deletes only items with this text.
MARKER = "Managed by kuma-sync"
SELF_NAME = os.environ.get("SELF_NAME", "kuma-sync")
TAG_COLOR = "#4B5563"  # Color of the tags that the helper creates.
MODES = ("auto", "manual", "dry_run")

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
    mode = os.environ.get("MODE", "").strip().lower()
    if mode not in MODES:
        # Safe default: change nothing. DRY_RUN=false gives the automatic mode.
        mode = "dry_run" if _env_bool("DRY_RUN", True) else "auto"
    return {
        # kuma-sync settings
        "mode": mode,
        "sync_interval": _env_int("SYNC_INTERVAL", 300),
        "exclude": parse_list(os.environ.get("EXCLUDE", "")),
        "include_stopped": _env_bool("INCLUDE_STOPPED", False),
        "remove_missing": _env_bool("REMOVE_MISSING", False),
        # Uptime Kuma monitor settings
        "name_format": os.environ.get("NAME_FORMAT", "{name}").strip() or "{name}",
        "monitor_interval": _env_int("MONITOR_INTERVAL", 60),
        "monitor_retries": _env_int("MONITOR_RETRIES", 1),
        "retry_interval": _env_int("RETRY_INTERVAL", 60),
        "resend_interval": _env_int("RESEND_INTERVAL", 0),
        "use_default_notifications": _env_bool("USE_DEFAULT_NOTIFICATIONS", True),
        "folder_groups": _env_bool("FOLDER_GROUPS", False),
        "ungrouped_group": os.environ.get("UNGROUPED_GROUP", "").strip(),
        "tags": parse_list(os.environ.get("TAGS", "")),
    }


# name: (minimum, maximum)
_INT_LIMITS = {
    "sync_interval": (30, 86400),
    "monitor_interval": (20, 86400),
    "monitor_retries": (0, 10),
    "retry_interval": (20, 86400),
    "resend_interval": (0, 1000),
}
_BOOLS = ("include_stopped", "remove_missing", "use_default_notifications", "folder_groups")


def clean_settings(raw, base):
    """Check the values in raw. Return (settings, errors). Bad values keep the base value."""
    raw = dict(raw)
    # Settings files of version 0.2.x have "dry_run" and no "mode".
    legacy = raw.pop("dry_run", None)
    if "mode" not in raw and legacy is not None:
        raw["mode"] = "dry_run" if legacy else "auto"

    settings, errors = dict(base), []
    if "mode" in raw:
        if raw["mode"] in MODES:
            settings["mode"] = raw["mode"]
        else:
            errors.append("mode must be auto, manual, or dry_run.")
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
    if "name_format" in raw:
        fmt = str(raw["name_format"]).strip()
        if len(fmt) > 100:
            errors.append("name_format must have 100 characters or fewer.")
        elif "{name}" not in fmt and "{Name}" not in fmt:
            errors.append("name_format must contain {name} or {Name}.")
        else:
            settings["name_format"] = fmt
    if "tags" in raw:
        tags = parse_list(raw["tags"])
        if len(tags) > 10 or any(len(t) > 50 for t in tags):
            errors.append("tags: use 10 tags or fewer, each with 50 characters or fewer.")
        else:
            settings["tags"] = tags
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


def format_name(fmt, container):
    """Make the friendly name of a monitor. {name} = container name. {Name} = first letter in capital."""
    return fmt.replace("{Name}", container[:1].upper() + container[1:]).replace("{name}", container)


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


class Syncer:
    """One connection to Docker and to Uptime Kuma, and the actions on it."""

    def __init__(self, settings, progress=None):
        if not (KUMA_URL and KUMA_USERNAME and KUMA_PASSWORD):
            raise RuntimeError("KUMA_URL, KUMA_USERNAME and KUMA_PASSWORD are required.")
        self.s = settings
        self.dry = settings["mode"] == "dry_run"
        self.report = progress or (lambda stage, percent: None)
        self.summary = {"added": 0, "moved": 0, "deleted": 0, "groups": 0}
        self.api = None
        self.planned_groups = set()
        self.planned_tags = set()

    def span(self, stage, low, high, done, total):
        """Report a percent between low and high. total = 0 means that the stage is complete."""
        self.report(stage, high if not total else low + (high - low) * done / total)

    # -- reading

    def read_docker(self):
        self.report("Reading Docker containers", 0)
        client = docker.from_env()
        try:
            containers = client.containers.list(all=True)
        finally:
            client.close()
        self.wanted = select_containers(containers, self.s, socket.gethostname())
        self.all_names = {c.name for c in containers}
        self.status = {c.name: c.status for c in containers}
        # Read the folders before any change. If this fails, nothing changes.
        self.folder_map = (
            read_folder_map(FOLDER_FILE, self.wanted) if self.s["folder_groups"] else {}
        )

    def desired_name(self, container):
        if not self.s["folder_groups"]:
            return None
        return self.folder_map.get(container) or self.s["ungrouped_group"] or None

    def connect(self):
        self.report("Connecting to Uptime Kuma", 10)
        api = UptimeKumaApi(KUMA_URL, timeout=30)
        self.api = api
        try:
            api.login(KUMA_USERNAME, KUMA_PASSWORD)
            self.host_id = find_docker_host_id(api)
            monitors = api.get_monitors()
            self.group_ids = {m["name"]: m["id"] for m in monitors if m["type"] == MonitorType.GROUP}
            self.managed_groups = {
                m["id"] for m in monitors
                if m["type"] == MonitorType.GROUP and m.get("description") == MARKER
            }
            self.existing = {
                m["docker_container"]: m for m in monitors
                if m["type"] == MonitorType.DOCKER and m.get("docker_host") == self.host_id
            }
            self.notification_ids = []
            if self.s["use_default_notifications"]:
                self.notification_ids = [n["id"] for n in api.get_notifications() if n.get("isDefault")]
            self.tag_ids = {t["name"]: t["id"] for t in api.get_tags()} if self.s["tags"] else {}
        except Exception:
            self.close()
            raise
        self.report("Connecting to Uptime Kuma", 25)

    def close(self):
        if self.api is not None:
            try:
                self.api.disconnect()
            except Exception:
                pass
            self.api = None

    # -- groups and tags

    def ensure_group(self, name):
        """Return the group ID. Create the group if needed. None in a dry run."""
        if not name:
            return None
        if name in self.group_ids:
            return self.group_ids[name]
        if self.dry:
            if name not in self.planned_groups:
                self.planned_groups.add(name)
                log.info('[dry run] Would create group "%s".', name)
            return None
        result = self.api.add_monitor(type=MonitorType.GROUP, name=name, description=MARKER)
        self.group_ids[name] = result["monitorID"]
        self.managed_groups.add(result["monitorID"])
        self.summary["groups"] += 1
        log.info('Created group "%s".', name)
        return self.group_ids[name]

    def ensure_tags(self):
        """Return the IDs of the tags for new monitors. Create the tags that are missing."""
        ids = []
        for name in self.s["tags"]:
            if name not in self.tag_ids:
                if self.dry:
                    if name not in self.planned_tags:
                        self.planned_tags.add(name)
                        log.info('[dry run] Would create tag "%s".', name)
                    continue
                self.tag_ids[name] = self.api.add_tag(name=name, color=TAG_COLOR)["id"]
                log.info('Created tag "%s".', name)
            ids.append(self.tag_ids[name])
        return ids

    # -- actions

    def create_monitor(self, container):
        """Add (or, in a dry run, only log) the monitor of one container."""
        gname = self.desired_name(container)
        gid = self.ensure_group(gname)
        name = format_name(self.s["name_format"], container)
        where = f' in group "{gname}"' if gname else ""
        tag_ids = self.ensure_tags()
        if self.dry:
            log.info('[dry run] Would add monitor "%s" for container "%s"%s.', name, container, where)
            self.summary["added"] += 1
            return
        kwargs = dict(
            type=MonitorType.DOCKER,
            name=name,
            docker_container=container,
            docker_host=self.host_id,
            interval=self.s["monitor_interval"],
            maxretries=self.s["monitor_retries"],
            retryInterval=self.s["retry_interval"],
            resendInterval=self.s["resend_interval"],
            description=MARKER,
        )
        if self.notification_ids:
            kwargs["notificationIDList"] = self.notification_ids
        if gid is not None:
            kwargs["parent"] = gid
        monitor_id = self.api.add_monitor(**kwargs)["monitorID"]
        for tag_id in tag_ids:
            try:
                self.api.add_monitor_tag(tag_id=tag_id, monitor_id=monitor_id, value="")
            except Exception as exc:  # The monitor exists. Do not fail the whole add.
                log.warning('Monitor "%s" added, but a tag was not added: %s', name, exc)
        self.existing[container] = {
            "id": monitor_id, "docker_container": container, "description": MARKER, "parent": gid,
        }
        self.summary["added"] += 1
        log.info('Added monitor "%s" for container "%s"%s.', name, container, where)

    def add_missing(self):
        to_add = sorted(self.wanted - self.existing.keys())
        self.span("Adding monitors", 25, 60, 0, len(to_add))
        for i, container in enumerate(to_add, 1):
            self.create_monitor(container)
            self.span("Adding monitors", 25, 60, i, len(to_add))

    def move_monitors(self):
        """Move monitors that the helper created to the correct group."""
        candidates = [
            (name, m) for name, m in sorted(self.existing.items())
            if self.s["folder_groups"] and name in self.wanted and m.get("description") == MARKER
        ]
        self.span("Moving monitors", 60, 80, 0, len(candidates))
        for i, (name, m) in enumerate(candidates, 1):
            gname = self.desired_name(name)
            current = m.get("parent")
            # Do not touch a group that the helper did not create.
            if not (gname is None and current not in self.managed_groups):
                gid = self.ensure_group(gname)
                if not (current == gid and not (self.dry and gname and gid is None)):
                    where = f'group "{gname}"' if gname else "no group"
                    if self.dry:
                        log.info('[dry run] Would move monitor "%s" to %s.', name, where)
                    else:
                        self.api.edit_monitor(m["id"], parent=gid)
                        log.info('Moved monitor "%s" to %s.', name, where)
                    self.summary["moved"] += 1
            self.span("Moving monitors", 60, 80, i, len(candidates))

    def delete_monitors(self):
        """Delete monitors of containers that no longer exist (only monitors that the helper created)."""
        doomed = [
            (name, m) for name, m in sorted(self.existing.items())
            if self.s["remove_missing"] and name not in self.all_names and m.get("description") == MARKER
        ]
        self.span("Deleting monitors", 80, 95, 0, len(doomed))
        for i, (name, m) in enumerate(doomed, 1):
            if self.dry:
                log.info('[dry run] Would delete monitor for "%s".', name)
            else:
                self.api.delete_monitor(m["id"])
                log.info('Deleted monitor for removed container "%s".', name)
            self.summary["deleted"] += 1
            self.span("Deleting monitors", 80, 95, i, len(doomed))

    def pending(self):
        """Manual mode: the containers that have no monitor. Nothing changes in Uptime Kuma."""
        self.report("Checking monitors", 60)
        items = []
        for container in sorted(self.wanted - self.existing.keys()):
            items.append({
                "container": container,
                "running": self.status.get(container) == "running",
                "group": self.desired_name(container),
                "monitor_name": format_name(self.s["name_format"], container),
            })
        return items


def run_sync(s, progress=None):
    """Do one sync. Return a summary dict. Raise an error if the sync fails.

    progress(stage, percent) is optional. It reports the progress of the sync.
    In manual mode, the summary has a "pending" list. In other modes, "pending" is None.
    """
    sy = Syncer(s, progress)
    sy.read_docker()
    sy.connect()
    try:
        pending = None
        if s["mode"] == "manual":
            pending = sy.pending()
            log.info("Manual mode: %d containers can be added.", len(pending))
        else:
            sy.add_missing()
            sy.move_monitors()
            sy.delete_monitors()
            if not any(sy.summary.values()):
                log.info("All %d containers have a monitor in the correct place.", len(sy.wanted))
    finally:
        sy.close()
    return dict(sy.summary, pending=pending)


def add_monitors(names, s, progress=None):
    """Manual mode: add the monitors of some containers. names = None means all that have no monitor.

    The helper checks each name again against the live container list.
    Return a list of {"container", "ok", "message"}.
    """
    sy = Syncer(dict(s, mode="auto"), progress)  # A real add, never a dry run.
    sy.read_docker()
    sy.connect()
    results = []
    try:
        todo = sorted(sy.wanted - sy.existing.keys()) if names is None else list(dict.fromkeys(names))
        sy.span("Adding monitors", 25, 95, 0, len(todo))
        for i, container in enumerate(todo, 1):
            if container not in sy.wanted:
                results.append({"container": container, "ok": False,
                                "message": "Not in the container list (stopped, excluded, or removed)."})
            elif container in sy.existing:
                results.append({"container": container, "ok": True, "message": "Already has a monitor."})
            else:
                try:
                    sy.create_monitor(container)
                    results.append({"container": container, "ok": True, "message": "Added."})
                except Exception as exc:
                    log.error('Cannot add monitor for "%s": %s', container, exc)
                    results.append({"container": container, "ok": False, "message": str(exc)})
            sy.span("Adding monitors", 25, 95, i, len(todo))
    finally:
        sy.close()
    return results


class Worker:
    """Runs the sync in a background thread, at an interval or on request."""

    def __init__(self):
        self.trigger = threading.Event()
        self.lock = threading.Lock()
        self.interval = load_settings()["sync_interval"]
        self.pending = []           # Manual mode: containers that can be added.
        self.scanned_at = None
        self.pending_version = 0    # Changes each time that the pending list changes.
        self.state = {
            "running": False, "last_run": None, "finished_at": None, "ok": None,
            "message": "No sync yet.", "stage": "", "percent": 0, "pending_version": 0,
        }

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="sync-worker").start()

    def run_now(self):
        self.trigger.set()

    def set_interval(self, seconds):
        self.interval = seconds

    def _set_pending(self, items):
        self.pending = items
        self.scanned_at = time.strftime("%Y-%m-%d %H:%M:%S")
        self.pending_version += 1
        self.state["pending_version"] = self.pending_version

    def remove_pending(self, names):
        """Take containers out of the pending list (after an add or an exclude)."""
        names = set(names)
        kept = [p for p in self.pending if p["container"] not in names]
        if len(kept) == len(self.pending):
            return  # Nothing changed.
        self.pending = kept
        self.pending_version += 1
        self.state["pending_version"] = self.pending_version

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

    def _finish(self):
        self.state.update(
            running=False,
            last_run=time.strftime("%Y-%m-%d %H:%M:%S"),
            finished_at=time.time(),
        )
        self.lock.release()

    def _run(self):
        if not self.lock.acquire(blocking=False):
            return
        self.state.update(running=True, ok=None, stage="Starting", percent=0, message="Sync is running.")
        try:
            settings = load_settings()
            self.interval = settings["sync_interval"]
            summary = run_sync(settings, self._progress)
            if summary["pending"] is not None:
                self._set_pending(summary["pending"])
                message = f"Manual mode: {len(summary['pending'])} containers can be added."
            else:
                if self.pending:
                    self._set_pending([])
                message = "{added} added, {moved} moved, {deleted} deleted, {groups} groups created.".format(**summary)
                if settings["mode"] == "dry_run":
                    message += " (dry run)"
            self.state.update(ok=True, stage="Done", percent=100, message=message)
        except Exception as exc:  # Keep the loop alive. Try again at the next interval.
            log.error("Sync failed: %s", exc)
            self.state.update(ok=False, stage="Failed", message=f"Sync failed: {exc}")
        finally:
            self._finish()

    def add_manual(self, names):
        """Add monitors on request (manual mode). names = None means all. Return the results."""
        if not self.lock.acquire(timeout=120):
            return [{"container": n, "ok": False, "message": "The helper is busy. Try again."}
                    for n in (names or [])]
        self.state.update(running=True, ok=None, stage="Starting", percent=0, message="Adding monitors.")
        results = []
        try:
            results = add_monitors(names, load_settings(), self._progress)
            done = [r["container"] for r in results if r["ok"]]
            failed = len(results) - len(done)
            self.remove_pending(done)
            self.state.update(
                ok=failed == 0, stage="Done" if failed == 0 else "Failed", percent=100,
                message=f"{len(done)} added" + (f", {failed} failed." if failed else "."),
            )
        except Exception as exc:
            log.error("Manual add failed: %s", exc)
            self.state.update(ok=False, stage="Failed", message=f"Manual add failed: {exc}")
            results = [{"container": n, "ok": False, "message": str(exc)} for n in (names or [])] or [
                {"container": "", "ok": False, "message": str(exc)}]
        finally:
            self._finish()
        return results
