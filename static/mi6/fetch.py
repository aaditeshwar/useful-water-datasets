"""Download 6th MI Census files from data.gov.in with your API key: the village schedules of all
33 states/UTs, and the surface-water scheme files that mowr.nic.in does not serve.

Run on your own computer (WSL is fine), from the groundwater-modelling folder:
    python3 static/mi6/fetch.py                  # village schedules + surface water
    python3 static/mi6/fetch.py --only village   # village schedules only
    python3 static/mi6/fetch.py --key-file /other/path/key.txt

The key is read from data.gov.in.txt (first line) when the script needs it and is sent only to
api.data.gov.in over HTTPS, with redirects refused. It is never printed or written anywhere; errors
report only the HTTP status. Standard library only, no pip install needed.

Output: DATA_DIR/raw/mi6/data_gov_in/MI6_VS_<ST>.csv.gz        village schedule, one row per village
        DATA_DIR/raw/mi6/data_gov_in/MI6_SW_{SF|SL}_<ST>.csv.gz surface flow / lift schemes
        DATA_DIR/raw/mi6/data_gov_in/_log.csv                   per resource: status, rows, total
Existing outputs are skipped, so the script can be re-run after an interruption.

Only resources that data.gov.in has enabled for the API can be fetched (checked 18 Dec 2026): village
schedules of Bihar, Uttar Pradesh, Assam and Telangana; all 22 surface-lift files listed here; the
Arunachal Pradesh surface-flow file. The rest are logged as "not API-enabled" and must be downloaded
from their data.gov.in resource pages; save them in DATA_DIR/raw/mi6/data_gov_in/ as they come.
Resource ids were read from the data.gov.in catalog "6th Minor Irrigation Census - Village Schedule,
Ground Water Schemes, Surface Water Schemes" (catalog 35a18274-b04c-4db6-b732-b23ff68a359b) on 18 Dec 2026.
"""
import sys as _sys
from pathlib import Path as _P
_sys.path.insert(0, str(_P(__file__).resolve().parents[2]))
from common import settings  # noqa: E402
import argparse
import csv
import gzip
import json
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlencode, urlsplit

HOST = "api.data.gov.in"
OUT = settings.raw_dir("mi6/data_gov_in")
PAGE = 1000

VILLAGE = {  # state code: resource uuid
    "AN": "127bd648-2910-40c7-bf05-e3a9c731d9f4", "AP": "463f611a-dd59-4ee0-953c-7401eaf0c95e",
    "AR": "3942c3ba-3810-46df-b3e0-b021babd29fd", "AS": "6e18f001-87b7-4d23-bb59-8b6adf47d849",
    "BH": "b2e65935-1d13-481f-9497-4ba320b12e65", "CH": "3e0e1a3a-1c06-4304-a612-e53ded262699",
    "CG": "f504e007-aa10-4119-b1ec-6fa71d354dfe", "DL": "98e80bdb-ff14-431a-8cf0-bf2973d0e8df",
    "GA": "aaa84f4a-e34b-4f60-a450-259964ca4fde", "GJ": "fa8b2d2c-f55d-484b-a763-15a2c7a29f26",
    "HR": "f732fce5-ab51-4a99-af39-6bb2e30812d8", "HP": "aea1f6c3-e6b9-441d-99fd-c715ff169108",
    "JK": "5785344d-5ff6-4fec-a733-af7f23ee1c61", "JH": "4a2524bb-5ed5-4e77-abda-cbdced034b45",
    "KR": "724d0fc0-218b-4701-8ca6-918b7e1eff38", "KL": "78a3632d-f594-4c35-8d61-356c418fd084",
    "MP": "5e8c71ce-ef5e-4357-baac-3e5652832da1", "MH": "1b8f4a33-932f-4309-8fff-7dd385e6a44e",
    "MN": "dd02ec32-3f79-48cd-8c78-76aa6297f84b", "MG": "d170f38a-fd40-49cd-b922-438c72020405",
    "MZ": "57a80ec9-1da5-4b0b-ab6e-6b3d7dbb6be1", "NL": "e72f4021-fefc-4d3f-aeec-a90b353055a3",
    "OD": "748cf514-fcc1-4510-bdee-51320e8a8e0c", "PD": "faf8bb04-b9cd-4e54-826b-e3c7b8b43dd3",
    "PJ": "3dd0abc8-274a-46fa-8964-f0cb1cdbd3e4", "RJ": "70a23854-4f4f-4105-897b-b59ce89bd8bc",
    "SK": "9e5cf9cc-7a8e-4cd2-be15-d91eb49fedbe", "TN": "fe2faaf8-bab4-48ed-b958-cb45ba7854b9",
    "TL": "22f2404e-987f-4cc6-a7d2-acf19b78e767", "TR": "d850821d-06f9-447d-9afd-3b8ab42cd7df",
    "UP": "ed384a7f-1ebd-4d37-9843-f88648ad2e04", "UK": "09c3373d-b80e-445f-9f12-d67060d49e83",
    "WB": "1ad22d01-e3e3-4bab-99b2-36f551b928bd",
}
SURFACE_FLOW = {  # states missing from mowr.nic.in
    "AN": "badf8ead-c02d-4d28-932a-475f7ac79d99", "AR": "25d526da-e7af-4b0b-81d2-a3c5f6a35931",
    "AS": "0269436e-4899-4159-a781-4518a78b0ca6", "BH": "48bf23e0-054a-4828-9bbd-6d173570f7b1",
    "CG": "f830ae6f-8d4c-4b9f-afcc-3dfc06223401", "GA": "79bbb1d7-5f54-43fe-9773-44abc3b55ca1",
    "HR": "882e7489-5585-4207-b25a-d8dd153ff20b", "HP": "206540af-1d5b-4ef8-b9c6-cb5b76a7ce3e",
    "JK": "7bae82f1-5707-46e7-90d2-82c9802c5d6e", "KL": "934034d4-793f-43e9-9b53-4d59a9c10d8f",
    "MP": "8e6a3c15-6813-43ff-84f8-e986abc234ef", "MN": "1796b6c5-81db-42af-a8ff-9e05701fbb92",
    "MG": "00d8fba0-64fa-4ba2-8a09-009f919b26fd", "MZ": "69343958-5da2-4755-8bcb-96991803de95",
    "NL": "94e76f92-e4b2-45be-a05c-87ef146cb00f", "PD": "ba367b0e-176a-4d31-ad7e-55e3f6afa8b7",
    "PJ": "19316ff8-d80f-4a2a-b3b3-93677333a333", "RJ": "cecae842-e4e1-4206-b10f-3b2263aaefd3",
    "SK": "d5b4c4bd-6852-439b-baef-6f5d936ab8a6", "TR": "150826e9-d182-4a7b-b112-e37ab062fcdc",
    "UP": "11d3c3b4-79c7-4bd2-93e2-356f84cb85cc", "WB": "475634ee-0b86-428a-bd24-ce2f2341f6ee",
}
SURFACE_LIFT = {
    "AN": "549b4528-502b-4f87-a855-50bf017408ed", "AP": "f6bd8295-69c1-4848-8cb7-6c2bd41e95f7",
    "AR": "6717f564-c116-48b1-a166-910646a2df87", "AS": "b8d083de-1271-4c1a-99c6-2bea0a91d75d",
    "BH": "2eadee50-b7b6-4243-bbff-c771e635daba", "CG": "75152319-3ec8-40eb-845c-45891bd65665",
    "GA": "ee35936a-c6d7-45dc-87b7-0b5993fcb0e0", "GJ": "aa7af7f0-d421-40ab-9b1e-6ec243ae38c8",
    "HR": "931f8b13-5abd-4fa8-91c9-877e9a8b1957", "HP": "e6e2a5d2-9e11-4d17-ac19-a0fa1d72ada4",
    "JK": "2375d9b4-74ea-472c-89f8-c3868af7fc44", "JH": "752e478c-8513-4d45-8e87-b52716f3efe2",
    "KL": "947433f3-fc11-4904-aea6-9fca62091c93", "MN": "cab09905-3b79-4a9c-af15-baf9b6d2e1f1",
    "MG": "07921320-ed0e-4f8b-a59a-11a04b17f46b", "NL": "8ffed152-271e-4dee-80c8-2563f4f975f1",
    "PJ": "481c1d6f-20ca-4c0b-a378-aac1f1944bd2", "RJ": "30a8f71e-2416-4e59-8f10-92356b057afa",
    "TN": "ff1dccbc-87d8-4316-8437-e6414c8e83c3", "TR": "82b8e537-3a00-4ad2-81c0-9d4b41703d39",
    "UK": "ba5840d9-125f-459f-acd3-caee4b89e4d7", "WB": "4ca83970-9976-4107-902c-d8895d2822cd",
}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


OPENER = urllib.request.build_opener(NoRedirect)


def get_page(uuid, offset, key_file):
    """One page of records, or (None, error text without the key)."""
    params = {"format": "json", "offset": offset, "limit": PAGE}
    key = Path(key_file).read_text().strip().splitlines()[0].strip()
    url = f"https://{HOST}/resource/{uuid}?" + urlencode({"api-key": key, **params})
    del key
    assert urlsplit(url).hostname == HOST and urlsplit(url).scheme == "https"
    for attempt in range(4):
        try:
            with OPENER.open(urllib.request.Request(url, headers={"Accept": "application/json"}), timeout=120) as r:
                body = r.read()
            del url
            return json.loads(body), None
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < 3:
                time.sleep(10 * (attempt + 1))
                continue
            return None, f"HTTP {e.code}"
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
            if attempt < 3:
                time.sleep(10 * (attempt + 1))
                continue
            return None, type(e).__name__
    return None, "failed"


def fetch(name, uuid, key_file):
    out = OUT / f"{name}.csv.gz"
    if out.exists():
        return "exists", None, None
    first, err = get_page(uuid, 0, key_file)
    if err:
        return err, 0, None
    if first.get("status") == "error" or not first.get("field"):
        # data.gov.in answers "Meta not found" for resources it has not enabled for the API;
        # those files are only downloadable from the website (behind a CAPTCHA)
        return "not API-enabled: download from the website", 0, None
    total = int(first.get("total") or 0)
    fields = [f.get("id") for f in first.get("field", [])] or list((first.get("records") or [{}])[0].keys())
    tmp = out.with_suffix(".part")
    n = 0
    with gzip.open(tmp, "wt", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        page, offset = first, 0
        while True:
            recs = page.get("records") or []
            w.writerows(recs)
            n += len(recs)
            offset += PAGE
            if not recs or offset >= total:
                break
            time.sleep(0.5)
            page, err = get_page(uuid, offset, key_file)
            if err:
                return f"{err} at offset {offset}", n, total  # .part kept for inspection, not used
    if total and n != total:
        return f"incomplete ({n} of {total})", n, total
    tmp.replace(out)
    return "ok", n, total


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--key-file", default=settings.DATA_GOV_KEY_FILE)
    ap.add_argument("--only", choices=["village", "surface"], default=None)
    ap.add_argument("--sample", action="store_true", help="first page of one small resource, into out/sample/")
    a = ap.parse_args()
    global OUT, PAGE
    if a.sample:
        OUT, PAGE = settings.raw_dir("mi6/data_gov_in", sample=True), 100
    if not Path(a.key_file).exists():
        raise SystemExit(f"key file not found: {a.key_file}")
    OUT.mkdir(parents=True, exist_ok=True)
    jobs = []
    if a.only in (None, "village"):
        jobs += [(f"MI6_VS_{st}", u) for st, u in VILLAGE.items()]
    if a.only in (None, "surface"):
        jobs += [(f"MI6_SW_SF_{st}", u) for st, u in SURFACE_FLOW.items()]
        jobs += [(f"MI6_SW_SL_{st}", u) for st, u in SURFACE_LIFT.items()]
    if a.sample:
        jobs = [("MI6_SW_SL_AN", SURFACE_LIFT["AN"])]
    log = OUT / "_log.csv"
    new = not log.exists()
    with open(log, "a", newline="") as lf:
        lw = csv.writer(lf)
        if new:
            lw.writerow(["file", "resource_uuid", "status", "rows", "total", "time"])
        for name, uuid in jobs:
            status, n, total = fetch(name, uuid, a.key_file)
            print(f"{name:16s} {status} {'' if n is None else n} / {'' if total is None else total}", flush=True)
            if status != "exists":
                lw.writerow([name, uuid, status, n, total, time.strftime("%Y-%m-%d %H:%M")])
                lf.flush()


if __name__ == "__main__":
    main()
