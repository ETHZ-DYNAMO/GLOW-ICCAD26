import gurobipy as gp
import math
from gurobipy import GRB

# Import the constraint functions
from constraints import (
    add_constraints_retiming,
    add_constraints_frequency,
    add_constraints_switching_probability,
    add_constraints_power,
    add_constraints_same_retiming,
    add_max_reg_count_constraint
)

def build_ilp_model(
    graph_info,
    theta=10.0,
    cap_in_FF=0.5,
    cap_internal_FF=None,
    M=1000,
    resolution=1.0,
    probs_PIs=0.5,
    coeff_power=1.0,
    coeff_reg_count=0.1,
    file_lp="model.lp",
    sameRetVars=None,
    internal_power_model=None,
    probs_nodes_val=None,
    no_freq_constraints=False,
    max_reg_count=None,
    clk2q_time=0.0
):
    """
    Build the ILP model in Gurobi, add constraints in a modular fashion,
    and return (model, var_dicts).
    """
    # compute step_max
    step_max = {n: (math.ceil(theta/resolution)) for n in graph_info['nodes']}


    model = gp.Model("retiming_model")

    # 1) Define variables

    # retiming r(v) - integer
    r_vars = {}
    for v in graph_info['nodes']:
        r_vars[v] = model.addVar(vtype=GRB.INTEGER, name=f"r_{v}", lb=-GRB.INFINITY)

    # updated weight w_r(u,v)
    w_r_vars = {}
    for (u,v,i) in graph_info['edges']:
        w_r_vars[(u,v)] = model.addVar(vtype=GRB.INTEGER, name=f"w_r_{u}_{v}")

    # vars to store the maximum across the w_r vars for a node across all its edges with fanouts
    w_r_node_vars = {}
    for n in graph_info['nodes']:
        # define w_node_{n}
        w_r_node_vars[n] = model.addVar(vtype=GRB.INTEGER, name=f"w_r_max_{n}")

    # combdelay(n) - continuous
    combdelay_vars = {}
    for n in graph_info['nodes']:
        combdelay_vars[n] = model.addVar(vtype=GRB.CONTINUOUS, name=f"combdelay_{n}", lb=0.0)

    # regpresence(u,v) - binary
    regpresence_vars = {}
    for (u,v,i) in graph_info['edges']:
        var_name = f"regpres_{u}_{v}"
        regpresence_vars[(u,v)] = model.addVar(vtype=GRB.BINARY, name=var_name)

    # regpresence_node(n) - binary
    regpresence_node_vars = {}
    for n in graph_info['nodes']:
        var_name = f"regpres_node_{n}"
        regpresence_node_vars[n] = model.addVar(vtype=GRB.BINARY, name=var_name)

    # glitch vars (nodeGlitch^t_n) and nodeGlitch^t_{j,n}
    glitch_vars = {}
    glitch_edge_vars = {}
    for n in graph_info['nodes']:
        # define glitch_{n,t} for t in [0..theta/resolution]
        for t in range(step_max[n] + 1):
            glitch_vars[(n,t)] = model.addVar(vtype=GRB.CONTINUOUS,
                                              name=f"glitch_{n}_{t}",
                                              lb=0.0, ub=1.0)

        # define glitch_edge_{j,n,t}
        for j in graph_info['fanins'][n]:
            for t in range(step_max[n] + 1):
                glitch_edge_vars[(j,n,t)] = model.addVar(vtype=GRB.CONTINUOUS,
                                                         name=f"glitch_{j}_{n}_{t}",
                                                         lb=0.0, ub=1.0)

    var_dicts = {
        'r': r_vars,
        'w_r': w_r_vars,
        'w_r_node': w_r_node_vars,
        'combdelay': combdelay_vars,
        'regpresence': regpresence_vars,
        'regpresence_node': regpresence_node_vars,
        'glitch': glitch_vars,
        'glitch_edge': glitch_edge_vars
    }

    # 2) Add constraints (modular)
    assert M > 0, "M must be positive"
    add_constraints_retiming(model, graph_info, var_dicts, M)
    if not no_freq_constraints:
        add_constraints_frequency(model, graph_info, var_dicts, theta, clk2q_time)
    add_constraints_switching_probability(model, graph_info, var_dicts, step_max, probs_PIs, resolution, probs_nodes_val)
    freq = 1.0 / theta if theta != 0 else 1.0
    add_constraints_power(model, graph_info, var_dicts, cap_in_FF, cap_internal_FF, freq, internal_power_model, coeff_power, coeff_reg_count)

    # 3) Add constraints to ensure that the retiming variables are the same for nodes that were split
    if sameRetVars:
        add_constraints_same_retiming(model, var_dicts, sameRetVars)

    # Add constraint to limit the total number of registers if max_reg_count is specified
    if max_reg_count is not None:
        add_max_reg_count_constraint(model, var_dicts, max_reg_count)

    # Dump the ILP to a file
    model.write(file_lp)

    return model, var_dicts

# function to check if node is a PI
def is_PI(node, graph_info):
    return len(graph_info['fanins'][node]) == 0

# Function to write ILP model to retime all the registers to the PIs
def retime_to_PIs(graph_info, sameRetVars=None):
    model = gp.Model("retiming_model")
    # 1) Define variables

    # retiming r(v) - integer
    r_vars = {}
    for v in graph_info['nodes']:
        r_vars[v] = model.addVar(vtype=GRB.INTEGER, name=f"r_{v}", lb=-GRB.INFINITY)

    # updated weight w_r(u,v)
    w_r_vars = {}
    for (u,v,i) in graph_info['edges']:
        w_r_vars[(u,v)] = model.addVar(vtype=GRB.INTEGER, name=f"w_r_{u}_{v}")

    # vars to store the maximum across the w_r vars for a node across all its edges with fanouts
    w_r_node_vars = {}
    for n in graph_info['nodes']:
        # define w_node_{n}
        w_r_node_vars[n] = model.addVar(vtype=GRB.INTEGER, name=f"w_r_max_{n}")

    # combdelay(n) - continuous
    combdelay_vars = {}
    for n in graph_info['nodes']:
        combdelay_vars[n] = model.addVar(vtype=GRB.CONTINUOUS, name=f"combdelay_{n}", lb=0.0)

    # regpresence(u,v) - binary
    regpresence_vars = {}
    for (u,v,i) in graph_info['edges']:
        var_name = f"regpres_{u}_{v}"
        regpresence_vars[(u,v)] = model.addVar(vtype=GRB.BINARY, name=var_name)

    var_dicts = {
        'r': r_vars,
        'w_r': w_r_vars,
        'w_r_node': w_r_node_vars,
        'combdelay': combdelay_vars,
        'regpresence': regpresence_vars
    }
    # 2) Add constraints (modular)
    add_constraints_retiming(model, graph_info, var_dicts, M=-1)  # M is not needed here, set to -1

    if sameRetVars:
        add_constraints_same_retiming(model, var_dicts, sameRetVars)
    
    # 3) Add optimization function to ensure that all registers are retimed to the PIs
    obj = gp.LinExpr()
    for (u,v,i), e_data in graph_info['edges'].items():
        # Check if src is a PI
        if is_PI(u, graph_info):
            # We want to maximize the number of registers retimed to the PIs
            obj += w_r_vars[(u,v)]
    model.setObjective(obj, GRB.MAXIMIZE)
    return model, var_dicts
        


def write_updated_dot(graph_info, r_sol, w_r_sol, out_filename, pretty_print=0):
    """
    Writes a DOT file with updated retiming values in each node's label and 
    (optionally) updated edge weights in the edges' labels.
    """
    import pydot

    out_graph = pydot.Dot("RetimedGraph", graph_type="digraph")

    # Add nodes
    for n, n_data in graph_info['nodes'].items():
        #old_label = n_data['label'] if n_data['label'] else ""
        old_label = n
        # Append the retiming variable to the label
        if pretty_print == 0:
            new_label = f"{old_label}\nr={int(r_sol[n])}"
        elif pretty_print >= 1:
            new_label = f'retiming="{int(r_sol[n])}"'
        node = pydot.Node(n, label=new_label)
        out_graph.add_node(node)

    # Add edges
    for (u,v,i), e_data in graph_info['edges'].items():
        # Original weight
        old_weight = e_data['weight']
        # Retimed weight
        w_r_val = w_r_sol[u,v]
        # Combine info if you like:
        edge_label = f"oldW={old_weight}, newW={int(w_r_val)}"
        if pretty_print == 0:
            edge = pydot.Edge(u, v, label=edge_label)
        elif pretty_print == 1:
            edge = pydot.Edge(u, v)
        else:
            edge_label = f'old_weight={old_weight}; new_weight={int(w_r_val)}; output_pin={e_data["output_pin"]}; input_pin={e_data["input_pin"]};'
            edge = pydot.Edge(u, v, label=edge_label)
        out_graph.add_edge(edge)

    out_graph.write_raw(out_filename)
    print(f"[INFO] Wrote updated DOT to: {out_filename}")
