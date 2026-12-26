"""data/latest.json 에서 알림 대상(서울 또는 평균 100대 1 초과)을 골라 텔레그램 단체방으로 경쟁률과 기사 초안을 보낸다.
봇 토큰과 방 번호는 깃허브 Secrets(TELEGRAM_TOKEN, TELEGRAM_CHAT_ID)에서만 읽는다.
사용: python notify.py [final]   final = 마지막 회차(대상 없음/실패 알림까지 보냄)"""
import datetime as dt, json, os, pathlib, re, sys, time
import urllib.error, urllib.request

TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
CHAT = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
API = os.environ.get("TELEGRAM_API", "https://api.telegram.org")
TEST = os.environ.get("EVENT", "") != "schedule"
FINAL = "final" in sys.argv[1:]
KST = dt.timezone(dt.timedelta(hours=9))

num = lambda s: float(re.sub(r"[^\d.]", "", str(s or "")) or 0)
def iso(v):
    m = re.fullmatch(r"(\d{4})-?(\d\d)-?(\d\d)", str(v or "").strip())
    return "-".join(m.groups()) if m else ""

# ---------- 표기 ----------
def kor(n):
    n = int(n); a, b = divmod(n, 10000)
    return f"{a}만" + (f" {b}" if b else "") if a else str(b)
def won(man):
    a, b = divmod(int(man), 10000)
    return " ".join(x for x in (f"{a}억" if a else "", f"{b}만" if b else "") if x) + " 원"
def rate(x):
    if 0 < x < 1: return f"{int(x * 100 + 0.5) / 100:.2f}".rstrip("0").rstrip(".") if x >= 0.005 else "0.01 미만"
    return f"{int(x * 10 + 0.5) / 10:.1f}".removesuffix(".0")
def josa(w, a, b):  # 받침 있으면 a, 없으면 b
    x = re.sub(r"[^0-9A-Za-z가-힣]", "", w)[-1:]
    c = ord(x) if x else 0
    if w.endswith("㎡"): return w + b
    return w + (a if (0xAC00 <= c <= 0xD7A3 and (c - 0xAC00) % 28) or x in tuple("LMNRlmnr013678") else b)
def day(d, base):
    d, b = dt.date.fromisoformat(d), dt.date.fromisoformat(base)
    k = (d.year - b.year) * 12 + d.month - b.month
    return f"오는 {d.day}일" if k == 0 else f"다음달 {d.day}일" if k == 1 else f"{d.month}월 {d.day}일"
def labels(tys):
    f = lambda t, p: (lambda m: f"전용 {int(float(m[1]) * 10**p) / 10**p:g}㎡{m[2].strip()}" if m else t)(re.match(r"(\d+\.?\d*)(.*)", t))
    out = {t: f(t, 0) for t in tys}
    return out if len(set(out.values())) == len(tys) else {t: f(t, 2) for t in tys}
def region(addr):
    s = re.sub(r"^(서울|부산|대구|인천|광주|대전|울산)(특별시|광역시)|^(경기|강원|제주|전북|세종)(특별자치도|특별자치시|도)", lambda m: m[1] or m[3], addr or "")
    for a, b in {"충청북도": "충북", "충청남도": "충남", "전라남도": "전남", "경상북도": "경북", "경상남도": "경남", "전라북도": "전북"}.items():
        s = s.replace(a, b, 1) if s.startswith(a) else s
    keep = []
    for i, w in enumerate(s.split()):
        if i and not re.search(r"(시|군|구)$", w): break
        keep.append(w)
    return " ".join(keep)

# ---------- 선별 ----------
def analyze(l, T):
    r, apt, ty = l["detail"], l["kind"] == "APT", {}
    for c in l["competition"] + l.get("competition_cancel", []):
        t = ty.setdefault(c["HOUSE_TY"], {"s": num(c.get("SUPLY_HSHLDCO")), "r1": 0, "r2": 0, "local": 0})
        q, k = num(c.get("REQ_CNT")), str(c.get("SUBSCRPT_RANK_CODE") or 1)
        t["r" + k] += q
        if k == "1" and c.get("RESIDE_SECD") == "01": t["local"] += q
    V = list(ty.values())
    S, A, B, L = (sum(t[k] for t in V) for k in ("s", "r1", "r2", "local"))
    stage, checked, part = None, False, False
    if apt:
        dd = lambda p: sorted({iso(v) for k, v in r.items() if k.startswith(p) and iso(v)})
        d1, d2 = dd("GNRL_RNK1"), dd("GNRL_RNK2")
        checked = T in d1 + d2
        sat = bool(V) and all(t["local"] >= t["s"] * 6 for t in V)
        if T in d1:
            if T != d1[-1]: stage = "1순위 해당지역" if sat or not A else None
            else: stage = None if len(d1) > 1 and sat else "1순위"
        elif T in d2: stage = "2순위" if not V or any(t["r1"] < t["s"] for t in V) else None
        part = (stage == "2순위" and B == 0) or (stage == "1순위" and len(d1) > 1 and A == L)
    elif l["window"][1] == T:
        stage, checked = r.get("HOUSE_SECD_NM") or l["kind"], True
    return dict(stage=stage, checked=checked, S=S, A=A, B=B, ty=ty, avg=A / S if S else 0,
                empty=bool(stage) and (A + B == 0), part=part, seoul=r.get("SUBSCRPT_AREA_CODE_NM") == "서울", apt=apt)

# ---------- 문구 ----------
def compose(l, a, T):
    r, S, A, B = l["detail"], a["S"], a["A"], a["B"]
    full = l["name"].strip()
    name = re.sub(r"(\s*\([^()]*\))+$", "", full).strip() or full
    m = re.search(r"\((\d+)차\)", full); nth = f"{m[1]}차 " if m else ""
    kind = a["stage"].split()[0] if a["apt"] else a["stage"]
    lab = labels(list(a["ty"])); reg = region(r.get("HSSPLY_ADRES")) or r.get("SUBSCRPT_AREA_CODE_NM") or ""
    D = dt.date.fromisoformat(T).day
    ts = sorted(((lab[k], t) for k, t in a["ty"].items()), key=lambda x: -(x[1]["r1"] / x[1]["s"] if x[1]["s"] else 0))
    tr = lambda t: t["r1"] / t["s"] if t["s"] else 0
    top, avg = ts[0], a["avg"]
    two = a["stage"] == "2순위"
    tag = "/".join(x for x in ("서울" if a["seoul"] else "", "100대1↑" if avg > 100 else "") if x)
    line = f"[{tag}] {full}({reg}, {a['stage']})\n공급 {kor(S)}가구에 {'1순위 ' if two else ''}{kor(A)}건, 평균 {rate(avg)}대 1, 최고 {rate(tr(top[1]))}대 1({top[0]})"
    if two: line += f"\n1·2순위 합계 {kor(A + B)}건, {rate((A + B) / S)}대 1"
    hot = avg >= 10
    if two:
        title = f"{reg.split()[0]} {name}, 1·2순위 {kor(S)}가구에 {kor(A + B)}명 접수"
        lead = f"{reg} '{name}' {kor(S)}가구 청약에 1·2순위를 합쳐 {kor(A + B)}명이 신청했다. 평균 경쟁률은 {rate((A + B) / S)}대 1이다."
    else:
        title = f"{reg.split()[0]} {name} {kor(S)}가구에 {kor(A)}명…평균 {rate(avg)}대 1"
        lead = f"{reg} '{name}' {nth}{kind} {kor(S)}가구 청약에 {kor(A)}명이 {'몰렸다' if hot else '신청했다'}. 평균 경쟁률은 {rate(avg)}대 1{'을 기록했다' if hot else '로 집계됐다'}."
    P = [lead]
    if a["apt"]:
        P.append(f"{D}일 한국부동산원 청약홈에 따르면 {josa(name, '은', '는')} 특별공급을 제외한 {kor(S)}가구 모집에 1순위 {kor(A)}건" + (f", 2순위 {kor(B)}건" if two else "") + "이 접수됐다." +
                 (" 해당지역 접수 기준이다." if a["stage"].endswith("해당지역") else ""))
    else:
        P.append(f"{D}일 한국부동산원 청약홈에 따르면 {name} {kor(S)}가구 {a['stage']} 청약에 {kor(A)}건이 접수됐다.")
    one = lambda n, t: f"{josa(n, '은', '는')} {kor(t['s'])}가구 모집에 {kor(t['r1'])}건이 접수돼 {rate(tr(t))}대 1"
    if len(ts) > 1:
        rank = "1순위 " if a["apt"] else ""
        P.append(f"{rank}최고 경쟁률은 {top[0]}에서 나왔다. {kor(top[1]['s'])}가구 모집에 {kor(top[1]['r1'])}건이 접수돼 {rate(tr(top[1]))}대 1을 기록했다.")
        rest = ts[1:4]
        P.append(" ".join(one(n, t) + ("로 집계됐다." if i == 0 else "이다.") for i, (n, t) in enumerate(rest)))
    short = [n for n, t in ts if t["r1"] + t["r2"] < t["s"]]
    if a["apt"] and short: P.append(f"{', '.join(short)} 등 {len(short)}개 주택형은 {'1·2순위' if two else '1순위'}에서 모집 가구 수를 채우지 못했다." if len(short) > 1 else f"{josa(short[0], '은', '는')} {'1·2순위' if two else '1순위'}에서 모집 가구 수를 채우지 못했다.")
    pr = {}
    for x in l.get("models", []):
        if x.get("HOUSE_TY") in lab and num(x.get("LTTOT_TOP_AMOUNT")): pr[x["HOUSE_TY"]] = num(x["LTTOT_TOP_AMOUNT"])
    if pr:
        if len(pr) <= 4: P.append("분양가는 최고가 기준 " + ", ".join(f"{lab[k]} {won(v)}" for k, v in pr.items()) + "이다.")
        else:
            lo, hi = min(pr, key=pr.get), max(pr, key=pr.get)
            P.append(f"분양가는 최고가 기준 {lab[lo]} {won(pr[lo])}부터 {lab[hi]} {won(pr[hi])}까지다.")
    w, c1, c2 = (iso(r.get(k)) for k in ("PRZWNER_PRESNATN_DE", "CNTRCT_CNCLS_BGNDE", "CNTRCT_CNCLS_ENDDE"))
    sch = []
    if w: sch.append(f"당첨자는 {day(w, T)} 발표한다.")
    if c1: sch.append(f"계약은 {day(c1, T)}" + (f"부터 {re.sub('^(오는|다음달) ', '', day(c2, T)) if c1[:7] == c2[:7] else day(c2, T)}까지" if c2 and c2 != c1 else "") + " 진행할 예정이다.")
    if sch: P.append(" ".join(sch))
    ym = re.fullmatch(r"(\d{4})-?(\d\d)", str(r.get("MVN_PREARNGE_YM") or "")); end = []
    if a["apt"] and num(r.get("TOT_SUPLY_HSHLDCO")): end.append(f"특별공급을 포함한 분양 물량은 총 {kor(num(r['TOT_SUPLY_HSHLDCO']))}가구다.")
    if a["apt"] and ym: end.append(f"입주는 {ym[1]}년 {int(ym[2])}월 예정이다.")
    if end: P.append(" ".join(end))
    todo = "단지 개요(동 수·층수·총가구수)" + ("" if a["apt"] else ", 잔여 물량 발생 사유")
    return line, f"[초안] {title}\n\n" + "\n\n".join(P) + f"\n\n---\n공식 API 수치로 자동 작성. 출고 전 청약홈 화면과 대조하고 {todo}를 보강하세요."

# ---------- 전송 ----------
def send(text):
    global CHAT
    if TEST: text = "[시험] " + text
    for n in range(4):
        req = urllib.request.Request(f"{API}/bot{TOKEN}/sendMessage", headers={"Content-Type": "application/json"},
            data=json.dumps({"chat_id": CHAT, "text": text[:4000], "disable_web_page_preview": True}).encode())
        try:
            urllib.request.urlopen(req, timeout=20).read(); return True
        except urllib.error.HTTPError as e:  # 주소에 토큰이 있으므로 주소는 출력하지 않는다
            try: b = json.loads(e.read())
            except Exception: b = {}
            p = b.get("parameters") or {}
            if p.get("migrate_to_chat_id"): CHAT = str(p["migrate_to_chat_id"]); continue
            err = f"HTTP {e.code} {b.get('description', '')}"
            if e.code == 429: time.sleep(min(int(p.get("retry_after", 5)), 60)); continue
            if e.code < 500: break
        except Exception as e: err = type(e).__name__
        time.sleep(3)
    print("텔레그램 전송 실패:", err); return False

def main():
    if not TOKEN or not CHAT: print("텔레그램 설정이 없어 알림을 건너뜀"); return 0
    now = dt.datetime.now(KST); T = os.environ.get("TARGET_DATE", "").strip() or now.date().isoformat()
    f = pathlib.Path("data/latest.json"); d = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    fresh = d.get("target_date") == T
    sf = pathlib.Path("data/sent") / f"{T}.json"
    sent = json.loads(sf.read_text(encoding="utf-8")) if sf.exists() and not TEST else {}
    ok, wait, zero, n = True, False, [], {"APT": 0, "잔여": 0}
    md = f"{int(T[5:7])}월 {int(T[8:])}일"
    for l in d.get("listings", []) if fresh else []:
        a = analyze(l, T); n["APT" if a["apt"] else "잔여"] += a["checked"]
        if not a["stage"]: continue
        if a["empty"] or a["part"]:
            wait = True
            if not (FINAL and a["part"] and not a["empty"]):
                if a["empty"]: zero.append(f"{l['name']}({l['detail'].get('SUBSCRPT_AREA_CODE_NM')})")
                continue
        if not (a["seoul"] or a["avg"] > 100): continue
        key, val = f"{l['kind']}|{l['detail'].get('PBLANC_NO')}|{l['name']}", [a["A"], a["B"]]
        if sent.get(key) == val: continue
        line, draft = compose(l, a, T)
        if send(("[수치 변경] " if key in sent else f"{md} 청약 경쟁률\n") + line) and send(draft): sent[key] = val
        else: ok = False
    bad = not fresh or bool(d.get("errors"))
    if (FINAL or (fresh and not wait and not bad)) and "_end" not in sent:
        t = ""
        if bad: t = f"[경쟁률 알림 실패] {md} 수치를 다 받지 못했습니다. 청약홈에서 직접 확인하세요."
        elif not [k for k in sent if k[0] != "_"] and ok: t = f"{md} 청약홈 경쟁률 알림 대상 없음 (APT 확인 {n['APT']}건, 잔여세대 확인 {n['잔여']}건)"
        if FINAL and zero: t += ("\n" if t else "") + "접수건수 미공개 또는 0건: " + ", ".join(zero)
        if not t or send(t): sent["_end"] = now.strftime("%H:%M")
        else: ok = False
    if sent and not TEST:
        sf.parent.mkdir(parents=True, exist_ok=True); sf.write_text(json.dumps(sent, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0 if ok else 1

if __name__ == "__main__": sys.exit(main())
