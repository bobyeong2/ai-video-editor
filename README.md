# AI Video Editor Studio

게임 스트리머의 VOD(다시보기)를 분석해서 하이라이트가 될 만한 구간을 자동으로 찾아주고, 사람이 검토·승인한 뒤 합본 영상으로 만들어주는 도구입니다. 완성된 결과물을 프리미어 같은 영상 편집기로 넘기기 전 단계의 사전 작업(전처리) 도구에 가깝습니다.

## 하는 일
- VOD 파일 업로드 또는 공개 다시보기 URL로 영상 등록
- 음량·발화량·화면 변화 신호를 분석해 하이라이트 후보 자동 탐지 (선택적으로 한국어 음성 인식까지)
- 후보를 검토하며 원하는 구간을 합본 구성 목록에 담고, 검토자 승인을 받은 뒤 합본 영상 생성
- 완성된 합본과 함께 자막 파일(SRT), 편집 타임라인(EDL) 등 부가 자료 내보내기

## 실행 환경
- Windows, Python 3.12
- 패키지/실행 관리: [uv](https://docs.astral.sh/uv/)
- FFmpeg / FFprobe (PATH에 등록 필요)
- 서버: FastAPI + 바닐라 JS 프론트엔드 (별도 번들러 없이 정적 파일로 서빙)

## 프로젝트 구조
```
app/
├── web.py              # FastAPI 앱 진입점, 라우터 등록
├── web_jobs.py          # 분석/내보내기 작업 큐 및 워커
├── web_media.py          # 업로드·카탈로그·합본 구성 승인
├── access.py             # 로그인, 조직·역할 기반 권한
├── candidates.py          # 하이라이트 후보 탐지 로직
├── signals.py              # 음량/발화/화면 변화 신호 추출
├── stt.py                   # 한국어 음성 인식 (faster-whisper)
├── services/                 # 내보내기, 자막, 방송 파트 분리 등
├── vod/                       # 공개 VOD 다운로드
├── media/, persistence/, llm/   # 미디어 처리, 저장, 외부 LLM 연동
└── web_assets/                   # 프론트엔드 (HTML/CSS/JS)
tests/                              # pytest 테스트
```

## 시작하기
```powershell
uv sync --locked
uv run python -m app.web
```
서버가 뜨면 http://127.0.0.1:8000 에서 접속합니다.
