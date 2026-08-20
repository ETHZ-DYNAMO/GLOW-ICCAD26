import argparse
from gurobipy import GRB
import copy
import gurobipy as gp
import networkx as nx
from parse_dot import parse_dot
from parse_dot import splitMultiOutputPinsNodes
from parse_dot import splitMultiDelaysNodes
from build_ilp import build_ilp_model, write_updated_dot, retime_to_PIs
import time
import json

# function to check if node is a PI
def is_PI(node, graph_info):
    return len(graph_info['fanins'][node]) == 0

# function to check if node is a PO
def is_PO(node, graph_info):
    return len(graph_info['fanouts'][node]) == 0

# function to find the nodes with the highest power reduction per PI-PO path
def find_max_pow_red_set(graph_info, pow_red, nodes2enforce, nodes2skip):
    # Create a directed graph
    G = nx.DiGraph()
    
    # Add nodes
    for node in graph_info['nodes']:
        G.add_node(node)
    
    # Add edges
    for (u, v, i) in graph_info['edges']:
        G.add_edge(u, v)
    
    # Set up ILP model
    model = gp.Model("max_pow_red")
    node_vars = {node: model.addVar(vtype=GRB.BINARY, name=node) for node in G.nodes}
    
    # Objective: Maximize the total pow_red value
    model.setObjective(sum(pow_red[node] * node_vars[node] for node in G.nodes), GRB.MAXIMIZE)

    # Add the antichain (retiming) constraints
    for u in G.nodes:
        # nx.descendants() gives every node reachable *strictly* from u
        for v in nx.descendants(G, u):
            #  x_u + x_v ≤ 1         …… at most one of the pair can be 1
            model.addConstr(node_vars[u] + node_vars[v] <= 1,
                            name=f"antichain_{u}_{v}")

    # Add constraints for the nodes2enforce so that if one of them is selected, the others should be selected too
    for node, newNodes in nodes2enforce.items():
        if node not in node_vars:
            node_vars[node] = model.addVar(vtype=GRB.BINARY, name=node)
        for newNode in newNodes:
            if newNode not in node_vars:
                node_vars[newNode] = model.addVar(vtype=GRB.BINARY, name=newNode)
            model.addConstr(node_vars[node] == node_vars[newNode])

    # Add constraints for the nodes2skip so that all nodes not with ending ALL, should not be selected
    for node, newNodes in nodes2skip.items():
        for newNode in newNodes:
            if "inALL" in newNode:
                continue
            if newNode not in node_vars:
                node_vars[newNode] = model.addVar(vtype=GRB.BINARY, name=newNode)
            model.addConstr(node_vars[newNode] == 0)

    model.setParam('TimeLimit', 30*60) # 30 minutes

    # Solve the ILP
    model.optimize()
    
    # Extract the selected nodes
    selected_nodes = [node for node in G.nodes if node_vars[node].x > 0.5]
    
    print(f"[INFO] Selected nodes for power reduction: {selected_nodes}")

    return selected_nodes

# function to compute the power reduction for each node
def compute_power_reduction(graph_info, expected_glitches):
    # Extract primary inputs and primary outputs
    PIs = {node for node in graph_info['nodes'] if is_PI(node, graph_info)}
    POs = {node for node in graph_info['nodes'] if is_PO(node, graph_info)}
    power_reduction = {}
    for node in graph_info['nodes']:
        # Skip primary inputs and primary outputs
        if node in PIs or node in POs:
            power_reduction[node] = 0.0
            continue
        
        cap_load = 0.0
        sum_dst_load = 0.0
        # Iterate over the fanouts of the node
        for dst in graph_info['fanouts'][node]:
            # Find all matching edges from node → dst (could be multiple due to input pins)
            for (src, tgt, i_pin) in graph_info['edges']:
                if src == node and tgt == dst:
                    edge = graph_info['edges'][(src, tgt, i_pin)]

                    # Skip if it’s a registered edge
                    if edge['weight'] > 0:
                        continue

                    # Add the input capacitance of the dst node
                    input_pin = edge['input_pin']
                    in_cap = graph_info['nodes'][dst]['in_caps'][input_pin]
                    cap_load += in_cap

                    # Get sensitivity of dst's input pin (or 0 if no fanout)
                    sensitivity_dst = 0.0
                    if len(graph_info['fanouts'][dst]) > 0:
                        sensitivity_dst = graph_info['nodes'][dst]['sensitivity'][input_pin]

                    # Now compute the load for dst
                    cap_load_dst = 0.0
                    for dst2 in graph_info['fanouts'][dst]:
                        for (src2, tgt2, input_pin_dst2) in graph_info['edges']:
                            if src2 == dst and tgt2 == dst2:
                                edge_dst = graph_info['edges'][(src2, tgt2, input_pin_dst2)]
                                if edge_dst['weight'] > 0:
                                    continue
                                in_cap_dst = graph_info['nodes'][dst2]['in_caps'][input_pin_dst2]
                                cap_load_dst += in_cap_dst

                    sum_dst_load += sensitivity_dst * cap_load_dst

        power_reduction[node] = expected_glitches[node] * (cap_load + sum_dst_load)

    return power_reduction

def main():
    parser = argparse.ArgumentParser(description="Monteiro Retiming ILP Solver using Gurobi")
    parser.add_argument('--dot', '-i', type=str, default="input_circuit.dot",
                        help="Input DOT file representing the sequential circuit")
    parser.add_argument('--theta', type=float, default=10.0,
                        help="Target clock period (theta)")
    parser.add_argument('--num_pipelines', type=int, default=1,
                        help="Number of pipeline stages to insert for power reduction")
    parser.add_argument('--M', type=int, default=1000,
                        help="Large constant used in constraints (M)")
    parser.add_argument('--lp_file', type=str, default="retiming_model",
                        help="Base filename to dump the ILP formulations")
    parser.add_argument('--output_dot', type=str, default="output_retimed",
                        help="Base filename for the output DOT file with retiming info")
    parser.add_argument('--run_classic_retiming', action='store_true', default=False,
                        help="Run classic retiming before power reduction")
    parser.add_argument('--run_retime_to_PIs', action='store_true', default=False,
                        help="Run retiming to move registers to PIs before power reduction")
    parser.add_argument('--expected_glitches', type=str, default=None,
                        help="Filename for the expected glitches")
    parser.add_argument('--unmovable_regs', type=str, default=None,
                        help="Filename for the unmovable registers")
    parser.add_argument('--time_log', type=str, default=None,
                        help="Filename for the time log")
    parser.add_argument('--verbose', '-v', action='store_true',
                        help="Verbose mode")
    args = parser.parse_args()


    dot_filename = args.dot
    theta = args.theta
    M = args.M
    base_lp_file = args.lp_file
    output_dot = args.output_dot
    verbose = args.verbose
    power_pipelines = args.num_pipelines
    expected_glitches_file = args.expected_glitches
    unmovable_regs_file = args.unmovable_regs
    run_classic_retiming = args.run_classic_retiming
    run_retime_to_PIs = args.run_retime_to_PIs
    time_log = args.time_log

    if expected_glitches_file is not None:
        assert int(power_pipelines) == 1, "Expected glitches file is only supported for one pipeline stage"
        print(f"[INFO] Extracting toggles count from {expected_glitches_file}")
        with open(expected_glitches_file, 'r') as f:
            content = f.readlines()
            json_dict = json.loads(''.join(content))
            toggle_nodes_val = json_dict['TOGGLE_NUM']
    else:
        toggle_nodes_val = None

    # 1) Parse DOT file
    graph_info_mo = parse_dot(dot_filename, verbose=verbose)
    print(f"[INFO] Parsed DOT file: {dot_filename}")

    # 1a) Split nodes with multiple output pins into multiple nodes
    graph_info_md, oldNode2NewNode_1 = splitMultiOutputPinsNodes(copy.deepcopy(graph_info_mo), probs_nodes_val=toggle_nodes_val, verbose=verbose)
    copy_oldNode2NewNode_1 = copy.deepcopy(oldNode2NewNode_1)
    print(f"[INFO] Split nodes with multiple output pins into multiple nodes")
    
    # 1b) Split nodes with multiple combinational delay values into multiple nodes
    graph_info, oldNode2NewNode_2 = splitMultiDelaysNodes(copy.deepcopy(graph_info_md), probs_nodes_val=toggle_nodes_val ,verbose=verbose)
    oldNode2NewNode_1.update(oldNode2NewNode_2)

    enforcing_weights = {} # to keep track of the weights we need to enforce in the next ILP models for power reduction
    # Extract unmovable registers information
    if unmovable_regs_file is not None:
        print(f"[INFO] Extracting unmovable registers from {unmovable_regs_file}")
        with open(unmovable_regs_file, 'r') as f:
            content = f.readlines()
            unmovable_regs = [line.strip() for line in content if line.strip() != '']
        for reg in unmovable_regs:
            src, dst = reg.split(',')
            enforcing_weights[(src, dst)] = 1

    assert not(run_classic_retiming and run_retime_to_PIs), "Cannot run both classic retiming and retiming to PIs at the same time"
    if run_classic_retiming:
        # 2b) Build the ILP model for classic retiming
        lp_file = base_lp_file + "_init.lp"
        model, var_dicts = build_ilp_model(graph_info, theta=theta, cap_in_FF=0, M=M, resolution=1,
                                       probs_PIs=0, coeff_power=0, file_lp=lp_file, sameRetVars=oldNode2NewNode_1)

        print(f"[INFO] Built ILP model for classic retiming: {lp_file}")

        # Enforce unmovable registers
        for src, dst in enforcing_weights.keys():
            model.addConstr(var_dicts['w_r'][(src,dst)] >= enforcing_weights[(src,dst)], name=f"fix_reg_{src}_{dst}")

        # 3) Solve the ILP model
        time1 = time.time()
        date = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time1))
        model.optimize()
        time2 = time.time()
        elapsed_time = time2 - time1
        if time_log:
            with open(time_log, 'w') as f:
                f.write(f"Date: {date}\n")
                f.write(f"Time start : {time1}\n")
                f.write(f"Time end   : {time2}\n")
                f.write(f"Elapsed time: {elapsed_time:.2f} seconds\n")

        if model.status != GRB.OPTIMAL:
            print("[INFO] No feasible retiming solution found.")
            exit(3)

        assert model.status == GRB.OPTIMAL, "The initial ILP model was not solved to optimality"

        print("[INFO] ILP model solved successfully.")
        graph_solution = graph_info_mo
        r_sol = {v: var_dicts['r'][v].X for v in graph_solution['nodes']}
        w_r_sol = {(src,dst): var_dicts['w_r'][(src,dst)].X if (src,dst) in var_dicts['w_r'] else ( int(graph_solution['edges'][(src,dst,_)]['weight']) + r_sol[dst] - r_sol[src] )   for (src,dst,_) in graph_solution['edges']}

        print("\n--- Retiming variables (r) ---")
        for v, val in r_sol.items():
            print(f"  r({v}) = {val}")
        print("\n--- Updated edge weights (w_r) ---")
        for e, val in w_r_sol.items():
            print(f"  w_r({e}) = {val}")

        # 4) Write updated DOT file
        write_updated_dot(graph_solution, r_sol, w_r_sol, f"{output_dot}_init.dot", pretty_print=2)

        exit(0) # Exit code 0 indicates classic retiming was performed

    if run_retime_to_PIs:
        # Retime the registers to the PIs
        lp_file = base_lp_file + "_retimePIs.lp"
        model, var_dicts = retime_to_PIs(graph_info, sameRetVars=oldNode2NewNode_1)
        print(f"[INFO] Built ILP model for retiming registers to the PIs: {lp_file}")
        time1 = time.time()
        date = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time1))
        model.optimize()
        time2 = time.time()
        elapsed_time = time2 - time1
        if time_log:
            with open(time_log, 'a') as f:
                f.write(f"Date: {date}\n")
                f.write(f"Time start : {time1}\n")
                f.write(f"Time end   : {time2}\n")
                f.write(f"Elapsed time: {elapsed_time:.2f} seconds\n")
        assert model.status == GRB.OPTIMAL, "The ILP model for retiming to PIs was not solved to optimality"
        print(f"Model status: {model.status}")
        print("[INFO] ILP model for retiming to PIs solved successfully.")
        graph_solution = graph_info_mo
        r_sol = {v: var_dicts['r'][v].X for v in graph_solution['nodes']}
        w_r_sol = {(src,dst): var_dicts['w_r'][(src,dst)].X if (src,dst) in var_dicts['w_r'] else ( int(graph_solution['edges'][(src,dst,_)]['weight']) + r_sol[dst] - r_sol[src] )   for (src,dst,_) in graph_solution['edges']}
        # Count the number of registers retimed to the PIs and assert that there is at least one
        num_regs_at_PIs = -1
        for (u,v,i), e_data in graph_info['edges'].items():
            # Check if src is a PI
            if is_PI(u, graph_info) and int(var_dicts['w_r'][(u,v)].X) > 0:
                if num_regs_at_PIs == -1:
                    num_regs_at_PIs = int(var_dicts['w_r'][(u,v)].X)
                    break
        assert num_regs_at_PIs > 0, "No registers were retimed to the PIs"
        print(f"--- Retiming variables (r) ---")
        for v, val in r_sol.items():
            print(f"  r({v}) = {val}")
        print(f"--- Updated edge weights (w_r) ---")
        for e, val in w_r_sol.items():
            print(f"  w_r({e}) = {val}")
        # Write updated DOT file
        write_updated_dot(graph_solution, r_sol, w_r_sol, f"{output_dot}_retimePIs.dot", pretty_print=2)

        #Exit after retiming to PIs
        exit(0) # Exit code 0 indicates retiming to PIs was performed

    # 5) Hotspot power-reduction retiming:
    #       - extract the expected glitches
    #       - compute the expected power reduction for each node
    #       - find the nodes with the highest power reduction per PI-PO path
    #       - create a new ILP model
    #       - fix previous registers in the graph
    #       - enforce register presence constraints
    #       - solve the ILP model

    # 5a) Compute the expected glitches
    if expected_glitches_file is not None:
        # extract expected glitches from the file
        expected_glitches = toggle_nodes_val
    else:
        assert False, "Implementation for expected glitches not provided"

    # 5b) Compute the expected power reduction for each node
    power_reduction = compute_power_reduction(graph_info, expected_glitches)

    print(f"[INFO] Extracting the highest power reduction per PI-PO path")
    # 5c) Find the nodes with the highest power reduction per PI-PO path
    max_pow_red_set = find_max_pow_red_set(graph_info, power_reduction, copy_oldNode2NewNode_1, oldNode2NewNode_1)

    if len(max_pow_red_set) == 0:
        print(f"[INFO] No more power reduction possible.")
        exit(3)

    # 5d) Create a new ILP model without frequency constraints
    lp_file = base_lp_file + f"_stage.lp"
    model, var_dicts = build_ilp_model(graph_info, theta=theta, cap_in_FF=0, M=M, resolution=1,
                                       probs_PIs=0, coeff_power=0, file_lp=lp_file, sameRetVars=oldNode2NewNode_1, no_freq_constraints=True)

    # 5e) Fix the registers already existing in the graph
    for src, dst in enforcing_weights.keys():
        model.addConstr(var_dicts['w_r'][(src,dst)] >= enforcing_weights[(src,dst)], name=f"fix_reg_{src}_{dst}")

    # 5f) Enforce register presence constraints
    for node in max_pow_red_set:
        for fanout in graph_info['fanouts'][node]:
            model.addConstr(var_dicts['regpresence'][(node, fanout)] >= 1, name=f"pow_red_reg_{node}_{fanout}")
            enforcing_weights[(node, fanout)] = 1

    # 5g) Solve the ILP model
    time1 = time.time()
    date = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time1))
    model.optimize()
    time2 = time.time()
    elapsed_time = time2 - time1
    if time_log:
        with open(time_log, 'a') as f:
            f.write(f"Date: {date}\n")
            f.write(f"Time start : {time1}\n")
            f.write(f"Time end   : {time2}\n")
            f.write(f"Elapsed time: {elapsed_time:.2f} seconds\n")

    if model.status != GRB.OPTIMAL:
        print(f"[INFO] No more power reduction possible.")
        exit(3)

    assert model.status == GRB.OPTIMAL, f"The ILP model `{lp_file}` was not solved to optimality"

    print("[INFO] ILP model solved successfully.")
    graph_solution = graph_info_mo
    r_sol = {v: var_dicts['r'][v].X for v in graph_solution['nodes']}
    w_r_sol = {(src,dst): var_dicts['w_r'][(src,dst)].X if (src,dst) in var_dicts['w_r'] else ( int(graph_solution['edges'][(src,dst,_)]['weight']) + r_sol[dst] - r_sol[src] )   for (src,dst,_) in graph_solution['edges']}

    print("\n--- Retiming variables (r) ---")
    for v, val in r_sol.items():
        print(f"  r({v}) = {val}")
    print("\n--- Updated edge weights (w_r) ---")
    for e, val in w_r_sol.items():
        print(f"  w_r({e}) = {val}")

    # 6) Write updated DOT file
    write_updated_dot(graph_solution, r_sol, w_r_sol, f"{output_dot}.dot", pretty_print=2)

    # 7) Record the enforced registers so subsequent pipeline stages keep them fixed
    if unmovable_regs_file is None:
        unmovable_regs_file = "unmovable_regs.txt"
    with open(unmovable_regs_file, 'w') as f:
        for src, dst in enforcing_weights.keys():
            f.write(f"{src},{dst}\n")

    exit(0) # Exit code 0 indicates that hotspot retiming was performed

if __name__ == "__main__":
    main()
