"""1주만 사바라 — 피클 미니앱 백엔드.

하는 일은 하나: 하루 한 번 바뀌는 공개 결과 파일(FEED_URL)을 받아 화면에 넘긴다.
사용자 정보는 받지도 저장하지도 밖으로 보내지도 않는다. 바깥으로는 그 주소 하나에 GET만 한다.
"""
import json
import os
import re
import threading
import time
import urllib.request

from flask import Flask, jsonify

HERE = os.path.dirname(os.path.abspath(__file__))
FEED_URL = os.environ.get("SABARA_FEED_URL", "https://raw.githubusercontent.com/sabara-lab/sabara/main/feed.json")   # 공개 결과 파일 주소. 비워 두면 예시 자료를 '예시'라고 밝히고 보여 준다
CACHE = os.path.join(os.environ.get("DATA_DIR") or os.getcwd(), "sabara-feed.json")
LOGOS = os.path.join(HERE, "logos.json")                 # {종목: 로고 그림} — 결과 파일에는 로고가 없다. 없는 종목은 화면이 첫 글자로 그린다
SAMPLE = os.path.join(HERE, "sample.json")
TTL, RETRY, MAX_BYTES = 1800, 60, 4_000_000

DAY = re.compile(r"\d{4}-\d\d-\d\d")
TICKER = re.compile(r"[A-Z][A-Z0-9.\-]{0,9}")
LOGO = re.compile(r"data:image/(?:png|webp);base64,[A-Za-z0-9+/=]{1,40000}")
KEYS = {str(h) for h in (5, *range(10, 121, 10))} | {"now"}

app = Flask(__name__)
_lock = threading.Lock()
_mem = {"doc": None, "next": 0.0}


def _day(v):
    if not isinstance(v, str) or not DAY.fullmatch(v): raise ValueError("날짜")
    return v


def _num(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not -100 <= v <= 10000: raise ValueError("숫자")
    return round(float(v), 1)


def _int(v, top):
    if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= top: raise ValueError("정수")
    return v


def _av(v):
    """최근 3개월(63거래일) 신호마다 1주씩 샀을 때: k = 며칠 전에 샀나, r = 지금 수익률. 금액은 받지 않는다. 없으면 None"""
    if v is None: return None
    k = [_int(x, 62) for x in v["k"]]
    if not k or k != sorted(set(k)): raise ValueError("평단")
    return {"k": k, "r": _num(v["r"])}


def _row(r):
    if not TICKER.fullmatch(r["t"]): raise ValueError("종목")
    logo = r.get("logo") or ""
    return {"t": r["t"], "name": str(r.get("name") or "")[:60], "sector": str(r.get("sector") or "")[:30], "desc": str(r.get("desc") or "")[:300],
            "d": _day(r["d"]), "k": _int(r["k"], 119), "ret": _num(r["ret"]), "n30": _int(r["n30"], 60),
            "c": [_int(x, 400) for x in r["c"][-250:]], "av": _av(r.get("av")),
            "logo": logo if LOGO.fullmatch(logo) else ""}


def _perf(p):
    out = {}
    for key, s in p.items():
        if key not in KEYS or len(s["r"]) != len(s["k"]) or len(s["r"]) > 5000: raise ValueError("성적")
        out[key] = {"r": [_num(x) for x in s["r"]], "k": [_int(x, 119) for x in s["k"]]}
    return out


def clean(d):
    """아는 칸만, 맞는 모양일 때만 통과. 하나라도 이상하면 ValueError·KeyError·TypeError로 전체를 버린다."""
    if d["v"] != 2: raise ValueError("판")
    cal = [_day(x) for x in d["cal"]]
    if not 1 <= len(cal) <= 300 or cal != sorted(set(cal)) or cal[-1] != _day(d["asof"]): raise ValueError("달력")
    return {"v": 2, "asof": d["asof"], "cal": cal,
            "tracks": {k: {"list": [_row(r) for r in d["tracks"][k]["list"]], "perf": _perf(d["tracks"][k]["perf"])} for k in ("short", "mid")}}


def _read(path):
    with open(path, encoding="utf-8") as f: return clean(json.load(f))


def _fetch():
    if not FEED_URL.startswith("https://"): raise ValueError("주소")
    req = urllib.request.Request(FEED_URL, headers={"User-Agent": "sabara-miniapp/1"})
    with urllib.request.urlopen(req, timeout=10) as r: raw = r.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES: raise ValueError("크기")
    return clean(json.loads(raw))


def feed():
    with _lock:
        if _mem["doc"] and time.time() < _mem["next"]: return _mem["doc"]
        if not FEED_URL:
            doc = {**_read(SAMPLE), "sample": True}
            _mem.update(doc=doc, next=time.time() + TTL); return doc
        try:                                         # 피클은 요청마다 이 파일을 새로 띄울 수 있어, 받은 지 얼마 안 된 저장본이 있으면 그것을 쓴다
            left = os.path.getmtime(CACHE) + TTL - time.time()
            if 0 < left <= TTL:
                doc = _read(CACHE); _mem.update(doc=doc, next=time.time() + left); return doc
        except Exception: pass
        try:
            doc = _fetch(); _mem.update(doc=doc, next=time.time() + TTL)
            try:
                with open(CACHE + ".tmp", "w", encoding="utf-8") as f: json.dump(doc, f, ensure_ascii=False)
                os.replace(CACHE + ".tmp", CACHE)
            except OSError: pass
        except Exception as e:                       # 못 받으면 마지막으로 받은 것을 그대로(기준 날짜가 화면에 보인다)
            print("feed:", type(e).__name__)
            if not _mem["doc"]:
                try: _mem["doc"] = _read(CACHE)
                except Exception: return None
            _mem["next"] = time.time() + RETRY
            try: os.utime(CACHE, (time.time(), time.time() - TTL + RETRY))   # 새로 떠도 1분 안에는 다시 묻지 않게
            except OSError: pass
        return _mem["doc"]


def with_logos(d):
    try:
        with open(LOGOS, encoding="utf-8") as f: L = json.load(f)
    except Exception: return d
    pic = lambda r: r["logo"] or (L.get(r["t"]) if LOGO.fullmatch(str(L.get(r["t"]) or "")) else "")
    return {**d, "tracks": {k: {**t, "list": [{**r, "logo": pic(r)} for r in t["list"]]} for k, t in d["tracks"].items()}}


@app.get("/api/feed")
def api_feed():
    d = feed(); d = d and with_logos(d)
    return (jsonify(d), 200, {"Cache-Control": "no-store"}) if d else (jsonify(error="unavailable"), 503)


if __name__ == "__main__":
    from flask import send_file

    @app.get("/")
    def index(): return send_file(os.path.join(HERE, "index.html"))

    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", 8788)))
