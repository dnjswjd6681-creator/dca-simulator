"""여수 아침 기상 브리핑 → 텔레그램.

자료 (모두 공식 1차 자료, 공공데이터포털 인증키 1개로 사용):
  - 기상청 단기예보 / 초단기실황  (VilageFcstInfoService_2.0)
  - 기상청 기상특보 현황           (WthrWrnInfoService)
  - 에어코리아 실시간 측정 / 예보   (ArpltnInforInqireSvc)
인증키(KMA_API_KEY)가 없거나 기상청 서버가 죽으면 Open-Meteo(무료, 모델값)로 대체하고
그 사실을 메시지에 표시한다.

실행:
  python briefing.py            # 텔레그램으로 전송
  python briefing.py --dry-run  # 화면에만 출력
"""
from __future__ import annotations

import math
import os
import re
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from urllib.parse import unquote

import requests

KST = timezone(timedelta(hours=9))

# ── 설정 (GitHub Actions 환경변수로 바꿀 수 있음) ─────────────────────────
PLACE = os.environ.get("PLACE_NAME", "여수시")
LAT = float(os.environ.get("LAT", "34.7604"))     # 여수시청
LON = float(os.environ.get("LON", "127.6622"))
AIR_STATION = os.environ.get("AIR_STATION", "문수동")  # 에어코리아 측정소 (여수: 문수동·광무동·여천동 등)
AIR_REGION = os.environ.get("AIR_REGION", "전남")       # 미세먼지 예보 권역
# 특보 문구에서 내 지역으로 볼 키워드 (육상 + 여수 앞바다)
WARN_KEYWORDS = [k.strip() for k in os.environ.get(
    "WARN_KEYWORDS", "여수,전남동부남해앞바다,남해서부동쪽먼바다,거문도.초도").split(",") if k.strip()]

DATA_GO = "https://apis.data.go.kr"
TIMEOUT = 20


# ── 공통 ──────────────────────────────────────────────────────────────────
def now_kst() -> datetime:
    override = os.environ.get("NOW_KST")  # 테스트용: 2026-12-05T06:20
    return datetime.fromisoformat(override).replace(tzinfo=KST) if override else datetime.now(KST)


def service_key() -> str:
    raw = os.environ.get("KMA_API_KEY", "").strip()
    # 포털의 'Encoding' 키(%2B 등 포함)를 넣었어도 'Decoding' 키로 바꿔서 쓴다 (requests가 다시 인코딩함)
    return unquote(raw) if "%" in raw else raw


def data_go(path: str, params: dict) -> dict:
    key = service_key()
    if not key:
        raise RuntimeError("KMA_API_KEY 없음")
    params = {"serviceKey": key, **params}
    last = None
    for base in (DATA_GO, DATA_GO.replace("https", "http")):
        try:
            r = requests.get(base + path, params=params, timeout=TIMEOUT)
            r.raise_for_status()
            if r.text.lstrip().startswith("<"):  # 키 오류 등은 XML로 옴
                msg = re.search(r"<(returnAuthMsg|resultMsg)>([^<]+)", r.text)
                raise RuntimeError(f"API 오류: {msg.group(2) if msg else r.text[:120]}")
            j = r.json()
            head = j.get("response", {}).get("header", {})
            if head.get("resultCode") not in (None, "00"):
                raise RuntimeError(f"API 오류 {head.get('resultCode')}: {head.get('resultMsg')}")
            return j
        except Exception as e:  # https 실패 시 http 한 번 더
            last = e
    raise RuntimeError(str(last))


def items(j: dict) -> list[dict]:
    body = j.get("response", {}).get("body", {})
    it = body.get("items") or []
    if isinstance(it, dict):
        it = it.get("item", [])
    return it if isinstance(it, list) else [it]


def latlon_to_grid(lat: float, lon: float) -> tuple[int, int]:
    """기상청 동네예보 격자(nx, ny) 변환 (기상청 공식 LCC 공식)."""
    RE, GRID, SLAT1, SLAT2, OLON, OLAT, XO, YO = 6371.00877, 5.0, 30.0, 60.0, 126.0, 38.0, 43, 136
    D = math.pi / 180
    re_, s1, s2, ol, oa = RE / GRID, SLAT1 * D, SLAT2 * D, OLON * D, OLAT * D
    sn = math.log(math.cos(s1) / math.cos(s2)) / math.log(
        math.tan(math.pi / 4 + s2 / 2) / math.tan(math.pi / 4 + s1 / 2))
    sf = math.tan(math.pi / 4 + s1 / 2) ** sn * math.cos(s1) / sn
    ro = re_ * sf / math.tan(math.pi / 4 + oa / 2) ** sn
    ra = re_ * sf / math.tan(math.pi / 4 + lat * D / 2) ** sn
    th = (lon * D - ol + math.pi) % (2 * math.pi) - math.pi
    th *= sn
    return int(ra * math.sin(th) + XO + 0.5), int(ro - ra * math.cos(th) + YO + 0.5)


# ── 해석 도우미 ────────────────────────────────────────────────────────────
SKY = {"1": "맑음", "3": "구름많음", "4": "흐림"}
PTY = {"0": "", "1": "비", "2": "비/눈", "3": "눈", "4": "소나기", "5": "빗방울", "6": "빗방울눈날림", "7": "눈날림"}
DIRS = ["북", "북동", "동", "남동", "남", "남서", "서", "북서"]


def wind_dir(deg) -> str:
    try:
        return DIRS[int((float(deg) + 22.5) // 45) % 8] + "풍"
    except (TypeError, ValueError):
        return ""


def wind_word(ms: float) -> str:
    if ms >= 14:
        return "매우 강함(강풍특보급)"
    if ms >= 9:
        return "강함(우산 뒤집힘)"
    if ms >= 4:
        return "약간 강함"
    return "약함"


def to_f(v):
    try:
        return float(str(v).replace("mm", "").replace("cm", "").strip())
    except ValueError:
        return None


GRADE = {"1": "좋음", "2": "보통", "3": "나쁨", "4": "매우나쁨"}


def pm_grade(kind: str, v: float | None) -> str:
    if v is None:
        return "?"
    cuts = (30, 80, 150) if kind == "pm10" else (15, 35, 75)
    return ["좋음", "보통", "나쁨", "매우나쁨"][sum(v > c for c in cuts)]


# ── 1. 기상청 단기예보 ────────────────────────────────────────────────────
def kma_forecast(now: datetime) -> dict:
    nx, ny = latlon_to_grid(LAT, LON)
    # 발표: 02,05,08,11,14,17,20,23시 (+10분 후 조회 가능)
    t = now - timedelta(minutes=15)
    slots = [h for h in (2, 5, 8, 11, 14, 17, 20, 23) if h <= t.hour]
    base = t.replace(hour=slots[-1]) if slots else (t - timedelta(days=1)).replace(hour=23)
    # 오늘 최저기온(TMN)은 02시 발표에 들어 있으므로 02시 발표를 쓴다 (05시 이후 아침에도)
    if now.date() == base.date() and base.hour >= 2 and now.hour < 12:
        base = base.replace(hour=2)
    j = data_go("/1360000/VilageFcstInfoService_2.0/getVilageFcst", {
        "pageNo": 1, "numOfRows": 1000, "dataType": "JSON",
        "base_date": base.strftime("%Y%m%d"), "base_time": base.strftime("%H00"), "nx": nx, "ny": ny})
    today, tmr = now.strftime("%Y%m%d"), (now + timedelta(days=1)).strftime("%Y%m%d")
    days: dict[str, dict[str, dict]] = {today: {}, tmr: {}}
    for it in items(j):
        if it["fcstDate"] in days:
            days[it["fcstDate"]].setdefault(it["fcstTime"], {})[it["category"]] = it["fcstValue"]
    return {"hours": dict(sorted(days[today].items())), "hours_tmr": dict(sorted(days[tmr].items())),
            "base": base.strftime("%m/%d %H:00"), "grid": (nx, ny)}


def kma_now(now: datetime) -> dict:
    nx, ny = latlon_to_grid(LAT, LON)
    t = now - timedelta(minutes=45)  # 매시 정각 자료가 40분쯤 올라옴
    j = data_go("/1360000/VilageFcstInfoService_2.0/getUltraSrtNcst", {
        "pageNo": 1, "numOfRows": 100, "dataType": "JSON",
        "base_date": t.strftime("%Y%m%d"), "base_time": t.strftime("%H00"), "nx": nx, "ny": ny})
    d = {it["category"]: it["obsrValue"] for it in items(j)}
    d["_time"] = t.strftime("%H:00")
    return d


def summarize_forecast(hrs: dict, cur: dict | None) -> tuple[list[str], dict]:
    if not hrs:
        return ["  예보 자료 없음"], {}
    future = {h: v for h, v in hrs.items() if int(h[:2]) >= 6}
    tmps = [to_f(v.get("TMP")) for v in hrs.values() if v.get("TMP") is not None]
    tmn = next((to_f(v["TMN"]) for v in hrs.values() if "TMN" in v), None)
    tmx = next((to_f(v["TMX"]) for v in hrs.values() if "TMX" in v), None)
    tmn = tmn if tmn is not None else (min(tmps) if tmps else None)
    tmx = tmx if tmx is not None else (max(tmps) if tmps else None)
    pops = [int(v.get("POP", 0)) for v in future.values()]
    winds = [(to_f(v.get("WSD")) or 0, v.get("VEC")) for v in future.values()]
    wmax, wvec = max(winds, key=lambda x: x[0]) if winds else (0, None)
    waves = [to_f(v.get("WAV")) for v in future.values() if to_f(v.get("WAV")) is not None]
    rain_hours = [h for h, v in future.items() if v.get("PTY", "0") != "0"]
    pcp = [v.get("PCP") for v in future.values() if v.get("PCP") not in (None, "강수없음")]
    sno = [v.get("SNO") for v in future.values() if v.get("SNO") not in (None, "적설없음")]

    def part(name, lo, hi):
        sel = {h: v for h, v in future.items() if lo <= int(h[:2]) < hi}
        if not sel:
            return None
        ptys = [PTY.get(v.get("PTY", "0"), "") for v in sel.values() if v.get("PTY", "0") != "0"]
        sky = Counter(SKY.get(v.get("SKY", ""), "?") for v in sel.values()).most_common(1)[0][0]
        pop = max(int(v.get("POP", 0)) for v in sel.values())
        temps = [to_f(v.get("TMP")) for v in sel.values() if v.get("TMP")]
        w = Counter(ptys).most_common(1)[0][0] if ptys else sky
        t = f"{min(temps):.0f}~{max(temps):.0f}℃" if temps else ""
        return f"  {name} {w} {t} · 강수확률 {pop}%"

    lines = []
    if cur:
        rn1 = cur.get("RN1", "0")
        now_w = PTY.get(cur.get("PTY", "0"), "") or "강수 없음"
        lines.append(f"🌡 지금({cur['_time']} 관측) {cur.get('T1H', '?')}℃ · {now_w}"
                     + (f" {rn1}mm/h" if now_w != "강수 없음" else "")
                     + f" · 습도 {cur.get('REH', '?')}% · {wind_dir(cur.get('VEC'))} {cur.get('WSD', '?')}m/s")
    if tmn is not None and tmx is not None:
        lines.append(f"🌡 최저 {tmn:.0f}℃ / 최고 {tmx:.0f}℃  (일교차 {tmx - tmn:.0f}℃)")
    for p in (part("오전", 6, 12), part("오후", 12, 18), part("저녁", 18, 24)):
        if p:
            lines.append(p)
    if rain_hours:
        rng = f"{rain_hours[0][:2]}시~{int(rain_hours[-1][:2]) + 1}시"
        amt = f", 시간당 최대 {max(pcp, key=lambda s: to_f(re.sub(r'[^0-9.]', '', s) or 0) or 0)}" if pcp else ""
        lines.append(f"☔ 비/눈 예상 시간: {rng}{amt}")
    if sno:
        lines.append(f"❄️ 신적설: {', '.join(sorted(set(sno)))}")
    lines.append(f"🌬 바람 최대 {wmax:.0f}m/s {wind_dir(wvec)} — {wind_word(wmax)}")
    if waves:
        lines.append(f"🌊 파고(앞바다) 최대 {max(waves):.1f}m" + (" — 배 운항 확인 필요" if max(waves) >= 2 else ""))
    facts = {"pop": max(pops) if pops else 0, "wind": wmax, "tmn": tmn, "tmx": tmx,
             "rain": bool(rain_hours), "wave": max(waves) if waves else None,
             "rain_range": f"{rain_hours[0][:2]}~{int(rain_hours[-1][:2]) + 1}시" if rain_hours else ""}
    return lines, facts


# ── 2. 기상특보 ────────────────────────────────────────────────────────────
def kma_warnings() -> tuple[list[str], list[str]]:
    j = data_go("/1360000/WthrWrnInfoService/getPwnStatus", {"pageNo": 1, "numOfRows": 10, "dataType": "JSON"})
    it = items(j)
    if not it:
        return [], []
    it = it[0]

    def pick(text: str) -> list[str]:
        out = []
        for line in re.split(r"\r?\n|(?=o\s)", text or ""):
            line = line.strip(" o\t")
            if not line or ":" not in line:
                continue
            name, area = line.split(":", 1)
            hits = [k for k in WARN_KEYWORDS if k in area]
            if hits:
                out.append(f"{name.strip()} ({', '.join(hits)})")
        return out

    return pick(it.get("t6", "")), pick(it.get("t7", ""))  # 발효중, 예비특보


# ── 3. 미세먼지 ───────────────────────────────────────────────────────────
def air_now() -> dict:
    j = data_go("/B552584/ArpltnInforInqireSvc/getMsrstnAcctoRltmMesureDnsty", {
        "returnType": "json", "numOfRows": 3, "pageNo": 1,
        "stationName": AIR_STATION, "dataTerm": "DAILY", "ver": "1.3"})
    for it in items(j):  # 점검 중('-')이면 바로 이전 시간 값 사용
        if to_f(it.get("pm10Value")) is not None or to_f(it.get("pm25Value")) is not None:
            return it
    raise RuntimeError("측정값 없음 (점검 중)")


def air_forecast(now: datetime) -> dict[str, str]:
    out = {}
    for code in ("PM10", "PM25"):
        j = data_go("/B552584/ArpltnInforInqireSvc/getMinuDustFrcstDspth", {
            "returnType": "json", "numOfRows": 20, "pageNo": 1,
            "searchDate": now.strftime("%Y-%m-%d"), "InformCode": code})
        for suffix, day in (("", now), ("_tmr", now + timedelta(days=1))):
            rows = [i for i in items(j) if i.get("informData") == day.strftime("%Y-%m-%d")]
            if not rows:
                continue
            latest = max(rows, key=lambda i: i.get("dataTime", ""))
            m = re.search(AIR_REGION + r"\s*:\s*([^,]+)", latest.get("informGrade", ""))
            if m:
                out[code + suffix] = m.group(1).strip()
            if not suffix:
                out[code + "_cause"] = latest.get("informCause", "").replace("○", "").strip()
    return out


# ── 대체 자료: Open-Meteo (키 불필요, 모델 예측값) ─────────────────────────
def openmeteo(now: datetime, day: int = 0) -> tuple[list[str], dict]:
    """day=0 오늘, day=1 내일."""
    r = requests.get("https://api.open-meteo.com/v1/forecast", timeout=TIMEOUT, params={
        "latitude": LAT, "longitude": LON, "timezone": "Asia/Seoul", "forecast_days": 2,
        "hourly": "temperature_2m,precipitation_probability,precipitation,wind_speed_10m,wind_direction_10m",
        "daily": "temperature_2m_min,temperature_2m_max", "wind_speed_unit": "ms"}).json()
    h, d = r["hourly"], r["daily"]
    date = d["time"][day]
    idx = [i for i, t in enumerate(h["time"]) if t.startswith(date) and int(t[11:13]) >= 6]
    pop = max(h["precipitation_probability"][i] or 0 for i in idx)
    wi = max(idx, key=lambda i: h["wind_speed_10m"][i])
    rain = [h["time"][i][11:13] for i in idx if (h["precipitation"][i] or 0) > 0.1]
    tmn, tmx = d["temperature_2m_min"][day], d["temperature_2m_max"][day]
    lines = [f"🌡 최저 {tmn:.0f}℃ / 최고 {tmx:.0f}℃  (일교차 {tmx - tmn:.0f}℃)",
             f"☔ 강수확률 최대 {pop}%" + (f", 비 예상 {rain[0]}시~{int(rain[-1]) + 1}시" if rain else ""),
             f"🌬 바람 최대 {h['wind_speed_10m'][wi]:.0f}m/s {wind_dir(h['wind_direction_10m'][wi])} — "
             f"{wind_word(h['wind_speed_10m'][wi])}"]
    return lines, {"pop": pop, "wind": h["wind_speed_10m"][wi], "tmn": tmn, "tmx": tmx, "rain": bool(rain), "wave": None,
                   "rain_range": f"{rain[0]}~{int(rain[-1]) + 1}시" if rain else ""}


def openmeteo_air() -> dict:
    r = requests.get("https://air-quality-api.open-meteo.com/v1/air-quality", timeout=TIMEOUT, params={
        "latitude": LAT, "longitude": LON, "timezone": "Asia/Seoul", "current": "pm10,pm2_5"}).json()
    c = r["current"]
    return {"pm10Value": c["pm10"], "pm25Value": c["pm2_5"], "dataTime": c["time"].replace("T", " "), "_model": True}


# ── 조립 ──────────────────────────────────────────────────────────────────
def advice(facts: dict, warns: list, grades: tuple) -> list[str]:
    todo = []
    if warns:
        todo.append("⚠️ 특보 발효 중")
    if facts.get("rain") or facts.get("pop", 0) >= 60:
        todo.append("☂️ 우산 챙기기")
    elif facts.get("pop", 0) >= 30:
        todo.append("🌂 작은 우산 권장")
    if facts.get("wind", 0) >= 9:
        todo.append("🌬 강풍 주의")
    if (facts.get("wave") or 0) >= 2:
        todo.append("⛴ 해상 운항 확인")
    if any(g in ("나쁨", "매우나쁨") for g in grades):
        todo.append("😷 마스크")
    if facts.get("tmn") is not None and facts["tmn"] <= 0:
        todo.append("🧤 영하·빙판 주의")
    if facts.get("tmn") is not None and facts.get("tmx") is not None and facts["tmx"] - facts["tmn"] >= 10:
        todo.append("🧥 일교차 큼(겉옷)")
    return todo


def build(now: datetime) -> tuple[str, str]:
    """(텔레그램용 전체 브리핑, 카카오톡용 200자 요약)을 돌려준다."""
    notes: list[str] = []
    sources: list[str] = []

    # 특보
    warn_now, warn_pre, warn_err = [], [], None
    try:
        warn_now, warn_pre = kma_warnings()
        sources.append("기상청 특보")
    except Exception as e:
        warn_err = str(e)

    # 날씨
    try:
        fc = kma_forecast(now)
        cur = None
        try:
            cur = kma_now(now)
        except Exception as e:
            notes.append(f"현재 관측 수집 실패: {e}")
        wx_lines, facts = summarize_forecast(fc["hours"], cur)
        tmr_lines, tmr_facts = summarize_forecast(fc["hours_tmr"], None)
        sources.append(f"기상청 단기예보({fc['base']} 발표)")
    except Exception as e:
        notes.append(f"기상청 예보 수집 실패 → Open-Meteo 모델값으로 대체 ({e})")
        try:
            wx_lines, facts = openmeteo(now, 0)
            tmr_lines, tmr_facts = openmeteo(now, 1)
            sources.append("Open-Meteo(모델, 보조)")
        except Exception as e2:
            wx_lines, facts = [f"⚠️ 날씨 자료 수집 실패: {str(e2)[:120]}"], {}
            tmr_lines, tmr_facts = ["⚠️ 내일 날씨 자료 수집 실패"], {}

    # 미세먼지
    air, fcst = None, {}
    try:
        air = air_now()
        sources.append(f"에어코리아 {AIR_STATION} 측정소")
    except Exception as e:
        notes.append(f"에어코리아 실시간 실패 → 모델값 대체 ({e})")
        try:
            air = openmeteo_air()
        except Exception:
            pass
    try:
        fcst = air_forecast(now)
    except Exception as e:
        notes.append(f"미세먼지 예보 수집 실패: {e}")

    pm10, pm25 = (to_f(air.get("pm10Value")), to_f(air.get("pm25Value"))) if air else (None, None)
    g10 = fcst.get("PM10") or pm_grade("pm10", pm10)
    g25 = fcst.get("PM25") or pm_grade("pm25", pm25)

    # 한 줄 결론
    todo = advice(facts, warn_now, (g10, g25))
    if not facts or warn_err:
        todo.append("❓ 일부 자료 수집 실패 — 기상청 앱으로 확인")
    elif not todo:
        todo.append("✅ 특이사항 없음")

    wd = "월화수목금토일"[now.weekday()]
    out = [f"🌅 {PLACE} 아침 날씨 브리핑", f"{now:%Y-%m-%d}({wd}) {now:%H:%M} 기준", "",
           "【결론】 " + " · ".join(todo), "", "【특보】"]
    if warn_err:
        out.append(f"  ⚠️ 특보 조회 실패 — 기상청 앱으로 직접 확인하세요 ({warn_err[:120]})")
    else:
        out += [f"  🚨 발효 중: {w}" for w in warn_now] or ["  발효 중인 특보 없음"]
        out += [f"  🔔 예비특보: {w}" for w in warn_pre]
    out += ["", "【오늘 날씨】"] + wx_lines + ["", "【미세먼지】"]
    if air:
        tag = " (모델 추정값)" if air.get("_model") else f" ({AIR_STATION}, {air.get('dataTime', '')[-5:]} 측정)"
        out.append(f"  미세먼지(PM10) {f'{pm10:.0f}' if pm10 is not None else '-'}㎍/㎥ {pm_grade('pm10', pm10)}"
                   f" · 초미세(PM2.5) {f'{pm25:.0f}' if pm25 is not None else '-'}㎍/㎥ {pm_grade('pm25', pm25)}{tag}")
    if fcst.get("PM10") or fcst.get("PM25"):
        out.append(f"  오늘 {AIR_REGION} 예보: 미세 {fcst.get('PM10', '?')} / 초미세 {fcst.get('PM25', '?')}")
        cause = fcst.get("PM10_cause") or fcst.get("PM25_cause")
        if cause:
            out.append(f"  └ {cause[:120]}")
    if not air and not fcst:
        out.append("  ⚠️ 미세먼지 자료 수집 실패")

    tmr = now + timedelta(days=1)
    tg10, tg25 = fcst.get("PM10_tmr", "?"), fcst.get("PM25_tmr", "?")
    tmr_todo = advice(tmr_facts, [], (tg10, tg25)) if tmr_facts else []
    out += ["", f"【내일 {tmr:%m/%d}({'월화수목금토일'[tmr.weekday()]}) 날씨】",
            "  👉 " + (" · ".join(tmr_todo) if tmr_todo else ("특이사항 없음" if tmr_facts else "자료 없음"))]
    out += tmr_lines
    if fcst.get("PM10_tmr") or fcst.get("PM25_tmr"):
        out.append(f"😷 내일 {AIR_REGION} 미세먼지 예보: 미세 {tg10} / 초미세 {tg25}")
    if warn_pre:
        out.append("🔔 위 예비특보도 함께 확인")
    out += ["", "출처: " + ", ".join(sources)]
    if notes:
        out += ["", "참고(수집 문제):"] + [f"- {n[:160]}" for n in notes]
    out.append("상세: https://www.weather.go.kr  |  https://www.airkorea.or.kr")
    return "\n".join(out), short_text(now, wd, todo, warn_now, warn_err, facts, g10, g25)


def short_text(now, wd, todo, warn_now, warn_err, facts, g10, g25) -> str:
    """카카오톡 기본 텍스트 템플릿은 200자 제한 → 핵심만."""
    L = [f"🌅 {PLACE} {now:%m/%d}({wd}) 날씨"]
    if warn_err:
        L.append("특보: 조회 실패(기상청 앱 확인)")
    else:
        L.append("🚨 " + ", ".join(w.split(" (")[0] for w in warn_now) if warn_now else "특보: 없음")
    if facts:
        if facts.get("tmn") is not None and facts.get("tmx") is not None:
            L.append(f"🌡 최저 {facts['tmn']:.0f}℃ / 최고 {facts['tmx']:.0f}℃")
        rain = f"☔ 비 {facts['rain_range']} " if facts.get("rain_range") else "☔ "
        L.append(f"{rain}강수확률 {facts.get('pop', 0)}%")
        L.append(f"🌬 바람 최대 {facts.get('wind', 0):.0f}m/s")
    L.append(f"😷 미세 {g10} · 초미세 {g25}")
    L.append("👉 " + " · ".join(t.split(" ", 1)[-1] for t in todo))
    text = "\n".join(L)
    return text if len(text) <= 200 else text[:197] + "…"


def send_telegram(text: str):
    raw = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    m = re.search(r"\d{6,}:[A-Za-z0-9_\-]{30,}", raw)
    token = m.group(0) if m else raw
    r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage", timeout=30, data={
        "chat_id": os.environ["TELEGRAM_CHAT_ID"].strip(), "text": text[:4000],
        "disable_web_page_preview": "true"})
    if not r.ok:
        raise RuntimeError(f"텔레그램 전송 실패: {r.status_code} {r.text[:200]}")


if __name__ == "__main__":
    import kakao

    msg, short = build(now_kst())
    print(msg)
    print("\n── 카카오톡용 요약 ──\n" + short)
    if "--dry-run" in sys.argv:
        sys.exit(0)

    failed = []
    try:
        send_telegram(msg)
        print("\n✅ 텔레그램 전송 완료")
    except Exception as e:
        failed.append(f"텔레그램: {e}")

    if kakao.configured():
        try:
            kakao.send(short)
            print("✅ 카카오톡 전송 완료")
        except Exception as e:
            # 카톡 실패는 실행 실패로 치지 않는다 (텔레그램이 갔으면 '오늘 보냄'으로 기록돼야
            # 늦게 도는 GitHub 예비 실행이 텔레그램을 또 보내지 않음). 대신 텔레그램으로 알린다.
            print(f"❌ 카카오톡: {e}")
            try:  # 카톡이 실패하면 텔레그램으로 알려준다
                send_telegram(f"⚠️ 아내 카톡 브리핑 전송 실패 (텔레그램 브리핑은 정상)\n{str(e)[:300]}\n\n{kakao.FIX_HINT}")
            except Exception:
                pass
    else:
        print("ℹ️ 카카오톡 설정 없음 → 건너뜀")

    if failed:
        print("\n".join("❌ " + f for f in failed))
        sys.exit(1)
