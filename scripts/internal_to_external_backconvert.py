#!/usr/bin/env python3
"""
Update original .gv files (graph_node and graph_pin) with retiming and edge weights
from a GLOW run log (the captured stdout of a glow.py run).

Usage example:

  python scripts/internal_to_external_backconvert.py \
      --source path/to/design_graph_pin_glow.run.log \
      --node_gv path/to/design_graph_node.gv \
      --pin_gv  path/to/design_graph_pin.gv \
      --inplace

Notes:
 - Only modifies attributes that need updating:
     * graph_node: node retime and edge weight
     * graph_pin: edge weight (does NOT touch delays or node attributes)
 - The original GV format indexes pins with a single continuous space across
   inputs and outputs (e.g., i_0, i_1, o_2). Our update logic intentionally
   ignores pin indices when mapping weights: an edge’s new weight depends only
   on the (src_node, dst_node) pair, so we update all pin-level edges for that
   pair uniformly.
"""

import argparse
import os
import re
from typing import Dict, Tuple


NodeName = str
EdgeKey = Tuple[str, str]


def parse_glow_log(path: str) -> Tuple[Dict[NodeName, int], Dict[EdgeKey, int]]:
    """Parse a GLOW run log for retiming and updated edge weights.

    Expected snippets:
      r(N_1888) = 0.0
      w_r(('N_1686', 'N_1794')) = -0.0
    """
    retiming: Dict[NodeName, int] = {}
    weights: Dict[EdgeKey, int] = {}

    r_re = re.compile(r"^\s*r\(([A-Za-z0-9_]+)\)\s*=\s*([-+]?\d+(?:\.\d+)?)\s*$")
    w_re = re.compile(
        r"^\s*w_r\(\(\'([A-Za-z0-9_]+)\',\s*\'([A-Za-z0-9_]+)\'\)\)\s*=\s*([-+]?\d+(?:\.\d+)?)\s*$"
    )

    with open(path, "r") as f:
        for line in f:
            m = r_re.match(line)
            if m:
                node, val_s = m.group(1), m.group(2)
                val = int(round(float(val_s)))
                retiming[node] = val
                continue

            m = w_re.match(line)
            if m:
                src, dst, w_s = m.group(1), m.group(2), m.group(3)
                w = int(round(float(w_s)))
                if w < 0:
                    w = 0
                weights[(src, dst)] = w
                continue

    if not retiming and not weights:
        raise ValueError(f"No retiming/weights parsed from LOG: {path}")
    return retiming, weights


def load_source(path: str) -> Tuple[Dict[NodeName, int], Dict[EdgeKey, int]]:
    if not os.path.exists(path):
        raise FileNotFoundError(path)
    if path.endswith(".log"):
        return parse_glow_log(path)
    # Try to sniff content
    with open(path, "r") as f:
        head = "".join([next(f, "") for _ in range(20)])
    if "--- Updated edge weights (w_r) ---" in head or head.startswith("[INFO] Parsed DOT file:"):
        return parse_glow_log(path)
    raise ValueError("Unknown source format. Provide a GLOW run log (captured stdout of glow.py).")


def update_graph_node_gv(
    input_path: str,
    output_path: str,
    retiming: Dict[NodeName, int],
    weights: Dict[EdgeKey, int],
) -> None:
    node_line_re = re.compile(r"^(\s*)([A-Za-z0-9_]+)\s*\[\s*retime=\"([-+]?\d+)\"\s*\]\s*;\s*$")
    edge_line_re = re.compile(
        r"^(\s*)([A-Za-z0-9_]+)\s*->\s*([A-Za-z0-9_]+)\s*\[\s*weight=\"([-+]?\d+)\"\s*\]\s*;\s*$"
    )
    out_lines = []
    with open(input_path, "r") as f:
        for line in f:
            m = node_line_re.match(line)
            if m:
                indent, node, _old = m.groups()
                val = retiming.get(node)
                if val is None:
                    out_lines.append(f"{indent}{node} [ retime=\"0\"] ;\n")
                else:
                    out_lines.append(f"{indent}{node} [ retime=\"{val}\"] ;\n")
                continue

            m = edge_line_re.match(line)
            if m:
                indent, src, dst, _old_w = m.groups()
                new_w = weights.get((src, dst))
                if new_w is None:
                    out_lines.append(line)
                else:
                    out_lines.append(f"{indent}{src} -> {dst} [weight=\"{new_w}\"] ;\n")
                continue

            out_lines.append(line)

    with open(output_path, "w") as f:
        f.writelines(out_lines)


def update_graph_pin_gv(
    input_path: str,
    output_path: str,
    weights: Dict[EdgeKey, int],
) -> None:
    """Update only the weight of external edges (o_* -> i_*) in the pin-level graph.

    Internal edges i_* -> o_* with [delay=..] are not changed.
    """
    # Edge class 1: external edges (output pin -> input pin) with weight
    ext_edge_re = re.compile(
        r"^(\s*)([A-Za-z0-9_]+)_o_\d+\s*->\s*([A-Za-z0-9_]+)_i_\d+\s*\[weight=\"([-+]?\d+)\"\]\s*;\s*$"
    )
    out_lines = []
    with open(input_path, "r") as f:
        for line in f:
            m = ext_edge_re.match(line)
            if m:
                indent, src_node, dst_node, _old_w = m.groups()
                new_w = weights.get((src_node, dst_node))
                if new_w is None:
                    out_lines.append(line)
                else:
                    # Reconstruct keeping the original pin indices in the line
                    # We don’t capture the pin indices, so we can’t rewrite whole LHS/RHS; instead,
                    # perform a targeted substitution of the weight attribute.
                    out_lines.append(re.sub(r'weight=\"[-+]?\d+\"', f'weight=\"{new_w}\"', line))
                continue

            out_lines.append(line)

    with open(output_path, "w") as f:
        f.writelines(out_lines)


def main():
    ap = argparse.ArgumentParser(description="Update original GV files from GLOW retiming results")
    ap.add_argument("--source", required=True, help="Path to a GLOW run log (captured stdout of glow.py)")
    ap.add_argument("--node_gv", required=True, help="Path to original *_graph_node_*.gv")
    ap.add_argument("--pin_gv", required=True, help="Path to original *_graph_pin_*.gv")
    ap.add_argument("--out_node_gv", default=None, help="Output graph_node GV (default: overwrite or add _retimed.gv)")
    ap.add_argument("--out_pin_gv", default=None, help="Output graph_pin GV (default: overwrite or add _retimed.gv)")
    ap.add_argument("--inplace", action="store_true", help="Modify input GV files in place")
    args = ap.parse_args()

    retiming, weights = load_source(args.source)

    node_out = args.node_gv
    pin_out = args.pin_gv
    if not args.inplace:
        if args.out_node_gv:
            node_out = args.out_node_gv
        else:
            root, ext = os.path.splitext(args.node_gv)
            node_out = f"{root}_retimed{ext}"
        if args.out_pin_gv:
            pin_out = args.out_pin_gv
        else:
            root, ext = os.path.splitext(args.pin_gv)
            pin_out = f"{root}_retimed{ext}"

    os.makedirs(os.path.dirname(os.path.abspath(node_out)), exist_ok=True)
    os.makedirs(os.path.dirname(os.path.abspath(pin_out)), exist_ok=True)

    update_graph_node_gv(args.node_gv, node_out, retiming, weights)
    update_graph_pin_gv(args.pin_gv, pin_out, weights)

    print(f"Updated node GV: {node_out}")
    print(f"Updated pin GV:  {pin_out}")


if __name__ == "__main__":
    main()

