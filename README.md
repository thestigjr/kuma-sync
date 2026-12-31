# kuma-sync

A small Docker container for Unraid. It adds an [Uptime Kuma](https://github.com/louislam/uptime-kuma) monitor for each Docker container that has no monitor. The monitor can check the web page or the TCP port of the service, or only the container. Settings are in a web page.

**Status: v0.5.0. Not tested on many setups. Do a dry run first.**

## What it does

- Reads the container list from the Docker socket (read-only).
- Adds a monitor in Uptime Kuma for each container that has none. This is automatic, or by a button for each container (manual mode).
- Checks the service, not only the container (monitor type **Service**). A container can run while the service in it does not work. See *Monitor types*.
- Lets you choose the check for each container: the container, or its address. See *Checks for each container*.
- Optional: puts each monitor in a group. The groups come from your [Folder View 3](https://github.com/nicandr0/folder.view3) folders.
- Optional: gives each new monitor tags, the default notifications, and a name format.
- Optional: deletes the monitors of containers that you removed.
- Skips the containers that you exclude. The helper monitors its own container too, so that Uptime Kuma sends an alert if the helper stops.
- **Add your Uptime Kuma container to the excluded containers.** A monitor in Uptime Kuma cannot report that Uptime Kuma itself stopped.
- Changes, moves, or deletes only the monitors and groups that it created. It marks them with a description that starts with `Managed by kuma-sync`. Do not change this description.
- Shows a progress bar on the web page while a sync runs.

## Requirements

- Uptime Kuma **1.23.x**. Version 2.x is not supported. The `uptime-kuma-api` library can stop working after an Uptime Kuma update.
- A Docker host that is already added in Uptime Kuma (Settings > Docker Hosts).
- The Docker socket mounted in the Uptime Kuma container.
- An Uptime Kuma user without 2FA.
- Folder groups only: the Folder View 3 plugin.

## Install on Unraid

Unraid 6.10 and newer do not have the "Template repositories" setting. Install the template file by hand:

1. Open the Unraid terminal.
2. Download the template. The file name must start with `my-`, like the templates that Unraid makes for your other containers:

   ```
   wget -O /boot/config/plugins/dockerMan/templates-user/my-kuma-sync.xml https://raw.githubusercontent.com/thestigjr/kuma-sync/main/kuma-sync.xml
   ```

3. Open the **Docker** tab. Select **Add Container**.
4. In the **Select a template** list, select `my-kuma-sync` (under **User templates**).
5. Set `KUMA_URL`, `KUMA_USERNAME`, `KUMA_PASSWORD`, and `UI_PASSWORD`. Set `DOCKER_HOST_NAME` if Uptime Kuma has more than one Docker host.
6. Select **Apply**.
7. Open the web page: `http://<your server IP>:8585`. Log in with `UI_USERNAME` (default `admin`) and `UI_PASSWORD`.
8. In the first run, the mode is **Dry run**. Select **Sync now**. The log shows what the helper would do and nothing changes.
9. In the *kuma-sync settings* section, select **Automatic** or **Manual**. Select **Save kuma-sync settings**.

Do not use `localhost` in `KUMA_URL`. Use the IP address of your server.

## Update

1. Push your changes to the `main` branch. The GitHub Actions workflow builds a new image.
2. Wait for a green check mark in the **Actions** tab.
3. In the Unraid **Docker** tab, select **Check for Updates**. Select **update ready** (or **apply update**) for `kuma-sync`.

**Update from version 0.4.0 to 0.5.0:** Nothing changes until you set a choice for a container. The new card **Checks for each container** shows what each container gets. See *Checks for each container*.

**Update from version 0.3.x to 0.4.0:** The monitor type stays **Docker container** until you change it on the web page. To change it safely:

1. Set the mode to **Dry run**. Save.
2. Set the monitor type to **Service**. Check the **Server IP**. Save.
3. Select **Sync now**. Read the log. It shows the address for each container.
4. Set custom addresses if you need them. Save.
5. Set the mode to **Automatic** or **Manual**. Save.

Your saved settings stay. They are in the `/config` folder. A settings file from version 0.2.x works: the old "dry run" setting becomes the matching mode.

## Modes

| Mode | What the helper does |
| --- | --- |
| **Automatic** | Adds, changes, moves, and deletes by itself, at each sync interval. |
| **Manual** | Only scans. You add or change each monitor with a button. See below. |
| **Dry run** | Changes nothing. Writes to the log what it would do. This is the first default. |

### Manual mode

- The helper scans at each sync interval, and when you select **Scan now**. The card **Containers that need an action** lists the containers that have no monitor, or that need a different one, with the time of the last scan.
- If folder groups are on, the containers are listed under their group.
- Each row shows the monitor name and the settings that the monitor gets. Each row has two buttons:
  - **Add monitor**, **Replace monitor**, or **Change address** does the action in Uptime Kuma. A replace deletes the history of the old monitor. The helper creates the group when it adds the first monitor in it.
  - **Exclude** adds the container to the excluded containers, so that it does not return.
- **Do all** does the action for every container in the list. It shows the number of actions and asks you first.
- Before each action, the helper checks again that the container still exists and still needs the action.
- Manual mode does not move monitors, and does not delete the monitors of removed containers. If you move a container to another Folder View folder, the helper does not move its monitor in this mode.
- To use other values for one container, change the monitor in Uptime Kuma after the add.

## Monitor types

| Type | What the monitor checks |
| --- | --- |
| **Docker container** | Only that the container runs. This is the first default. |
| **Service** | That the service answers. See below. |

For the type **Service**, the helper uses the first item in this list that it finds:

1. Your **custom address** for the container.
2. The **WebUI address** of the container in Unraid (the label `net.unraid.docker.webui`). The helper puts in the server IP and the published port. The result is an *HTTP(s)* monitor.
3. The **first published TCP port** (lowest container port). The result is a *TCP Port* monitor. This is for databases and other services with no web page.
4. The **container**. The result is a *Docker Container* monitor.

**Up and down.** A web page is up if it answers with the code 200 to 299, 401, or 403 (a login page). The monitor follows redirects. All other codes, a timeout, and no connection are down.

**Certificates.** For an IP address or a name without a dot, the monitor ignores certificate errors. For a domain name, the certificate must be valid.

**Custom addresses.** Use one line for each container: `name = address`. The name must be exactly the same as the container name.

```
netdata = http://netdata:19999
my-app = http://192.168.1.50:8080/health
my-database = tcp://192.168.1.50:5432
my-script = docker
```

- The word `docker` means: check only the container.
- A container name in the address (first example) works only if Uptime Kuma is in the same custom Docker network.
- Do not put a password or a token in an address. The helper saves the address as plain text.

## Checks for each container

The card **Checks for each container** is on the web page, below the monitor settings. It shows one line for each container that the helper monitors now. Each line shows:

- the check that the container gets (container, web page, or TCP port),
- the address, if there is one,
- the reason for the choice,
- a menu with three choices.

| Choice | What the helper does |
| --- | --- |
| **Auto** | Follows the monitor type. With **Service**: the first item in the list in *Monitor types*. With **Docker container**: checks the container. |
| **Address** | Checks the web page. If the container has no web address, it checks the first published TCP port. If it has neither, it checks the container. |
| **Container** | Checks only that the container runs. |

Use this for a few containers that must be different. For example, set the monitor type to **Docker container** and set **Address** only for the containers that have a web page. Or set the monitor type to **Service** and set **Container** for a container that has no real service.

- A custom address for the container is used with **Address** and with **Auto** (type **Service**).
- **Container** wins over a custom address.
- The choices are saved in `settings.json` in the `/config` folder. A saved choice for a container that is not in the list stays. Select **Auto** to remove a choice.
- The list reads the Docker containers only. It does not need Uptime Kuma.
- **If a choice changes the check type, the helper replaces the monitor that it created. The history of the old monitor is lost.** In automatic mode, this happens at the next sync. Do a dry run first. In manual mode, the container list shows the change, and you select the button.
- A monitor that you made yourself is not changed.

**Changes to existing monitors.** The helper changes only monitors that it created.

- If the type changes (for example, from Docker Container to HTTP), the helper adds the new monitor and then deletes the old one. **The history of the old monitor is lost.** Changes that you made in the old monitor are lost too. The new monitor gets the current settings. A paused monitor stays paused.
- If only the address changes, the helper changes the monitor. The history stays. An address that you change in Uptime Kuma goes back to the address of the helper. Use a custom address instead.
- If you already made a web page or port monitor for the same address, the helper adds nothing.
- If you made a Docker Container monitor yourself, the helper does not change it, and adds nothing for this container. The log shows this one time.

**Limits**

- A web page can load while a part behind it does not work, for example a database. Use a health address as the custom address if the app has one.
- A container with its own LAN IP address (macvlan or ipvlan, for example `br0`), or in the network of a different container, has no published ports. Set a custom address.
- A WebUI address with a domain name also checks the domain and the route to it.

## Settings

**Container variables** (change them in the Unraid container settings):

| Variable | Meaning |
| --- | --- |
| `KUMA_URL`, `KUMA_USERNAME`, `KUMA_PASSWORD` | Uptime Kuma access. The password is never shown on the web page. |
| `DOCKER_HOST_NAME` | Name of the Docker host in Uptime Kuma. Optional if there is only one. |
| `UI_USERNAME`, `UI_PASSWORD` | Login for the web page. The page does not start if `UI_PASSWORD` is empty. |
| `DRY_RUN` | First default of the mode only. `true` = Dry run. `false` = Automatic. |

**Web page settings** (saved in `/config/settings.json`). The page has two sections. Each section has its own **Save** button. A save in one section does not change the other section.

*kuma-sync settings: how the helper works*

| Setting | Default | Meaning |
| --- | --- | --- |
| Mode | Dry run | Automatic, Manual, or Dry run. |
| Sync interval | 300 s | Time between two checks. |
| Excluded containers | none | Container names to skip. Add your Uptime Kuma container here (for example `UptimeKuma`). |
| Stopped containers | off | Also monitor stopped containers. |
| Delete monitors of removed containers | off | Only monitors that this helper created. Automatic mode only. |

*Uptime Kuma monitor settings: what the helper gives to the monitors that it creates*

| Setting | Default | Meaning |
| --- | --- | --- |
| Monitor type | Docker container | Service or Docker container. See *Monitor types*. |
| Server IP | IP address in `KUMA_URL` | LAN address of your server. Empty if `KUMA_URL` has a name. |
| Custom addresses | none | One line for each container: `name = address`. |
| Checks for each container | Auto | Auto, Address, or Container for each container. See *Checks for each container*. |
| Name format | `{name}` | The friendly name. `{name}` = container name. `{Name}` = container name with a capital first letter. You can add text, for example `Docker - {Name}`. |
| Heartbeat interval | 60 s | Check interval. Minimum 20. |
| Retries | 1 | Failed checks before the monitor is down. |
| Heartbeat retry interval | 60 s | Time between the retries. Minimum 20. |
| Resend notification | 0 (off) | Resend after X consecutive down checks. |
| Default notifications | on | Use the notifications that are marked Default in Uptime Kuma. |
| Tags | none | Tag names, separated by commas. The helper creates a tag that does not exist (gray). |
| Folder groups | off | Make groups from Folder View 3 folders. In Automatic mode, this also moves the monitors that the helper created before. |
| Group for containers in no folder | empty | Optional. Empty = no group. |

These settings apply only to monitors that the helper creates from now on. Existing monitors do not change, except for the monitor type, the server IP, the custom addresses, and the checks for each container.

**Notifications.** The "Default" mark in Uptime Kuma applies, as far as we know, only to monitors that you create in the Uptime Kuma form. A monitor that this helper creates has no notifications unless this setting is on. The helper reads the list of Default notifications from Uptime Kuma at each sync.

The variables `MODE`, `SYNC_INTERVAL`, `INCLUDE_STOPPED`, `EXCLUDE`, `REMOVE_MISSING`, `NAME_FORMAT`, `MONITOR_INTERVAL`, `MONITOR_RETRIES`, `RETRY_INTERVAL`, `RESEND_INTERVAL`, `USE_DEFAULT_NOTIFICATIONS`, `FOLDER_GROUPS`, `UNGROUPED_GROUP`, `TAGS`, `MONITOR_TYPE` (`service` or `docker`), and `SERVER_IP` give the first defaults. After you save on the web page, the saved values are used.

## Progress bar

When you select **Sync now** or **Scan now**, when a timed sync starts, or when you add monitors in manual mode, a bar shows the stage and a percentage: reading Docker, connecting to Uptime Kuma, adding monitors, moving monitors, and deleting monitors. The percentage is by stage and by the number of actions. It is not a time estimate. The bar stays for a short time after a sync ends. If a sync fails, the bar turns red and shows the error.

## Folder groups

- The helper reads `docker.json` from the Folder View 3 folder (mounted read-only at `/folderview`).
- Each folder becomes a group in Uptime Kuma. The helper creates the group if it does not exist. A group with the same name that already exists is reused.
- A container in more than one folder goes to the first folder.
- A container that is in no folder list but matches the `regex` of a folder goes to that folder. **The regex function is not tested on a real server.**
- If you move a container to another folder, the helper moves its monitor (Automatic mode). It moves only monitors that it created.
- The helper never deletes a group.
- If the helper cannot read the Folder View file, it stops the sync and changes nothing.

## Troubleshooting

| Problem | What to do |
| --- | --- |
| `docker pull` shows `denied` | The image package is private or does not exist. Check the **Actions** tab for a green build. Then open GitHub > your profile > **Packages** > `kuma-sync` > **Package settings** and set the visibility to **Public**. |
| The workflow does not start | The `.github` folder is hidden. Many upload tools skip it. Make sure that `.github/workflows/build.yml` is in the repository on the `main` branch. |
| `Error response from daemon: No such container: kuma-sync` in the Apply window | Unraid shows this when it stops an old container that does not exist. Read the lines above it for the real error. |
| `unable to connect` in the log | Check `KUMA_URL`. Do not use `localhost`. |
| `Incorrect username or password` in the log | Check the Uptime Kuma user and password. The user must not have 2FA. |
| `Set DOCKER_HOST_NAME` in the log | Uptime Kuma has more than one Docker host. Set the name of the correct host. |
| The web page does not start | `UI_PASSWORD` is empty. Set it. |
| Manual mode: the list is empty | Select **Scan now**. Check that the containers are running (or turn on stopped containers), and that they are not in the excluded containers. |
| A web page monitor is down, but the page opens in your browser | Open the monitor in Uptime Kuma and read the error. Then set a custom address for the container. |
| `port ... is not published` in the log | The container has no open port for its WebUI address. Set a custom address. |
| A container has the wrong check type (container, web page, or port) | Look at the line for the container in **Checks for each container**. It shows the reason. Change the menu to **Address** or **Container**. |
| A tag or a notification is missing on a new monitor | Read the log. A failed tag does not stop the add, and the log shows a warning. |

## Security

- The web page uses a login, a CSRF check, and a short lock after 5 failed logins. The page uses HTTP, not HTTPS.
- Use the page on your local network only. Do not open the port to the internet.
- The Docker socket gives control of Docker. It is mounted read-only, but the container can still read all container data. Use only images that you trust.
- `KUMA_PASSWORD` is in the container variables, in plain text. Use a separate Uptime Kuma user for this helper if you can.

## Build from source

```
docker build -t kuma-sync:dev .
```

The GitHub Actions workflow builds the image and pushes it to `ghcr.io/thestigjr/kuma-sync` on each push to `main` and on each tag `v*`.

## License

MIT
