```

 ██████╗ ██╗      ██████╗ ██╗    ██╗
██╔════╝ ██║     ██╔═══██╗██║    ██║
██║  ███╗██║     ██║   ██║██║ █╗ ██║
██║   ██║██║     ██║   ██║██║███╗██║
╚██████╔╝███████╗╚██████╔╝╚███╔███╔╝
 ╚═════╝ ╚══════╝ ╚═════╝  ╚══╝╚══╝ 
                                    
```

# GLOW: Glitch Optimization with Retiming for Low Power


> [!WARNING]
> 🚧 **Work in progress** — we are still cleaning up the code and documentation. Expect changes to the interfaces and file formats until this notice is removed.

GLOW is a retiming framework that simultaneously regulates timing and minimizes dynamic power by analyzing and reducing a circuit's switching activity. It formulates retiming as an exact Mixed-Integer Linear Programming (MILP) problem that jointly accounts for the effects of register placement on glitching, load capacitances, combinational delay propagation, and register count — identifying register positions that prevent the appearance and propagation of power-expensive glitches while meeting a target clock period.

## Publication

GLOW is described in the following paper:

> Jiantao Liu, Carmine Rizzi, Pravriti Jaipuriyar, Ulrike Schorr, Sascha Richter, Ankush Sood, and Lana Josipović. **GLOW: Glitch Optimization with Retiming for Low Power.** In *IEEE/ACM International Conference on Computer-Aided Design (ICCAD '26)*. [https://doi.org/10.1145/3831252.3834085](https://doi.org/10.1145/3831252.3834085)

```bibtex
@inproceedings{glow-iccad26,
  author    = {Liu, Jiantao and Rizzi, Carmine and Jaipuriyar, Pravriti and
               Schorr, Ulrike and Richter, Sascha and Sood, Ankush and Josipovi\'{c}, Lana},
  title     = {{GLOW}: Glitch Optimization with Retiming for Low Power},
  booktitle = {IEEE/ACM International Conference on Computer-Aided Design (ICCAD '26)},
  year      = {2026},
  doi       = {10.1145/3831252.3834085}
}
```

## Table of Contents

- [Overview](#overview)
- [Project Structure](#project-structure)
- [Installation](#installation)
- [Quick Start](#quick-start)
- [Command-Line Arguments](#command-line-arguments)
- [Input DOT Format](#input-dot-format)
- [Output DOT Format](#output-dot-format)
- [Optional Input Files](#optional-input-files)
- [Conversion Scripts](#conversion-scripts)
- [Baseline: Monteiro et al.](#baseline-monteiro-et-al)
- [License](#license)

## Overview

The tool:

1. **Parses** an input DOT file describing a sequential circuit where:
   - Each node has specified combinational delays, input pin capacitances, and glitch sensitivities.
   - Each edge carries an integer weight representing the number of registers.

2. **Builds an MILP model** (using [Gurobi](https://www.gurobi.com)) that:
   - Defines retiming variables r(n) for each node.
   - Enforces retiming feasibility, clock period, switch (glitch) propagation, and power constraints.

3. **Solves the MILP** to find a retiming that minimizes total dynamic power (external + internal + register power), weighted against the register count, under the target clock period.

4. **Generates an updated DOT file** which embeds the retiming solution (new retimed weights, retiming labels) for each node and edge.

## Project Structure

```bash
glow/
├── glow.py                                    # GLOW entry point: CLI, orchestrates parse → build → solve → write
├── parse_dot.py                               # Parses the input DOT; node-splitting graph transformations; internal power model loading
├── constraints.py                             # Modular MILP constraints: retiming, frequency, switch propagation, power
├── build_ilp.py                               # Builds the Gurobi model, defines variables, writes the output DOT
├── monteiro.py                                # Baseline: hotspot-driven power retiming (Monteiro et al.), for comparison
├── translate_external_format_to_internal.py   # Converts a pin-level GV graph into GLOW's internal DOT format
├── scripts/                                   # Batch conversion helpers (external GV ↔ internal DOT)
├── examples/                                  # Small synthetic example circuits
├── requirements.txt                           # Python dependencies
├── CITATION.cff                               # How to cite GLOW
└── LICENSE                                    # Apache License 2.0
```

## Installation

1. Install **Python ≥ 3.8**.
2. Clone this repository.
3. Install the required packages:

   ```bash
   pip install -r requirements.txt
   ```

> **Note:** GLOW uses [Gurobi](https://www.gurobi.com) through `gurobipy`. The pip package ships with a size-limited trial license which is sufficient for the smallest bundled example (`examples/simple_test.dot`); the multi-output/multi-delay examples and any real circuit require a full Gurobi license (free academic licenses are available from Gurobi).

## Quick Start

Retiming one of the bundled examples with a target clock period of 6:

```bash
python glow.py --dot examples/simple_test.dot \
               --theta 6.0 \
               --cap_in_FF 0.25 \
               --output_dot output_retimed.dot
```

The run prints the retiming variable `r(n)` of every node and the updated register count `w_r(u,v)` of every edge, and writes the retimed circuit to `output_retimed.dot`. The MILP formulation is dumped to `retiming_model.lp` (configurable via `--lp_file`).

All bundled examples work the same way; `simple_test_multi_delays.dot`, `simple_test_multi_output.dot`, and `simple_test_multi_output_delays.dot` additionally exercise the node-splitting transformations for multi-output and multi-delay nodes. The splitting makes their MILPs noticeably larger — with the size-limited trial license, use a coarser `--resolution` (e.g. `2`) or a full Gurobi license. To also model internal (within-cell) power, pass the accompanying capacitance file:

```bash
python glow.py --dot examples/simple_test_multi_output_delays.dot \
               --theta 6.0 \
               --internal_caps_file examples/internal_caps.json
```

## Command-Line Arguments

| Argument               | Default               | Description                                                                                                        |
|------------------------|-----------------------|--------------------------------------------------------------------------------------------------------------------|
| `--dot`, `-i`          | `input_circuit.dot`   | Path to the input DOT file.                                                                                          |
| `--theta`              | `10.0`                | Target clock period.                                                                                                 |
| `--cap_in_FF`          | `0.2`                 | Input capacitance of a flip-flop.                                                                                    |
| `--cap_internal_FF`    | `None`                | Internal capacitance of a flip-flop (per clock cycle). Ignored if the internal power model provides FF coefficients. |
| `--M`                  | `1000`                | Big-M constant used in the register-presence constraints.                                                            |
| `--resolution`         | `1`                   | Duration of one discrete time step for switch propagation (smaller = finer-grained, larger model).                   |
| `--clk2q_time`         | `0.0`                 | Clock-to-Q delay of the flip-flops.                                                                                  |
| `--probs_PIs`          | `0.2`                 | Switching probability of a primary input.                                                                            |
| `--coeff_power`        | `1.0`                 | Coefficient of the total power term in the objective.                                                                |
| `--coeff_reg_count`    | `0.1`                 | Coefficient of the register-count term in the objective.                                                             |
| `--max_reg_count`      | `None`                | Optional upper bound on the total number of registers in the retimed circuit.                                        |
| `--internal_caps_file` | `None`                | JSON file with the internal power model (see [Optional Input Files](#optional-input-files)).                         |
| `--probs_sim_file`     | `None`                | JSON file with simulation-derived per-node switching probabilities.                                                  |
| `--lp_file`            | `retiming_model.lp`   | Filename to dump the MILP formulation.                                                                               |
| `--output_dot`         | `output_retimed.dot`  | Filename for the updated DOT file containing the retiming solution.                                                  |
| `--time_log`           | `None`                | Optional file to record the solver runtime.                                                                          |
| `--time_limit`         | `3600`                | Solver time limit in seconds.                                                                                        |
| `--verbose`, `-v`      | off                   | Verbose parsing/transformation output.                                                                               |
| `--debug`              | off                   | Print the solved model's internal power/switching values per node.                                                   |

## Input DOT Format

- **Nodes**:
    ```dot  
    NodeName [comment="{\"INPUT_CAPs\":{IPin0:C0,IPin1:C1},\"DELAYs\":{IPin0:{OPin0:Delay00, OPin1:Delay01}, IPin1:{OPin0:Delay10, OPin1:Delay11}}, \"SENSITIVITY\":{IPin0:{OPin0:S00, OPin1:S01}, IPin1:{OPin0:S10, OPin1:S11}}}"];
    ```
    where `IPinx` is the id of the x-th input pin of the node, `OPinx` is the id of the x-th output pin of the node, `Cx` is the input capacitance value, `DelayXY` is the combinational delay of the node from input pin X to output pin Y and `Sxy` is the sensitivity of the node output y wrt to input pin x. The comment contains the node information in the json format related to input capacitances (INPUT_CAPs), combinational delays (DELAYs), and sensitivity (SENSITIVITY).
    
  For example:
    ```dot
    n1 [comment="{\"INPUT_CAPs\":{\"0\":1.0, \"1\":1.0}, \"DELAYs\":{\"0\":{\"0\":0.5, \"1\":1.5}, \"1\":{\"0\":1.0, \"1\":2.0}}, \"SENSITIVITY\":{\"0\":{\"0\":0.5, \"1\":1.0}, \"1\":{\"0\":1.0, \"1\":0.8}} }"];
    ```
    n1 has:
      - input capacitances 1.0 for both inputs
      - delays from input 0 to output 0 and 1 equal to 0.5 and 1.5, respectively
      - delays from input 1 to output 0 and 1 equal to 1.0 and 2.0, respectively
      - sensitivity of output 0 to input 0 and 1 equal to 0.5 and 1.0, respectively
      - sensitivity of output 1 to input 0 and 1 equal to 1.0 and 0.8, respectively

  Primary inputs have empty `INPUT_CAPs`, `DELAYs`, and `SENSITIVITY`; primary outputs have only `INPUT_CAPs`.

- **Edges**:
    ```dot  
    NodeName1 -> NodeName2 [comment="IPinX-OPinY-Weight"];  
    ```
    where `IPinX` is the id of the input pin of the destination node, `OPinY` is the id of the output pin of the source node, and `Weight` is the weight of the edge representing the number of registers. 

   For example:
   ```dot  
    n1 -> n2 [comment="1-0-2"];  // weight = 2 on the edge connecting the input pin 1 of n2 and output pin 0 of n1
    ```

For a complete basic example please look at `examples/simple_test.dot`.

**Important**: The code relies on these exact patterns to parse the combinational delay, input capacitance, sensitivity, and edge weights correctly. All the pin values start from 0 included.

## Output DOT Format

- **Node labels** carry the solved retiming variable of each node:
    ```
    n1 [label="retiming=\"1\""];
    ```
- **Edge labels** show the old and new register counts and the pin ids:
    ```
    n1 -> n2 [label="old_weight=2; new_weight=1; output_pin=0; input_pin=1;"];
    ```

## Optional Input Files

### Internal power model (`--internal_caps_file`)

Models the power dissipated *inside* nodes (in addition to the external power on their output loads). Two JSON formats are accepted:

- **Simple format** — per node, per input pin, per output pin, the effective internal capacitance switched when that arc toggles (see `examples/internal_caps.json`):
  ```json
  { "nodeA": { "0": { "0": 0.5, "1": 0.4 }, "1": { "0": 0.5, "1": 0.4 } } }
  ```
- **Structured format** (`"schema_version": 2`) — the same combinational arc coefficients under `comb_cells.<node>.arcs.<ipin>.<opin>.cpd_eff_ff`, plus optional aggregated flip-flop coefficients under `ff_cycle_cpd` (`modeled_cycle_cpd_ff`, or `clock_cycle_cpd_ff` + `output_cycle_cpd_ff`) that override `--cap_internal_FF`.

### Switching probabilities (`--probs_sim_file`)

Simulation-derived toggle rates per node output, used instead of the sensitivity-based estimate:

```json
{ "TOGGLE_RATE": { "nodeA": { "0": 0.35 }, "nodeB": { "0": 0.12 } } }
```

## Conversion Scripts

GLOW's internal DOT format can be produced from (and converted back to) a pin-level *external* GV format, where each design is described by a pair of files: a node-level graph (`*_graph_node_*.gv`, with `retime` node attributes and `weight` edge attributes) and a pin-level graph (`*_graph_pin_*.gv`, with per-pin capacitances, toggle counts, and per-arc delays).

- **`translate_external_format_to_internal.py`** — converts a single pin-level GV file into GLOW's internal DOT:
  ```bash
  python translate_external_format_to_internal.py --input_dot design_graph_pin.gv --output_dot design.dot [--csv_file sensitivity.csv]
  ```
  Sensitivities are computed from the toggle counts in the GV file, or taken from an optional CSV (`Node,OutputPin,InputPin,SimultaneousToggles,InputPinToggles,Sensitivity`).

- **`scripts/external_to_internal_conversion.sh`** — batch version; converts every `*_graph_pin_*.gv` under a directory tree, mirroring the structure:
  ```bash
  bash scripts/external_to_internal_conversion.sh <benchmark_dir> <result_dir> [num_jobs]
  ```

- **`scripts/internal_to_external_backconvert.py`** — writes a GLOW result back into the original GV pair. The source is a *GLOW run log*, i.e. the captured stdout of a `glow.py` run (which contains the `r(n) = ...` and `w_r((u, v)) = ...` lines):
  ```bash
  python glow.py --dot design.dot --theta 5.0 | tee design_glow.run.log
  python scripts/internal_to_external_backconvert.py \
      --source design_glow.run.log \
      --node_gv design_graph_node.gv \
      --pin_gv  design_graph_pin.gv \
      --out_node_gv design_graph_node_retimed.gv \
      --out_pin_gv  design_graph_pin_retimed.gv
  ```
  It updates the `retime` node attributes and edge `weight`s in the node-level graph, and the external edge `weight`s in the pin-level graph. Pass `--inplace` to overwrite the input files instead.

- **`scripts/internal_to_external_backconversion.sh`** — batch version of the backconversion:
  ```bash
  bash scripts/internal_to_external_backconversion.sh <glow_dir> <original_dir> <result_dir> <correlation_file> [num_jobs]
  ```
  For each original pin GV `X.gv`, the script expects the run log `X_glow.run.log` in the same relative subdirectory of `<glow_dir>` and mirrors the original tree into `<result_dir>`.

  The **correlation file** lists the node/pin GV pairs, two lines per design (an optional `: <period> ps` suffix is ignored, and paths may be absolute or relative to the dataset root):
  ```
  ./my_design/design_graph_node.gv : 5.00 ps
  ./my_design/design_graph_pin.gv : 5.00 ps
  ```

## Baseline: Monteiro et al.

`monteiro.py` implements the iterative hotspot-driven power retiming of Monteiro et al., used as a comparison baseline in the GLOW paper. Per invocation it performs one of three steps:

1. **Classic min-register retiming** under the clock period constraint:
   ```bash
   python monteiro.py --dot design.dot --theta 6.0 --run_classic_retiming
   ```
2. **Retime all registers to the primary inputs** (pipeline-stage preparation):
   ```bash
   python monteiro.py --dot design.dot --theta 6.0 --run_retime_to_PIs
   ```
3. **Hotspot power reduction** (default): given per-node expected glitch counts (JSON with a `TOGGLE_NUM` map), it selects an antichain of nodes maximizing the expected glitching-power reduction, forces registers at their outputs, and re-solves:
   ```bash
   python monteiro.py --dot design.dot --theta 6.0 --expected_glitches glitches.json [--unmovable_regs unmovable_regs.txt]
   ```
   The registers fixed in this step are appended to `unmovable_regs.txt` (or the file passed via `--unmovable_regs`) so that subsequent pipeline-stage iterations keep them in place.

## License

This project is licensed under the [Apache License 2.0](LICENSE).

---

Happy retiming! Feel free to contribute improvements or open an issue if you encounter any problems.
