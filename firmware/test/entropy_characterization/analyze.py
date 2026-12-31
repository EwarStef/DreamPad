from __future__ import annotations

import argparse
import math
import re
import time


RESULT = re.compile(
    r"ENTROPY TEST RESULT bytes=(\d+) ones=(\d+) runs=(\d+) "
    r"windows=(\d+) max_window_us=(\d+) adc_raw=(\d+) wifi=started_stopped"
)


def diagnostic_p_values(bits: int, ones: int, runs: int) -> tuple[float, float | None]:
    if bits < 2 or not 0 <= ones <= bits:
        raise ValueError("Invalid bit counts")
    zeros = bits - ones
    min_runs = 2 if ones and zeros else 1
    max_runs = min(bits, 2 * min(ones, zeros) + 1)
    if not min_runs <= runs <= max_runs:
        raise ValueError("Invalid run count")
    frequency = math.erfc(abs(2 * ones - bits) / math.sqrt(2 * bits))
    fraction = ones / bits
    if abs(fraction - 0.5) >= 2 / math.sqrt(bits):
        return frequency, None
    expected_runs = 2 * bits * fraction * (1 - fraction)
    run_probability = math.erfc(
        abs(runs - expected_runs) / (2 * math.sqrt(2 * bits) * fraction * (1 - fraction))
    )
    return frequency, run_probability


def main() -> None:
    import serial

    parser = argparse.ArgumentParser(description="Analyze test-only ESP32-S3 RNG output counts")
    parser.add_argument("--port", required=True)
    parser.add_argument("--timeout", type=float, default=120)
    args = parser.parse_args()
    if args.timeout <= 0:
        raise ValueError("Timeout must be positive")

    port = serial.Serial(port=None, baudrate=115200, timeout=1)
    port.dtr = False
    port.rts = False
    port.port = args.port
    with port:
        deadline = time.monotonic() + args.timeout
        while time.monotonic() < deadline:
            line = port.readline().decode("ascii", errors="replace").strip()
            if line.startswith("ENTROPY TEST FAIL"):
                raise RuntimeError(line)
            match = RESULT.fullmatch(line)
            if match:
                break
        else:
            raise TimeoutError("No complete entropy test result received")

    byte_count, ones, runs, windows, max_window_us, adc_raw = map(int, match.groups())
    if byte_count != 1048576 or windows != 32 or not 0 <= adc_raw <= 4095:
        raise RuntimeError("Unexpected device result")
    frequency, run_probability = diagnostic_p_values(byte_count * 8, ones, runs)
    print(f"bytes={byte_count} ones={ones} runs={runs} windows={windows} max_window_us={max_window_us}")
    print(f"frequency_p={frequency:.6g} runs_p={run_probability if run_probability is not None else 'unavailable'}")
    print(f"ADC1 channel 5 read={adc_raw}; Wi-Fi station started and stopped after entropy windows")
    print("Diagnostic only: not an entropy estimate, source certification, or proof of ADC/RF exclusivity.")
    if frequency < 0.01 or run_probability is None or run_probability < 0.01:
        raise RuntimeError("One or more diagnostic statistical checks failed")


if __name__ == "__main__":
    main()
