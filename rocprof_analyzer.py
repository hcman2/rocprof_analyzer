#!/usr/bin/env python3
"""
Script to run rocprofv3 profiling and extract performance metrics.

Steps:
1. Execute rocprofv3 command
2. Find stats CSV files in output directory
3. Extract source file paths from CSV
4. Find start label (label_LoopBeginL) in source files
5. Find end marker (Unrolled Loop - End) in source files
6. Output filtered metrics (Instruction, Hitcount, Latency) between start and end lines
"""

import os
import sys
import subprocess
import glob
import csv
import re
import shutil
import argparse
from pathlib import Path


def run_build_command(build_command):
    """
    Execute Tensile build command.
    
    Args:
        build_command: Build command to execute
        
    Returns:
        True if successful, False otherwise
    """
    # If build_command is a string, split it into components
    if isinstance(build_command, str):
        build_parts = build_command.split()
    else:
        build_parts = build_command
    
    print(f"Executing build command: {' '.join(build_parts)}")
    
    try:
        result = subprocess.run(build_parts, check=True, capture_output=True, text=True)
        print("Build command executed successfully")
        print(result.stdout)
        return True
    except subprocess.CalledProcessError as e:
        print(f"Error executing build command: {e}")
        print(f"stderr: {e.stderr}")
        return False


def parse_device_from_yaml(yaml_file):
    """
    Parse Device field from YAML file.
    
    Args:
        yaml_file: Path to YAML file
        
    Returns:
        Device number as string, or "0" if not found
    """
    try:
        with open(yaml_file, 'r') as f:
            for line in f:
                # Look for "Device: <number>" pattern
                match = re.match(r'\s*Device:\s*(\d+)', line)
                if match:
                    device_num = match.group(1)
                    print(f"Found Device: {device_num} in {yaml_file}")
                    return device_num
        
        print(f"Warning: Device field not found in {yaml_file}, defaulting to 0")
        return "0"
    except Exception as e:
        print(f"Error reading {yaml_file}: {e}")
        return "0"


def run_rocprof_command(input_json, output_dir, benchmark_path, gpu_index):
    """
    Execute rocprofv3 profiling command.
    
    Args:
        input_json: Path to input JSON configuration
        output_dir: Directory for output files
        benchmark_path: Path to benchmark executable/script (can be a string or list)
        gpu_index: GPU index for --att-gpu-index parameter
    """
    # If benchmark_path is a string, split it into components
    if isinstance(benchmark_path, str):
        benchmark_parts = benchmark_path.split()
    else:
        benchmark_parts = benchmark_path
    
    cmd = [
        "rocprofv3",
        "-i", input_json,
        "-d", output_dir,
        "--att-gpu-index", str(gpu_index),
        "--"
    ] + benchmark_parts
    
    print(f"Executing command: {' '.join(cmd)}")
    
    try:
        result = subprocess.run(cmd, check=True, capture_output=True, text=True)
        print("Command executed successfully")
        print(result.stdout)
        return True
    except subprocess.CalledProcessError as e:
        print(f"Error executing command: {e}")
        print(f"stderr: {e.stderr}")
        return False


def find_stats_csv_files(output_dir):
    """
    Find all stats_ui_output_agent_*_dispatch_*.csv files in output directory.
    
    Args:
        output_dir: Directory to search
        
    Returns:
        List of matching CSV file paths
    """
    pattern = os.path.join(output_dir, "stats_ui_output_agent_*_dispatch_*.csv")
    csv_files = glob.glob(pattern)
    
    print(f"Found {len(csv_files)} CSV file(s):")
    for csv_file in csv_files:
        print(f"  - {csv_file}")
    
    return csv_files


def extract_source_info(source_field):
    """
    Extract filename and line number from Source field.
    
    Args:
        source_field: Source column value (e.g., "/path/to/file.s:473")
        
    Returns:
        Tuple of (filepath, line_number) or (None, None) if parsing fails
    """
    if not source_field or source_field.strip() == "":
        return None, None
    
    # Split by colon to separate file path and line number
    match = re.match(r'^(.+):(\d+)$', source_field)
    if match:
        filepath = match.group(1)
        line_num = int(match.group(2))
        return filepath, line_num
    
    return None, None


def find_label_in_file(filepath, label_pattern):
    """
    Find a specific label in the assembly file and return its line number.
    
    Args:
        filepath: Path to the source file
        label_pattern: Label pattern to search for (e.g., "label_name:")
        
    Returns:
        Line number (1-indexed) where label is found, or None if not found
    """
    if not os.path.exists(filepath):
        print(f"Warning: File not found: {filepath}")
        return None
    
    try:
        with open(filepath, 'r') as f:
            for line_num, line in enumerate(f, start=1):
                # Check if line contains the label
                # You can customize this pattern matching logic
                if label_pattern in line:
                    print(f"Found label '{label_pattern}' at line {line_num} in {filepath}")
                    return line_num
        
        print(f"Warning: Label '{label_pattern}' not found in {filepath}")
        return None
    except Exception as e:
        print(f"Error reading file {filepath}: {e}")
        return None


def find_end_marker_in_file(filepath, end_marker):
    """
    Find the end marker in the assembly file and return its line number.
    
    Args:
        filepath: Path to the source file
        end_marker: End marker string to search for
        
    Returns:
        Line number (1-indexed) where end marker is found, or None if not found
    """
    if not os.path.exists(filepath):
        print(f"Warning: File not found: {filepath}")
        return None
    
    try:
        with open(filepath, 'r') as f:
            for line_num, line in enumerate(f, start=1):
                if end_marker in line:
                    print(f"Found end marker '{end_marker}' at line {line_num} in {filepath}")
                    return line_num
        
        print(f"Warning: End marker '{end_marker}' not found in {filepath}")
        return None
    except Exception as e:
        print(f"Error reading file {filepath}: {e}")
        return None


def process_csv_and_extract_metrics(csv_file, output_file, label_pattern, end_marker):
    """
    Process CSV file and extract metrics between start label and end marker.
    
    Args:
        csv_file: Path to input CSV file
        output_file: Path to output file
        label_pattern: Start label to search for in source files
        end_marker: End marker to search for in source files
    """
    print(f"\nProcessing CSV file: {csv_file}")
    
    rows_to_output = []
    source_files_checked = set()
    label_line_map = {}  # Map from source file to (start_line, end_line)
    
    try:
        with open(csv_file, 'r') as f:
            reader = csv.DictReader(f)
            
            for row in reader:
                source = row.get('Source', '')
                filepath, csv_line_num = extract_source_info(source)
                
                if filepath:
                    # Check if we've already found the label lines for this source file
                    if filepath not in source_files_checked:
                        source_files_checked.add(filepath)
                        start_line = find_label_in_file(filepath, label_pattern)
                        end_line = find_end_marker_in_file(filepath, end_marker)
                        
                        if start_line and end_line:
                            label_line_map[filepath] = (start_line, end_line)
                            print(f"  -> Will extract lines {start_line} to {end_line} from {os.path.basename(filepath)}")
                    
                    # Check if current CSV line is between start and end lines
                    if filepath in label_line_map:
                        start_line, end_line = label_line_map[filepath]
                        if start_line <= csv_line_num <= end_line:
                            # Extract the required fields
                            instruction = row.get('Instruction', '')
                            hitcount = row.get('Hitcount', '')
                            latency = row.get('Latency', '')
                            
                            rows_to_output.append({
                                'Instruction': instruction,
                                'Hitcount': hitcount,
                                'Latency': latency,
                                'Source': source
                            })
        
        # Write output file
        if rows_to_output:
            with open(output_file, 'w', newline='') as f:
                writer = csv.DictWriter(f, fieldnames=['Instruction', 'Hitcount', 'Latency', 'Source'])
                writer.writeheader()
                writer.writerows(rows_to_output)
            
            print(f"\nExtracted {len(rows_to_output)} rows to {output_file}")
        else:
            print(f"\nNo matching rows found between '{label_pattern}' and '{end_marker}'")
    
    except Exception as e:
        print(f"Error processing CSV file: {e}")
        import traceback
        traceback.print_exc()


def extract_instruction_name(instruction_str):
    """
    Extract the first instruction name from instruction string.
    
    Args:
        instruction_str: Full instruction string (may include quotes and parameters)
        
    Returns:
        Instruction name (first word)
    """
    # Remove quotes if present
    instruction_str = instruction_str.strip('"')
    # Get the first word (instruction name)
    parts = instruction_str.split()
    if parts:
        return parts[0]
    return ""


def normalize_instruction_op(instruction_name):
    """
    Normalize instruction name by removing encoding suffixes.
    
    For example:
        v_or_b32_e32 -> v_or_b32
        v_or_b32_e64 -> v_or_b32
        s_add_u32 -> s_add_u32 (no change)
    
    Args:
        instruction_name: Full instruction name (e.g., "v_or_b32_e32")
        
    Returns:
        Normalized instruction name (e.g., "v_or_b32")
    """
    # Common encoding suffixes in GCN/RDNA instructions
    encoding_suffixes = ['_e32', '_e64', '_dpp', '_sdwa']
    
    for suffix in encoding_suffixes:
        if instruction_name.endswith(suffix):
            return instruction_name[:-len(suffix)]
    
    return instruction_name


def parse_cycle_from_line(line):
    """
    Parse cycle number from assembly line comment like "<This is 10-cycle>".
    
    Args:
        line: Line from assembly file
        
    Returns:
        Cycle number as int, or None if not found
    """
    match = re.search(r'<This is (\d+)-cycle>', line)
    if match:
        return int(match.group(1))
    return None


def compare_cycles_with_profiling(metrics_csv, output_file):
    """
    Compare Latency/Hitcount from profiling with cycle data from assembly files.
    
    Args:
        metrics_csv: Path to extracted metrics CSV file
        output_file: Path to output comparison file
        
    Returns:
        Dictionary with total cycle statistics: {
            'total_profiling_latency': float,
            'total_assembly_cycle': int,
            'total_rows': int
        }
    """
    print(f"\nComparing profiling data with assembly cycle annotations...")
    
    comparison_results = []
    prev_quad_cycle = 0
    warnings = []
    
    # Track total cycles
    total_profiling_latency = 0.0
    total_assembly_cycle = 0
    
    try:
        with open(metrics_csv, 'r') as f:
            reader = csv.DictReader(f)
            
            for row_idx, row in enumerate(reader, start=1):
                instruction = row.get('Instruction', '')
                hitcount = row.get('Hitcount', '')
                latency = row.get('Latency', '')
                source = row.get('Source', '')
                
                # Extract instruction name
                inst_name = extract_instruction_name(instruction)
                # Normalize instruction for comparison
                inst_name_normalized = normalize_instruction_op(inst_name)
                
                # Parse source file and line number
                filepath, line_num = extract_source_info(source)
                
                if not filepath or not line_num:
                    warnings.append(f"Row {row_idx}: Could not parse source: {source}")
                    continue
                
                # Read the line from source file
                try:
                    with open(filepath, 'r') as src_file:
                        for curr_line_num, line in enumerate(src_file, start=1):
                            if curr_line_num == line_num:
                                # Check if instruction matches (using normalized names)
                                # Extract instruction from assembly line and normalize it
                                line_parts = line.strip().split()
                                if not line_parts:
                                    warnings.append(f"Row {row_idx}: Empty line at {filepath}:{line_num}")
                                    break
                                
                                line_inst = line_parts[0]
                                line_inst_normalized = normalize_instruction_op(line_inst)
                                
                                if inst_name_normalized != line_inst_normalized:
                                    warnings.append(f"Row {row_idx}: Instruction mismatch - CSV: '{inst_name}' ({inst_name_normalized}), ASM: '{line_inst}' ({line_inst_normalized}) at {filepath}:{line_num}")
                                    break
                                
                                # Extract cycle from comment
                                quad_cycle = parse_cycle_from_line(line)
                                
                                if quad_cycle is None:
                                    warnings.append(f"Row {row_idx}: No cycle annotation found in {filepath}:{line_num}")
                                    comparison_results.append({
                                        'Row': row_idx,
                                        'Instruction': inst_name,
                                        'Source': f"{filepath}:{line_num}",
                                        'Hitcount': hitcount,
                                        'Latency': latency,
                                        'Latency/Hitcount': '',
                                        'QuadCycle': 'N/A',
                                        'PrevQuadCycle': 'N/A',
                                        'ActualCycle': 'N/A',
                                        'Match': 'NO_ANNOTATION'
                                    })
                                    break
                                
                                # Calculate actual cycle
                                # actual_cycle = (current_quad_cycle - prev_quad_cycle) * 4
                                cycle_diff = quad_cycle - prev_quad_cycle
                                actual_cycle = cycle_diff * 4
                                
                                # Calculate Latency/Hitcount
                                try:
                                    latency_val = float(latency)
                                    hitcount_val = float(hitcount)
                                    if hitcount_val > 0:
                                        latency_per_hit = latency_val / hitcount_val
                                    else:
                                        latency_per_hit = 0
                                except (ValueError, ZeroDivisionError):
                                    latency_per_hit = 0
                                
                                # Compare
                                match = "YES" if abs(latency_per_hit - actual_cycle) < 0.01 else "NO"
                                
                                comparison_results.append({
                                    'Row': row_idx,
                                    'Instruction': inst_name,
                                    'Source': f"{filepath}:{line_num}",
                                    'Hitcount': hitcount,
                                    'Latency': latency,
                                    'Latency/Hitcount': f"{latency_per_hit:.2f}",
                                    'QuadCycle': quad_cycle,
                                    'PrevQuadCycle': prev_quad_cycle,
                                    'CycleDiff': cycle_diff,
                                    'ActualCycle': actual_cycle,
                                    'Match': match,
                                    'Difference': f"{latency_per_hit - actual_cycle:.2f}"
                                })
                                
                                # Accumulate totals
                                total_profiling_latency += latency_per_hit
                                total_assembly_cycle += actual_cycle
                                
                                # Update previous quad cycle
                                prev_quad_cycle = quad_cycle
                                break
                
                except FileNotFoundError:
                    warnings.append(f"Row {row_idx}: Source file not found: {filepath}")
                except Exception as e:
                    warnings.append(f"Row {row_idx}: Error reading {filepath}: {e}")
        
        # Write comparison results
        if comparison_results:
            with open(output_file, 'w', newline='') as f:
                fieldnames = ['Row', 'Instruction', 'Source', 'Hitcount', 'Latency', 
                             'Latency/Hitcount', 'QuadCycle', 'PrevQuadCycle', 'CycleDiff',
                             'ActualCycle', 'Match', 'Difference']
                writer = csv.DictWriter(f, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(comparison_results)
            
            print(f"✓ Comparison results written to {output_file}")
            
            # Print summary
            matches = sum(1 for r in comparison_results if r['Match'] == 'YES')
            mismatches = sum(1 for r in comparison_results if r['Match'] == 'NO')
            no_annotation = sum(1 for r in comparison_results if r['Match'] == 'NO_ANNOTATION')
            
            print(f"\nSummary:")
            print(f"  Total rows: {len(comparison_results)}")
            print(f"  Matches: {matches}")
            print(f"  Mismatches: {mismatches}")
            print(f"  No annotation: {no_annotation}")
            print(f"  Total Profiling Latency (Latency/Hitcount sum): {total_profiling_latency:.2f}")
            print(f"  Total Assembly Cycle (ActualCycle sum): {total_assembly_cycle}")
            print(f"  Difference: {total_profiling_latency - total_assembly_cycle:.2f}")
        
        # Print warnings
        if warnings:
            print(f"\n⚠️  Warnings ({len(warnings)}):")
            for warning in warnings[:10]:  # Limit to first 10 warnings
                print(f"  {warning}")
            if len(warnings) > 10:
                print(f"  ... and {len(warnings) - 10} more warnings")
        
        # Return total cycle statistics
        return {
            'total_profiling_latency': total_profiling_latency,
            'total_assembly_cycle': total_assembly_cycle,
            'total_rows': len(comparison_results)
        }
    
    except Exception as e:
        print(f"Error during cycle comparison: {e}")
        import traceback
        traceback.print_exc()
        return {
            'total_profiling_latency': 0.0,
            'total_assembly_cycle': 0,
            'total_rows': 0
        }


def main():
    """Main execution function."""
    
    # Parse command line arguments
    parser = argparse.ArgumentParser(
        description='ROCm profiling analyzer - Extract and compare profiling metrics with assembly cycle annotations'
    )
    parser.add_argument(
        'yaml_config',
        nargs='?',
        default='test_single.yaml',
        help='YAML configuration file for Tensile (default: test_single.yaml)'
    )
    parser.add_argument(
        '--input-json',
        default='input_att.json',
        help='Input JSON file for rocprofv3 (default: input_att.json)'
    )
    parser.add_argument(
        '--output-dir',
        default='att_continuous_lrs_bc2',
        help='Output directory for profiling results (default: att_continuous_lrs_bc2)'
    )
    parser.add_argument(
        '--build-dir',
        default='build_sin',
        help='Build directory name (default: build_sin)'
    )
    
    args = parser.parse_args()
    
    # Configuration
    YAML_CONFIG = args.yaml_config
    INPUT_JSON = args.input_json
    OUTPUT_DIR = args.output_dir
    BUILD_DIR = args.build_dir
    
    BUILD_COMMAND = f"./build_tmp/Tensile.sh {YAML_CONFIG} {BUILD_DIR}"
    
    # Start label and end marker to search for in assembly files
    LABEL_PATTERN = "label_LoopBeginL"
    END_MARKER = "s_cbranch_scc0 label_LoopBeginL"
    
    # Print configuration
    print("Configuration:")
    print(f"  YAML Config: {YAML_CONFIG}")
    print(f"  Input JSON: {INPUT_JSON}")
    print(f"  Output Dir: {OUTPUT_DIR}")
    print(f"  Build Dir: {BUILD_DIR}")
    print(f"  Build Command: {BUILD_COMMAND}")
    print()
    
    # Step 0: Clean up previous build directory
    print("=" * 80)
    print("Step 0: Cleaning up previous build directory")
    print("=" * 80)
    
    if os.path.exists(BUILD_DIR):
        print(f"Removing existing build directory: {BUILD_DIR}")
        try:
            shutil.rmtree(BUILD_DIR)
            print(f"Successfully removed {BUILD_DIR}")
        except Exception as e:
            print(f"Warning: Failed to remove {BUILD_DIR}: {e}")
    else:
        print(f"Build directory {BUILD_DIR} does not exist, no cleanup needed")
    
    # Step 0b: Clean up previous output directory
    print("\n" + "=" * 80)
    print("Step 0b: Cleaning up previous output directory")
    print("=" * 80)
    
    if os.path.exists(OUTPUT_DIR):
        print(f"Removing existing directory: {OUTPUT_DIR}")
        try:
            shutil.rmtree(OUTPUT_DIR)
            print(f"Successfully removed {OUTPUT_DIR}")
        except Exception as e:
            print(f"Warning: Failed to remove {OUTPUT_DIR}: {e}")
    else:
        print(f"Directory {OUTPUT_DIR} does not exist, no cleanup needed")
    
    # Step 1: Run build command to generate benchmark
    print("\n" + "=" * 80)
    print("Step 1: Running Tensile build command")
    print("=" * 80)
    
    if not run_build_command(BUILD_COMMAND):
        print("Failed to execute build command. Exiting.")
        sys.exit(1)
    
    # Step 1b: Find benchmark run.sh file
    print("\n" + "=" * 80)
    print("Step 1b: Finding benchmark run.sh file")
    print("=" * 80)
    
    benchmark_pattern = f"./{BUILD_DIR}/1_BenchmarkProblems/Cijk_*/00_Final/build/run.sh"
    benchmark_matches = glob.glob(benchmark_pattern)
    
    if not benchmark_matches:
        print(f"Error: No benchmark file found matching pattern: {benchmark_pattern}")
        sys.exit(1)
    
    if len(benchmark_matches) > 1:
        print(f"Warning: Multiple benchmark files found:")
        for match in benchmark_matches:
            print(f"  - {match}")
        print(f"Using the first one: {benchmark_matches[0]}")
    
    BENCHMARK_PATH = benchmark_matches[0]
    print(f"Found benchmark: {BENCHMARK_PATH}")
    
    # Step 2: Parse Device from YAML config
    print("\n" + "=" * 80)
    print("Step 2: Parsing Device index from YAML config")
    print("=" * 80)
    
    gpu_index = parse_device_from_yaml(YAML_CONFIG)
    
    # Step 3: Run rocprof command with detected GPU index
    print("\n" + "=" * 80)
    print(f"Step 3: Running rocprofv3 command with GPU index {gpu_index}")
    print("=" * 80)
    print(f"Using benchmark: {BENCHMARK_PATH}")
    
    if not run_rocprof_command(INPUT_JSON, OUTPUT_DIR, BENCHMARK_PATH, gpu_index):
        print("Failed to execute rocprof command. Exiting.")
        sys.exit(1)
    
    # Step 4: Find CSV files
    print("\n" + "=" * 80)
    print("Step 4: Finding stats CSV files")
    print("=" * 80)
    
    csv_files = find_stats_csv_files(OUTPUT_DIR)
    
    if not csv_files:
        print("No CSV files found. Exiting.")
        sys.exit(1)
    
    # Step 5-8: Process all CSV files (but skip duplicate kernels)
    print("\n" + "=" * 80)
    print("Step 5-8: Processing CSV files and extracting metrics")
    print("=" * 80)
    
    processed_kernels = set()  # Track processed kernel source files
    successful_extractions = []
    
    for i, csv_file in enumerate(csv_files):
        print(f"\n[{i+1}/{len(csv_files)}] Attempting to process: {csv_file}")
        
        # Check if this CSV has valid data and get the source file
        try:
            with open(csv_file, 'r') as f:
                import csv as csv_module
                reader = csv_module.DictReader(f)
                kernel_source = None
                
                for row in reader:
                    source = row.get('Source', '')
                    filepath, _ = extract_source_info(source)
                    if filepath:
                        kernel_source = filepath
                        break
                
                if not kernel_source:
                    print(f"  -> Skipping (no valid source data)")
                    continue
                
                # Check if this kernel has already been processed
                if kernel_source in processed_kernels:
                    print(f"  -> Skipping (kernel already processed: {os.path.basename(kernel_source)})")
                    continue
                
                print(f"  -> New kernel detected: {os.path.basename(kernel_source)}")
                
        except Exception as e:
            print(f"  -> Skipping (error reading file: {e})")
            continue
        
        # Generate unique output filename based on kernel
        kernel_basename = os.path.basename(kernel_source)
        # Use the same name as .s file (without .s extension)
        kernel_name = kernel_basename.replace('.s', '')
        output_file = os.path.join(OUTPUT_DIR, f"extracted_metrics_{kernel_name}.csv")
        
        # Process this CSV file
        process_csv_and_extract_metrics(csv_file, output_file, LABEL_PATTERN, END_MARKER)
        
        # Check if output file was created successfully
        if os.path.exists(output_file):
            processed_kernels.add(kernel_source)
            successful_extractions.append({
                'kernel': kernel_source,
                'csv': csv_file,
                'output': output_file
            })
            print(f"✓ Successfully extracted metrics to {output_file}")
    
    success = len(successful_extractions) > 0
    
    print("\n" + "=" * 80)
    if success:
        print(f"Processing complete! Processed {len(successful_extractions)} kernel(s):")
        for extraction in successful_extractions:
            print(f"  - {os.path.basename(extraction['kernel'])} -> {os.path.basename(extraction['output'])}")
    else:
        print("Warning: No CSV files were successfully processed")
    print("=" * 80)
    
    # Step 6: Compare cycles with profiling data for each processed kernel
    kernel_cycle_summaries = []  # Store cycle summaries for each kernel
    
    if success:
        print("\n" + "=" * 80)
        print("Step 6: Comparing cycles with profiling data")
        print("=" * 80)
        
        for extraction in successful_extractions:
            metrics_file = extraction['output']
            # Use the same name as .s file (without .s extension)
            kernel_basename = os.path.basename(extraction['kernel'])
            kernel_name = kernel_basename.replace('.s', '')
            comparison_file = os.path.join(OUTPUT_DIR, f"cycle_comparison_{kernel_name}.csv")
            
            print(f"\nProcessing kernel: {kernel_basename}")
            cycle_stats = compare_cycles_with_profiling(metrics_file, comparison_file)
            
            # Store summary for this kernel
            if cycle_stats:
                kernel_cycle_summaries.append({
                    'Kernel': kernel_basename,
                    'Total_Profiling_Latency': cycle_stats['total_profiling_latency'],
                    'Total_Assembly_Cycle': cycle_stats['total_assembly_cycle'],
                    'Difference': cycle_stats['total_profiling_latency'] - cycle_stats['total_assembly_cycle'],
                    'Total_Rows': cycle_stats['total_rows']
                })
        
        # Write cycle summary file
        if kernel_cycle_summaries:
            summary_file = os.path.join(OUTPUT_DIR, "total_cycle_summary.csv")
            print("\n" + "=" * 80)
            print("Writing total cycle summary file")
            print("=" * 80)
            
            with open(summary_file, 'w', newline='') as f:
                fieldnames = ['Kernel', 'Total_Profiling_Latency', 'Total_Assembly_Cycle', 
                             'Difference', 'Total_Rows']
                writer = csv.DictWriter(f, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(kernel_cycle_summaries)
            
            print(f"✓ Total cycle summary written to {summary_file}")
            print(f"\nKernel-by-Kernel Summary:")
            for summary in kernel_cycle_summaries:
                print(f"  {summary['Kernel']}:")
                print(f"    Profiling Latency: {summary['Total_Profiling_Latency']:.2f}")
                print(f"    Assembly Cycle: {summary['Total_Assembly_Cycle']}")
                print(f"    Difference: {summary['Difference']:.2f}")
            
            # Calculate grand total if multiple kernels
            if len(kernel_cycle_summaries) > 1:
                grand_total_profiling = sum(s['Total_Profiling_Latency'] for s in kernel_cycle_summaries)
                grand_total_assembly = sum(s['Total_Assembly_Cycle'] for s in kernel_cycle_summaries)
                print(f"\nGrand Total (All Kernels):")
                print(f"  Total Profiling Latency: {grand_total_profiling:.2f}")
                print(f"  Total Assembly Cycle: {grand_total_assembly}")
                print(f"  Difference: {grand_total_profiling - grand_total_assembly:.2f}")
        
        # Final summary
        print("\n" + "=" * 80)
        print("Final Summary")
        print("=" * 80)
        print(f"\nProcessed {len(successful_extractions)} kernel(s):")
        print(f"All output files are in: {OUTPUT_DIR}/")
        for extraction in successful_extractions:
            kernel_basename = os.path.basename(extraction['kernel'])
            kernel_name = kernel_basename.replace('.s', '')
            metrics_file = extraction['output']
            comparison_file = os.path.join(OUTPUT_DIR, f"cycle_comparison_{kernel_name}.csv")
            
            print(f"\nKernel: {kernel_basename}")
            print(f"  Metrics CSV: {os.path.basename(metrics_file)}")
            print(f"  Comparison CSV: {os.path.basename(comparison_file)}")
        
        print(f"\nTotal Cycle Summary: total_cycle_summary.csv")
        
        # Step 7: Clean up extracted_metrics_* files
        print("\n" + "=" * 80)
        print("Step 7: Cleaning up temporary extracted_metrics_* files")
        print("=" * 80)
        
        extracted_metrics_pattern = os.path.join(OUTPUT_DIR, "extracted_metrics_*.csv")
        extracted_metrics_files = glob.glob(extracted_metrics_pattern)
        
        if extracted_metrics_files:
            print(f"Found {len(extracted_metrics_files)} extracted_metrics_* file(s) to delete:")
            for metrics_file in extracted_metrics_files:
                try:
                    os.remove(metrics_file)
                    print(f"  ✓ Deleted: {os.path.basename(metrics_file)}")
                except Exception as e:
                    print(f"  ✗ Failed to delete {os.path.basename(metrics_file)}: {e}")
            print("Cleanup complete!")
        else:
            print("No extracted_metrics_* files found to delete")


if __name__ == "__main__":
    main()
