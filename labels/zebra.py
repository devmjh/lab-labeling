"""ZPL encoding and RAW transport. Never replay a possibly accepted label."""

import socket
import time
import re
from PIL import ImageOps


def compile_zpl(media, proof, copies=1):
    media.check()
    if type(copies) != int or not 1 <= copies <= 999:
        raise ValueError("Copies must be 1–999")
    im = proof.image.copy()
    if im.size != (media.width, media.height) or im.mode != "1":
        raise ValueError("Preview does not match stock")
    if proof.area:
        im.paste(1, proof.area)
    raw = ImageOps.invert(im.convert("L")).convert("1").tobytes()
    stride = (im.width + 7) // 8
    # Zebra ASCII graphic compression. Colon repeats a row, comma fills white.
    rows = []
    last = None
    for i in range(0, len(raw), stride):
        row = raw[i : i + stride]
        rows.append(":" if row == last else row.hex().upper() if any(row) else ",")
        last = row
    sensor = {"gap": "Y", "continuous": "N", "mark": "M"}[media.sensing]
    heat = f"~SD{media.darkness:02d}" if media.darkness is not None else ""
    speed = f"^PR{media.speed}" if media.speed else ""
    return (
        f"^XA^PW{im.width}^LL{im.height}^LH0,0^LS0^LT{media.top}^MN{sensor}{heat}{speed}"
        f"^FO0,0^GFA,{len(raw)},{len(raw)},{stride},{''.join(rows)}^FS"
        f"{proof.native}^PQ{copies}^XZ\n"
    ).encode("ascii")


def preflight(sock):
    sock.sendall(b"~HS")
    reply = b""
    while reply.count(b"\x03") < 3:
        data = sock.recv(1024)
        if not data or len(reply) > 4096:
            raise OSError("Incomplete Zebra status")
        reply += data
    fields = [s.split(b",") for s in re.findall(rb"\x02([0-9,]+)\x03", reply)]
    if len(fields) != 3 or len(fields[0]) != 12 or len(fields[1]) != 11:
        raise ValueError("Unexpected Zebra status")
    a, b, _ = fields
    flags = [
        (a[1], "paper out"),
        (a[2], "paused"),
        (a[5], "buffer full"),
        (a[7], "partial job"),
        (b[2], "lid open"),
    ]
    if b[4] != b"0":
        flags.append((b[3], "ribbon out"))
    problems = [name for flag, name in flags if flag != b"0"]
    if problems:
        raise ValueError("Printer stopped – " + ", ".join(problems))


def dispatch(jobs, host="192.168.4.113", timeout=3.0):
    if not host.strip() or not 0 < timeout <= 60:
        raise ValueError("Check host and timeout")
    done = 0
    while done < len(jobs):
        for attempt in range(3):
            try:
                with socket.create_connection((host, 9100), timeout=timeout) as sock:
                    preflight(sock)
                    while done < len(jobs):
                        job = memoryview(jobs[done])
                        # A failed first send accepted no bytes. A partial send is ambiguous.
                        count = sock.send(job)
                        if not count:
                            raise OSError("Printer disconnected")
                        if count < len(job):
                            try:
                                sock.sendall(job[count:])
                            except OSError as exc:
                                raise RuntimeError(
                                    f"Row {done+1} interrupted. Check printer before retrying."
                                ) from exc
                        done += 1
                break
            except OSError as exc:
                if attempt == 2:
                    raise RuntimeError(
                        f"{done} rows sent. Check network, lid and stock. {exc}"
                    ) from exc
                time.sleep(0.35 * (attempt + 1))
    return f"Sent {done} format(s) to {host}. Check physical output."
