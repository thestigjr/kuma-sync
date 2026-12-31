# kuma-sync

A small Docker container for Unraid. It shows each Docker container with the monitor that it has in [Uptime Kuma](https://github.com/louislam/uptime-kuma), and it adds or changes the monitor when you select a button. The monitor can check the web page or the TCP port of the service, or only the container. Settings are in a web page.

**Status: v0.7.0. Not tested on many setups. The helper changes a monitor only when you select a button.**

## What it does

- Reads the container list from the Docker socket (read-only).
- Scans the containers and the monitors, and lists each container with its monitor. The helper adds, replaces, or changes a monitor only when you select a button.
- Checks the service, not only the container (the check **Address**). A container can run while the service in it does not work. See *Container or address*.
- Optional: puts each monitor in a group. The groups come from your [Folder View 3](https://github.com/nicandr0/folder.view3) folders.
- Optional: gives each new monitor tags, the default notifications, and a name format.
- Skips the containers that you exclude. The helper monitors its own container too, so that Uptime Kuma sends an alert if the helper stops.
- **Add your Uptime Kuma container to the excluded containers.** A monitor in Uptime Kuma cannot report that Uptime Kuma itself stopped.
- Changes or replaces only the monitors that it created. It marks them with a description that starts with `Managed by kuma-sync`. Do not change this description.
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
8. Select **Scan now**. The card **Containers** lists each container with its monitor.
9. For each container, select **Container** or **Address**. The helper adds the monitor at once.

Do not use `localhost` in `KUMA_URL`. Use the IP address of your server.

## Update

1. Push your changes to the `main` branch. The GitHub Actions workflow builds a new image.
2. Wait for a green check mark in the **Actions** tab.
3. In the Unraid **Docker** tab, select **Check for Updates**. Select **update ready** (or **apply update**) for `kuma-sync`.

**Update to version 0.7.0:** The two cards for the containers are now one card, **Containers**. Each container has a toggle with the buttons **Container** and **Address**. The blue button is the type of the monitor that the container has in Uptime Kuma now. When you select the other button, the helper changes the monitor. The helper does not save a choice any more: the monitor is the only truth. Choices that you saved in 0.5 or 0.6 are ignored. Nothing changes until you select a button.

**Update to version 0.6.0:** The modes are gone. The helper only scans. It adds, replaces, or changes a monitor only when you select a button. **If you used Automatic mode, the helper does not add monitors by itself any more.** The helper also does not move monitors to groups, and does not delete the monitors of removed containers. The settings **Mode** and **Delete monitors of removed containers**, and the variables `MODE`, `DRY_RUN`, and `REMOVE_MISSING`, are not used any more.

**Update from version 0.4.0 or older:** The setting **Monitor type** is gone, and the variable `MONITOR_TYPE` is not used any more. Your existing monitors stay. Each container shows the type of its monitor.

Your saved settings stay. They are in the `/config` folder. Old settings that are not used any more are ignored.

## How it works

- The helper scans at each scan interval, and when you select **Scan now**. A scan changes nothing.
- The card **Containers** has one row for each container, with the time of the last scan. If folder groups are on, the rows are under their group.
- Each row shows:
  - a check box,
  - the monitor that the container has in Uptime Kuma now (for example, "Monitor: web page http://192.168.1.50:8081/"), or "No monitor yet",
  - the address that the container has (web page or TCP port), or the reason why it has none,
  - the buttons **Container** and **Address**, and **Exclude**.
- The blue button is the type of the monitor that exists now. With no monitor, no button is blue.
- Select the other button to change the monitor. Select a button of a container with no monitor to add the monitor.
- **Exclude** adds the container to the excluded containers, so that it does not return.
- Before each change, the helper checks again that the container still exists and the monitor is still there.
- The helper does not move monitors, and does not delete the monitors of removed containers. Do this in Uptime Kuma.
- To use other values for one container, change the monitor in Uptime Kuma after the add.

## Container or address

Each container has one of two monitor types. You choose it with the buttons in the card **Containers**.

| Check | What the monitor checks |
| --- | --- |
| **Container** | Only that the container runs. |
| **Address** | That the service answers. See below. |

For the check **Address**, the helper uses the first item in this list that it finds:

1. Your **custom address** for the container.
2. The **WebUI address** of the container in Unraid (the label `net.unraid.docker.webui`). The helper puts in the server IP and the published port. The result is an *HTTP(s)* monitor.
3. The **first published TCP port** (lowest container port). The result is a *TCP Port* monitor. This is for databases and other services with no web page.
4. The **container**. The result is a *Docker Container* monitor. The card shows "No address found" and the reason.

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

### The buttons

**One container.** Select a button. If the change replaces a monitor, the page asks you first, because the history of the old monitor is lost. A change from "no monitor" to a monitor, and a change of the address, do not ask.

**Many containers.** Select the check boxes (or **Select all**). Then select **Container** or **Address** next to **Set the selected containers**. The page asks once if one of the changes replaces a monitor. The status line under the card shows how many monitors changed, which changes failed, and which containers the helper skipped, with the reason.

- A custom address for the container is used when you select **Address**.
- **Address** is off for a container that has no address. The row shows the reason.
- If you made the monitor yourself, both buttons are off. The row says so. Change the monitor in Uptime Kuma. The helper never changes a monitor that it did not create.
- If the address of the container changed (for example, a new port), the row says so. Select **Address** to change the monitor. The history stays if only the address changes.
- The helper saves no choice. The monitor in Uptime Kuma is the only truth.

**Changes to existing monitors.** The helper changes only monitors that it created.

- If the type changes (for example, from Docker Container to HTTP), the helper adds the new monitor and then deletes the old one. **The history of the old monitor is lost.** Changes that you made in the old monitor are lost too. The new monitor gets the current settings. A paused monitor stays paused.
- If only the address changes, the helper changes the monitor. The history stays. An address that you change in Uptime Kuma goes back to the address of the helper. Use a custom address instead.
- If you already made a web page or port monitor for the same address, the row shows it as the monitor of the container, and the helper does not change it.
- If you made a Docker Container monitor yourself, the row shows it, and the helper does not change it.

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

**Web page settings** (saved in `/config/settings.json`). The page has two sections with settings. Each section has its own **Save** button. A save in one section does not change the other section. The buttons in the card **Containers** change monitors, not settings.

*kuma-sync settings: how the helper works*

| Setting | Default | Meaning |
| --- | --- | --- |
| Scan interval | 300 s | Time between two scans. A scan changes nothing. |
| Excluded containers | none | Container names to skip. Add your Uptime Kuma container here (for example `UptimeKuma`). |
| Stopped containers | off | Also monitor stopped containers. |

*Uptime Kuma monitor settings: what the helper gives to the monitors that it creates*

| Setting | Default | Meaning |
| --- | --- | --- |
| Server IP | IP address in `KUMA_URL` | LAN address of your server. Used for the check **Address**. Empty if `KUMA_URL` has a name. |
| Custom addresses | none | One line for each container: `name = address`. |
| Name format | `{name}` | The friendly name. `{name}` = container name. `{Name}` = container name with a capital first letter. You can add text, for example `Docker - {Name}`. |
| Heartbeat interval | 60 s | Check interval. Minimum 20. |
| Retries | 1 | Failed checks before the monitor is down. |
| Heartbeat retry interval | 60 s | Time between the retries. Minimum 20. |
| Resend notification | 0 (off) | Resend after X consecutive down checks. |
| Default notifications | on | Use the notifications that are marked Default in Uptime Kuma. |
| Tags | none | Tag names, separated by commas. The helper creates a tag that does not exist (gray). |
| Folder groups | off | Make groups from Folder View 3 folders. A new monitor goes into its group when you add it. The helper does not move monitors that exist. |
| Group for containers in no folder | empty | Optional. Empty = no group. |

These settings apply only to monitors that the helper creates from now on. Existing monitors do not change. The server IP and the custom addresses are used when you change a monitor.

**Notifications.** The "Default" mark in Uptime Kuma applies, as far as we know, only to monitors that you create in the Uptime Kuma form. A monitor that this helper creates has no notifications unless this setting is on. The helper reads the list of Default notifications from Uptime Kuma at each sync.

The variables `SYNC_INTERVAL`, `INCLUDE_STOPPED`, `EXCLUDE`, `NAME_FORMAT`, `MONITOR_INTERVAL`, `MONITOR_RETRIES`, `RETRY_INTERVAL`, `RESEND_INTERVAL`, `USE_DEFAULT_NOTIFICATIONS`, `FOLDER_GROUPS`, `UNGROUPED_GROUP`, `TAGS`, and `SERVER_IP` give the first defaults. After you save on the web page, the saved values are used.

## Sections and log

- Each section of the web page (Status, kuma-sync settings, Uptime Kuma monitor settings, Containers, Log) opens and closes when you select its title. On the first visit, Status and Containers are open.
- The page remembers which sections are open in your browser. It keeps nothing on the server. If your browser blocks this, the page uses the first state.
- A closed section keeps working. The log keeps updating, and the list of containers keeps its data.
- **Download log** (in the section Log) saves a text file, `kuma-sync-log-<date>-<time>.txt`. The helper keeps the last 300 lines in memory, and the page shows the last 100. The helper loses the lines when the container restarts. The log has no passwords: the helper never writes `KUMA_PASSWORD` or `UI_PASSWORD`, and web addresses in the log have no password and no query string. Do not put a password in a custom address.

## Progress bar

When you select **Scan now**, when a timed scan starts, or when you add monitors, a bar shows the stage and a percentage: reading Docker, connecting to Uptime Kuma, and adding monitors. The percentage is by stage and by the number of actions. It is not a time estimate. The bar stays for a short time after a sync ends. If a sync fails, the bar turns red and shows the error.

## Folder groups

- The helper reads `docker.json` from the Folder View 3 folder (mounted read-only at `/folderview`).
- Each folder becomes a group in Uptime Kuma. The helper creates the group if it does not exist. A group with the same name that already exists is reused.
- A container in more than one folder goes to the first folder.
- A container that is in no folder list but matches the `regex` of a folder goes to that folder. **The regex function is not tested on a real server.**
- If you move a container to another folder, the helper does not move its monitor that exists. A new monitor goes into the group of the folder.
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
| The list of containers is empty | Select **Scan now**. Check that the containers are running (or turn on stopped containers), and that they are not in the excluded containers. |
| A web page monitor is down, but the page opens in your browser | Open the monitor in Uptime Kuma and read the error. Then set a custom address for the container. |
| `port ... is not published` in the log | The container has no open port for its WebUI address. Set a custom address. |
| A container has the wrong monitor type (container, web page, or port) | Select the other button in the row of the container. |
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
