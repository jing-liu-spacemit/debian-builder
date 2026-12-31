#!/usr/bin/env python3
"""Encode one public review certificate as the standard FMP XDR trust PCD."""
import argparse
from pathlib import Path
import re
import ssl
import struct

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('certificate', type=Path)
parser.add_argument('output', type=Path)
args = parser.parse_args()
pem = args.certificate.read_text()
if re.fullmatch(r'\s*-----BEGIN CERTIFICATE-----\s+[A-Za-z0-9+/=\r\n]+-----END CERTIFICATE-----\s*', pem) is None:
    raise SystemExit('requires exactly one public certificate, with no key or extra PEM object')
certificate = ssl.PEM_cert_to_DER_cert(pem.strip())
xdr = struct.pack('>I', len(certificate)) + certificate
xdr += bytes(-len(certificate) % 4)
args.output.parent.mkdir(parents=True, exist_ok=True)
args.output.write_text('gFmpDevicePkgTokenSpaceGuid.PcdFmpDevicePkcs7CertBufferXdr|{' +
                       ', '.join(f'0x{byte:02X}' for byte in xdr) + '}\n')
