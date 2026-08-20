import gurobipy as gp
import math
from gurobipy import GRB

def add_constraints_retiming(model, graph_info, var_dicts, M):
    """
    Retiming constraints:
      w_r(e_{u,v}) = w(e_{u,v}) + r(v) - r(u)
      w_r(e_{u,v}) >= 0
      w_r(e_{u,v}) <= M * regpresence(u,v)
      w_r(e_{u,v}) >= regpresence(u,v)
    """
    r_vars = var_dicts['r']
    w_r_vars = var_dicts['w_r']
    regpresence_vars = var_dicts['regpresence']

    for (u,v,i), e_data in graph_info['edges'].items():
        w_uv = e_data['weight']
        model.addConstr(
            w_r_vars[(u,v)] == w_uv + r_vars[v] - r_vars[u],
            name=f"retimingDef_{u}_{v}"
        )
        model.addConstr(
            w_r_vars[(u,v)] >= 0,
            name=f"retimingNonNeg_{u}_{v}"
        )
    
    # ensure that all PIs and POs have retiming value equal 0
    for n in graph_info['nodes']:
        if len(graph_info['fanins'][n]) == 0:
            model.addConstr(r_vars[n] == 0, name=f"retimingPI_{n}")
        if len(graph_info['fanouts'][n]) == 0:
            model.addConstr(r_vars[n] == 0, name=f"retimingPO_{n}")

        if M > 0:
            for j in graph_info['fanins'][n]:
                # w_r(e_{j,n}) <= M * regpresence(j,n)
                model.addConstr(
                    w_r_vars[(j,n)] <= M * regpresence_vars[(j,n)],
                    name=f"retiming_reg1_{j}_{n}"
                )
                # w_r(e_{j,n}) >= regpresence_vars[(j,n)]
                model.addConstr(
                    w_r_vars[(j,n)] >= regpresence_vars[(j,n)],
                    name=f"retiming_reg2_{j}_{n}"
                )

def add_constraints_frequency(model, graph_info, var_dicts, theta, clk2q_time):
    """
    Frequency constraints:
      combdelay(n) >= combdelay(j) + delta(n) - 2 * theta * regpresence(n,j)
      combdelay(n) >= delta(n)
      combdelay(n) >= delta(n) + clk2q_time * regpresence(n,j) for all n in V, j in fanins(n) (if clk2q_time > 0)
      combdelay(n) <= theta
      for all n in V, j in fanins(n).
    """
    combdelay_vars = var_dicts['combdelay']
    regpresence_vars = var_dicts['regpresence']
    w_r_vars = var_dicts['w_r']

    # delta(n) => the combinational delay for node n (max of all pin-to-pin if needed)
    delta_dict = {}
    for n, n_data in graph_info['nodes'].items():
        if n_data['delays']:
            delta_n = n_data['delays']
        else:
            delta_n = 0.0
        delta_dict[n] = delta_n
        # check that theta is smaller than any combination delay
        if delta_n > theta:
            print("[ERROR] Clock period theta must be larger or equal than any combinational delay ({0} > {1})".format(delta_n, theta))
            exit(-1)


    for n in graph_info['nodes']:
        # combdelay(n) >= delta(n)
        model.addConstr(
            combdelay_vars[n] >= delta_dict[n],
            name=f"min_delay_{n}"
        )
        if clk2q_time > 0:
            # combdelay(n) >= delta(n) + clk2q_time * regpresence(j,n) for all j in fanins(n)
            for j in graph_info['fanins'][n]:
                model.addConstr(
                    combdelay_vars[n] >= delta_dict[n] + clk2q_time * regpresence_vars[(j,n)],
                    name=f"min_delay_clk2q_{j}_{n}"
                )

        # combdelay(n) <= theta
        model.addConstr(
            combdelay_vars[n] <= theta,
            name=f"cp_constraint_{n}"
        )

        for j in graph_info['fanins'][n]:
            # combdelay(n) >= combdelay(j) + delta(n) - 2*theta*regpresence(n,j)
            model.addConstr(
                combdelay_vars[n] >= combdelay_vars[j] + delta_dict[n] - 2*theta*regpresence_vars[(j,n)],
                name=f"delay_prop_{j}_{n}"
            )


def add_constraints_switching_probability(model, graph_info, var_dicts, step_max, probs_PIs, resolution, probs_switch_nodes):
    """
    Switching constraints (glitch probabilities):
      nodeGlitch^t_{j,n} >= nodeGlitch^t_j - regpresence(n,j)
      nodeGlitch^(t + Tstart(n))_{n} >= nodeGlitch^t_{j,n} * s_{j,n} / len(fanins(n))
      nodeGlitch^{0}_{j,n} >= regpresence(n,j) * P(FF^updownarrow)
      nodeGlitch^0_{n} >= P(n updownarrow)  for n in PIs
    ...
    """
    glitch_vars = var_dicts['glitch']
    glitch_edge_vars = var_dicts['glitch_edge']
    regpresence_vars = var_dicts['regpresence']

    # Build a dictionary for s_{n,j} from graph_info
    sensitivity_dict = {}
    for edge, edge_data in graph_info['edges'].items():
        src, dst, _ = edge
        ipin = edge_data['input_pin']
        sensitivity = graph_info['nodes'][dst]['sensitivity'].get(ipin, 0.0)
        sensitivity_dict[(src,dst)] = sensitivity

    # Identify Primary Inputs (nodes with no fanins)
    primary_inputs = [n for n in graph_info['nodes'] if len(graph_info['fanins'][n]) == 0]

    # Set probability for PIs: P(n^updownarrow) = probs_PIs
    PI_prob = {pi: probs_PIs for pi in primary_inputs}
    if probs_switch_nodes is None:
        probs_switch_nodes = {}
        for n in graph_info['nodes']:
            # Get the average across sensitivity values as a proxy for switching probability if not provided
            fanins_n = graph_info['fanins'][n]
            if not fanins_n:
                probs_switch_nodes[n] = probs_PIs  # For PIs, use the provided PI probability
            else:
                # Check if the node is an "ALL" node (used when doing nodes splitting)
                if "_inALL" in n:
                    # Traverse its fanins to find the original sensitivity values and compute the average
                    sum_sensitivity = 0.0
                    count_sensitivity = 0
                    for fanin in fanins_n:
                        for (src, dst), sens in sensitivity_dict.items():
                            if dst == fanin:
                                sum_sensitivity += sens
                                count_sensitivity += 1
                    avg_sensitivity = sum_sensitivity / count_sensitivity if count_sensitivity > 0 else 0.0
                else:
                    avg_sensitivity = sum(sensitivity_dict[(fanin,n)] for fanin in fanins_n) / len(fanins_n)
                probs_switch_nodes[n] = avg_sensitivity

    for n in graph_info['nodes']:
        fanins_n = list(graph_info['fanins'][n])
        num_fanins = len(fanins_n)
        combinational_delay = graph_info['nodes'][n]['delays']
        # convert delay values to timesteps using resolution: floor(delay/resolution)
        t_d_n = math.floor(float(combinational_delay)/float(resolution))

        for j in fanins_n:
            for t in range(step_max[n] + 1):
                # nodeGlitch^t_{j,n} >= nodeGlitch^t_j - regpresence(n,j)
                model.addConstr(
                    glitch_edge_vars[(j,n,t)] >= glitch_vars[(j,t)] - regpresence_vars[(j,n)],
                    name=f"glitch_prop_edge_{j}_{n}_t{t}"
                )
            # nodeGlitch^{0}_{j,n} >= regpresence(n,j)*P(FF^updownarrow)
            model.addConstr(
                glitch_edge_vars[(j,n,0)] >= regpresence_vars[(j,n)]* (probs_switch_nodes[j] if j not in primary_inputs else PI_prob[j]),
                name=f"glitch_init_ff_{j}_{n}"
            )

        # If n is a PI, nodeGlitch^0_{n} >= P(n^updownarrow)
        if n in primary_inputs:
            model.addConstr(
                glitch_vars[(n,0)] >= PI_prob[n],
                name=f"glitch_init_PI_{n}"
            )

        # nodeGlitch^(t + t_d_n)_{n} >= glitch_edge_vars[(j,n,t)] * s_{n,j}  for n in fanins
        for t in range(step_max[n] + 1 - t_d_n):
            for fanin in fanins_n:
                s_val = sensitivity_dict[(fanin,n)]
                lhs = glitch_vars[(n, t + t_d_n)]
                rhs = glitch_edge_vars[(fanin,n,t)] * s_val
                model.addConstr(lhs >= rhs, name=f"glitch_prop_node_{n}_t{t}_fanin{fanin}")

def add_constraints_power(model, graph_info, var_dicts, cap_in_FF, cap_internal_FF, frequency, internal_power_model, coeff_power, coeff_reg_count):
    """
    Power constraints:
      P_dyn_external = sum_{n in V} [ switch(n) * capLoad(n) * frequency ]
      where:
        switch(n) = sum_{t=0..step_max^n} nodeGlitchPow^t_{n}
        capLoad(n) = sum_{fo in fanouts(n)} [ capIn(fo)*(1-regpresence(n,fo)) + cap_in_FF*regpresence(n,fo) ]
    
      P_dyn_internal = sum_{n in V} [ sum_{i in fanins(n)} switch(n,i) * capInternal(n,i)] * frequency ]
      where:
        switch(n,i) = sum_{t=0..step_max^n} nodeGlitch^t_{n,i}
        capInternal(n,i) = comb_arc_cpd[n][i]

        P_ffs = num_FFs * ff_cycle_cpd

       P_total = P_dyn_external + P_dyn_internal + P_ffs
        
    We'll define a linear objective if possible. If not (because it's a product),
    you may need a specialized approach (e.g., big-M linearization if you need pure MILP).
    """
    model.setObjective(0, GRB.MINIMIZE)  # start from 0

    glitch_vars = var_dicts['glitch']
    regpresence_vars = var_dicts['regpresence']
    glitch_edge_vars = var_dicts['glitch_edge']
    comb_arc_cpd = internal_power_model['comb_arc_cpd'] if internal_power_model is not None else None
    ff_cycle_cpd = internal_power_model.get('ff_cycle_cpd') if internal_power_model is not None else None

    # Identify primary outputs (nodes with no fanouts)
    primary_outputs = [n for n in graph_info['nodes'] if len(graph_info['fanouts'][n]) == 0]

    # step_max_by_node can be derived from glitch_vars
    step_max_by_node = {}
    for (n, t) in glitch_vars.keys():
        step_max_by_node[n] = max(step_max_by_node.get(n, 0), t)

    total_power_expr = gp.LinExpr()

    external_power_expr = gp.LinExpr()
    internal_power_expr = gp.LinExpr()
    ffs_internal_power_expr = gp.LinExpr()
    ffs_external_power_expr = gp.LinExpr()


    # Add a constraint to check if there is at least one FF on the output edge of a node: regpresence_node(n) >= regpresence(n,fo) for all fo in fanouts(n)
    regpresence_node_vars = var_dicts['regpresence_node']
    for n in graph_info['nodes']:
        for fo in graph_info['fanouts'][n]:
            model.addConstr(
                regpresence_node_vars[n] >= regpresence_vars[(n,fo)],
                name=f"regpresence_node_{n}_{fo}"
            )

    all_edges = graph_info['edges']
    for n in graph_info['nodes']:
        # switch(n) = sum_{t=0..step_max^n} glitch_vars[(n, t)]
        switch_expr = gp.quicksum(glitch_vars[(n,t)] for t in range(step_max_by_node[n] + 1))

        # capLoad(n) = sum_{fo in fanouts(n)} [ in_caps[ipin]*(1-regpresence(n,fo)) ] + cap_in_FF*regpresence_node(n)
        n_output_edges = [e for e in all_edges.keys() if e[0] == n]
        fanouts_n = graph_info['fanouts'][n]
        if not fanouts_n:
            cap_load_expr = 0
        else:
            cap_load_expr = gp.quicksum(
                graph_info['nodes'][fo]['in_caps'][ all_edges[(_,fo,__)]['input_pin'] ]*(1 - regpresence_vars[(n,fo)]) 
                for (_,fo,__) in n_output_edges 
            )
            cap_load_expr += cap_in_FF * regpresence_node_vars[n]

        # node power = switch(n)*capLoad(n)*frequency
        # This is a product of two linear expressions => bilinear. 
        # For pure MILP, you might need big-M or a different approach.
        # Here, we add it directly as a bilinear term (if license supports).
        external_power_expr += switch_expr * cap_load_expr * frequency

        if comb_arc_cpd is not None:
            if n in primary_outputs:
                continue
            if "_inALL" in n: # Skip special shallow node used for connecting multiple nodes 
                continue
            # P_dyn_internal = sum_{i in fanins(n)} nodeGlitch^t_{j,n} * capArc(n,i) * frequency
            fanins_n = graph_info['fanins'][n]
            if not fanins_n:
                continue
            for i in fanins_n:
                # switch(n,i) = sum_{t=0..step_max^n} glitch_edge_vars[(i, n, t)]
                switch_expr_i = gp.quicksum(glitch_edge_vars[(i,n,t)] for t in range(step_max_by_node[n] + 1))
                # capArc(n,i) = effective internal capacitance-per-switch of the arc,
                # taken from the internal power model
                input_pin = 0
                for (_i,_n,_) in all_edges:
                    if i == _i and n == _n:
                        input_pin = all_edges[(i,n,_)]['input_pin']
                cap_arc_expr = comb_arc_cpd[n][str(input_pin)]
                internal_power_expr += switch_expr_i * cap_arc_expr * frequency
        else:
            internal_power_expr = 0
            ffs_internal_power_expr = 0

    # Adding external power from FFs: P_ffs_external = sum_{fo in fanouts(n)} regpresence(n,fo) * in_caps[ipin] * glitch_edge_vars[(n,fo,0)] * frequency
    for n in graph_info['nodes']:
        n_output_edges = [e for e in all_edges.keys() if e[0] == n]
        fanouts_n = graph_info['fanouts'][n]
        if not fanouts_n:
            continue
        for (_,fo,__) in n_output_edges:
            ## Add constraints to linearize the product of regpresence and glitch_edge_vars using a new variable FF_external_power_{n}_{fo}
            ff_external_power_var = model.addVar(vtype=GRB.CONTINUOUS, name=f"FF_external_power_{n}_{fo}", lb=0.0)
            ## FF_external_power_{n}_{fo} = regpresence(n,fo) * glitch_edge_vars[(n,fo,0)] * in_caps[ipin] * frequency
            ## which can be linearized as follows:
            ##   FF_external_power_{n}_{fo} <= regpresence(n,fo)
            ##   FF_external_power_{n}_{fo} <= glitch_edge_vars[(n,fo,0)]
            ##   FF_external_power_{n}_{fo} >= regpresence(n,fo) + glitch_edge_vars[(n,fo,0)] - 1
            model.addConstr( ff_external_power_var <= regpresence_vars[(n,fo)], name=f"FF_external_power_regpresence_{n}_{fo}" )
            model.addConstr( ff_external_power_var <= glitch_edge_vars[(n,fo,0)], name=f"FF_external_power_glitch_{n}_{fo}" )
            model.addConstr( ff_external_power_var >= regpresence_vars[(n,fo)] + glitch_edge_vars[(n,fo,0)] - 1, name=f"FF_external_power_comb_{n}_{fo}" )
            ffs_external_power_expr += ff_external_power_var * graph_info['nodes'][fo]['in_caps'][ all_edges[(_,fo,__)]['input_pin'] ] * frequency 

    w_r_vars = var_dicts['w_r']
    w_r_node_vars = var_dicts['w_r_node']
    total_register_count = gp.LinExpr()
    # Compute the maximum register count for each node
    # w_r_max(n) = max(w_r(e_{n,j})) for all j in fanouts(n)
    for n in graph_info['nodes']:
        # w_r_max(n) = w_r_node_vars[n]
        w_r_n = w_r_node_vars[n]
        for j in graph_info['fanouts'][n]:
            # w_r(e_{n,j}) = w_r_vars[(n,j)]
            w_r_n_j = w_r_vars[(n,j)]
            model.addConstr(w_r_n >= w_r_n_j, name=f"max_w_r_{n}_{j}")
        # Compute the total register count as the sum of the maximum register counts for each node
        total_register_count += w_r_n
    
    # Compute the power caused by the registers. When a structured internal-power
    # model is available, the FF term comes from the report-derived clock cycle
    # energy plus the output-related cycle energy. The CLI scalar remains as a
    # fallback for legacy JSON inputs that do not provide FF coefficients.
    ff_internal_cpd = None
    if ff_cycle_cpd is not None:
        ff_internal_cpd = ff_cycle_cpd.get('modeled_cycle_cpd_ff')
        if ff_internal_cpd is None:
            ff_internal_cpd = ff_cycle_cpd.get('clock_cycle_cpd_ff', 0.0) + ff_cycle_cpd.get('output_cycle_cpd_ff', 0.0)
    elif cap_internal_FF is not None:
        ff_internal_cpd = cap_internal_FF

    if ff_internal_cpd is not None:
        ffs_internal_power_expr = total_register_count * ff_internal_cpd * frequency

    total_power_expr = external_power_expr + internal_power_expr + ffs_internal_power_expr + ffs_external_power_expr
    
    # Optimization objective: total power + coeff_reg * total_register_count
    optimization_expr = gp.LinExpr()
    optimization_expr = coeff_power * total_power_expr + coeff_reg_count * total_register_count

    model.setObjective(optimization_expr, GRB.MINIMIZE)

    var_dicts['total_power'] = total_power_expr
    var_dicts['internal_power_expr'] = internal_power_expr
    var_dicts['external_power_expr'] = external_power_expr
    var_dicts['ffs_internal_power_expr'] = ffs_internal_power_expr
    var_dicts['ffs_external_power_expr'] = ffs_external_power_expr
    var_dicts['num_ffs'] = total_register_count

# function to add variables and constraints in the ILP mode to ensure same retiming variables for split nodes
def add_constraints_same_retiming(model, var_dicts, sameRetVars):
    r_vars = var_dicts['r']
    for oldNode, newNodes in sameRetVars.items():
        if oldNode not in r_vars:
            r_vars[oldNode] = model.addVar(vtype=GRB.INTEGER, name=f"r_{oldNode}", lb=-GRB.INFINITY)
        for newNode in newNodes:
            if newNode not in r_vars:
                r_vars[newNode] = model.addVar(vtype=GRB.INTEGER, name=f"r_{newNode}")
            model.addConstr(r_vars[oldNode] == r_vars[newNode], name=f"sameRet_{oldNode}_{newNode}")

# function to add constraint to limit the total number of registers in the retimed circuit
def add_max_reg_count_constraint(model, var_dicts, max_reg_count):
    total_register_count = var_dicts['num_ffs']
    if total_register_count is not None:
        model.addConstr(total_register_count <= (max_reg_count + 2), name="max_reg_count_constraint")
