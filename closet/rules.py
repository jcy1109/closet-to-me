"""어떤 상품에도 통하는 '일반 규칙표'와 작은 도우미 함수들.

주의: 이 파일에는 상품 번호(T01 같은)가 절대 나오지 않습니다.
      "블랙과 검정은 같은 색" 같은, 어떤 옷에도 통하는 규칙만 둡니다.
"""

import re
from typing import Optional

# ─────────────────────────────────────────────
# 1. 색: 같은 색을 다르게 부르는 이름들을 하나로 묶기
# ─────────────────────────────────────────────
# 딕셔너리(dict): "대표 이름 → 같은 뜻의 이름 목록"
# 영문 이름도 함께 둡니다. (VLM이 쇼핑몰 표기 그대로 "Blue", "IVORY"처럼 줄 때가 있어서)
# 영문은 소문자로 적습니다. color_set()이 글자를 소문자로 바꾼 뒤 찾기 때문입니다.
COLOR_GROUPS = {
    "검정": ["검정", "블랙", "black"],
    "회색": ["회색", "그레이", "grey", "gray"],
    "연회색": ["연회색", "라이트 그레이", "라이트그레이", "light grey", "light gray"],
    "차콜": ["차콜", "charcoal"],
    "네이비": ["네이비", "남색", "navy blue", "navy"],
    "브라운": ["브라운", "갈색", "밤색", "brown"],
    "연브라운": ["연브라운", "light brown"],
    "베이지": ["베이지", "beige"],
    "아이보리": ["아이보리", "크림", "ivory", "cream"],
    "흰색": ["흰색", "화이트", "white"],
    "연청": ["연청", "light blue"],
    "중청": ["중청"],
    "진청": ["진청", "dark blue", "deep blue"],
    # "청": 청(데님) 계열인데 연청/중청/진청 중 무엇인지 모를 때. 예: "Blue"
    "청": ["청", "blue", "denim", "데님"],
    "올리브": ["올리브", "카키", "olive", "khaki"],
    "핑크": ["핑크", "분홍", "pink"],
    "퍼플": ["퍼플", "보라", "purple"],
    "버건디": ["버건디", "와인", "burgundy", "wine"],
}

# 색 '계열': 계열 이름 → 그 계열에 드는 대표 색들.
# "청"(진하기 모름)은 연청·중청·진청 어느 것과도 같은 계열로 봅니다.
COLOR_FAMILIES = {"청": {"연청", "중청", "진청"}}

# 어떤 색과도 잘 어울리는 '기본색'. 코디 조합을 셀 때 씁니다.
NEUTRAL_COLORS = {"검정", "회색", "연회색", "차콜", "네이비", "베이지", "아이보리",
                  "흰색", "연청", "중청", "진청", "청"}


def color_set(text: Optional[str]) -> set[str]:
    """색 글자에서 대표 색 이름들을 뽑아 집합(set)으로 돌려줍니다.

    예: "회색·차콜" → {"회색", "차콜"},  "블랙" → {"검정"}
    set(집합)은 중복 없는 묶음이고, 두 집합이 겹치는지(&) 쉽게 볼 수 있습니다.
    """
    if not text:
        return set()
    found = set()
    # 긴 이름부터 찾아야 "연회색"이 "회색"으로 잘못 잡히지 않습니다.
    pairs = [(name, rep) for rep, names in COLOR_GROUPS.items() for name in names]
    pairs.sort(key=lambda p: len(p[0]), reverse=True)  # lambda: 이름 없는 짧은 함수
    rest = text.lower()
    for name, rep in pairs:
        if name in rest:
            found.add(rep)
            rest = rest.replace(name, " ")  # 이미 찾은 부분은 지워서 두 번 안 잡히게
    return found


# 보여 주기용 색 이름: 영어 색 이름 → 쇼핑몰에서 흔히 쓰는 한글 이름.
# 질문·화면에 보여 줄 때만 씁니다. 같은 색인지 비교할 때는 위의 COLOR_GROUPS를 씁니다.
# (예: "블루"는 비교표에 없지만, 비교는 원래 글자 "Blue"로 하므로 괜찮음)
COLOR_DISPLAY = {
    "black": "블랙", "grey": "그레이", "gray": "그레이",
    "light grey": "라이트그레이", "light gray": "라이트그레이", "charcoal": "차콜",
    "navy": "네이비", "navy blue": "네이비", "brown": "브라운", "light brown": "라이트브라운",
    "beige": "베이지", "ivory": "아이보리", "cream": "크림", "white": "화이트",
    "blue": "블루", "light blue": "라이트블루", "dark blue": "다크블루", "deep blue": "딥블루",
    "denim": "데님", "olive": "올리브", "khaki": "카키", "pink": "핑크",
    "purple": "퍼플", "burgundy": "버건디", "wine": "와인",
}


def display_color(name: Optional[str]) -> Optional[str]:
    """영어 색 이름을 보여 주기용 한글 이름으로 바꿉니다. (질문·화면에서만)

    예: "purple" → "퍼플", "Blue" → "블루", "black" → "블랙"
    한글이거나 표에 없는 색이면 그대로 돌려줍니다. (추측해서 바꾸지 않음)
    """
    if not name:
        return name
    return COLOR_DISPLAY.get(name.strip().lower(), name)  # get(키, 기본값): 없으면 기본값


def same_color_family(a: Optional[str], b: Optional[str]) -> bool:
    """두 색 글자가 같은 색(또는 같은 계열)인지. 한쪽이라도 모르면 False.

    예: "블랙" vs "Black" → True,  "Blue"(청) vs "진청" → True (청 계열)
    """
    sa, sb = color_set(a), color_set(b)
    if not sa or not sb:
        return False
    # 계열 이름("청")은 그 계열의 색들로 넓혀서 비교합니다.
    widen = lambda s: s | {c for fam in s if fam in COLOR_FAMILIES for c in COLOR_FAMILIES[fam]}
    return sa == sb or bool(widen(sa) & widen(sb))


# ─────────────────────────────────────────────
# 2. 종류: 비슷한 옷 종류를 하나의 '묶음'으로
# ─────────────────────────────────────────────
# (묶음 이름, 그 묶음에 속하는 단어들). 위에서부터 먼저 맞는 것을 씁니다.
# 그래서 "후드집업"이 "후드"보다 먼저 와야 합니다.
TYPE_GROUPS = [
    ("후드집업", ["후드집업", "후드 집업"]),
    ("패딩", ["패딩"]),
    ("무스탕", ["무스탕"]),
    ("스웨이드 재킷", ["스웨이드", "라이더"]),
    ("트랙 재킷", ["트랙 재킷", "트랙탑", "트랙 탑", "져지", "저지"]),
    ("코트", ["코트"]),
    ("플리스", ["플리스"]),
    # 반바지는 청바지·편한 바지보다 먼저 봅니다. "데님 반바지"가 청바지 묶음으로 가지 않게.
    ("반바지", ["반바지", "숏팬츠", "숏 팬츠", "쇼츠"]),
    # 카고바지: 주머니 달린 작업복 느낌 바지. 청바지·편한 바지와 따로 봅니다. ("데님 카고"도 카고)
    ("카고바지", ["카고"]),
    ("편한 바지", ["스웨트 팬츠", "트레이닝 팬츠", "트레이닝 바지", "트랙 팬츠", "조거"]),
    ("청바지", ["청바지", "데님", "진"]),
    ("스커트", ["스커트"]),
    ("후드티", ["후드티", "후드"]),
    ("맨투맨", ["맨투맨"]),
    ("가디건", ["가디건"]),
    ("니트", ["니트"]),
    ("티셔츠", ["티셔츠", "티"]),
]


def normalize(text: str) -> str:
    """비교하기 쉽게 글자를 다듬습니다. (자켓→재킷, 소문자로)"""
    return text.replace("자켓", "재킷").lower()


def type_group(subtype: Optional[str]) -> Optional[str]:
    """세부 종류 글자를 묶음 이름으로 바꿉니다. 모르는 종류면 None."""
    if not subtype:
        return None
    text = normalize(subtype)
    for group, words in TYPE_GROUPS:
        if any(w in text for w in words):  # any: 하나라도 맞으면 True
            return group
    return None


def item_group(subtype: Optional[str], details: Optional[str]) -> Optional[str]:
    """세부 종류 + 디테일로 묶음을 정합니다. (규칙 A 보완)

    기본은 type_group(세부 종류)와 같습니다. 딱 하나만 다릅니다:
      세부 종류가 '티셔츠' 묶음이고 디테일에 "후드"가 있으면 → '후드티' 묶음
      (= 그냥 붙는 티셔츠에 모자가 달린 옷. 예: 세부 종류 "긴팔 티셔츠", 디테일 "랩, 후드")
    티셔츠 묶음일 때만 바꿉니다. 후드집업·후드 달린 아우터는 세부 종류로
    이미 다른 묶음(후드집업, 패딩 등)이 정해지므로 여기서 바뀌지 않습니다.
    """
    group = type_group(subtype)
    if group == "티셔츠" and details and "후드" in details:
        return "후드티"
    return group


# 묶음 → 대분류(상의/하의/아우터)
GROUP_CATEGORY = {
    "편한 바지": "하의", "청바지": "하의", "스커트": "하의", "반바지": "하의",
    "카고바지": "하의",
    "패딩": "아우터", "무스탕": "아우터", "스웨이드 재킷": "아우터",
    "트랙 재킷": "아우터", "코트": "아우터",
}


def guess_category(subtype: Optional[str]) -> Optional[str]:
    """상품의 대분류를 세부 종류 글자로 추측합니다.

    상품 이름에 "(아우터)"처럼 적혀 있으면 그걸 가장 먼저 믿습니다.
    """
    if not subtype:
        return None
    if "아우터" in subtype:
        return "아우터"
    group = type_group(subtype)
    if group in GROUP_CATEGORY:
        return GROUP_CATEGORY[group]
    if "팬츠" in subtype or "바지" in subtype:
        return "하의"
    return "상의"


# ─────────────────────────────────────────────
# 2-1. 애매한 세부 종류 좁히기
#      "자켓", "와이드팬츠"처럼 대분류는 알지만 묶음은 모르는 종류.
#      VLM이 상품명의 마지막 단어만 적을 때 자주 나옵니다.
# ─────────────────────────────────────────────
# (대분류, 그 대분류를 뜻하는 애매한 단어들)
AMBIGUOUS_TYPES = [
    ("아우터", ["재킷", "점퍼", "아우터"]),   # normalize()가 "자켓"을 "재킷"으로 바꿔 줌
    ("하의", ["팬츠", "바지"]),
]

# 소재만으로 묶음을 좁힐 수 있을 때: 주 소재 → 묶음 (아우터일 때만 씀)
MATERIAL_TYPE_HINTS = {"가죽/스웨이드": "스웨이드 재킷"}


# 핏 단어 무리: 바지의 핏을 뜻하는 단어들.
# VLM이 "부츠컷 데님진"에서 세부 종류를 "부츠컷"처럼 핏 단어만 적을 때가 있습니다.
# 세부 종류가 이 단어들(+ "핏")로만 되어 있으면 '애매한 하의'로 보고 상품명으로 좁힙니다.
# ("슬림 데님 셔츠"처럼 다른 글자가 섞이면 하의로 보지 않습니다 → 상의를 청바지로 잘못 보내지 않게)
FIT_ONLY_WORDS = ["부츠컷", "스트레이트", "슬림", "스키니", "플레어", "와이드",
                  "테이퍼드", "배기", "조거"]


def is_fit_only(text: str) -> bool:
    """글자가 핏 단어(와 '핏', 띄어쓰기·쉼표)로만 되어 있으면 True. 예: "부츠컷", "와이드 핏" """
    if not any(w in text for w in FIT_ONLY_WORDS):
        return False
    rest = text
    for w in FIT_ONLY_WORDS + ["핏", "fit"]:
        rest = rest.replace(w, "")
    return rest.strip(" ,/·") == ""  # strip: 앞뒤의 띄어쓰기·쉼표 등을 지움


def ambiguous_category(subtype: Optional[str]) -> Optional[str]:
    """애매한 종류 단어가 있으면 그 대분류를, 없으면 None을 돌려줍니다."""
    text = normalize(subtype or "")
    if is_fit_only(text):
        return "하의"
    for category, words in AMBIGUOUS_TYPES:
        if any(w in text for w in words):
            return category
    return None


def group_in_text(text: Optional[str], category: str) -> Optional[str]:
    """글자 안에서 '같은 대분류'의 종류 단어를 찾아 묶음을 돌려줍니다.

    대분류가 다른 묶음은 보지 않습니다.
    예: 아우터인 "데님 자켓"의 "데님"이 청바지(하의)로 가지 않게.
    """
    low = normalize(text or "")
    for group, words in TYPE_GROUPS:
        if GROUP_CATEGORY.get(group) == category and any(w in low for w in words):
            return group
    return None


def resolve_group(subtype: Optional[str], details: Optional[str] = None,
                  material: Optional[str] = None, name: Optional[str] = None):
    """상품의 묶음을 정합니다. (묶음 또는 None, 어떻게 정했는지 설명)을 돌려줍니다.

    ① 세부 종류(+디테일 후드)로 묶음이 정해지면 그대로 씁니다. (item_group)
    ② 애매한 종류(자켓·점퍼·팬츠 등)면 같은 대분류 안에서 좁힙니다.
       상품명 속 단어 → 소재·디테일 속 단어 → 주 소재(가죽/스웨이드) 순서
    ③ 그래도 모르면 None → 에이전트가 종류를 묻습니다. (절대 추천으로 가지 않음)
    """
    group = item_group(subtype, details)
    if group:
        return group, ""
    if not subtype:
        return None, "세부 종류를 모름"
    category = ambiguous_category(subtype)
    if category is None:
        return None, f"'{subtype}'은(는) 종류 묶음 표에 없음"
    for source, text in (("상품명", name), ("소재·디테일", f"{material or ''} {details or ''}")):
        group = group_in_text(text, category)
        if group:
            return group, f"'{subtype}'은(는) 애매해서 {source}의 단어로 '{group}' 묶음으로 좁힘"
    hint = MATERIAL_TYPE_HINTS.get(main_material(material))
    if hint and GROUP_CATEGORY.get(hint) == category:
        return hint, f"'{subtype}'은(는) 애매해서 소재({material})로 '{hint}' 묶음으로 좁힘"
    return None, f"'{subtype}'은(는) 애매한데 상품명·소재로도 묶음을 좁힐 수 없음"


def resolve_category(subtype: Optional[str], group: Optional[str]) -> Optional[str]:
    """대분류. 세부 종류로 묶음을 알면 지금까지와 같고(guess_category),
    애매한 종류를 좁힌 경우에는 좁힌 묶음의 대분류를 씁니다."""
    if type_group(subtype) is None and group in GROUP_CATEGORY:
        return GROUP_CATEGORY[group]
    return guess_category(subtype)


# ─────────────────────────────────────────────
# 3. 핏: 넉넉한 핏 / 슬림 / 플레어 / 기본핏
# ─────────────────────────────────────────────
# 정규식(re): 글자 패턴 찾기.  (?!\s*(넥|포켓)) 은 "뒤에 (띄어쓰기 후) 넥/포켓이 오면 제외".
# 그래서 "와이드 넥라인", "와이드 포켓"은 핏으로 치지 않습니다.
FIT_PATTERNS = {
    "넉넉한 핏": r"와이드(?!\s*(넥|포켓))|루즈|오버핏|벌룬|여유",
    "슬림 핏": r"슬림|스키니",
    "플레어 핏": r"플레어|부츠컷",
    "기본 핏": r"정핏|기본핏|레귤러",
}


def fit_set(details: Optional[str]) -> set[str]:
    """디테일 글자에서 핏 종류를 뽑습니다. 핏 말이 없으면 빈 집합."""
    if not details:
        return set()
    return {fit for fit, pattern in FIT_PATTERNS.items() if re.search(pattern, details)}
    # ↑ 집합 컴프리헨션: for 문으로 조건에 맞는 것만 모아 set을 만드는 한 줄 문법


# ─────────────────────────────────────────────
# 4. 소재: 주 소재(가장 먼저 적힌 소재)를 묶음 이름으로
# ─────────────────────────────────────────────
# 영문 이름도 함께 둡니다. 예: "POLYESTER 100%" → 폴리, "Cotton" → 면 (소문자로 적음)
MATERIAL_GROUPS = {
    "면": ["면", "코튼", "cotton", "데님", "denim", "와플"],
    "폴리": ["폴리에스터", "폴리에스테르", "폴리", "polyester", "poly"],
    "나일론": ["나일론", "nylon"],
    "울": ["울", "캐시미어", "wool", "cashmere"],
    "아크릴": ["아크릴", "acrylic"],
    "레이온": ["레이온", "비스코스", "rayon", "viscose"],
    "가죽/스웨이드": ["스웨이드", "레더", "가죽", "pu", "suede", "leather"],
    "플리스": ["플리스", "후리스", "뽀글이", "fleece"],
    # 스판: '폴리우레탄'은 이름에 '폴리'가 들어 있지만 폴리에스터가 아니라 스판입니다.
    "스판": ["스판", "폴리우레탄", "spandex", "span", "polyurethane", "elastane"],
}


def material_list(text: Optional[str]) -> list[str]:
    """소재 글자에 나온 소재 묶음들을 '적힌 순서대로' 돌려줍니다.

    예: "폴리 90 레이온 10" → ["폴리", "레이온"],  "POLYESTER 100%" → ["폴리"]
    긴 이름부터 찾고, 찾은 자리는 같은 길이의 빈칸으로 덮습니다.
    그래야 "폴리우레탄"이 "폴리"로 한 번 더 잡히지 않고, 위치(순서)도 그대로 남습니다.
    """
    if not text:
        return []
    rest = text.lower()
    pairs = [(w, g) for g, words in MATERIAL_GROUPS.items() for w in words]
    pairs.sort(key=lambda p: len(p[0]), reverse=True)  # 긴 이름부터
    found = []  # (위치, 묶음 이름)
    for word, group in pairs:
        pos = rest.find(word)  # find: 없으면 -1
        while pos != -1:
            found.append((pos, group))
            rest = rest[:pos] + " " * len(word) + rest[pos + len(word):]
            pos = rest.find(word)
    ordered = []
    for _, group in sorted(found):  # 위치 순으로 정렬 (튜플은 앞 칸부터 비교)
        if group not in ordered:
            ordered.append(group)
    return ordered


def main_material(text: Optional[str]) -> Optional[str]:
    """소재 글자에서 '가장 앞에 적힌' 소재의 묶음 이름을 돌려줍니다.

    예: "폴리 90 레이온 10" → "폴리",  "면(추정)" → "면",  "POLYESTER 100%" → "폴리"
    """
    found = material_list(text)
    return found[0] if found else None


# ─────────────────────────────────────────────
# 5. 계절: 소재·두께 단어로 추측
# ─────────────────────────────────────────────
WARM_WORDS = ["기모", "울", "캐시미어", "퍼", "플리스", "후리스", "뽀글이", "패딩",
              "무스탕", "보아"]
COOL_WORDS = ["린넨", "시스루", "메쉬", "반팔", "민소매"]


def guess_seasons(material: Optional[str], details: Optional[str]) -> Optional[list[str]]:
    """소재와 디테일로 입을 계절을 추측합니다. 근거가 없으면 None(모름).

    - 따뜻한 단어가 있으면 가을·겨울
    - 시원한 단어가 있으면 봄·여름
    - 소재는 아는데 특별한 단어가 없으면 봄·가을(간절기)
    - 소재도 모르고 디테일에도 단서가 없으면 None → 에이전트가 질문
    """
    text = f"{material or ''} {details or ''}"
    if any(w in text for w in WARM_WORDS):
        return ["가을", "겨울"]
    if any(w in text for w in COOL_WORDS):
        return ["봄", "여름"]
    if material:
        return ["봄", "가을"]
    return None


# ─────────────────────────────────────────────
# 6. 디테일: 쉼표로 나눈 조각 비교
# ─────────────────────────────────────────────
def detail_parts(details: Optional[str]) -> list[str]:
    """디테일을 쉼표로 나누고, 핏 조각과 공백은 뺀 목록으로 돌려줍니다.

    핏은 비슷한 옷 찾기에서 이미 비교했으니, 여기서는 핏이 아닌 디테일만 봅니다.
    """
    if not details:
        return []
    parts = []
    for raw in details.split(","):
        part = raw.strip().replace(" ", "")
        if part and not fit_set(raw.strip()) and part not in ("핏", "기본"):
            parts.append(part)
    return parts


def same_detail(a: str, b: str) -> bool:
    """두 디테일 조각이 같은 말인지. 한쪽이 다른 쪽을 품고 있으면 같다고 봅니다.
    예: "워싱"과 "빈티지워싱" → 같음
    """
    return a in b or b in a


# ─────────────────────────────────────────────
# 7. 질문 문장: 빠진 칸 → 물어볼 말
# ─────────────────────────────────────────────
QUESTIONS = {
    "price": "가격이 얼마예요?",
    "subtype": "어떤 종류의 옷이에요?",
    "color": "정확한 색이 뭐예요?",
    "material": "소재가 뭐예요?",
    "details": "어떤 디테일(핏, 넥라인, 장식)이 있어요?",
}

# '네'처럼 받아들이는 대답 (사진 속 색이 하나일 때 "이 색으로 살 거예요?"에 대한 답)
YES_WORDS = {"네", "예", "응", "어", "맞아요", "맞아", "yes", "y"}


def color_choice_question(photo_colors: list[str]) -> str:
    """선택한 색을 모를 때, 사진 속 색으로 '고르기 질문'을 만듭니다.

    사진 속 색으로 색을 정해 버리지 않고(추측 금지), 사용자에게 고르게 합니다.
      하나: "사진 속 색은 블랙인데, 이 색으로 살 거예요?"
      여러 개: "블랙, 브라운 중 어떤 색으로 살 거예요?"
      없음: 원래 질문 "정확한 색이 뭐예요?"
    VLM이 영어로 준 색("purple")은 보여 주기용 한글("퍼플")로 바꿔서 묻습니다.
    """
    photo_colors = [display_color(c) for c in photo_colors]
    if len(photo_colors) == 1:
        return f"사진 속 색은 {photo_colors[0]}인데, 이 색으로 살 거예요?"
    if len(photo_colors) > 1:
        return f"{', '.join(photo_colors)} 중 어떤 색으로 살 거예요?"
    return QUESTIONS["color"]


# 옷장에서 이 세부 종류가 적힌 옷은 정보가 불확실하니 비슷한 옷 찾기에서 뺍니다.
UNSURE_SUBTYPES = {"확인 필요", ""}


# ─────────────────────────────────────────────
# 8. 후드 종류 나누기 (규칙 A)
#    "모자 달린 얇은 티셔츠"(후드 티셔츠)와 "도톰한 스웻형 후드티"는 다른 종류.
# ─────────────────────────────────────────────
THICK_WORDS = ["기모", "도톰", "두꺼", "쭈리", "와플", "플리스", "후리스", "스웻", "스웨트"]
THIN_WORDS = ["얇", "시스루", "레이스", "붙는", "핏함", "슬림"]


def hood_kind(subtype: Optional[str], material: Optional[str],
              details: Optional[str]) -> Optional[str]:
    """후드 종류를 '후드 티셔츠' 또는 '스웻 후드티'로 나눕니다. 모르면 None.

    단서는 아래 순서로, 먼저 결정되는 것을 씁니다. (상품 이름은 쓰지 않음)
      ① 세부 종류에 "티셔츠"/"tee"가 함께 적혀 있거나, 세부 종류가 '티셔츠' 묶음이면
         (디테일의 "후드"로 후드티 묶음에 온 경우) → 후드 티셔츠
      ② 소재·디테일에 두께 단어가 있으면 → 도톰(스웻) / 얇음(티셔츠)
      ③ 그래도 모르면 주 소재: 면이면 스웻, 면이 아니면 후드 티셔츠
    """
    sub = (subtype or "").lower()
    if "티셔츠" in sub or "tee" in sub or type_group(subtype) == "티셔츠":
        return "후드 티셔츠"
    text = f"{material or ''} {details or ''}"
    if any(w in text for w in THICK_WORDS):
        return "스웻 후드티"
    if any(w in text for w in THIN_WORDS):
        return "후드 티셔츠"
    mat = main_material(material)
    if mat is None:
        return None  # 단서 없음 → 나누지 않음 (소재를 물어볼 길로 감)
    return "스웻 후드티" if mat == "면" else "후드 티셔츠"


def same_kind(group: Optional[str], a: tuple, b: tuple) -> bool:
    """같은 종류 묶음 안에서 더 잘게 나눠도 같은 종류인지.

    a, b: (세부 종류, 소재, 디테일). 지금은 후드티 묶음만 더 나눕니다.
    한쪽이라도 모르면(None) 같은 종류로 봅니다.
    """
    if group != "후드티":
        return True
    ka, kb = hood_kind(*a), hood_kind(*b)  # *a: 튜플을 풀어서 칸마다 넣기
    return ka is None or kb is None or ka == kb


# ─────────────────────────────────────────────
# 9. 무늬와 '작은 차이' (규칙 B)
#    "같은 디자인이면 색만 달라도 같은 옷"
# ─────────────────────────────────────────────
PATTERN_WORDS = {
    "체크": ["체크"], "스트라이프": ["스트라이프", "줄무늬"], "플라워": ["플라워", "꽃"],
    "그래픽": ["그래픽", "프린트"], "도트": ["도트", "땡땡이"], "레오파드": ["레오파드", "호피"],
}
GENERIC_PATTERN_WORDS = ["무늬", "패턴"]  # 어떤 무늬인지 안 적혀 있을 때


def pattern_set(*texts: Optional[str]) -> set[str]:
    """색·디테일 글자에서 무늬 종류를 뽑습니다. 무늬가 없으면 빈 집합.

    *texts: 글자를 몇 개든 받을 수 있다는 뜻. 예: pattern_set(color, details)
    "체크 패턴"처럼 구체적인 무늬가 있으면 '패턴' 같은 일반 단어는 무시합니다.
    """
    text = " ".join(t for t in texts if t)
    found = {kind for kind, words in PATTERN_WORDS.items() if any(w in text for w in words)}
    if not found and any(w in text for w in GENERIC_PATTERN_WORDS):
        found.add("무늬")
    return found


# 규칙 B의 '작은 차이'(크롭·기장·패치·로고·자수·지퍼·단추·포켓·스트링)와
# 소재 정보(두께·안감·신축)는 아래 큰 디테일 목록에 없으므로 차이로 세지 않습니다.

# 규칙 C: 옷의 '느낌'을 바꾸는 큰 디테일 (비침·노출·장식)
# 실루엣·기장(플레어, A라인, 언발란스, 미디 등)은 여기에 넣지 않습니다.
# 이 목록에 없는 디테일(넥라인, 허리 스트랩, 워싱 등)은 큰 차이로 세지 않습니다.
BIG_DETAIL_WORDS = {
    "비침": ["시스루", "시어", "레이스", "메쉬"],
    # 규칙 F-1: 깊게 파인 넥라인도 '노출'로 셉니다. (그냥 "브이넥"은 세지 않음)
    #          하프넥·스탠드 카라처럼 목을 세운 모양은 여기에 넣지 않습니다. (T13)
    "노출": ["오프숄더", "컷아웃", "트임", "백리스", "홀터",
             "딥브이", "딥 브이", "딥v", "딥V", "딥넥", "깊게 파인"],
    "장식": ["프릴", "러플", "리본", "셔링", "퍼", "보아"],
}


def big_details(details: Optional[str]) -> list[str]:
    """디테일 글자에서 '큰 디테일' 단어를 뽑습니다. 예: "체크 패턴, 시스루" → ["시스루"]"""
    if not details:
        return []
    # "지퍼" 안의 "퍼"를 털(퍼)로 잘못 세지 않도록, 지퍼라는 말을 먼저 지웁니다.
    text = details.replace("지퍼", "")
    return [w for words in BIG_DETAIL_WORDS.values() for w in words if w in text]
    # ↑ 이중 for 컴프리헨션: 묶음마다, 그 안의 단어마다 돌면서 글자에 있는 것만 모음


# ─────────────────────────────────────────────
# 10. 규칙 E: 그 종류라면 당연한 것은 큰 차이로 세지 않기
# ─────────────────────────────────────────────
# E-1. 그 종류에 '원래 있는' 큰 디테일. 상품 쪽·내 옷 쪽 모두에서 세지 않습니다.
#      누가 봐도 당연한 것만 넣습니다. (예: 무스탕 = 털(퍼/보아)이 달린 옷)
#      스웨이드 재킷은 넣지 않습니다 → 보아 카라·퍼 카라는 계속 차이로 셈
INHERENT_DETAILS = {
    "무스탕": ["퍼", "보아"],
}

# E-2. 가죽 느낌 옷 묶음. 진짜 가죽과 합성(PU·폴리)의 소재 차이를 세지 않습니다.
#      (레더 자켓은 소재 힌트로 '스웨이드 재킷' 묶음이 되므로 여기에 포함됨)
LEATHER_LIKE_GROUPS = {"무스탕", "스웨이드 재킷"}
# 가죽 느낌 옷에서 '같은 소재'로 보는 주 소재들: 진짜 가죽·스웨이드·PU, 폴리(합성)
LEATHER_LIKE_MATERIALS = {"가죽/스웨이드", "폴리"}


def big_details_for(details: Optional[str], group: Optional[str]) -> list[str]:
    """규칙 E-1: 그 종류에 원래 있는 큰 디테일을 뺀 큰 디테일 목록"""
    inherent = INHERENT_DETAILS.get(group, [])
    return [w for w in big_details(details) if w not in inherent]


def leather_like_same(mat_a: Optional[str], mat_b: Optional[str], group: Optional[str]) -> bool:
    """규칙 E-2: 가죽 느낌 옷이고 두 주 소재가 모두 '가죽 느낌'이면 True (차이로 세지 않음)"""
    return (group in LEATHER_LIKE_GROUPS
            and mat_a in LEATHER_LIKE_MATERIALS and mat_b in LEATHER_LIKE_MATERIALS)


# 규칙 D: 이 종류 묶음끼리는 비슷한 옷 찾기에서 핏을 비교하지 않습니다.
# (스커트의 '와이드'는 안에 덧댄 바지의 핏일 수 있어서, 바지 핏 규칙을 쓰지 않음)
NO_FIT_GROUPS = {"스커트"}


# ─────────────────────────────────────────────
# 11. 하의 기장 (규칙 B 보완)
#     하의(스커트·바지)는 기장이 다르면 느낌이 크게 달라서 '큰 차이 1개'로 셉니다.
#     상의·아우터의 크롭·기장은 지금처럼 작은 차이(세지 않음)입니다.
# ─────────────────────────────────────────────
# (기장 이름, 그 기장을 뜻하는 단어들). 위에서부터 먼저 맞는 것을 씁니다.
# 스커트의 미니와 바지의 반바지는 같은 '짧은 기장'으로 봅니다. (롱·긴바지도 마찬가지)
LENGTH_WORDS = [
    ("짧은 기장", ["미니", "반바지", "숏팬츠", "숏 팬츠", "쇼츠"]),
    ("중간 기장", ["미디", "무릎"]),   # "미디움", "무릎 밑"도 여기에 걸림
    ("긴 기장", ["롱", "맥시", "긴바지"]),
]


def bottom_length(*texts: Optional[str]) -> Optional[str]:
    """세부 종류·디테일 글자에서 하의 기장을 뽑습니다. 기장 말이 없으면 None(모름).

    모르면 추측하지 않습니다. 예: "와이드, 스커트 레이어드" → None
    예: "미니 기장, 랩 디자인" → "짧은 기장",  "롱 기장" → "긴 기장"
    """
    text = " ".join(t for t in texts if t)
    for length, words in LENGTH_WORDS:
        if any(w in text for w in words):
            return length
    return None


# ─────────────────────────────────────────────
# 12. 규칙 F-2: 상의의 '정반대 핏'
#     슬림 ↔ 넉넉한 핏(오버·루즈 등)만 큰 차이 1개로 셉니다.
#     슬림 vs 기본, 기본 vs 넉넉처럼 조금 다른 것과, 핏을 모르는 경우는 세지 않습니다.
# ─────────────────────────────────────────────
OPPOSITE_FITS = {("슬림 핏", "넉넉한 핏"), ("넉넉한 핏", "슬림 핏")}


def opposite_fit(details_a: Optional[str], details_b: Optional[str]) -> Optional[str]:
    """두 디테일의 핏이 정반대면 "슬림 핏 vs 넉넉한 핏" 같은 글자를, 아니면 None."""
    for fa in sorted(fit_set(details_a)):
        for fb in sorted(fit_set(details_b)):
            if (fa, fb) in OPPOSITE_FITS:
                return f"{fa} vs {fb}"
    return None
