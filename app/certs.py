"""Create a private local Certificate Authority and a server certificate for the LAN demo.

Why: browsers only allow microphone capture (getUserMedia) in a *secure context*.
http://192.168.x.x is NOT a secure context, so we serve HTTPS. The second device must trust
our local CA (installed once from http://<laptop-ip>:8080/ca.crt) or click through the warning.
The CA private key never leaves this laptop.
"""
from __future__ import annotations

import datetime as dt
import ipaddress
import socket
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from .config import CERTS

CA_KEY = CERTS / "ca.key"
CA_CRT = CERTS / "ca.crt"
SRV_KEY = CERTS / "server.key"
SRV_CRT = CERTS / "server.crt"
SRV_SANS = CERTS / "server.sans"


def lan_ipv4s() -> list[str]:
    ips: set[str] = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except Exception:
        pass
    try:  # default-route trick (no packet is sent)
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ips.add(s.getsockname()[0])
        s.close()
    except Exception:
        pass
    return sorted(ip for ip in ips if not ip.startswith("127.") and not ip.startswith("169.254."))


def _write_key(key, path: Path):
    path.write_bytes(key.private_bytes(serialization.Encoding.PEM,
                                       serialization.PrivateFormat.TraditionalOpenSSL,
                                       serialization.NoEncryption()))


def ensure_ca():
    if CA_KEY.exists() and CA_CRT.exists():
        return
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "PhotoScan-KaunBol Local Demo CA")])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=825))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True,
                                         content_commitment=False, key_encipherment=False,
                                         data_encipherment=False, key_agreement=False,
                                         encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .sign(key, hashes.SHA256()))
    _write_key(key, CA_KEY)
    CA_CRT.write_bytes(cert.public_bytes(serialization.Encoding.PEM))


def ensure_server_cert(extra_hosts: list[str] | None = None) -> list[str]:
    """(Re)issue the server cert if the LAN IPs changed. Returns the SAN list."""
    ensure_ca()
    hosts = sorted(set(["localhost", "127.0.0.1"] + lan_ipv4s() + (extra_hosts or [])))
    if SRV_CRT.exists() and SRV_SANS.exists() and SRV_SANS.read_text() == ",".join(hosts):
        return hosts
    ca_key = serialization.load_pem_private_key(CA_KEY.read_bytes(), None)
    ca_cert = x509.load_pem_x509_certificate(CA_CRT.read_bytes())
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    sans = []
    for h in hosts:
        try:
            sans.append(x509.IPAddress(ipaddress.ip_address(h)))
        except ValueError:
            sans.append(x509.DNSName(h))
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "PhotoScan-KaunBol demo server")]))
            .issuer_name(ca_cert.subject).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=397))
            .add_extension(x509.SubjectAlternativeName(sans), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
            .sign(ca_key, hashes.SHA256()))
    _write_key(key, SRV_KEY)
    SRV_CRT.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    SRV_SANS.write_text(",".join(hosts))
    return hosts
