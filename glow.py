import argparse
import time
import math
import copy
import gurobipy as gp
from gurobipy import GRB
from parse_dot import parse_dot
from parse_dot import splitMultiOutputPinsNodes
from parse_dot import splitMultiDelaysNodes
from parse_dot import extract_internal_capacitance
from build_ilp import build_ilp_model, write_updated_dot
import json

## Debug function to print internal values of the model
def print_verbose_debug(model, var_dicts, graph_info, theta, cap_in_FF):
    print("\n--- Num FFS ---")
    print("Total FFS: ", var_dicts['num_ffs'].getValue())
    ## Print internal power and external power values
    if isinstance(var_dicts['internal_power_expr'], (int, float)):
        # If internal_power_expr is a constant, it has not been computed 
        return
    print("\n--- Power values ---")
    print("Total power value: ", var_dicts['total_power'].getValue())
    print("Interal power value: ", var_dicts['internal_power_expr'].getValue())
    print("External power value: ", var_dicts['external_power_expr'].getValue())
    print("FFs Internal power value: ", var_dicts['ffs_internal_power_expr'].getValue())
    print("FFs External power value: ", var_dicts['ffs_external_power_expr'].getValue())
    glitch_vars = var_dicts['glitch']
    regpresence_vars = var_dicts['regpresence']
    glitch_edge_vars = var_dicts['glitch_edge']

    # Identify primary outputs (nodes with no fanouts)
    primary_outputs = [n for n in graph_info['nodes'] if len(graph_info['fanouts'][n]) == 0]

    step_max_by_node = {}
    for (n, t) in glitch_vars.keys():
        step_max_by_node[n] = max(step_max_by_node.get(n, 0), t)
    freq = 1.0 / theta if theta != 0 else 1.0
    all_edges = graph_info['edges']
    for n in graph_info['nodes']:
        fanouts_n = graph_info['fanouts'][n]
        n_output_edges = [e for e in all_edges.keys() if e[0] == n]

        print(f"\n--- Node {n} ---")
        print(f"  step_max: {step_max_by_node.get(n, 'MISSING')}")

        # Debug glitch vars
        switch_val = 0
        for t in range(step_max_by_node[n] + 1):
            v_glitch = glitch_vars[(n, t)].X
            if v_glitch == 0:
                continue
            print(f"  glitch[{n},{t}].X = {v_glitch}")
            switch_val += v_glitch
        print(f"  switch_val = {switch_val}")

        # Debug cap load
        if not fanouts_n:
            print(f"  No fanouts -> cap_load_val = 0")
            cap_load_val = 0.0
        else:
            cap_load_val = 0.0
            ff_cap_load_val = 0.0
            for (_, fo, __) in n_output_edges:
                pin = all_edges[(_, fo, __)]['input_pin']
                in_cap = graph_info['nodes'][fo]['in_caps'][pin]
                reg = regpresence_vars[(n, fo)].X
                contrib = in_cap * (1 - reg)
                ff_power_str = ""
                if reg > 0:
                    # Print the external dyn power of the FF
                    glitch_at_0 = glitch_edge_vars[(n,fo,0)].X
                    ff_power_str = f" -- ff dyn power = {glitch_at_0} * {in_cap} * {freq} = {glitch_at_0 * in_cap * freq}"
                print(f"  edge ({n}->{fo}): pin={pin}, in_cap={in_cap}, regpresence={reg}, contrib={contrib} {ff_power_str}")
                cap_load_val += contrib
                ff_cap_load_val += in_cap * reg
            regpresence_node_val = var_dicts['regpresence_node'][n].X
            cap_load_val += cap_in_FF * regpresence_node_val
            print(f"  cap_load_val = {cap_load_val}")
            print(f"  ff_cap_load_val = {ff_cap_load_val}")

        print(f"  freq = {freq}")
        print(f"  external_power = {switch_val * cap_load_val * freq}")


## Main function
def main():
    parser = argparse.ArgumentParser(description="Retiming ILP Solver using Gurobi")
    parser.add_argument('--dot', '-i', type=str, default="input_circuit.dot",
                        help="Input DOT file representing the sequential circuit")
    parser.add_argument('--theta', type=float, default=10.0,
                        help="Target clock period (theta)")
    parser.add_argument('--cap_in_FF', type=float, default=0.2,
                        help="Input capacitance of a flip-flop (cap_in_FF)")
    parser.add_argument('--cap_internal_FF', type=float, default=None,
                        help="Internal capacitance of a flip-flop (cap_internal_FF)")
    parser.add_argument('--M', type=int, default=1000,
                        help="Large constant used in constraints (M)")
    parser.add_argument('--resolution', type=float, default=1,
                        help="Resolution for the time steps of the glitch variables")
    parser.add_argument('--clk2q_time', type=float, default=0.0,
                        help="Clock-to-Q time of the flip-flops (clk2q_time)")
    parser.add_argument('--probs_PIs', type=float, default=0.2,
                        help="Probability of a PI to switch (probs_PIs)")
    parser.add_argument('--coeff_power', type=float, default=1.0,
                        help="Coefficient for power consumption in the optimization function")
    parser.add_argument('--coeff_reg_count', type=float, default=0.1,
                        help="Coefficient for register count in the optimization function")
    parser.add_argument('--max_reg_count', type=int, default=None,
                        help="Maximum number of registers allowed in the retimed circuit")
    parser.add_argument('--internal_caps_file', type=str, default=None,
                        help="Filename for the internal capacitance values")
    parser.add_argument('--lp_file', type=str, default="retiming_model.lp",
                        help="Filename to dump the ILP formulation")
    parser.add_argument('--output_dot', type=str, default="output_retimed.dot",
                        help="Filename for the output DOT file with retiming info")
    parser.add_argument('--probs_sim_file', type=str, default=None,
                        help="Filename for the probabilities of switching for each node")
    parser.add_argument('--time_log', type=str, default=None,
                        help="Filename for the time log")
    parser.add_argument('--time_limit', type=float, default=3600,
                        help="Solver time limit in seconds")
    parser.add_argument('--verbose', '-v', action='store_true',
                        help="Verbose mode")
    parser.add_argument('--debug', action='store_true', default=False,
                        help="Debug mode to print internal values of the model")
    args = parser.parse_args()

    dot_filename = args.dot
    theta = args.theta
    cap_in_FF = args.cap_in_FF
    cap_internal_FF = args.cap_internal_FF
    M = args.M
    probs_PIs_val = args.probs_PIs
    coeff_power = args.coeff_power
    coeff_reg_count = args.coeff_reg_count
    internal_caps_file = args.internal_caps_file
    lp_file = args.lp_file
    resolution_val = args.resolution
    output_dot = args.output_dot
    probs_sim_file = args.probs_sim_file
    verbose = args.verbose
    debug = args.debug
    max_reg_count = args.max_reg_count
    clk2q_time = args.clk2q_time

    # 1) Parse DOT file
    graph_info_mo = parse_dot(dot_filename, verbose=verbose)
    print(f"[INFO] Parsed DOT file: {dot_filename}")

    # 1 EXTRA) Extract internal capacitance values from the file
    if internal_caps_file is None:
        internal_power_model = None
    else:
        print(f"[INFO] Extracting internal power model from {internal_caps_file}")
        internal_power_model = extract_internal_capacitance(internal_caps_file, graph_info_mo)
        ff_cycle_cpd = internal_power_model.get('ff_cycle_cpd')
        if ff_cycle_cpd is not None:
            modeled_cycle_cpd_ff = ff_cycle_cpd.get('modeled_cycle_cpd_ff')
            if modeled_cycle_cpd_ff is not None:
                print(
                    "[INFO] Using report-derived FF internal coefficient "
                    f"(clock + output) = {modeled_cycle_cpd_ff:.4f} fF/cycle"
                )
                if cap_internal_FF is not None:
                    print("[INFO] Ignoring --cap_internal_FF because the structured internal power model provides FF coefficients.")

    # 1 EXTRA 2) Extract probabilities of switching of each node from the file probs_sim_file
    if probs_sim_file is None:
        probs_nodes_val = None
    else:
        print(f"[INFO] Extracting probabilities of switching from {probs_sim_file}")
        with open(probs_sim_file, 'r') as f:
            content = f.readlines()
            json_dict = json.loads(''.join(content))
            probs_nodes_val = json_dict['TOGGLE_RATE']

    # 1a) Split nodes with multiple output pins into multiple nodes
    graph_info_md, oldNode2NewNode_1 = splitMultiOutputPinsNodes(copy.deepcopy(graph_info_mo), internal_power_model=internal_power_model, probs_nodes_val=probs_nodes_val, verbose=verbose)
    print(f"[INFO] Split nodes with multiple output pins into multiple nodes")

    # 1b) Split nodes with multiple combinational delay values into multiple nodes
    graph_info, oldNode2NewNode_2 = splitMultiDelaysNodes(copy.deepcopy(graph_info_md), internal_power_model=internal_power_model, probs_nodes_val=probs_nodes_val, verbose=verbose)
    oldNode2NewNode_1.update(oldNode2NewNode_2)

    # Check that fanins and fanouts information are consistent
    for node in graph_info['nodes']:
        if node in graph_info['fanins']:
            for fanin in graph_info['fanins'][node]:
                fanouts_fanin = graph_info['fanouts'][fanin]
                assert node in fanouts_fanin, f"Node {node} is not in the fanouts of its fanin {fanin}"
        if node in graph_info['fanouts']:
            for fanout in graph_info['fanouts'][node]:
                fanins_fanout = graph_info['fanins'][fanout]
                assert node in fanins_fanout, f"Node {node} is not in the fanins of its fanout {fanout}"

    # 2) Build ILP model and dump to LP file
    model, var_dicts = build_ilp_model(graph_info, theta=theta, cap_in_FF=cap_in_FF, cap_internal_FF=cap_internal_FF ,M=M, resolution=resolution_val,
                                       probs_PIs=probs_PIs_val, coeff_power=coeff_power, coeff_reg_count=coeff_reg_count, file_lp=lp_file, sameRetVars=oldNode2NewNode_1, 
                                       internal_power_model=internal_power_model, probs_nodes_val=probs_nodes_val, max_reg_count=max_reg_count, clk2q_time=clk2q_time)
    # Set the solver time limit
    model.setParam('TimeLimit', args.time_limit)

    # 3) Solve the ILP
    time1 = time.time()
    date = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time1))
    model.optimize()
    time2 = time.time()
    elapsed_time = time2 - time1
    if (args.time_log is not None):
        with open(args.time_log, 'w') as f:
            f.write(f"Date: {date}\n")
            f.write(f"Time start : {time1}\n")
            f.write(f"Time end   : {time2}\n")
            f.write(f"Elapsed time: {elapsed_time:.2f} seconds\n")

    if model.Status in [GRB.OPTIMAL] or model.Status in [GRB.TIME_LIMIT]:
        if debug:
            print_verbose_debug(model, var_dicts, graph_info, theta, cap_in_FF)
        graph_solution = graph_info_mo
        if model.Status == GRB.TIME_LIMIT:
            print(f"[WARNING] Model solved to time limit. Status: {model.status}")
        else:
            print(f"[INFO] Model solved to optimality. Status: {model.status}")
        r_sol = {v: var_dicts['r'][v].X for v in graph_solution['nodes']}
        w_r_sol = {(src,dst): var_dicts['w_r'][(src,dst)].X if (src,dst) in var_dicts['w_r'] else ( int(graph_solution['edges'][(src,dst,_)]['weight']) + r_sol[dst] - r_sol[src] )   for (src,dst,_) in graph_solution['edges']}

        print("\n--- Retiming variables (r) ---")
        for v, val in r_sol.items():
            print(f"  r({v}) = {val}")
        print("\n--- Updated edge weights (w_r) ---")
        for e, val in w_r_sol.items():
            print(f"  w_r({e}) = {val}")

        # 4) Write updated DOT file
        write_updated_dot(graph_solution, r_sol, w_r_sol, output_dot, pretty_print=2)
    else:
        print(f"[WARNING] Model not solved to feasibility. Status: {model.status}")

if __name__ == "__main__":
    main()
