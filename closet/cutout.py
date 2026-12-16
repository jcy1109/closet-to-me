"""옷 사진 → 누끼(배경 제거) 사진. 내 컴퓨터 안에서만 처리합니다 (rembg, 무료·로컬).

지키는 것
- 사진은 인터넷이나 Gemini로 보내지 않습니다. 배경 제거는 이 컴퓨터의 CPU로 합니다.
  (인터넷은 모델 파일을 '처음 한 번' 내려받을 때만 씁니다. 모델은 ~/.rembg/models/ 에 저장됨)
- 원본 사진은 메모리에서만 다루고, 이 파일은 아무것도 디스크에 저장하지 않습니다.
  저장은 부르는 쪽(app.py, cutout_closet.py)이 '누끼 결과만' 합니다.

쓰는 법
    png_bytes, check = cut_out(원본_바이트)
    check["faded"]   # 옷 중 반투명하게 지워진 비율. 크면 '옷이 흐리게 지워졌을 수 있음'
    (방 배경·물건이 남은 것은 숫자로 잡기 어려워 사람이 눈으로 확인합니다)
"""

from io import BytesIO
from typing import Optional

MODEL_NAME = "isnet-general-use"  # 사용자가 고른 모델 (약 178MB, 처음 한 번 내려받음)
MAX_SIDE = 1024                    # 긴 변을 이 크기로 줄여서 처리 (빠르고, 저장 용량도 작음)
PADDING = 12                       # 옷 둘레에 남길 투명 여백 (픽셀)
SUSPECT_FADED = 0.30               # 남은 부분의 30% 넘게 반투명이면 '옷이 흐리게 지워졌을 수 있음'
# (처음엔 '테두리가 안 지워진 비율'로 배경을 찾으려 했지만, 옷이 사진을 꽉 채우면 늘 커서 쓰지 않음)

_session = None  # 모델은 한 번만 불러서 계속 씀 (불러오는 데 몇 초 걸림)


def _get_session():
    """rembg 모델 준비. import를 함수 안에 둔 이유: rembg가 없어도 다른 화면은 돌아가게"""
    global _session  # global: 함수 밖의 변수를 바꾸겠다는 뜻
    if _session is None:
        from rembg import new_session
        _session = new_session(MODEL_NAME)
    return _session


def open_image(raw: bytes):
    """바이트 → Pillow 이미지. 형식은 내용으로 판단(HEIC 포함). 이미지가 아니면 None."""
    from PIL import Image, ImageOps, UnidentifiedImageError
    import pillow_heif
    pillow_heif.register_heif_opener()
    try:
        image = Image.open(BytesIO(raw))
        image.load()
    except (UnidentifiedImageError, OSError):
        return None
    # 휴대폰 사진은 '돌려서 보여 줘' 표시(EXIF)가 있어서, 그대로 두면 옆으로 누운 결과가 나옴
    return ImageOps.exif_transpose(image)


def check_cutout(cut) -> dict:
    """누끼 결과를 숫자로 점검합니다. '의심'만 하고, 판단은 사람이 눈으로 합니다.

    faded: 남은 부분 중 반투명한 비율. 밝은 옷이 벽 색과 비슷하면 옷까지 흐리게 지워짐
    fill:  사진 전체에서 남은 부분의 비율 (1% 미만이면 거의 다 지워진 것)
    """
    histogram = cut.getchannel("A").histogram()  # A(알파)=투명도. 0~255 각각 몇 픽셀인지
    seen = sum(histogram[16:])                    # 조금이라도 남은 픽셀
    faded = sum(histogram[16:200]) / seen if seen else 1.0
    fill = sum(histogram[129:]) / (cut.width * cut.height)
    return {"faded": round(faded, 3), "fill": round(fill, 3),
            "suspect": faded > SUSPECT_FADED or fill < 0.01}


def cut_out(raw: bytes) -> tuple[Optional[bytes], dict]:
    """원본 사진 바이트 → (누끼 PNG 바이트, 점검 결과). 이미지가 아니면 (None, {}).

    1) 긴 변을 MAX_SIDE로 줄이기  2) 배경 지우기(로컬)  3) 점검  4) 옷 둘레만 남게 자르기
    """
    from PIL import Image
    from rembg import remove

    image = open_image(raw)
    if image is None:
        return None, {}
    image = image.convert("RGB")
    image.thumbnail((MAX_SIDE, MAX_SIDE))  # thumbnail: 비율을 지키며 이 크기 안으로 줄임
    cut = remove(image, session=_get_session()).convert("RGBA")
    return to_png(cut), check_cutout(cut)


def to_png(cut) -> bytes:
    """누끼 이미지(RGBA) → 옷 둘레만 남게 자른 PNG 바이트. (rembg 결과·휴대폰 누끼 모두 같은 마무리)"""
    box = cut.getchannel("A").point(lambda a: 255 if a > 16 else 0).getbbox()  # 옷이 있는 네모 범위
    if box:
        left, top, right, bottom = box
        cut = cut.crop((max(left - PADDING, 0), max(top - PADDING, 0),
                        min(right + PADDING, cut.width), min(bottom + PADDING, cut.height)))
    buffer = BytesIO()  # 메모리 속 파일
    cut.save(buffer, format="PNG")
    return buffer.getvalue()


def is_available() -> bool:
    """rembg가 설치되어 있는지 (화면에서 안내용)"""
    try:
        import rembg  # noqa: F401  (설치 확인만)
        return True
    except ImportError:
        return False
