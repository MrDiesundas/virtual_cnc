"""Default files of a release and the user's own copies of them.

A release ships its files (settings, start script, model, NC programs, tool files) in
the app folder's defaults\\ subfolder; the app works with copies in the work folder
(%USERPROFILE%\\VirtualCNC, see app_paths.py), which belong to the user. Upgrading
means unzipping a new release: it replaces the exe and defaults\\, never the user's
files. At every start sync_defaults() brings the defaults in:

- a default the user has no copy of (and never had) is copied;
- a copy the user has not changed is replaced when the default is newer;
- a copy the user changed is kept: the report names it when its default changed;
- a copy the user deleted stays deleted.

defaults_installed.json in the work folder records, per file, the default that was
copied ("installed") and the last default the user was told about ("seen").

At the first start the new work folder first gets the files an earlier release (up
to 1.5.0) kept next to the exe (copy_earlier_files), then the defaults by the same
rules. restore_defaults() puts defaults back on the user's request (F1 Restore
defaults / Reset all); the user's versions go to backup\\<time>\\.

In development the app folder is the project's dev_install\\: at every start its
defaults\\ is refreshed from app_virtual_cnc (refresh_defaults), like unzipping a
new release, and then the same rules apply.
"""

from __future__ import annotations

import configparser
import hashlib
import json
import os
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from .app_paths import DEFAULT_MACHINE, MACHINES_FOLDER_NAME
from .ini_file import set_ini_value

MANIFEST_NAME = "defaults_installed.json"
APP_CONFIG_NAME = "cnc_control.ini"
OLD_SETTINGS_NAME = "cnc_settings.ini"  # before the 3axis / 5axis settings
SETTINGS_NAMES = ("cnc_settings_3axis.ini", "cnc_settings_5axis.ini")


def is_default_file(path: Path) -> bool:
    """Files in defaults\\ that are not defaults: SolidCraft locks, logs, backups."""
    name = path.name.lower()
    return not (name.startswith(".~") or name.endswith((".lock", ".bak", ".log"))
                or ".log." in name or name == MANIFEST_NAME)


def is_shipped(path: Path) -> bool:
    """A file of the project's app_virtual_cnc that a release ships in defaults\\: not
    SolidCraft locks, logs, backups, the app's own choices or temporary files."""
    name = path.name.lower()
    return is_default_file(path) and name != APP_CONFIG_NAME and not name.endswith(".tmp")


def default_sources(defaults_dir: Path) -> dict[str, Path]:
    """The default files in defaults_dir by name (relative path with /)."""
    if not defaults_dir.is_dir():
        return {}
    return {p.relative_to(defaults_dir).as_posix(): p
            for p in defaults_dir.rglob("*") if p.is_file() and is_default_file(p)}


def refresh_defaults(source_dir: Path, defaults_dir: Path) -> list[str]:
    """Development: make defaults_dir a copy of source_dir (the project's app_virtual_cnc),
    as a release ships it, so a Python start behaves like an unzipped new release.
    Copies new and changed files (size or time differ), removes files that are no
    longer in source_dir. Returns the names copied."""
    copied: list[str] = []
    wanted: set[str] = set()
    for path in sorted(source_dir.rglob("*")):
        if not path.is_file() or not is_shipped(path):
            continue
        name = path.relative_to(source_dir).as_posix()
        wanted.add(name)
        target = defaults_dir / name
        source_stat = path.stat()
        if target.is_file():
            target_stat = target.stat()
            if (target_stat.st_size == source_stat.st_size
                    and int(target_stat.st_mtime) == int(source_stat.st_mtime)):
                continue
        copy_file(path, target)  # copy2 keeps the time, so the next start skips it
        copied.append(name)
    if defaults_dir.is_dir():
        for path in sorted(defaults_dir.rglob("*"), reverse=True):
            name = path.relative_to(defaults_dir).as_posix()
            if path.is_file() and name not in wanted:
                path.unlink()
            elif path.is_dir() and not any(path.iterdir()):
                path.rmdir()
    return copied


def migrate_old_settings(work_dir: Path) -> str:
    """cnc_settings.ini of earlier versions becomes cnc_settings_3axis.ini (once):
    it holds the user's 3-axis G54 and home. Returns a note, or ""."""
    old, new = work_dir / OLD_SETTINGS_NAME, work_dir / SETTINGS_NAMES[0]
    if not old.is_file() or new.exists():
        return ""
    try:
        os.replace(old, new)
    except OSError as exc:
        return f"could not rename {old.name} to {new.name}: {exc.strerror or exc}"
    return f"{old.name} renamed to {new.name}"


# Up to 1.6.1 the settings lay in the work folder itself and named these models there.
EARLIER_MODELS = {"optimill_f20_cpl.sc": "3axis", "optimill_f20_5axis_cpl.sc": "5axis"}


def moved_model(model: str, work_dir: Path, folder: Path) -> str:
    """[machine] model of a settings file moved from work_dir into folder: the Optimill
    models of 1.6.1 and before become the light models of the folder, a model of the
    user's own keeps pointing at the same file (relative to the new place)."""
    model = model.strip()
    if not model or Path(model).is_absolute():
        return model
    name = Path(model).name
    if name in EARLIER_MODELS:
        return f"_{DEFAULT_MACHINE}_{EARLIER_MODELS[name]}_cpl.sc"
    target = (work_dir / model).resolve()
    if target.parent == folder.resolve():
        return name  # already in the machine folder (1.6.2 test versions)
    return Path(os.path.relpath(target, folder.resolve())).as_posix()


def migrate_settings_to_machine(work_dir: Path, manifest: dict[str, dict[str, str | None]],
                                stamp: str, shipped: set[str] | dict[str, Path]) -> list[str]:
    """cnc_settings_3axis.ini / cnc_settings_5axis.ini of 1.6.1 and before (in the work
    folder itself) move to nc_machines\\<default machine>\\, once. A file the user never
    changed goes to backup\\<stamp>\\ (the new default replaces it); a changed one keeps
    its G54, home and feeds there, with its model line adapted. Only when the defaults
    (shipped: their names) have that file in the machine folder. Returns notes."""
    notes: list[str] = []
    folder = work_dir / MACHINES_FOLDER_NAME / DEFAULT_MACHINE
    for old_name in SETTINGS_NAMES:
        old, new = work_dir / old_name, folder / old_name
        if f"{MACHINES_FOLDER_NAME}/{DEFAULT_MACHINE}/{old_name}" not in shipped:
            continue
        if not old.is_file() or new.exists():
            continue
        entry = manifest.pop(old_name, None) or {}
        try:
            if entry.get("installed") and file_hash(old) == entry["installed"]:
                saved = work_dir / BACKUP_FOLDER_NAME / stamp / old_name
                saved.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(old), str(saved))
                continue  # unchanged default: the new default takes its place
            folder.mkdir(parents=True, exist_ok=True)
            os.replace(old, new)
        except OSError as exc:
            notes.append(f"could not move {old_name} to {folder}: {exc.strerror or exc}")
            continue
        parser = configparser.ConfigParser(inline_comment_prefixes=("#", ";"))
        try:
            with new.open(encoding="utf-8-sig") as file:
                parser.read_file(file)
            model = parser.get("machine", "model", fallback="")
            changed = moved_model(model, work_dir, folder)
            if changed != model.strip():
                set_ini_value(new, "machine", "model", changed)
        except (OSError, configparser.Error) as exc:
            notes.append(f"{old_name}: model line not adapted ({exc})")
        notes.append(f"your {old_name} moved to {MACHINES_FOLDER_NAME}\\{DEFAULT_MACHINE}\\")
    return notes


def folder_is_empty(folder: Path) -> bool:
    return not folder.exists() or not any(folder.iterdir())


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass
class SyncReport:
    notes: list[str] = field(default_factory=list)  # e.g. the old settings file renamed
    copied: list[str] = field(default_factory=list)  # new: the user had no copy
    updated: list[str] = field(default_factory=list)  # unchanged copies replaced by a newer default
    newer_default: list[str] = field(default_factory=list)  # changed copies kept, default is newer
    differs: list[str] = field(default_factory=list)  # all kept copies that differ from their default
    errors: list[str] = field(default_factory=list)

    def summary(self) -> str:
        """One line for the status bar; empty when there is nothing to tell."""
        parts = list(self.notes)
        if self.copied:
            parts.append(f"{len(self.copied)} default file(s) copied")
        if self.updated:
            parts.append(f"updated to the new defaults: {', '.join(self.updated)}")
        if self.newer_default:
            parts.append(f"kept your changed {', '.join(self.newer_default)} "
                         "(a newer default is in defaults\\)")
        if self.errors:
            parts.append(f"could not copy: {'; '.join(self.errors)}")
        return ("Defaults: " + "; ".join(parts) + ".") if parts else ""


def read_manifest(path: Path) -> dict[str, dict[str, str | None]]:
    try:
        files = json.loads(path.read_text(encoding="utf-8")).get("files", {})
    except (OSError, ValueError, AttributeError):
        return {}  # none yet (first start, or an app older than defaults\): copy nothing over
    return files if isinstance(files, dict) else {}


def write_manifest(path: Path, files: dict[str, dict[str, str | None]]) -> None:
    data = {"about": "Written by CNC Control: which files of defaults\\ were copied into "
                     "this folder. Delete it only if you want every file treated as yours.",
            "files": dict(sorted(files.items()))}
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def copy_file(source: Path, target: Path) -> None:
    """Copy via a temporary file, so a failed copy never leaves half a file."""
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    shutil.copy2(source, temporary)
    os.replace(temporary, target)


def sync_defaults(data_dir: Path, defaults_dir: Path | None = None,
                  sources: dict[str, Path] | None = None) -> SyncReport:
    """Bring the default files into data_dir: sources (name -> file), else the files
    of defaults_dir (default: data_dir/defaults)."""
    report = SyncReport()
    if sources is None:
        sources = default_sources(defaults_dir or data_dir / "defaults")
    data_dir.mkdir(parents=True, exist_ok=True)
    note = migrate_old_settings(data_dir)
    if note:
        report.notes.append(note)
    manifest_path = data_dir / MANIFEST_NAME
    manifest = read_manifest(manifest_path)
    report.notes.extend(migrate_settings_to_machine(
        data_dir, manifest, time.strftime("%Y-%m-%d_%H%M%S") + "_settings_moved", sources))
    if not sources:
        return report  # development folder or an old release: nothing to do
    for name, source in sorted(sources.items()):
        target = data_dir / name
        try:
            if target.resolve() == source.resolve():
                continue  # development: the work folder is the project's app folder
            default = file_hash(source)
            entry = manifest.get(name) or {}
            installed, seen = entry.get("installed"), entry.get("seen")
            if not target.exists():
                if name in manifest:
                    continue  # the user deleted it: leave it deleted
                copy_file(source, target)
                manifest[name] = {"installed": default, "seen": default}
                report.copied.append(name)
                continue
            current = file_hash(target)
            if current == default:
                manifest[name] = {"installed": default, "seen": default}
            elif installed is not None and current == installed:
                copy_file(source, target)  # untouched by the user: take the newer default
                manifest[name] = {"installed": default, "seen": default}
                report.updated.append(name)
            else:  # changed by the user (or from before defaults\ existed): keep it
                report.differs.append(name)
                if seen != default:
                    report.newer_default.append(name)
                manifest[name] = {"installed": installed, "seen": default}
        except OSError as exc:
            report.errors.append(f"{name} ({exc.strerror or exc})")
    report.notes.extend(retire_old_tools(data_dir, manifest, sources,
                                         time.strftime("%Y-%m-%d_%H%M%S") + "_old_tools"))
    try:
        write_manifest(manifest_path, manifest)
    except OSError as exc:
        report.errors.append(f"{MANIFEST_NAME} ({exc.strerror or exc})")
    return report


RETIRED_FOLDERS = ("nc_tools/",)  # default files that leave the work folder when no longer shipped


def retire_old_tools(data_dir: Path, manifest: dict[str, dict[str, str | None]],
                     sources: dict[str, Path], stamp: str) -> list[str]:
    """Default tool files the defaults no longer ship (1.7.0: the tools were renumbered
    to T1 .. T100, e.g. T99 became T1): unchanged copies go to backup\\<stamp>\\, so
    the old tool numbers do not show up any more; changed ones stay. Returns notes."""
    moved: list[str] = []
    kept: list[str] = []
    for name, entry in sorted(manifest.items()):
        if name in sources or not name.startswith(RETIRED_FOLDERS):
            continue
        target = data_dir / name
        if not target.exists():
            del manifest[name]
            continue
        try:
            if entry.get("installed") and file_hash(target) == entry["installed"]:
                saved = data_dir / BACKUP_FOLDER_NAME / stamp / name
                saved.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(target), str(saved))
                del manifest[name]
                moved.append(Path(name).name)
            else:  # from now on the user's own file: told once
                del manifest[name]
                kept.append(Path(name).name)
        except OSError as exc:
            kept.append(f"{Path(name).name} ({exc.strerror or exc})")
    notes = []
    if moved:
        notes.append(f"{len(moved)} old tool file(s) moved to {BACKUP_FOLDER_NAME}\\{stamp}")
    if kept:
        notes.append(f"kept your changed old tool file(s): {', '.join(kept)}")
    return notes


BACKUP_FOLDER_NAME = "backup"


def lock_file(path: Path) -> Path:
    """SolidCraft's lock file of an open design: .~<name>.lock next to it."""
    return path.with_name(f".~{path.name}.lock")


def differing_defaults(work_dir: Path, sources: dict[str, Path]) -> list[tuple[str, str]]:
    """(name, "changed" or "missing") of every default the work folder does not have as
    shipped: the files Restore defaults offers."""
    result: list[tuple[str, str]] = []
    for name, source in sorted(sources.items()):
        target = work_dir / name
        if not target.is_file():
            result.append((name, "missing"))
        elif target.stat().st_size != source.stat().st_size or file_hash(target) != file_hash(source):
            result.append((name, "changed"))
    return result


def restore_defaults(work_dir: Path, sources: dict[str, Path], names: list[str],
                     stamp: str) -> tuple[list[str], Path, list[str]]:
    """Put the defaults of names back into work_dir. The user's version of each file is
    moved to backup\\<stamp>\\ first (same relative path). Returns (restored names, the
    backup folder, errors). Restored files follow newer defaults again."""
    backup = work_dir / BACKUP_FOLDER_NAME / stamp
    manifest_path = work_dir / MANIFEST_NAME
    manifest = read_manifest(manifest_path)
    restored: list[str] = []
    errors: list[str] = []
    for name in names:
        source, target = sources[name], work_dir / name
        try:
            if lock_file(target).exists():
                raise OSError(f"open in SolidCraft ({lock_file(target).name}): close it there first")
            if target.exists():
                saved = backup / name
                saved.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(target), str(saved))
            copy_file(source, target)
            default = file_hash(source)
            manifest[name] = {"installed": default, "seen": default}
            restored.append(name)
        except OSError as exc:
            errors.append(f"{name} ({exc.strerror or exc})")
    try:
        write_manifest(manifest_path, manifest)
    except OSError as exc:
        errors.append(f"{MANIFEST_NAME} ({exc.strerror or exc})")
    return restored, backup, errors


# The user's files a release up to 1.5.0 kept next to the exe (and a work folder that
# was the app folder): offered at the first start to copy into the new work folder.
EARLIER_FILE_PATTERNS = ("cnc_settings*.ini", "*.sc", "start_solidcraft.bat",
                         "nc_programms/**/*", "nc_tools/**/*", MANIFEST_NAME)


def earlier_files(app_dir: Path) -> list[str]:
    """The user's files in the app folder from an earlier version (relative names)."""
    found: set[str] = set()
    for pattern in EARLIER_FILE_PATTERNS:
        for path in app_dir.glob(pattern):
            if path.is_file() and (is_default_file(path) or path.name == MANIFEST_NAME):
                found.add(path.relative_to(app_dir).as_posix())
    return sorted(found)


def earlier_app_dir(app_dir: Path) -> Path | None:
    """The folder of an earlier version to take the user's files from: the app folder
    itself (a release unzipped over an older one), else the newest CNC_Control_<version>
    folder beside it (each release zip unpacks into a folder of its own)."""
    if earlier_files(app_dir):
        return app_dir

    def version(folder: Path) -> tuple[int, ...]:
        try:
            return tuple(int(part) for part in folder.name.split("_")[-1].split("."))
        except ValueError:
            return ()

    siblings = [folder for folder in app_dir.parent.glob("CNC_Control_*")
                if folder.is_dir() and folder != app_dir and version(folder)
                and earlier_files(folder)]
    return max(siblings, key=version) if siblings else None


def copy_earlier_files(app_dir: Path, work_dir: Path, names: list[str]) -> tuple[list[str], list[str]]:
    """Copy the earlier version's files into the new work folder; a file the work
    folder already has is never overwritten. Returns (copied, errors)."""
    copied: list[str] = []
    errors: list[str] = []
    for name in names:
        target = work_dir / name
        if target.exists():
            continue
        try:
            copy_file(app_dir / name, target)
            copied.append(name)
        except OSError as exc:
            errors.append(f"{name} ({exc.strerror or exc})")
    return copied, errors
