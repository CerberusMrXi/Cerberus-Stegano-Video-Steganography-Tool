"""Hide text or a file in a video's least significant bits, and get it back.

This replaces the hide/extract logic of video_steganography.py, which cannot read back
its own output: it saves the video with a lossy codec after setting the bits, and its
extractor does not undo the steps in the order the hider applied them. Files made by
the two are not interchangeable.

Layout in the video: one bit per sample, in order, over the raw yuv420p frames.
  header   magic "CERB", version, flags, payload length (8 bytes)
  payload  plain:     SHA-256 of content, content
           encrypted: scrypt salt (16), nonce (12), tag (16), AES-256-GCM content
  content  kind (T or F), name length (2 bytes), name, data
"""
import hashlib
import os
import re
import struct

import numpy as np
from Crypto.Cipher import AES

from common import Cancelled, Pipe, StegoError, VideoInfo, check_output, remove_quietly, size_text

HEADER = struct.Struct(">4sBBQ")
MAGIC, VERSION, ENCRYPTED = b"CERB", 1, 1
MP4_AUDIO = {"aac", "mp3", "ac3", "eac3", "alac"}
NATIVE = ("yuv420p", "yuvj420p")
NOTHING = ("No hidden data was found in this video.\n\nEither nothing was hidden in it with this app, or the "
           "video has been converted or re-uploaded since (YouTube, WhatsApp and so on), which destroys hidden data.")


def _key(password, salt):
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2 ** 15, r=8, p=1,
                          maxmem=64 * 1024 * 1024, dklen=32)


def pack(kind, name, data, password):
    raw_name = name.encode("utf-8")
    content = kind + struct.pack(">H", len(raw_name)) + raw_name + data
    if not password:
        payload = hashlib.sha256(content).digest() + content
        return HEADER.pack(MAGIC, VERSION, 0, len(payload)) + payload
    salt, nonce = os.urandom(16), os.urandom(12)
    header = HEADER.pack(MAGIC, VERSION, ENCRYPTED, 44 + len(content))
    cipher = AES.new(_key(password, salt), AES.MODE_GCM, nonce=nonce)
    cipher.update(header)
    sealed, tag = cipher.encrypt_and_digest(content)
    return header + salt + nonce + tag + sealed


def unpack(header, payload, password):
    flags = HEADER.unpack(header)[2]
    if flags & ENCRYPTED:
        if not password:
            raise StegoError("This video's hidden data is protected. Enter the password and try again.")
        cipher = AES.new(_key(password, payload[:16]), AES.MODE_GCM, nonce=payload[16:28])
        cipher.update(header)
        try:
            content = cipher.decrypt_and_verify(payload[44:], payload[28:44])
        except ValueError:
            raise StegoError("Wrong password, or the hidden data has been damaged.") from None
    else:
        content = payload[32:]
        if hashlib.sha256(content).digest() != payload[:32]:
            raise StegoError("Hidden data was found, but it has been damaged.")
    length = struct.unpack(">H", content[1:3])[0]
    return content[:1], content[3:3 + length].decode("utf-8"), content[3 + length:]


def frame_bytes(info):
    """Whole hidden bytes that fit in one frame (odd edges are cropped for yuv420p)."""
    return (info.width // 2 * 2) * (info.height // 2 * 2) * 3 // 2 // 8


def capacity(info):
    """Estimated room for content, allowing for the largest header and a long file name."""
    return max(0, frame_bytes(info) * info.frames - HEADER.size - 44 - 300)


def _reader(info, hiding):
    args = ["-i", info.path, "-map", f"0:{info.index}"]
    if hiding:
        args += ["-vf", "crop=trunc(iw/2)*2:trunc(ih/2)*2", "-fps_mode", "cfr", "-r", str(info.fps)]
        if info.pix_fmt not in NATIVE:
            args += ["-pix_fmt", "yuv420p"]
    else:
        args += ["-fps_mode", "passthrough"]
    # Native formats are passed through untouched: any conversion would alter the low bits.
    return Pipe(args + ["-f", "rawvideo", "-"], "r")


def _writer(info, output):
    size = f"{info.width // 2 * 2}x{info.height // 2 * 2}"
    args = ["-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", size, "-r", str(info.fps)] + info.colour
    args += ["-i", "-", "-i", info.path, "-map", "0:v", "-map", "1:a?", "-map_metadata", "1"]
    args += ["-c:v", "libx264", "-preset", "ultrafast", "-qp", "0"] + info.colour
    if re.fullmatch(r"[1-9]\d*:[1-9]\d*", info.sar) and info.sar != "1:1":
        args += ["-vf", "setsar=" + info.sar.replace(":", "/")]
    if output.lower().endswith(".mp4") and info.audio_codec not in MP4_AUDIO:
        args += ["-c:a", "aac", "-b:a", "192k"]
    else:
        args += ["-c:a", "copy"]
    return Pipe(args + [output], "w")


def hide(video, output, kind, name, data, password, progress, cancel):
    """Write a copy of the video with the data inside, and prove it reads back."""
    if not output.lower().endswith((".mkv", ".mp4")):
        raise StegoError("The new video's name must end in .mkv or .mp4.")
    part = check_output(output, video)
    info = VideoInfo(video)
    blob = pack(kind, name, data, password)
    step = frame_bytes(info)
    if info.frames and len(blob) > step * info.frames:
        raise StegoError(f"That is too big for this video. It can hold about {size_text(capacity(info))}; "
                         f"you are hiding {size_text(len(data))}.")
    try:
        with _reader(info, True) as source, _writer(info, part) as sink:
            size, done, position = (info.width // 2 * 2) * (info.height // 2 * 2) * 3 // 2, 0, 0
            while (raw := source.read(size)) is not None:
                if cancel.is_set():
                    raise Cancelled
                if position < len(blob):
                    bits = np.unpackbits(np.frombuffer(blob[position:position + step], np.uint8))
                    frame = np.frombuffer(raw, np.uint8).copy()
                    frame[:bits.size] = frame[:bits.size] & 0xFE | bits
                    raw = frame.tobytes()
                    position += step
                sink.write(raw)
                done += 1
                progress(0.9 * done / max(info.frames, done))
            if position < len(blob):
                raise StegoError("The video ended before all the data was hidden. Use a longer video.")
            sink.finish()
        progress(0.92, "Checking that the hidden data can be read back…")
        if extract(part, password, lambda *_: None, cancel) != (kind, name, data):
            raise StegoError("The check failed: the hidden data did not read back correctly, so nothing was saved.")
        os.replace(part, output)
    finally:
        remove_quietly(part)
    return output


def extract(video, password, progress, cancel):
    """Return (kind, name, data) hidden in the video."""
    info = VideoInfo(video)
    if info.pix_fmt not in NATIVE or info.width % 2 or info.height % 2:
        raise StegoError(NOTHING)
    step, size = frame_bytes(info), info.width * info.height * 3 // 2
    found, need = bytearray(), HEADER.size
    with _reader(info, False) as source:
        while len(found) < need:
            if cancel.is_set():
                raise Cancelled
            raw = source.read(size)
            if raw is None:
                raise StegoError("The video is cut short: part of the hidden data is missing."
                                 if need > HEADER.size else NOTHING)
            found += np.packbits(np.frombuffer(raw, np.uint8)[:step * 8] & 1).tobytes()
            if need == HEADER.size and len(found) >= need:
                magic, version, flags, length = HEADER.unpack(found[:need])
                if magic != MAGIC or version != VERSION:
                    raise StegoError(NOTHING)
                if length < (47 if flags & ENCRYPTED else 35):
                    raise StegoError("Hidden data was found, but it has been damaged.")
                need += length
            progress(min(1.0, len(found) / need))
        source.proc.kill()  # the rest of the video holds nothing
    return unpack(bytes(found[:HEADER.size]), bytes(found[HEADER.size:need]), password)


def save_file(folder, name, data):
    """Save under the original name, never outside the folder and never over another file."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).rstrip(". ") or "extracted_file"
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?", name):
        name = "_" + name
    stem, ext = os.path.splitext(name)
    number = 1
    while True:
        path = os.path.join(folder, name if number == 1 else f"{stem} ({number}){ext}")
        try:
            with open(path, "xb") as handle:
                handle.write(data)
            return path
        except FileExistsError:
            number += 1
