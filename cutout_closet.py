"""기존 옷 사진(KakaoTalk) → 누끼 사진을 한 번에 만듭니다. 내 컴퓨터 안에서만 처리 (rembg).

실행:
    python cutout_closet.py            # 전부 (26번은 건너뜀)
    python cutout_closet.py 03 17      # 특정 번호만

규칙 (CLAUDE.md)
- KakaoTalk 원래 사진은 '이 스크립트만' 읽을 수 있습니다. 읽기 전용, 메모리에서만 씁니다.
- 원본은 어디에도 복사·전송·커밋하지 않습니다. Gemini도 부르지 않습니다.
- 저장하는 것은 누끼 결과뿐: data/closet_images/번호.png (.gitignore에 등록, 커밋 금지)

사진 ↔ 옷장 번호: 파일 끝 번호 = 옷장 번호 (사용자가 정함)
    KakaoTalk_20261208_133106281.jpg     → 00  (끝 번호 없음)
    KakaoTalk_20261208_133106281_01.jpg  → 01  …  _29.jpg → 29
    (00~09 하의, 10~19 아우터, 20~29 상의)
"""

import re
import sys
from pathlib import Path

from closet.cutout import MODEL_NAME, cut_out

SOURCE_DIR = Path("/mnt/c/Users/진채연/Pictures/클로젯투미")  # 원래 옷 사진 (읽기만)
OUT_DIR = Path(__file__).parent / "data" / "closet_images"     # 누끼 결과 (커밋 금지)
SKIP = {"26"}  # 26번: 구겨져서 다시 찍을 예정
# 파일 이름 규칙. (?:_(\d{2}))? 는 "_두 자리 숫자"가 있을 수도, 없을 수도 있다는 뜻
NAME = re.compile(r"^KakaoTalk_\d{8}_\d+(?:_(\d{2}))?\.jpg$", re.IGNORECASE)


def find_photos() -> dict[str, Path]:
    """원본 폴더 '바로 안'의 KakaoTalk 사진 → {옷장 번호: 경로}. 하위 폴더(상품캡처 등)는 보지 않음."""
    photos: dict[str, Path] = {}
    for path in sorted(SOURCE_DIR.iterdir()):
        match = NAME.match(path.name)
        if not path.is_file() or not match:
            continue
        number = match.group(1) or "00"  # 끝 번호가 없으면 00번
        if number in photos:
            raise SystemExit(f"번호 {number}가 두 번 나와서 멈춥니다: {photos[number].name}, {path.name}")
        photos[number] = path
    return photos


def main(wanted: list[str]) -> None:
    photos = find_photos()
    expected = {f"{i:02d}" for i in range(30)}
    if set(photos) != expected:  # 30장이 00~29로 딱 맞는지 먼저 확인
        raise SystemExit(f"사진 번호가 00~29와 맞지 않아 멈춥니다. 빠짐: {sorted(expected - set(photos))}, "
                         f"남음: {sorted(set(photos) - expected)}")
    targets = [n for n in (wanted or sorted(photos)) if n not in SKIP]
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    print(f"모델: {MODEL_NAME} (로컬) / 대상 {len(targets)}장, 건너뜀: {', '.join(sorted(SKIP))}")

    suspects = []
    for number in targets:
        with photos[number].open("rb") as f:  # "rb": 읽기 전용(read) + 바이트(binary)
            raw = f.read()                    # 원본은 메모리에서만 씀 (복사·저장 안 함)
        png, check = cut_out(raw)
        if png is None:
            print(f"  {number}: 이미지가 아니라서 건너뜀")
            continue
        (OUT_DIR / f"{number}.png").write_bytes(png)  # 누끼 결과만 저장
        mark = "  ← 옷이 흐리게 지워졌을 수 있음" if check["suspect"] else ""
        print(f"  {number}: 반투명 {check['faded']:.0%}{mark}")
        if check["suspect"]:
            suspects.append(number)
    print("옷이 흐리게 지워졌을 수 있는 번호:", ", ".join(suspects) or "없음")
    print("방 배경·물건이 남았는지는 숫자로 잡기 어려워요. 내 옷장 탭에서 눈으로 확인해 주세요.")
    print(f"저장 위치: {OUT_DIR} (커밋 금지)")


if __name__ == "__main__":
    main(sys.argv[1:])
