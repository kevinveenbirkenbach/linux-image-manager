#!/bin/sh
torrc='' folder='' port='' data=''
while [ $# -gt 0 ]; do
  case "$1" in
    -f) torrc=$2 ;;
    --DataDirectory) data=$2 ;;
    --HiddenServiceDir) folder=$2 ;;
    --HiddenServicePort) port=$2 ;;
    --DisableNetwork | --SocksPort | --RunAsDaemon | --Log) ;;
    *)
      echo "[warn] Failed to parse/validate config: Unknown option '${1#--}'.  Failing." >&2
      exit 1
      ;;
  esac
  [ $# -gt 1 ] || {
    echo "[warn] Command-line option '$1' with no value. Failing." >&2
    exit 1
  }
  shift 2
done

refuse() {
  echo "[warn] $1" >&2
  echo "[err] Reading config failed--see warnings above." >&2
  exit 1
}

[ -f "$torrc" ] || refuse "Unable to open configuration file \"$torrc\"."
[ -n "$folder" ] || refuse "HiddenServicePort with no preceding HiddenServiceDir directive"
[ -n "$port" ] || refuse "Hidden service (\"$folder\") with no ports configured."
if [ -d "$folder" ] && [ "$(stat -c %a "$folder" | tail -c 3)" != 00 ]; then
  refuse "Permissions on directory $folder are too permissive."
fi
trap 'exit 0' TERM INT
umask 077
mkdir -p "$data" "$folder/authorized_clients" || exit 1
sleep 1
if [ ! -s "$folder/hs_ed25519_secret_key" ]; then
  address=$(head -c 4096 /dev/urandom | tr -dc a-z2-7 | head -c 56)
  echo "== ed25519v1-secret: type0 == $address" > "$folder/hs_ed25519_secret_key"
  echo "== ed25519v1-public: type0 == $address" > "$folder/hs_ed25519_public_key"
fi
sed 's/.* \(.*\)/\1.onion/' "$folder/hs_ed25519_secret_key" > "$folder/hostname"
while :; do
  sleep 1
done
