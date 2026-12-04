"""Create a private CA and HTTPS leaf for a new node gateway."""

import argparse
import ipaddress
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from nexus_server.network_policy import hostname


def key_bytes(key):
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )


def write(path, data, permissions):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    descriptor = os.open(path, flags, permissions)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(data)


def create_tls_files(directory: Path, hosts: list[str]):
    names = []
    for entry in dict.fromkeys(hostname(value) for value in hosts):
        try:
            names.append(x509.IPAddress(ipaddress.ip_address(entry)))
        except ValueError:
            names.append(x509.DNSName(entry))
    if not names:
        raise ValueError("Specify at least one DNS name or IP address.")
    directory.mkdir(mode=0o700)

    now = datetime.now(UTC)
    authority = ec.generate_private_key(ec.SECP256R1())
    server = ec.generate_private_key(ec.SECP256R1())
    issuer = x509.Name(
        [x509.NameAttribute(NameOID.COMMON_NAME, "Nexus Node Gateway CA")]
    )
    ca = (
        x509.CertificateBuilder()
        .subject_name(issuer)
        .issuer_name(issuer)
        .public_key(authority.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=1095))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.SubjectKeyIdentifier.from_public_key(authority.public_key()),
            critical=False,
        )
        .sign(authority, hashes.SHA256())
    )
    leaf = (
        x509.CertificateBuilder()
        .subject_name(
            x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Nexus Node Gateway")])
        )
        .issuer_name(issuer)
        .public_key(server.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=365))
        .add_extension(x509.SubjectAlternativeName(names), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False
        )
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(authority.public_key()),
            critical=False,
        )
        .sign(authority, hashes.SHA256())
    )
    write(directory / "ca.pem", ca.public_bytes(serialization.Encoding.PEM), 0o644)
    write(directory / "ca-key.pem", key_bytes(authority), 0o600)
    write(
        directory / "server.pem", leaf.public_bytes(serialization.Encoding.PEM), 0o644
    )
    # Only the private directory owner can traverse it. Compose mounts this file for UID 10001.
    write(directory / "server-key.pem", key_bytes(server), 0o644)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument(
        "--host", action="append", required=True, help="DNS name or IP used by an Agent"
    )
    arguments = parser.parse_args()
    try:
        create_tls_files(arguments.directory, arguments.host)
    except (ValueError, OSError) as error:
        parser.exit(1, f"TLS setup failed: {error}\n")
    print("Created CA and server certificate in the requested private directory.")


if __name__ == "__main__":
    main()
