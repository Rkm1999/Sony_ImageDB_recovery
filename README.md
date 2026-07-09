# Sony AVF Tools

Experimental still-image database recovery tool for Sony SD cards.

It repairs `AVF_INFO/AVIN0001.BNP` and `AVF_INFO/AVIN0001.INP` after still-image files are added, removed, moved, or restructured on a computer.

## Warning

This tool has only been tested with Sony a5100 and Sony a6300 cameras. Other Sony models may use different `AVF_INFO` layouts.

Back up the SD card before using this tool. At minimum, copy `DCIM` and `AVF_INFO` somewhere safe before running any command with `--write`.

## Supported

- JPG add/remove/move/restructure
- RAW+JPG pair add/remove/move/restructure
- automatic `AVF_INFO` backup before writes
- Windows, macOS, and Linux, when the card is mounted as a normal filesystem drive

## Not Supported

- ARW-only additions
- video database rebuilds
- rebuilding `AVIN0001.INT`
- recovering deleted image file contents

## Requirements

- Python 3.10 or newer
- No third-party Python packages
- The SD card must be mounted as a drive. Camera PTP/MTP mode is not enough.

## Run Without Installing

Linux:

```sh
python3 sony_avf.py verify /run/media/USER/CARD
python3 sony_avf.py recover-plan /run/media/USER/CARD
python3 sony_avf.py recover /run/media/USER/CARD --write
```

macOS:

```sh
python3 sony_avf.py verify /Volumes/CARD
python3 sony_avf.py recover-plan /Volumes/CARD
python3 sony_avf.py recover /Volumes/CARD --write
```

Windows PowerShell:

```powershell
py .\sony_avf.py verify E:\
py .\sony_avf.py recover-plan E:\
py .\sony_avf.py recover E:\ --write
```

## Install As A Command

From this directory:

```sh
python -m pip install .
```

Then run:

```sh
sony-avf verify CARD_ROOT
sony-avf recover-plan CARD_ROOT
sony-avf recover CARD_ROOT --write
```

Examples:

```sh
sony-avf recover /Volumes/SONY --write
sony-avf recover /run/media/ryu/disk --write
```

Windows PowerShell:

```powershell
sony-avf recover E:\ --write
```

## Backups

Before every write, the tool backs up `AVF_INFO` to:

```text
~/sony-card-db-backups
```

Override with an environment variable:

```sh
SONY_AVF_BACKUP_ROOT=/path/to/backups sony-avf recover CARD_ROOT --write
```

Or with a command-line flag:

```sh
sony-avf recover CARD_ROOT --write --backup-root /path/to/backups
```

Windows PowerShell:

```powershell
$env:SONY_AVF_BACKUP_ROOT = "D:\sony-card-db-backups"
sony-avf recover E:\ --write
```

The automatic backup is a safety net for the image database only. It is not a replacement for a full SD card backup.

## Safe Workflow

1. Mount the card.
2. Back up the SD card, or at least `DCIM` and `AVF_INFO`.
3. Add, remove, move, or restructure still-image files.
4. Run `sony-avf recover-plan CARD_ROOT`.
5. If the plan looks right, run `sony-avf recover CARD_ROOT --write`.
6. Eject the card safely.
7. Run camera `Image DB Check`.

If the camera reports a problem, run camera `Recover Image DB` and keep the PC backup for comparison.
