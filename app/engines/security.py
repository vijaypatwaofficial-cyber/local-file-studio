"""Offline cryptographic lock/unlock engine: AES-256 PDF, Office OOXML, and AES-256-GCM vaults."""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import re
import secrets
import struct
import zipfile
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
import msoffcrypto
from pypdf import PdfReader, PdfWriter
from pypdf.constants import UserAccessPermissions
from pypdf.errors import PdfReadError

_VAULT_MAGIC = b"LFSENC1\x00"
_VAULT_CHUNK_SIZE = 1024 * 1024
_MAX_HEADER_BYTES = 65536
_SCRYPT_N = 32768
_SCRYPT_R = 8
_SCRYPT_P = 1


def _require_password(password: str | None) -> str:
    if not password:
        raise ValueError("Password cannot be empty.")
    return password


def _sanitize_leaf_name(raw_name: str) -> str:
    cleaned = raw_name.replace("\x00", "").replace("\\", "/")
    base = cleaned.rsplit("/", 1)[-1].strip()
    base = base.replace("..", "_")
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", base).strip(" .")
    return base or "unlocked_file"


def is_pdf_encrypted(path: Path) -> bool:
    """Return True if path is a password-encrypted PDF."""
    try:
        reader = PdfReader(str(path))
        return bool(reader.is_encrypted)
    except Exception:
        return False


def lock_pdf(
    src: Path,
    dst: Path,
    user_password: str,
    owner_password: str | None = None,
    allow_print: bool = True,
    allow_copy: bool = True,
    allow_modify: bool = False,
) -> Path:
    """Encrypt a PDF using AES-256 with configurable permission flags."""
    pwd = _require_password(user_password)
    try:
        reader = PdfReader(str(src))
        _ = len(reader.pages)
    except (PdfReadError, OSError, ValueError, Exception) as exc:
        raise ValueError(f"Invalid or corrupted PDF: {src.name}") from exc

    if reader.is_encrypted:
        raise ValueError("PDF is already password-protected; unlock it first.")

    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)

    perm = UserAccessPermissions(0)
    if allow_print:
        perm |= UserAccessPermissions.PRINT | UserAccessPermissions.PRINT_TO_REPRESENTATION
    if allow_copy:
        perm |= UserAccessPermissions.EXTRACT | UserAccessPermissions.EXTRACT_TEXT_AND_GRAPHICS
    if allow_modify:
        perm |= (
            UserAccessPermissions.MODIFY
            | UserAccessPermissions.ADD_OR_MODIFY
            | UserAccessPermissions.FILL_FORM_FIELDS
            | UserAccessPermissions.ASSEMBLE_DOC
        )

    restricted = not (allow_print and allow_copy and allow_modify)
    resolved_owner = owner_password or (secrets.token_urlsafe(32) if restricted else pwd)
    writer.encrypt(
        user_password=pwd,
        owner_password=resolved_owner,
        algorithm="AES-256",
        permissions_flag=perm,
    )

    dst.parent.mkdir(parents=True, exist_ok=True)
    with open(dst, "wb") as fh:
        writer.write(fh)
    return dst


def unlock_pdf(src: Path, dst: Path, password: str) -> Path:
    """Decrypt a password-protected PDF cleanly into a new unlocked PDF."""
    pwd = _require_password(password)
    try:
        reader = PdfReader(str(src))
    except (PdfReadError, OSError, ValueError, Exception) as exc:
        raise ValueError(f"Invalid or corrupted PDF: {src.name}") from exc

    if not reader.is_encrypted:
        raise ValueError("PDF is not password-protected.")

    res = reader.decrypt(pwd)
    if int(res) == 0:
        raise ValueError("Incorrect password for PDF.")

    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)

    dst.parent.mkdir(parents=True, exist_ok=True)
    with open(dst, "wb") as fh:
        writer.write(fh)
    return dst


def is_office_encrypted(path: Path) -> bool:
    """Return True if a .docx/.pptx/.xlsx file uses native Office password encryption."""
    try:
        with open(path, "rb") as fh:
            off = msoffcrypto.OfficeFile(fh)
            return bool(off.is_encrypted())
    except Exception:
        return False


def lock_office_file(src: Path, dst: Path, password: str) -> Path:
    """Encrypt an unencrypted OOXML (.docx/.pptx/.xlsx) file with Office Agile AES encryption."""
    pwd = _require_password(password)
    if is_office_encrypted(src):
        raise ValueError("Office document is already password-protected; unlock it first.")
    try:
        with zipfile.ZipFile(src, "r") as zf:
            _ = zf.namelist()
    except Exception as exc:
        raise ValueError(f"Invalid or corrupted Office file: {src.name}") from exc

    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp_dst = dst.with_suffix(dst.suffix + ".tmp")
    try:
        with open(src, "rb") as fin, open(tmp_dst, "wb") as fout:
            off = msoffcrypto.OfficeFile(fin)
            off.encrypt(pwd, fout)
        os.replace(tmp_dst, dst)
    except Exception as exc:
        tmp_dst.unlink(missing_ok=True)
        raise ValueError(f"Could not encrypt Office file '{src.name}': {exc}") from exc
    return dst


def unlock_office_file(src: Path, dst: Path, password: str) -> Path:
    """Decrypt a password-protected Office (.docx/.pptx/.xlsx) document."""
    pwd = _require_password(password)
    if not is_office_encrypted(src):
        raise ValueError("Office document is not password-protected.")

    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp_dst = dst.with_suffix(dst.suffix + ".tmp")
    try:
        with open(src, "rb") as fin, open(tmp_dst, "wb") as fout:
            off = msoffcrypto.OfficeFile(fin)
            off.load_key(password=pwd)
            off.decrypt(fout, verify_integrity=True)
        os.replace(tmp_dst, dst)
    except Exception as exc:
        tmp_dst.unlink(missing_ok=True)
        raise ValueError("Incorrect password or corrupted Office file.") from exc
    return dst


def is_vault_file(path: Path) -> bool:
    """Return True if path begins with the LFSENC1 authenticated vault header."""
    try:
        with open(path, "rb") as fh:
            return fh.read(len(_VAULT_MAGIC)) == _VAULT_MAGIC
    except OSError:
        return False


def _derive_scrypt_key(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    kdf = Scrypt(salt=salt, length=32, n=n, r=r, p=p)
    return kdf.derive(password.encode("utf-8"))


def _chunk_nonce(base_nonce: bytes, index: int) -> bytes:
    idx_bytes = index.to_bytes(12, "big")
    return bytes(a ^ b for a, b in zip(base_nonce, idx_bytes))


def _read_vault_header(fh: Any) -> tuple[dict[str, Any], bytes]:
    magic = fh.read(len(_VAULT_MAGIC))
    if magic != _VAULT_MAGIC:
        raise ValueError("Invalid or corrupted encrypted vault file.")
    len_bytes = fh.read(4)
    if len(len_bytes) != 4:
        raise ValueError("Invalid or corrupted encrypted vault header.")
    (header_len,) = struct.unpack(">I", len_bytes)
    if header_len < 2 or header_len > _MAX_HEADER_BYTES:
        raise ValueError("Invalid or corrupted encrypted vault header size.")
    raw_json = fh.read(header_len)
    if len(raw_json) != header_len:
        raise ValueError("Truncated encrypted vault header.")
    try:
        header = json.loads(raw_json.decode("utf-8"))
    except Exception as exc:
        raise ValueError("Invalid or corrupted encrypted vault metadata.") from exc
    if not isinstance(header, dict) or header.get("v") != 1 or header.get("kdf") != "scrypt":
        raise ValueError("Unsupported encrypted vault version.")
    n = int(header.get("n", 0))
    r = int(header.get("r", 0))
    p = int(header.get("p", 0))
    chunk_size = int(header.get("chunk_size", _VAULT_CHUNK_SIZE))
    if not (1024 <= n <= 131072 and (n & (n - 1)) == 0 and 1 <= r <= 16 and 1 <= p <= 4):
        raise ValueError("Invalid KDF parameters in encrypted vault.")
    if not (1024 <= chunk_size <= 8 * 1024 * 1024):
        raise ValueError("Invalid chunk size in encrypted vault.")
    header["orig_name"] = _sanitize_leaf_name(str(header.get("orig_name", "unlocked_file")))
    return header, magic + len_bytes + raw_json


def inspect_vault_file(path: Path) -> dict[str, Any]:
    """Read and validate public metadata from a .lfsenc vault without decrypting."""
    try:
        with open(path, "rb") as fh:
            header, _ = _read_vault_header(fh)
        return {
            "orig_name": header["orig_name"],
            "orig_size": int(header.get("orig_size", 0)),
            "kdf": header["kdf"],
        }
    except OSError as exc:
        raise ValueError(f"Could not read vault file: {path.name}") from exc


def lock_vault_file(
    src: Path,
    dst: Path,
    password: str,
    orig_filename: str | None = None,
) -> Path:
    """Encrypt any file with Scrypt + chunked AES-256-GCM authentication."""
    pwd = _require_password(password)
    orig_size = src.stat().st_size
    safe_name = _sanitize_leaf_name(orig_filename or src.name)
    salt = os.urandom(16)
    base_nonce = os.urandom(12)

    header = {
        "v": 1,
        "kdf": "scrypt",
        "n": _SCRYPT_N,
        "r": _SCRYPT_R,
        "p": _SCRYPT_P,
        "chunk_size": _VAULT_CHUNK_SIZE,
        "salt": base64.b64encode(salt).decode("ascii"),
        "nonce": base64.b64encode(base_nonce).decode("ascii"),
        "orig_name": safe_name,
        "orig_size": orig_size,
    }
    raw_json = json.dumps(header, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    header_frame = _VAULT_MAGIC + struct.pack(">I", len(raw_json)) + raw_json

    key = _derive_scrypt_key(pwd, salt, _SCRYPT_N, _SCRYPT_R, _SCRYPT_P)
    aes = AESGCM(key)

    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp_dst = dst.with_suffix(dst.suffix + ".tmp")
    try:
        with open(src, "rb") as fin, open(tmp_dst, "wb") as fout:
            fout.write(header_frame)
            chunk_idx = 0
            if orig_size == 0:
                aad = header_frame + struct.pack(">Q?", 0, True)
                ct = aes.encrypt(_chunk_nonce(base_nonce, 0), b"", aad)
                fout.write(struct.pack(">I", len(ct)))
                fout.write(ct)
            else:
                bytes_read = 0
                while True:
                    plain = fin.read(_VAULT_CHUNK_SIZE)
                    if not plain:
                        break
                    bytes_read += len(plain)
                    is_last = bytes_read >= orig_size
                    aad = header_frame + struct.pack(">Q?", chunk_idx, is_last)
                    ct = aes.encrypt(_chunk_nonce(base_nonce, chunk_idx), plain, aad)
                    fout.write(struct.pack(">I", len(ct)))
                    fout.write(ct)
                    chunk_idx += 1
        os.replace(tmp_dst, dst)
    except Exception:
        tmp_dst.unlink(missing_ok=True)
        raise
    return dst


def unlock_vault_file(src: Path, out_dir: Path, password: str) -> Path:
    """Authenticate and decrypt a .lfsenc vault back to its sanitized original filename."""
    pwd = _require_password(password)
    out_dir.mkdir(parents=True, exist_ok=True)

    with open(src, "rb") as fh:
        header, header_frame = _read_vault_header(fh)
        salt = base64.b64decode(header["salt"])
        base_nonce = base64.b64decode(header["nonce"])
        if len(salt) != 16 or len(base_nonce) != 12:
            raise ValueError("Invalid salt or nonce in encrypted vault.")
        key = _derive_scrypt_key(pwd, salt, int(header["n"]), int(header["r"]), int(header["p"]))
        aes = AESGCM(key)

        safe_name = _sanitize_leaf_name(header["orig_name"])
        final_path = (out_dir / safe_name).resolve()
        if not final_path.is_relative_to(out_dir.resolve()):
            raise ValueError("Unsafe filename inside encrypted vault.")
        tmp_out = out_dir / f".dec_{secrets.token_hex(6)}_{safe_name}"

        orig_size = int(header.get("orig_size", 0))
        chunk_idx = 0
        total_plain = 0
        saw_eof_flag = False

        try:
            with open(tmp_out, "wb") as fout:
                while True:
                    len_buf = fh.read(4)
                    if not len_buf:
                        break
                    if len(len_buf) != 4:
                        raise ValueError("Incorrect password or corrupted encrypted vault.")
                    (ct_len,) = struct.unpack(">I", len_buf)
                    if ct_len < 16 or ct_len > int(header["chunk_size"]) + 1024:
                        raise ValueError("Incorrect password or corrupted encrypted vault.")
                    ct = fh.read(ct_len)
                    if len(ct) != ct_len:
                        raise ValueError("Incorrect password or corrupted encrypted vault.")

                    # Probe whether this is the final frame
                    next_peek = fh.read(1)
                    is_last = len(next_peek) == 0
                    if next_peek:
                        fh.seek(-1, os.SEEK_CUR)

                    aad = header_frame + struct.pack(">Q?", chunk_idx, is_last)
                    try:
                        plain = aes.decrypt(_chunk_nonce(base_nonce, chunk_idx), ct, aad)
                    except InvalidTag as exc:
                        raise ValueError("Incorrect password or corrupted encrypted file.") from exc

                    fout.write(plain)
                    total_plain += len(plain)
                    chunk_idx += 1
                    if is_last:
                        saw_eof_flag = True
                        break

                if not saw_eof_flag or total_plain != orig_size:
                    raise ValueError("Incorrect password or corrupted encrypted vault.")

            os.replace(tmp_out, final_path)
            return final_path
        except Exception:
            tmp_out.unlink(missing_ok=True)
            raise
