import pydot
import re
import json

def _get_comb_arc_cpd(internal_power_model):
    if internal_power_model is None:
        return None
    if 'comb_arc_cpd' in internal_power_model:
        return internal_power_model['comb_arc_cpd']
    return internal_power_model


def _normalize_legacy_internal_power_model(payload):
    return {
        'schema_version': 1,
        'nom_voltage_v': None,
        'source_report': None,
        'comb_arc_cpd': payload,
        'ff_cycle_cpd': None,
        'ff_cell_models': {},
        'ff_instances': {},
    }


def _normalize_schema_v2_internal_power_model(payload):
    comb_arc_cpd = {}
    for node, node_payload in payload.get('comb_cells', {}).items():
        comb_arc_cpd[node] = {}
        for ipin, opin_payload in node_payload.get('arcs', {}).items():
            comb_arc_cpd[node][str(ipin)] = {}
            for opin, arc_payload in opin_payload.items():
                comb_arc_cpd[node][str(ipin)][str(opin)] = float(arc_payload['cpd_eff_ff'])
    ff_cycle_cpd = payload.get('ff_cycle_cpd')
    if ff_cycle_cpd is not None:
        # Preserve the aggregated FF metadata so the MILP can use the report-
        # derived clock/output cycle coefficient while graph transforms keep
        # operating only on the combinational arc map.
        ff_cycle_cpd = {
            key: float(value) if isinstance(value, (float, int)) else value
            for key, value in ff_cycle_cpd.items()
        }
    return {
        'schema_version': int(payload.get('schema_version', 2)),
        'nom_voltage_v': payload.get('nom_voltage_v'),
        'source_report': payload.get('source_report'),
        'comb_arc_cpd': comb_arc_cpd,
        'ff_cycle_cpd': ff_cycle_cpd,
        'ff_cell_models': payload.get('ff_cell_models', {}),
        'ff_instances': payload.get('ff_instances', {}),
    }


def _validate_internal_power_model(internal_power_model, graph_info):
    comb_arc_cpd = _get_comb_arc_cpd(internal_power_model)
    nodes = graph_info['nodes']
    # Collect the list of primary inputs (i.e., nodes with no fanins)
    primary_inputs = [node for node, fanins in graph_info['fanins'].items() if len(fanins) == 0]
    # Collect the list of primary outputs (i.e., nodes with no fanouts)
    primary_outputs = [node for node, fanouts in graph_info['fanouts'].items() if len(fanouts) == 0]
    for node, node_info in nodes.items():
        if node in primary_inputs or node in primary_outputs:
            continue
        assert node in comb_arc_cpd, f"Node {node} not found in internal power model"
        assert len(comb_arc_cpd[node]) == len(node_info['in_caps']), f"Node {node} number of inputs pins in the internal power model does not match the number of input pins in the graph_info"
        for ipin, cap_value in comb_arc_cpd[node].items():
            assert len(cap_value)*len(comb_arc_cpd[node]) == len(node_info['delays']), f"Node {node} number of output pins in the internal power model does not match the number of output pins in the graph_info"
    return internal_power_model


# function to extract internal capacitance values from the file
def extract_internal_capacitance(internal_caps_file, graph_info):
    with open(internal_caps_file, 'r') as f:
        payload = json.load(f)
    if isinstance(payload, dict) and payload.get('schema_version') == 2:
        internal_power_model = _normalize_schema_v2_internal_power_model(payload)
    else:
        internal_power_model = _normalize_legacy_internal_power_model(payload)
    return _validate_internal_power_model(internal_power_model, graph_info)

def isPositiveInt(s):
    return bool(re.fullmatch(r"\d+", s))

def printNodesInfo(graph_info):
    print("\n--- Nodes Info ---")
    for node, node_info in graph_info['nodes'].items():
        print(f"Node: {node}")
        print(f"  Input Capacitances: {node_info['in_caps']}")
        print(f"  Delays: {node_info['delays']}")
        print(f"  Sensitivity: {node_info['sensitivity']}")

def printEdgesInfo(graph_info):
    print("\n--- Edges Info ---")
    for edge, edge_info in graph_info['edges'].items():
        src, dst, ipin = edge
        print(f"Edge: {src} -> {dst}")
        print(f"  Weight: {edge_info['weight']}")
        if 'input_pin' in edge_info:
            print(f"  Input Pin: {edge_info['input_pin']}")
        if 'output_pin' in edge_info:
            print(f"  Output Pin: {edge_info['output_pin']}")

# function to verify the correctness of the PIs and POs format
# PIs should not have delays or sensitivity or InCaps information
# POs should not have delays or sensitivity information but should have InCaps information
def checkPIPOCorrectFormat(graph_info):
    node_noDelays_noSensitivity_InCaps = []
    node_noDelays_noSensitivity_noInCaps = []
    for node, node_info in graph_info['nodes'].items():
        if len(node_info['delays']) == 0 and len(node_info['sensitivity']) == 0:
            if len(node_info['in_caps']) == 0:
                node_noDelays_noSensitivity_noInCaps.append(node)
            else:
                node_noDelays_noSensitivity_InCaps.append(node)
    
    error = False
    remove_clock = False
    for node, fanins in graph_info['fanins'].items():
        if len(fanins) == 0:
            if node not in node_noDelays_noSensitivity_noInCaps:
                print(f"Node {node} has no fanins, but has delays,sensitivity or InCaps  information")
                error = True

    for node, fanouts in graph_info['fanouts'].items():
        if len(fanouts) == 0:
            if node not in node_noDelays_noSensitivity_InCaps:
                if node == "clock":
                    remove_clock = True
                    continue
                print(f"Node {node} has no fanouts, but has delays or sensitivity or it does not have InCaps information")
                error = True

    if "clock" in graph_info['nodes']:
        del graph_info['nodes']["clock"]
    if "clock" in graph_info['fanouts']:
        del graph_info['fanouts']["clock"]

    assert (error == False), "Error in the format of PIs or POs"


def checkInfoPinPout(info, node):
    list_opin = []
    list_ipin = []
    for (ipin, opin), value in info.items():
        list_opin.append(opin)
        list_ipin.append(ipin)
    assert (set(list_opin) == set(range(max(list_opin) + 1))), f"Output pins are not continuous in the range 0 to {max(list_opin)} for node {node}"
    assert (set(list_ipin) == set(range(max(list_ipin) + 1))), f"Input pins are not continuous in the range 0 to {max(list_ipin)} for node {node}"

def getMaxOutputPins(info):
    max_opin = -1
    for (ipin, opin), value in info.items():
        if opin > max_opin:
            max_opin = opin
    return max_opin

def getNewNodeNameOut(node, i):
    return f"{node}_out{i}"

def getNewNodeNameIn(node, i):
    return f"{node}_in{i}"

# function to split the nodes with multiple output pins into multiple nodes 
def splitMultiOutputPinsNodes(graph_info, internal_power_model=None, probs_nodes_val=None, verbose=False):
    """
    Parse the initial graph_info obtained from parse_dot function and split the nodes with multiple output pins into multiple nodes

    Returns:
    graph_info = {
        'nodes': {
            node_name: {
                'in_caps': {pin_in: cap_value, ...},
                'delays': {(pin_in, pin_out): delay_value, ...},
                'sensitivity': {(pin_in, pin_out): sens_value, ...},
                'comment': str or None,
            },
            ...
        },
        'edges': {
            (u_name, v_name, pin_in): {'weight': w, 'input_pin': pin_in, 'output_pin': pin_out},
            ...
        },
        'fanins': { node_name: set_of_fanin_nodes, ... },
        'fanouts': { node_name: set_of_fanout_nodes, ... }
    }
    """

    node_mapping = {}

    newNodes = {}

    comb_arc_cpd = _get_comb_arc_cpd(internal_power_model)

    # split the nodes with multiple output pins into multiple nodes
    for node, node_info in graph_info['nodes'].items():
        delays = node_info['delays']
        sensitivity = node_info['sensitivity']
        in_caps = node_info['in_caps']
        if len(delays) > 0:
            checkInfoPinPout(delays, node)
            checkInfoPinPout(sensitivity, node)
            maxOPin = getMaxOutputPins(delays)
            assert ( maxOPin == getMaxOutputPins(sensitivity) ), f"Node {node} has different number of output pins in delays and sensitivity information"
            if maxOPin > 0:
                node_mapping[node] = maxOPin
                for i in range(maxOPin + 1):
                    new_node_name = getNewNodeNameOut(node, i)
                    newNodes[new_node_name] = {
                        'in_caps': in_caps,
                        'delays': {(ipin, 0): value for (ipin, opin), value in delays.items() if opin == i},
                        'sensitivity': {(ipin, 0): value for (ipin, opin), value in sensitivity.items() if opin == i},
                        'comment': node_info['comment']
                    }

                    if comb_arc_cpd is not None:
                        # Only the combinational arc coefficients follow the node splitting.
                        comb_arc_cpd[new_node_name] = {}
                        for ipin, cap_data in comb_arc_cpd[node].items():
                            for opin, cap_value in cap_data.items():
                                if int(opin) == int(i):
                                    comb_arc_cpd[new_node_name][ipin] = cap_value

                    if probs_nodes_val is not None:
                        # update the probabilities of switching for the new nodes
                        probs_nodes_val[new_node_name] = probs_nodes_val[node][str(i)]

                if comb_arc_cpd is not None:
                    # remove the old node from the combinational arc coefficient dictionary
                    del comb_arc_cpd[node]
                
                if probs_nodes_val is not None:
                    # remove the old node from the probabilities dictionary
                    del probs_nodes_val[node]

    if comb_arc_cpd is not None:
        # update the format of the combinational arc coefficients for nodes with only one output pin
        new_internal_caps = {}
        for node, cap_data in comb_arc_cpd.items():
            if node not in newNodes.keys():
                new_internal_caps[node] = {}
                for ipin, cap_value in cap_data.items():
                    assert len(cap_value) == 1, f"Node {node} has multiple output pins in combinational arc coefficients"
                    new_internal_caps[node][ipin] = cap_value["0"]
        comb_arc_cpd.update(new_internal_caps)

    if probs_nodes_val is not None:
        # update the format of the probabilities of switching information for other nodes with only one output pin
        new_probs_nodes_val = {}
        for node, prob_data in probs_nodes_val.items():
            if node not in newNodes.keys():
                assert len(prob_data) == 1, f"Node {node} has multiple output pins in probabilities of switching information"
                new_probs_nodes_val[node] = prob_data["0"]
        probs_nodes_val.update(new_probs_nodes_val)

    for node in newNodes.keys():
        graph_info['nodes'][node] = newNodes[node]
        graph_info['fanins'][node] = set()
        graph_info['fanouts'][node] = set()
    
    inCaps2update = set()

    edges2remove = []
    edges2add = {}
    # update the edges with the new node names and right output pins
    for edge, edge_info in graph_info['edges'].items():
        src, dst, i_pin = edge
        if dst in node_mapping:
            inCaps2update.add(dst)
        if src in node_mapping:
            edges2remove.append(edge)
            if dst in node_mapping:
                output_pin = edge_info['output_pin']
                maxOPin = node_mapping[dst]
                for i in range(maxOPin + 1):
                    new_src = getNewNodeNameOut(src, output_pin)
                    new_dst = getNewNodeNameOut(dst, i)
                    new_edge = (new_src, new_dst, i_pin)
                    new_edge_info = edge_info.copy()
                    new_edge_info['output_pin'] = 0
                    edges2add[new_edge] = new_edge_info
            else:
                output_pin = edge_info['output_pin']
                new_node_name = getNewNodeNameOut(src, output_pin)
                new_edge = (new_node_name, dst, i_pin)
                new_edge_info = edge_info.copy()
                new_edge_info['output_pin'] = 0
                edges2add[new_edge] = new_edge_info
        elif dst in node_mapping:
            edges2remove.append(edge)
            maxOPin = node_mapping[dst]
            for i in range(maxOPin + 1):
                new_dst = getNewNodeNameOut(dst, i)
                new_edge = (src, new_dst, i_pin)
                new_edge_info = edge_info.copy()
                edges2add[new_edge] = new_edge_info

    # update the input capacitance for the nodes that have been multiplied
    for node in inCaps2update:
        maxOPin = node_mapping[node]
        in_caps = graph_info['nodes'][node]['in_caps'].copy()
        for i in range(maxOPin + 1):
            new_node_name = getNewNodeNameOut(node, i)
            for ipin, cap in in_caps.items():
                graph_info['nodes'][new_node_name]['in_caps'][ipin] = cap/float(maxOPin + 1)

    # update the graph_info with the new edges and remove the old edges
    for edge, edge_info in edges2add.items():
        graph_info['edges'][edge] = edge_info
        src, dst, ipin = edge
        graph_info['fanouts'][src].add(dst)
        graph_info['fanins'][dst].add(src)

    for edge in edges2remove:
        del graph_info['edges'][edge]

    for node in node_mapping.keys():
        del graph_info['nodes'][node]
        del graph_info['fanins'][node]
        del graph_info['fanouts'][node]
        for fanins in graph_info['fanins'].values():
            if node in fanins:
                fanins.remove(node)
        for fanouts in graph_info['fanouts'].values():
            if node in fanouts:
                fanouts.remove(node)
    
    name_node_mapping = {}
    for node, maxOPin in node_mapping.items():
        name_node_mapping[node] = []
        for i in range(maxOPin + 1):
            name_node_mapping[node].append(getNewNodeNameOut(node, i))

    if verbose:
        print("\n\n****MULTI OUTPUT PINS NODES")
        printNodesInfo(graph_info)
        printEdgesInfo(graph_info)

    return graph_info, name_node_mapping


# function to split the nodes with multiple delays into multiple nodes
def splitMultiDelaysNodes(graph_info, internal_power_model=None, probs_nodes_val=None, verbose=False):
    """
    Parse the dot elaborated from splitMultiOutputPinsNodes function and split the nodes with multiple delays into multiple nodes
    
    
    Returns:
    graph_info = {
        'nodes': {
            node_name: {
                'in_caps': {pin_in: cap_value, ...},
                'delays': {delay_value},
                'sensitivity': {pin_in: sens_value, ...},
                'comment': str or None,
            },
            ...
        },
        'edges': {
            (u_name, v_name, pin_in): {'weight': w, 'input_pin': pin_in},
            ...
        },
        'fanins': { node_name: set_of_fanin_nodes, ... },
        'fanouts': { node_name: set_of_fanout_nodes, ... }
    }

    """

    comb_arc_cpd = _get_comb_arc_cpd(internal_power_model)

    node_mapping = {} # dictionary to keep track how the previous nodes are mapped to the new nodes considering previous ipins
    ipins_mapping = {} # dictionary to keep track how the previous ipins are mapped to the one of the new nodes

    newNodes = {}
    nodes2update = [] # nodes that have a single combinational delay value for which the data structure should be updated

    # split the nodes with multiple delays into multiple nodes
    for node, node_info in graph_info['nodes'].items():
        delays = node_info['delays']
        sensitivity = node_info['sensitivity']
        in_caps = node_info['in_caps']
        different_delays = []
        # Check the number of different delays and ensure the order of the delays is consisten with the order of the input pins
        for (ipin, opin), value in sorted(delays.items(), key=lambda x: x[0][0]):
            assert(opin == 0), f"Node {node} has output pin different from 0"
            if value not in different_delays:
                different_delays.append(value)
        if len(different_delays) <= 1:
            nodes2update.append(node)
            continue
        #different_delays.sort() ## important: the order follows the order of the delays
        node_mapping[node] = {}
        for i in range(len(different_delays)):
            new_node_name = getNewNodeNameIn(node, i)
            list_ipins = [ipin for (ipin, opin), value in delays.items() if value == different_delays[i]]
            iter_pin = 0
            new_sensitivity = {}
            ipins_mapping[new_node_name] = {}
            for (ipin, opin), value in sensitivity.items():
                if ipin in list_ipins:
                    new_sensitivity[iter_pin] = value
                    ipins_mapping[new_node_name][ipin] = iter_pin
                    iter_pin += 1
            newNodes[new_node_name] = {
                'in_caps': {ind_ipin: in_caps[list_ipins[ind_ipin]] for ind_ipin in range(len(list_ipins)) },
                'delays': different_delays[i],
                'sensitivity': new_sensitivity,
                'comment': node_info['comment']
            }
            assert (len(newNodes[new_node_name]["in_caps"]) == len(newNodes[new_node_name]["sensitivity"])), f"Node {new_node_name} has different number of input capacitances and sensitivities"
            update_dic = {ipin: new_node_name for ipin in list_ipins}
            node_mapping[node].update(update_dic)
            graph_info['fanins'][new_node_name] = set()
            graph_info['fanouts'][new_node_name] = set()        

            if comb_arc_cpd is not None:
                # update only the combinational arc coefficients following the new input-pin mapping
                comb_arc_cpd[new_node_name] = {}
                iter_pin = 0
                for ipin, cap_value in comb_arc_cpd[node].items():
                    if int(ipin) in list_ipins:
                        comb_arc_cpd[new_node_name][str(iter_pin)] = cap_value
                        iter_pin += 1

            if probs_nodes_val is not None:
                # update the probabilities of switching for the new nodes
                probs_nodes_val[new_node_name] = probs_nodes_val[node]

        if comb_arc_cpd is not None:
            # remove the old node from the combinational arc coefficient dictionary
            del comb_arc_cpd[node]

        if probs_nodes_val is not None:
            # remove the old node from the probabilities dictionary
            allNode = getNewNodeNameIn(node, "ALL")
            probs_nodes_val[allNode] = probs_nodes_val[node]
            del probs_nodes_val[node]

    # update the edges removing old nodes, adding new nodes and connect them to a unique new node (ALL)
    convergingNodes = {}
    newEdgesStruct = {}
    for edge, edge_info in graph_info['edges'].items():
        src, dst, ipin = edge
        ipin = edge_info['input_pin']
        opin = edge_info['output_pin']
        weight = edge_info['weight']
        new_src = src
        new_dst = dst
        if src in node_mapping:
            ipin2node = node_mapping[src]
            converging_node = getNewNodeNameIn(src, "ALL")
            # use the input capacitance of the dst for the pins of the converging node
            dst_icap = graph_info['nodes'][dst]['in_caps'][ipin]
            # Actually, the internal nodes should not drive any capacitance
            dst_icap = 0
            # nullify the input capacitance of the dst
            # graph_info['nodes'][dst]['in_caps'][ipin] = 0
            # create the new node with no delay and high sensitivity
            newNodes[converging_node] = {
                'in_caps': {i: dst_icap for i in range(len(ipin2node))},
                'delays': 0,
                'sensitivity': {i: 1 for i in range(len(ipin2node))},
                'comment': ""
            }
            if converging_node not in graph_info['fanouts']:
                graph_info['fanouts'][converging_node] = set()
                graph_info['fanins'][converging_node] = set()
            convergingNodes[src] = converging_node
            # connect all the new nodes to the converging node
            iter = 0
            for ipinOldNode, new_node in ipin2node.items():
                new_edge = (new_node, converging_node, iter)
                # the edges between the new nodes and the converging node have weight 0
                newEdgesStruct[new_edge] = {'weight': 0, 'input_pin': iter}
                iter += 1
                graph_info['fanouts'][new_node].add(converging_node)
                graph_info['fanins'][converging_node].add(new_node)    
            new_src = converging_node
        if dst in node_mapping:
            new_dst = node_mapping[dst][ipin]
        new_ipin = ipin
        if new_dst in ipins_mapping:
            new_ipin = ipins_mapping[new_dst][ipin]
        new_edge = (new_src, new_dst, new_ipin)
        # the edge connecting the converging node/existing and the other existing node should keep the same weight
        newEdgesStruct[new_edge] = {'weight': weight, 'input_pin': new_ipin}
        if new_dst not in graph_info['fanouts'][new_src]:
            graph_info['fanouts'][new_src].add(new_dst)
        if new_src not in graph_info['fanins'][new_dst]:
            graph_info['fanins'][new_dst].add(new_src)

    # Add in the converginingNodes also the nodes that do not have an edge but need to be converged
    for node, ipin2node in node_mapping.items():
        if node not in convergingNodes:
            converging_node = getNewNodeNameIn(node, "ALL")
            # assign dst_icap = 0 since there is no outgoing edge from the node
            dst_icap = 0
            # create the new node with no delay and high sensitivity
            newNodes[converging_node] = {
                'in_caps': {i: dst_icap for i in range(len(ipin2node))},
                'delays': 0,
                'sensitivity': {i: 1 for i in range(len(ipin2node))},
                'comment': ""
            }
            if converging_node not in graph_info['fanouts']:
                graph_info['fanouts'][converging_node] = set()
                graph_info['fanins'][converging_node] = set()
            convergingNodes[node] = converging_node
            # connect all the new nodes to the converging node
            iter = 0
            for ipinOldNode, new_node in ipin2node.items():
                new_edge = (new_node, converging_node, iter)
                # the edges between the new nodes and the converging node have weight 0
                newEdgesStruct[new_edge] = {'weight': 0, 'input_pin': iter}
                iter += 1
                graph_info['fanouts'][new_node].add(converging_node)
                graph_info['fanins'][converging_node].add(new_node)


    # update the data structure also for nodes that have a single combinational delay value
    for node in nodes2update:
        delays = graph_info['nodes'][node]['delays']
        sensitivity = graph_info['nodes'][node]['sensitivity']
        in_caps = graph_info['nodes'][node]['in_caps']
        delay_value = list(delays.values())[0] if len(delays) > 0 else 0
        newNodes[node] = {
            'in_caps': in_caps,
            'delays': delay_value,
            'sensitivity': {ipin: sense for (ipin, opin), sense in sensitivity.items()},
            'comment': graph_info['nodes'][node]['comment']
        }
        isPo = len(graph_info['fanouts'][node]) == 0 # check if the node is a PO
        assert (len(newNodes[node]["in_caps"]) == len(newNodes[node]["sensitivity"]) or isPo), f"Node `{node}` has different number of input capacitances and sensitivities"

    # update all saved data in old one
    graph_info['nodes'] = newNodes

    # update edges structure with new one
    graph_info['edges'] = newEdgesStruct
    # remove old nodes from the graph_info
    for node in node_mapping.keys():
        del graph_info['fanins'][node]
        del graph_info['fanouts'][node]
        for fanins in graph_info['fanins'].values():
            if node in fanins:
                fanins.remove(node)
        for fanouts in graph_info['fanouts'].values():
            if node in fanouts:
                fanouts.remove(node)

    # update structure of node mapping to return it to main function
    new_node_mapping = {}
    for node, dic in node_mapping.items():
        new_node_mapping[node] = []
        for ipin, new_node in dic.items():
            new_node_mapping[node].append(new_node)
        new_node_mapping[node].append(convergingNodes[node])
    
    if verbose:
        print("\n\n****MULTI DELAYS NODES")
        printNodesInfo(graph_info)
        printEdgesInfo(graph_info)

    return graph_info, new_node_mapping


def parse_dot(dot_filename, verbose=False):
    """
    Parse the DOT file to retrieve:
      - Nodes (with combinational delays, input pin capacitances, sensitivity, etc.)
      - Edges (with weights = number of registers on each edge)
      - fanins/fanouts for each node

    Returns:
      graph_info = {
          'nodes': {
              node_name: {
                  'in_caps': {pin_in: cap_value, ...},
                  'delays': {(pin_in, pin_out): delay_value, ...},
                  'sensitivity': {(pin_in, pin_out): sens_value, ...},
                  'comment': str or None,
              },
              ...
          },
          'edges': {
              (u_name, v_name, pin_in): {'weight': w, 'input_pin': pin_in, 'output_pin': pin_out},
              ...
          },
          'fanins': { node_name: set_of_fanin_nodes, ... },
          'fanouts': { node_name: set_of_fanout_nodes, ... }
      }
    """
    dot_graphs = pydot.graph_from_dot_file(dot_filename)
    dot_graph = dot_graphs[0]

    graph_info = {
        'nodes': {},
        'edges': {},
        'fanins': {},
        'fanouts': {}
    }

    # -- Parse nodes --
    for node in dot_graph.get_nodes():
        node_name = node.get_name().strip('"')
        if node_name in ('node', 'graph', ''):
            # Some .dot files have special placeholders, skip them
            continue
        
        comment_str = node.get("comment")

        assert comment_str, f"Node {node_name} has no comment string specifying node information"
        _nodes_info = json.loads(comment_str)
        nodes_info = json.loads(_nodes_info)

        assert( isinstance(nodes_info, dict) ), f"Node {node_name} has non-dictionary comment string"
        assert("INPUT_CAPs" in nodes_info), f"Node {node_name} has no input capacitances information"
        assert("DELAYs" in nodes_info), f"Node {node_name} has no combinational delays information"
        assert("SENSITIVITY" in nodes_info), f"Node {node_name} has no sensitivity information"

        tmp_in_caps = nodes_info["INPUT_CAPs"]
        tmp_delays = nodes_info["DELAYs"]
        tmp_sensitivity = nodes_info["SENSITIVITY"]


        in_caps = {}
        delays = {}
        sensitivity = {}

        for pin, cap in tmp_in_caps.items():
            assert( isPositiveInt(pin) ), f"Node {node_name} has non-integer or non-positive integer input pin {pin}"
            assert( isinstance(cap, float) ), f"Node {node_name} has non-float or non-positive float capacitance {cap}"
            assert( pin not in in_caps ), f"Node {node_name} has duplicate input pin {pin}"
            ipin = int(pin)
            in_caps[ipin] = cap
        
        for ipin, info in tmp_delays.items():
            assert( isPositiveInt(ipin) ), f"Node {node_name} has non-integer or non-positive integer input pin {ipin}"
            for opin, delay in info.items():
                assert( isPositiveInt(opin) ), f"Node {node_name} has non-integer or non-positive integer output pin {opin}"
                assert( isinstance(delay, float) ), f"Node {node_name} has non-float or non-positive float delay {delay}"
                assert( (ipin, opin) not in delays ), f"Node {node_name} has duplicate input/output pin pair {(ipin, opin)}"
                iipin = int(ipin)
                iopin = int(opin)
                delays[(iipin, iopin)] = delay

        for ipin, info in tmp_sensitivity.items():
            assert( isPositiveInt(ipin) ), f"Node {node_name} has non-integer or non-positive integer input pin {ipin}"
            for opin, sens in info.items():
                assert( isPositiveInt(opin) ), f"Node {node_name} has non-integer or non-positive integer output pin {opin}"
                assert( isinstance(sens, float) ), f"Node {node_name} has non-float or non-positive float sensitivity {sens}"
                assert( (ipin, opin) not in sensitivity ), f"Node {node_name} has duplicate input/output pin pair {(ipin, opin)}"
                iipin = int(ipin)
                iopin = int(opin)
                sensitivity[(iipin, iopin)] = sens

        graph_info['nodes'][node_name] = {
            'in_caps': in_caps,
            'delays': delays,
            'sensitivity': sensitivity,
            'comment': comment_str
        }

        assert( len(sensitivity) == len(delays) ), f"Node {node_name} has different number of delays and sensitivities"
        maxOPin = getMaxOutputPins(delays)
        assert( len(in_caps) * (maxOPin + 1) == len(delays) or maxOPin==-1 ), f"Node {node_name} has different number of input capacitances and delays"


        # Initialize fanin/fanout list and set
        graph_info['fanins'][node_name] = set()
        graph_info['fanouts'][node_name] = set()

    # -- Parse edges --
    for edge in dot_graph.get_edges():
        src = edge.get_source().strip('"')
        dst = edge.get_destination().strip('"')

        weight_str = edge.get("comment")
        weight_str = weight_str.replace("\"", "")

        assert weight_str, f"Edge {src} -> {dst} has no comment string specifying weight"
        assert len(weight_str.split("-")) == 3, f"Edge {src} -> {dst} has incorrect comment string format. Expected format: 'ipin-opin-weight'"
        ipin, opin, weight = weight_str.split("-")
        assert isPositiveInt(ipin), f"Edge {src} -> {dst} has non-integer or non-positive integer input pin {ipin}"
        assert isPositiveInt(opin), f"Edge {src} -> {dst} has non-integer or non-positive integer output pin {opin}"
        assert isPositiveInt(weight), f"Edge {src} -> {dst} has non-integer or non-positive integer weight {weight}"
        ipin = int(ipin)
        opin = int(opin)
        weight = int(weight) 

        graph_info['edges'][(src, dst, ipin)] = {'weight': weight, 'input_pin': ipin, 'output_pin': opin}

        # Build fanin/fanout relationships
        graph_info['fanouts'][src].add(dst)
        graph_info['fanins'][dst].add(src)

        # assert that input and output pin respect the nodes information
        assert ipin in graph_info['nodes'][dst]['in_caps'], f"Edge {src} -> {dst} has input pin {ipin} not in the input capacitances of node {dst}"
        maxOPin = getMaxOutputPins(graph_info['nodes'][src]['delays'])
        assert opin <= maxOPin or maxOPin==-1, f"Edge {src} -> {dst} has output pin {opin} greater than the maximum output pin {maxOPin} of node {src}"

    checkPIPOCorrectFormat(graph_info)

    if verbose:
        print("\n\n****INITIAL NODES AND EDGES")
        printNodesInfo(graph_info)
        printEdgesInfo(graph_info)

    return graph_info
