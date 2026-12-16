"""상품 캡처 이미지에서 상품 정보를 뽑아내는 부분 (Gemini 무료 등급 사용).

역할 나누기
    - Gemini가 하는 일: 캡처 화면에 '적혀 있는' 상품 정보를 글자로 옮기기만 합니다.
    - "사도 되는지" 판정: 지금처럼 규칙 기반 에이전트(closet/agent.py)가 합니다.
    그래서 이 파일이 없어도(또는 API 키가 없어도) 에이전트는 그대로 동작합니다.

안전장치
    1) 상품 캡처 폴더(CAPTURE_DIR) 안의 파일만 보냅니다.
       내 옷 사진(photos/, 그리고 캡처 폴더 바깥의 모든 파일)은 보내지 않습니다.
    2) 캡처는 읽기 전용으로 열고 메모리에서만 다룹니다. 디스크에 복사·저장하지 않습니다.
    3) 한 상품의 캡처 여러 장을 '한 번의 호출'로 보냅니다.
       한 번 실행에 최대 MAX_CALLS_PER_RUN 번(= 상품 6개)만 호출합니다.
    4) 한도 오류(429)가 나면 다시 시도하지 않고 바로 멈춥니다.
    5) 화면에 안 보이는 칸은 비워 둡니다(null). 추측하지 않습니다.
       → 빈칸은 나중에 에이전트가 사용자에게 질문합니다.
"""

import hashlib
import json
import os
import re
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Optional

MODEL = "gemini-3.5-flash-lite"
# 지시문(PROMPT) 버전. 지시문을 바꾸면 이 값도 올립니다 → 캐시 키가 바뀌어 옛 결과를 쓰지 않음
#   v1: 처음 지시문
#   v2: 색은 옵션의 '선택 표시'에서만 읽기. 모델 사진 속 옷 색은 금지 (v1에서 추측이 나와서)
#   v3: 색을 두 칸으로 나눔 (v2는 캡처에 선택 표시가 없어 색이 전부 빈칸이 됨)
#       selected_color = "색상: OO"처럼 글자로 적힌 고른 색만 / photo_colors = 사진 속 색 목록(참고용)
PROMPT_VERSION = "v3"
MAX_CALLS_PER_RUN = 6  # 한 번 실행에 최대 호출 횟수 = 최대 상품 수 (한도 확인 전 임시 안전장치)

PROJECT_DIR = Path(__file__).resolve().parent.parent
# 상품 캡처 원본 폴더 (윈도우 사진 폴더). 여기 '안'의 파일만 보낼 수 있습니다.
CAPTURE_DIR = Path("/mnt/c/Users/진채연/Pictures/클로젯투미/상품캡처")
PHOTOS_DIR = PROJECT_DIR / "photos"   # 내 옷 사진: 절대 보내지 않음

# Pillow가 알아낸 '진짜 형식' → Gemini에 알려 줄 이미지 종류 이름
# (확장자는 믿지 않습니다. 예: "T06_2.png.jpg"는 이름만 보면 헷갈리니까요)
SEND_AS_IS = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}
HEIF_FORMATS = {"HEIF", "HEIC", "AVIF"}  # 이 형식은 메모리 안에서 JPEG로 바꿔서 보냄

# 파일 이름 맨 앞의 상품 번호. 예: "T17_3,png.jpg" → "T17"
# re(정규식): 글자 모양 규칙으로 찾기. ^ = 맨 앞, T\d+ = T 다음 숫자 여러 개
PRODUCT_ID = re.compile(r"^(T\d+)", re.IGNORECASE)

# 뽑아낼 칸 이름들. 가격은 정가와 가장 낮은 가격(할인·쿠폰 적용)을 따로 받습니다.
FIELDS = ("name", "list_price", "lowest_price", "subtype", "selected_color", "photo_colors",
          "material", "details")
LIST_FIELDS = ("photo_colors",)  # 여러 개가 올 수 있는 칸 (목록)
PRICE_FIELDS = ("list_price", "lowest_price")

PROMPT = """아래 이미지들은 한국 쇼핑몰에서 '한 상품'의 상품 페이지를 여러 장 캡처한 것입니다.
모든 이미지를 함께 보고, 화면에 '글자로 적혀 있거나 분명히 보이는' 정보만
아래 JSON 형식으로 옮겨 주세요.

{
  "name": 상품명 (글자 그대로),
  "list_price": 정가 (할인 전 가격). 숫자만, 예: 59000. 할인이 없으면 판매가,
  "lowest_price": 화면에 보이는 가장 낮은 가격 (할인가·쿠폰가 등). 숫자만,
  "subtype": 옷의 세부 종류. 예: 스커트, 긴팔 티셔츠, 후드집업, 트레이닝 팬츠, 코트(아우터),
  "selected_color": 사용자가 고른 색. "색상: 블랙", "옵션: 차콜"처럼 '글자로' 적혀 있을 때만,
  "photo_colors": 상품 사진들에 보이는 '이 상품'의 색 목록. 예: ["블랙"], ["블랙", "브라운"],
  "material": 소재와 혼용률. 예: "폴리 90 레이온 10",
  "details": 핏·넥라인·기장·무늬 같은 디자인 특징을 쉼표로. 예: "루즈핏, 브이넥, 미디 기장"
}

규칙:
- 화면에 없는 정보는 절대 추측하지 말고 null 로 두세요.
  특히 소재(material)는 '소재/혼용률' 표기가 어느 이미지에도 없으면 반드시 null 입니다.
- selected_color 는 "색상: OO", "옵션: OO", "선택: OO"처럼 고른 색이 '글자로' 적혀 있을 때만 쓰세요.
  사진 속 옷의 색은 절대 selected_color 에 쓰지 마세요. 글자가 없으면 selected_color 는 null 입니다.
- photo_colors 에는 상품 사진(모델 사진 포함)에 보이는 '이 상품'의 색을 모두 적으세요.
  함께 입은 다른 옷(코디 아이템)의 색은 넣지 마세요. 사진이 없거나 색을 알 수 없으면 [] 입니다.
- JSON 하나만 답하세요. 다른 설명은 쓰지 마세요."""

# ─────────────────────────────────────────────
# 내 옷(누끼 사진) 읽기용 지시문. 상품 캡처 지시문과 따로 둡니다.
#   - 화면(app.py)의 [+ 옷 추가]에서 사용자가 올린 '누끼(배경을 지운) 사진'만 보냅니다.
#   - 원래 옷 사진(KakaoTalk 등, 방 배경이 나옴)은 읽지도 보내지도 않습니다.
#   - 가격 없음. 착용 빈도·계절은 사용자가 고릅니다. 안 보이는 정보는 빈칸(null).
# 지시문을 바꾸면 이 버전을 올립니다 → 캐시 키가 바뀌어 옛 결과를 쓰지 않음
# ─────────────────────────────────────────────
CLOTHING_PROMPT_VERSION = "c1"
CLOTHING_FIELDS = ("category", "subtype", "color", "material", "details")
CLOTHING_CATEGORIES = ("상의", "하의", "아우터")

CLOTHING_PROMPT = """아래 이미지는 배경을 지운(누끼) 옷 사진 한 장입니다. 이 옷 한 벌에 대해
사진에 '분명히 보이는' 정보만 아래 JSON 형식으로 옮겨 주세요.

{
  "category": "상의", "하의", "아우터" 중 하나,
  "subtype": 옷의 세부 종류. 예: 긴팔 티셔츠, 니트, 청바지, 스커트, 후드집업, 패딩,
  "color": 옷의 색. 예: 검정, 아이보리, 연청,
  "material": 소재와 혼용률. 사진 속 라벨(케어 라벨)에 '글자로' 적혀 있을 때만,
  "details": 핏·넥라인·기장·무늬·장식 같은 보이는 디자인 특징을 쉼표로. 예: "오버핏, 라운드넥, 크롭"
}

규칙:
- 사진에서 보이지 않거나 확실하지 않은 칸은 절대 추측하지 말고 null 로 두세요.
  특히 소재(material)는 라벨 글자가 보이지 않으면 반드시 null 입니다. 질감만 보고 쓰지 마세요.
- 가격, 계절, 착용 빈도, 브랜드는 쓰지 마세요.
- JSON 하나만 답하세요. 다른 설명은 쓰지 마세요."""


class RateLimitStop(Exception):
    """한도 오류(429)가 나서 멈춰야 할 때 쓰는 오류. 다시 시도하지 않습니다."""


class ApiCallFailed(Exception):
    """한도 말고 다른 API 오류 (예: 모델 이름이 틀림). 다시 시도하지 않고 멈춥니다."""


class CallLimitReached(Exception):
    """이번 실행의 최대 호출 횟수(MAX_CALLS_PER_RUN)를 다 썼을 때 쓰는 오류."""


@dataclass
class Capture:
    """메모리에 읽어 둔 캡처 한 장. (디스크에는 저장하지 않음)"""

    name: str      # 원본 파일 이름 (기록용)
    data: bytes    # Gemini에 보낼 이미지 내용
    mime: str      # 이미지 종류 이름. 예: image/png
    sha256: str    # 원본 내용의 지문(해시). 내용이 1바이트만 달라도 바뀜


def check_safe_to_send(image_path: Path, capture_dir: Path = CAPTURE_DIR) -> Path:
    """보내도 되는 파일인지 확인합니다. 안 되면 오류를 냅니다.

    resolve(): '..' 같은 우회 경로나 바로가기를 풀어서 진짜 위치를 알아냅니다.
    is_relative_to(): 그 위치가 어떤 폴더 안에 있는지 확인합니다.
    """
    real = Path(image_path).resolve()
    if real.is_relative_to(PHOTOS_DIR.resolve()):
        raise PermissionError(f"내 옷 사진(photos/)은 보내지 않습니다: {image_path}")
    if not real.is_relative_to(Path(capture_dir).resolve()):
        raise PermissionError(f"상품 캡처 폴더 안의 파일만 보낼 수 있습니다: {image_path}")
    return real


def read_capture(path: Path, capture_dir: Path = CAPTURE_DIR) -> Optional[Capture]:
    """캡처 폴더 안의 한 장을 읽기 전용으로 메모리에 읽습니다. 이미지가 아니면 None.

    형식은 확장자가 아니라 파일 '내용'을 보고 Pillow가 판단합니다.
    """
    real = check_safe_to_send(path, capture_dir)  # 읽기 '전에' 먼저 검사
    with real.open("rb") as f:  # "rb" = 읽기 전용(read) + 바이트(binary)
        raw = f.read()
    return _to_capture(real.name, raw)


def capture_from_bytes(name: str, raw: bytes) -> Optional[Capture]:
    """화면(app.py)에서 올린 캡처 한 장(메모리 속 바이트) → Capture. 이미지가 아니면 None.

    폴더에서 읽지 않으므로 폴더 검사는 없고, 디스크에 저장하지도 않습니다.
    어떤 사진을 올릴지는 사용자가 정합니다 → 화면에 "상품 캡처만 올려 주세요" 안내를 둡니다.
    보낼 때의 안전 규칙(호출 횟수 세기, 재시도 금지)은 ProductExtractor가 그대로 지킵니다.
    """
    return _to_capture(name, raw)


def _to_capture(name: str, raw: bytes) -> Optional[Capture]:
    """바이트 → Capture. 형식은 확장자가 아니라 내용을 보고 Pillow가 판단합니다. (HEIC는 JPEG로)"""
    from PIL import Image, UnidentifiedImageError
    import pillow_heif
    pillow_heif.register_heif_opener()  # Pillow가 HEIC도 열 수 있게 등록

    sha = hashlib.sha256(raw).hexdigest()
    try:
        # BytesIO: 바이트를 '메모리 속 파일'처럼 쓰게 해 줍니다 (디스크에 안 씀)
        image = Image.open(BytesIO(raw))
        fmt = image.format
    except UnidentifiedImageError:
        return None

    if fmt in SEND_AS_IS:
        return Capture(name, raw, SEND_AS_IS[fmt], sha)
    if fmt in HEIF_FORMATS:
        buffer = BytesIO()  # 메모리 속 빈 파일
        image.convert("RGB").save(buffer, format="JPEG", quality=90)
        return Capture(name, buffer.getvalue(), "image/jpeg", sha)
    return None  # GIF 등 그 밖의 형식은 보내지 않음


def group_captures(capture_dir: Path = CAPTURE_DIR):
    """캡처 폴더를 읽어 상품 번호별로 묶습니다.

    돌려주는 것: (묶음, 건너뛴 파일 목록)
        묶음 = {"T06": [Capture, Capture], "T17": [...], ...}
        건너뛴 파일 = [(파일 이름, 이유), ...]
    """
    groups: dict[str, list[Capture]] = {}
    skipped: list[tuple[str, str]] = []
    for path in sorted(Path(capture_dir).iterdir()):  # 이름 순 → T17_1, T17_2, T17_3 순서
        if not path.is_file():
            continue
        match = PRODUCT_ID.match(path.name)
        if not match:
            skipped.append((path.name, "이름 앞에 상품 번호(T숫자)가 없음"))
            continue
        capture = read_capture(path, capture_dir)
        if capture is None:
            skipped.append((path.name, "이미지가 아니거나 지원하지 않는 형식"))
            continue
        # setdefault: 그 번호의 목록이 없으면 빈 목록을 만들고, 있으면 그대로 씀
        groups.setdefault(match.group(1).upper(), []).append(capture)
    return groups, skipped


def cache_key(product_id: str, captures: list[Capture]) -> str:
    """캐시 키 = 상품 번호 + 지시문 버전 + 이미지 내용 해시. 예: "T06:v3:a459d1e1..."

    캡처를 바꾸거나 한 장 더 넣거나, 지시문 버전을 올리면 키가 바뀌어서 다시 뽑게 됩니다.
    (v1 때의 키에는 버전이 없습니다. 예: "T06:a459d1e1..." → 옛 결과는 그대로 남아 비교에 씀)
    """
    joined = "".join(sorted(c.sha256 for c in captures))
    return f"{product_id}:{PROMPT_VERSION}:{hashlib.sha256(joined.encode()).hexdigest()[:16]}"


def upload_cache_key(captures: list[Capture]) -> str:
    """화면에서 올린 캡처의 캐시 키 = 지시문 버전 + 이미지 내용 해시. 예: "v3:a459d1e1..."

    상품 번호(T06)가 없으므로 번호 없이 씁니다. 같은 캡처를 다시 올리면 다시 부르지 않습니다.
    """
    joined = "".join(sorted(c.sha256 for c in captures))
    return f"{PROMPT_VERSION}:{hashlib.sha256(joined.encode()).hexdigest()[:16]}"


def clothing_cache_key(capture: Capture) -> str:
    """옷 사진의 캐시 키 = "closet" + 옷 지시문 버전 + 이미지 내용 해시. 예: "closet:c1:a459…" """
    return f"closet:{CLOTHING_PROMPT_VERSION}:{capture.sha256[:16]}"


def read_api_key() -> Optional[str]:
    """환경 변수 또는 .env 파일에서 GEMINI_API_KEY를 읽습니다. 없으면 None."""
    if os.environ.get("GEMINI_API_KEY"):
        return os.environ["GEMINI_API_KEY"]
    env_file = PROJECT_DIR / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("GEMINI_API_KEY="):
                # split("=", 1): 처음 나오는 '=' 에서 한 번만 자릅니다
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return None


class ProductExtractor:
    """한 상품의 캡처 묶음 → 상품 정보(dict). 호출 횟수를 세면서 씁니다."""

    def __init__(self, client=None, max_calls: int = MAX_CALLS_PER_RUN):
        """
        client: Gemini 클라이언트. 없으면 API 키로 새로 만듭니다.
                (시험할 때는 가짜 클라이언트를 넣을 수 있게 열어 둠)
        """
        self.max_calls = max_calls
        self.calls_used = 0
        self.client = client or self._make_client()

    @staticmethod  # staticmethod: self(객체)를 쓰지 않는 함수
    def _make_client():
        # 이 import를 함수 안에 둔 이유: google-genai가 없어도 다른 파일은 돌아가게
        from google import genai
        from google.genai import types

        key = read_api_key()
        if not key:
            raise RuntimeError("GEMINI_API_KEY가 없습니다. .env 파일을 확인하세요.")
        # attempts=1: 실패해도 라이브러리가 몰래 다시 시도하지 않게 (한도 낭비 방지)
        return genai.Client(api_key=key, http_options=types.HttpOptions(
            retry_options=types.HttpRetryOptions(attempts=1)))

    def extract(self, captures: list[Capture]) -> dict:
        """한 상품의 캡처 전부를 '한 번의 호출'로 보내고 상품 정보를 돌려받습니다."""
        return clean_result(self._call(captures, PROMPT))

    def extract_clothing(self, capture: Capture) -> dict:
        """내 옷 누끼 사진 한 장 → 옷 정보(종류·색·소재·디테일). 호출 1번.

        상품 읽기와 같은 호출 횟수 세기·재시도 금지 규칙을 그대로 씁니다. (_call)
        """
        return clean_clothing_result(self._call([capture], CLOTHING_PROMPT))

    def _call(self, captures: list[Capture], prompt: str) -> str:
        """Gemini 호출 한 번. 횟수를 세고, 오류가 나면 다시 시도하지 않고 멈춥니다."""
        if self.calls_used >= self.max_calls:
            raise CallLimitReached(f"이번 실행 최대 호출 {self.max_calls}번을 다 썼습니다.")

        from google.genai import errors, types

        images = [types.Part.from_bytes(data=c.data, mime_type=c.mime) for c in captures]
        self.calls_used += 1  # 실패해도 한 번 쓴 것으로 셉니다 (한도에는 들어가니까)
        try:
            response = self.client.models.generate_content(
                model=MODEL, contents=[*images, prompt],  # *images: 목록을 풀어서 넣기
                config=types.GenerateContentConfig(
                    response_mime_type="application/json", temperature=0))
        except errors.APIError as e:
            if e.code == 429 or e.status == "RESOURCE_EXHAUSTED":
                raise RateLimitStop(f"한도 오류가 나서 멈춥니다: {e.message}") from e
            raise ApiCallFailed(f"API 오류 {e.code} {e.status}: {e.message}") from e
        return response.text


def clean_result(text: str) -> dict:
    """Gemini의 답(JSON 글자)을 정리해서 우리 칸 이름만 남깁니다.

    - 모르는 칸은 버리고, 빠진 칸은 None(빈칸)으로 채웁니다.
    - 빈 글자 "" 나 "없음" 같은 답도 빈칸으로 봅니다.
    - 가격은 "49,000원" 처럼 와도 숫자 49000 으로 바꿉니다.
    """
    raw = json.loads(text)
    if isinstance(raw, list):  # 가끔 [ {...} ] 처럼 목록으로 올 때
        raw = raw[0] if raw else {}
    result = {}
    for name in FIELDS:
        value = raw.get(name)
        if name in LIST_FIELDS:
            # 목록 칸: "블랙, 브라운"처럼 글자로 와도 목록으로 바꾸고, 빈 것은 버림
            if isinstance(value, str):
                value = value.split(",")
            result[name] = [str(v).strip() for v in (value or []) if str(v).strip()]
            continue
        if isinstance(value, str):
            value = value.strip()
            if value in ("", "null", "없음", "모름", "알 수 없음"):
                value = None
        result[name] = value
    for name in PRICE_FIELDS:
        if result[name] is not None:
            # 숫자만 골라 붙이기. 예: "49,000원" → "49000" → 49000
            digits = "".join(ch for ch in str(result[name]) if ch.isdigit())
            result[name] = int(digits) if digits else None
    return result


def clean_clothing_result(text: str) -> dict:
    """옷 사진 답(JSON 글자)을 정리합니다. 우리 칸만 남기고, 빈 답은 None(빈칸).

    대분류는 상의/하의/아우터 중 하나가 아니면 빈칸으로 둡니다. (추측해서 고치지 않음)
    """
    raw = json.loads(text)
    if isinstance(raw, list):
        raw = raw[0] if raw else {}
    result = {}
    for name in CLOTHING_FIELDS:
        value = raw.get(name)
        if isinstance(value, list):  # 디테일이 목록으로 올 때 → 쉼표 글자로
            value = ", ".join(str(v).strip() for v in value if str(v).strip())
        if isinstance(value, str):
            value = value.strip()
            if value in ("", "null", "없음", "모름", "알 수 없음"):
                value = None
        result[name] = value
    if result["category"] not in CLOTHING_CATEGORIES:
        result["category"] = None
    return result
