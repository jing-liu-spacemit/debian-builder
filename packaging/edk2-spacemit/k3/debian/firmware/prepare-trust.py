#!/usr/bin/env python3
"""Convert a public X.509 certificate to the platform or EC trust PCD."""
import argparse
import ssl
import struct
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('certificate', type=Path)
parser.add_argument('output', type=Path)
parser.add_argument('--ec', action='store_true', help='emit the EC raw DER trust PCD')
args = parser.parse_args()
certificate = ssl.PEM_cert_to_DER_cert(args.certificate.read_text())
xdr = struct.pack('>I', len(certificate)) + certificate
xdr += bytes(-len(certificate) % 4)
output = args.output
output.parent.mkdir(parents=True, exist_ok=True)
name = ('gSpacemitK3TokenSpaceGuid.PcdEcFmpPkcs7Cert' if args.ec else
        'gFmpDevicePkgTokenSpaceGuid.PcdFmpDevicePkcs7CertBufferXdr')
value = certificate if args.ec else xdr
output.write_text(name + '|{' + ', '.join(f'0x{byte:02X}' for byte in value) + '}\n')
