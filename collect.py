"""청약홈 공식 API(공공데이터포털)에서 해당 날짜 접수 단지와 경쟁률을 받아 data/ 폴더에 저장한다.
인증키는 코드에 쓰지 않고 깃허브 Secrets의 DATA_GO_KR_KEY에서 읽는다."""
import datetime as dt, json, os, pathlib, re, sys, time
import urllib.error, urllib.parse, urllib.request

BASE = os.environ.get("API_BASE", "https://api.odcloud.kr/api")
KEY = urllib.parse.unquote(os.environ.get("DATA_GO_KR_KEY", "").strip())
KST = dt.timezone(dt.timedelta(hours=9))
INFO, CMP = "ApplyhomeInfoDetailSvc/v1/", "ApplyhomeInfoCmpetRtSvc/v1/"
# 구분: (공고 목록, 주택형별 분양가, 경쟁률)
KINDS = {
    "APT": ("getAPTLttotPblancDetail", "getAPTLttotPblancMdl", "getAPTLttotPblancCmpet"),
    "잔여세대": ("getRemndrLttotPblancDetail", "getRemndrLttotPblancMdl", "getRemndrLttotPblancCmpet"),
    "임의공급": ("getOPTLttotPblancDetail", "getOPTLttotPblancMdl", "getOPTLttotPblancCmpet"),
    "취소후재공급": (None, None, "getCancResplLttotPblancCmpet"),
}

def call(path, **params):
    q = urllib.parse.urlencode({"serviceKey": KEY, "returnType": "JSON", **params})
    for n in range(3):
        try:
            with urllib.request.urlopen(f"{BASE}/{path}?{q}", timeout=40) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:  # 주소에 인증키가 있으므로 주소는 출력하지 않는다
            if e.code in (401, 403):
                raise RuntimeError(f"{path}: HTTP {e.code} (인증키 오류 또는 이 API 활용신청 안 됨)") from None
            err = f"HTTP {e.code}"
        except Exception as e:
            err = type(e).__name__
        time.sleep(3 * (n + 1))
    raise RuntimeError(f"{path}: {err}")

def rows(path, **cond):
    out, page = [], 1
    while page <= 20:
        d = call(path, page=page, perPage=500, **cond)
        got = d.get("data") or []
        out += got
        if not got or len(out) >= int(d.get("matchCount") or d.get("totalCount") or 0):
            break
        page += 1
    return out

def same(r, no, pb):
    return str(r.get("HOUSE_MANAGE_NO")) == no and str(r.get("PBLANC_NO")) == pb

def window(r):
    """접수 관련 날짜의 처음과 끝"""
    ds = []
    for k, v in r.items():
        if re.search(r"RCEPT|RCPT|RNK", k):
            m = re.fullmatch(r"(\d{4})-?(\d{2})-?(\d{2})", str(v or "").strip())
            if m:
                ds.append("-".join(m.groups()))
    return (min(ds), max(ds)) if ds else None

def main():
    if not KEY:
        sys.exit("DATA_GO_KR_KEY 가 비어 있습니다. 깃허브 Secrets 를 확인하세요.")
    now = dt.datetime.now(KST)
    day = os.environ.get("TARGET_DATE", "").strip() or now.date().isoformat()
    since = (dt.date.fromisoformat(day) - dt.timedelta(days=75)).isoformat()
    res = {"target_date": day, "collected_at": now.isoformat(timespec="seconds"), "errors": [], "listings": []}
    for kind, (detail, model, cmpet) in KINDS.items():
        if not detail:
            continue
        try:
            notices = rows(INFO + detail, **{"cond[RCRIT_PBLANC_DE::GTE]": since})
        except RuntimeError as e:
            res["errors"].append(str(e)); continue
        for r in notices:
            w = window(r)
            if not w or not w[0] <= day <= w[1]:
                continue
            no, pb = str(r.get("HOUSE_MANAGE_NO")), str(r.get("PBLANC_NO"))
            item = {"kind": kind, "name": r.get("HOUSE_NM"), "window": w, "detail": r}
            cond = {"cond[HOUSE_MANAGE_NO::EQ]": no, "cond[PBLANC_NO::EQ]": pb}
            jobs = [("models", INFO + model), ("competition", CMP + cmpet)]
            if kind == "잔여세대":
                jobs.append(("competition_cancel", CMP + KINDS["취소후재공급"][2]))
            for name, path in jobs:
                try:
                    item[name] = [x for x in rows(path, **cond) if same(x, no, pb)]
                except RuntimeError as e:
                    item[name] = []; res["errors"].append(f"{r.get('HOUSE_NM')} {e}")
            res["listings"].append(item)
    text = json.dumps(res, ensure_ascii=False, indent=1)
    if KEY in text:
        sys.exit("결과에 인증키가 섞여 저장을 중단했습니다.")
    out = pathlib.Path("data") / day
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{now:%Y%m%d-%H%M}.json").write_text(text, encoding="utf-8")
    pathlib.Path("data/latest.json").write_text(text, encoding="utf-8")
    print(f"{day} 접수 단지 {len(res['listings'])}곳")
    for i in res["listings"]:
        print("-", i["kind"], i["name"], "경쟁률 행", len(i["competition"]) + len(i.get("competition_cancel", [])))
    for e in res["errors"]:
        print("오류:", e)
    if res["errors"] and not res["listings"]:
        sys.exit(1)

main()
