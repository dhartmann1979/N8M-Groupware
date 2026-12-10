"""🔑 WebAuthn / FIDO2 / passkeys (2.57) – checked by the server itself, without an extra package.

* CBOR (RFC 8949, the parts WebAuthn uses) and COSE keys (RFC 9053): ES256 (P-256, every security key and phone),
  EdDSA (Ed25519, e.g. some YubiKeys) and RS256 (Windows Hello).
* Registration: attestation "none" – like most websites the server trusts the key it is given at registration (the user is
  logged in), it does not check the manufacturer certificate.
* Login: type, challenge, origin, relying party (hash), user presence (UP), user verification (UV, PIN/biometrics – required
  for logging in with a passkey alone), signature and signature counter (a cloned key is refused).

Verification only uses public data – no secret is handled, so plain Python integer arithmetic is fine.
"""
from __future__ import annotations

import base64
import hashlib
import json
import struct
from typing import Any, Dict, List, Optional, Tuple


class WebAuthnError(Exception):
    """Message is shown to the user."""


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def unb64u(s: str) -> bytes:
    s = str(s or "")
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


# ---------------------------------------------------------------- CBOR
def cbor_decode(data: bytes, pos: int = 0, depth: int = 0) -> Tuple[Any, int]:
    if depth > 16:
        raise WebAuthnError("CBOR too deep")
    if pos >= len(data):
        raise WebAuthnError("CBOR truncated")
    ib = data[pos]
    pos += 1
    major, info = ib >> 5, ib & 0x1F
    if info < 24:
        val = info
    elif info in (24, 25, 26, 27):
        n = 1 << (info - 24)
        if pos + n > len(data):
            raise WebAuthnError("CBOR truncated")
        val = int.from_bytes(data[pos:pos + n], "big")
        pos += n
    else:
        raise WebAuthnError("CBOR: indefinite length not supported")
    if major == 0:
        return val, pos
    if major == 1:
        return -1 - val, pos
    if major in (2, 3):
        if pos + val > len(data):
            raise WebAuthnError("CBOR truncated")
        raw = data[pos:pos + val]
        if major == 2:
            return bytes(raw), pos + val
        try:
            return raw.decode("utf-8"), pos + val
        except UnicodeDecodeError:
            raise WebAuthnError("CBOR: invalid text")
    if major == 4:
        out = []
        for _ in range(val):
            item, pos = cbor_decode(data, pos, depth + 1)
            out.append(item)
        return out, pos
    if major == 5:
        m: Dict[Any, Any] = {}
        for _ in range(val):
            k, pos = cbor_decode(data, pos, depth + 1)
            if not isinstance(k, (int, str, bytes)):      # 2.58: a list or map as key → refused, not a crash
                raise WebAuthnError("CBOR: invalid map key")
            v, pos = cbor_decode(data, pos, depth + 1)
            m[k] = v
        return m, pos
    if major == 6:
        return cbor_decode(data, pos, depth + 1)          # tag: the value is enough here
    if major == 7:
        return {20: False, 21: True, 22: None, 23: None}.get(info if info < 24 else -1, val), pos
    raise WebAuthnError("CBOR: unknown type")


def cbor_encode(v: Any) -> bytes:
    """Only for the tests (building authenticator answers)."""
    def head(major: int, n: int) -> bytes:
        if n < 24:
            return bytes([(major << 5) | n])
        for info, size in ((24, 1), (25, 2), (26, 4), (27, 8)):
            if n < 1 << (8 * size):
                return bytes([(major << 5) | info]) + n.to_bytes(size, "big")
        raise ValueError("too big")
    if v is None:
        return b"\xf6"
    if isinstance(v, bool):
        return bytes([0xF5 if v else 0xF4])
    if isinstance(v, int):
        return head(0, v) if v >= 0 else head(1, -1 - v)
    if isinstance(v, bytes):
        return head(2, len(v)) + v
    if isinstance(v, str):
        b = v.encode()
        return head(3, len(b)) + b
    if isinstance(v, list):
        return head(4, len(v)) + b"".join(cbor_encode(x) for x in v)
    if isinstance(v, dict):
        return head(5, len(v)) + b"".join(cbor_encode(k) + cbor_encode(x) for k, x in v.items())
    raise ValueError(type(v))


# ---------------------------------------------------------------- P-256 (ES256)
P = 2 ** 256 - 2 ** 224 + 2 ** 192 + 2 ** 96 - 1
A = P - 3
B = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
G = (0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296,
     0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5)


def _ec_add(p1, p2):
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    (x1, y1), (x2, y2) = p1, p2
    if x1 == x2:
        if (y1 + y2) % P == 0:
            return None
        lam = (3 * x1 * x1 + A) * pow(2 * y1, -1, P) % P
    else:
        lam = (y2 - y1) * pow(x2 - x1, -1, P) % P
    x3 = (lam * lam - x1 - x2) % P
    return x3, (lam * (x1 - x3) - y1) % P


def _ec_mul(k: int, pt):
    out = None
    while k:
        if k & 1:
            out = _ec_add(out, pt)
        pt = _ec_add(pt, pt)
        k >>= 1
    return out


def _on_curve(pt) -> bool:
    x, y = pt
    return 0 <= x < P and 0 <= y < P and (y * y - (x * x * x + A * x + B)) % P == 0


def _der_sig(sig: bytes) -> Tuple[int, int]:
    try:
        if sig[0] != 0x30 or sig[1] != len(sig) - 2:
            raise ValueError
        pos, out = 2, []
        for _ in range(2):
            if sig[pos] != 0x02:
                raise ValueError
            n = sig[pos + 1]
            out.append(int.from_bytes(sig[pos + 2:pos + 2 + n], "big"))
            pos += 2 + n
        if pos != len(sig):
            raise ValueError
        return out[0], out[1]
    except (IndexError, ValueError):
        raise WebAuthnError("Invalid signature encoding")


def es256_verify(x: int, y: int, msg: bytes, sig: bytes) -> bool:
    r, s = _der_sig(sig)
    if not (1 <= r < N and 1 <= s < N) or not _on_curve((x, y)):
        return False
    e = int.from_bytes(hashlib.sha256(msg).digest(), "big")
    w = pow(s, -1, N)
    pt = _ec_add(_ec_mul(e * w % N, G), _ec_mul(r * w % N, (x, y)))
    return pt is not None and pt[0] % N == r


# ---------------------------------------------------------------- Ed25519 (EdDSA)
_EP = 2 ** 255 - 19
_EL = 2 ** 252 + 27742317777372353535851937790883648493
_ED = -121665 * pow(121666, -1, _EP) % _EP
_I = pow(2, (_EP - 1) // 4, _EP)


def _ed_xrecover(y: int, sign: int) -> Optional[int]:
    xx = (y * y - 1) * pow(_ED * y * y + 1, -1, _EP) % _EP
    x = pow(xx, (_EP + 3) // 8, _EP)
    if (x * x - xx) % _EP:
        x = x * _I % _EP
    if (x * x - xx) % _EP:
        return None
    if x & 1 != sign:
        x = _EP - x
    return x


def _ed_add(p1, p2):
    x1, y1, z1, t1 = p1
    x2, y2, z2, t2 = p2
    a = (y1 - x1) * (y2 - x2) % _EP
    b = (y1 + x1) * (y2 + x2) % _EP
    c = 2 * t1 * t2 * _ED % _EP
    d = 2 * z1 * z2 % _EP
    e, f, g, h = b - a, d - c, d + c, b + a
    return e * f % _EP, g * h % _EP, f * g % _EP, e * h % _EP


def _ed_mul(k: int, pt):
    out = (0, 1, 1, 0)
    while k:
        if k & 1:
            out = _ed_add(out, pt)
        pt = _ed_add(pt, pt)
        k >>= 1
    return out


def _ed_decode(b: bytes):
    if len(b) != 32:
        return None
    y = int.from_bytes(b, "little")
    sign = y >> 255
    y &= (1 << 255) - 1
    if y >= _EP:
        return None
    x = _ed_xrecover(y, sign)
    if x is None:
        return None
    return x, y, 1, x * y % _EP


def _ed_eq(p1, p2) -> bool:
    return (p1[0] * p2[2] - p2[0] * p1[2]) % _EP == 0 and (p1[1] * p2[2] - p2[1] * p1[2]) % _EP == 0


_EB = (_ed_xrecover(4 * pow(5, -1, _EP) % _EP, 0), 4 * pow(5, -1, _EP) % _EP)
_EB = (_EB[0], _EB[1], 1, _EB[0] * _EB[1] % _EP)


def ed25519_verify(pub: bytes, msg: bytes, sig: bytes) -> bool:
    if len(sig) != 64:
        return False
    a = _ed_decode(pub)
    r = _ed_decode(sig[:32])
    s = int.from_bytes(sig[32:], "little")
    if a is None or r is None or s >= _EL:
        return False
    k = int.from_bytes(hashlib.sha512(sig[:32] + pub + msg).digest(), "little") % _EL
    return _ed_eq(_ed_mul(s, _EB), _ed_add(r, _ed_mul(k, a)))


# ---------------------------------------------------------------- RSA (RS256)
_SHA256_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")


def rs256_verify(n: int, e: int, msg: bytes, sig: bytes) -> bool:
    k = (n.bit_length() + 7) // 8
    if len(sig) != k or not 2048 <= n.bit_length() <= 4096 or not 3 <= e < 2 ** 32:
        return False
    em = pow(int.from_bytes(sig, "big"), e, n).to_bytes(k, "big")
    want = _SHA256_PREFIX + hashlib.sha256(msg).digest()
    return em == b"\x00\x01" + b"\xff" * (k - len(want) - 3) + b"\x00" + want


# ---------------------------------------------------------------- COSE keys
ALGS = (-7, -8, -257)                     # ES256, EdDSA, RS256 – what the browser may offer


def cose_check(key: Dict[Any, Any]) -> int:
    alg = key.get(3)
    if alg == -7 and key.get(1) == 2 and key.get(-1) == 1 and len(key.get(-2) or b"") == 32 and len(key.get(-3) or b"") == 32:
        if not _on_curve((int.from_bytes(key[-2], "big"), int.from_bytes(key[-3], "big"))):
            raise WebAuthnError("Invalid key")
        return alg
    if alg == -8 and key.get(1) == 1 and key.get(-1) == 6 and len(key.get(-2) or b"") == 32:
        return alg
    if alg == -257 and key.get(1) == 3 and isinstance(key.get(-1), bytes) and isinstance(key.get(-2), bytes):
        if len(key[-1]) * 8 < 2048:
            raise WebAuthnError("RSA key too short")
        if len(key[-1]) > 512 or not 3 <= int.from_bytes(key[-2], "big") < 2 ** 32:     # 2.58: no huge keys (CPU)
            raise WebAuthnError("RSA key not supported")
        return alg
    raise WebAuthnError("This kind of key is not supported (ES256, EdDSA or RS256).")


def cose_verify(key: Dict[Any, Any], msg: bytes, sig: bytes) -> bool:
    alg = key.get(3)
    try:
        if alg == -7:
            return es256_verify(int.from_bytes(key[-2], "big"), int.from_bytes(key[-3], "big"), msg, sig)
        if alg == -8:
            return ed25519_verify(key[-2], msg, sig)
        if alg == -257:
            return rs256_verify(int.from_bytes(key[-1], "big"), int.from_bytes(key[-2], "big"), msg, sig)
    except WebAuthnError:
        return False
    return False


# ---------------------------------------------------------------- authenticator data
FLAG_UP, FLAG_UV, FLAG_BE, FLAG_BS, FLAG_AT, FLAG_ED = 0x01, 0x04, 0x08, 0x10, 0x40, 0x80


def parse_auth_data(ad: bytes) -> Dict[str, Any]:
    if len(ad) < 37:
        raise WebAuthnError("Authenticator data too short")
    out: Dict[str, Any] = {"rp_hash": ad[:32], "flags": ad[32], "count": struct.unpack(">I", ad[33:37])[0]}
    if ad[32] & FLAG_AT:
        if len(ad) < 55:
            raise WebAuthnError("Authenticator data too short")
        out["aaguid"] = ad[37:53]
        n = struct.unpack(">H", ad[53:55])[0]
        if n > 1023 or len(ad) < 55 + n:
            raise WebAuthnError("Invalid credential id")
        out["cred_id"] = ad[55:55 + n]
        key, end = cbor_decode(ad, 55 + n)
        if not isinstance(key, dict):
            raise WebAuthnError("Invalid public key")
        out["key"] = key
        out["key_cbor"] = ad[55 + n:end]
    return out


def _client_data(raw: bytes, typ: str, challenge: str, origins: List[str]) -> Dict[str, Any]:
    try:
        cd = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise WebAuthnError("Invalid client data")
    if cd.get("type") != typ:
        raise WebAuthnError("Wrong WebAuthn type")
    if not challenge or cd.get("challenge") != challenge:
        raise WebAuthnError("The request has expired – please try again.")
    if cd.get("origin") not in origins:
        raise WebAuthnError(f"Wrong origin {cd.get('origin')!r}")
    if cd.get("crossOrigin") is True:
        raise WebAuthnError("Cross-origin requests are not allowed")
    return cd


def rp_ok(rp_id: str, origin: str) -> bool:
    """Is rp_id allowed for this origin (https, or http on localhost)?"""
    from urllib.parse import urlsplit
    u = urlsplit(origin)
    host = (u.hostname or "").lower()
    if u.scheme != "https" and host not in ("localhost", "127.0.0.1"):
        return False
    return host == rp_id or host.endswith("." + rp_id)


def verify_registration(cred: Dict[str, Any], challenge: str, rp_id: str, origins: List[str],
                        need_uv: bool = False) -> Dict[str, Any]:
    """cred = PublicKeyCredential as JSON ({id, rawId, type, response: {clientDataJSON, attestationObject, transports}})."""
    resp = cred.get("response") or {}
    try:
        cdj, att = unb64u(resp.get("clientDataJSON")), unb64u(resp.get("attestationObject"))
    except (ValueError, TypeError):
        raise WebAuthnError("Invalid answer of the key")
    _client_data(cdj, "webauthn.create", challenge, origins)
    obj, _ = cbor_decode(att)
    if not isinstance(obj, dict) or not isinstance(obj.get("authData"), bytes):
        raise WebAuthnError("Invalid attestation")
    ad = parse_auth_data(obj["authData"])
    if ad["rp_hash"] != hashlib.sha256(rp_id.encode()).digest():
        raise WebAuthnError("The key was made for another website")
    if not ad["flags"] & FLAG_UP:
        raise WebAuthnError("Please touch the key")
    if need_uv and not ad["flags"] & FLAG_UV:
        raise WebAuthnError("The key did not check a PIN or fingerprint")
    if "key" not in ad:
        raise WebAuthnError("No key in the answer")
    alg = cose_check(ad["key"])
    if cred.get("rawId") and unb64u(cred["rawId"]) != ad["cred_id"]:
        raise WebAuthnError("Credential id does not match")
    transports = [t for t in (resp.get("transports") or []) if isinstance(t, str) and t.isalnum()][:6]
    return {"id": b64u(ad["cred_id"]), "public_key": b64u(ad["key_cbor"]), "alg": alg, "count": ad["count"],
            "aaguid": ad["aaguid"].hex(), "uv": bool(ad["flags"] & FLAG_UV), "backup": bool(ad["flags"] & FLAG_BE),
            "transports": transports}


def verify_assertion(cred: Dict[str, Any], challenge: str, rp_id: str, origins: List[str], public_key: str,
                     stored_count: int, need_uv: bool = False) -> Dict[str, Any]:
    resp = cred.get("response") or {}
    try:
        cdj, ad_raw, sig = unb64u(resp.get("clientDataJSON")), unb64u(resp.get("authenticatorData")), unb64u(resp.get("signature"))
    except (ValueError, TypeError):
        raise WebAuthnError("Invalid answer of the key")
    _client_data(cdj, "webauthn.get", challenge, origins)
    ad = parse_auth_data(ad_raw)
    if ad["rp_hash"] != hashlib.sha256(rp_id.encode()).digest():
        raise WebAuthnError("The key was made for another website")
    if not ad["flags"] & FLAG_UP:
        raise WebAuthnError("Please touch the key")
    if need_uv and not ad["flags"] & FLAG_UV:
        raise WebAuthnError("The key did not check a PIN or fingerprint")
    key, _ = cbor_decode(unb64u(public_key))
    if not cose_verify(key, ad_raw + hashlib.sha256(cdj).digest(), sig):
        raise WebAuthnError("Signature of the key is wrong")
    if ad["count"] and stored_count and ad["count"] <= stored_count:
        raise WebAuthnError("The key's counter went back – possibly a copied key. Blocked.")
    return {"count": ad["count"], "uv": bool(ad["flags"] & FLAG_UV),
            "user_handle": resp.get("userHandle") or ""}
