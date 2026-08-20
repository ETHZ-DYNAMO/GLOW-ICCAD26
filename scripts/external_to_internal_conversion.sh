#!/bin/bash

set -euo pipefail
IFS=$'\n\t'

usage() {
  echo "Usage: $0 <benchmark_dir> <result_dir> [num_jobs]"
  exit 1
}

if [[ $# -lt 2 || $# -gt 3 ]]; then
  usage
fi

benchmark_dir="${1%/}"
result_dir="${2%/}"
# Number of parallel jobs: either user-provided or all cores
jobs="${3:-$(nproc)}"

# Path to your translator
translate_py="translate_external_format_to_internal.py"

# Collect all matching files
mapfile -d '' files < <(find "$benchmark_dir" -type f -name "*_graph_pin_*.gv" -print0)
total=${#files[@]}
echo "[$(date +'%Y-%m-%d %H:%M:%S')] Found $total files, running up to $jobs jobs in parallel."

if [[ $total -eq 0 ]]; then
  echo "[$(date +'%Y-%m-%d %H:%M:%S')] Nothing to do."
  exit 0
fi

# Pre-create directory structure in result_dir
for input in "${files[@]}"; do
  rel="${input#"$benchmark_dir"/}"
  out_rel="${rel%.gv}.dot"
  mkdir -p "$(dirname "$result_dir/$out_rel")"
done

export benchmark_dir result_dir translate_py total

# Worker function
convert_one() {
  local input="$1"
  # rel path and output file
  local rel="${input#"$benchmark_dir"/}"
  local out_rel="${rel%.gv}.dot"
  local output="$result_dir/$out_rel"

  local ts=$(date +'%Y-%m-%d %H:%M:%S')
  echo "[$ts] Converting: $input → $output (PID $$)"

  if python "$translate_py" --input_dot "$input" --output_dot "$output"; then
    echo "[$(date +'%Y-%m-%d %H:%M:%S')]   SUCCESS: $rel"
  else
    echo "[$(date +'%Y-%m-%d %H:%M:%S')]   *** FAILED: $rel" >&2
  fi
}

export -f convert_one

# Launch in parallel via xargs
printf '%s\0' "${files[@]}" \
| xargs -0 -n1 -P "$jobs" bash -c 'convert_one "$0"' 

echo "[$(date +'%Y-%m-%d %H:%M:%S')] All conversions dispatched."  
