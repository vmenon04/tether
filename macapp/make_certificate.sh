#!/usr/bin/env bash
# Makes the self-signed certificate that every release of Tether.app is signed with:
#   macapp/make_certificate.sh <new folder>
# It leaves tether-signing.p12 and its password there. macOS ties the app's Bluetooth permission
# to this certificate: with another one, everybody is asked again. So make it once, and keep a copy
# off GitHub. Nothing is added to this Mac's keychain.
set -euo pipefail
umask 077
mkdir "$1"
cd "$1"
# macOS's own openssl: the keychain can't read what newer ones write.
/usr/bin/openssl rand -hex 24 >password
cat >request <<'TEXT'
[req]
distinguished_name = name
x509_extensions = extensions
prompt = no
[name]
CN = Tether
[extensions]
basicConstraints = critical, CA:false
keyUsage = critical, digitalSignature
extendedKeyUsage = critical, codeSigning
TEXT
/usr/bin/openssl req -x509 -newkey rsa:3072 -sha256 -days 9125 -nodes -config request \
    -keyout key -out certificate 2>/dev/null
/usr/bin/openssl pkcs12 -export -name Tether -inkey key -in certificate \
    -passout file:password -out tether-signing.p12
rm key certificate request
echo "$PWD/tether-signing.p12"
