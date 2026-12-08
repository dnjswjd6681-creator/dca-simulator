# 여수 아침 날씨 브리핑 봇

매일 **06:20 KST**에 GitHub Actions가 실행 → **텔레그램(나, 전체 브리핑)** + **카카오톡(아내, 200자 요약)** (보통 6:25~6:40 도착).

## 담는 내용 (모두 공식 1차 자료)
| 항목 | 출처 |
|---|---|
| 기상특보 (발효 중 + 예비특보, 여수·여수 앞바다만 골라냄) | 기상청 기상특보 API |
| 최저/최고기온, 오전·오후·저녁 날씨, 강수확률·강수시간·강수량, 바람, 파고 | 기상청 단기예보 (02시 발표) |
| 현재 기온·바람·습도 | 기상청 초단기실황 |
| 미세먼지·초미세먼지 실측 | 에어코리아 문수동 측정소 |
| 오늘 미세먼지 예보 (전남 권역) | 에어코리아 예보 |

기상청 서버 장애 시 Open-Meteo(모델 예측값)로 대체하고 메시지에 표시.

## 설정 (1회, 약 10분)
1. https://www.data.go.kr 회원가입 → 아래 3개 API 각각 **활용신청** (자동승인, 무료)
   - 기상청_단기예보 ((구)_동네예보) 조회서비스
   - 기상청_기상특보 조회서비스
   - 한국환경공단_에어코리아_대기오염정보
2. 마이페이지 → 개인 API 인증키 → **Decoding** 키 복사 (Encoding 키여도 자동 처리)
   - ⚠️ 신청 직후 1~2시간은 "SERVICE_KEY_IS_NOT_REGISTERED" 오류가 날 수 있음 (정상, 기다리면 됨)
3. GitHub 저장소 → Settings → Secrets and variables → Actions → New secret
   - 이름 `KMA_API_KEY`, 값 = 위 인증키
   - 텔레그램(`TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`)은 content-bot 것을 그대로 씀
4. Actions 탭 → weather-bot → Run workflow 로 바로 테스트

## 바꾸고 싶을 때 (workflow의 env에 추가)
- `AIR_STATION`: 집 근처 측정소 (여수: 문수동, 광무동, 여천동, 월내동, 덕충동 등)
- `LAT`, `LON`: 집 좌표 (기본 여수시청)

---

## 카카오톡 설정 (아내에게 보내기, 1회 약 20분)

**방식:** 카카오 공식 "친구에게 메시지 보내기" API. 내 카톡 계정이 보낸 메시지로 아내 카톡에 도착(알림 울림).
- 무료. 다만 개인(비즈 아님) 앱은 **앱 팀원으로 등록된 사람끼리만** 보낼 수 있어서 아내를 팀원으로 초대해야 함.
- 카톡 기본 템플릿은 **글자수 200자 제한** → 아내에겐 요약본 + "기상청 날씨 보기" 버튼이 감.
- 카톡 전송이 실패하면 내 텔레그램으로 "카톡 전송 실패" 알림이 옴.

### 1) 카카오 개발자 앱 만들기 — https://developers.kakao.com
1. 로그인 → 내 애플리케이션 → **애플리케이션 추가** (이름 예: 여수날씨, 개인용)
2. **앱 키 → REST API 키** 복사
3. **카카오 로그인 → 활성화 ON**, **Redirect URI**에 `https://localhost` 등록
4. **카카오 로그인 → 동의항목**:
   - "카카오톡 메시지 전송(talk_message)" → 선택 동의
   - "카카오 서비스 내 친구목록(friends)" → 선택 동의
5. **플랫폼 → Web → 사이트 도메인**에 `https://www.weather.go.kr` 등록 (메시지 버튼 링크용)
6. **팀원 관리 → 팀원 초대**: 아내 카카오계정 이메일 입력 → 아내가 초대 메일에서 **수락**
   - (참고) 카카오 콘솔 메뉴 이름은 바뀔 수 있음. 위 이름이 안 보이면 비슷한 메뉴를 찾으면 됨.

### 2) 아내도 한 번 동의하기 (필수)
친구 목록에는 **같은 앱에 동의한 친구만** 나옵니다. 아내 폰(또는 아내 계정 로그인 브라우저)에서 아래 주소를 열고 동의 → `localhost` 접속 오류 페이지가 뜨면 정상, 그냥 닫으면 끝.
```
https://kauth.kakao.com/oauth/authorize?response_type=code&redirect_uri=https://localhost&scope=talk_message,friends&client_id=여기에_REST_API_키
```

### 3) GitHub Secrets 등록 (Settings → Secrets and variables → Actions)
| 이름 | 값 |
|---|---|
| `KAKAO_REST_API_KEY` | 1-2에서 복사한 REST API 키 |
| `GH_PAT` | 아래 "GH_PAT 만들기" |
| `KAKAO_CLIENT_SECRET` | (앱 보안 메뉴에서 Client Secret을 켠 경우만) |

**GH_PAT 만들기:** GitHub → 오른쪽 위 프로필 → Settings → Developer settings → Personal access tokens → **Fine-grained tokens → Generate**
- Repository access: **Only select repositories → dca-simulator**
- Permissions → Repository → **Secrets: Read and write** (다른 권한은 주지 말 것)
- 만료: 1년 → 만료되면 새로 만들어 교체

왜 필요? 카톡 토큰은 2개월마다 바뀌는데, 이 토큰이 있으면 봇이 Secret을 스스로 갱신해서 **다시 설정할 일이 없음.**

### 4-0) 아내 계정 연결 (먼저!)
카카오는 '동의'만으로는 연결이 안 되고, 코드를 토큰으로 바꿔야 연결됩니다. 연결돼야 내 친구 목록에 나타나요.
1. 시크릿 창에서 **아내 계정**으로 연결 주소 열기 → 전체 동의 → 주소창의 `code=` 뒷부분 복사
2. Actions → kakao-setup → Run workflow → mode: **아내 계정 연결**, code: 아내 코드
3. 성공하면 아내 카카오계정 '연결된 서비스'에 여수날씨가 보임

### 4) 내 계정으로 연결 (kakao-setup 실행)
1. **내** 카톡 계정으로 2)와 같은 주소 열기 → 동의
2. 주소창이 `https://localhost/?code=XXXXXXXX` 로 바뀜 → **`code=` 뒤 부분만** 복사 (10분 안에 써야 함, 1회용)
3. GitHub → Actions → **kakao-setup → Run workflow**
   - code: 복사한 코드
   - friend_name: 아내 카톡 이름 일부 (앱에 동의한 친구가 아내 1명뿐이면 비워도 됨)
4. 아내 카톡에 "✅ 날씨 브리핑 연결 테스트"가 오면 성공. 끝!

### 잘 안 될 때
| 증상 | 원인/해결 |
|---|---|
| 친구 목록 0명 | 아내가 팀원 초대 수락 + 2) 동의를 했는지, 서로 카톡 친구인지 확인 |
| `KOE320` / invalid_grant | 코드가 만료(10분)·재사용됨 → 4)-1부터 다시 |
| `-402` 권한 오류 | 동의항목(talk_message, friends) 설정/동의 누락 |
| friends 동의항목을 켤 수 없음 | **대안:** 아내 계정으로 4)를 진행하고 friend_name에 `me` 입력 → 아내 "나와의 채팅"으로 감 (단, 나와의 채팅은 알림이 안 울릴 수 있음) |

⚠️ 이 저장소는 **공개(public)** 입니다. 토큰은 로그에 가려지도록(마스킹) 만들었지만, Secret 값을 코드나 이슈에 직접 붙여넣지 마세요.
