"""
Unit test package for Snappix.

Importing it points every user folder at a throwaway directory. Without this,
tests delete the saved editor session and overwrite recovery files of whoever
runs them.
"""

import atexit
import os
import shutil
import tempfile

_TEST_HOME = tempfile.mkdtemp(prefix="snappix-test-home-")
atexit.register(shutil.rmtree, _TEST_HOME, ignore_errors=True)

os.environ["HOME"] = _TEST_HOME
os.environ["USERPROFILE"] = _TEST_HOME
for _variable, _folder in (
    ("XDG_CONFIG_HOME", ".config"),
    ("XDG_DATA_HOME", ".local/share"),
    ("XDG_CACHE_HOME", ".cache"),
    ("APPDATA", "AppData/Roaming"),
    ("LOCALAPPDATA", "AppData/Local"),
):
    os.environ[_variable] = os.path.join(_TEST_HOME, *_folder.split("/"))
