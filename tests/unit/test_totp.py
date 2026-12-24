from nexus_server.totp import (
    generate_recovery_codes,
    generate_secret,
    hash_recovery_code,
    provisioning_uri,
    totp_code,
    verify_totp,
)


def test_rfc6238_sha1_vector_and_window():
    # RFC 6238 Appendix B SHA-1 test seed ("12345678901234567890"), 8-digit at t=59 is 94287082 -> 6-digit 287082.
    rfc_seed_b32 = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
    assert totp_code(rfc_seed_b32, for_time=59, digits=6) == "287082"
    assert verify_totp(rfc_seed_b32, "287082", for_time=59)
    assert verify_totp(rfc_seed_b32, "287082", for_time=89)  # +1 step window
    assert not verify_totp(rfc_seed_b32, "287082", for_time=150)  # outside +/-1 window
    assert not verify_totp(rfc_seed_b32, "000000", for_time=59)
    assert not verify_totp(rfc_seed_b32, "abc123", for_time=59)
    assert not verify_totp(rfc_seed_b32, "２８７０８２", for_time=59)
    assert verify_totp(rfc_seed_b32, totp_code(rfc_seed_b32, for_time=0), for_time=0)


def test_secret_uri_and_recovery_codes():
    key = generate_secret()
    assert len(key) == 32
    uri = provisioning_uri(key, "alice", issuer="Nexus")
    assert uri.startswith("otpauth://totp/Nexus:alice?")
    assert f"secret={key}" in uri
    codes, digests = generate_recovery_codes(8)
    assert len(codes) == 8
    assert len(set(digests)) == 8
    assert hash_recovery_code(codes[0].lower().replace("-", "")) == digests[0]
