# 빠른 시작 (Windows)

폴더: `\\wsl$\Ubuntu-22.04\home\pengejeen\projection\tools` (탐색기에서 열기)

1. 처음 한 번: `setup_windows.cmd` 더블클릭 (C:\projection_venv 에 패키지를 설치하고, 링크 영상용 yt-dlp를 winget으로 PC에 설치. FFmpeg·Deno도 함께 깔릴 수 있음. 아무것도 삭제하지 않음).
2. `diagnose.cmd` 더블클릭 - 화면에 창을 띄우지 않고 GL/모니터/tkinter/영상을 점검합니다.
3. `run_grid_map.cmd` 더블클릭 - 그리드 매핑 도구 실행. 처음 실행하면 도움말이 뜹니다(언제든 `F1`; 종료는 `Ctrl+Q`, `Esc`는 끄지 않음). 사용법은 `README_grid_map.md`.
4. 영상 재생: 영상 파일을 `run_play_video.cmd` 위로 끌어다 놓기.

실행할 때마다 `projection\out\logs\` 에 로그(`grid_map_날짜_시간.log`)가 자동으로 남습니다
(최신 30개만 보관, 쓸 수 없으면 `%TEMP%\projection_logs`). 콘솔 마지막 줄 `log: ...` 가 경로입니다.
"아무것도 안 뜬다"면 diagnose 와 그 로그 파일 이름을 알려 주세요.

주의: UNC 경로(\\wsl$)에서 열면 cmd 가 임시 드라이브 문자를 잡습니다(pushd). 창이 바로 닫히면 cmd 를 열고 .cmd 를 끌어다 놓아 실행하세요.
