"""
纯 Python 实现 miIO 协议（无第三方依赖）
支持 get_properties / set_properties
"""
import hashlib
import json
import socket
import struct
import time
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad, unpad

# pip install pycryptodome
# 如果没有，退回到 cryptography 库


def _md5(data: bytes) -> bytes:
    return hashlib.md5(data).digest()


class MiIODevice:
    PORT = 54321
    HELLO = bytes.fromhex("21310020ffffffffffffffffffffffffffffffffffffffffffffffffffffffff")

    def __init__(self, ip: str, token: str, timeout: float = 5.0):
        self.ip = ip
        self.token = bytes.fromhex(token)
        self.timeout = timeout
        self._key = _md5(self.token)
        self._iv  = _md5(self._key + self.token)
        self._device_id = 0
        self._server_stamp = 0
        self._stamp_delta  = 0
        self._msg_id = 1
        self._handshaked = False

    # ── 握手 ──────────────────────────────────────────
    def handshake(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(self.timeout)
        sock.sendto(self.HELLO, (self.ip, self.PORT))
        data, _ = sock.recvfrom(1024)
        sock.close()
        # parse header
        magic, length, unknown, device_id, stamp, md5 = struct.unpack_from(">HHI I I 16s", data)
        self._device_id   = device_id
        self._server_stamp = stamp
        self._stamp_delta  = int(time.time()) - stamp
        self._handshaked   = True

    # ── 加解密 ────────────────────────────────────────
    def _encrypt(self, plaintext: bytes) -> bytes:
        cipher = AES.new(self._key, AES.MODE_CBC, self._iv)
        return cipher.encrypt(pad(plaintext, 16))

    def _decrypt(self, ciphertext: bytes) -> bytes:
        cipher = AES.new(self._key, AES.MODE_CBC, self._iv)
        return unpad(cipher.decrypt(ciphertext), 16)

    # ── 构包 ──────────────────────────────────────────
    def _build_packet(self, payload_json: str) -> bytes:
        if not self._handshaked:
            self.handshake()
        stamp = int(time.time()) - self._stamp_delta
        payload = self._encrypt(payload_json.encode())
        length  = 32 + len(payload)
        header  = struct.pack(">HHI I I",
                              0x2131, length, 0,
                              self._device_id, stamp)
        checksum = _md5(header + self.token + payload)
        return header + checksum + payload

    # ── 解包 ──────────────────────────────────────────
    def _parse_packet(self, data: bytes) -> dict:
        payload_enc = data[32:]
        payload = self._decrypt(payload_enc)
        return json.loads(payload.decode().rstrip("\x00"))

    # ── 发送 ──────────────────────────────────────────
    def send(self, method: str, params=None):
        msg_id = self._msg_id
        self._msg_id += 1
        payload = json.dumps({"id": msg_id, "method": method,
                              "params": params or []},
                             ensure_ascii=False)
        pkt = self._build_packet(payload)
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(self.timeout)
        sock.sendto(pkt, (self.ip, self.PORT))
        resp_raw, _ = sock.recvfrom(4096)
        sock.close()
        resp = self._parse_packet(resp_raw)
        return resp.get("result", resp)
