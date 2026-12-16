"""휴대폰으로 직접 딴 누끼 사진 → data/closet_images/번호.png 로 가져옵니다.

실행:
    python import_cutouts.py           # 폴더에 있는 번호 전부
    python import_cutouts.py 03 17     # 특정 번호만

- 원본 누끼 폴더는 읽기만 합니다. 원본은 복사·전송·커밋하지 않고, 메모리에서만 씁니다.
- 폴더에 있는 번호만 바꿉니다. 없는 번호는 지금 사진(rembg 결과)을 그대로 둡니다.
- 형식은 확장자가 아니라 내용으로 판단합니다 (PNG, JPG, HEIC). 휴대폰의 '돌려 보기' 표시(EXIF)도 반영.
- rembg 결과와 같은 마무리: 긴 변 1024로 줄이고, 옷 둘레만 남게 잘라 PNG로 저장.
- 점검도 rembg 때와 같은 기준: 반투명 30% 넘으면 "옷이 흐리게 지워졌을 수 있음".
  투명한 곳이 거의 없으면(JPG 등) "배경이 지워지지 않았을 수 있음".
"""

import re
import sys
from pathlib import Path

from closet.cutout import MAX_SIDE, check_cutout, open_image, to_png

SOURCE_DIR = Path("/mnt/c/Users/진채연/Pictures/클로젯투미/누끼")   # 휴대폰 누끼 (읽기만)
OUT_DIR = Path(__file__).parent / "data" / "closet_images"           # 화면이 쓰는 사진 (커밋 금지)
NAME = re.compile(r"^(\d{2})\.(png|jpe?g|heic|heif|webp)$", re.IGNORECASE)  # 파일 이름 = 옷장 번호


def find_cutouts() -> dict[str, Path]:
    """폴더의 사진 → {옷장 번호: 경로}. 번호가 두 번 나오면(예: 03.png, 03.jpg) 멈춤."""
    found: dict[str, Path] = {}
    for path in sorted(SOURCE_DIR.iterdir()):
        match = NAME.match(path.name)
        if not path.is_file() or not match:
            continue
        number = match.group(1)
        if number in found:
            raise SystemExit(f"번호 {number}가 두 번 나와서 멈춥니다: {found[number].name}, {path.name}")
        found[number] = path
    return found


def main(wanted: list[str]) -> None:
    found = find_cutouts()
    targets = [n for n in (wanted or sorted(found)) if n in found]
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    changed, problems = [], []
    for number in targets:
        with found[number].open("rb") as f:  # 읽기 전용
            raw = f.read()                   # 원본은 메모리에서만
        image = open_image(raw)
        if image is None:
            print(f"  {number}: 이미지가 아니라서 건너뜀")
            continue
        image = image.convert("RGBA")
        image.thumbnail((MAX_SIDE, MAX_SIDE))
        check = check_cutout(image)
        (OUT_DIR / f"{number}.png").write_bytes(to_png(image))
        changed.append(number)
        clear = image.getchannel("A").histogram()[0] / (image.width * image.height)  # 완전히 투명한 비율
        note = ""
        if clear < 0.02:
            note = "  ← 투명한 곳이 없어요 (배경이 지워지지 않았을 수 있음)"
        elif check["suspect"]:
            note = "  ← 옷이 흐리게 지워졌을 수 있음"
        if note:
            problems.append(number)
        print(f"  {number}: 반투명 {check['faded']:.0%}{note}")
    kept = sorted(f"{i:02d}" for i in range(30) if f"{i:02d}" not in changed)
    print("바꾼 번호:", ", ".join(changed) or "없음")
    print("그대로 둔 번호:", ", ".join(kept))
    print("확인이 필요한 번호:", ", ".join(problems) or "없음")


if __name__ == "__main__":
    main(sys.argv[1:])
