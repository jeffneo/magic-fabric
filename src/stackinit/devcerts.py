"""Create a self-signed dev certificate for Trino's HTTPS listener, once.

Trino only accepts authenticated (JWT) requests over HTTPS. Writes a PEM holding
the key and certificate (Trino's keystore format) plus the certificate alone for
clients that want to verify it. Mock only.

Usage: python -m stackinit.devcerts <out_dir>
"""

from __future__ import annotations

import datetime as dt
import ipaddress
import sys
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

HOSTNAMES = ["trino", "localhost"]


def main(out_dir: Path) -> None:
    keystore, cert_file = out_dir / "trino.pem", out_dir / "trino-cert.pem"
    if keystore.exists() and cert_file.exists():
        print(f"dev cert already present in {out_dir}")
        return
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "trino")])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=3650))
        .add_extension(
            x509.SubjectAlternativeName(
                [x509.DNSName(h) for h in HOSTNAMES]
                + [x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
            ),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    key_pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    cert_pem = cert.public_bytes(serialization.Encoding.PEM)
    out_dir.mkdir(parents=True, exist_ok=True)
    keystore.write_bytes(key_pem + cert_pem)
    cert_file.write_bytes(cert_pem)
    keystore.chmod(0o644)  # read by the trino user in another container; dev only
    print(f"wrote {keystore} and {cert_file}")


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "certs"))
