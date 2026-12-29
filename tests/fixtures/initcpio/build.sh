#!/bin/bash
# Param: $1 folder of the installed runtime hooks
# Param: $2 first install script of the hooks, the others follow in the order of the HOOKS array

stand_in() {
  mkdir -p "$BUILDROOT${1%/*}"
  : > "$BUILDROOT$1"
}

add_dir() { mkdir -p "$BUILDROOT$1"; }

add_file() {
  if [[ $# -eq 1 ]]; then
    stand_in "$1"
    return
  fi
  mkdir -p "$BUILDROOT${2%/*}"
  cp "$1" "$BUILDROOT$2"
  [[ $# -eq 2 ]] || chmod "$3" "$BUILDROOT$2"
}

add_binary() {
  case $1 in
    /*) stand_in "$1" ;;
    *) stand_in "/usr/bin/$1" ;;
  esac
}

add_module() { stand_in "/usr/lib/modules/$1.ko"; }

add_runscript() { add_file "$hooks/${script##*/}" "/hooks/${script##*/}" 755; }

set -e
hooks=$1
shift
for script in "$@"; do
  # shellcheck source=/dev/null
  . "$script"
  build
done
