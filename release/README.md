# JARVIS Windows release workflow

Milestone 20 provides a deterministic, hash-verified Windows release archive
and an explicit local lifecycle: fresh install, upgrade with automatic rollback
backup, rollback, and user-data-preserving uninstall. It does not download or
run an installer silently.

## Build and verify

Run `python scripts/package_windows.py`. The command validates the source
allowlist, packages the UI, FFmpeg assets, hand landmark model, and Piper voice
model, then prints the archive SHA-256. Keep that digest beside the archive so a
recipient can verify it came from the expected source.

The ZIP is reproducible when the source tree and `SOURCE_DATE_EPOCH` are the
same. The package manifest records a SHA-256 and size for every member. Secrets,
OAuth tokens, databases, logs, settings, backups, caches, the development venv,
and Git metadata are excluded.

## Install, upgrade, rollback, and uninstall

Use `python scripts/install_release.py install --package <zip> --root <folder>`.
The command shows the verified version and permission impact before changing
the target. An upgrade must be newer than the installed version, preserves
unowned/user-data files, and creates a verified rollback archive first.

Use `python scripts/install_release.py rollback --root <folder>` to restore the
newest rollback. Use `python scripts/install_release.py uninstall --root
<folder>` for a clean code uninstall that preserves user data, or add
`--purge-user-data` only when deletion of known JARVIS data is intended.

## First run and Windows Startup

The source archive does not bundle a Python runtime or third-party wheels.
Before first run, install Python 3.10 or newer and the packages in
`requirements.txt` into `venv`, or provide a system Python with those packages.
`start_jarvis.vbs` tries `Jarvis.exe`, the local venv, the Windows Python
launcher, and system `pythonw.exe` in that order.

Run `python scripts/configure_jarvis.py --install-root <folder>` to write `.env`
without echoing the API key. Run `python scripts/health_check.py --source
<folder>` before enabling Startup. Enable or disable the owned, reversible
Startup entry with `python scripts/install_startup.py --install-root <folder>`
or the same command with `--disable`.

## Backup and recovery

Create a secret-free backup with `python scripts/backup_data.py create --root
<folder> --archive <backup.zip>`. Restore it with `python
scripts/backup_data.py restore --root <folder> --archive <backup.zip>`; existing
files require explicit `--overwrite`. Diagnostic exports remain available from
the Milestone 19 diagnostics tool.

After repeated unclean exits, JARVIS enters safe mode and pauses optional feeds.
A clean UI exit resets the crash counter. See `RELEASE_NOTES.md` for hardware,
code-signing, and distribution validation still required before public release.
