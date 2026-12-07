# kuma-sync

A small Docker container for Unraid. It adds an [Uptime Kuma](https://github.com/louislam/uptime-kuma) "Docker Container" monitor for each Docker container that has no monitor. Settings are in a web page.

**Status: v0.2. Not tested on many setups. Do a dry run first.**

## What it does

- Reads the container list from the Docker socket (read-only).
- Adds a monitor in Uptime Kuma for each container that has none.
- Optional: puts each monitor in a group. The groups come from your [Folder View 3](https://github.com/nicandr0/folder.view3) folders.
- Optional: deletes the monitors of containers that you removed.
- Skips itself. Skips the containers that you exclude.
- Changes, moves, or deletes only the monitors and groups that it created. It marks them with the description `Managed by kuma-sync`.

## Requirements

- Uptime Kuma **1.23.x**. Version 2.x is not supported. The `uptime-kuma-api` library can stop working after an Uptime Kuma update.
- A Docker host that is already added in Uptime Kuma (Settings > Docker Hosts).
- The Docker socket mounted in the Uptime Kuma container.
- An Uptime Kuma user without 2FA.
- Folder groups only: the Folder View 3 plugin.

## Install on Unraid

1. Add this repository as a template repository in the Unraid Docker settings: `https://github.com/thestigjr/kuma-sync`
2. Open the Docker tab. Select **Add Container**. Select `kuma-sync` in the template list.
3. Set `KUMA_URL`, `KUMA_USERNAME`, `KUMA_PASSWORD`, `UI_PASSWORD`. Set `DOCKER_HOST_NAME` if Uptime Kuma has more than one Docker host.
4. Select **Apply**.
5. Open the web page (default port 8585). Log in with `UI_USERNAME` and `UI_PASSWORD`.
6. Read the log. In the first run, `DRY_RUN` is `true`. The log shows what the helper would do and nothing changes.
7. Clear **Dry run** on the web page. Select **Save settings**. Select **Sync now**.

Do not use `localhost` in `KUMA_URL`. Use the IP address of your server.

## Settings

**Container variables** (change them in the Unraid container settings):

| Variable | Meaning |
| --- | --- |
| `KUMA_URL`, `KUMA_USERNAME`, `KUMA_PASSWORD` | Uptime Kuma access. The password is never shown on the web page. |
| `DOCKER_HOST_NAME` | Name of the Docker host in Uptime Kuma. Optional if there is only one. |
| `UI_USERNAME`, `UI_PASSWORD` | Login for the web page. The page does not start if `UI_PASSWORD` is empty. |
| `DRY_RUN` | First default only. See below. |

**Web page settings** (saved in `/config/settings.json`):

| Setting | Default | Meaning |
| --- | --- | --- |
| Sync interval | 300 s | Time between two checks. |
| Monitor interval | 60 s | Check interval of each *new* monitor. |
| Monitor retries | 1 | Failed checks before a *new* monitor is down. |
| Excluded containers | none | Container names to skip. |
| Stopped containers | off | Also monitor stopped containers. |
| Folder groups | off | Make groups from Folder View 3 folders. |
| Group for containers in no folder | empty | Optional. Empty = no group. |
| Delete monitors of removed containers | off | Only monitors that this helper created. |
| Dry run | on | Change nothing. Write to the log what would happen. |

The `DRY_RUN`, `SYNC_INTERVAL`, `MONITOR_INTERVAL`, `MONITOR_RETRIES`, `INCLUDE_STOPPED`, `EXCLUDE`, `FOLDER_GROUPS`, `UNGROUPED_GROUP`, and `REMOVE_MISSING` variables give the first defaults. After you save on the web page, the saved values are used.

## Folder groups

- The helper reads `docker.json` from the Folder View 3 folder (mounted read-only at `/folderview`).
- Each folder becomes a group in Uptime Kuma. The helper creates the group if it does not exist. A group with the same name that already exists is reused.
- A container in more than one folder goes to the first folder.
- A container that is in no folder list but matches the `regex` of a folder goes to that folder. **The regex function is not tested on a real server.**
- If you move a container to another folder, the helper moves its monitor. It moves only monitors that it created.
- The helper never deletes a group.
- If the helper cannot read the Folder View file, it stops the sync and changes nothing.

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
