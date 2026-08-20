import re
import json
import argparse
import csv

# function to compute the sensitivity of a node
def compute_sensitivity(nodes, external_edges, node_name, oPin, iPin):
    # Get the toggle count for the output pin
    assert "toggle_count" in nodes[node_name], f"Node {node_name} does not have toggle_count"
    assert oPin in nodes[node_name]["toggle_count"], f"Output pin {oPin} not found in node {node_name} toggle_count values"
    toggle_count_output = float(nodes[node_name]["toggle_count"][oPin])
    # Find the corresponding fanin edge for the input pin 
    fanin_edge = None
    for external_edge in external_edges:
        if external_edge["dst_node"] == node_name and external_edge["dst_pin"][0] == iPin:
            assert fanin_edge is None, f"Multiple fanin edges found for input pin {iPin} in node {node_name}"
            fanin_edge = external_edge
    assert fanin_edge is not None, f"Fanin edge not found for input pin {iPin} in node {node_name}"
    fanin = fanin_edge["src_node"]
    fanin_oPin = fanin_edge["src_pin"][0]
    # Get the toggle count for the fanin output pin
    assert "toggle_count" in nodes[fanin], f"Node {fanin} does not have toggle_count"
    assert fanin_oPin in nodes[fanin]["toggle_count"], f"Output pin {fanin_oPin} not found in node {fanin} toggle_count values"
    toggle_count_fanin = float(nodes[fanin]["toggle_count"][fanin_oPin])
    # Compute the sensitivity as the ratio of the toggle counts
    sensitivity = toggle_count_output / toggle_count_fanin if toggle_count_fanin != 0 else 0.0
    sensitivity = sensitivity if sensitivity <= 1.0 else 1.0
    return sensitivity

def parse_dot_file(input_file, output_file, csv_file):

    # Read CSV file for sensitivity information
    sensitivity_csv = None
    if csv_file is not None:
        print(f"Using sensitivity information from {csv_file}")
        with open(csv_file, 'r') as csvfile:
            reader = csv.reader(csvfile)
            sensitivity_csv = {}
            for rows in reader:
                # Skip header
                if "OutputPin" in rows:
                    continue
                node_name = rows[0]
                input_pin = rows[2]
                assert re.match(r'^i_\d+$', input_pin), f"Invalid input pin {input_pin} for node {node_name}"
                input_pin_idx = str(int(input_pin.split('_')[1]))
                output_pin = rows[1]
                assert re.match(r'^o_\d+$', output_pin), f"Invalid output pin {output_pin} for node {node_name}"
                output_pin_idx = str(int(output_pin.split('_')[1]))
                sensitivity_value = float(rows[-1])
                if node_name not in sensitivity_csv:
                    sensitivity_csv[node_name] = {}
                if input_pin_idx not in sensitivity_csv[node_name]:
                    sensitivity_csv[node_name][input_pin_idx] = {}
                sensitivity_csv[node_name][input_pin_idx][input_pin_idx] = sensitivity_value

    # Read input DOT file
    with open(input_file, 'r') as f:
        lines = f.readlines()

    nodes = {}
    internal_edges = []
    external_edges = []
    
    node_pattern_cap = re.compile(r'(\w+)_([oi])_(\d+) \[capacitance="([\d\.]+)"\] ;')
    node_pattern_toggle = re.compile(r'(\w+)_([oi])_(\d+) \[toggle_count="\s*(\d+)"\s*,\s*probability="([\d.]+)", capacitance="([\d\.]+)"\] ;')
    edge_internal_pattern = re.compile(r'(\w+)_([oi])_(\d+) -> (\w+)_([oi])_(\d+) \[delay="([\d\.]+)"\] ;')
    edge_external_pattern = re.compile(r'(\w+)_([oi])_(\d+) -> (\w+)_([oi])_(\d+) \[weight="(\d+)"\] ;')

    # Parse nodes and edges
    for line in lines:
        # Match node definitions with only capacitance info
        node_match_cap = node_pattern_cap.match(line.strip())
        if node_match_cap:
            node_name = node_match_cap.group(1)
            pin_type = node_match_cap.group(2)
            pin_index = int(node_match_cap.group(3))
            capacitance = float(node_match_cap.group(4))

            if node_name not in nodes:
                nodes[node_name] = {"inputs": [], "outputs": [], "capacitances": {}, "toggle_count": {}, "probability": {}}

            if pin_type == 'i':  # Only store capacitance for input pins
                nodes[node_name]["inputs"].append(pin_index)
                nodes[node_name]["capacitances"][pin_index] = capacitance
            else:
                nodes[node_name]["outputs"].append(pin_index)

        # Match node definitions with toggle count, probability and capacitance info
        node_match_toggle = node_pattern_toggle.match(line.strip())
        if node_match_toggle:
            node_name = node_match_toggle.group(1)
            pin_type = node_match_toggle.group(2)
            pin_index = int(node_match_toggle.group(3))
            toggle_count = int(node_match_toggle.group(4))
            probability = float(node_match_toggle.group(5))
            capacitance = float(node_match_toggle.group(6))

            if node_name not in nodes:
                nodes[node_name] = {"inputs": [], "outputs": [], "capacitances": {}, "toggle_count": {}, "probability": {}}
            nodes[node_name].setdefault("toggle_count", {})
            nodes[node_name].setdefault("probability", {})

            if pin_type == 'i':
                nodes[node_name]["inputs"].append(pin_index)
                nodes[node_name]["capacitances"][pin_index] = capacitance
            else:
                nodes[node_name]["outputs"].append(pin_index)
                nodes[node_name]["toggle_count"][pin_index] = toggle_count
                nodes[node_name]["probability"][pin_index] = probability

        # Match internal edges with delay
        edge_internal_match = edge_internal_pattern.match(line.strip())
        if edge_internal_match:
            src_node = edge_internal_match.group(1)
            src_pin_type = edge_internal_match.group(2)
            src_pin_index = int(edge_internal_match.group(3))
            dst_node = edge_internal_match.group(4)
            dst_pin_type = edge_internal_match.group(5)
            dst_pin_index = int(edge_internal_match.group(6))
            delay = float(edge_internal_match.group(7))
            
            assert src_pin_type == 'i' and dst_pin_type == 'o', "Internal edges must connect input to output pins"
            assert src_node == dst_node, "Internal edges must connect same nodes"
            assert src_pin_index in nodes[src_node]["inputs"], f"Input pin {src_pin_index} not found in node {src_node}"
            assert dst_pin_index in nodes[dst_node]["outputs"], f"Output pin {dst_pin_index} not found in node {dst_node}"
            assert src_node in nodes and dst_node in nodes, "Both source and destination nodes must exist"

            internal_edges.append({
                "src_node": src_node,
                "src_pin": (src_pin_index, 'i'),  # output pin from source node
                "dst_node": dst_node,
                "dst_pin": (dst_pin_index, 'o'),  # input pin from destination node
                "delay": delay
            })

        # Match external edges with weight
        edge_external_match = edge_external_pattern.match(line.strip())
        if edge_external_match:
            src_node = edge_external_match.group(1)
            src_pin_type = edge_external_match.group(2)
            src_pin_index = int(edge_external_match.group(3))
            dst_node = edge_external_match.group(4)
            dst_pin_type = edge_external_match.group(5)
            dst_pin_index = int(edge_external_match.group(6))
            weight = int(edge_external_match.group(7))
            
            assert src_pin_type == 'o' and dst_pin_type == 'i', "External edges must connect output to input pins"
            assert src_node != dst_node, "External edges must connect different nodes"
            assert src_pin_index in nodes[src_node]["outputs"], f"Output pin {src_pin_index} not found in node {src_node}"
            assert dst_pin_index in nodes[dst_node]["inputs"], f"Input pin {dst_pin_index} not found in node {dst_node}"
            assert src_node in nodes and dst_node in nodes, "Both source and destination nodes must exist"

            external_edges.append({
                "src_node": src_node,
                "src_pin": (src_pin_index, 'o'),  # output pin from source node
                "dst_node": dst_node,
                "dst_pin": (dst_pin_index, 'i'),  # input pin from destination node
                "weight": weight
            })

    # update the output pins indeces to start from 0
    min_output_index = {node_name : min(nodes[node_name]["outputs"]) for node_name in nodes.keys()}
    for node_name in nodes.keys():
        if node_name in min_output_index:
            min_index = min_output_index[node_name]
            # Assert that all output pins are greater than or equal to the minimum index
            for pin_index in nodes[node_name]["outputs"]:
                assert pin_index >= min_index, f"Output pin {pin_index} is less than minimum index {min_index}"
            # Update toggle_count for output pins 
            if "toggle_count" in nodes[node_name]:
                nodes[node_name]["toggle_count"] = {pin - min_index: nodes[node_name]["toggle_count"][pin] for pin in nodes[node_name]["outputs"]}
            # Update probability for output pins
            if "probability" in nodes[node_name]:
                nodes[node_name]["probability"] = {pin - min_index: nodes[node_name]["probability"][pin] for pin in nodes[node_name]["outputs"]}
            # Update the output pins to start from 0
            nodes[node_name]["outputs"] = [pin - min_index for pin in nodes[node_name]["outputs"]]
            # Update internal edges
            for edge in internal_edges:
                if edge['dst_node'] == node_name:
                    edge['dst_pin'] = (edge['dst_pin'][0] - min_index, 'o')
            # Update external edges
            for edge in external_edges:
                if edge['src_node'] == node_name:
                    edge['src_pin'] = (edge['src_pin'][0] - min_index, 'o')

    # Identify potentialis PIs (nodes with no fanins) and POs (nodes with no fanouts)
    list_of_candidate_PIs = []
    list_of_candidate_POs = []
    # Identify PIs (nodes with no fanins) and POs (nodes with no fanouts)
    list_of_PIs = []
    list_of_POs = []
    for node_name, node in nodes.items():
        foundFanin = False
        foundFanout = False
        for edge in external_edges:
            if edge["src_node"] == node_name:
                foundFanout = True
            elif edge["dst_node"] == node_name:
                foundFanin = True
        assert not( not(foundFanin) and not(foundFanout)), f"Node {node_name} has both no fanins and no fanouts"
        if not foundFanin:
            list_of_candidate_PIs.append(node_name)
        if not foundFanout:
            list_of_candidate_POs.append(node_name)
    # If candidate PI does not respect PIs rules, we create a PI before it
    pi_id = 0
    for node_name in list_of_candidate_PIs:
        found_internal_edge = False
        for edge in internal_edges:
            if edge["src_node"] == node_name:
                found_internal_edge = True
                # PIs are assumed to have no delay and one input and one output pin
                if edge["delay"] != 0 or len(nodes[node_name]["inputs"]) > 1 or len(nodes[node_name]["outputs"]) > 1:
                    # add external edge between new pi and node
                    new_pis = []
                    # iterate over the edges to add connection with new pis
                    for dst_pin_index in nodes[node_name]["inputs"]:
                        new_pi = "PI_"+str(pi_id)
                        external_edges.append({
                            "src_node": new_pi,
                            "src_pin": (0, 'o'),  # output pin from source node
                            "dst_node": node_name,
                            "dst_pin": (dst_pin_index, 'i'),  # input pin from destination node
                            "weight": 0
                        })
                        new_pis.append(new_pi)
                        pi_id = pi_id + 1
                    # add internal edge for each pi
                    for new_pi in new_pis:
                        internal_edges.append({
                            "src_node": new_pi,
                            "src_pin": (0, 'i'),  # output pin from source node
                            "dst_node": new_pi,
                            "dst_pin": (0, 'o'),  # input pin from destination node
                            "delay": 0
                        })
                        list_of_PIs.append(new_pi)
                        nodes[new_pi] = {"inputs": [], "outputs": [], "capacitances": {}, "toggle_count": {}}
                        nodes[new_pi]["inputs"].append(0)
                        nodes[new_pi]["capacitances"][0] = 0
                        nodes[new_pi]["outputs"].append(0)
                        nodes[new_pi]["toggle_count"][0] = 0
                else:
                    list_of_PIs.append(node_name)
        if not found_internal_edge:
            list_of_PIs.append(node_name)
    # Same applies for POs
    po_id = 0
    for node_name in list_of_candidate_POs:
        found_internal_edge = False
        for edge in internal_edges:
            if edge["src_node"] == node_name:
                found_internal_edge = True
                # POs are assumed to have no delay and one input and one output pin
                if edge["delay"] != 0 or len(nodes[node_name]["inputs"]) > 1 or len(nodes[node_name]["outputs"]) > 1:
                    # add external edge between new po and node
                    new_pos = []
                    # iterate over the edges to add connection with new pos
                    for src_pin_index in nodes[node_name]["outputs"]:
                        new_po = "PO_"+str(po_id)
                        external_edges.append({
                            "src_node": node_name,
                            "src_pin": (src_pin_index, 'o'),  # output pin from source node
                            "dst_node": new_po,
                            "dst_pin": (0, 'i'),  # input pin from destination node
                            "weight": 0
                        })
                        new_pos.append(new_po)
                        po_id = po_id + 1
                    # add internal edge for each po
                    for new_po in new_pos:
                        internal_edges.append({
                            "src_node": new_po,
                            "src_pin": (0, 'i'),  # output pin from source node
                            "dst_node": new_po,
                            "dst_pin": (0, 'o'),  # input pin from destination node
                            "delay": 0
                        })
                        list_of_POs.append(new_po)
                        nodes[new_po] = {"inputs": [], "outputs": [], "capacitances": {}, "toggle_count": {}}
                        nodes[new_po]["inputs"].append(0)
                        nodes[new_po]["capacitances"][0] = 0
                        nodes[new_po]["outputs"].append(0)
                        nodes[new_po]["toggle_count"][0] = 0
                else:
                    list_of_POs.append(node_name)
        if not found_internal_edge:
            list_of_POs.append(node_name)
    # Check that internal delays of PIs and POs are equal to 0
    for node_name in list_of_PIs:
        for edge in internal_edges:
            if edge["src_node"] == node_name:
                assert edge["delay"] == 0, f"Internal delay of PI {node_name} is not equal to 0"
                node = nodes[node_name]
                assert len(node["outputs"]) == 1, f"PI node {node_name} has more than one output pin"
                assert len(node["inputs"]) == 1, f"PI node {node_name} has more than one input pin"
    for node_name in list_of_POs:
        for edge in internal_edges:
            if edge["src_node"] == node_name:
                assert edge["delay"] == 0, f"Internal delay of PO {node_name} is not equal to 0"
                node = nodes[node_name]
                assert len(node["outputs"]) == 1, f"PO node {node_name} has more than one output pin"
                assert len(node["inputs"]) == 1, f"PO node {node_name} has more than one input pin"


    # Write output DOT file
    with open(output_file, 'w') as f:
        f.write("diGraph G {\nsize = \"8,8\";\n")
        for node_name, data in nodes.items():
            # Prepare the comment as a JSON string
            input_caps = {str(pin): float(data["capacitances"][pin]) for pin in data["inputs"]}
            delays = {str(pin): {} for pin in data["inputs"]}
            sensitivity = {str(pin): {} for pin in data["inputs"]}

            # List containing the set of all expected edges
            expected_internal_edges = []

            # Check if the node is a PI or PO
            if node_name not in list_of_PIs and node_name not in list_of_POs:
                # Fill in the list of expected internal edges
                for in_pin in data["inputs"]:
                    for out_pin in data["outputs"]:
                        expected_internal_edges.append((in_pin, out_pin))
                # Iterate over internal edges to populate delays and sensitivity for each input pin- output pin pair
                for edge in internal_edges:
                    if edge["src_node"] == node_name:
                        assert edge["src_pin"][1] == 'i', "Source pin must be an output pin"
                        # Edge from this node's output
                        src_pin_index = edge["src_pin"][0]
                        dst_node = edge["dst_node"]
                        dst_pin_index = edge["dst_pin"][0]

                        assert "delay" in edge, f"Internal edges must have delay ({edge})"
                        assert src_pin_index in data["inputs"], f"Output pin {src_pin_index} not found in node {node_name}"
                        assert dst_pin_index in data["outputs"], f"Output pin {dst_pin_index} not found in node {dst_node}"
                        assert (src_pin_index, dst_pin_index) in expected_internal_edges, f"Unexpected multiple internal edge ({src_pin_index}, {dst_pin_index}) for node {node_name}"
                        # Remove the edge from the expected list
                        expected_internal_edges.remove((src_pin_index, dst_pin_index))

                        # Populate delay and sensitivity
                        delays[str(src_pin_index)][str(dst_pin_index)] = edge["delay"]
                        # Compute sensitivity
                        assert "toggle_count" in data, f"Node {node_name} must have toggle_count"
                        # If there is a CSV file, use the sensitivity value from there
                        if sensitivity_csv is not None:
                            assert node_name in sensitivity_csv, f"Node {node_name} not found in CSV file"
                            assert str(src_pin_index) in sensitivity_csv[node_name], f"Input pin {src_pin_index} not found in CSV file for node {node_name}"
                            assert str(dst_pin_index) in sensitivity_csv[node_name][str(src_pin_index)], f"Output pin {dst_pin_index} not found in CSV file for node {node_name}"
                            sens_value = sensitivity_csv[node_name][str(src_pin_index)][str(dst_pin_index)]
                        else:
                            # If there is no CSV file, compute the sensitivity from the toggle counts
                            sens_value = compute_sensitivity(nodes, external_edges, node_name, dst_pin_index, src_pin_index)
                        sensitivity[str(src_pin_index)][str(dst_pin_index)] = sens_value  # Placeholder for sensitivity

            comment_data = {
                "INPUT_CAPs": input_caps,
                "DELAYs": delays,
                "SENSITIVITY": sensitivity
            }

            # Check if the node is a PI or PO and set the data accordingly
            if node_name in list_of_PIs:
                input_caps = {}
                delays = {}
                sensitivity = {}
            if node_name in list_of_POs:
                input_caps = {"0": 0.0}
                delays = {}
                sensitivity = {}

            # Check that the number of expected internal edges is 0
            if len(expected_internal_edges) != 0:
                # If this is not the case, add the internal edge with value 0
                for edge in expected_internal_edges:
                    src_pin, dst_pin = edge
                    assert src_pin in data["inputs"], f"Input pin {src_pin} not found in node {node_name}"
                    assert dst_pin in data["outputs"], f"Output pin {dst_pin} not found in node {node_name}"
                    delays[str(src_pin)][str(dst_pin)] = 0.0
                    sensitivity[str(src_pin)][str(dst_pin)] = 1.0

            #comment_json = json.dumps(comment_data, separators=(',', ':'))
            comment_json = "{\\\"INPUT_CAPs\\\":{ "
            for pin, caps in input_caps.items():
                comment_json += f"\\\"{pin}\\\":{caps},"
            comment_json = comment_json[:-1] + "},  \\\"DELAYs\\\":{ "
            for in_pin, delay in delays.items():
                if len(delay) == 0:
                    continue
                # Construct delay for each input pin
                comment_json += f"\\\"{in_pin}\\\":{{ "
                for out_pin, delay_value in delay.items():
                    # Construct delay for each output pin
                    comment_json += f"\\\"{out_pin}\\\":{delay_value},"
                comment_json = comment_json[:-1] + "},"
            comment_json = comment_json[:-1] + "},  \\\"SENSITIVITY\\\":{ "
            for in_pin, sens in sensitivity.items():
                if len(sens) == 0:
                    continue
                # Construct sensitivity for each input pin
                comment_json += f"\\\"{in_pin}\\\":{{ "
                for out_pin, sens_value in sens.items():
                    # Construct sensitivity for each output pin
                    comment_json += f"\\\"{out_pin}\\\":{sens_value},"
                comment_json = comment_json[:-1] + "},"
            comment_json = comment_json[:-1] + "}}"


            # Write node definition with comment
            f.write(f'{node_name} [comment="{comment_json}"];\n')

        for edge in external_edges:
            src_node = edge["src_node"]
            dst_node = edge["dst_node"]
            src_pin_index = edge["src_pin"][0]
            dst_pin_index = edge["dst_pin"][0]
            
            assert "weight" in edge, "External edges must have weight"
            assert src_node != dst_node, "External edges must connect different nodes"
            # Construct comment for edges (either delay or weight)
            f.write(f'{src_node} -> {dst_node} [comment="{dst_pin_index}-{src_pin_index}-{edge["weight"]}"];\n')
        f.write("\n}\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Script to translate dot with a different format from the one of GLOW to the GLOW standard")
    parser.add_argument('--input_dot', '-i', type=str, default="input.dot",
                        help="Input DOT file representing the sequential circuit in a different format")
    parser.add_argument('--output_dot', '-o', type=str, default="output.dot",
                        help="Output DOT file representing the sequential circuit with GLOW desired format")
    parser.add_argument('--csv_file', '-c', type=str, default=None, 
                        help="Input CSV file with sensitivity information")
    args = parser.parse_args()
    input_file = args.input_dot
    output_file = args.output_dot
    csv_file = args.csv_file
    parse_dot_file(input_file, output_file, csv_file)

