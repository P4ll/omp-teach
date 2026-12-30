#!/bin/sh
set -eu
cd "$(dirname "$0")"
base=$(pwd -P)
agent=${PI_CODING_AGENT_DIR:-$HOME/.omp/agent}
nvim=${XDG_CONFIG_HOME:-$HOME/.config}/${NVIM_APPNAME:-nvim}
old_module=$nvim/lua/omp_teach.lua
mode=${1:-install}
case $mode in install|remove) ;; *) echo 'Usage: sh install.sh [install|remove]' >&2; exit 2 ;; esac

owned() {
  [ -n "$1" ] && [ -L "$2" ] && [ "$(readlink "$2")" = "$base/$1" ]
}

occupied() {
  [ -e "$1" ] || [ -L "$1" ]
}

conflict() {
  echo "Refusing to replace $1" >&2
  exit 1
}

preflight() {
  if owned "$1" "$2" || owned "${3:-}" "$2"; then return; fi
  path=$2
  if occupied "$path"; then conflict "$path"; fi
  path=$(dirname "$path")
  while [ ! -d "$path" ]; do
    if occupied "$path"; then conflict "$path"; fi
    path=$(dirname "$path")
  done
}

check_source() {
  if [ "$1" = nvim/lua/omp_teach ]; then
    source=$base/$1/init.lua
  else
    source=$base/$1
  fi
  if [ ! -f "$source" ]; then
    echo "Missing installation source $source" >&2
    exit 1
  fi
}

install_link() {
  owned "$1" "$2" && return
  remove_link "${3:-}" "$2"
  mkdir -p "$(dirname "$2")"
  ln -s "$base/$1" "$2"
}

remove_link() {
  if owned "$1" "$2" || owned "${3:-}" "$2"; then unlink "$2"; fi
}

targets() {
  "$1" teach/SKILL.md "$agent/skills/teach/SKILL.md"
  "$1" nvim/lua/omp_teach "$nvim/lua/omp_teach"
  "$1" nvim/plugin/omp_teach.lua "$nvim/plugin/omp_teach.lua" omp_teach_plugin.lua
  "$1" omp/index.ts "$agent/extensions/teach.ts" index.ts
}

if [ "$mode" = install ]; then
  targets check_source
  # An aliased plugin directory would recreate the obsolete Lua module path.
  if [ "$nvim/lua" -ef "$nvim/plugin" ]; then conflict "$old_module"; fi
  preflight omp_teach.lua "$old_module"
  targets preflight
  remove_link omp_teach.lua "$old_module"
  targets install_link
else
  remove_link omp_teach.lua "$old_module"
  targets remove_link
fi
