"""Plain-language wording for the manager's machine-readable records.

Every function falls back to the original value, so a new status, stage or error
code from a newer manager is shown as it is instead of being hidden.
"""

from datetime import datetime, timedelta, timezone

STAGES = {
    "queued": "Waiting to start", "identify": "Checking the disc image", "extract": "Copying the game from the disc image",
    "firmware": "Preparing the PS3 firmware", "decrypt": "Decrypting the game", "profile": "Looking up the game profile",
    "userdata": "Preparing saved game folders", "build": "Building the game", "snapshot": "Preparing the build",
    "translate": "Translating the game code", "compile": "Compiling", "verify": "Checking the finished build",
    "verify-source": "Checking the existing setup", "copy": "Copying files", "complete": "Finishing", "run": "Running"}
BUILD_STAGES = ("snapshot", "translate", "compile", "verify")
OPERATIONS = {"import": "Import game", "build": "Build", "run": "Play", "adopt": "Import existing setup", "firmware": "Add firmware"}
JOB_STATES = {"queued": "Waiting", "running": "Running", "succeeded": "Done", "failed": "Failed", "cancelled": "Cancelled"}
BUILD_STATES = {"built": "Ready, not played yet", "verified-boot": "Ready, has started before", "verified-play": "Ready, play confirmed",
                "failed": "Failed", "building": "Building"}
STALE = {"Runtime sources changed": "AnyPS3 was updated", "Profile changed": "the game's compatibility profile was updated",
         "Host CPU changed": "this PC has a different processor", "Disc changed": "the disc was replaced",
         "Firmware changed": "a different firmware is selected", "Build settings changed": "build settings were changed"}

KEYS, GAME_SETTINGS, SESSION, LOG, IMPORT = "keys", "settings", "session", "log", "import"
# code: (headline, what to do, button)
ERRORS = {
    "missing-key": ("A decryption key is missing", "Set up the keys, then the import continues where it stopped.", KEYS),
    "invalid-key": ("A decryption key does not fit", "Check that you chose the right key file, or enter the key again.", KEYS),
    "key-changed": ("A key file has changed", "Choose the key file again so that it can be checked.", KEYS),
    "missing-firmware": ("PS3 firmware is needed", "This disc has no firmware on it. Choose a firmware file (PS3UPDAT.PUP).", KEYS),
    "disk-space": ("Not enough disk space", "Free some space on the disk that holds the game library, then try again.", None),
    "guest-stop": ("The game stopped: it needs something AnyPS3 does not support yet",
                   "The session details contain the information needed for a report.", SESSION),
    "run-ended": ("The game ended unexpectedly", "The session details show the last messages before it closed.", SESSION),
    "out-of-memory": ("The memory limit was reached", "Raise the memory limit in Settings (with advanced settings shown), or close other programs.", GAME_SETTINGS),
    "tool-failed": ("A step failed", "The log shows the last messages of the tool that failed.", LOG),
    "title-busy": ("This game is busy", "Wait until the current task finishes, or cancel it.", None),
    "lock-busy": ("Something else is using this game", "Wait a moment and try again.", None),
    "disc-conflict": ("A different disc of this game is already in the library", "To replace it, import again and tick “Replace the existing disc”.", None),
    "missing-input": ("A file is missing", "Check that the file or drive is still available.", None),
    "partial-disc": ("The disc image is incomplete", "Copy or create the disc image again; partial images cannot be used.", None),
    "invalid-disc": ("This is not a usable PS3 disc image", "Choose the ISO of a complete PS3 game disc.", None),
    "unsupported-category": ("This disc is not a PS3 game", "Only PS3 disc games can be imported.", None),
    "build-changed": ("The build has been modified", "Rebuild the game to get a clean one.", None),
    "missing-backup": ("There are no backups yet", "Use “Back up now” to make the first one.", None),
    "no-recovery": ("The original disc image is not known", "Choose the disc image again to continue.", IMPORT),
    "systemd-unavailable": ("The system's user session service is not available", "AnyPS3 needs a running systemd user session to limit memory use.", None),
    "worker-interrupted": ("The task was interrupted", "Start it again; finished steps are reused where possible.", LOG),
    "cli-unavailable": ("AnyPS3 is not installed correctly", "The manager program could not be started. Run the installer again.", None),
    "cli-exit": ("The AnyPS3 manager stopped unexpectedly", "Try again. If it keeps happening, the details help with a report.", None),
    "protocol": ("The AnyPS3 manager gave an unexpected answer", "Restart the app; after an update, close all of its windows first.", None),
    "wrong-save": ("This file belongs to another game", "Choose a saved game that was exported from this game.", None),
    "unsupported-save": ("This is not an AnyPS3 saved game", "Only files made with “Export” can be imported.", None),
    "missing-sdl": ("Controller support is not installed", "Install SDL 2 with your distribution's package manager.", None),
    "incompatible-sdl": ("The installed SDL is too old", "Install SDL 2.0.18 or newer.", None),
    "missing-pad": ("The controller is no longer connected", "Reconnect it and choose Refresh.", None),
}


def error(record):
    """(headline, advice, action) for an error record or a job's stored error."""
    if not isinstance(record, dict):
        return ("Something went wrong", "", None)
    return ERRORS.get(record.get("code"), ("Something went wrong", "", None))


def stage(name):
    return STAGES.get(name, str(name or ""))


def progress(operation, event):
    """One line such as 'Step 3 of 4 · Compiling (212 of 530)'."""
    name = event.get("stage")
    if operation == "run":
        return stage(name)
    line = stage(name)
    if event.get("count"):
        line = f"Step {event['index']} of {event['count']} · {line}"
        if operation == "import" and name in BUILD_STAGES:
            line = "Building the game: " + line[0].lower() + line[1:]
    if event.get("total"):
        line += f" ({event['done']} of {event['total']})"
    return line


def parse_time(value):
    """A record's ISO time, or the time an identifier starts with; None otherwise."""
    if not isinstance(value, str):
        return None
    for parse in (datetime.fromisoformat, lambda v: datetime.strptime(v.split("-")[0], "%Y%m%dT%H%M%S%fZ").replace(tzinfo=timezone.utc)):
        try:
            result = parse(value)
            return result if result.tzinfo else result.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def when(value, now=None):
    moment = parse_time(value)
    if moment is None:
        return "" if value is None else str(value)
    moment = moment.astimezone()
    today = (now or datetime.now(timezone.utc)).astimezone().date()
    day = "Today" if moment.date() == today else "Yesterday" if moment.date() == today-timedelta(days=1) else moment.date().isoformat()
    return f"{day} {moment:%H:%M}"


def duration(seconds):
    if seconds is None:
        return ""
    minutes, seconds = divmod(round(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes} min" if hours else f"{minutes} min" if minutes else f"{seconds} s"


def size(count):
    if count is None:
        return ""
    for unit in ("B", "KB", "MB"):
        if count < 1000:
            return f"{count:.0f} {unit}" if unit == "B" or count >= 10 else f"{count:.1f} {unit}"
        count /= 1000
    return f"{count:.1f} GB"


def is_running(title):
    return bool(title.get("running")) or any(isinstance(j, dict) and j.get("operation") == "run" for j in title.get("busy_jobs", []))


def title_state(title):
    """Short state for the library list."""
    if is_running(title):
        return "Running"
    if title.get("busy"):
        operations = {j.get("operation") for j in title.get("busy_jobs", []) if isinstance(j, dict)}
        return "Building…" if "build" in operations else "Importing…" if operations & {"import", "adopt"} else "Busy…"
    if title.get("status") == "incomplete":
        return "Import not finished"
    if title.get("active_build"):
        return "Ready · rebuild recommended" if title.get("stale") else "Ready to play"
    return "Build failed" if title.get("status") == "failed" else "Needs to be built"


def backup_name(record):
    """'2026-12-22 19:41 · automatic, before playing · 350 KB' for a backup file."""
    parts = record["id"].split(".tar.")[0].split("-")
    if parse_time(record["id"]) is None or len(parts) < 4 or parts[2] not in ("auto", "manual"):
        return record["id"]
    reasons = {"run": "before playing", "activate": "before switching builds", "before-restore": "before a restore",
               "before-import": "before importing a saved game", "before-remove": "before removing the game", "manual": "made by you"}
    reason = "-".join(parts[3:])
    kind = "automatic, " if parts[2] == "auto" else ""
    return " · ".join(filter(None, (when(record["id"]), kind+reasons.get(reason, reason.replace("-", " ")), size(record.get("size")))))


def session_result(run):
    if run.get("state") == "running":
        return "Running"
    if run.get("stop"):
        return "Stopped: unsupported by AnyPS3"
    if run.get("oom_killed"):
        return "Closed: memory limit reached"
    if run.get("stopped_by_user"):
        return "Stopped by you"
    return "Ended unexpectedly" if run.get("exit_code") else "Ended normally" if run.get("exit_code") == 0 else ""
