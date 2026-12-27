#!/bin/sh
archive=/var/lib/stand-in/archive
info=/var/lib/dpkg/info
lists=/var/lib/apt/lists/deb.debian.org_debian_dists_trixie_main_binary-arm64_Packages
trigger=/var/lib/dpkg/triggers/update-initramfs
path=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
agreed=no conffiles=ask unknown_force=''

fail() {
  echo "E: $1" >&2
  exit 100
}

dpkg_failed() {
  fail "Sub-process /usr/bin/dpkg returned an error code ($1)"
}

installed() {
  [ -f "$info/$1.control" ]
}

known() {
  [ -f "$lists" ] && grep -qx "Package: $1" "$lists"
}

field() {
  sed -n "s/^$1: //p" "$2"
}

configure_apt() {
  case "$(echo "${1%%=*}" | tr '[:upper:]' '[:lower:]')" in
    dpkg::path) path=${1#*=} ;;
    dpkg::options::)
      case "$1" in
        *=--force-confnew) conffiles=new ;;
        *=--force-confdef | *=--force-confold) conffiles=old ;;
        *) unknown_force=${1#*=} ;;
      esac
      ;;
  esac
}

update() {
  if [ ! -s /etc/resolv.conf ] || grep -qx "nameserver 192\.0\.2\.1" /etc/resolv.conf; then
    echo "W: Failed to fetch http://deb.debian.org/debian/dists/trixie/InRelease" \
      "Temporary failure resolving 'deb.debian.org'" >&2
    echo "W: Some index files failed to download. They have been ignored, or old ones used instead." >&2
    exit 0
  fi
  cat "$archive"/*/DEBIAN/control > "$lists"
}

with_dependencies() {
  while read -r package; do
    echo "$package"
    [ ! -f "$archive/$package/DEBIAN/control" ] ||
      field Depends "$archive/$package/DEBIAN/control" | tr -d ' ' | tr , '\n' | with_dependencies
  done
}

dependencies_first() {
  with_dependencies | awk '{ line[NR] = $0 } END { for (n = NR; n; n--) if (!seen[line[n]]++) print line[n] }'
}

confirm() {
  [ "$agreed" = no ] || return 0
  echo "Do you want to continue? [Y/n]"
  if ! read -r answer || [ "${answer#[nN]}" != "$answer" ]; then
    echo "Abort."
    exit 1
  fi
}

changed_here() {
  ! grep -qx "$(sha256sum < "$1" | cut -d ' ' -f 1)  $1" "$info/$2.conffiles"
}

unpack() {
  package=$archive/$1
  echo "Unpacking $1 ($(field Version "$package/DEBIAN/control")) ..."
  (cd "$package" && find . -path ./DEBIAN -prune -o ! -type d -print) | sed 's/^\.//' |
    while read -r file; do
      if [ -e "$file" ] && grep -sqx "$file" "$package/DEBIAN/conffiles" && changed_here "$file" "$1"; then
        [ "$conffiles" != ask ] || {
          echo "dpkg: error processing package $1 (--configure):" >&2
          echo " end of file on stdin at conffile prompt" >&2
          exit 1
        }
        [ "$conffiles" != old ] || continue
      fi
      mkdir -p "${file%/*}"
      cp -a "$package$file" "$file" || exit 1
    done || dpkg_failed 1
  cp "$package/DEBIAN/control" "$info/$1.control"
  ! grep -sqx "activate-noawait update-initramfs" "$package/DEBIAN/triggers" || touch "$trigger"
}

set_up() {
  echo "Setting up $1 ..."
  [ ! -x "$archive/$1/DEBIAN/postinst" ] ||
    PATH=$path DPKG_MAINTSCRIPT_PACKAGE=$1 "$archive/$1/DEBIAN/postinst" configure ||
    dpkg_failed 1
}

run_trigger() {
  [ -e "$trigger" ] || return 0
  rm "$trigger"
  echo "Processing triggers for initramfs-tools ..."
  PATH=$path update-initramfs -u || dpkg_failed 1
}

install_all() {
  [ -n "$1" ] || return 0
  [ -z "$unknown_force" ] || {
    echo "dpkg: error: unknown option $unknown_force" >&2
    dpkg_failed 2
  }
  for name in $1; do
    unpack "$name"
  done
  for name in $1; do
    set_up "$name"
  done
  run_trigger
}

install() {
  for name in "$@"; do
    if installed "$name"; then
      echo "$name is already the newest version."
    else
      known "$name" || fail "Unable to locate package $name"
    fi
  done
  new=$(printf '%s\n' "$@" | dependencies_first | while read -r name; do
    installed "$name" || echo "$name"
  done)
  for name in $new; do
    case " $* " in
      *" $name "*) ;;
      *) confirm; break ;;
    esac
  done
  install_all "$new"
}

upgrade() {
  newer=$(find "$info" -name '*.control' | sort | while read -r control; do
    name=$(field Package "$control")
    known "$name" || continue
    [ "$(field Version "$control")" = "$(field Version "$archive/$name/DEBIAN/control")" ] || echo "$name"
  done)
  [ -z "$newer" ] || confirm
  install_all "$newer"
}

left=$#
while [ "$left" -gt 0 ]; do
  word=$1
  shift
  left=$((left - 1))
  case "$word" in
    -y) agreed=yes ;;
    -o)
      configure_apt "$1"
      shift
      left=$((left - 1))
      ;;
    -*) fail "Command line option $word is not understood in combination with the other options" ;;
    *) set -- "$@" "$word" ;;
  esac
done
case "$1" in
  update | upgrade | install) "$@" ;;
  *) fail "Invalid operation $1" ;;
esac
