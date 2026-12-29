#!/bin/bash
# Param: $@ install scripts of the hooks, in the order of the HOOKS array

add_dir() { mkdir -p "$BUILDROOT$1"; }

add_file() {
  local place=$BUILDROOT$1
  [[ $# -eq 1 ]] || place=$BUILDROOT$2
  mkdir -p "${place%/*}"
  if [[ -f $1 ]]; then
    cp "$1" "$place"
  else
    : > "$place"
  fi
  [[ $# -ne 3 ]] || chmod "$3" "$place"
}

add_binary() {
  case $1 in
    /*) add_file "$1" "$1" 755 ;;
    *) add_file "/usr/bin/$1" "/usr/bin/$1" 755 ;;
  esac
}

add_module() { add_file "/usr/lib/modules/$1.ko"; }

add_runscript() { add_file "$script" "/hooks/${script##*/}" 755; }

set -e
for script in "$@"; do
  # shellcheck source=/dev/null
  . "$script"
  build
done
