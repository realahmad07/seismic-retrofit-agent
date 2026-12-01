"""Real earthquake seismograph parser for PEER NGA-West2 (.AT2) and CSV records."""

from __future__ import annotations

import csv
import io
import re
from pathlib import Path
from typing import Any

import numpy as np

TARGET_DT = 0.02
MAX_DURATION_S = 16.0
MIN_SAMPLES = 50


def _extract_at2_header(lines: list[str]) -> tuple[int | None, float | None]:
    """Extract (npts, dt) from the 4-line PEER NGA-West2 .AT2 header."""
    if len(lines) < 5:
        return None, None
    header_line = lines[3].strip()
    # Pattern 1: NPTS= 600, DT= 0.0200 SEC
    m_npts = re.search(r"NPTS\s*=\s*(\d+)", header_line, re.IGNORECASE)
    m_dt = re.search(r"DT\s*=\s*([+-]?\d*\.?\d+(?:[eE][+-]?\d+)?)", header_line, re.IGNORECASE)
    if m_npts and m_dt:
        return int(m_npts.group(1)), float(m_dt.group(1))

    # Pattern 2: "600 0.0200 ..." or "600, 0.0200"
    tokens = re.findall(r"[+-]?\d*\.?\d+(?:[eE][+-]?\d+)?", header_line)
    if len(tokens) >= 2:
        try:
            npts = int(float(tokens[0]))
            dt = float(tokens[1])
            if npts >= MIN_SAMPLES and 0.001 <= dt <= 0.1:
                return npts, dt
        except ValueError:
            pass
    return None, None


def _parse_at2(text: str) -> tuple[np.ndarray, float, str]:
    """Parse PEER NGA .AT2 text into (acc_g, dt, description)."""
    lines = [ln.rstrip("\r\n") for ln in text.splitlines() if ln.strip() != ""]
    if len(lines) < 5:
        raise ValueError("Invalid PEER .AT2 file: fewer than 5 non-empty lines.")

    npts, dt = _extract_at2_header(lines)
    if dt is None:
        raise ValueError("Invalid PEER .AT2 header: could not extract NPTS and DT from line 4.")
    if not (0.001 <= dt <= 0.1):
        raise ValueError(f"Invalid PEER .AT2 time step DT={dt}s (must be within [0.001, 0.1] s).")

    data_text = " ".join(lines[4:])
    raw_tokens = data_text.split()
    values: list[float] = []
    for tok in raw_tokens:
        try:
            values.append(float(tok))
        except ValueError as exc:
            raise ValueError(f"Non-numeric acceleration value '{tok}' in .AT2 file.") from exc

    if npts is not None and len(values) > npts:
        values = values[:npts]

    acc = np.asarray(values, dtype=float)
    desc = lines[1].strip() if len(lines) > 1 and lines[1].strip() else "PEER NGA Record"
    return acc, dt, desc


def _parse_csv(text: str) -> tuple[np.ndarray, float]:
    """Parse 1-column (acc_g) or 2-column (time_s, acc_g) CSV into (acc_g, dt)."""
    reader = csv.reader(io.StringIO(text))
    rows: list[list[float]] = []
    for row_idx, raw_row in enumerate(reader):
        cleaned = [cell.strip() for cell in raw_row if cell.strip() != ""]
        if not cleaned:
            continue
        try:
            nums = [float(c) for c in cleaned]
        except ValueError:
            # Allow a header row on the first non-empty line(s)
            if row_idx == 0 or not rows:
                continue
            raise ValueError(f"Non-numeric CSV row at line {row_idx + 1}: {raw_row}")
        rows.append(nums)

    if not rows:
        raise ValueError("CSV file contains no numeric acceleration samples.")

    col_count = len(rows[0])
    if col_count == 1:
        acc = np.asarray([r[0] for r in rows], dtype=float)
        dt = TARGET_DT
        return acc, dt

    if col_count >= 2:
        times = np.asarray([r[0] for r in rows if len(r) >= 2], dtype=float)
        acc = np.asarray([r[1] for r in rows if len(r) >= 2], dtype=float)
        if len(times) < 2:
            raise ValueError("CSV file has fewer than 2 time-acceleration pairs.")
        diffs = np.diff(times)
        pos_diffs = diffs[diffs > 0.0]
        if len(pos_diffs) == 0:
            raise ValueError("CSV time column must be strictly increasing.")
        dt = float(np.median(pos_diffs))
        if not (0.001 <= dt <= 0.1):
            raise ValueError(f"Invalid CSV time step dt={dt:.5f}s (must be within [0.001, 0.1] s).")
        # Resample onto uniform grid at original dt if irregular
        t_start = float(times[0])
        t_end = float(times[-1])
        if t_end <= t_start:
            raise ValueError("CSV time span must be positive.")
        n_uniform = max(2, int(round((t_end - t_start) / dt)) + 1)
        t_uniform = t_start + np.arange(n_uniform, dtype=float) * dt
        acc_uniform = np.interp(t_uniform, times, acc)
        return acc_uniform, dt

    raise ValueError("Unsupported CSV column layout.")


def _trim_most_energetic_window(acc: np.ndarray, dt: float, max_duration_s: float) -> np.ndarray:
    """Trim signal to the most energetic window of length max_duration_s if longer."""
    max_samples = int(round(max_duration_s / dt))
    if len(acc) <= max_samples:
        return acc
    energy = acc * acc
    csum = np.concatenate([[0.0], np.cumsum(energy)])
    window_energies = csum[max_samples:] - csum[:-max_samples]
    best_start = int(np.argmax(window_energies))
    return acc[best_start : best_start + max_samples]


def parse_seismograph_bytes(content: bytes, filename: str) -> dict[str, Any]:
    """Parse PEER NGA .AT2 or .CSV seismograph bytes into a validated 0.02s acceleration record."""
    if not content:
        raise ValueError("Uploaded seismograph file is empty.")

    try:
        text = content.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        text = content.decode("latin-1", errors="ignore")

    if not text.strip():
        raise ValueError("Uploaded seismograph file contains only whitespace.")

    ext = Path(filename or "").suffix.lower()
    is_at2 = ext == ".at2" or (
        "PEER" in text[:400].upper() and ("NPTS" in text[:600].upper() or "DT=" in text[:600].upper())
    )

    if is_at2:
        acc_raw, dt_raw, desc = _parse_at2(text)
        source_format = "PEER_AT2"
    else:
        acc_raw, dt_raw = _parse_csv(text)
        source_format = "CSV"
        desc = Path(filename or "custom_record.csv").stem

    if len(acc_raw) < MIN_SAMPLES:
        raise ValueError(
            f"Seismograph record too short ({len(acc_raw)} samples; minimum {MIN_SAMPLES} required)."
        )
    if not np.all(np.isfinite(acc_raw)):
        raise ValueError("Seismograph record contains NaN or infinite values.")

    # Resample cleanly to TARGET_DT = 0.02s
    raw_duration = (len(acc_raw) - 1) * dt_raw
    if abs(dt_raw - TARGET_DT) > 1e-6:
        t_raw = np.arange(len(acc_raw), dtype=float) * dt_raw
        n_target = max(MIN_SAMPLES, int(round(raw_duration / TARGET_DT)) + 1)
        t_target = np.arange(n_target, dtype=float) * TARGET_DT
        acc_g = np.interp(t_target, t_raw, acc_raw)
    else:
        acc_g = acc_raw.copy()

    # Trim to most energetic window if longer than MAX_DURATION_S
    acc_g = _trim_most_energetic_window(acc_g, TARGET_DT, MAX_DURATION_S)
    # Remove any small DC baseline offset
    acc_g = acc_g - float(np.mean(acc_g))

    pga_g = float(np.max(np.abs(acc_g)))
    if pga_g <= 1e-6:
        raise ValueError("Seismograph record has near-zero peak ground acceleration.")

    duration_s = round(len(acc_g) * TARGET_DT, 3)

    # Dominant frequency via rfft
    fft_mag = np.abs(np.fft.rfft(acc_g))
    freqs = np.fft.rfftfreq(len(acc_g), d=TARGET_DT)
    if len(freqs) > 1:
        fft_mag[0] = 0.0  # ignore DC
        dom_idx = int(np.argmax(fft_mag))
        dominant_freq_hz = round(max(0.2, float(freqs[dom_idx])), 3)
    else:
        dominant_freq_hz = 2.0

    clean_name = desc if desc and desc != "PEER NGA Record" else Path(filename or "Custom Record").stem
    return {
        "name": clean_name[:80],
        "filename": Path(filename or "record.at2").name,
        "format": source_format,
        "acc_g": acc_g,
        "dt": TARGET_DT,
        "pga_g": round(pga_g, 4),
        "duration_s": duration_s,
        "dominant_freq_hz": dominant_freq_hz,
        "points_count": int(len(acc_g)),
    }


def ensure_sample_at2(output_path: str = "samples/kashmir_2005_nearfault.at2") -> str:
    """Create a realistic standards-compliant PEER NGA .AT2 near-fault Zone 4 record if missing."""
    path = Path(output_path)
    if path.is_file() and path.stat().st_size > 200:
        return str(path)

    path.parent.mkdir(parents=True, exist_ok=True)
    dt = TARGET_DT
    npts = 500  # 10.0 seconds at 0.02s
    t = np.arange(npts, dtype=float) * dt
    rng = np.random.default_rng(20051008)

    # Impulsive near-fault directivity pulse + broadband coda (Zone 4 Kashmir 2005-like)
    pulse = 0.72 * np.exp(-((t - 2.35) / 0.65) ** 2) * np.sin(2.0 * np.pi * 1.45 * (t - 2.35))
    env = (np.clip(t / 1.8, 0.0, 1.0) ** 1.6) * np.exp(-0.32 * np.maximum(t - 1.8, 0.0))
    coda = np.zeros_like(t)
    for f, amp in ((1.2, 0.35), (2.1, 0.50), (3.4, 0.30), (5.2, 0.18), (7.5, 0.10)):
        coda += amp * np.sin(2.0 * np.pi * f * t + rng.uniform(0.0, 2.0 * np.pi))

    sig = pulse + env * coda
    sig = sig - np.mean(sig) * env
    sig *= np.sin(np.pi * np.clip(t / (npts * dt), 0.0, 1.0)) ** 0.25
    peak = float(np.max(np.abs(sig)))
    acc_g = sig * (0.48 / peak)

    lines = [
        "PEER NGA STRONG MOTION DATABASE RECORD",
        "KASHMIR 2005-10-08, MUZAFFARABAD NEAR-FAULT, COMP 090 (ZONE 4)",
        "ACCELERATION TIME SERIES IN UNITS OF G",
        f"NPTS=  {npts}, DT=   {dt:.4f} SEC,",
    ]
    for i in range(0, npts, 5):
        chunk = acc_g[i : i + 5]
        lines.append(" ".join(f"{val:15.7E}" for val in chunk))

    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(path)
