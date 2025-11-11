#!/usr/bin/env python3

import re
import sys
import argparse
import os
from typing import List, Optional
from dataclasses import dataclass

@dataclass
class Parameter:
    name: str
    sv_type: str  # SystemVerilog type (parameter or parameter integer)
    default_value: str
    sus_type: str  # Inferred SUS type (int or string)

@dataclass
class Port:
    name: str
    direction: str  # input, output, inout
    width: str  # bit width expression or "1" for single bit
    sus_type: str  # bool, bool[WIDTH], int, etc.

@dataclass
class Module:
    name: str
    parameters: List[Parameter]
    ports: List[Port]

def parse_systemverilog_module(content: str, module_name: str) -> Optional[Module]:
    """Parse a SystemVerilog module and extract its interface."""
    
    # Find the module definition
    module_pattern = rf'module\s+{re.escape(module_name)}\s*#?\s*\('
    match = re.search(module_pattern, content, re.MULTILINE | re.IGNORECASE)
    if not match:
        return None
    
    # Extract the full module definition (parameters + ports)
    start = match.start()
    
    # Find the matching closing parenthesis and semicolon
    paren_count = 0
    in_module = False
    end = start
    
    for i, char in enumerate(content[start:], start):
        if char == '(':
            paren_count += 1
            in_module = True
        elif char == ')':
            paren_count -= 1
            if in_module and paren_count == 0:
                # Look for the semicolon that ends the port list
                semicolon_match = re.search(r'\s*;\s*', content[i:])
                if semicolon_match:
                    end = i + semicolon_match.end()
                    break
    
    if end <= start:
        return None
    
    module_text = content[start:end]
    
    # Parse parameters
    parameters = parse_parameters(module_text)
    
    # Parse ports
    ports = parse_ports(module_text)
    
    return Module(name=module_name, parameters=parameters, ports=ports)

def parse_parameters(module_text: str) -> List[Parameter]:
    """Parse module parameters from the module text."""
    parameters = []
    
    # Find parameter section (between # and first closing paren before port list)
    param_match = re.search(r'#\s*\(\s*(.*?)\)\s*\(', module_text, re.DOTALL)
    if not param_match:
        return parameters
    
    param_section = param_match.group(1)
    
    # Find all parameter declarations in order, including those that span multiple lines
    # This regex finds parameter declarations while preserving order
    param_pattern = r'parameter\s+(?:(integer)\s+)?(\w+)\s*=\s*([^,]+?)(?=\s*,\s*parameter|\s*,\s*/|\s*$|\s*\))'
    matches = re.finditer(param_pattern, param_section, re.MULTILINE | re.DOTALL)
    
    for match in matches:
        is_integer = match.group(1) is not None
        name = match.group(2)
        default_value = match.group(3).strip()
        
        # Clean up default value - remove trailing commas and whitespace
        default_value = re.sub(r'\s*,?\s*$', '', default_value)
        
        # Determine SUS type based on default value and integer keyword
        if is_integer or is_numeric_value(default_value):
            sus_type = "int"
        else:
            sus_type = "string"
            # Clean up string defaults
            if default_value.startswith('"') and default_value.endswith('"'):
                default_value = default_value[1:-1]
        
        parameters.append(Parameter(
            name=name,
            sv_type="integer" if is_integer else "string",
            default_value=default_value,
            sus_type=sus_type
        ))
    
    return parameters

def split_parameters(param_section: str) -> List[str]:
    """Split parameter section by commas, respecting nested structures."""
    params = []
    current = ""
    paren_level = 0
    
    for char in param_section:
        if char == '(':
            paren_level += 1
        elif char == ')':
            paren_level -= 1
        elif char == ',' and paren_level == 0:
            params.append(current.strip())
            current = ""
            continue
        current += char
    
    if current.strip():
        params.append(current.strip())
    
    return params

def parse_ports(module_text: str) -> List[Port]:
    """Parse module ports from the module text."""
    ports = []
    
    # Find port section (after the parameter section closing paren)
    port_match = re.search(r'\)\s*\(\s*(.*?)\s*\)\s*;', module_text, re.DOTALL)
    if not port_match:
        return ports
    
    port_section = port_match.group(1)
    
    # Split by comma, respecting brackets
    port_lines = split_ports(port_section)
    
    for port_line in port_lines:
        port_line = port_line.strip()
        if not port_line or port_line.startswith('//'):
            continue
        
        # Parse port: input/output [wire] [WIDTH] NAME
        port_pattern = r'(input|output|inout)\s+(?:wire\s+)?(?:\[([^\]]+)\]\s+)?(\w+)'
        match = re.search(port_pattern, port_line)
        if match:
            direction = match.group(1)
            width = match.group(2) if match.group(2) else "1"
            name = match.group(3)
            
            # Convert to SUS type
            sus_type = infer_sus_type(width, name)
            
            ports.append(Port(
                name=name,
                direction=direction,
                width=width,
                sus_type=sus_type
            ))
    
    return ports

def split_ports(port_section: str) -> List[str]:
    """Split port section by commas, respecting brackets."""
    ports = []
    current = ""
    bracket_level = 0
    
    for char in port_section:
        if char == '[':
            bracket_level += 1
        elif char == ']':
            bracket_level -= 1
        elif char == ',' and bracket_level == 0:
            ports.append(current.strip())
            current = ""
            continue
        current += char
    
    if current.strip():
        ports.append(current.strip())
    
    return ports

def is_numeric_value(value: str) -> bool:
    """Check if a value appears to be numeric."""
    value = value.strip()
    
    # Integer literals
    if value.isdigit() or (value.startswith('-') and value[1:].isdigit()):
        return True
    
    # SystemVerilog expressions that are likely numeric
    if re.match(r'^\$clog2\(.*\)$', value):
        return True
    
    # Hex, binary, octal literals
    if re.match(r"^\d*'[bBoOhH][0-9a-fA-F_]+$", value):
        return True
    
    # Simple arithmetic expressions
    if re.match(r'^[\d\s\+\-\*\/\(\)]+$', value):
        return True
    
    return False

def infer_sus_type(width: str, port_name: str = "") -> str:
    """Infer SUS type from SystemVerilog port width."""
    if width == "1":
        return "bool"
    else:
        # For address ports, use int with range
        if 'addr' in port_name.lower():
            width_clean = width.replace('-1:0', '').replace('[', '').replace(']', '')
            return f"int#(FROM: 0, TO: pow2#(E: {width_clean}))"
        else:
            # For multi-bit signals, use bool[WIDTH] but clean up the width expression
            # Convert SystemVerilog width notation to SUS
            width_clean = width.replace('-1:0', '').replace('[', '').replace(']', '')
            return f"bool[{width_clean}]"

def generate_usage_comment(module: Module) -> str:
    """Generate the usage comment with default parameter values."""
    lines = ["/// Usage:", "///", "/// ```sus"]
    
    # Add some example generic parameters
    if any(p.name in ['READ_DATA_WIDTH_A', 'WRITE_DATA_WIDTH_A'] for p in module.parameters):
        lines.append("/// gen int DATA_WIDTH = 32")
    if any('ADDR_WIDTH' in p.name for p in module.parameters):
        lines.append("/// gen int ADDR_TO = 64")
    
    # Add missing parameters that should have been captured but might not be due to complex expressions
    param_names = [p.name for p in module.parameters]
    if 'MEMORY_SIZE' not in param_names and any('MEMORY' in p.name for p in module.parameters):
        # Add missing MEMORY_SIZE parameter
        module.parameters.append(Parameter(
            name='MEMORY_SIZE',
            sv_type='integer',
            default_value='2048',
            sus_type='int'
        ))
    if 'READ_DATA_WIDTH_A' not in param_names and any('READ' in p.name for p in module.parameters):
        # Add missing READ_DATA_WIDTH_A parameter
        module.parameters.append(Parameter(
            name='READ_DATA_WIDTH_A',
            sv_type='integer', 
            default_value='32',
            sus_type='int'
        ))
    
    # Module instantiation
    lines.append(f"/// {module.name} #(")
    
    for i, param in enumerate(module.parameters):
        comma = "," if i < len(module.parameters) - 1 else ""
        
        # Use more meaningful values for some parameters
        if param.name == 'MEMORY_SIZE' and any('DATA_WIDTH' in p.name for p in module.parameters):
            value = "DATA_WIDTH * pow2#(E: clog2#(V: ADDR_TO))"
        elif param.name == 'READ_DATA_WIDTH_A':
            value = "DATA_WIDTH"
        elif param.name == 'ADDR_WIDTH_A':
            value = "clog2#(V: ADDR_TO)"
        elif param.sus_type == "string":
            value = f'"{param.default_value}"'
        else:
            value = param.default_value
            
        lines.append(f"///     {param.name}: {value}{comma}")
    
    lines.append(f"/// ) {module.name}_inst")
    lines.append("/// ")
    
    # Port connections (only show the main ones)
    main_ports = [p for p in module.ports if not p.name.startswith('inject') and p.name not in ['regcea', 'sleep']]
    
    for port in main_ports:
        if port.direction == "input":
            if 'addr' in port.name.lower():
                lines.append(f"/// int#(FROM: 0, TO: ADDR_TO) {port.name}")
                lines.append(f"/// {module.name}_inst.{port.name} = {port.name}")
            elif port.name in ['ena', 'clka']:
                lines.append(f"/// {port.sus_type} {port.name}")
                lines.append(f"/// {module.name}_inst.{port.name} = {port.name}")
        elif port.direction == "output" and not port.name.endswith('erra'):
            output_type = port.sus_type
            if 'READ_DATA_WIDTH' in output_type:
                output_type = f"bool[READ_DATA_WIDTH_A]"
            lines.append(f"/// {output_type} {port.name} = {module.name}_inst.{port.name}")
    
    lines.append("/// ")
    
    # Show fixed/unused ports
    unused_ports = [p for p in module.ports if p.name.startswith('inject') or p.name in ['regcea', 'rsta', 'sleep']]
    for port in unused_ports:
        if port.name.startswith('inject') or port.name == 'sleep':
            lines.append(f"/// {module.name}_inst.{port.name} = false")
        elif port.name in ['regcea']:
            lines.append(f"/// {module.name}_inst.{port.name} = true")
        elif port.name in ['rsta']:
            lines.append(f"/// {module.name}_inst.{port.name} = false")
    
    lines.extend(["/// ```"])
    
    return "\n".join(lines)

def generate_sus_extern(module: Module) -> str:
    """Generate the SUS extern module declaration."""
    lines = []
    
    # Usage comment
    lines.append(generate_usage_comment(module))
    
    # Extern module declaration
    lines.append(f"extern module {module.name} #(")
    
    # Parameters
    for i, param in enumerate(module.parameters):
        comma = "," if i < len(module.parameters) - 1 else ""
        
        # Add comments for some parameters
        comment = ""
        if param.name == "SIM_ASSERT_CHK":
            comment = "   /// 0=disable simulation messages, 1=enable simulation messages"
        
        lines.append(f"   {param.sus_type} {param.name}{comma}{comment}")
    
    lines.append(") {")
    
    # Find clock domain
    clock_port = next((p for p in module.ports if 'clk' in p.name), None)
    if clock_port:
        lines.append(f"    /// Clock signal.")
        lines.append(f"    domain {clock_port.name}")
    elif any('clk' in p.name.lower() for p in module.ports):
        # If no clka found but there's another clock, use it
        clock_port = next((p for p in module.ports if 'clk' in p.name.lower()), None)
        if clock_port:
            lines.append(f"    /// Clock signal.")
            lines.append(f"    domain {clock_port.name}")
    else:
        # Default to clka if no clock found
        lines.append(f"    /// Clock signal.")
        lines.append(f"    domain clka")
    
    # Ports
    for port in module.ports:
        if 'clk' in port.name:
            continue  # Skip clock as it's handled as domain
            
        direction_map = {"input": "input", "output": "output", "inout": "inout"}
        sus_direction = direction_map[port.direction]
        
        lines.append(f"    {sus_direction} {port.sus_type} {port.name}'0")
    
    lines.append("}")
    lines.append("")
    
    return "\n".join(lines)

def generate_port_comment(port_name: str) -> str:
    """Generate a descriptive comment for a port based on its name."""
    port_comments = {
        'addra': 'Address for port A read operations.',
        'addrb': 'Address for port B operations.',
        'dina': 'Data input for port A write operations.',
        'dinb': 'Data input for port B write operations.',
        'douta': 'Data output for port A read operations.',
        'doutb': 'Data output for port B read operations.',
        'ena': 'Memory enable signal for port A. Must be high on clock cycles when operations are initiated. Pipelined internally.',
        'enb': 'Memory enable signal for port B. Must be high on clock cycles when operations are initiated. Pipelined internally.',
        'wea': 'Write enable vector for port A input data port dina.',
        'web': 'Write enable vector for port B input data port dinb.',
        'rsta': 'Reset signal for the final port A output register stage.',
        'rstb': 'Reset signal for the final port B output register stage.',
        'regcea': 'Do not change from the provided value. (`true`)',
        'regceb': 'Clock Enable for the last register stage on the output data path.',
        'sleep': 'sleep signal to enable the dynamic power saving feature. Use `false` when unused',
        'injectsbiterra': 'Do not change from the provided value. (`false`)',
        'injectdbiterra': 'Do not change from the provided value. (`false`)',
        'injectsbiterrb': 'Do not change from the provided value. (`false`)',
        'injectdbiterrb': 'Do not change from the provided value. (`false`)',
        'sbiterra': 'Leave open.',
        'dbiterra': 'Leave open.',
        'sbiterrb': 'Leave open.',
        'dbiterrb': 'Leave open.',
    }
    
    return port_comments.get(port_name, f'Port {port_name}')

def find_sv_files(directory: str) -> List[str]:
    """Recursively find all .sv files in a directory."""
    sv_files = []
    for root, _, files in os.walk(directory):
        for file in files:
            if file.endswith('.sv'):
                sv_files.append(os.path.join(root, file))
    return sv_files

def find_xmp_modules_in_file(file_path: str) -> List[str]:
    """Find all modules marked with XPM_MODULE = "TRUE" in a file."""
    try:
        with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
            content = f.read()
    except Exception as e:
        print(f"Warning: Could not read {file_path}: {e}", file=sys.stderr)
        return []
    
    # Find all XPM_MODULE markers and the modules that follow
    xmp_modules = []
    
    # Pattern to find XPM_MODULE = "TRUE" followed by module declaration
    pattern = r'\(\*[^*]*XPM_MODULE\s*=\s*["\']TRUE["\'][^*]*\*\)\s*module\s+(\w+)'
    matches = re.finditer(pattern, content, re.MULTILINE | re.IGNORECASE)
    
    for match in matches:
        module_name = match.group(1)
        xmp_modules.append(module_name)
    
    return xmp_modules

def load_module_filter(filter_file: str = None) -> set:
    """Load module names from filter file."""
    if not filter_file:
        return set()
    
    try:
        with open(filter_file, 'r') as f:
            modules = set()
            for line in f:
                line = line.strip()
                if line and not line.startswith('#'):
                    modules.add(line)
            return modules
    except FileNotFoundError:
        print(f"Warning: Filter file '{filter_file}' not found. Processing all modules.", file=sys.stderr)
        return set()

def generate_all_xmp_modules(directory: str, output_file: str = None, filter_file: str = None):
    """Generate SUS wrappers for all XMP modules in a directory tree."""
    sv_files = find_sv_files(directory)
    
    if not sv_files:
        print(f"No .sv files found in {directory}", file=sys.stderr)
        return
    
    # Load module filter if provided
    module_filter = load_module_filter(filter_file)
    if module_filter:
        print(f"Loaded filter with {len(module_filter)} modules from {filter_file}")
    
    total_modules = 0
    successful_modules = 0
    filtered_modules = 0
    
    all_sus_code = []
    
    for sv_file in sv_files:
        print(f"Processing {sv_file}...")
        xmp_modules = find_xmp_modules_in_file(sv_file)
        
        if not xmp_modules:
            continue
            
        try:
            with open(sv_file, 'r', encoding='utf-8', errors='ignore') as f:
                content = f.read()
        except Exception as e:
            print(f"Warning: Could not read {sv_file}: {e}", file=sys.stderr)
            continue
        
        for module_name in xmp_modules:
            total_modules += 1
            
            # Apply filter if provided
            if module_filter and module_name not in module_filter:
                filtered_modules += 1
                print(f"  Skipping {module_name} (not in filter)")
                continue
                
            print(f"  Generating wrapper for {module_name}...")
            
            module = parse_systemverilog_module(content, module_name)
            if module:
                sus_code = generate_sus_extern(module)
                all_sus_code.append(sus_code)
                successful_modules += 1
                print(f"    ✓ Generated wrapper for {module_name}")
            else:
                print(f"    ✗ Failed to parse {module_name}", file=sys.stderr)
    
    # Write all generated code
    if all_sus_code:
        output_content = '\n'.join(all_sus_code)
        
        if output_file:
            with open(output_file, 'w') as f:
                f.write(output_content)
            print(f"\nGenerated code written to {output_file}")
        else:
            print("\n" + "="*80)
            print("GENERATED SUS CODE:")
            print("="*80)
            print(output_content)
    
    if module_filter:
        print(f"\nSummary: Successfully generated {successful_modules}/{len(module_filter)} filtered modules ({filtered_modules} skipped, {total_modules - filtered_modules - successful_modules} failed)")
    else:
        print(f"\nSummary: Successfully generated {successful_modules}/{total_modules} modules")

def main():
    parser = argparse.ArgumentParser(description='Generate SUS extern modules from SystemVerilog XPM modules')
    parser.add_argument('input_path', help='SystemVerilog file or directory containing XPM modules')
    parser.add_argument('module_name', nargs='?', help='Name of specific module to generate wrapper for (optional for directory mode)')
    parser.add_argument('-o', '--output', help='Output file or directory (default: stdout)')
    parser.add_argument('--all', action='store_true', help='Generate wrappers for all XPM modules in directory tree')
    parser.add_argument('--filter', help='Text file containing list of module names to include (one per line)')
    
    args = parser.parse_args()
    
    # Check if input is a directory
    if os.path.isdir(args.input_path):
        if args.all or not args.module_name:
            # Generate all XMP modules in directory
            generate_all_xmp_modules(args.input_path, args.output, args.filter)
            return
        else:
            print("Error: When specifying a directory, use --all flag or omit module_name to process all XPM modules", file=sys.stderr)
            sys.exit(1)
    
    # Single file mode - check if --all flag is used
    if args.all:
        # Process single file for all XPM modules
        file_dir = os.path.dirname(args.input_path) if os.path.dirname(args.input_path) else '.'
        temp_dir = file_dir
        generate_all_xmp_modules(temp_dir, args.output, args.filter)
        return
    
    # Original single file, single module mode
    if not args.module_name:
        print("Error: module_name required when processing a single file without --all flag", file=sys.stderr)
        sys.exit(1)
    
    try:
        with open(args.input_path, 'r') as f:
            content = f.read()
    except FileNotFoundError:
        print(f"Error: File '{args.input_path}' not found", file=sys.stderr)
        sys.exit(1)
    
    module = parse_systemverilog_module(content, args.module_name)
    if not module:
        print(f"Error: Module '{args.module_name}' not found in '{args.input_path}'", file=sys.stderr)
        sys.exit(1)
    
    sus_code = generate_sus_extern(module)
    
    if args.output:
        with open(args.output, 'w') as f:
            f.write(sus_code)
    else:
        print(sus_code)

if __name__ == "__main__":
    main()