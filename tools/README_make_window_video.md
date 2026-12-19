# make_window_video.py (비 오는 밤 창문 영상 생성기)

WSL에서 프로젝트 `.venv`로 실행하는 오프라인 생성기입니다. 창을 열지 않고(headless EGL) 프레임을 ffmpeg로 보내 mp4를 만듭니다. 20초 길이가 정확히 이어지는(seamless loop) 영상입니다.

```
.venv/bin/python -B tools/make_window_video.py                  # out/videos/window_rain.mp4 (1280x720, 24fps, 20초)
.venv/bin/python -B tools/make_window_video.py --preview 4      # out/videos/preview/ 에 PNG 4장만
.venv/bin/python -B tools/make_window_video.py --seconds 10 --fps 30 --out out/videos/x.mp4
```

```
.venv/bin/python -B tools/make_window_video.py --preset door    # out/videos/window_rain_door.mp4 (576x1280, 문짝용 세로, 20초)
```

옵션: `--preset {landscape,door}`(기본 landscape=1280x720, door=576x1280 비율 0.45) `--width --height`(짝수, preset 값을 덮어씀) `--fps --seconds`(정수) `--out` `--preview N`
`--window-frame {on,off}`(기본 on: 창틀, 십자 문설주, 창턱, 안쪽 반사, 실내 비네팅) `--panes CxR`(기본 2x2, door는 2x4, 1x1 가능)

창틀은 프로젝터가 빛만 더할 수 있어서 검정이 아니라 밝은 청회색(밝기 약 0.3~0.45)입니다. 어두운 벽에서도 창 모양이 보입니다. 장면 크기는 짧은 변 기준이라 세로 영상도 보케/빗방울 크기가 같습니다.

재생(Windows):
```
C:\projection_venv\Scripts\python \\wsl$\Ubuntu-22.04\home\pengejeen\projection\tools\play_video.py <mp4의 Windows 경로>
```
(`wslpath -w out/videos/window_rain.mp4` 로 경로 확인)

참고: 시간에 따라 변하는 모든 항목은 루프 길이의 정수 주기라 마지막 프레임이 첫 프레임으로 자연스럽게 이어집니다. 전체 검은색은 프로젝터로 표현되지 않으므로 어두운 배경에 밝은 점광원 위주로 구성했습니다.
