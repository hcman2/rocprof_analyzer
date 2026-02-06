# ROCm Profiling Analyzer - Usage Guide

## Overview
This script automates the process of:
1. Building Tensile kernels
2. Running ROCprof profiling
3. Extracting metrics from profiling results
4. Comparing profiling latency with assembly cycle annotations
5. Generating instruction type error statistics
6. Cleaning up temporary files (optional)

## Basic Usage

### Run with default configuration (test_single.yaml)
```bash
python3 rocprof_analyzer.py
```

### Run with custom YAML configuration
```bash
python3 rocprof_analyzer.py my_config.yaml
```

### Run with custom YAML and output directory
```bash
python3 rocprof_analyzer.py my_config.yaml --output-dir my_output
```

## Command Line Options

```
positional arguments:
  yaml_config           YAML configuration file for Tensile (default: test_single.yaml)

options:
  -h, --help            Show help message and exit
  --input-json INPUT_JSON
                        Input JSON file for rocprofv3 (default: input_att.json)
  --output-dir OUTPUT_DIR
                        Output directory for profiling results (default: att_continuous_lrs_bc2)
  --build-dir BUILD_DIR
                        Build directory name (default: build_sin)
  --clean-stats         Clean up stats_ui*.csv files and ui_output* folders in output directory after processing
```

## Examples

### Example 1: Default run
```bash
python3 rocprof_analyzer.py
```
- Uses `test_single.yaml`
- Outputs to `att_continuous_lrs_bc2/`
- Builds in `build_sin/`

### Example 2: Custom YAML
```bash
python3 rocprof_analyzer.py lib.yaml
```
- Uses `lib.yaml`
- Outputs to `att_continuous_lrs_bc2/`
- Builds in `build_sin/`

### Example 3: Custom YAML and output directory
```bash
python3 rocprof_analyzer.py lib.yaml --output-dir att_lib
```
- Uses `lib.yaml`
- Outputs to `att_lib/`
- Builds in `build_sin/`

### Example 4: All custom parameters
```bash
python3 rocprof_analyzer.py my_config.yaml \
  --input-json my_input.json \
  --output-dir my_output \
  --build-dir my_build
```

### Example 5: Clean up stats files after processing
```bash
python3 rocprof_analyzer.py my_config.yaml --clean-stats
```
- Processes normally and cleans up `stats_ui*.csv` files and `ui_output*` folders at the end

## Output Files

For each processed kernel, the script generates:
- `extracted_metrics_{kernel_id}.csv` - Raw metrics (Instruction, Hitcount, Latency, Source)
- `cycle_comparison_{kernel_id}.csv` - Comparison between profiled latency and assembly cycle counts

## Script Workflow

1. **Step 0**: Clean up previous output directory
2. **Step 1**: Run Tensile build command
3. **Step 2**: Parse Device index from YAML config
4. **Step 3**: Run rocprofv3 with detected GPU index
5. **Step 4**: Find stats CSV files in output directory
6. **Step 5-8**: Extract metrics from CSV files (one per unique kernel)
7. **Step 6**: Compare cycles with profiling data

## Notes

- The script automatically detects the GPU device index from the YAML config file
- Multiple CSV files pointing to the same kernel will only be processed once
- Each unique kernel gets its own output files
- The script extracts instructions from `label_LoopBeginL` to `s_cbranch_scc0 label_LoopBeginL`
