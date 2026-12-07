# kuma-sync

A small Docker container for Unraid. It adds an [Uptime Kuma](https://github.com/louislam/uptime-kuma) "Docker Container" monitor for each Docker container that has no monitor. Settings are in a web page.

**Status: v0.2.1. Not tested on many setups. Do a dry run first.**

## What it does

- Reads the container list from the Docker socket (read-only).
- Adds a monitor in Uptime Kuma for each container that has none.
- Optional: puts each monitor in a group. The groups come from your [Folder View 3](https://github.com/nicandr0/folder.view3) folders.
- Optional: deletes the monitors of containers that you removed.
- Skips itself. Skips the containers that you exclude.
- Changes, moves, or deletes only the monitors and groups that it created. It marks them with the description `Managed by kuma-sync`.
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
8. In the first run, **Dry run** is on. Select **Sync now**. The log shows what the helper would do and nothing changes.
9. Clear **Dry run** in the *kuma-sync settings* section. Select **Save kuma-sync settings**. Select **Sync now**.

Do not use `localhost` in `KUMA_URL`. Use the IP address of your server.

## Update

1. Push your changes to the `main` branch. The GitHub Actions workflow builds a new image.
2. Wait for a green check mark in the **Actions** tab.
3. In the Unraid **Docker** tab, select **Check for Updates**. Select **update ready** (or **apply update**) for `kuma-sync`.

Your saved settings stay. They are in the `/config` folder.

## Settings

**Container variables** (change them in the Unraid container settings):

| Variable | Meaning |
| --- | --- |
| `KUMA_URL`, `KUMA_USERNAME`, `KUMA_PASSWORD` | Uptime Kuma access. The password is never shown on the web page. |
| `DOCKER_HOST_NAME` | Name of the Docker host in Uptime Kuma. Optional if there is only one. |
| `UI_USERNAME`, `UI_PASSWORD` | Login for the web page. The page does not start if `UI_PASSWORD` is empty. |
| `DRY_RUN` | First default only. See below. |

**Web page settings** (saved in `/config/settings.json`). The page has two sections. Each section has its own **Save** button. A save in one section does not change the other section.

*kuma-sync settings: how the helper works*

| Setting | Default | Meaning |
| --- | --- | --- |
| Sync interval | 300 s | Time between two checks. |
| Excluded containers | none | Container names to skip. |
| Stopped containers | off | Also monitor stopped containers. |
| Delete monitors of removed containers | off | Only monitors that this helper created. |
| Dry run | on | Change nothing. Write to the log what would happen. |

*Uptime Kuma monitor settings: what the helper gives to the monitors that it creates*

| Setting | Default | Meaning |
| --- | --- | --- |
| Monitor interval | 60 s | Check interval of each *new* monitor. Existing monitors do not change. |
| Monitor retries | 1 | Failed checks before a *new* monitor is down. Existing monitors do not change. |
| Folder groups | off | Make groups from Folder View 3 folders. Also moves the monitors that the helper created before. |
| Group for containers in no folder | empty | Optional. Empty = no group. |

The `DRY_RUN`, `SYNC_INTERVAL`, `MONITOR_INTERVAL`, `MONITOR_RETRIES`, `INCLUDE_STOPPED`, `EXCLUDE`, `FOLDER_GROUPS`, `UNGROUPED_GROUP`, and `REMOVE_MISSING` variables give the first defaults. After you save on the web page, the saved values are used.

## Progress bar

When you select **Sync now**, or when a timed sync starts, a bar shows the stage and a percentage: reading Docker, connecting to Uptime Kuma, adding monitors, moving monitors, and deleting monitors. The percentage is by stage and by the number of actions. It is not a time estimate. The bar stays for a short time after a sync ends. If a sync fails, the bar turns red and shows the error.

## Folder groups

- The helper reads `docker.json` from the Folder View 3 folder (mounted read-only at `/folderview`).
- Each folder becomes a group in Uptime Kuma. The helper creates the group if it does not exist. A group with the same name that already exists is reused.
- A container in more than one folder goes to the first folder.
- A container that is in no folder list but matches the `regex` of a folder goes to that folder. **The regex function is not tested on a real server.**
- If you move a container to another folder, the helper moves its monitor. It moves only monitors that it created.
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
