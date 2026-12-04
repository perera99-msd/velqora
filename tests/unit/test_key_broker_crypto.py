"""Unit tests for Key Broker envelope crypto, length-prefixed AAD, secrets, and LocalKmsProvider."""

from __future__ import annotations

import base64
import json
import os
import threading
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from app.core.config import BrokerSettings, KeyRef
from app.core.crypto import (
    compute_fingerprint,
    compute_masked_preview,
    decrypt_api_key,
    encode_aad,
    encrypt_api_key,
    generate_dek,
)
from app.core.kms import AwsKmsProvider, LocalKmsProvider, build_kms_provider
from app.core.secrets import SecretBytes, SecretStr, redact_sensitive
from cryptography.exceptions import InvalidTag
from gen_service_keypair import generate_and_write_env_local


def test_aes_gcm_round_trip_and_aad_tamper_fails() -> None:
    dek = generate_dek()
    user_a = str(uuid.uuid4())
    user_b = str(uuid.uuid4())
    key_id = str(uuid.uuid4())
    secret = SecretStr("gsk_local_roundtrip_1234")

    ciphertext, nonce = encrypt_api_key(
        dek,
        secret,
        user_id=user_a,
        provider_id="groq",
        key_id=key_id,
    )
    recovered = decrypt_api_key(
        dek,
        ciphertext,
        nonce,
        user_id=user_a,
        provider_id="groq",
        key_id=key_id,
    )
    assert recovered == secret

    # Moving ciphertext to another user_id, provider_id, or key_id MUST fail GCM verification
    with pytest.raises(InvalidTag):
        decrypt_api_key(
            dek, ciphertext, nonce, user_id=user_b, provider_id="groq", key_id=key_id
        )
    with pytest.raises(InvalidTag):
        decrypt_api_key(
            dek, ciphertext, nonce, user_id=user_a, provider_id="openai", key_id=key_id
        )
    with pytest.raises(InvalidTag):
        decrypt_api_key(
            dek,
            ciphertext,
            nonce,
            user_id=user_a,
            provider_id="groq",
            key_id=str(uuid.uuid4()),
        )


def test_encode_aad_length_prefix_prevents_delimiter_ambiguity() -> None:
    aad_1 = encode_aad("user||groq", "provider", "key")
    aad_2 = encode_aad("user", "groq||provider", "key")
    assert aad_1 != aad_2

    aad_unicode = encode_aad("usr-λ", "prov", "key-1")
    assert aad_unicode.startswith(b"velqora:vault:aad:v1")

    with pytest.raises(ValueError):
        encode_aad("", "groq", "key")


def test_nonce_uniqueness_across_many_encryptions() -> None:
    dek = generate_dek()
    user_id = str(uuid.uuid4())
    key_id = str(uuid.uuid4())
    secret = SecretStr("gsk_nonce_uniqueness_test")

    nonces: set[bytes] = set()
    for _ in range(1000):
        _, nonce = encrypt_api_key(
            dek,
            secret,
            user_id=user_id,
            provider_id="groq",
            key_id=key_id,
        )
        assert len(nonce) == 12
        nonces.add(nonce)

    assert len(nonces) == 1000


def test_secret_wrappers_and_redaction() -> None:
    s = SecretStr("gsk_sensitive_value_9999")
    b = SecretBytes(b"\x01\x02\x03\x04")
    assert str(s) == "[REDACTED]"
    assert repr(s) == "[REDACTED]"
    assert f"{s}" == "[REDACTED]"
    assert str(b) == "[REDACTED]"
    assert repr(b) == "[REDACTED]"
    assert f"{b}" == "[REDACTED]"
    assert compute_masked_preview(s) == "...9999"
    assert len(compute_fingerprint(s)) == 16

    scrubbed = redact_sensitive("error calling Bearer tok123 with gsk_abcdef123456")
    assert "tok123" not in scrubbed
    assert "gsk_abcdef123456" not in scrubbed

    b.clear()
    assert len(b) == 0


@pytest.mark.asyncio
async def test_local_kms_provider_boto3_http_wire_round_trip() -> None:
    """Exercise real boto3 KMS HTTP serialization against an in-process TrentService mock."""
    stored_aliases: set[str] = set()

    class _KmsHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            del format, args

        def do_POST(self) -> None:
            target = self.headers.get("X-Amz-Target", "")
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))

            if target == "TrentService.DescribeKey":
                kid = body["KeyId"]
                if kid not in stored_aliases:
                    self._send(
                        400,
                        {
                            "__type": "NotFoundException",
                            "message": "Alias does not exist",
                        },
                    )
                    return
                key_uuid = "11111111-1111-4111-8111-111111111101"
                self._send(
                    200,
                    {
                        "KeyMetadata": {
                            "KeyId": key_uuid,
                            "Arn": f"arn:aws:kms:us-east-1:111122223333:key/{key_uuid}",
                        }
                    },
                )
                return

            if target == "TrentService.CreateKey":
                key_uuid = "11111111-1111-4111-8111-111111111101"
                self._send(
                    200,
                    {
                        "KeyMetadata": {
                            "KeyId": key_uuid,
                            "Arn": f"arn:aws:kms:us-east-1:111122223333:key/{key_uuid}",
                        }
                    },
                )
                return

            if target == "TrentService.CreateAlias":
                stored_aliases.add(body["AliasName"])
                self._send(200, {})
                return

            if target == "TrentService.Encrypt":
                blob = json.dumps(
                    {
                        "KeyId": body["KeyId"],
                        "Plaintext": body["Plaintext"],
                        "EncryptionContext": body.get("EncryptionContext", {}),
                    }
                ).encode("utf-8")
                self._send(
                    200,
                    {
                        "CiphertextBlob": base64.b64encode(blob).decode("ascii"),
                        "KeyId": body["KeyId"],
                    },
                )
                return

            if target == "TrentService.Decrypt":
                decoded = json.loads(
                    base64.b64decode(body["CiphertextBlob"]).decode("utf-8")
                )
                if decoded["EncryptionContext"] != body.get("EncryptionContext", {}):
                    self._send(
                        400,
                        {"__type": "InvalidCiphertextException", "message": "Bad ctx"},
                    )
                    return
                self._send(
                    200, {"Plaintext": decoded["Plaintext"], "KeyId": decoded["KeyId"]}
                )
                return

            self._send(400, {"__type": "UnknownOperationException", "message": target})

        def _send(self, code: int, payload: dict[str, object]) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/x-amz-json-1.1")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    server = HTTPServer(("127.0.0.1", 0), _KmsHandler)
    port = server.server_port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        cfg = BrokerSettings(
            kms_provider="local", local_kms_endpoint_url=f"http://127.0.0.1:{port}"
        )
        provider = build_kms_provider(cfg)
        assert isinstance(provider, LocalKmsProvider)

        dek = os.urandom(32)
        ref = KeyRef(kms_key_id="alias/velqora-root-v1", key_version=1)
        wrapped = await provider.wrap(dek, ref)
        unwrapped = await provider.unwrap(wrapped, ref)
        assert unwrapped == dek

        aws_cfg = BrokerSettings(kms_provider="aws", kms_region="us-east-1")
        assert isinstance(build_kms_provider(aws_cfg), AwsKmsProvider)
    finally:
        server.shutdown()
        server.server_close()


def test_gen_service_keypair_writes_env_local(tmp_path: object) -> None:
    from pathlib import Path

    target = Path(str(tmp_path)) / ".env.local"
    written = generate_and_write_env_local(target)
    content = written.read_text(encoding="utf-8")
    assert "SERVICE_AUTH_PRIVATE_KEY=" in content
    assert "SERVICE_AUTH_PUBLIC_KEY=" in content
