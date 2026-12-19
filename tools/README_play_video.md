# play_video.py

영상을 프로젝터 모니터에만 전체화면으로 반복 재생합니다 (출력 전용, 키보드 불필요).
기본 모니터는 주 모니터가 아닌 마지막 모니터이며, 주 모니터는 `--force` 없이는 거부합니다.

## 실행 (Windows)

처음 한 번 `tools\setup_windows.cmd`를 더블클릭해 패키지를 설치합니다.

```
C:\projection_venv\Scripts\python tools\play_video.py \\wsl$\Ubuntu-22.04\home\pengejeen\projection\out\blender_test\sofa_collapse_fixed.mp4
```

옵션: `--monitor N`, `--force`, `--fit {contain,cover,stretch}`(기본 contain, 검은 여백), `--no-loop`,
`--seconds N`(자동 종료, 기본 600), `--fps N`, `--start-delay N`(처음 검은 화면, 기본 2초).

## 정렬에 맞춰 왜곡 재생 (--grid / --corners)

둘은 동시에 쓸 수 없습니다. 영상 전체(uv 0..1)가 정렬된 영역을 채우고, 영역 밖은 검게 유지됩니다.
`--fit`은 소스 공간 안의 영상 사각형에만 적용됩니다. 기본은 stretch(영상이 영역을 가득 채움);
`contain`/`cover`는 영역의 종횡비(grid는 프로젝터 비율, corners는 사각형 평균 변 길이 비율) 기준입니다.

- `--grid out\panels.json`: grid_map.py로 저장한 제어점(Catmull-Rom 패치)에 맞춰 왜곡합니다. 파일에 투사면이 여러 개면
  처음 **보이는** 투사면을 쓰고, `--panel 이름`으로 다른 투사면(숨김 포함)을 고를 수 있습니다. 이름이 없으면 있는 이름 목록과 함께 거부합니다.
  예전 단일 격자 파일(`grid_map.json`)도 그대로 됩니다. 파일의 화면 크기가 프로젝터 모니터와 다르면 실행을 거부합니다.
- `--corners "x1,y1;x2,y2;x3,y3;x4,y4"`: 프로젝터 픽셀 좌표, 순서는 좌상, 우상, 우하, 좌하.
  호모그래피로 원근이 맞게 평면 사각형(문)에 매핑합니다. 일직선/겹치는 점, 순서가 틀린 입력은 거부합니다.

```
C:\projection_venv\Scripts\python \\wsl$\Ubuntu-22.04\home\pengejeen\projection\tools\play_video.py VIDEO.mp4 --grid out\panels.json
C:\projection_venv\Scripts\python \\wsl$\Ubuntu-22.04\home\pengejeen\projection\tools\play_video.py VIDEO.mp4 --grid out\panels.json --panel "Panel 2"
C:\projection_venv\Scripts\python \\wsl$\Ubuntu-22.04\home\pengejeen\projection\tools\play_video.py VIDEO.mp4 --corners "420,180;860,200;840,700;440,690"
```

## 참고

- 종료: 콘솔에서 Ctrl+C 또는 `--seconds`. Esc/q는 창에 포커스가 있을 때만 동작합니다.
- 문/벽 테스트용: 640x360 원본은 프로젝터 1280x720으로 확대됩니다.
- 작은 영상(디코딩 후 약 300MB 미만)은 메모리에 미리 디코딩하고, 큰 영상은 스트리밍합니다.
- 프레임은 실제 시간 기준으로 건너뛰거나 반복해 재생 속도를 맞춥니다.
