#!/usr/bin/env python3
"""Show or switch the hidden "more exposure" setting (90 s and 120 s) of a ZWO Seestar.

    python3 seestar_link.py status
    python3 seestar_link.py on
    python3 seestar_link.py off

On Windows or Linux, with the official Android app's file (APK) beside it:

    py seestar_link.py on --app Seestar.apk

The switch is ZWO's own. The official app offers 90 s and 120 s while it is on and EQ mode is active,
but app 3.5.0 has no menu entry for it. This script changes that one setting and nothing else.

Tested on one Seestar S50 Pro only, with the firmware that comes with app 3.5.0.
Not affiliated with ZWO. Use it at your own risk, on your own telescope.

Needs: Python 3.8 or newer, the telescope and the computer in the same network, and the official Seestar
app: installed on this Mac, or its Android file (APK). The script reads the app's sign-in key from there;
no key is included here.
"""
import argparse
import base64
import hashlib
import hmac
import io
import json
import os
import re
import select
import socket
import struct
import subprocess
import sys
import time
import zipfile

PORT = 4700
APP_KEY = "/Applications/Seestar.app/Wrapper/Seestar.app/my_private.pem"
NC = "/usr/bin/nc"


class Problem(Exception):
    pass


class Refused(Problem):
    pass


# --- RSA: the key file, signing, opening the session envelope ---

def der_items(data):
    items, i = [], 0
    while i < len(data):
        tag, size = data[i], data[i + 1]
        i += 2
        if size & 0x80:
            n = size & 0x7F
            size = int.from_bytes(data[i:i + n], "big")
            i += n
        items.append((tag, data[i:i + size]))
        i += size
    return items


def parse_key(pkcs1, body):
    seq = der_items(base64.b64decode(re.sub(rb"[^A-Za-z0-9+/=]", b"", body.replace(b"\\n", b""))))[0][1]
    if not pkcs1:  # PKCS#8 wraps the RSA key
        seq = der_items(der_items(seq)[2][1])[0][1]
    ints = [int.from_bytes(v, "big") for _, v in der_items(seq)]
    return ints[1], ints[3]  # modulus, private exponent


def keys_in(data):
    found = []
    for m in re.finditer(rb"-----BEGIN (RSA )?PRIVATE KEY-----([A-Za-z0-9+/=\s\\]{200,8000}?)-----END", data):
        try:
            found.append(parse_key(bool(m[1]), m[2]))
        except (ValueError, IndexError):
            pass
    return found


def keys_in_app(data, depth=0):
    """The keys in an APK, or in a bundle of APKs (.xapk, .apkm, .apks)."""
    found = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for name in z.namelist():
            low = name.lower()
            if low.endswith(".apk") and depth < 2:
                found += keys_in_app(z.read(name), depth + 1)
            elif low.endswith((".so", ".pem", ".dex", ".key")):
                found += keys_in(z.read(name))
    return found


def load_keys(path):
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as e:
        raise Problem(f"cannot read {path}: {e.strerror}. Install the official Seestar app on this Mac, "
                      "or give its Android file: --app Seestar.apk")
    try:
        found = keys_in_app(data) if data[:2] == b"PK" else keys_in(data)
    except zipfile.BadZipFile:
        raise Problem(f"{path} is damaged; load it again")
    if not found:
        raise Problem(f"no sign-in key found in {path}. Is it the official Seestar app?")
    return list(dict.fromkeys(found))


def rsa_private(key, number):
    n, d = key
    return pow(number, d, n).to_bytes((n.bit_length() + 7) // 8, "big")


def sign_sha1(key, data):
    size = (key[0].bit_length() + 7) // 8
    digest = bytes.fromhex("3021300906052b0e03021a05000414") + hashlib.sha1(data).digest()
    padded = b"\x00\x01" + b"\xff" * (size - len(digest) - 3) + b"\x00" + digest
    return rsa_private(key, int.from_bytes(padded, "big"))


def xor(a, b):
    return bytes(x ^ y for x, y in zip(a, b))


def mgf1(seed, size):
    out, i = b"", 0
    while len(out) < size:
        out += hashlib.sha256(seed + struct.pack(">I", i)).digest()
        i += 1
    return out[:size]


def open_envelope(key, data, label):
    em = rsa_private(key, int.from_bytes(data, "big"))
    seed = xor(em[1:33], mgf1(em[33:], 32))
    db = xor(em[33:], mgf1(seed, len(em) - 33))
    if em[0] != 0 or db[:32] != hashlib.sha256(label).digest():
        raise Problem("the telescope's session envelope could not be opened; its firmware may use another format")
    return db[db.index(b"\x01", 32) + 1:]


# --- AES-128-GCM ---

def _sbox():
    box, p, q = [0] * 256, 1, 1
    while True:
        p = p ^ ((p << 1) & 255) ^ (0x1B if p & 128 else 0)
        q ^= q << 1
        q ^= q << 2
        q ^= q << 4
        q &= 255
        if q & 128:
            q ^= 9
        rot = lambda s: ((q << s) | (q >> (8 - s))) & 255
        box[p] = q ^ rot(1) ^ rot(2) ^ rot(3) ^ rot(4) ^ 0x63
        if p == 1:
            box[0] = 0x63
            return box


SBOX = _sbox()


def _double(b):
    return ((b << 1) ^ (0x1B if b & 128 else 0)) & 255


def _round_keys(key):
    words, rcon = [list(key[i:i + 4]) for i in range(0, 16, 4)], 1
    for i in range(4, 44):
        w = list(words[i - 1])
        if i % 4 == 0:
            w = [SBOX[b] for b in w[1:] + w[:1]]
            w[0] ^= rcon
            rcon = _double(rcon)
        words.append([a ^ b for a, b in zip(words[i - 4], w)])
    return [sum(words[i:i + 4], []) for i in range(0, 44, 4)]


def _aes(keys, block):
    s = [a ^ b for a, b in zip(block, keys[0])]
    for r in range(1, 11):
        s = [SBOX[s[(i + 4 * (i % 4)) % 16]] for i in range(16)]
        if r < 10:
            mixed = []
            for c in range(0, 16, 4):
                a = s[c:c + 4]
                t = a[0] ^ a[1] ^ a[2] ^ a[3]
                mixed += [a[i] ^ t ^ _double(a[i] ^ a[(i + 1) % 4]) for i in range(4)]
            s = mixed
        s = [a ^ b for a, b in zip(s, keys[r])]
    return bytes(s)


def _ghash_mul(x, y):
    z = 0
    for i in range(127, -1, -1):
        if (x >> i) & 1:
            z ^= y
        y = (y >> 1) ^ ((0xE1 << 120) if y & 1 else 0)
    return z


def aes_gcm(key, iv, data, aad, decrypt=False):
    """Returns (output, tag)."""
    keys = _round_keys(key)
    h = int.from_bytes(_aes(keys, bytes(16)), "big")
    out = b"".join(xor(data[i:i + 16], _aes(keys, iv + struct.pack(">I", 2 + i // 16))) for i in range(0, len(data), 16))
    cipher, y = (data if decrypt else out), 0
    for part in (aad, cipher):
        for i in range(0, len(part), 16):
            y = _ghash_mul(y ^ int.from_bytes(part[i:i + 16].ljust(16, b"\0"), "big"), h)
    y = _ghash_mul(y ^ ((len(aad) * 8) << 64 | len(cipher) * 8), h)
    return out, xor(y.to_bytes(16, "big"), _aes(keys, iv + b"\0\0\0\1"))


# --- the encrypted messages of newer firmware ("rpc1") ---

class Session:
    CONTEXT = b"".join(struct.pack(">H", len(s)) + s for s in (b"json", b"", b"", b""))

    def __init__(self, secret):
        self.id, self.seq, self.keys = secret[:16], 0, {}
        prk = hmac.new(secret[:16], secret[16:48], "sha256").digest()
        for way in (b"c2s", b"s2c"):
            self.keys[way] = hmac.new(prk, b"seestar-rpc-v1/json/" + way + b"\x01", "sha256").digest()[:20]

    def seal(self, message):
        self.seq += 1
        key, seq = self.keys[b"c2s"], struct.pack(">Q", self.seq)
        head = self.id + seq + key[16:] + seq
        body, tag = aes_gcm(key[:16], head[24:], message, b"seestar-field-v1\x00" + head + self.CONTEXT)
        return b"rpc1:" + base64.b64encode(head + body + tag)

    def open(self, line):
        raw = base64.b64decode(line[5:])
        head, body, tag = raw[:36], raw[36:-16], raw[-16:]
        out, want = aes_gcm(self.keys[b"s2c"][:16], head[24:], body, b"seestar-field-v1\x01" + head + self.CONTEXT, True)
        if not hmac.compare_digest(tag, want):
            raise Problem("a message of the telescope could not be verified")
        return out


# --- the connection ---

class Telescope:
    def __init__(self, host):
        self.buffer, self.session, self.next_id, self.proc, self.sock = b"", None, 1000, None, None
        if sys.platform == "darwin" and os.path.exists(NC):
            # macOS keeps many Python builds off the local network without a word; its own nc is let through.
            self.proc = subprocess.Popen([NC, "-G", "5", host, str(PORT)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL, start_new_session=True)
        else:
            try:
                self.sock = socket.create_connection((host, PORT), 5)
            except OSError as e:
                raise Problem(f"cannot reach the telescope at {host}: {e}")

    def _send(self, data):
        try:
            if self.proc:
                self.proc.stdin.write(data)
                self.proc.stdin.flush()
            else:
                self.sock.sendall(data)
        except OSError:
            raise Problem("the telescope closed the connection")

    def _receive(self, seconds):
        source = self.proc.stdout if self.proc else self.sock
        if not select.select([source], [], [], seconds)[0]:
            return
        data = os.read(source.fileno(), 65536) if self.proc else self.sock.recv(65536)
        if not data:
            raise Problem("no connection to the telescope. Is it on, in the same network, and is the address right (--host)?")
        self.buffer += data

    def call(self, method, params=None, seconds=12):
        self.next_id += 1
        request = {"id": self.next_id, "method": method}
        if params is not None:
            request["params"] = params
        data = json.dumps(request, separators=(",", ":")).encode()
        self._send((self.session.seal(data) if self.session else data) + b"\r\n")
        end = time.time() + seconds
        while time.time() < end:
            while b"\r\n" in self.buffer:
                line, self.buffer = self.buffer.split(b"\r\n", 1)
                if self.session and line.startswith(b"rpc1:"):
                    line = self.session.open(line)
                try:
                    answer = json.loads(line)
                except ValueError:
                    continue
                if answer.get("id") == request["id"]:
                    if answer.get("code", 0) != 0:
                        raise Refused(f"the telescope refused {method}: {answer.get('error')} (code {answer.get('code')})")
                    return answer.get("result")
            self._receive(0.3)
        raise Problem(f"the telescope gave no answer to {method}")

    def sign_in(self, key):
        challenge = self.call("get_verify_str")["str"]
        signature = base64.b64encode(sign_sha1(key, challenge.encode())).decode()
        result = self.call("verify_client", {"sign": signature, "data": challenge})
        envelope = result.get("key_envelope") if isinstance(result, dict) else None
        if envelope:
            label = b"seestar-rpc-envelope-v1:" + challenge.encode()
            self.session = Session(open_envelope(key, base64.b64decode(envelope["data"]), label))

    def close(self):
        if self.proc:
            self.proc.terminate()
        if self.sock:
            self.sock.close()


def more_exposure(scope):
    exp = scope.call("get_setting").get("exp_ms") or {}
    if not isinstance(exp.get("more_exposure"), bool):
        raise Problem("this telescope's firmware does not have the setting. Update the app and the firmware first.")
    return exp["more_exposure"]


def main():
    p = argparse.ArgumentParser(description="Show or switch the Seestar's hidden 90 s and 120 s exposures.")
    p.add_argument("action", choices=("status", "on", "off"))
    p.add_argument("--host", default="SeeStar.local", help="the telescope's address (default: SeeStar.local)")
    p.add_argument("--app", default=APP_KEY, help="the official Android app's file, such as Seestar.apk "
                   "(default: the app on this Mac)")
    a = p.parse_args()
    keys = load_keys(a.app)
    for i, key in enumerate(keys):
        scope = Telescope(a.host)
        try:
            scope.sign_in(key)
            break
        except Refused:
            scope.close()
            if i == len(keys) - 1:
                raise
    try:
        now, want = more_exposure(scope), a.action == "on"
        if a.action == "status" or now == want:
            print(f"more exposure is {'on' if now else 'off'}" + ("" if a.action == "status" else " already, nothing changed"))
            return
        scope.call("set_setting", {"exp_ms": {"more_exposure": want}})
        if more_exposure(scope) != want:
            raise Problem("the telescope answered, but kept the old value")
        print(f"more exposure is now {'on' if want else 'off'}")
        if want:
            print("Close the Seestar app, open it again and switch EQ mode on: 90 s and 120 s stand beside 60 s.")
    finally:
        scope.close()


if __name__ == "__main__":
    try:
        main()
    except Problem as e:
        sys.exit(f"error: {e}")
    except KeyboardInterrupt:
        sys.exit(1)
