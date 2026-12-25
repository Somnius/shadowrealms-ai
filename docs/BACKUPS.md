# Backups

Backups are made by one script, `scripts/sr-backup.sh`, for both installs. The admin panel (Admin → Backups) and the nightly run call the same script. Restoring is only done with the script on the server, never from the panel.

## What a backup holds

One `.tar` file named `sr-<install>-<date>-<time>[-tag].tar`:

| Part | What |
|---|---|
| `db.dump` | the whole database (`pg_dump -Fc`) |
| `chroma.tar.gz` | the memory store (ChromaDB). ChromaDB is paused for the second or two of the copy, so its files can't change halfway |
| `files.tar.gz` | voice clips and chronicle archives (left out with `--no-voice`) |
| `invites.json` | the invite codes |
| `secrets.env` | only with `--with-secrets`: the settings with passwords and keys. The file name then ends in `-secrets`, and the panel never offers it for download |
| `manifest.json` | the app version, the install, the PostgreSQL version and a sha256 of every part |

The spoken-line cache isn't kept: it's made again when needed. On my site a backup is about 20 MB and takes about a second.

They're kept in `~/.local/share/shadowrealms/backups` on the native install and `data/backups` on Docker (`SR_BACKUP_DIR` changes it). Files are readable only by your user.

## The script

```bash
scripts/sr-backup.sh create [--tag TAG] [--no-voice] [--with-secrets]
scripts/sr-backup.sh list
scripts/sr-backup.sh verify NAME          # checks every part against the manifest
scripts/sr-backup.sh restore NAME --yes [--no-pre-backup]
scripts/sr-backup.sh prune [KEEP]         # keeps the newest KEEP nightly backups (default 7)
```

It works on the install `./site.sh` drives (`SR_MODE` in `.env`). On Docker it runs `pg_dump` inside the database container, so the versions always match, and it reads and writes the voice clips and chronicle archives through a short-lived backend container, because those folders belong to the containers' users.

- A second backup can't start while one runs (a lock file). The panel reads the same lock, so it shows a running backup whichever worker answers.
- It checks for free space first and writes to a `.partial` file, renamed only when it's complete.

## Restoring

```bash
scripts/sr-backup.sh verify sr-native-20261221-040012-nightly.tar
scripts/sr-backup.sh restore sr-native-20261221-040012-nightly.tar --yes
```

Restore:
1. checks the sums, that the backup's PostgreSQL major version matches the server, and that it can write where the files go;
2. makes a `pre-restore` backup of what's there now, so a restore can be undone;
3. stops the site;
4. replaces the database (in one transaction: if it fails, the old one stays), ChromaDB and the invite codes, and puts the voice clips and chronicle archives back (files newer than the backup stay on disk);
5. starts the site again.

The site can be running or stopped; if PostgreSQL is down, restore starts it. The database is replaced whole, so a backup from before an upgrade also works: tables the newer version added are dropped, and the backend adds them again, empty, when it starts.

If the database is too damaged for step 2, `--no-pre-backup` skips it. Then there is nothing to go back to, so copy the data folder first.

## From the admin panel

Admin → Backups (site admins only): back up now, the list, download and delete. Each of these goes in the moderation log. On Docker the backend container can't run `pg_dump` in the database container, so there the panel only lists, downloads and deletes; make the backups with the script on the host.

## Nightly

On the native install the backend makes a `-nightly` backup once a day after 04:00 (the server's local time) and keeps the newest 7. If it fails, the error goes in the backend log and the panel, and it tries again an hour later. It runs inside the app, so it needs no cron or systemd, but it only runs while the site is up.

| Setting (`settings.env`) | Default | |
|---|---|---|
| `SR_BACKUP_NIGHTLY` | on | `off` to stop it |
| `SR_BACKUP_HOUR` | 4 | the hour after which it runs |
| `SR_BACKUP_KEEP` | 7 | how many nightly backups to keep |
| `SR_BACKUP_DIR` | see above | where backups go |

Manual backups are kept until you delete them. Copy backups to another disk or machine now and then: a backup on the same disk doesn't help if that disk dies.
