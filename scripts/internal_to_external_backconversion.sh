#!/bin/bash

set -euo pipefail
IFS=$'\n\t'

usage() {
  echo "Usage: $0 <glow_dir> <original_dir> <result_dir> <correlation_file> [num_jobs]" >&2
  echo "  glow_dir:         root containing *_glow.run.log files" >&2
  echo "  original_dir:     root containing original *_graph_pin_*.gv and *_graph_node_*.gv" >&2
  echo "  result_dir:       root to place updated GV files (mirrors structure)" >&2
  echo "  correlation_file: every two lines = node GV then pin GV (optionally with ' : ... ps')" >&2
  exit 1
}

if [[ $# -lt 4 || $# -gt 5 ]]; then
  usage
fi

glow_dir="${1%/}"
orig_dir="${2%/}"
result_dir="${3%/}"
correlation_file="$4"
jobs="${5:-$(nproc)}"

backconvert_py="scripts/internal_to_external_backconvert.py"

[[ -d "$glow_dir" ]] || { echo "[ERROR] glow_dir not found: $glow_dir" >&2; exit 2; }
[[ -d "$orig_dir" ]] || { echo "[ERROR] original_dir not found: $orig_dir" >&2; exit 2; }
[[ -f "$backconvert_py" ]] || { echo "[ERROR] Missing $backconvert_py" >&2; exit 2; }
[[ -f "$correlation_file" ]] || { echo "[ERROR] correlation_file not found: $correlation_file" >&2; exit 2; }

# Build (pin|node) pairs from correlation file
pairs=()
mapfile -t corr_lines < "$correlation_file"
total_lines=${#corr_lines[@]}
for ((i=0; i<total_lines; i+=2)); do
  node_raw="${corr_lines[i]:-}"
  pin_raw="${corr_lines[i+1]:-}"
  [[ -z "$node_raw" || -z "$pin_raw" ]] && continue

  # Extract content before the first ':' and trim whitespace (avoid sed delimiter issues)
  node_rel=$(printf '%s' "$node_raw" | cut -d':' -f1 | sed -E 's/^[[:space:]]+//; s/[[:space:]]+$//')
  pin_rel=$(printf  '%s' "$pin_raw"  | cut -d':' -f1 | sed -E 's/^[[:space:]]+//; s/[[:space:]]+$//')

  if [[ "$node_rel" = /* ]]; then node_abs="$node_rel"; else node_abs="$orig_dir/${node_rel#./}"; fi
  if [[ "$pin_rel"  = /* ]]; then pin_abs="$pin_rel";   else pin_abs="$orig_dir/${pin_rel#./}";   fi

  if [[ -f "$node_abs" && -f "$pin_abs" ]]; then
    pairs+=("$pin_abs|$node_abs")
  else
    echo "[$(date +'%Y-%m-%d %H:%M:%S')]   SKIP pair (missing): node='$node_abs' pin='$pin_abs'" >&2
  fi
done

total=${#pairs[@]}
echo "[$(date +'%Y-%m-%d %H:%M:%S')] Found $total valid original pairs; running up to $jobs jobs."

if [[ $total -eq 0 ]]; then
  echo "[$(date +'%Y-%m-%d %H:%M:%S')] Nothing to do."
  exit 0
fi

# Prepare output dirs mirroring original tree
for item in "${pairs[@]}"; do
  IFS='|' read -r pin_abs node_abs <<< "$item"
  pin_rel=$(realpath --relative-to="$orig_dir" "$pin_abs")
  node_rel=$(realpath --relative-to="$orig_dir" "$node_abs")
  mkdir -p "$result_dir/$(dirname "$pin_rel")"
  mkdir -p "$result_dir/$(dirname "$node_rel")"
done

export glow_dir orig_dir result_dir backconvert_py

backconvert_one() {
  local pair="$1"          # pin_abs|node_abs
  local pin_abs node_abs
  IFS='|' read -r pin_abs node_abs <<< "$pair"

  local pin_rel node_rel dir_rel base
  pin_rel=$(realpath --relative-to="$orig_dir" "$pin_abs")
  node_rel=$(realpath --relative-to="$orig_dir" "$node_abs")
  dir_rel="$(dirname "$pin_rel")"
  base="$(basename "$pin_abs" .gv)"

  local src="$glow_dir/$dir_rel/${base}_glow.run.log"
  if [[ ! -f "$src" ]]; then
    echo "[$(date +'%Y-%m-%d %H:%M:%S')]   *** SKIP (no glow source): $dir_rel/${base}_glow.run.log" >&2
    return 0
  fi

  local out_pin="$result_dir/$pin_rel"
  local out_node="$result_dir/$node_rel"

  local ts_now=$(date +'%Y-%m-%d %H:%M:%S')
  echo "[$ts_now] Backconverting: $(realpath --relative-to="$glow_dir" "$src") → $(realpath --relative-to="$PWD" "$out_pin"), $(realpath --relative-to="$PWD" "$out_node") (PID $$)"

  if python "$backconvert_py" \
      --source "$src" \
      --pin_gv "$pin_abs" --node_gv "$node_abs" \
      --out_pin_gv "$out_pin" --out_node_gv "$out_node"; then
    echo "[$(date +'%Y-%m-%d %H:%M:%S')]   SUCCESS: $dir_rel/${base} (src=$(basename "$src"))"
  else
    echo "[$(date +'%Y-%m-%d %H:%M:%S')]   *** FAILED: $dir_rel/${base}" >&2
  fi
}

export -f backconvert_one

printf '%s\0' "${pairs[@]}" | xargs -0 -n1 -P "$jobs" bash -c 'backconvert_one "$0"'

echo "[$(date +'%Y-%m-%d %H:%M:%S')] All backconversions dispatched."
