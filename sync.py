"""kuma-sync core: settings, Folder View reading, and the sync worker.

Adds an Uptime Kuma monitor for each Docker container that has no monitor.
The monitor checks the service in the container (web page or TCP port) or
only the container. Target: Uptime Kuma 1.23.x.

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
  UNGROUPED_GROUP, TAGS, MONITOR_TYPE (service, docker), SERVER_IP

The check of one container (address or container) is set in the web page.
It is saved in settings.json under "overrides".
"""

import json
import logging
import os
import re
import sys
import threading
import time
from collections import deque
from ipaddress import ip_address
from urllib.parse import urlsplit

import docker
from uptime_kuma_api import MonitorType, UptimeKumaApi

__version__ = "0.5.0"

# The helper writes this text in the description of each monitor and group
# that it creates. The helper moves or deletes only items with this text.
MARKER = "Managed by kuma-sync"
TAG_COLOR = "#4B5563"  # Color of the tags that the helper creates.
MODES = ("auto", "manual", "dry_run")

# service = check the web page or the TCP port. docker = check only the container.
MONITOR_TYPES = ("service", "docker")
# The choice of the user for one container. Without a choice, the monitor type decides (auto).
OVERRIDE_VALUES = ("address", "container")
_CONTAINER_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,254}")
MAX_OVERRIDES = 1000
WEBUI_LABEL = "net.unraid.docker.webui"  # Unraid keeps the WebUI address in this label.
# A login page can answer with 401 or 403. The service works, so this is "up".
ACCEPTED_CODES = ["200-299", "401", "403"]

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


def _is_ip(host):
    try:
        ip_address(host)
        return True
    except ValueError:
        return False


def default_server_ip():
    """SERVER_IP, or the IP address in KUMA_URL. Empty if KUMA_URL has a name."""
    value = os.environ.get("SERVER_IP", "").strip()
    if value:
        return value
    try:
        host = urlsplit(KUMA_URL).hostname or ""
    except ValueError:
        return ""
    return host if _is_ip(host) and ":" not in host and not ip_address(host).is_loopback else ""


def parse_address(text):
    """Turn an address into a target. Raise ValueError if the address is not valid.

    http://... or https://...  web page
    tcp://host:port            TCP port
    docker                     only the container
    """
    text = text.strip()
    if text.lower() == "docker":
        return {"kind": "docker"}
    if re.search(r"\s", text):
        raise ValueError("the address has a space")
    parts = urlsplit(text)
    port = parts.port  # Raises ValueError if the port is not valid.
    if not parts.hostname:
        raise ValueError("use http://, https://, tcp://host:port, or docker")
    if parts.scheme in ("http", "https"):
        return {"kind": "http", "url": text}
    if parts.scheme == "tcp" and port:
        return {"kind": "port", "hostname": parts.hostname, "port": port}
    raise ValueError("use http://, https://, tcp://host:port, or docker")


def parse_custom_addresses(value):
    """Turn "name = address" lines (or a dict) into a dict. Return (dict, errors)."""
    if isinstance(value, dict):
        pairs = [(str(k), str(v)) for k, v in value.items()]
    else:
        pairs = []
        for line in str(value or "").splitlines():
            if line.strip():
                name, _, address = line.partition("=")
                pairs.append((name, address))
    result, errors = {}, []
    for name, address in pairs:
        name, address = name.strip(), address.strip()
        try:
            if not name or not address:
                raise ValueError("use one line for each container: name = address")
            if name in result:
                raise ValueError("the container is in the list two times")
            parse_address(address)
            result[name] = address
        except ValueError as exc:
            errors.append(f'custom_addresses: "{name or address}": {exc}.')
    return result, errors


def env_defaults():
    mode = os.environ.get("MODE", "").strip().lower()
    if mode not in MODES:
        # Safe default: change nothing. DRY_RUN=false gives the automatic mode.
        mode = "dry_run" if _env_bool("DRY_RUN", True) else "auto"
    monitor_type = os.environ.get("MONITOR_TYPE", "").strip().lower()
    if monitor_type not in MONITOR_TYPES:
        # Safe default: an update of the helper must not replace monitors by itself.
        monitor_type = "docker"
    return {
        # kuma-sync settings
        "mode": mode,
        "sync_interval": _env_int("SYNC_INTERVAL", 300),
        "exclude": parse_list(os.environ.get("EXCLUDE", "")),
        "include_stopped": _env_bool("INCLUDE_STOPPED", False),
        "remove_missing": _env_bool("REMOVE_MISSING", False),
        # Uptime Kuma monitor settings
        "monitor_type": monitor_type,
        "server_ip": default_server_ip(),
        "custom_addresses": {},
        "overrides": {},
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


def clean_overrides(value):
    """Check the choices for single containers. Return (dict, errors).

    A choice "auto" (or an empty one) is not saved: no entry means auto.
    """
    if not isinstance(value, dict):
        return {}, ["overrides must be a list of container names with a choice."]
    result, errors = {}, []
    if len(value) > MAX_OVERRIDES:
        return {}, [f"overrides: use {MAX_OVERRIDES} containers or fewer."]
    for name, choice in value.items():
        name, choice = str(name).strip(), str(choice).strip().lower()
        if not _CONTAINER_NAME.fullmatch(name):
            errors.append(f'overrides: "{name[:60]}" is not a container name.')
        elif choice in OVERRIDE_VALUES:
            result[name] = choice
        elif choice not in ("", "auto"):
            errors.append(f'overrides: "{name}": the choice must be auto, address, or container.')
    return result, errors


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
    if "monitor_type" in raw:
        if raw["monitor_type"] in MONITOR_TYPES:
            settings["monitor_type"] = raw["monitor_type"]
        else:
            errors.append("monitor_type must be service or docker.")
    if "server_ip" in raw:
        host = str(raw["server_ip"]).strip()
        if host and not re.fullmatch(r"[A-Za-z0-9]([A-Za-z0-9.-]{0,252}[A-Za-z0-9])?", host):
            errors.append("server_ip must be an IP address or a host name, without http:// and without a port.")
        elif host.lower() == "localhost" or host.startswith("127."):
            errors.append("server_ip must be the LAN address of the server, not localhost.")
        else:
            settings["server_ip"] = host
    if "custom_addresses" in raw:
        custom, custom_errors = parse_custom_addresses(raw["custom_addresses"])
        errors.extend(custom_errors)
        if not custom_errors:
            settings["custom_addresses"] = custom
    if "overrides" in raw:
        overrides, override_errors = clean_overrides(raw["overrides"])
        errors.extend(override_errors)
        if not override_errors:
            settings["overrides"] = overrides
    if "monitor_type" in raw and settings["monitor_type"] == "service" and not settings["server_ip"]:
        errors.append("server_ip is required for the monitor type Service.")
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


# ------------------------------------------------- address of the service

def published_ports(attrs):
    """Return {(container port, protocol): host port}. This works for stopped containers too."""
    result = {}
    live = (attrs.get("NetworkSettings") or {}).get("Ports") or {}
    configured = (attrs.get("HostConfig") or {}).get("PortBindings") or {}
    for source in (live, configured):
        for key, bindings in source.items():
            number, _, protocol = key.partition("/")
            for b in bindings or []:
                host_ip, host_port = b.get("HostIp") or "", b.get("HostPort") or ""
                # A port on 127.0.0.1 cannot be reached from Uptime Kuma.
                if number.isdigit() and host_port.isdigit() and not host_ip.startswith("127."):
                    result.setdefault((int(number), protocol or "tcp"), int(host_port))
    return result


def _docker_fallback(reason):
    """A Docker monitor, because the address is not known. certain = False: never replace
    a web page or port monitor with this."""
    return {"kind": "docker", "certain": False, "note": reason, "source": "fallback"}


def find_target(name, attrs, settings):
    """Decide what the monitor of one container checks.

    1. The choice of the user for this container (override): container, or address.
    2. Without a choice, the monitor type: Docker container, or Service.
    The check of the address uses: custom address, WebUI address of Unraid,
    first published TCP port, container.
    "source" tells why the helper chose this check.
    """
    override = settings["overrides"].get(name)
    if override == "container":
        return {"kind": "docker", "certain": True, "source": "override"}
    if override != "address" and settings["monitor_type"] != "service":
        return {"kind": "docker", "certain": True, "source": "type"}
    custom = settings["custom_addresses"].get(name)
    if custom:
        return dict(parse_address(custom), certain=True, source="custom")
    return service_target(attrs, settings)


def service_target(attrs, settings):
    """The address of the service in a container: WebUI address of Unraid, or first published
    TCP port. If no address is known, the check is the container (certain = False)."""
    server = settings["server_ip"]
    ports = published_ports(attrs)
    host_mode = (attrs.get("HostConfig") or {}).get("NetworkMode") == "host"
    label = (((attrs.get("Config") or {}).get("Labels") or {}).get(WEBUI_LABEL) or "").strip()
    if label:
        missing = []

        def port_of(match):
            number = int(match.group(1))
            if host_mode:
                return str(number)
            if (number, "tcp") in ports:
                return str(ports[(number, "tcp")])
            # Some templates have the host port here, not the container port.
            if number in {h for (_, proto), h in ports.items() if proto == "tcp"}:
                return str(number)
            missing.append(number)
            return str(number)

        url = re.sub(r"\[PORT:(\d+)\]", port_of, label)
        if "[IP]" in url and not server:
            return _docker_fallback("the server IP is not set")
        url = url.replace("[IP]", server)
        if missing:
            return _docker_fallback(f"port {missing[0]} of the WebUI address is not published")
        try:
            target = parse_address(url)
        except ValueError:
            target = None
        if not target or target["kind"] != "http":
            return _docker_fallback("the WebUI address of Unraid is not valid")
        return dict(target, certain=True, source="label")

    tcp = sorted((c, h) for (c, proto), h in ports.items() if proto == "tcp")
    if tcp:
        if not server:
            return _docker_fallback("the server IP is not set")
        return {"kind": "port", "hostname": server, "port": tcp[0][1], "certain": True, "source": "port"}
    return {"kind": "docker", "certain": False, "source": "none"}


def describe_target(target):
    """Short text for the log and the web page. It never shows a password or a query string."""
    if target["kind"] == "http":
        parts = urlsplit(target["url"])
        return f"web page {parts.scheme}://{parts.netloc.rpartition('@')[2]}{parts.path}"
    if target["kind"] == "port":
        return f"TCP port {target['hostname']}:{target['port']}"
    return "Docker container"


KIND_LABELS = {"http": "web page", "port": "TCP port", "docker": "container"}


def target_reason(target):
    """Why the helper chose this check. Short text for the web page."""
    source = target.get("source")
    if source == "override":
        return "You chose the container check."
    if source == "type":
        return "The monitor type is Docker container."
    if source == "custom":
        return "Custom address."
    if source == "label":
        return "Unraid WebUI address."
    if source == "port":
        return "First published TCP port."
    if source == "fallback":
        return f"No address found: {target.get('note')}."
    return "No address found: the container has no published port."


def plan(settings):
    """For the web page: what each container is checked by, and why.

    The list has the containers that the helper monitors. It reads Docker only.
    "address" is the address that the container has, if the check is the container.
    """
    client = docker.from_env()
    try:
        containers = client.containers.list(all=True)
    finally:
        client.close()
    wanted = select_containers(containers, settings)
    address_settings = dict(settings, monitor_type="service", overrides={})
    rows = []
    for c in sorted(containers, key=lambda c: c.name.lower()):
        if c.name not in wanted:
            continue
        target = find_target(c.name, c.attrs, settings)
        row = {
            "container": c.name,
            "running": c.status == "running",
            "override": settings["overrides"].get(c.name, "auto"),
            "kind": target["kind"],
            "kind_label": KIND_LABELS[target["kind"]],
            "checks": describe_target(target),
            "reason": target_reason(target),
            "other": "",
        }
        if target["kind"] == "docker" and target.get("source") in ("override", "type"):
            address = find_target(c.name, c.attrs, address_settings)
            row["other"] = (f"Address available: {describe_target(address)}." if address["kind"] != "docker"
                            else target_reason(address))
        rows.append(row)
    return rows


def target_fields(target, interval):
    """The monitor fields in Uptime Kuma that hold the address."""
    if target["kind"] == "http":
        host = urlsplit(target["url"]).hostname
        return {
            "url": target["url"],
            "accepted_statuscodes": list(ACCEPTED_CODES),
            # A certificate cannot be correct for a LAN address or a container name.
            "ignoreTls": _is_ip(host) or "." not in host,
            # 80 % of the interval, at most 48 s.
            "timeout": min(48, int(interval * 0.8)),
        }
    if target["kind"] == "port":
        return {"hostname": target["hostname"], "port": target["port"]}
    return {}


KIND_TYPES = {"http": MonitorType.HTTP, "port": MonitorType.PORT, "docker": MonitorType.DOCKER}

_logged_once = set()


def log_once(message):
    """Write a line one time, not at each sync."""
    if message not in _logged_once:
        _logged_once.add(message)
        log.info("%s", message)


# ------------------------------------------------------------------- sync

_SERVICE_MARKER = re.compile(re.escape(MARKER) + r" \(host (\d+), container ([^)]+)\)")


def service_marker(host_id, container):
    """A web page or port monitor has no container field, so the description keeps the container."""
    return f"{MARKER} (host {host_id}, container {container})"


def is_managed(monitor):
    text = monitor.get("description") or ""
    return text == MARKER or _SERVICE_MARKER.fullmatch(text) is not None


def monitor_key(monitor, server):
    """A key to find two monitors for the same service. None for other monitor types."""
    try:
        if monitor["type"] == MonitorType.PORT:
            return (str(monitor["hostname"]).lower(), int(monitor["port"]))
        if monitor["type"] in (MonitorType.HTTP, MonitorType.KEYWORD, MonitorType.JSON_QUERY):
            parts = urlsplit(monitor["url"])
            host = (parts.hostname or "").lower()
            if host == server.lower():  # One port of the server is one container.
                return (host, parts.port or (443 if parts.scheme == "https" else 80))
            return (parts.scheme, host, parts.port, parts.path.rstrip("/"), parts.query)
    except (KeyError, TypeError, ValueError, AttributeError):
        pass
    return None


def select_containers(containers, settings):
    """Return the set of container names that need a monitor.

    The helper monitors its own container too: if the helper stops, Uptime Kuma
    sends an alert. Exclude the Uptime Kuma container: it cannot report its own stop.
    """
    wanted = set()
    for c in containers:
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
        self.summary = {"added": 0, "replaced": 0, "updated": 0,
                        "moved": 0, "deleted": 0, "groups": 0}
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
        self.wanted = select_containers(containers, self.s)
        self.all_names = {c.name for c in containers}
        self.status = {c.name: c.status for c in containers}
        self.targets = {
            c.name: find_target(c.name, c.attrs, self.s) for c in containers if c.name in self.wanted
        }
        for name in sorted(self.targets):
            note = self.targets[name].get("note")
            if note:
                log_once(f'Container "{name}": {note}. A new monitor checks only the container. '
                         "To check the service, set a custom address.")
        if self.s["monitor_type"] == "service":
            for name in sorted(set(self.s["custom_addresses"]) - self.all_names):
                log_once(f'Custom address: there is no container with the name "{name}".')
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
            self.find_existing(monitors)
            self.notification_ids = []
            if self.s["use_default_notifications"]:
                self.notification_ids = [n["id"] for n in api.get_notifications() if n.get("isDefault")]
            self.tag_ids = {t["name"]: t["id"] for t in api.get_tags()} if self.s["tags"] else {}
        except Exception:
            self.close()
            raise
        self.report("Connecting to Uptime Kuma", 25)

    def find_existing(self, monitors):
        """Find the monitors of each container.

        self.managed   {container: [monitors that the helper created]}
        self.existing  {container: the monitor that counts}. A monitor of the helper goes first.
        """
        self.managed, user_made, by_key = {}, {}, {}
        for m in monitors:
            match = _SERVICE_MARKER.fullmatch(m.get("description") or "")
            if match and m["type"] in (MonitorType.HTTP, MonitorType.PORT):
                if int(match.group(1)) == self.host_id:
                    self.managed.setdefault(match.group(2), []).append(m)
            elif m["type"] == MonitorType.DOCKER:
                if m.get("docker_host") == self.host_id:
                    side = self.managed if is_managed(m) else user_made
                    side.setdefault(m["docker_container"], []).append(m)
            else:
                key = monitor_key(m, self.s["server_ip"])
                if key:
                    by_key.setdefault(key, m)
        for container, target in self.targets.items():
            if target["kind"] == "docker" or container in self.managed:
                continue
            key = monitor_key(dict(target, type=KIND_TYPES[target["kind"]]), self.s["server_ip"])
            if key in by_key:
                user_made.setdefault(container, []).insert(0, by_key[key])
            elif container in user_made:
                log_once(f'Container "{container}" has a Docker monitor that you made. The helper does not '
                         "change it. To get a web page or port monitor, delete it in Uptime Kuma.")
        self.existing = {c: ms[0] for c, ms in user_made.items()}
        for container, ms in self.managed.items():
            target = self.targets.get(container)
            right = [m for m in ms if target and m["type"] == KIND_TYPES[target["kind"]]]
            self.existing[container] = (right or ms)[0]

    def wrong_type(self, container):
        """The monitors of the helper that have another type than the container needs."""
        right_type = KIND_TYPES[self.targets[container]["kind"]]
        return [m for m in self.managed.get(container, []) if m["type"] != right_type]

    def needed_action(self, container):
        """Return "add", "replace" (other monitor type), "update" (other address), or None."""
        if container not in self.existing:
            return "add"
        m, target = self.existing[container], self.targets[container]
        if not is_managed(m):
            return None
        if m["type"] != KIND_TYPES[target["kind"]]:
            return "replace" if target["certain"] else None
        if target["certain"] and self.wrong_type(container):
            return "replace"  # An earlier replace did not complete. The old monitor is still there.
        if target["kind"] == "http" and m.get("url") != target["url"]:
            return "update"
        if target["kind"] == "port" and (m.get("hostname"), m.get("port")) != (target["hostname"], target["port"]):
            return "update"
        return None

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

    def create_monitor(self, container, old=None):
        """Add (or, in a dry run, only log) the monitor of one container.

        old is the monitor that the new one replaces. The new one keeps its group (if no
        folder gives a group) and its pause.
        """
        target = self.targets[container]
        checks = describe_target(target)
        gname = self.desired_name(container)
        gid = self.ensure_group(gname)
        if old and not gname and not (self.s["folder_groups"] and old.get("parent") in self.managed_groups):
            gid = old.get("parent")
        name = format_name(self.s["name_format"], container)
        where = f' in group "{gname}"' if gname else ""
        tag_ids = self.ensure_tags()
        if self.dry:
            log.info('[dry run] Would add monitor "%s" for container "%s"%s (%s).', name, container, where, checks)
            return
        kwargs = dict(
            type=KIND_TYPES[target["kind"]],
            name=name,
            interval=self.s["monitor_interval"],
            maxretries=self.s["monitor_retries"],
            retryInterval=self.s["retry_interval"],
            resendInterval=self.s["resend_interval"],
            **target_fields(target, self.s["monitor_interval"]),
        )
        if target["kind"] == "docker":
            kwargs.update(docker_container=container, docker_host=self.host_id, description=MARKER)
        else:
            kwargs["description"] = service_marker(self.host_id, container)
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
        if old and old.get("active") in (False, 0):
            self.api.pause_monitor(monitor_id)
        new = dict(kwargs, id=monitor_id, parent=gid)
        self.existing[container] = new
        self.managed.setdefault(container, []).append(new)
        log.info('Added monitor "%s" for container "%s"%s (%s).', name, container, where, checks)

    def replace_monitor(self, container):
        """Change the monitor type: add the new monitor first, then delete the old one."""
        target = self.targets[container]
        if self.dry:
            log.info('[dry run] Would replace the monitor of container "%s". New check: %s.',
                     container, describe_target(target))
            return
        if self.existing[container]["type"] != KIND_TYPES[target["kind"]]:
            self.create_monitor(container, old=self.existing[container])
        for m in self.wrong_type(container):
            self.api.delete_monitor(m["id"])
            self.managed[container].remove(m)
            log.info('Deleted the old monitor of container "%s".', container)

    def update_monitor(self, container):
        """Change the address of a web page or port monitor. The history stays."""
        target, m = self.targets[container], self.existing[container]
        if self.dry:
            log.info('[dry run] Would change the address for container "%s" to %s.', container, describe_target(target))
            return
        fields = target_fields(target, m.get("interval") or self.s["monitor_interval"])
        fields.pop("accepted_statuscodes", None)  # Keep the values that the user can have changed.
        fields.pop("timeout", None)
        self.api.edit_monitor(m["id"], **fields)
        m.update(fields)
        log.info('Changed the address for container "%s" to %s.', container, describe_target(target))

    def apply(self, container, action):
        """Do one action and count it."""
        if action == "add":
            self.create_monitor(container)
            self.summary["added"] += 1
        elif action == "replace":
            self.replace_monitor(container)
            self.summary["replaced"] += 1
        elif action == "update":
            self.update_monitor(container)
            self.summary["updated"] += 1

    def work_list(self):
        """Return [(container, action)] for each container that needs a change."""
        actions = ((c, self.needed_action(c)) for c in sorted(self.wanted))
        return [(c, a) for c, a in actions if a]

    def add_and_change(self):
        todo = self.work_list()
        self.replacing = {c for c, action in todo if action == "replace"}
        self.span("Adding and changing monitors", 25, 60, 0, len(todo))
        for i, (container, action) in enumerate(todo, 1):
            self.apply(container, action)
            self.span("Adding and changing monitors", 25, 60, i, len(todo))

    def move_monitors(self):
        """Move monitors that the helper created to the correct group."""
        candidates = [
            (name, m) for name, m in sorted(self.existing.items())
            if self.s["folder_groups"] and name in self.wanted and is_managed(m)
            # In a dry run, the old monitor is still here. The new one gets the correct group.
            and not (self.dry and name in self.replacing)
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
            (name, m) for name, ms in sorted(self.managed.items()) for m in ms
            if self.s["remove_missing"] and name not in self.all_names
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
        """Manual mode: the containers that need a new or changed monitor. Nothing changes in Uptime Kuma."""
        self.report("Checking monitors", 60)
        items = []
        for container, action in self.work_list():
            items.append({
                "container": container,
                "action": action,
                "checks": describe_target(self.targets[container]),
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
            log.info("Manual mode: %d containers need an action.", len(pending))
        else:
            sy.add_and_change()
            sy.move_monitors()
            sy.delete_monitors()
            if not any(sy.summary.values()):
                log.info("All %d containers have a monitor in the correct place.", len(sy.wanted))
    finally:
        sy.close()
    return dict(sy.summary, pending=pending)


def add_monitors(names, s, progress=None):
    """Manual mode: add, replace, or update the monitors of some containers. names = None means all.

    The helper checks each name again against the live container list.
    Return a list of {"container", "ok", "message"}.
    """
    sy = Syncer(dict(s, mode="auto"), progress)  # A real add, never a dry run.
    sy.read_docker()
    sy.connect()
    results = []
    try:
        todo = [c for c, _ in sy.work_list()] if names is None else list(dict.fromkeys(names))
        sy.span("Adding monitors", 25, 95, 0, len(todo))
        for i, container in enumerate(todo, 1):
            if container not in sy.wanted:
                results.append({"container": container, "ok": False,
                                "message": "Not in the container list (stopped, excluded, or removed)."})
            else:
                try:
                    action = sy.needed_action(container)
                    sy.apply(container, action)
                    message = {"add": "Added.", "replace": "Replaced.", "update": "Address changed."}
                    results.append({"container": container, "ok": True,
                                    "message": message.get(action, "Already has a correct monitor.")})
                except Exception as exc:
                    log.error('Cannot change the monitor for "%s": %s', container, exc)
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
                message = f"Manual mode: {len(summary['pending'])} containers need an action."
            else:
                if self.pending:
                    self._set_pending([])
                message = "{added} added, {replaced} replaced, {updated} updated, {moved} moved, {deleted} deleted, {groups} groups created.".format(**summary)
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
        self.state.update(running=True, ok=None, stage="Starting", percent=0, message="Changing monitors.")
        results = []
        try:
            results = add_monitors(names, load_settings(), self._progress)
            done = [r["container"] for r in results if r["ok"]]
            failed = len(results) - len(done)
            self.remove_pending(done)
            self.state.update(
                ok=failed == 0, stage="Done" if failed == 0 else "Failed", percent=100,
                message=f"{len(done)} completed" + (f", {failed} failed." if failed else "."),
            )
        except Exception as exc:
            log.error("Manual change failed: %s", exc)
            self.state.update(ok=False, stage="Failed", message=f"Manual change failed: {exc}")
            results = [{"container": n, "ok": False, "message": str(exc)} for n in (names or [])] or [
                {"container": "", "ok": False, "message": str(exc)}]
        finally:
            self._finish()
        return results
