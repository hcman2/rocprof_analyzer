# ROCm Profiling Analyzer - Usage Guide

## Overview
`rocprof_analyzer.py` automates the full flow of:
1. Building Tensile benchmark artifacts
2. Running `rocprofv3` ATT profiling
3. Extracting loop-range metrics from profiling CSV files
4. Comparing profiling latency against assembly cycle annotations
5. Generating per-kernel and aggregated error summaries
6. Cleaning temporary files (optional)

---

## Basic Usage

### Run with default configuration (`test_single.yaml`)
```bash
python3 rocprof_analyzer.py
```

### Run with a custom YAML file
```bash
python3 rocprof_analyzer.py my_config.yaml
```

### Run with custom YAML and custom output directory
```bash
python3 rocprof_analyzer.py my_config.yaml --output-dir my_output
```

---

## Command Line Options

```text
positional arguments:
  yaml_config             YAML configuration file for Tensile (default: test_single.yaml)

options:
  -h, --help              Show help message and exit
  --input-json INPUT_JSON Input JSON file for rocprofv3 (default: input_att.json)
  --output-dir OUTPUT_DIR Output directory for profiling results (default: att_continuous_lrs_bc2)
  --build-dir BUILD_DIR   Build directory name (default: build_sin)
  --clean-stats           Clean up stats_ui*.csv files and ui_output* folders in output directory after processing
```

---

## Examples

### Example 1: Default run
```bash
python3 rocprof_analyzer.py
```
- Uses `test_single.yaml`
- Writes profiling output to `att_continuous_lrs_bc2/`
- Builds into `build_sin/`

### Example 2: Custom YAML
```bash
python3 rocprof_analyzer.py lib.yaml
```

### Example 3: Custom YAML + custom output directory
```bash
python3 rocprof_analyzer.py lib.yaml --output-dir att_lib
```

### Example 4: Fully custom run
```bash
python3 rocprof_analyzer.py my_config.yaml \
  --input-json my_input.json \
  --output-dir my_output \
  --build-dir my_build
```

### Example 5: Remove raw stats output at the end
```bash
python3 rocprof_analyzer.py my_config.yaml --clean-stats
```

---

## Detailed Step-by-Step Workflow

The sections below map directly to the script's runtime steps (`Step 0` through `Step 8`).

### Step 0 - Clean previous build directory
- Purpose: ensure old Tensile build artifacts do not affect the current run.
- Action:
  - Check if `--build-dir` exists (default: `build_sin`).
  - If it exists, remove it recursively via `shutil.rmtree`.
  - If not, continue.
- Expected result: clean build state before rebuilding.

### Step 0b - Clean previous output directory
- Purpose: prevent mixing old and new profiling results.
- Action:
  - Check if `--output-dir` exists (default: `att_continuous_lrs_bc2`).
  - If it exists, remove it recursively.
- Expected result: output folder is recreated from scratch by this run.

### Step 1 - Run Tensile build command
- Purpose: generate benchmark binaries/scripts and related kernel files.
- Internal command format:
  - `./build_tmp/Tensile.sh <yaml_config> <build_dir>`
- Example:
  - `./build_tmp/Tensile.sh test_single.yaml build_sin`
- Failure behavior:
  - If build command fails, script exits immediately with code `1`.

### Step 1b - Find benchmark `run.sh`
- Purpose: locate the actual benchmark launcher used by `rocprofv3`.
- Search pattern:
  - `./<build_dir>/1_BenchmarkProblems/Cijk_*/00_Final/build/run.sh`
- Logic:
  - No match -> exit with error.
  - Multiple matches -> print all, use the first one.
- Output:
  - A single `BENCHMARK_PATH`.

### Step 2 - Parse `Device` index from YAML
- Purpose: set `--att-gpu-index` automatically.
- Method:
  - Scan YAML line by line.
  - Match `Device: <number>` with regex `^\s*Device:\s*(\d+)`.
- Fallback:
  - If not found or file read fails, default to GPU index `"0"`.
- Output:
  - `gpu_index` string passed to rocprof.

### Step 3 - Run `rocprofv3`
- Purpose: collect ATT statistics for the selected benchmark.
- Command format:
  - `rocprofv3 -i <input_json> -d <output_dir> --att-gpu-index <gpu_index> -- <benchmark_path>`
- Failure behavior:
  - On command failure, script exits with code `1`.

### Step 4 - Find stats CSV files
- Purpose: collect profiling output files for post-processing.
- Search pattern:
  - `<output_dir>/stats_ui_output_agent_*_dispatch_*.csv`
- Failure behavior:
  - If no matching CSV is found, script exits.

### Step 5 - Process CSV files and deduplicate kernels
- Purpose: avoid duplicate processing when multiple dispatch CSVs refer to the same kernel.
- Dedup key:
  - first valid `Source` file path extracted from CSV (`<asm_path>:<line_num>` -> `<asm_path>`).
- Rules:
  - CSV with no valid `Source` -> skip.
  - Kernel path already processed -> skip.
  - New kernel path -> continue to extraction.

### Step 5-1 - Find extraction range in `.s`
- Purpose: define the loop body range to analyze.
- Range markers in assembly file:
  - Start label: `label_LoopBeginL`
  - End marker: `s_cbranch_scc0 label_LoopBeginL` (last occurrence is used)
- Output:
  - `(start_line, end_line)` for each source file.

### Step 5-2 - Extract filtered metrics
- Purpose: keep only rows inside the identified loop range.
- Row filter condition:
  - keep row if `start_line <= source_line <= end_line`.
- Output columns:
  - `Instruction`, `Hitcount`, `Latency`, `Source`
- Output file:
  - `extracted_metrics_<kernel_name>.csv`

### Step 5-3 - Register successful extractions
- Purpose: prepare clean input list for cycle comparison.
- Script stores, for each successful kernel:
  - kernel source path (`.s`)
  - original stats CSV path
  - generated `extracted_metrics_*.csv`

### Step 6 - Compare profiling cycles with assembly annotations
- Purpose: compare profiling-derived cycles and asm-derived cycles per instruction.

- 6-1 Normalize instruction opcodes:
  - Parse opcode from CSV `Instruction`.
  - Strip encoding suffixes: `_e32`, `_e64`, `_dpp`, `_sdwa`.
  - Compare normalized CSV opcode with normalized asm opcode.

- 6-2 Parse cycle annotation from asm line:
  - Read source line from `Source` (`<filepath>:<line_num>`).
  - Parse comment pattern `<This is N-cycle>`.
  - Missing annotation -> mark row as `NO_ANNOTATION`.

- 6-3 Cycle calculation formulas:
  - `latency_per_hit = Latency / Hitcount`
  - `cycle_diff = current_quad_cycle - prev_quad_cycle`
  - `actual_cycle = cycle_diff * 4`
  - `difference = latency_per_hit - actual_cycle`
  - `Match = YES` when `abs(difference) < 0.01`, otherwise `NO`

- 6-4 Per-kernel comparison output:
  - `cycle_comparison_<kernel_name>.csv`
  - includes fields such as:
    - `Latency/Hitcount`, `QuadCycle`, `PrevQuadCycle`, `CycleDiff`, `ActualCycle`, `Match`, `Difference`

- 6-5 Aggregated outputs across kernels:
  - `total_cycle_summary.csv`
    - one row per kernel: total profiling latency, total assembly cycles, difference, row count.
  - `instruction_type_error_summary.csv`
    - aggregated error metrics grouped by instruction type (`v_add`, `s_load`, `buffer_load`, `ds_read`, etc.).

### Step 7 - Remove temporary `extracted_metrics_*` files
- Purpose: keep only final reports.
- Action:
  - delete `<output_dir>/extracted_metrics_*.csv`.
- Note:
  - this cleanup is always executed.

### Step 8 - Optional cleanup of raw rocprof outputs
- Purpose: remove raw `stats`/UI output directories when only summaries are needed.
- Enabled by:
  - `--clean-stats`
- Action:
  - delete `<output_dir>/stats_ui*.csv`
  - delete `<output_dir>/ui_output*` directories
- If disabled:
  - script prints skip message and keeps raw profiling outputs.

---

## Main Output Files

- `cycle_comparison_<kernel_name>.csv`
  - per-instruction comparison between profiling and asm-derived cycles.
- `total_cycle_summary.csv`
  - total cycle comparison per kernel.
- `instruction_type_error_summary.csv`
  - error statistics grouped by instruction type.
- `extracted_metrics_<kernel_name>.csv` (intermediate; removed in Step 7)
  - filtered loop-range metrics extracted from stats CSV.

---

## Notes

- GPU index is auto-detected from YAML `Device:`; defaults to `0` if missing.
- Duplicate dispatch CSVs pointing to the same `.s` kernel are processed only once.
- Extraction range is fixed to:
  - start: `label_LoopBeginL`
  - end: last `s_cbranch_scc0 label_LoopBeginL`
- Rows without `<This is N-cycle>` annotation are marked `NO_ANNOTATION` and not treated as matched cycle comparisons.
