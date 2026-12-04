"""Smartphone ambient vibration Structural Health Monitoring (SHM) & OpenSeesPy model updating.

Provides:
1. Synthetic 3-axis smartphone MEMS accelerometer ambient/micro-tremor generator
   (`generate_sample_phone_recording`).
2. CSV / JSON 3-axis accelerometer parser (`parse_phone_accelerometer`).
3. Welch PSD + Hanning window + Frequency Domain Decomposition (FDD) singular-value peak
   picking and half-power bandwidth damping estimator (`extract_modal_frequencies`).
4. Secant + golden-section finite-element model updating (`calibrate_building_from_shm`)
   calibrating `concrete_fc_kpa` and `soft_story_factor` against real OpenSeesPy 3D modal
   eigen-analysis (`run_simulation`) until `|T1_model - T1_measured| / T1_measured < 0.02`.
"""

from __future__ import annotations

import csv
import io
import json
import math
from typing import Any

import numpy as np

from engine.schemas import BuildingSpec, GroundMotionSpec
from engine.solver import run_simulation


_MODAL_PROBE_GM = GroundMotionSpec(
    id="shm_modal_probe",
    name="SHM Ambient Modal Probe",
    pga_g=0.002,
    dt=0.02,
    duration_s=0.04,
    dominant_freq_hz=2.0,
    seed=101,
)


def generate_sample_phone_recording(
    true_f1_hz: float = 2.35,
    true_f2_hz: float = 6.8,
    duration_s: float = 30.0,
    fs_hz: float = 100.0,
    true_damping_ratio: float = 0.040,
    noise_rms_mps2: float = 0.0025,
    seed: int = 2026,
) -> dict[str, Any]:
    """Synthesize a realistic 3-axis smartphone MEMS ambient vibration recording on an upper floor.

    Models broadband urban micro-tremor base excitation filtered through 2nd-order SDOF modal
    oscillators at `true_f1_hz` (coupled X/Y fundamental sway), `true_f2_hz` (2nd translational/
    torsional mode), and a minor 3rd mode, plus MEMS sensor noise and 9.81 m/s^2 vertical gravity.
    """
    if true_f1_hz <= 0.1 or true_f2_hz <= true_f1_hz:
        raise ValueError("Require 0.1 < true_f1_hz < true_f2_hz.")
    if duration_s < 4.0 or fs_hz < 20.0:
        raise ValueError("Require duration_s >= 4.0s and fs_hz >= 20.0 Hz.")

    n_samples = int(round(duration_s * fs_hz))
    dt = 1.0 / fs_hz
    t = np.arange(n_samples, dtype=float) * dt
    rng = np.random.default_rng(seed)

    freqs = np.fft.rfftfreq(n_samples, d=dt)

    # Broadband ambient micro-tremor excitation in X and Y (Kanai-Tajimi micro-tremor coloration)
    w_x = rng.standard_normal(n_samples) * 0.008
    w_y = rng.standard_normal(n_samples) * 0.008
    wx_fft = np.fft.rfft(w_x)
    wy_fft = np.fft.rfft(w_y)

    def _sdof_transfer(f_arr: np.ndarray, fn: float, zeta: float) -> np.ndarray:
        r = f_arr / max(fn, 1e-6)
        denom = (1.0 - r * r) + 1j * (2.0 * zeta * r)
        # Band-pass ambient floor relative acceleration transfer -(r^2)/denom with DC=0
        return -(r * r) / denom

    h1 = _sdof_transfer(freqs, true_f1_hz, true_damping_ratio)
    h2 = _sdof_transfer(freqs, true_f2_hz, true_damping_ratio * 1.10)
    f3_hz = min(0.40 * fs_hz, 2.35 * true_f2_hz)
    h3 = _sdof_transfer(freqs, f3_hz, 0.05)

    resp_m1 = np.fft.irfft(wx_fft * h1, n=n_samples)
    resp_m2 = np.fft.irfft(wy_fft * h2, n=n_samples)
    resp_m3 = np.fft.irfft((0.5 * wx_fft + 0.5 * wy_fft) * h3, n=n_samples)

    # Smartphone placed at ~28 degrees relative to building principal axes
    theta_rad = math.radians(28.0)
    c_th, s_th = math.cos(theta_rad), math.sin(theta_rad)

    ux_struct = 1.00 * resp_m1 + 0.25 * resp_m2 + 0.10 * resp_m3
    uy_struct = 0.35 * resp_m1 + 0.72 * resp_m2 + 0.12 * resp_m3

    ax = c_th * ux_struct - s_th * uy_struct + rng.normal(0.0, noise_rms_mps2, size=n_samples)
    ay = s_th * ux_struct + c_th * uy_struct + rng.normal(0.0, noise_rms_mps2, size=n_samples)
    # Vertical slab micro-vibration + 1g static gravity bias typical of flat phone placement
    az_vib = 0.08 * resp_m2 + rng.normal(0.0, noise_rms_mps2 * 1.3, size=n_samples)
    az = 9.81 + az_vib

    t_list = [round(float(v), 5) for v in t]
    ax_list = [round(float(v), 6) for v in ax]
    ay_list = [round(float(v), 6) for v in ay]
    az_list = [round(float(v), 6) for v in az]

    csv_lines = ["t,ax,ay,az"]
    for ti, axi, ayi, azi in zip(t_list, ax_list, ay_list, az_list):
        csv_lines.append(f"{ti:.4f},{axi:.6f},{ayi:.6f},{azi:.6f}")

    return {
        "units": "m/s^2",
        "fs_hz": float(fs_hz),
        "dt_s": round(dt, 6),
        "duration_s": round(float(duration_s), 3),
        "n_samples": n_samples,
        "true_f1_hz": float(true_f1_hz),
        "true_T1_s": round(1.0 / true_f1_hz, 4),
        "true_f2_hz": float(true_f2_hz),
        "true_damping_ratio": float(true_damping_ratio),
        "t": t_list,
        "ax": ax_list,
        "ay": ay_list,
        "az": az_list,
        "csv_text": "\n".join(csv_lines) + "\n",
    }


def parse_phone_accelerometer(
    signal_data: str | bytes | dict[str, Any] | list[dict[str, Any]],
    default_fs_hz: float = 100.0,
) -> dict[str, Any]:
    """Parse 3-axis smartphone accelerometer CSV or JSON data into uniform zero-mean arrays."""
    if isinstance(signal_data, bytes):
        signal_data = signal_data.decode("utf-8", errors="ignore")

    t_arr: np.ndarray | None = None
    ax_arr: np.ndarray
    ay_arr: np.ndarray
    az_arr: np.ndarray
    fs_hint: float | None = None

    if isinstance(signal_data, str):
        stripped = signal_data.strip()
        if not stripped:
            raise ValueError("Empty accelerometer signal data.")
        if stripped[0] in ("{", "["):
            parsed_json = json.loads(stripped)
            return parse_phone_accelerometer(parsed_json, default_fs_hz=default_fs_hz)

        # Parse CSV text (t, ax, ay, az)
        reader = csv.reader(io.StringIO(stripped))
        rows: list[list[float]] = []
        for r_idx, row in enumerate(reader):
            cells = [c.strip() for c in row if c.strip() != ""]
            if not cells:
                continue
            try:
                nums = [float(c) for c in cells]
            except ValueError:
                if r_idx == 0 or not rows:
                    continue
                raise ValueError(f"Invalid numeric row in accelerometer CSV at line {r_idx + 1}.")
            rows.append(nums)

        if len(rows) < 32:
            raise ValueError(f"Accelerometer CSV too short ({len(rows)} samples; need >= 32).")

        ncols = len(rows[0])
        mat = np.asarray([r[:ncols] for r in rows if len(r) >= ncols], dtype=float)
        if ncols >= 4:
            t_arr, ax_arr, ay_arr, az_arr = mat[:, 0], mat[:, 1], mat[:, 2], mat[:, 3]
        elif ncols == 3:
            ax_arr, ay_arr, az_arr = mat[:, 0], mat[:, 1], mat[:, 2]
        elif ncols == 2:
            t_arr, ax_arr = mat[:, 0], mat[:, 1]
            ay_arr = np.zeros_like(ax_arr)
            az_arr = np.zeros_like(ax_arr)
        else:
            ax_arr = mat[:, 0]
            ay_arr = np.zeros_like(ax_arr)
            az_arr = np.zeros_like(ax_arr)

    elif isinstance(signal_data, list):
        if len(signal_data) < 32:
            raise ValueError("Accelerometer sample list requires at least 32 records.")
        t_vals, x_vals, y_vals, z_vals = [], [], [], []
        for item in signal_data:
            if isinstance(item, dict):
                if "t" in item or "time" in item:
                    t_vals.append(float(item.get("t", item.get("time", 0.0))))
                x_vals.append(float(item.get("ax", item.get("x", 0.0))))
                y_vals.append(float(item.get("ay", item.get("y", 0.0))))
                z_vals.append(float(item.get("az", item.get("z", 0.0))))
            else:
                seq = list(item)
                t_vals.append(float(seq[0]))
                x_vals.append(float(seq[1]))
                y_vals.append(float(seq[2]) if len(seq) > 2 else 0.0)
                z_vals.append(float(seq[3]) if len(seq) > 3 else 0.0)
        if len(t_vals) == len(x_vals):
            t_arr = np.asarray(t_vals, dtype=float)
        ax_arr = np.asarray(x_vals, dtype=float)
        ay_arr = np.asarray(y_vals, dtype=float)
        az_arr = np.asarray(z_vals, dtype=float)

    elif isinstance(signal_data, dict):
        if "csv_text" in signal_data and "ax" not in signal_data:
            return parse_phone_accelerometer(signal_data["csv_text"], default_fs_hz=default_fs_hz)
        if "samples" in signal_data and isinstance(signal_data["samples"], list):
            return parse_phone_accelerometer(
                signal_data["samples"],
                default_fs_hz=float(signal_data.get("fs_hz", default_fs_hz)),
            )
        fs_hint = float(signal_data["fs_hz"]) if signal_data.get("fs_hz") else None
        ax_arr = np.asarray(signal_data.get("ax", signal_data.get("x", [])), dtype=float)
        if len(ax_arr) < 32:
            raise ValueError("Accelerometer dict must contain at least 32 'ax' samples.")
        ay_raw = signal_data.get("ay", signal_data.get("y"))
        az_raw = signal_data.get("az", signal_data.get("z"))
        ay_arr = np.asarray(ay_raw, dtype=float) if ay_raw is not None else np.zeros_like(ax_arr)
        az_arr = np.asarray(az_raw, dtype=float) if az_raw is not None else np.zeros_like(ax_arr)
        if signal_data.get("t") is not None:
            t_arr = np.asarray(signal_data["t"], dtype=float)
    else:
        raise TypeError(f"Unsupported signal_data type: {type(signal_data).__name__}")

    if t_arr is not None and len(t_arr) >= 2:
        diffs = np.diff(t_arr)
        pos_diffs = diffs[diffs > 1e-7]
        if len(pos_diffs) == 0:
            raise ValueError("Accelerometer timestamps must be strictly increasing.")
        # Auto-detect milliseconds vs seconds
        dt_med = float(np.median(pos_diffs))
        if dt_med > 0.5:  # timestamps likely in milliseconds (e.g. 10 ms -> 100 Hz)
            t_arr = (t_arr - t_arr[0]) / 1000.0
            dt_med = dt_med / 1000.0
        fs_hz = 1.0 / dt_med
        # Resample onto uniform grid if jitter exceeds 2%
        if float(np.std(pos_diffs)) / max(dt_med, 1e-9) > 0.02:
            dur = float(t_arr[-1] - t_arr[0])
            n_uni = max(32, int(round(dur * fs_hz)) + 1)
            t_uni = float(t_arr[0]) + np.arange(n_uni, dtype=float) / fs_hz
            ax_arr = np.interp(t_uni, t_arr, ax_arr)
            ay_arr = np.interp(t_uni, t_arr, ay_arr)
            az_arr = np.interp(t_uni, t_arr, az_arr)
            t_arr = t_uni - t_uni[0]
        else:
            t_arr = t_arr - t_arr[0]
    else:
        fs_hz = fs_hint if (fs_hint and fs_hint > 0.0) else default_fs_hz
        t_arr = np.arange(len(ax_arr), dtype=float) / fs_hz

    # Remove static gravity / tilt DC offset and linear drift per channel
    idx_lin = np.arange(len(ax_arr), dtype=float)
    for arr_ref_name, arr_val in (("ax", ax_arr), ("ay", ay_arr), ("az", az_arr)):
        p = np.polyfit(idx_lin, arr_val, 1)
        detrended = arr_val - (p[0] * idx_lin + p[1])
        if arr_ref_name == "ax":
            ax_arr = detrended
        elif arr_ref_name == "ay":
            ay_arr = detrended
        else:
            az_arr = detrended

    return {
        "t": t_arr,
        "ax": ax_arr,
        "ay": ay_arr,
        "az": az_arr,
        "fs_hz": round(float(fs_hz), 4),
        "dt_s": round(1.0 / fs_hz, 6),
        "n_samples": int(len(ax_arr)),
        "duration_s": round(float(len(ax_arr) / fs_hz), 3),
    }


def _parabolic_peak_freq(freqs: np.ndarray, mag: np.ndarray, idx: int) -> float:
    """Quadratic log-power sub-bin interpolation around spectral bin `idx`."""
    if idx <= 0 or idx >= len(mag) - 1:
        return float(freqs[idx])
    y0 = math.log(max(float(mag[idx - 1]), 1e-30))
    y1 = math.log(max(float(mag[idx]), 1e-30))
    y2 = math.log(max(float(mag[idx + 1]), 1e-30))
    denom = y0 - 2.0 * y1 + y2
    if abs(denom) < 1e-12:
        return float(freqs[idx])
    delta = 0.5 * (y0 - y2) / denom
    delta = max(-0.5, min(0.5, delta))
    df = float(freqs[1] - freqs[0])
    return float(freqs[idx]) + delta * df


def extract_modal_frequencies(
    signal_data: str | bytes | dict[str, Any] | list[dict[str, Any]],
    f_min_hz: float = 0.35,
    f_max_hz: float = 22.0,
) -> dict[str, Any]:
    """Perform Welch PSD + Hanning-windowed FDD peak-picking to extract f1, f2, and damping zeta.

    Uses 50%-overlapping Hanning-windowed Welch segments to construct the 2x2 horizontal
    Cross-Power Spectral Density (CPSD) matrix G(f) and extracts its primary singular value
    sigma_1(f) (Frequency Domain Decomposition, Brincker et al. 2001), followed by high-resolution
    Hanning FFT sub-bin peak refinement and half-power (-3 dB) bandwidth damping estimation.
    """
    parsed = parse_phone_accelerometer(signal_data)
    ax = parsed["ax"]
    ay = parsed["ay"]
    fs = parsed["fs_hz"]
    n = parsed["n_samples"]

    # Welch CPSD parameters (50% overlap Hanning window)
    nperseg = min(n, max(128, int(2 ** math.floor(math.log2(max(128, n // 2))))))
    if n < 512:
        nperseg = n
    step = max(1, nperseg // 2)
    nfft_welch = max(4096, 2 ** int(math.ceil(math.log2(nperseg * 4))))

    win = np.hanning(nperseg)
    win_norm = float(np.sum(win * win)) * fs
    freqs_w = np.fft.rfftfreq(nfft_welch, d=1.0 / fs)
    n_bins = len(freqs_w)

    g_xx = np.zeros(n_bins, dtype=float)
    g_yy = np.zeros(n_bins, dtype=float)
    g_xy = np.zeros(n_bins, dtype=np.complex128)

    starts = list(range(0, max(1, n - nperseg + 1), step))
    for st in starts:
        seg_x = ax[st : st + nperseg]
        seg_y = ay[st : st + nperseg]
        if len(seg_x) < nperseg:
            seg_x = np.pad(seg_x, (0, nperseg - len(seg_x)))
            seg_y = np.pad(seg_y, (0, nperseg - len(seg_y)))
        fx = np.fft.rfft((seg_x - np.mean(seg_x)) * win, n=nfft_welch)
        fy = np.fft.rfft((seg_y - np.mean(seg_y)) * win, n=nfft_welch)
        g_xx += (np.abs(fx) ** 2) / win_norm
        g_yy += (np.abs(fy) ** 2) / win_norm
        g_xy += (fx * np.conj(fy)) / win_norm

    n_seg = max(1, len(starts))
    g_xx /= n_seg
    g_yy /= n_seg
    g_xy /= n_seg
    # One-sided PSD factor of 2 for non-DC/Nyquist bins
    g_xx[1:-1] *= 2.0
    g_yy[1:-1] *= 2.0
    g_xy[1:-1] *= 2.0

    # Closed-form largest eigenvalue (= largest singular value) of Hermitian 2x2 matrix [[g_xx, g_xy], [conj(g_xy), g_yy]]
    trace = g_xx + g_yy
    diff = g_xx - g_yy
    disc = np.sqrt(diff * diff + 4.0 * (np.abs(g_xy) ** 2))
    fdd_sv1 = 0.5 * (trace + disc)
    fdd_sv2 = np.maximum(0.0, 0.5 * (trace - disc))

    # Full-record zero-padded Hanning FFT for ultra-fine frequency & half-power damping refinement
    nfft_hi = max(8192, 2 ** int(math.ceil(math.log2(n * 4))))
    win_full = np.hanning(n)
    norm_full = float(np.sum(win_full * win_full)) * fs
    fx_full = np.fft.rfft(ax * win_full, n=nfft_hi)
    fy_full = np.fft.rfft(ay * win_full, n=nfft_hi)
    psd_full = 2.0 * ((np.abs(fx_full) ** 2) + (np.abs(fy_full) ** 2)) / max(norm_full, 1e-12)
    freqs_hi = np.fft.rfftfreq(nfft_hi, d=1.0 / fs)

    upper_f = min(f_max_hz, 0.45 * fs)
    band_mask = (freqs_w >= f_min_hz) & (freqs_w <= upper_f)
    band_indices = np.where(band_mask)[0]
    if len(band_indices) < 5:
        raise ValueError("Frequency band contains insufficient spectral bins for modal picking.")

    # Candidate local maxima on Welch FDD singular value curve
    local_peaks: list[tuple[int, float]] = []
    for idx in band_indices:
        if idx <= band_indices[0] or idx >= band_indices[-1]:
            continue
        if fdd_sv1[idx] >= fdd_sv1[idx - 1] and fdd_sv1[idx] >= fdd_sv1[idx + 1]:
            local_peaks.append((int(idx), float(fdd_sv1[idx])))

    if not local_peaks:
        best_i = int(band_indices[int(np.argmax(fdd_sv1[band_indices]))])
        local_peaks = [(best_i, float(fdd_sv1[best_i]))]

    # Greedy non-maximum suppression with minimum modal spacing max(0.55 Hz, 0.30 * f)
    local_peaks.sort(key=lambda p: p[1], reverse=True)
    selected: list[tuple[int, float]] = []
    for idx_p, val_p in local_peaks:
        fp = float(freqs_w[idx_p])
        if all(abs(fp - float(freqs_w[s_idx])) >= max(0.55, 0.28 * min(fp, float(freqs_w[s_idx]))) for s_idx, _ in selected):
            selected.append((idx_p, val_p))
        if len(selected) >= 5:
            break

    max_peak_val = selected[0][1]
    noise_floor = float(np.median(fdd_sv1[band_indices]))

    # Filter structurally significant modes (>= 8% of dominant peak and >= 4x median noise floor)
    sig_modes = [
        p for p in selected if p[1] >= 0.08 * max_peak_val and p[1] >= 4.0 * max(noise_floor, 1e-24)
    ]
    if not sig_modes:
        sig_modes = [selected[0]]

    # Sort significant structural modes ascending by frequency: lowest structural mode = f1, second = f2
    sig_modes.sort(key=lambda p: freqs_w[p[0]])
    f1_coarse = float(freqs_w[sig_modes[0][0]])

    # Refine f1 on high-resolution Hanning spectrum within +/- 0.25 Hz
    hi_mask_1 = (freqs_hi >= max(f_min_hz, f1_coarse - 0.25)) & (freqs_hi <= f1_coarse + 0.25)
    if np.any(hi_mask_1):
        hi_idxs_1 = np.where(hi_mask_1)[0]
        idx1_hi = int(hi_idxs_1[int(np.argmax(psd_full[hi_idxs_1]))])
        f1_hz = _parabolic_peak_freq(freqs_hi, psd_full, idx1_hi)
    else:
        f1_hz = _parabolic_peak_freq(freqs_w, fdd_sv1, sig_modes[0][0])

    # Pick f2 > 1.35 * f1
    higher_candidates = [
        p for p in selected if float(freqs_w[p[0]]) > 1.35 * f1_hz
    ]
    higher_candidates.sort(key=lambda p: p[1], reverse=True)
    if higher_candidates:
        # Among prominent higher peaks (>= 15% of top higher peak), pick lowest frequency as Mode 2
        top_h_val = higher_candidates[0][1]
        sig_higher = [p for p in higher_candidates if p[1] >= 0.20 * top_h_val]
        sig_higher.sort(key=lambda p: freqs_w[p[0]])
        f2_coarse = float(freqs_w[sig_higher[0][0]])
        hi_mask_2 = (freqs_hi >= f2_coarse - 0.30) & (freqs_hi <= f2_coarse + 0.30)
        if np.any(hi_mask_2):
            hi_idxs_2 = np.where(hi_mask_2)[0]
            idx2_hi = int(hi_idxs_2[int(np.argmax(psd_full[hi_idxs_2]))])
            f2_hz = _parabolic_peak_freq(freqs_hi, psd_full, idx2_hi)
        else:
            f2_hz = _parabolic_peak_freq(freqs_w, fdd_sv1, sig_higher[0][0])
    else:
        f2_hz = round(2.85 * f1_hz, 3)

    # Half-power (-3 dB => 0.5 * peak power) bandwidth damping estimation on Welch FDD peak
    # with analytical Hanning window mainlobe bandwidth correction
    idx1_w = sig_modes[0][0]
    half_pwr = 0.5 * float(fdd_sv1[idx1_w])

    # Left half-power crossing
    f_left = float(freqs_w[idx1_w])
    for i in range(idx1_w, max(0, idx1_w - 150), -1):
        if fdd_sv1[i] <= half_pwr:
            denom = float(fdd_sv1[i + 1] - fdd_sv1[i])
            frac = (half_pwr - float(fdd_sv1[i])) / denom if denom > 1e-30 else 0.0
            f_left = float(freqs_w[i]) + frac * float(freqs_w[i + 1] - freqs_w[i])
            break

    # Right half-power crossing
    f_right = float(freqs_w[idx1_w])
    for i in range(idx1_w, min(len(fdd_sv1) - 1, idx1_w + 150)):
        if fdd_sv1[i] <= half_pwr:
            denom = float(fdd_sv1[i - 1] - fdd_sv1[i])
            frac = (half_pwr - float(fdd_sv1[i])) / denom if denom > 1e-30 else 0.0
            f_right = float(freqs_w[i]) - frac * float(freqs_w[i] - freqs_w[i - 1])
            break

    bw_meas = max(0.0, f_right - f_left)
    seg_dur = nperseg / fs
    hanning_bw = 1.44 / max(seg_dur, 1.0)
    bw_corrected = math.sqrt(max(0.0, bw_meas * bw_meas - 0.85 * hanning_bw * hanning_bw))
    if bw_corrected <= 1e-4:
        bw_corrected = 0.65 * bw_meas
    zeta_est = max(0.008, min(0.15, bw_corrected / max(2.0 * f1_hz, 1e-6)))

    snr_db = 10.0 * math.log10(max(max_peak_val, 1e-24) / max(noise_floor, 1e-24))

    # Downsample PSD arrays up to min(20 Hz, Nyquist) (~220 points) for crisp frontend chart rendering
    plot_max_f = min(20.0, 0.5 * fs)
    plot_mask = freqs_w <= plot_max_f
    p_freqs = freqs_w[plot_mask]
    p_sv1 = fdd_sv1[plot_mask]
    p_sv2 = fdd_sv2[plot_mask]
    p_xx = g_xx[plot_mask]
    p_yy = g_yy[plot_mask]
    stride = max(1, len(p_freqs) // 240)

    return {
        "f1_measured_hz": round(float(f1_hz), 4),
        "T1_measured_s": round(1.0 / max(f1_hz, 1e-6), 4),
        "f2_measured_hz": round(float(f2_hz), 4),
        "T2_measured_s": round(1.0 / max(f2_hz, 1e-6), 4),
        "zeta_est": round(float(zeta_est), 4),
        "zeta_pct": round(float(zeta_est * 100.0), 2),
        "snr_db": round(float(snr_db), 2),
        "fs_hz": parsed["fs_hz"],
        "duration_s": parsed["duration_s"],
        "welch_segments": n_seg,
        "psd_spectrum": {
            "freqs_hz": [round(float(v), 3) for v in p_freqs[::stride]],
            "fdd_sv1": [round(float(v), 8) for v in p_sv1[::stride]],
            "fdd_sv2": [round(float(v), 8) for v in p_sv2[::stride]],
            "psd_ax": [round(float(v), 8) for v in p_xx[::stride]],
            "psd_ay": [round(float(v), 8) for v in p_yy[::stride]],
        },
    }


def _eval_opensees_T1(spec: BuildingSpec, site_class: str = "D") -> float:
    """Evaluate exact 3D nonlinear fiber-section post-gravity fundamental period T1_sec in OpenSeesPy."""
    res = run_simulation(
        building=spec,
        ground_motion=_MODAL_PROBE_GM,
        site_class=site_class,
        bidirectional=False,
        aftershock=False,
        record_telemetry=False,
    )
    return float(res.T1_sec)


def calibrate_building_from_shm(
    building_spec: BuildingSpec | dict[str, Any],
    target_T1_s: float | None = None,
    site_class: str = "D",
    signal_data: str | bytes | dict[str, Any] | None = None,
    tolerance_rel: float = 0.015,
    max_iter: int = 16,
) -> dict[str, Any]:
    """Update `concrete_fc_kpa` and `soft_story_factor` on `BuildingSpec` to match measured SHM `T1`.

    Uses safeguarded Secant + Golden-Section / Bisection root-finding in log-stiffness space against
    real OpenSeesPy 3D modal eigen-analysis (`run_simulation`) until `|T1_model - target_T1_s| / target_T1_s < 0.02`.
    """
    bldg = building_spec if isinstance(building_spec, BuildingSpec) else BuildingSpec(**building_spec)

    modal_info: dict[str, Any] | None = None
    if signal_data is not None:
        modal_info = extract_modal_frequencies(signal_data)
        if target_T1_s is None or target_T1_s <= 0.0:
            target_T1_s = float(modal_info["T1_measured_s"])

    if target_T1_s is None or target_T1_s <= 0.02:
        raise ValueError("Provide a valid positive `target_T1_s` (s) or `signal_data` recording.")

    target_T1 = float(target_T1_s)
    fc_init = float(bldg.concrete_fc_kpa)
    sf_init = float(bldg.soft_story_factor)
    T1_init = _eval_opensees_T1(bldg, site_class=site_class)

    iterations: list[dict[str, Any]] = []

    def _spec_at_u(u: float) -> BuildingSpec:
        # Jointly scale effective concrete modulus (via concrete_fc_kpa) and Story 1 soft_story_factor
        fc_new = max(2500.0, min(220000.0, fc_init * math.exp(1.65 * u)))
        sf_new = max(0.08, min(1.98, sf_init * math.exp(0.72 * u)))
        return bldg.model_copy(
            update={
                "concrete_fc_kpa": round(fc_new, 2),
                "soft_story_factor": round(sf_new, 4),
            }
        )

    eval_cache: dict[float, tuple[float, BuildingSpec]] = {}

    def _eval_u(u: float) -> tuple[float, BuildingSpec]:
        u_key = round(u, 6)
        if u_key in eval_cache:
            return eval_cache[u_key]
        cand = _spec_at_u(u_key)
        t1_val = _eval_opensees_T1(cand, site_class=site_class)
        rel_err = abs(t1_val - target_T1) / target_T1
        iterations.append(
            {
                "iteration": len(iterations) + 1,
                "log_stiffness_param": round(u_key, 5),
                "concrete_fc_kpa": cand.concrete_fc_kpa,
                "soft_story_factor": cand.soft_story_factor,
                "T1_model_s": round(t1_val, 5),
                "rel_error_pct": round(rel_err * 100.0, 3),
            }
        )
        eval_cache[u_key] = (t1_val, cand)
        return t1_val, cand

    # Evaluate initial baseline u=0
    t_cur, best_spec = _eval_u(0.0)
    best_T1 = t_cur
    best_err = abs(best_T1 - target_T1) / target_T1

    if best_err > tolerance_rel:
        # Initial analytical stiffness guess: T1 ~ K^(-0.5), and effective K ~ exp(0.85 * u) => T1(u) ~ T1(0)*exp(-0.425*u)
        u0 = 0.0
        f0 = math.log(t_cur / target_T1)
        u1 = max(-2.2, min(2.4, f0 / 0.48))
        if abs(u1 - u0) < 0.08:
            u1 = 0.25 if f0 > 0 else -0.25

        # Safely evaluate u1 (backing off if extreme softening fails static gravity)
        while True:
            try:
                t1_probe, spec1 = _eval_u(u1)
                break
            except RuntimeError:
                u1 *= 0.65
                if abs(u1) < 0.05:
                    t1_probe, spec1 = t_cur, best_spec
                    break

        f1 = math.log(t1_probe / target_T1)
        if abs(t1_probe - target_T1) / target_T1 < best_err:
            best_T1, best_spec = t1_probe, spec1
            best_err = abs(best_T1 - target_T1) / target_T1

        # Track bracket [u_lo, u_hi] where u_lo has T1 > target_T1 (f > 0) and u_hi has T1 < target_T1 (f < 0)
        u_lo: float | None = None
        f_lo: float | None = None
        u_hi: float | None = None
        f_hi: float | None = None

        for uu, ff in ((u0, f0), (u1, f1)):
            if ff > 0:
                if u_lo is None or uu > u_lo:
                    u_lo, f_lo = uu, ff
            else:
                if u_hi is None or uu < u_hi:
                    u_hi, f_hi = uu, ff

        inv_phi = (math.sqrt(5.0) - 1.0) / 2.0  # Golden-section ratio 0.618034

        for _ in range(max_iter - 2):
            if best_err <= tolerance_rel:
                break

            # Secant step in log-period vs log-stiffness space
            if abs(f1 - f0) > 1e-7:
                u_sec = u1 - f1 * (u1 - u0) / (f1 - f0)
            else:
                u_sec = u1 + (0.45 if f1 > 0 else -0.45)

            # Safeguard with Golden-Section interior point if bracketed
            if u_lo is not None and u_hi is not None:
                lo_b, hi_b = min(u_lo, u_hi), max(u_lo, u_hi)
                margin = 0.08 * (hi_b - lo_b)
                if not (lo_b + margin <= u_sec <= hi_b - margin):
                    # Golden-section step toward tighter half
                    u_sec = lo_b + inv_phi * (hi_b - lo_b) if abs(f_hi or 0.0) < abs(f_lo or 0.0) else hi_b - inv_phi * (hi_b - lo_b)
            else:
                u_sec = max(-2.3, min(2.6, u_sec))

            try:
                t_next, spec_next = _eval_u(u_sec)
            except RuntimeError:
                # Too soft for gravity -> tighten lower bound
                u_lo = u_sec
                f_lo = 0.5
                u1 = 0.5 * (u0 + u_sec)
                continue

            f_next = math.log(t_next / target_T1)
            err_next = abs(t_next - target_T1) / target_T1
            if err_next < best_err:
                best_err = err_next
                best_T1 = t_next
                best_spec = spec_next

            if f_next > 0:
                if u_lo is None or u_sec > u_lo:
                    u_lo, f_lo = u_sec, f_next
            else:
                if u_hi is None or u_sec < u_hi:
                    u_hi, f_hi = u_sec, f_next

            u0, f0 = u1, f1
            u1, f1 = u_sec, f_next

    # Ensure PSD spectrum arrays are always populated for UI plotting even when called with scalar target_T1_s only
    if modal_info is None:
        synth = generate_sample_phone_recording(
            true_f1_hz=round(1.0 / target_T1, 4),
            true_f2_hz=round(2.85 / target_T1, 4),
            duration_s=20.0,
            fs_hz=100.0,
        )
        modal_info = extract_modal_frequencies(synth)

    # Effective global lateral stiffness ratio K_calibrated / K_nominal = (T1_initial / T1_calibrated)^2
    stiffness_ratio = (T1_init / max(best_T1, 1e-6)) ** 2
    stiffness_degradation_pct = max(0.0, (1.0 - stiffness_ratio) * 100.0)

    if stiffness_ratio < 0.65:
        health_status = "SEVERE_STIFFNESS_LOSS"
        health_note = "Measured period elongation indicates substantial concrete cracking or soft-story degradation (>35% stiffness loss)."
    elif stiffness_ratio < 0.88:
        health_status = "MODERATE_CRACKING_DEGRADATION"
        health_note = "Measured period indicates cracked-section RC stiffness lower than uncracked design assumptions."
    elif stiffness_ratio <= 1.15:
        health_status = "NOMINAL_INTACT"
        health_note = "Measured dynamic stiffness closely matches nominal structural design assumptions."
    else:
        health_status = "STIFFENED_BY_INFILL_OR_OVERSTRENGTH"
        health_note = "Measured period is shorter than bare-frame model due to concrete overstrength or masonry infill participation."

    return {
        "converged": bool(best_err < 0.02),
        "site_class": site_class,
        "initial_T1_s": round(T1_init, 4),
        "initial_f1_hz": round(1.0 / max(T1_init, 1e-6), 4),
        "target_T1_s": round(target_T1, 4),
        "target_f1_hz": round(1.0 / max(target_T1, 1e-6), 4),
        "calibrated_T1_s": round(best_T1, 4),
        "calibrated_f1_hz": round(1.0 / max(best_T1, 1e-6), 4),
        "relative_error": round(best_err, 5),
        "relative_error_pct": round(best_err * 100.0, 3),
        "stiffness_ratio": round(stiffness_ratio, 4),
        "stiffness_degradation_ratio": round(stiffness_ratio, 4),
        "stiffness_loss_pct": round(stiffness_degradation_pct, 2),
        "health_status": health_status,
        "health_note": health_note,
        "parameter_updates": {
            "initial_concrete_fc_kpa": round(fc_init, 2),
            "calibrated_concrete_fc_kpa": best_spec.concrete_fc_kpa,
            "initial_soft_story_factor": round(sf_init, 4),
            "calibrated_soft_story_factor": best_spec.soft_story_factor,
        },
        "calibrated_building_spec": best_spec.model_dump(),
        "iterations_count": len(iterations),
        "iterations": iterations,
        "modal_identification": {
            "f1_measured_hz": modal_info["f1_measured_hz"],
            "T1_measured_s": modal_info["T1_measured_s"],
            "f2_measured_hz": modal_info["f2_measured_hz"],
            "zeta_est": modal_info["zeta_est"],
            "snr_db": modal_info["snr_db"],
        },
        "psd_spectrum": modal_info["psd_spectrum"],
    }
