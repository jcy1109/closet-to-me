"""옷 한 벌의 정보를 담는 데이터 구조와, JSON 파일 저장/불러오기 함수.

dataclass란?
    클래스를 "데이터 담는 상자"처럼 쉽게 만들어 주는 기능입니다.
    칸 이름과 기본값만 적으면 파이썬이 나머지(생성자 등)를 알아서 만들어 줍니다.
"""

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

# 빈칸 검사에 쓸 "칸 이름 → 한국어 이름" 표.
# 에이전트가 질문할 때 "색을 알려주세요"처럼 한국어로 말하려고 만들었습니다.
FIELD_LABELS = {
    "category": "대분류",
    "subtype": "세부 종류",
    "color": "색",
    "seasons": "계절",
    "material": "소재",
    "details": "디테일",
    "wear_frequency": "착용 빈도",
}


@dataclass
class ClothingItem:
    """옷 한 벌.

    번호(id)만 꼭 있어야 하고, 나머지는 모두 비워 둘 수 있습니다.
    Optional[str] = None  →  "글자가 들어가도 되고, 없으면 None(빈칸)"이라는 뜻.
    """

    # 번호는 "00", "01"처럼 글자로 받습니다. (숫자로 받으면 "00"의 앞 0이 사라져서)
    id: str                               # 번호 (필수)
    category: Optional[str] = None        # 대분류   예: 상의, 하의, 아우터
    subtype: Optional[str] = None         # 세부 종류 예: 니트, 셔츠, 청바지
    color: Optional[str] = None           # 색       예: 검정, 아이보리
    # 계절은 여러 개가 가능해서 리스트로 담습니다. 예: ["봄", "가을"]
    # 리스트는 기본값을 바로 [] 로 쓰면 안 되고 field(default_factory=list)로 씁니다.
    seasons: list[str] = field(default_factory=list)
    material: Optional[str] = None        # 소재     예: 면, 울
    details: Optional[str] = None         # 디테일   예: 브이넥, 단추
    wear_frequency: Optional[str] = None  # 착용 빈도 예: 자주, 가끔, 거의 안 입음
    # 내가 보기에 비슷한 내 옷들의 번호 목록. 예: ["09", "03"]
    # 빈칸 검사(missing_fields) 대상은 아닙니다. 비슷한 옷이 없으면 그냥 빈 목록이니까요.
    similar_items: list[str] = field(default_factory=list)

    def missing_fields(self) -> list[str]:
        """비어 있는 칸의 한국어 이름 목록을 돌려줍니다.

        나중에 에이전트가 "이 옷의 소재를 알려주세요"처럼 질문할 때 씁니다.
        """
        missing = []
        for name, label in FIELD_LABELS.items():
            value = getattr(self, name)   # getattr: 칸 이름(글자)으로 값을 꺼내는 함수
            if value is None or value == "" or value == []:
                missing.append(label)
        return missing


def load_closet(path: str | Path) -> list[ClothingItem]:
    """JSON 파일에서 옷장(옷 목록)을 불러옵니다. 파일이 없으면 빈 옷장을 돌려줍니다."""
    path = Path(path)
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as f:
        raw_items = json.load(f)
    # **item : 딕셔너리의 키/값을 ClothingItem의 칸에 하나씩 넣어 주는 문법
    return [ClothingItem(**item) for item in raw_items]


def save_closet(items: list[ClothingItem], path: str | Path) -> None:
    """옷장(옷 목록)을 JSON 파일로 저장합니다. 한글이 깨지지 않게 저장합니다."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)  # data 폴더가 없으면 만들기
    with path.open("w", encoding="utf-8") as f:
        json.dump([asdict(item) for item in items], f, ensure_ascii=False, indent=2)
