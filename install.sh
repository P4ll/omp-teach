#!/bin/sh
set -eu
cd "$(dirname "$0")"
base=$(pwd -P)
agent=${PI_CODING_AGENT_DIR:-$HOME/.omp/agent}
nvim=${XDG_CONFIG_HOME:-$HOME/.config}/${NVIM_APPNAME:-nvim}
mode=${1:-install}
case $mode in install|remove) ;; *) echo 'Usage: sh install.sh [install|remove]' >&2; exit 2 ;; esac

owned() {
  [ -L "$2" ] && [ "$(readlink "$2")" = "$base/$1" ]
}

conflict() {
  echo "Refusing to replace $1" >&2
  exit 1
}

preflight() {
  owned "$@" && return
  path=$2
  if [ -e "$path" ] || [ -L "$path" ]; then conflict "$path"; fi
  path=$(dirname "$path")
  while [ ! -d "$path" ]; do
    if [ -e "$path" ] || [ -L "$path" ]; then conflict "$path"; fi
    path=$(dirname "$path")
  done
}

install_link() {
  owned "$@" && return
  mkdir -p "$(dirname "$2")"
  ln -s "$base/$1" "$2"
}

remove_link() {
  if owned "$@"; then unlink "$2"; fi
}

targets() {
  "$1" teach/SKILL.md "$agent/skills/teach/SKILL.md"
  "$1" omp_teach.lua "$nvim/lua/omp_teach.lua"
  "$1" index.ts "$agent/extensions/teach.ts"
}

if [ "$mode" = install ]; then
  targets preflight
  targets install_link
else
  targets remove_link
fi
