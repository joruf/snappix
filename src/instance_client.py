"""
Fast hand-over of files to the running Snappix, without loading Qt.

Opening a picture from the file manager starts a second process whose only job
is to pass the path on. Importing Qt for that costs more than the hand-over
itself, so on Linux it is done with a plain socket.
"""

from __future__ import annotations

import getpass
import os
import socket
import sys
import tempfile
from collections.abc import Sequence

from src.file_association import files_from_arguments


def instance_server_name() -> str:
    """
    Returns the name the running instance listens on.

    Carries the user name so two accounts on one machine do not fight over the
    same socket.

    Returns:
        str: Local server name.
    """

    try:
        user = getpass.getuser()
    except Exception:
        user = "user"
    return f"snappix-instance-{user}"


def hand_over_files(arguments: Sequence[str]) -> bool:
    """
    Sends the image files on the command line to the running instance.

    Args:
        arguments: Command-line arguments after the program name.

    Returns:
        bool: True when a running instance took the files. False means the
        normal start has to go on: not Linux, no files, or nobody listening.
    """

    if not sys.platform.startswith("linux") or not arguments:
        return False
    # "open <project>" and the other commands belong to the command line tool.
    if arguments[0] in {"capture", "pick-color", "export", "batch-export", "open"}:
        return False
    files = files_from_arguments(arguments)
    if not files:
        return False
    # QLocalServer puts its socket into the temporary directory.
    path = os.path.join(tempfile.gettempdir(), instance_server_name())
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(1.0)
            client.connect(path)
            client.sendall("\n".join(["open", *files]).encode("utf-8"))
    except OSError:
        return False
    return True
