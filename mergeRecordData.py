import csv
import glob
import os
from datetime import datetime, timedelta
from collections import defaultdict

# =========================================================================
# CONFIGURATION
# =========================================================================
INPUT_FOLDER = "./backup"            # Folder containing CSV files
OUTPUT_FILE = "merged_10min_data.csv"  

# Start date and time (Format: DD.MM.YYYY HH:MM)
# All measurements before this timestamp are ignored.
START_TIME_STR = "15.11.2026 12:00"

# Use "," for standard
CSV_DELIMITER = ","

# Expected columns from the Adalogger
VALUE_COLUMNS = [
    "DHT_Temp_C",
    "DHT_Humidity",
    "BMP_Temp_C",
    "BMP_Pressure_hPa",
    "BMP_Altitude_m",
    "Light_Lux",
    "Battery_V",
]

# Decimal precision per column for the output
DECIMALS = {
    "Battery_V": 2,
}


def round_to_nearest_10min(dt: datetime) -> datetime:
    shifted = dt + timedelta(minutes=5)
    floored_minute = (shifted.minute // 10) * 10
    return shifted.replace(minute=floored_minute, second=0, microsecond=0)


def parse_timestamp(ts_str: str):
    ts_str = ts_str.strip()
    for fmt in ("%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M"):
        try:
            return datetime.strptime(ts_str, fmt)
        except ValueError:
            continue
    return None


def print_progress(current: int, total: int, prefix: str = "Progress"):
    """Prints a simple single-line progress bar in the console."""
    if total == 0:
        return
    percent = (current / total) * 100
    bar_len = 30
    filled = int(bar_len * current // total)
    bar = "#" * filled + "-" * (bar_len - filled)
    print(f"\r{prefix}: [{bar}] {percent:5.1f}% ({current}/{total})", end="", flush=True)
    if current == total:
        print()


def main():
    start_dt = parse_timestamp(START_TIME_STR)
    if start_dt is None:
        print(f"[ERROR] Invalid START_TIME_STR format: '{START_TIME_STR}'. Use 'DD.MM.YYYY HH:MM'.")
        return

    grid_start_dt = round_to_nearest_10min(start_dt)
    print(f"[INFO] Start filter : {start_dt.strftime('%d.%m.%Y %H:%M:%S')}")
    print(f"[INFO] First 10m bin: {grid_start_dt.strftime('%d.%m.%Y %H:%M:%S')}")

    output_abs_path = os.path.abspath(OUTPUT_FILE)
    csv_files = []
    for root, _, files in os.walk(INPUT_FOLDER):
        for filename in files:
            if filename.lower().endswith(".csv"):
                full_path = os.path.join(root, filename)
                if os.path.abspath(full_path) != output_abs_path:
                    csv_files.append(full_path)
    csv_files.sort()

    bins = defaultdict(lambda: defaultdict(list))
    seen_timestamps = set()
    total_rows = 0
    valid_rows = 0
    skipped_before_start = 0
    duplicates_skipped = 0
    bad_rows_skipped = 0
    latest_bin_dt = None

    print("\n--- Per-File Summary ---")
    for filepath in csv_files:
        file_valid = 0
        file_bad = 0
        file_before_start = 0
        file_first_dt = None
        file_last_dt = None

        try:
            with open(filepath, mode="r", encoding="utf-8-sig", errors="replace") as f:
                clean_lines = [line.replace("\x00", "") for line in f if line.replace("\x00", "").strip()]

            if not clean_lines:
                print(f"[EMPTY] {filepath}")
                continue

            # Auto-detect delimiter from first line
            first_line = clean_lines[0]
            delim = ";" if first_line.count(";") > first_line.count(",") else ","

            reader = csv.reader(clean_lines, delimiter=delim)

            for row_idx, cols in enumerate(reader):
                # Skip header row if present
                if row_idx == 0 and cols and cols[0].strip().lower() == "timestamp":
                    continue

                total_rows += 1
                try:
                    if len(cols) >= 11 and "." in cols[0] and ":" not in cols[0]:
                        ts_raw = f"{cols[0].strip()} {int(cols[1]):02d}:{int(cols[2]):02d}:{int(cols[3]):02d}"
                        value_cells = cols[4:11]
                    elif len(cols) >= 8:
                        ts_raw = cols[0].strip()
                        value_cells = cols[1:8]
                    else:
                        bad_rows_skipped += 1
                        file_bad += 1
                        continue

                    dt = parse_timestamp(ts_raw)
                    if dt is None:
                        bad_rows_skipped += 1
                        file_bad += 1
                        continue

                    if dt < start_dt:
                        skipped_before_start += 1
                        file_before_start += 1
                        continue

                    if dt in seen_timestamps:
                        duplicates_skipped += 1
                        continue
                    seen_timestamps.add(dt)

                    bin_dt = round_to_nearest_10min(dt)
                    if bin_dt < grid_start_dt:
                        continue

                    valid_rows += 1
                    file_valid += 1
                    if file_first_dt is None or dt < file_first_dt:
                        file_first_dt = dt
                    if file_last_dt is None or dt > file_last_dt:
                        file_last_dt = dt
                    if latest_bin_dt is None or bin_dt > latest_bin_dt:
                        latest_bin_dt = bin_dt

                    for col_name, raw_val in zip(VALUE_COLUMNS, value_cells):
                        raw_val = raw_val.strip()
                        if raw_val != "":
                            try:
                                bins[bin_dt][col_name].append(float(raw_val))
                            except ValueError:
                                pass
                except Exception:
                    bad_rows_skipped += 1
                    file_bad += 1
                    continue

            range_str = (
                f"{file_first_dt.strftime('%d.%m %H:%M')} -> {file_last_dt.strftime('%d.%m %H:%M')}"
                if file_first_dt else "NO VALID DATA"
            )
            print(f"[FILE] {os.path.basename(filepath)} | Valid: {file_valid} | <Start: {file_before_start} | Bad: {file_bad} | Range: {range_str}")

        except Exception as e:
            print(f"[WARN] Could not read '{filepath}': {e}")

    print("------------------------")
    print(f"[INFO] Rows scanned : {total_rows}")
    print(f"[INFO] Valid rows   : {valid_rows} (Skipped < start: {skipped_before_start}, Duplicates: {duplicates_skipped}, Bad/Empty: {bad_rows_skipped})")

    if latest_bin_dt is None:
        print("[ERROR] No data found after the configured start time.")
        return

    # 4. Generate complete 10-minute timeline and write output CSV
    total_slots = int(((latest_bin_dt - grid_start_dt).total_seconds() // 600) + 1)
    print(f"[INFO] Writing {total_slots} ten-minute slots to '{OUTPUT_FILE}'...")

    empty_slots = 0
    with open(OUTPUT_FILE, mode="w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f, delimiter=CSV_DELIMITER)
        writer.writerow(["Timestamp"] + VALUE_COLUMNS)

        current_dt = grid_start_dt
        for i in range(1, total_slots + 1):
            ts_formatted = current_dt.strftime("%d.%m.%Y %H:%M")

            if current_dt in bins:
                row_out = [ts_formatted]
                for col in VALUE_COLUMNS:
                    vals = bins[current_dt].get(col, [])
                    if vals:
                        avg = sum(vals) / len(vals)
                        precision = DECIMALS.get(col, 1)
                        row_out.append(f"{avg:.{precision}f}")
                    else:
                        row_out.append("")
                writer.writerow(row_out)
            else:
                empty_slots += 1
                writer.writerow([ts_formatted] + [""] * len(VALUE_COLUMNS))

            if i % 50 == 0 or i == total_slots:
                print_progress(i, total_slots, prefix="Writing CSV  ")

            current_dt += timedelta(minutes=10)

    print(f"[DONE] Saved '{OUTPUT_FILE}' successfully!")
    print(f"       Range       : {grid_start_dt.strftime('%d.%m.%Y %H:%M')} -> {latest_bin_dt.strftime('%d.%m.%Y %H:%M')}")
    print(f"       Filled slots: {total_slots - empty_slots} | Empty slots: {empty_slots}")


if __name__ == "__main__":
    main()