#!/usr/bin/env python3
"""Стан принтера для Home Assistant через порт 23 ESP3D. Лише читання: M105 і M27."""
import json
import re
import socket
import sys
import time

HOST = sys.argv[1] if len(sys.argv) > 1 else "192.168.23.104"
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 23
WAIT = 40  # Під час друку команди стоять у черзі, відповідь може йти десятки секунд.
SILENCE = 10  # Живий принтер за цей час надішле хоча б "busy: processing".


def exchange(sock):
    """Надсилає обидві команди разом і читає, доки не прийдуть два рядки ok."""
    sock.sendall(b"M105\nM27\n")
    data = b""
    start = last = time.monotonic()
    while time.monotonic() - start < WAIT and time.monotonic() - last < SILENCE:
        try:
            chunk = sock.recv(4096)
        except socket.timeout:
            continue
        if not chunk:
            break
        data += chunk
        last = time.monotonic()
        if len(re.findall(rb"(?m)^ok\b[^\n]*\n", data)) >= 2:
            break
    return data.decode("utf-8", "replace")


def read_status():
    out = dict.fromkeys(("nozzle", "nozzle_target", "bed", "bed_target", "progress"))
    out["state"] = "offline"
    try:
        sock = socket.create_connection((HOST, PORT), timeout=4)
    except OSError:
        return out
    with sock:
        sock.settimeout(0.3)
        try:
            text = exchange(sock)
        except OSError:
            text = ""
    temps = re.findall(r"T:(-?[\d.]+) */(-?[\d.]+) B:(-?[\d.]+) */(-?[\d.]+)", text)
    if temps:
        out.update(zip(("nozzle", "nozzle_target", "bed", "bed_target"), map(float, temps[-1])))
    job = re.search(r"SD printing byte (\d+)/(\d+)", text)
    if job and int(job[2]):
        # На паузі прошивка відповідає так само, як під час друку.
        out["state"] = "printing"
        out["progress"] = round(100 * int(job[1]) / int(job[2]), 1)
    elif "Not SD printing" in text:
        out["state"] = "idle"
    else:
        # Хомінг, вимірювання столу чи нагрів: принтер живий, але черга зайнята.
        out["state"] = "busy" if text.strip() else "no_answer"
    return out


print(json.dumps(read_status(), ensure_ascii=False))
