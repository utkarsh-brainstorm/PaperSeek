# Backup & Recovery Guide

## Creating Backups
PaperSeek provides one-click consistent backups in **Settings & Backup -> Create Full Backup (ZIP)** (`POST /api/backup`).

This uses SQLite's online `backup()` API to snapshot `paperseek.db` safely even while background processing is active, and packages it together with all managed files in `data/projects/` into `data/backups/paperseek_backup_<timestamp>.zip`.

## Manual Backup
To back up manually:
1. Close PaperSeek (or pause the processing queue).
2. Copy the entire `data/` directory (or `PAPERSEEK_DATA_DIR`):
   - `data/database/paperseek.db`
   - `data/projects/`

## Restoring from Backup
1. Stop PaperSeek.
2. Extract the backup ZIP into your `data/` directory (restoring `database/paperseek.db` and `projects/`).
3. Start PaperSeek — any incomplete jobs from before the backup are automatically recovered and resumed.
