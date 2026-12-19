# 벽 스캔 (tools/scan.py)

프로젝터에 Gray 코드 패턴 44장을 띄우고, 카메라로 찍어서 벽 호모그래피(카메라 픽셀 -> 프로젝터 픽셀)를 구한다.
치수나 모서리 입력은 필요 없다. **네이티브 Windows Python**에서 실행한다 (WSL 아님). 프로젝터 모니터에 전체 화면으로 열린다.

## 준비 (한 번만)
`tools\setup_windows.cmd`를 더블클릭한다 (`C:\projection_venv`를 만들고 필요한 패키지를 모두 설치한다. venv가 이미 있으면 그대로 쓴다).
다른 카메라 앱(Teams, Camera 등)은 모두 닫는다. 프로젝터는 "확장" 모드.

## 실행
Windows에서는 모든 명령을 venv 파이썬으로 실행한다 (맨 `python`은 venv가 아니라 cv2가 없다).
첫 스캔 전에 `--list-cameras`로 카메라 번호(0 또는 1)를 먼저 정한다.
```powershell
cd \\wsl$\Ubuntu-22.04\home\pengejeen\projection
C:\projection_venv\Scripts\python tools\scan.py --list-cameras
C:\projection_venv\Scripts\python tools\scan.py --camera 0 --monitor 1
```
UNC 경로에서 실패하면 폴더를 `C:\projection`으로 복사해서 실행한다. 결과는 `out\scan_<시간>\`.
모니터 목록이 먼저 출력된다. 주 모니터는 `--force` 없이는 거부하고, 모니터가 1개면 실행하지 않는다.
**중단은 콘솔에서 Ctrl+C** (finally 정리로 프로젝터 창과 카메라를 닫는다). 프로젝터 창은 포커스를 받지 않게 열리므로 키를 받지 못한다.
ESC 검사는 남아 있지만 프로젝터 창을 먼저 클릭했을 때만 동작한다.
시작할 때 첫 흰 화면을 `max(settle, 2.0)`초 보여 주고(창 전환, 프로젝터 HDMI 재동기, 폰 자동 노출 안정화) 촬영을 시작한다 (`--warmup`으로 조정).
촬영이 끝나면 디코드 전에 프로젝터 창을 닫는다. 프로젝터는 1280x720으로 설정한다 (1920x1080은 Gray 코드 범위를 넘어 거부된다).

## 옵션
`--settle 0.35` 패턴 바꾼 뒤 대기(초; `spike/pattern_latency.py`가 잰 값 + 50 ms 권장), `--flush 3` 버리는 프레임 수,
`--average 2` 평균 낼 프레임 수, `--warmup` 첫 화면 대기(초), `--backend DSHOW|MSMF`, `--exposure -5`, `--ae`, `--allow-mirror` (리어 프로젝션).

## 카메라 번호
노트북 내장 카메라가 있으면 폰(가상 카메라)은 보통 `--camera 1`이다. `C:\projection_venv\Scripts\python tools\scan.py --list-cameras`가 0..4번을 읽기만 해서 해상도를 출력한다.
촬영 중 카메라 프레임 크기가 바뀌면 `camera frame size changed`로 중단한다 (종료 코드 2).

## 결과물
`capture.npz/json` (원본 + 메타), `homography.json` (나중에 `show` 단계에서 `cv2.warpPerspective`로 콘텐츠를 벽에 맞춤),
`decoded_x.png`, `warp_preview.png`. 콘솔에 디코드 비율, 인라이어 비율, 잔차, 평면 여부가 출력된다.
너무 어둡거나 대비가 낮으면 이유를 알려주고 종료한다. 카메라 노출이 잠기지 않으면(첫/끝 흰 화면 밝기 차이 5% 초과) 경고한다.
또 패턴/반전 쌍마다 `frame+inverse`가 `white+black`과 10% 넘게 다르면(폰 자동 노출이 움직임) 경고한다. 감마/흐림/포화 때문에 오경보가 나지 않도록 흑백이 뚜렷하고 포화되지 않은 픽셀만 본다. 저장된 캡처를 `--from-dir`로 다시 분석해도 이 경고와 정지 경고가 나온다.
카메라가 노출/자동노출 설정을 거부했거나 받아들였지만 읽은 값이 안 바뀌면 시작할 때 `WARNING:` 줄을 크게 출력한다.
패턴이 바뀌었는데 프레임이 거의 같으면(가상 카메라 정지) 경고한다.
일관성 검사가 `deviate`로 실패하면 `hint: if the wall is flat, fine stripes are unresolved: move the camera closer or raise the camera resolution` 힌트를 출력한다 (벽이 평평하지 않아도 같은 실패가 나므로 두 원인을 모두 적는다).
카메라 설정 `WARNING:` 줄은 시작할 때와 마지막 보고 끝에 한 번 더 출력하고 `capture.json`의 `warnings`에도 저장한다. Ctrl+C로 중단하면 `aborted`를 출력하고 종료 코드 130.

## 하드웨어 없이
- WSL `.venv` (또는 Windows venv: `C:\projection_venv\Scripts\python tools\scan.py ...`) `python tools/scan.py --dry-run --out out/sim` : 기울어진 벽의 시뮬레이션 카메라
- 같은 환경에서 `python tools/scan.py --from-dir out/scan_...` : 저장된 캡처로 디코드/피팅만 다시
