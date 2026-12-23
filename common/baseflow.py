"""Baseflow separation of daily streamflow (as groundwater-modelling script 87, methodology §12):
Lyne-Hollick digital filter, three passes, alpha 0.925 (Nathan & McMahon 1990), on each unbroken run of >= 30 days;
Eckhardt filter as a check, with the recession constant from the series' own recessions (0.9 quantile of
Q[t+1]/Q[t] over runs of >= 5 falling days) and BFImax 0.25 (perennial streams on hard rock, Eckhardt 2005)."""
import numpy as np
import pandas as pd


def lyne_hollick(q, alpha=0.925, passes=3):
    src = q.astype(float).copy()
    for p in range(passes):
        x = src if p % 2 == 0 else src[::-1]
        f = np.zeros_like(x)
        for t in range(1, len(x)):
            f[t] = alpha * f[t - 1] + (1 + alpha) / 2 * (x[t] - x[t - 1])
            f[t] = min(max(f[t], 0.0), x[t])
        out = x - f
        src = out if p % 2 == 0 else out[::-1]
    return np.minimum(src, q)


def eckhardt(q, a, bfimax=0.25):
    b = np.empty_like(q, dtype=float)
    b[0] = q[0] * bfimax
    for t in range(1, len(q)):
        b[t] = ((1 - bfimax) * a * b[t - 1] + (1 - a) * bfimax * q[t]) / (1 - a * bfimax)
        b[t] = min(b[t], q[t])
    return b


def recession_constant(q):
    r, falling = [], 0
    for t in range(1, len(q)):
        if np.isfinite(q[t]) and np.isfinite(q[t - 1]) and 0 < q[t] < q[t - 1]:
            falling += 1
            if falling >= 5:
                r.append(q[t] / q[t - 1])
        else:
            falling = 0
    return float(np.quantile(r, 0.9)) if len(r) >= 20 else np.nan


def runs(mask):
    d = np.diff(np.r_[0, mask.astype(int), 0])
    return list(zip(np.where(d == 1)[0], np.where(d == -1)[0]))


def separate(s, max_gap=5, min_run=30):
    """s: daily flow (m3/s) indexed by date (gaps allowed). Returns a daily frame (date, q_m3s, filled, bf_lh,
    bf_eck) and the recession constant."""
    idx = pd.date_range(s.index.min(), s.index.max(), freq="D")
    s = s.reindex(idx)
    filled = s.isna() & s.interpolate(limit=max_gap, limit_area="inside").notna()
    s = s.interpolate(limit=max_gap, limit_area="inside")
    q = s.values.astype(float)
    k = recession_constant(q)
    bl, be = np.full(len(q), np.nan), np.full(len(q), np.nan)
    for i0, i1 in runs(np.isfinite(q)):
        if i1 - i0 >= min_run:
            bl[i0:i1] = lyne_hollick(q[i0:i1])
            if np.isfinite(k):
                be[i0:i1] = eckhardt(q[i0:i1], k)
    return pd.DataFrame({"date": idx, "q_m3s": q, "filled": filled.values, "bf_lh": bl, "bf_eck": be}), k


def water_years(df, area_km2, k=np.nan):
    """Per water year (June-May; year = the June's calendar year): coverage, flow and baseflow in mm over the
    catchment, baseflow index, Jan-May baseflow (mm/day), Oct-Dec baseflow (mm), 7-day minimum flow (mm/day)."""
    mm = 86.4 / area_km2 if area_km2 and area_km2 > 0 else np.nan
    df = df.copy()
    df["wy"] = np.where(df.date.dt.month >= 6, df.date.dt.year, df.date.dt.year - 1)
    out = []
    for wy, y in df.groupby("wy"):
        ok = y.bf_lh.notna()
        dry = y[y.date.dt.month.isin([1, 2, 3, 4, 5]) & ok]
        pm = y[y.date.dt.month.isin([10, 11, 12]) & ok]
        qs = y.q_m3s[ok].sum()
        out.append(dict(year=int(wy), days_measured=int((y.q_m3s.notna() & ~y.filled).sum()),
                        coverage=round(ok.sum() / 365.0, 3), coverage_dry=round(len(dry) / 151, 3),
                        q_mm=qs * mm, bf_mm=y.bf_lh[ok].sum() * mm, bfi=y.bf_lh[ok].sum() / qs if qs > 0 else np.nan,
                        bf_eck_mm=y.bf_eck[y.bf_eck.notna()].sum() * mm,
                        dry_bf_mm_day=dry.bf_lh.mean() * mm if len(dry) else np.nan,
                        postmonsoon_bf_mm=pm.bf_lh.sum() * mm if len(pm) else np.nan,
                        q7min_mm_day=y.q_m3s.rolling(7).mean().min() * mm, recession_k=k))
    return pd.DataFrame(out)
