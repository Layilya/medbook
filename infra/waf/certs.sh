#!/bin/sh
set -eu
umask 077
cd /certs
mkdir -p private public
conf=/config/openssl.cnf
issue() {
  openssl req -new -newkey rsa:2048 -nodes -keyout public/server.key.new -out private/server.csr -subj '/CN=localhost'
  openssl ca -batch -config "$conf" -extensions server_cert -in private/server.csr -out public/server.crt.new -notext
  mv public/server.key.new public/server.key
  mv public/server.crt.new public/server.crt
  chmod 644 public/server.crt public/ca.crt
}
crl() {
  openssl ca -config "$conf" -gencrl -out public/ca.crl
  chmod 644 public/ca.crl
}
case "${1:-init}" in
  init)
    if [ ! -s private/ca.key ]; then
      mkdir -p private/newcerts
      touch private/index.txt
      printf '1000\n' > private/serial
      printf '1000\n' > private/crlnumber
      openssl req -new -x509 -days 3650 -newkey rsa:3072 -nodes -keyout private/ca.key -out public/ca.crt -subj '/CN=MedBook Local Training CA' -addext 'basicConstraints=critical,CA:TRUE' -addext 'keyUsage=critical,keyCertSign,cRLSign'
    fi
    if [ ! -s public/server.crt ] || [ ! -s public/server.key ]; then issue; fi
    crl
    ;;
  rotate)
    [ -s public/server.crt ] && openssl ca -config "$conf" -revoke public/server.crt
    issue; crl
    ;;
  verify)
    openssl verify -CAfile public/ca.crt -CRLfile public/ca.crl -crl_check public/server.crt
    openssl x509 -in public/server.crt -noout -subject -issuer -serial -dates
    ;;
  *) echo 'Usage: init|rotate|verify'; exit 2;;
esac
