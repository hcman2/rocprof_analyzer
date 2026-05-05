#!/usr/bin/env python3
"""
Compare one assembly (.s) section and one profiling CSV file.

Flow:
1. Parse full instruction sequence from .s and CSV.
2. Block-match .s section into a contiguous interval in CSV.
3. Verify .s section instructions match the mapped CSV interval.
4. For asm lines with "<This is N-cycle>", pair with mapped CSV rows.
5. Run Step 6-style comparison and generate:
   - cycle_comparison_<kernel>.csv
   - total_cycle_summary.csv
   - instruction_type_error_summary.csv
"""

import argparse
import csv
import os
import re
import sys


def extract_instruction_name(instruction_str):
    """Extract first token from CSV Instruction field."""
    instruction_str = (instruction_str or "").strip().strip('"')
    parts = instruction_str.split()
    return sanitize_opcode_token(parts[0]) if parts else ""


def sanitize_opcode_token(opcode):
    """Remove trailing punctuation noise from opcode token."""
    return (opcode or "").rstrip(";,")


def normalize_instruction_op(instruction_name):
    """Normalize opcode by removing common encoding suffixes."""
    encoding_suffixes = ["_e32", "_e64", "_dpp", "_sdwa"]
    for suffix in encoding_suffixes:
        if instruction_name.endswith(suffix):
            return instruction_name[: -len(suffix)]
    return instruction_name


def extract_instruction_type(instruction_name):
    """Group opcode into instruction type used by summary report."""
    parts = instruction_name.split("_")

    if len(parts) >= 2:
        prefix = parts[0]
        operation = parts[1]

        if prefix == "ds" and operation in ["read", "write"]:
            return f"{prefix}_{operation}"
        if prefix == "buffer" and operation in ["load", "store"]:
            return f"{prefix}_{operation}"
        if prefix == "v" and operation == "mfma":
            return "v_mfma"
        if prefix in ["v", "s", "ds", "buffer"]:
            return f"{prefix}_{operation}"

    if instruction_name.startswith(("v_", "s_", "ds_", "buffer_")):
        return parts[0] if parts else instruction_name

    return instruction_name


def parse_cycle_from_line(line):
    """Parse '<This is N-cycle>' in asm comment."""
    match = re.search(r"<This is (\d+)-cycle>", line)
    return int(match.group(1)) if match else None


def parse_csv_rows(csv_file):
    """Load and normalize rows from CSV."""
    rows = []
    with open(csv_file, "r", newline="") as f:
        reader = csv.DictReader(f)
        required = {"Instruction", "Hitcount", "Latency"}
        missing = [c for c in required if c not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"CSV missing required columns: {', '.join(missing)}")

        for row_idx, row in enumerate(reader, start=1):
            inst_raw = extract_instruction_name(row.get("Instruction", ""))
            inst_norm = normalize_instruction_op(inst_raw)
            if not inst_norm:
                continue

            try:
                latency = float(row.get("Latency", "0") or 0.0)
            except ValueError:
                latency = 0.0

            try:
                hitcount = float(row.get("Hitcount", "0") or 0.0)
            except ValueError:
                hitcount = 0.0

            rows.append(
                {
                    "row_idx": row_idx,
                    "instruction_raw": inst_raw,
                    "instruction_norm": inst_norm,
                    "latency": latency,
                    "hitcount": hitcount,
                    "source": row.get("Source", ""),
                }
            )
    return rows


def is_asm_opcode_token(token):
    """Best-effort filter to keep real asm opcodes only."""
    if not token:
        return False
    if token.endswith(":"):
        return False
    if token.startswith("."):
        return False
    if token.startswith(("//", ";", "#", "/*", "*")):
        return False
    return True


def parse_asm_rows(asm_file):
    """Parse full asm instruction stream and annotated subset."""
    all_rows = []
    annotated_rows = []

    with open(asm_file, "r") as f:
        for line_num, line in enumerate(f, start=1):
            stripped = line.strip()
            if not stripped:
                continue

            opcode = sanitize_opcode_token(stripped.split()[0])
            if not is_asm_opcode_token(opcode):
                continue

            row = {
                "asm_idx": len(all_rows),
                "line_num": line_num,
                "instruction_raw": opcode,
                "instruction_norm": normalize_instruction_op(opcode),
            }
            all_rows.append(row)

            quad_cycle = parse_cycle_from_line(line)
            if quad_cycle is not None:
                annotated_rows.append(
                    {
                        **row,
                        "quad_cycle": quad_cycle,
                    }
                )

    return all_rows, annotated_rows


def build_matchable_asm_rows(asm_rows, asm_annotated_rows, csv_rows):
    """
    Build asm sequences used for matching.

    Rule:
    - If an asm opcode never appears in CSV, skip it for matching.
      (e.g. s_set_vgpr_msb present in .s but absent in .csv)
    """
    csv_vocab = {r["instruction_norm"] for r in csv_rows}

    filtered_rows = []
    asm_idx_to_match_idx = {}
    skipped_not_in_csv = 0

    for row in asm_rows:
        if row["instruction_norm"] not in csv_vocab:
            skipped_not_in_csv += 1
            continue
        match_idx = len(filtered_rows)
        asm_idx_to_match_idx[row["asm_idx"]] = match_idx
        filtered_rows.append({**row, "match_idx": match_idx})

    filtered_annotated_rows = []
    skipped_annotated_not_in_csv = 0
    for row in asm_annotated_rows:
        if row["asm_idx"] not in asm_idx_to_match_idx:
            skipped_annotated_not_in_csv += 1
            continue
        filtered_annotated_rows.append(
            {
                **row,
                "match_idx": asm_idx_to_match_idx[row["asm_idx"]],
            }
        )

    return (
        filtered_rows,
        filtered_annotated_rows,
        skipped_not_in_csv,
        skipped_annotated_not_in_csv,
    )


def find_subsequence_positions(big_seq, small_seq):
    """Return all start positions where small_seq appears in big_seq."""
    positions = []
    m = len(small_seq)
    if m == 0 or m > len(big_seq):
        return positions
    for i in range(len(big_seq) - m + 1):
        if big_seq[i : i + m] == small_seq:
            positions.append(i)
    return positions


def longest_prefix_match(csv_seq, asm_seq, start_idx):
    """Count how many ops match from csv[start_idx:] with asm_seq."""
    matched = 0
    while (
        matched < len(asm_seq)
        and start_idx + matched < len(csv_seq)
        and csv_seq[start_idx + matched] == asm_seq[matched]
    ):
        matched += 1
    return matched


def find_csv_interval_by_block_matching(csv_rows, asm_rows, anchor_size=24, min_block_size=6):
    """Locate asm section start in CSV by matching an opcode block near asm head."""
    csv_seq = [r["instruction_norm"] for r in csv_rows]
    asm_seq = [r["instruction_norm"] for r in asm_rows]

    if not csv_seq or not asm_seq:
        return None, "Empty instruction sequence detected."

    max_anchor = min(anchor_size, len(asm_seq))
    min_anchor = min(min_block_size, max_anchor)
    if min_anchor <= 0:
        return None, "Invalid block size constraints."

    for block_size in range(max_anchor, min_anchor - 1, -1):
        head_block = asm_seq[:block_size]
        candidates = find_subsequence_positions(csv_seq, head_block)
        if not candidates:
            continue

        # unique direct hit
        if len(candidates) == 1:
            return candidates[0], (
                f"Unique block match with block_size={block_size}, "
                f"csv_start_idx={candidates[0]}"
            )

        # disambiguate by longest full-prefix match
        scored = [(c, longest_prefix_match(csv_seq, asm_seq, c)) for c in candidates]
        scored.sort(key=lambda x: x[1], reverse=True)
        best_idx, best_score = scored[0]
        if best_score >= block_size:
            second_score = scored[1][1] if len(scored) > 1 else -1
            if best_score > second_score:
                return best_idx, (
                    f"Resolved multi-candidate match with block_size={block_size}, "
                    f"best_prefix_match={best_score}, csv_start_idx={best_idx}"
                )

    return None, (
        "Failed to block-match asm section into CSV. "
        "Try lowering --min-block-size or inspect instruction normalization."
    )


def verify_mapped_interval(csv_rows, seq_rows, csv_start_idx, label):
    """Verify seq_rows equals CSV interval at start index."""
    if csv_start_idx + len(seq_rows) > len(csv_rows):
        return False, (
            f"Mapped interval exceeds CSV length: start={csv_start_idx}, "
            f"{label}_len={len(seq_rows)}, csv_len={len(csv_rows)}"
        )

    mismatches = []
    for asm_off, asm_row in enumerate(seq_rows):
        csv_row = csv_rows[csv_start_idx + asm_off]
        if csv_row["instruction_norm"] != asm_row["instruction_norm"]:
            mismatches.append(
                {
                    "asm_offset": asm_off,
                    "csv_row_idx": csv_row["row_idx"],
                    "asm_line": asm_row["line_num"],
                    "csv_inst": csv_row["instruction_norm"],
                    "asm_inst": asm_row["instruction_norm"],
                }
            )
            if len(mismatches) >= 10:
                break

    if mismatches:
        details = "; ".join(
            [
                f"off={m['asm_offset']} csv_row={m['csv_row_idx']} asm_line={m['asm_line']} "
                f"csv={m['csv_inst']} asm={m['asm_inst']}"
                for m in mismatches
            ]
        )
        return False, f"{label} interval verification failed. First mismatches: {details}"

    csv_start_row = csv_rows[csv_start_idx]["row_idx"]
    csv_end_row = csv_rows[csv_start_idx + len(seq_rows) - 1]["row_idx"]
    return True, (
        f"{label} interval verification passed. "
        f"Mapped CSV rows: {csv_start_row}..{csv_end_row} "
        f"(0-based start_idx={csv_start_idx})"
    )


def build_annotated_pairs(csv_rows, asm_annotated_rows, csv_start_idx, asm_base_idx=0):
    """Map annotated asm rows to corresponding CSV rows using matched interval."""
    pairs = []
    for asm_row in asm_annotated_rows:
        if "match_idx" in asm_row:
            csv_idx = csv_start_idx + (asm_row["match_idx"] - asm_base_idx)
        else:
            csv_idx = csv_start_idx + (asm_row["asm_idx"] - asm_base_idx)
        if csv_idx < 0 or csv_idx >= len(csv_rows):
            return None, (
                f"Annotated row out of CSV range: asm_idx={asm_row['asm_idx']}, "
                f"csv_idx={csv_idx}"
            )

        csv_row = csv_rows[csv_idx]
        if csv_row["instruction_norm"] != asm_row["instruction_norm"]:
            return None, (
                "Annotated mapping mismatch at "
                f"asm_line={asm_row['line_num']} csv_row={csv_row['row_idx']} "
                f"csv={csv_row['instruction_norm']} asm={asm_row['instruction_norm']}"
            )

        pairs.append(
            {
                "csv": csv_row,
                "asm": asm_row,
            }
        )

    return pairs, f"Built {len(pairs)} annotated instruction pairs."


def compare_and_write_outputs(pairs, asm_file, output_dir):
    """Run Step 6-style comparison and write all output files."""
    os.makedirs(output_dir, exist_ok=True)

    kernel_name = os.path.splitext(os.path.basename(asm_file))[0]
    comparison_file = os.path.join(output_dir, f"cycle_comparison_{kernel_name}.csv")
    total_summary_file = os.path.join(output_dir, "total_cycle_summary.csv")
    inst_type_file = os.path.join(output_dir, "instruction_type_error_summary.csv")

    comparison_results = []
    instruction_type_stats = {}
    total_profiling_latency = 0.0
    total_assembly_cycle = 0
    prev_quad_cycle = 0

    for pair_idx, pair in enumerate(pairs, start=1):
        csv_row = pair["csv"]
        asm_row = pair["asm"]
        hitcount = csv_row["hitcount"]
        latency = csv_row["latency"]
        latency_per_hit = latency / hitcount if hitcount > 0 else 0.0

        cycle_diff = asm_row["quad_cycle"] - prev_quad_cycle
        actual_cycle = cycle_diff * 4
        difference = latency_per_hit - actual_cycle
        match = "YES" if abs(difference) < 0.01 else "NO"

        source = csv_row["source"] or f"{asm_file}:{asm_row['line_num']}"
        instruction = csv_row["instruction_raw"] or asm_row["instruction_raw"]

        comparison_results.append(
            {
                "Row": pair_idx,
                "Instruction": instruction,
                "Source": source,
                "Hitcount": f"{hitcount:.0f}" if float(hitcount).is_integer() else f"{hitcount}",
                "Latency": f"{latency}",
                "Latency/Hitcount": f"{latency_per_hit:.2f}",
                "QuadCycle": asm_row["quad_cycle"],
                "PrevQuadCycle": prev_quad_cycle,
                "CycleDiff": cycle_diff,
                "ActualCycle": actual_cycle,
                "Match": match,
                "Difference": f"{difference:.2f}",
                "AsmLine": asm_row["line_num"],
            }
        )

        inst_type = extract_instruction_type(csv_row["instruction_norm"])
        if inst_type not in instruction_type_stats:
            instruction_type_stats[inst_type] = {
                "count": 0,
                "total_diff": 0.0,
                "total_profiling": 0.0,
                "total_assembly": 0,
                "abs_total_diff": 0.0,
            }
        instruction_type_stats[inst_type]["count"] += 1
        instruction_type_stats[inst_type]["total_diff"] += difference
        instruction_type_stats[inst_type]["abs_total_diff"] += abs(difference)
        instruction_type_stats[inst_type]["total_profiling"] += latency_per_hit
        instruction_type_stats[inst_type]["total_assembly"] += actual_cycle

        total_profiling_latency += latency_per_hit
        total_assembly_cycle += actual_cycle
        prev_quad_cycle = asm_row["quad_cycle"]

    with open(comparison_file, "w", newline="") as f:
        fieldnames = [
            "Row",
            "Instruction",
            "Source",
            "Hitcount",
            "Latency",
            "Latency/Hitcount",
            "QuadCycle",
            "PrevQuadCycle",
            "CycleDiff",
            "ActualCycle",
            "Match",
            "Difference",
            "AsmLine",
        ]
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(comparison_results)

    with open(total_summary_file, "w", newline="") as f:
        fieldnames = [
            "Kernel",
            "Total_Profiling_Latency",
            "Total_Assembly_Cycle",
            "Difference",
            "Total_Rows",
        ]
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerow(
            {
                "Kernel": os.path.basename(asm_file),
                "Total_Profiling_Latency": f"{total_profiling_latency:.2f}",
                "Total_Assembly_Cycle": total_assembly_cycle,
                "Difference": f"{(total_profiling_latency - total_assembly_cycle):.2f}",
                "Total_Rows": len(comparison_results),
            }
        )

    inst_type_rows = []
    for inst_type, stats in sorted(instruction_type_stats.items()):
        count = stats["count"]
        avg_diff = stats["total_diff"] / count if count else 0.0
        avg_abs_diff = stats["abs_total_diff"] / count if count else 0.0
        avg_profiling = stats["total_profiling"] / count if count else 0.0
        avg_assembly = stats["total_assembly"] / count if count else 0.0

        inst_type_rows.append(
            {
                "Instruction_Type": inst_type,
                "Count": count,
                "Total_Profiling_Latency": f"{stats['total_profiling']:.2f}",
                "Total_Assembly_Cycle": stats["total_assembly"],
                "Total_Difference": f"{stats['total_diff']:.2f}",
                "Total_Abs_Difference": f"{stats['abs_total_diff']:.2f}",
                "Avg_Profiling_Latency": f"{avg_profiling:.2f}",
                "Avg_Assembly_Cycle": f"{avg_assembly:.2f}",
                "Avg_Difference": f"{avg_diff:.2f}",
                "Avg_Abs_Difference": f"{avg_abs_diff:.2f}",
            }
        )

    with open(inst_type_file, "w", newline="") as f:
        fieldnames = [
            "Instruction_Type",
            "Count",
            "Total_Profiling_Latency",
            "Total_Assembly_Cycle",
            "Total_Difference",
            "Total_Abs_Difference",
            "Avg_Profiling_Latency",
            "Avg_Assembly_Cycle",
            "Avg_Difference",
            "Avg_Abs_Difference",
        ]
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(inst_type_rows)

    matches = sum(1 for r in comparison_results if r["Match"] == "YES")
    mismatches = sum(1 for r in comparison_results if r["Match"] == "NO")

    print("\nComparison complete.")
    print(f"  Total rows: {len(comparison_results)}")
    print(f"  Matches: {matches}")
    print(f"  Mismatches: {mismatches}")
    print(f"  Total Profiling Latency: {total_profiling_latency:.2f}")
    print(f"  Total Assembly Cycle: {total_assembly_cycle}")
    print(f"  Difference: {total_profiling_latency - total_assembly_cycle:.2f}")
    print("\nOutput files:")
    print(f"  - {comparison_file}")
    print(f"  - {total_summary_file}")
    print(f"  - {inst_type_file}")


def main():
    parser = argparse.ArgumentParser(
        description=(
            "Compare one .s file and one CSV file. "
            "First verify instruction sequence match, then run Step 6-style analysis."
        )
    )
    parser.add_argument("asm_file", help="Input assembly file (.s)")
    parser.add_argument("csv_file", help="Input CSV file")
    parser.add_argument(
        "--output-dir",
        default="pair_analysis_output",
        help="Output directory for generated reports (default: pair_analysis_output)",
    )
    parser.add_argument(
        "--anchor-size",
        type=int,
        default=24,
        help="Initial block size used to match asm start in CSV (default: 24)",
    )
    parser.add_argument(
        "--min-block-size",
        type=int,
        default=6,
        help="Smallest block size fallback for matching (default: 6)",
    )
    args = parser.parse_args()

    if not os.path.isfile(args.asm_file):
        print(f"Error: asm file not found: {args.asm_file}")
        sys.exit(1)
    if not os.path.isfile(args.csv_file):
        print(f"Error: csv file not found: {args.csv_file}")
        sys.exit(1)

    print("Configuration:")
    print(f"  asm_file: {args.asm_file}")
    print(f"  csv_file: {args.csv_file}")
    print(f"  output_dir: {args.output_dir}")
    print(f"  anchor_size: {args.anchor_size}")
    print(f"  min_block_size: {args.min_block_size}")

    print("\nStep A: Parse input files")
    csv_rows = parse_csv_rows(args.csv_file)
    asm_rows, asm_annotated_rows = parse_asm_rows(args.asm_file)
    print(f"  Parsed CSV instruction rows: {len(csv_rows)}")
    print(f"  Parsed ASM instruction rows: {len(asm_rows)}")
    print(f"  Parsed ASM annotated rows: {len(asm_annotated_rows)}")

    if not csv_rows:
        print("Error: No valid instruction rows found in CSV.")
        sys.exit(1)
    if not asm_rows:
        print("Error: No valid instruction rows found in asm file.")
        sys.exit(1)
    if not asm_annotated_rows:
        print("Error: No '<This is N-cycle>' annotated instruction found in asm file.")
        sys.exit(1)

    print("\nStep B: Build matchable asm sequence (skip opcodes missing in CSV)")
    (
        matchable_asm_rows,
        matchable_annotated_rows,
        skipped_not_in_csv,
        skipped_annotated_not_in_csv,
    ) = build_matchable_asm_rows(asm_rows, asm_annotated_rows, csv_rows)
    print(f"  Matchable ASM rows: {len(matchable_asm_rows)}")
    print(f"  Matchable ASM annotated rows: {len(matchable_annotated_rows)}")
    print(f"  Skipped ASM rows not present in CSV: {skipped_not_in_csv}")
    print(f"  Skipped ASM annotated rows not present in CSV: {skipped_annotated_not_in_csv}")

    if not matchable_asm_rows:
        print("Error: No matchable asm rows left after skipping non-CSV opcodes.")
        sys.exit(1)
    if not matchable_annotated_rows:
        print("Error: No matchable annotated asm rows left after skipping non-CSV opcodes.")
        sys.exit(1)

    print("\nStep C: Block-match asm section into CSV interval")
    csv_start_idx, message = find_csv_interval_by_block_matching(
        csv_rows,
        matchable_asm_rows,
        anchor_size=args.anchor_size,
        min_block_size=args.min_block_size,
    )
    match_mode = "full_asm"
    print(f"  [full_asm_filtered] {message}")
    if csv_start_idx is None:
        print("  full_asm_filtered block match failed, fallback to annotated_asm_filtered sequence.")
        csv_start_idx, message = find_csv_interval_by_block_matching(
            csv_rows,
            matchable_annotated_rows,
            anchor_size=args.anchor_size,
            min_block_size=args.min_block_size,
        )
        print(f"  [annotated_asm_filtered] {message}")
        if csv_start_idx is None:
            print("Stop because section block matching failed for both full and annotated asm.")
            sys.exit(1)
        match_mode = "annotated_asm"

    print("\nStep D: Verify mapped interval equality")
    if match_mode == "full_asm":
        matched, message = verify_mapped_interval(
            csv_rows, matchable_asm_rows, csv_start_idx, "full_asm_filtered"
        )
    else:
        matched, message = verify_mapped_interval(
            csv_rows, matchable_annotated_rows, csv_start_idx, "annotated_asm_filtered"
        )
    print(f"  {message}")
    if not matched:
        print("Stop because mapped interval verification failed.")
        sys.exit(1)

    print("\nStep E: Build one-to-one pairs for annotated asm instructions")
    asm_base_idx = 0
    if match_mode == "full_asm":
        asm_base_idx = 0
    else:
        # In annotated_asm mode, csv_start_idx aligns to first annotated instruction.
        asm_base_idx = matchable_annotated_rows[0]["match_idx"]

    pairs, message = build_annotated_pairs(
        csv_rows,
        matchable_annotated_rows,
        csv_start_idx,
        asm_base_idx=asm_base_idx,
    )
    print(f"  {message}")
    if pairs is None or not pairs:
        print("Stop because no valid annotated pairs were built.")
        sys.exit(1)

    first_pair = pairs[0]
    print(
        "  First mapped row: "
        f"asm_line={first_pair['asm']['line_num']} -> csv_row={first_pair['csv']['row_idx']} "
        f"({first_pair['csv']['instruction_norm']})"
    )

    print("\nStep F: Run Step 6-style comparison and summaries")
    compare_and_write_outputs(pairs, args.asm_file, args.output_dir)

    print("\nDone.")


if __name__ == "__main__":
    main()
