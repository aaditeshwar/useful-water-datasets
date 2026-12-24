"""Daily river discharge at CWC gauges from the India-WRIS API, kept up to date (dynamic dataset).

India-WRIS (indiawris.gov.in) serves CWC gauge data through its public API: a POST to
  https://indiawris.gov.in/Dataset/River Water Discharge
with stateName, districtName, agencyName=CWC, startdate, enddate (YYYY-MM-DD), download=false, page, size (<= 1000).
The reply is JSON {statusCode, message, data: [rows]}; rows carry stationCode, station name, coordinates, dataTime and
dataValue (m3/s). "No data" comes back as statusCode 500 with an empty list. The API's paging repeats and drops rows,
so each request asks for few enough days to fit in one reply (the window shrinks when a reply is full), and repeats
are removed. (Endpoint and its quirks as documented by the HydroSwift package, github.com/carbform/HydroSwift.)
CWC gauges exist only in the peninsular and some central basins: India-WRIS serves none for the Ganga,
Brahmaputra or Indus systems.

Districts: those of config/cwc_stations.csv (1,641 CWC stations with India-WRIS's own state and district spellings),
for one basin (--basin Krishna) or all (--basin all).

Updating: a district already saved is fetched again only from the day after its last row (to --end, default
today), and the new rows are appended. So the same command run monthly keeps the record current.

    .venv/bin/python dynamic/cwc_discharge/fetch.py --basin all [--start 2015-01-01] [--end YYYY-MM-DD]
    .venv/bin/python dynamic/cwc_discharge/fetch.py --sample       # one district, December 2024, into out/sample/

Output: DATA_DIR/raw/streamflow/wris/<basin>/<state>__<district>.csv (all rows as served, repeats removed),
        DATA_DIR/raw/streamflow/wris/<basin>/stations.csv (station code, name, lat, lon, rows, first, last day)
        (<basin> is the CWC basin name in lower case with _; the Krishna download of groundwater-modelling sits in
        basin_04 and is read by standardise.py as well.)
Certificates: indiawris.gov.in does not send its intermediate certificate, so a normal verified request fails
("unable to get local issuer certificate"). On that error the script fetches the missing intermediate from the
address named in the server's own certificate (Authority Information Access), adds it to the usual CA list in
DATA_DIR/raw/streamflow/wris/ca_bundle.pem and verifies against that, so verification stays on. --insecure turns
verification off instead (not recommended).
"""
import argparse
import sqlite3
import time
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import requests
import certifi

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from common import settings  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
URL = "https://indiawris.gov.in/Dataset/River Water Discharge"
SIZE = 1000
S = requests.Session()
S.headers.update({"Accept": "application/json", "User-Agent": "useful-water-datasets (CoRE Stack research)"})


def repaired_bundle(host="indiawris.gov.in"):
    """CA bundle = certifi + the intermediate certificate(s) named in the server's AIA field."""
    import os
    import socket
    import ssl
    from urllib.parse import urlsplit
    from cryptography import x509
    from cryptography.hazmat.primitives.serialization import Encoding
    from cryptography.hazmat.primitives.serialization import pkcs7
    from cryptography.x509.oid import AuthorityInformationAccessOID, ExtensionOID
    trusted = {c.subject.rfc4514_string() for c in x509.load_pem_x509_certificates(Path(certifi.where()).read_bytes())}
    proxy = os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY")
    if proxy:  # CONNECT through the proxy, as requests does
        p = urlsplit(proxy if "://" in proxy else "http://" + proxy)
        sock = socket.create_connection((p.hostname, p.port or 80), timeout=30)
        sock.sendall(f"CONNECT {host}:443 HTTP/1.1\r\nHost: {host}:443\r\n\r\n".encode())
        if b" 200" not in sock.recv(4096).split(b"\r\n")[0]:
            raise RuntimeError("proxy refused CONNECT")
    else:
        sock = socket.create_connection((host, 443), timeout=30)
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE  # only to read the server's certificate
    with ctx.wrap_socket(sock, server_hostname=host) as t:
        leaf = x509.load_der_x509_certificate(t.getpeercert(binary_form=True))
    pems, cert = [], leaf
    for _ in range(3):  # walk up until an issuer is already trusted
        try:
            aia = cert.extensions.get_extension_for_oid(ExtensionOID.AUTHORITY_INFORMATION_ACCESS).value
        except x509.ExtensionNotFound:
            break
        urls = [d.access_location.value for d in aia if d.access_method == AuthorityInformationAccessOID.CA_ISSUERS]
        if not urls:
            break
        raw = requests.get(urls[0], timeout=60).content
        found = []
        for load in (lambda b: [x509.load_der_x509_certificate(b)], lambda b: [x509.load_pem_x509_certificate(b)],
                     pkcs7.load_der_pkcs7_certificates, pkcs7.load_pem_pkcs7_certificates):
            try:
                found = load(raw)
                break
            except ValueError:
                continue
        if not found:
            raise RuntimeError(f"cannot read the certificate file at {urls[0]}")
        # the address came from an unverified certificate: add only intermediates (never a self-signed root), so a
        # chain still has to end at a root that certifi already trusts
        inter = [c for c in found if c.issuer != c.subject]
        if not inter:
            break
        pems += [c.public_bytes(Encoding.PEM).decode() for c in inter]
        cert = next((c for c in inter if c.subject == cert.issuer), inter[0])
        if cert.issuer.rfc4514_string() in trusted:
            break
    if not pems:
        raise RuntimeError("server certificate names no intermediate to fetch")
    out = settings.RAW / "streamflow" / "wris" / "ca_bundle.pem"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(Path(certifi.where()).read_text() + "\n" + "\n".join(pems))
    print(f"CA bundle repaired with {len(pems)} intermediate certificate(s): {out}", flush=True)
    return str(out)


def check_tls(insecure):
    if insecure:
        import urllib3
        urllib3.disable_warnings()
        S.verify = False
        print("WARNING: certificate verification is off (--insecure)", flush=True)
        return
    try:
        S.get("https://indiawris.gov.in/", timeout=60)
    except requests.exceptions.SSLError:
        S.verify = repaired_bundle()
        S.get("https://indiawris.gov.in/", timeout=60)  # raises if still unverifiable


def post(params, tries=3):
    for i in range(tries):
        try:
            r = S.post(URL, params=params, timeout=60)
            if r.status_code == 200:
                b = r.json()
                data = b.get("data") or []
                if data or b.get("statusCode", 200) == 200 or "no data" in str(b.get("message", "")).lower():
                    return data
            err = f"HTTP {r.status_code}: {r.text[:120]}"
        except (requests.RequestException, ValueError) as e:
            err = type(e).__name__
        time.sleep(2 * (i + 1))
    raise RuntimeError(err)


def district_rows(state, district, start, end):
    rows, day, width = [], start, 60
    while day <= end:
        stop = min(day + timedelta(days=width - 1), end)
        p = dict(stateName=state, districtName=district, agencyName="CWC", startdate=day.isoformat(),
                 enddate=stop.isoformat(), download="false", page=0, size=SIZE)
        batch = post(p)
        if not batch:  # an empty reply is sometimes wrong: ask once more before believing it
            time.sleep(1)
            batch = post(p)
        if len(batch) >= SIZE and width > 1:
            width = max(1, width // 3)
            continue
        rows.extend(batch)
        day = stop + timedelta(days=1)
        time.sleep(0.5)
        if batch and len(batch) < SIZE // 3:
            width = min(366, width * 2)
    return pd.DataFrame(rows).drop_duplicates() if rows else pd.DataFrame()


def slug(s):
    return "".join(ch if ch.isalnum() else "_" for ch in str(s).lower()).strip("_")


def main():
    ap = argparse.ArgumentParser(description="CWC daily discharge from India-WRIS, kept up to date")
    ap.add_argument("--basin", default="all", help="CWC basin name as in config/cwc_stations.csv (e.g. Krishna), or all")
    ap.add_argument("--start", default="2015-01-01", help="first day for districts not yet saved")
    ap.add_argument("--end", default=date.today().isoformat())
    ap.add_argument("--sample", action="store_true", help="one district, 30 days, into out/sample/")
    ap.add_argument("--ca-bundle", help="verify against this CA bundle (e.g. one repaired earlier)")
    ap.add_argument("--insecure", action="store_true", help="turn certificate verification off (not recommended)")
    a = ap.parse_args()
    if a.ca_bundle:
        S.verify = a.ca_bundle
    elif (settings.RAW / "streamflow" / "wris" / "ca_bundle.pem").exists():
        S.verify = str(settings.RAW / "streamflow" / "wris" / "ca_bundle.pem")
    check_tls(a.insecure)
    st = pd.read_csv(REPO / "config" / "cwc_stations.csv")
    if a.basin != "all":
        st = st[st.basin.str.lower() == a.basin.lower()]
    dist = st[["basin", "state", "district"]].dropna().drop_duplicates().sort_values(["basin", "state", "district"])
    start, end = date.fromisoformat(a.start), date.fromisoformat(a.end)
    if a.sample:
        # Shivamogga (Tunga at Shimoga, a gauge with a daily record) if listed, else the first district
        pick = dist[dist.district.str.lower() == "shivamogga"]
        dist = pick.head(1) if len(pick) else dist.head(1)
        end = date(2024, 12, 31)  # India-WRIS publishes with a lag: a past month is sure to have data
        start = end - timedelta(days=30)
    root = settings.raw_dir("streamflow/wris", a.sample)
    empty, failed, new_rows = [], [], 0
    for r in dist.itertuples(index=False):
        out = root / slug(r.basin)
        out.mkdir(parents=True, exist_ok=True)
        f = out / f"{slug(r.state)}__{slug(r.district)}.csv"
        s0 = start
        old = None
        if f.exists() and f.stat().st_size > 5:
            old = pd.read_csv(f, dtype=str)
            last = pd.to_datetime(old.dataTime, errors="coerce").max()
            if pd.notna(last):
                s0 = max(start, last.date() + timedelta(days=1))
        if s0 > end:
            continue
        try:
            df = district_rows(r.state, r.district, s0, end)
        except RuntimeError as e:
            failed.append((r.state, r.district, str(e)))
            print(f"{r.basin}/{r.state}/{r.district}: failed ({e})", flush=True)
            continue
        if df.empty:
            if old is None:
                empty.append((r.state, r.district))
            print(f"{r.basin}/{r.state}/{r.district}: 0 new rows from {s0}", flush=True)
            continue
        df = df.astype(str)
        if old is not None:
            df = pd.concat([old, df], ignore_index=True).drop_duplicates()
        df.to_csv(f, index=False)
        n_new = len(df) - (0 if old is None else len(old))
        new_rows += n_new
        print(f"{r.basin}/{r.state}/{r.district}: {n_new} new rows from {s0}", flush=True)
    for out in sorted(p for p in root.iterdir() if p.is_dir()):
        parts = [pd.read_csv(p, dtype=str) for p in sorted(out.glob("*__*.csv")) if p.stat().st_size > 5]
        if not parts:
            continue
        allr = pd.concat(parts, ignore_index=True).drop_duplicates()
        lat = next((c for c in allr.columns if c.lower() == "latitude"), None)
        lon = next((c for c in allr.columns if c.lower() == "longitude"), None)
        name = next((c for c in allr.columns if c.lower() in ("stationname", "station_name")), None)
        g = allr.groupby("stationCode")
        s = pd.DataFrame({"rows": g.size(), "first": g.dataTime.min(), "last": g.dataTime.max()})
        for c in (name, lat, lon):
            if c:
                s[c] = g[c].first()
        s.to_csv(out / "stations.csv")
    print(f"new rows: {new_rows}")
    if empty:
        print("districts with no discharge rows (no CWC gauge with data, or WRIS spells the name differently):",
              "; ".join("/".join(x) for x in empty))
    if failed:
        print("districts that failed (re-run to retry):", "; ".join(f"{s}/{d}" for s, d, _ in failed))


if __name__ == "__main__":
    main()
