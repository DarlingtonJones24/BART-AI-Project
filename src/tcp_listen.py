"""Receive Digi pack XML over TCP on port 7703.

Digi is at 172.16.193.243. Your PC must be 172.16.193.xxx.
Digi normally SENDS to you, so this program LISTENS on port 7703.

    python src\\tcp_listen.py

Stop with Ctrl+C.
"""

import socket
import sys

from app_log import log
from parse_event import message_kind, read_digi_pack

DIGI_PORT = 7703


def local_ips():
    ips = []
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if ip not in ips:
                ips.append(ip)
    except OSError:
        pass
    return ips


def take_complete_xml(buffer):
    start = buffer.find("<data")
    xml_decl = buffer.find("<?xml")
    if xml_decl >= 0 and (start < 0 or xml_decl < start):
        start = xml_decl
    if start < 0:
        return None, buffer

    buffer = buffer[start:]
    end = buffer.find("/>")
    if end < 0:
        return None, buffer
    return buffer[: end + 2], buffer[end + 2 :]


def handle_connection(conn, addr):
    log("Connected from " + addr[0] + ":" + str(addr[1]))
    buffer = ""
    try:
        while True:
            chunk = conn.recv(4096)
            if not chunk:
                log("Connection closed by " + addr[0])
                break
            buffer += chunk.decode("utf-8", errors="replace")
            while True:
                msg, buffer = take_complete_xml(buffer)
                if msg is None:
                    break
                try:
                    kind = message_kind(msg)
                    pack = read_digi_pack(msg) if kind == "pack" else {}
                    if pack:
                        log(
                            "pack PLU "
                            + pack.get("Plu_Number", "")
                            + "  "
                            + pack.get("Plu_Name", "")
                            + "  "
                            + pack.get("Weightnet", "")
                            + " kg  EUR "
                            + pack.get("Pack_Price", "")
                        )
                    else:
                        log(kind + ": " + msg[:160])
                except Exception as err:
                    log("Could not parse: " + str(err))
    except OSError as err:
        log("Socket error: " + str(err))
    finally:
        conn.close()


def main():
    ips = local_ips()
    log("Listening on port " + str(DIGI_PORT) + "  (waiting for Digi to connect)")
    if ips:
        log("This PC addresses: " + ", ".join(ips))
    log("One of those should be 172.16.193.xxx   Stop with Ctrl+C")

    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        server.bind(("0.0.0.0", DIGI_PORT))
    except OSError as err:
        log("Cannot listen on port " + str(DIGI_PORT) + ": " + str(err))
        log("Is another program using 7703? Close it, or allow Python in Windows Firewall.")
        return 1

    server.listen(5)
    log("Ready. If nothing happens, ask them to send Quick Send to THIS PC on port 7703.")

    try:
        while True:
            conn, addr = server.accept()
            handle_connection(conn, addr)
            log("Waiting for the next connection...")
    except KeyboardInterrupt:
        log("Stopped.")
    finally:
        server.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
