"""What the installer (sf3install.py) and its window (gui/server.py) must agree on, in one place (no dependencies).

- folder_problem: whether a folder may be installed into (the install deletes and rewrites files in it);
- record_kind / DEFAULT_KIND: the kind (portable or per-user) of an install record, the one default for a record
  from before portable installs, read by both.
"""
import os

DEFAULT_KIND = 'per-user'      # a record with no `kind` is from before portable installs: the per-user layout

# what a folder may hold with no install record and still be an install folder: left by an install that stopped before
# its record was saved, or the player's own files of the program (never a folder of anything else)
OURS = ('sf3pc_install.json.part', 'portable.txt', 'sf3pc64.exe', 'sdl3.dll', 'sf3pc.ini', 'input.ini', 'input.default.ini',
        'saves', 'screenshots', 'logs', 'pipeline')


def record_kind(rec):
    """'portable' or 'per-user': the record's kind, DEFAULT_KIND when it has none"""
    return (rec or {}).get('kind') or DEFAULT_KIND


def is_drive_root(folder):
    drive, rest = os.path.splitdrive(os.path.abspath(folder))
    return rest.strip('\\/') == ''


def folder_problem(folder, has_record):
    """None when FOLDER may be installed into, else the reason in plain words: a drive root (the install would hash and
    write into the whole drive), or a folder that holds other things and no install record (the install would mix
    its files with them, and its clean-ups would not know what is whose)"""
    folder = os.path.abspath(folder)
    if is_drive_root(folder):
        return (f'{folder} is a whole drive: choose a folder of its own for the install (for example '
                f'{os.path.join(folder, "Shining Force III")})')
    if has_record or not os.path.isdir(folder): return None
    other = [n for n in sorted(os.listdir(folder)) if n.lower() not in OURS]
    if other:
        return (f'{folder} already holds other files ({", ".join(other[:4])}{", ..." if len(other) > 4 else ""}) and no SF3PC '
                f'install: choose an empty folder or a new one, so nothing of yours is mixed with the install or removed by it')
    return None
