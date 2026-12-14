"""카카오톡 '친구에게 메시지 보내기'로 아내에게 브리핑 전송.

필요한 GitHub Secrets
  KAKAO_REST_API_KEY    카카오 개발자 앱의 REST API 키
  KAKAO_REFRESH_TOKEN   (setup 워크플로가 자동 등록) 내 계정 리프레시 토큰
  KAKAO_FRIEND_UUID     (setup 워크플로가 자동 등록) 받는 사람 uuid. "me"면 나와의 채팅으로 보냄
  KAKAO_CLIENT_SECRET   (선택) 앱에서 Client Secret을 켰을 때만
  GH_PAT                (권장) 리프레시 토큰이 갱신될 때 Secret을 자동으로 바꿔 넣기 위한 GitHub 토큰

⚠️ 이 저장소는 공개(public)라 Actions 로그를 누구나 볼 수 있다.
   토큰은 절대 print 하지 않고, 런타임에 받은 토큰은 ::add-mask:: 로 가린다.

카카오 리프레시 토큰은 2개월 유효. 만료 1개월 전부터는 갱신할 때 새 토큰이 나오는데,
그걸 KAKAO_NEW_REFRESH_FILE 에 써 두면 워크플로가 GH_PAT로 Secret을 덮어쓴다.
"""
from __future__ import annotations

import json
import os
import sys

import requests

AUTH = "https://kauth.kakao.com/oauth/token"
API = "https://kapi.kakao.com"
LINK = {"web_url": "https://www.weather.go.kr/w/index.do",
        "mobile_web_url": "https://www.weather.go.kr/w/index.do"}
FIX_HINT = ("고치는 법: GitHub → Actions → kakao-setup 을 다시 실행하세요 "
            "(weather-bot/README.md 의 '카카오톡 설정' 참고).")


def _mask(v: str):
    if v and os.environ.get("GITHUB_ACTIONS"):
        print(f"::add-mask::{v}")


def _env(name: str) -> str:
    return os.environ.get(name, "").strip()


def configured() -> bool:
    # KAKAO_ENABLED=false 이면 카톡 발송 중단 (Secrets는 그대로 두고 언제든 다시 켤 수 있음)
    if _env("KAKAO_ENABLED").lower() in ("false", "0", "no", "off"):
        return False
    return all(_env(k) for k in ("KAKAO_REST_API_KEY", "KAKAO_REFRESH_TOKEN", "KAKAO_FRIEND_UUID"))


def _token_req(data: dict) -> dict:
    data = {"client_id": _env("KAKAO_REST_API_KEY"), **data}
    if _env("KAKAO_CLIENT_SECRET"):
        data["client_secret"] = _env("KAKAO_CLIENT_SECRET")
    r = requests.post(AUTH, data=data, timeout=20)
    j = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    for k in ("access_token", "refresh_token"):
        _mask(j.get(k, ""))
    if not r.ok or "access_token" not in j:
        raise RuntimeError(f"카카오 토큰 발급 실패: {j.get('error_code') or r.status_code} "
                           f"{j.get('error_description', r.text[:150])}")
    return j


def _save_new_refresh(token: str):
    path = _env("KAKAO_NEW_REFRESH_FILE")
    if path:
        with open(path, "w") as f:
            f.write(token)
        print("🔄 카카오 리프레시 토큰이 갱신됨 → 워크플로가 Secret 업데이트")


def access_token() -> str:
    j = _token_req({"grant_type": "refresh_token", "refresh_token": _env("KAKAO_REFRESH_TOKEN")})
    if j.get("refresh_token"):  # 만료 1개월 이내일 때만 새로 내려옴
        _save_new_refresh(j["refresh_token"])
    return j["access_token"]


def _check(r: requests.Response, what: str) -> dict:
    try:
        j = r.json()
    except ValueError:
        j = {}
    if not r.ok:
        raise RuntimeError(f"{what} 실패: {j.get('code', r.status_code)} {j.get('msg', r.text[:150])}")
    return j


def send(text: str, token: str | None = None, to: str | None = None):
    token = token or access_token()
    to = to or _env("KAKAO_FRIEND_UUID")
    tpl = {"object_type": "text", "text": text[:200], "link": LINK, "button_title": "기상청 날씨 보기"}
    h = {"Authorization": f"Bearer {token}"}
    if to == "me":
        _check(requests.post(f"{API}/v2/api/talk/memo/default/send", headers=h, timeout=20,
                             data={"template_object": json.dumps(tpl, ensure_ascii=False)}), "나에게 보내기")
        return
    j = _check(requests.post(f"{API}/v1/api/talk/friends/message/default/send", headers=h, timeout=20,
                             data={"receiver_uuids": json.dumps([to]),
                                   "template_object": json.dumps(tpl, ensure_ascii=False)}), "친구에게 보내기")
    if to not in j.get("successful_receiver_uuids", []):
        raise RuntimeError(f"친구에게 보내기 실패: {j.get('failure_info')}")


def friends(token: str) -> list[dict]:
    j = _check(requests.get(f"{API}/v1/api/talk/friends", headers={"Authorization": f"Bearer {token}"},
                            params={"limit": 100}, timeout=20), "친구 목록 조회")
    return j.get("elements", [])


def _hide(name: str) -> str:  # 공개 로그용: 첫 글자만
    return (name[:1] + "*" * max(len(name) - 1, 1)) if name else "?"


def connect_only(code: str, redirect_uri: str):
    """받는 사람(아내) 계정을 앱에 '연결'만 한다.
    카카오는 동의만으로는 연결되지 않고, 인가 코드를 토큰으로 바꿀 때 연결(가입) 처리된다.
    연결돼야 보내는 사람의 친구 목록에 나타난다. 토큰은 저장하지 않고 버린다."""
    j = _token_req({"grant_type": "authorization_code", "code": code.strip(), "redirect_uri": redirect_uri})
    print(f"✅ 받는 사람 계정이 앱에 연결됐어요 (동의한 권한: {j.get('scope', '')})")
    if "friends" not in j.get("scope", ""):
        print("⚠️ 친구목록 권한이 빠져 있어요. 동의 화면에서 '전체 동의'로 다시 해주세요.")
    print("→ 이제 '내 계정' 모드로 본인 코드를 넣어 다시 실행하세요.")


def setup(code: str, redirect_uri: str, friend_name: str, out_dir: str):
    """인가 코드 → 토큰 발급 → 받는 사람 uuid 찾기 → 테스트 발송. 결과는 파일로만 남긴다."""
    j = _token_req({"grant_type": "authorization_code", "code": code.strip(), "redirect_uri": redirect_uri})
    token, refresh = j["access_token"], j.get("refresh_token", "")
    scopes = j.get("scope", "")
    print(f"✅ 토큰 발급 성공 (동의한 권한: {scopes})")

    if friend_name.strip().lower() == "me":
        uuid = "me"
        print("받는 사람: 나와의 채팅(me)")
    else:
        fl = friends(token)
        for f in fl:
            _mask(f.get("uuid", ""))
        print(f"앱에 동의한 카톡 친구 {len(fl)}명: " + ", ".join(_hide(f.get('profile_nickname', '')) for f in fl))
        cand = [f for f in fl if friend_name and friend_name.strip() in f.get("profile_nickname", "")] \
            if friend_name.strip() else fl
        if len(cand) != 1:
            raise SystemExit(
                "❌ 받는 사람을 하나로 정하지 못했어요. "
                + ("친구 목록이 비어 있음 → 먼저 '아내 계정 연결' 모드로 아내 코드를 넣어 실행했는지 확인하세요."
                   if not fl else "friend_name 칸에 아내 카톡 이름(일부)을 넣고 다시 실행하세요."))
        uuid = cand[0]["uuid"]
        print(f"받는 사람: {_hide(cand[0].get('profile_nickname', ''))}")

    send("✅ 날씨 브리핑 연결 테스트\n내일부터 매일 아침 6시 반쯤 여수 날씨를 보내드려요.", token=token, to=uuid)
    print("✅ 테스트 메시지 전송 완료")
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "refresh"), "w") as f:
        f.write(refresh)
    with open(os.path.join(out_dir, "uuid"), "w") as f:
        f.write(uuid)


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "connect":
        connect_only(_env("KAKAO_AUTH_CODE"), _env("KAKAO_REDIRECT_URI") or "https://localhost")
    elif len(sys.argv) >= 2 and sys.argv[1] == "setup":
        setup(_env("KAKAO_AUTH_CODE"), _env("KAKAO_REDIRECT_URI") or "https://localhost",
              _env("KAKAO_FRIEND_NAME"), _env("KAKAO_OUT_DIR") or "kakao_out")
    else:
        print(__doc__)
