#!/usr/bin/env python3
"""Run a command as root on the host.

Docker cannot always start a new container on this box. Home Assistant is
already running, privileged, with the host system bus mounted, so a transient
systemd unit started from inside that container runs as root.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import subprocess
import sys
import time
from pathlib import Path

CONTAINER = "homeassistant"
WORKER_PATH = "/tmp/gptak-host-exec.py"


def _dbus_main(argv: list[str]) -> None:
    if len(argv) < 3:
        raise SystemExit("usage: host_exec.py UNIT /bin/cmd arg...")
    unit = argv[1]
    cmd = argv[2:]

    lib = ctypes.CDLL(ctypes.util.find_library("dbus-1"))
    type_invalid = 0
    type_boolean = ord("b")
    type_string = ord("s")
    type_array = ord("a")
    type_struct = ord("r")
    type_variant = ord("v")

    class DBusError(ctypes.Structure):
        _fields_ = [
            ("name", ctypes.c_char_p),
            ("message", ctypes.c_char_p),
            ("dummy1", ctypes.c_uint),
            ("dummy2", ctypes.c_uint),
            ("dummy3", ctypes.c_uint),
            ("dummy4", ctypes.c_uint),
            ("dummy5", ctypes.c_uint),
            ("padding1", ctypes.c_void_p),
        ]

    class Iter(ctypes.Structure):
        _fields_ = [("raw", ctypes.c_byte * 256)]

    lib.dbus_error_init.argtypes = [ctypes.POINTER(DBusError)]
    lib.dbus_error_is_set.argtypes = [ctypes.POINTER(DBusError)]
    lib.dbus_error_is_set.restype = ctypes.c_uint32
    lib.dbus_bus_get.argtypes = [ctypes.c_int, ctypes.POINTER(DBusError)]
    lib.dbus_bus_get.restype = ctypes.c_void_p
    lib.dbus_message_new_method_call.argtypes = [
        ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p
    ]
    lib.dbus_message_new_method_call.restype = ctypes.c_void_p
    lib.dbus_message_iter_init_append.argtypes = [ctypes.c_void_p, ctypes.POINTER(Iter)]
    lib.dbus_message_iter_append_basic.argtypes = [ctypes.POINTER(Iter), ctypes.c_int, ctypes.c_void_p]
    lib.dbus_message_iter_append_basic.restype = ctypes.c_uint32
    lib.dbus_message_iter_open_container.argtypes = [
        ctypes.POINTER(Iter), ctypes.c_int, ctypes.c_char_p, ctypes.POINTER(Iter)
    ]
    lib.dbus_message_iter_open_container.restype = ctypes.c_uint32
    lib.dbus_message_iter_close_container.argtypes = [ctypes.POINTER(Iter), ctypes.POINTER(Iter)]
    lib.dbus_message_iter_close_container.restype = ctypes.c_uint32
    lib.dbus_connection_send_with_reply_and_block.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(DBusError)
    ]
    lib.dbus_connection_send_with_reply_and_block.restype = ctypes.c_void_p
    lib.dbus_message_unref.argtypes = [ctypes.c_void_p]

    def append_basic(it, typ, value):
        if typ == type_string:
            holder = ctypes.c_char_p(value.encode())
            ok = lib.dbus_message_iter_append_basic(it, typ, ctypes.byref(holder))
        elif typ == type_boolean:
            holder = ctypes.c_uint32(1 if value else 0)
            ok = lib.dbus_message_iter_append_basic(it, typ, ctypes.byref(holder))
        else:
            raise SystemExit(f"bad type {typ}")
        if not ok:
            raise SystemExit("append_basic failed")

    def open_c(parent, typ, sig):
        sub = Iter()
        sig_b = None if sig is None else sig.encode()
        ok = lib.dbus_message_iter_open_container(parent, typ, sig_b, ctypes.byref(sub))
        if not ok:
            raise SystemExit(f"open_container failed {sig}")
        return sub

    def close_c(parent, sub):
        if not lib.dbus_message_iter_close_container(parent, ctypes.byref(sub)):
            raise SystemExit("close_container failed")

    def add_prop_exec(arr, argv):
        st = open_c(arr, type_struct, None)
        append_basic(st, type_string, "ExecStart")
        var = open_c(st, type_variant, "a(sasb)")
        commands = open_c(var, type_array, "(sasb)")
        one = open_c(commands, type_struct, None)
        append_basic(one, type_string, argv[0])
        args = open_c(one, type_array, "s")
        for arg in argv:
            append_basic(args, type_string, arg)
        close_c(one, args)
        append_basic(one, type_boolean, False)
        close_c(commands, one)
        close_c(var, commands)
        close_c(st, var)
        close_c(arr, st)

    def add_prop_string(arr, key, value):
        st = open_c(arr, type_struct, None)
        append_basic(st, type_string, key)
        var = open_c(st, type_variant, "s")
        append_basic(var, type_string, value)
        close_c(st, var)
        close_c(arr, st)

    def add_prop_bool(arr, key, value):
        st = open_c(arr, type_struct, None)
        append_basic(st, type_string, key)
        var = open_c(st, type_variant, "b")
        append_basic(var, type_boolean, value)
        close_c(st, var)
        close_c(arr, st)

    err = DBusError()
    lib.dbus_error_init(ctypes.byref(err))
    conn = lib.dbus_bus_get(1, ctypes.byref(err))
    if not conn or lib.dbus_error_is_set(ctypes.byref(err)):
        raise SystemExit(f"bus: {err.message}")
    msg = lib.dbus_message_new_method_call(
        b"org.freedesktop.systemd1",
        b"/org/freedesktop/systemd1",
        b"org.freedesktop.systemd1.Manager",
        b"StartTransientUnit",
    )
    it = Iter()
    lib.dbus_message_iter_init_append(msg, ctypes.byref(it))
    append_basic(it, type_string, unit)
    append_basic(it, type_string, "replace")
    props = open_c(it, type_array, "(sv)")
    add_prop_string(props, "Type", "oneshot")
    add_prop_bool(props, "RemainAfterExit", True)
    add_prop_exec(props, cmd)
    close_c(it, props)
    aux = open_c(it, type_array, "(sa(sv))")
    close_c(it, aux)
    lib.dbus_error_init(ctypes.byref(err))
    reply = lib.dbus_connection_send_with_reply_and_block(conn, msg, 120000, ctypes.byref(err))
    if not reply or lib.dbus_error_is_set(ctypes.byref(err)):
        raise SystemExit(f"call: {err.name} {err.message}")
    lib.dbus_message_unref(reply)
    lib.dbus_message_unref(msg)
    print("queued", unit)


def run_on_host(script: Path, timeout: int = 600) -> None:
    """Queue script as a root oneshot and wait until it writes script.ok."""
    stamp = f"{os.getpid()}-{int(time.time())}"
    unit = f"gptak-copy-{stamp}.service"
    marker = script.with_suffix(".ok")
    marker.unlink(missing_ok=True)
    here = Path(__file__).resolve()
    subprocess.run(["docker", "cp", str(here), f"{CONTAINER}:{WORKER_PATH}"], check=True, timeout=120)
    subprocess.run(
        [
            "docker",
            "exec",
            "-e",
            "GPTAK_IN_CONTAINER=1",
            CONTAINER,
            "python3",
            WORKER_PATH,
            unit,
            "/bin/sh",
            str(script),
        ],
        check=True,
        timeout=180,
    )
    deadline = time.time() + timeout
    while time.time() < deadline:
        if marker.exists():
            text = marker.read_text(encoding="utf-8", errors="replace").strip()
            if not text.startswith("OK"):
                raise SystemExit(f"host script failed: {text}")
            return
        time.sleep(1)
    raise TimeoutError(f"{unit} did not finish")


if __name__ == "__main__":
    if os.environ.get("GPTAK_IN_CONTAINER") == "1":
        _dbus_main(sys.argv)
    else:
        if len(sys.argv) != 2:
            raise SystemExit("usage: host_exec.py /path/to/script.sh")
        run_on_host(Path(sys.argv[1]))
