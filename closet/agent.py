"""클로젯투미 에이전트의 두뇌 (규칙 기반, 유료 API 없음).

어떻게 움직이나요?
    1) '관찰 노트'(지금까지 알아낸 것)를 봅니다.
    2) choose_next_action()이 다음 행동을 '하나만' 고릅니다.
    3) 그 행동을 하고, 결과를 관찰 노트에 적습니다.
    4) 판정이 나오면 멈춥니다.
    매 단계는 "관찰 → 행동 → 이유"로 결정 기록(log)에 남습니다.

모든 행동을 순서대로 다 돌리지 않습니다.
예를 들어 예산을 넘으면 비슷한 옷 찾기도, 질문도 하지 않고 바로 멈춥니다.
"""

from dataclasses import dataclass, field
from typing import Callable, Optional

from closet import rules
from closet.models import ClothingItem

# 행동 이름 (오타를 막으려고 상수로 둡니다)
CHECK_BUDGET = "예산 확인"
FIND_SIMILAR = "옷장에서 비슷한 옷 찾기"
COMPARE = "세부 비교"
ASK = "나에게 질문"
COUNT_OUTFITS = "내 옷과 코디 조합 세기"
DECIDE = "판정 내리기"


@dataclass
class Product:
    """장바구니에 담은 상품 하나. 빈칸(None)이 있을 수 있습니다."""

    id: str
    name: str
    price: Optional[int] = None
    subtype: Optional[str] = None
    color: Optional[str] = None
    material: Optional[str] = None
    details: Optional[str] = None
    # 사진 속 색 목록 (참고용). 색(color)을 모를 때 '고르기 질문'에만 씁니다.
    # 이 값으로 색을 정해 판정하지는 않습니다. (추측 금지)
    photo_colors: list[str] = field(default_factory=list)

    @classmethod  # classmethod: 객체 없이 Product.from_dict(...)로 부르는 함수
    def from_dict(cls, d: dict) -> "Product":
        """딕셔너리에서 상품 칸만 골라 Product를 만듭니다. (정답 칸은 읽지 않음)"""
        return cls(id=d["id"], name=d.get("name", ""), price=d.get("price"),
                   subtype=d.get("subtype"), color=d.get("color"),
                   material=d.get("material"), details=d.get("details"),
                   photo_colors=list(d.get("photo_colors") or []))


@dataclass
class Step:
    """결정 기록 한 줄: 관찰 → 행동 → 이유"""

    observation: str
    action: str
    reason: str

    def __str__(self) -> str:  # print 했을 때 보이는 모양
        return f"관찰: {self.observation}\n   → 행동: {self.action}\n   → 이유: {self.reason}"


@dataclass
class Result:
    """에이전트의 최종 결과."""

    verdict: str                      # 추천 / 보류 / 비추천 / 질문 필요
    label: str                        # 예: "비추천 (예산 초과)"
    question: Optional[str] = None    # 질문했다면 그 문장
    asked_fields: list[str] = field(default_factory=list)  # 물어본 칸 이름들
    evidence_items: list[str] = field(default_factory=list)  # 근거가 된 내 옷 번호
    log: list[Step] = field(default_factory=list)


class ClosetAgent:
    """옷장과 예산을 들고, 상품 하나에 대해 '사도 되는지' 판단하는 에이전트."""

    MAX_STEPS = 10  # 혹시 규칙 실수로 끝없이 돌지 않게 하는 안전장치

    def __init__(self, closet: list[ClothingItem], budget: dict,
                 ask_user: Optional[Callable[[str, list[str]], Optional[str]]] = None):
        """
        ask_user: 질문을 받으면 답을 돌려주는 함수. (화면이나 '가상 사용자'가 들어갈 자리)
                  ask_user(질문 문장, 묻는 칸 이름 목록) 모양으로 부릅니다.
                  예: ask_user("정확한 색이 뭐예요?", ["color"]) → "블랙"
                  없으면(None) 답을 못 받으니 '질문 필요'로 판정하고 멈춥니다.
        """
        self.closet = closet
        self.budget = budget
        self.ask_user = ask_user

    # ─────────────────────────────────────
    # 바깥에서 부르는 함수
    # ─────────────────────────────────────
    def run(self, product: Product) -> Result:
        notes: dict = {"product": product}  # 관찰 노트
        log: list[Step] = []
        observation = self._describe_product(product)

        for _ in range(self.MAX_STEPS):  # _ : 쓰지 않는 반복 변수
            action, reason, extra = self.choose_next_action(notes)
            log.append(Step(observation, action, reason))

            if action == DECIDE:
                result: Result = extra
                result.log = log
                return result

            # 행동을 하고, 그 결과가 다음 단계의 '관찰'이 됩니다.
            observation = self._do(action, extra, notes)

        raise RuntimeError("단계가 너무 많습니다. 규칙에 빠진 길이 있는지 확인하세요.")

    # ─────────────────────────────────────
    # 핵심: 다음 행동 하나 고르기
    # ─────────────────────────────────────
    def choose_next_action(self, notes: dict):
        """관찰 노트를 보고 (행동, 이유, 추가정보)를 돌려줍니다."""
        p: Product = notes["product"]

        # 질문을 했는데 답을 못 받았으면 → 질문 필요로 멈춤
        if notes.get("unanswered"):
            fields = notes["unanswered"]
            return DECIDE, "빠진 정보를 알아야 다음 단계로 갈 수 있는데 아직 답이 없음", Result(
                verdict="질문 필요", label="질문 필요",
                question=self._question(fields, p),
                asked_fields=fields,
                evidence_items=[c.id for c in notes.get("candidates", [])])

        # 1단계: 예산
        if "over_budget" not in notes:
            if p.price is None:
                return ASK, "예산을 확인하려면 가격이 필요함", ["price"]
            return CHECK_BUDGET, "예산을 넘으면 다른 정보와 상관없이 결론이 나므로 가장 먼저 봄", None
        if notes["over_budget"]:
            return DECIDE, "가격이 남은 예산보다 큼. 빠진 정보를 알아도 결론이 바뀌지 않으므로 질문하지 않음", Result(
                verdict="비추천", label="비추천 (예산 초과)")

        # 2단계: 비슷한 옷 찾기
        if "candidates" not in notes:
            if not p.subtype:
                return ASK, "비슷한 옷을 찾으려면 어떤 종류의 옷인지 알아야 함", ["subtype"]
            group, how = self._resolve(p)
            if group is None:
                # 묶음 표에 없는 종류: 먼저 종류를 한 번 물음 (바로 '비슷한 옷 없음'으로 가지 않게)
                if notes.get("asked_subtype"):
                    # 대답을 받았는데도 표에 없으면 → 내 옷장에 그런 종류가 없다는 뜻으로 보고,
                    # '같은 대분류에 비슷한 옷 없음'으로 계속 판정합니다. (끝없이 묻지 않음)
                    return FIND_SIMILAR, (f"{how}. 종류를 대답받았으므로, 같은 대분류에서 "
                                          "비슷한 옷이 없는 것으로 보고 계속 판정함"), None
                return ASK, f"{how}. 묶음을 모르면 비슷한 옷을 찾을 수 없으므로 추천하지 않고 종류를 물음", ["subtype"]
            reason = "예산 안이므로, 이미 비슷한 옷이 있는지 봐야 함"
            return FIND_SIMILAR, reason + (f" ({how})" if how else ""), None

        candidates: list[ClothingItem] = notes["candidates"]
        if "comparison" in notes:
            # 규칙 C: 세부 비교에서 큰 차이 2개 이상인 옷은 '다른 옷'으로 보고 뺍니다.
            candidates = notes["comparison"]["kept"]

        # 3-가) 비슷한 옷이 있음 → 세부 비교 길
        if candidates:
            if "comparison" not in notes:
                # 세부 비교에 필요한 정보: 소재(주 소재), 디테일(무늬·큰 디테일)
                # 색은 묻지 않습니다. 규칙 B로 세부 비교에서는 색을 세지 않기 때문입니다.
                # (색은 코디 조합을 셀 때만 필요 → 아래 3-나)에서 물음)
                missing = [f for f in ("material", "details") if not getattr(p, f)]
                if missing:
                    names = ", ".join(rules.QUESTIONS[f] for f in missing)
                    return ASK, f"비슷한 옷과 세부 비교를 하려는데 정보가 빠짐 ({names})", missing
                return COMPARE, "비슷한 옷이 있으니, 거의 같은지 조금 다른지 따져 봐야 함", None
            same = notes["comparison"]["same"]
            ids = notes["comparison"]["ranked"]  # 가장 비슷한 옷부터
            if same:
                # 근거는 '거의 같은 옷'만이 아니라 비슷한 옷 전체 (거의 같은 옷이 앞쪽)
                return DECIDE, "큰 차이가 0개인 옷(같은 디자인)이 이미 있음", Result(
                    verdict="비추천", label="비추천 (거의 같은 옷 있음)", evidence_items=ids)
            return DECIDE, "비슷한 옷은 있지만 큰 차이가 1개 있음 (소재·무늬·큰 디테일·하의 기장·정반대 핏 중, 색은 따지지 않음)", Result(
                verdict="보류", label="보류", evidence_items=ids)

        # 3-나) 비슷한 옷이 없음 → 코디 조합 세기 길
        if "outfits" not in notes:
            missing = []
            if not p.color:
                missing.append("color")
            if rules.guess_seasons(p.material, p.details) is None:
                missing.append("material")  # 계절은 소재·두께로 판단하므로 소재를 물음
            if missing:
                names = ", ".join(rules.QUESTIONS[f] for f in missing)
                return ASK, f"코디 조합을 세려는데 색이나 계절(소재)을 모름 ({names})", missing
            why = ("비교해 보니 남은 후보가 모두 큰 차이 2개 이상이라 다른 옷임"
                   if "comparison" in notes else "비슷한 옷이 없음")
            return COUNT_OUTFITS, f"{why}. 내 옷과 얼마나 같이 입을 수 있는지 봄", None

        return DECIDE, f"비슷한 옷이 없고 예산 안. 내 옷과 {notes['outfits']}가지 조합 가능", Result(
            verdict="추천", label="추천")

    # ─────────────────────────────────────
    # 행동 실행 (결과를 관찰 노트에 적고, 관찰 문장을 돌려줌)
    # ─────────────────────────────────────
    def _do(self, action: str, extra, notes: dict) -> str:
        p: Product = notes["product"]

        if action == CHECK_BUDGET:
            remaining = self.budget["remaining"]
            notes["over_budget"] = p.price > remaining
            sign = "초과" if notes["over_budget"] else "예산 안"
            return f"가격 {p.price:,}원 / 남은 예산 {remaining:,}원 → {sign}"

        if action == FIND_SIMILAR:
            notes["candidates"] = self._find_similar(p)
            if not notes["candidates"]:
                group = self._resolve(p)[0]
                if group is None:  # 대답받은 종류가 표에 없음
                    category = rules.resolve_category(p.subtype, None)
                    return f"'{p.subtype}'은(는) 종류 표에 없음 → {category}에서 비슷한 옷 없음으로 봄"
                kind = rules.hood_kind(p.subtype, p.material, p.details) if group == "후드티" else None
                return f"'{kind or group}' 종류에서 비슷한 옷 없음"
            desc = ", ".join(f"{c.id}번({c.color} {c.subtype})" for c in notes["candidates"])
            # 아직 비교 전이므로 '비슷한 옷'이 아니라 '비교할 후보'라고 부릅니다.
            return f"같은 종류라 비교할 후보: {desc}"

        if action == COMPARE:
            notes["comparison"] = self._compare(p, notes["candidates"])
            return notes["comparison"]["text"]

        if action == COUNT_OUTFITS:
            count, text = self._count_outfits(p)
            notes["outfits"] = count
            return text

        if action == ASK:
            fields: list[str] = extra
            question = self._question(fields, p)
            answer = self.ask_user(question, fields) if self.ask_user else None
            if not answer:
                notes["unanswered"] = fields
                return f"질문함: \"{question}\" → 아직 답 없음"
            # "이 색으로 살 거예요?"에 '네'라고 하면 → 사진 속 그 색으로 정함
            if fields[0] == "color" and len(p.photo_colors) == 1 and answer.strip().lower() in rules.YES_WORDS:
                answer = p.photo_colors[0]  # 원래 글자 그대로 (예: "Blue"). 비교표가 영어도 알아봄
            # 답을 받으면 첫 번째 빈칸에 채웁니다. (한 번에 하나씩 묻는 화면을 가정)
            setattr(p, fields[0], answer)  # setattr: 칸 이름(글자)으로 값을 넣는 함수
            if fields[0] == "subtype":
                notes["asked_subtype"] = True  # 종류는 한 번만 묻기 (끝없이 묻지 않게)
            return f"질문함: \"{question}\" → 답: {answer}"

        raise ValueError(f"모르는 행동: {action}")

    # ─────────────────────────────────────
    # 행동별 세부 규칙
    # ─────────────────────────────────────
    @staticmethod
    def _question(fields: list[str], p: Product) -> str:
        """빈칸 목록 → 질문 문장. 색은 사진 속 색이 있으면 '고르기 질문'으로 바꿈"""
        parts = []
        for f in fields:
            if f == "color" and not p.color:
                parts.append(rules.color_choice_question(p.photo_colors))
            else:
                parts.append(rules.QUESTIONS[f])
        return " ".join(parts)

    @staticmethod  # staticmethod: self(객체)를 쓰지 않는 함수
    def _resolve(p: Product):
        """상품의 (묶음, 이유). 애매한 종류는 상품명·소재로 좁힘 (rules.resolve_group)"""
        return rules.resolve_group(p.subtype, p.details, p.material, p.name)

    def _find_similar(self, p: Product) -> list[ClothingItem]:
        """같은 대분류 + 같은 종류 묶음 + 핏이 충돌하지 않는 옷을 찾습니다."""
        # 묶음: 세부 종류로 정하되, '티셔츠 + 디테일 후드'는 후드티 묶음 (규칙 A),
        #       애매한 종류(자켓 등)는 상품명·소재로 좁힘 (rules.resolve_group)
        group, _ = self._resolve(p)
        category = rules.resolve_category(p.subtype, group)
        p_fits = rules.fit_set(p.details)
        p_tags = (p.subtype, p.material, p.details)
        found = []
        for item in self.closet:
            # 세부 종류가 "확인 필요"이거나 빈칸인 옷은 정보가 불확실해서 뺍니다.
            if (item.subtype or "") in rules.UNSURE_SUBTYPES:
                continue
            if item.category != category:
                continue
            # 내 옷의 묶음도 상품과 같은 방법으로 정합니다. 그냥 "바지"처럼 애매한 종류는
            # 디테일·소재 단어로 좁히고, 그래도 모르면 None (= 대분류만 아는 '애매한 하의')
            if group is None or rules.resolve_group(item.subtype, item.details, item.material)[0] != group:
                continue
            # 규칙 A: 같은 묶음이라도 더 잘게 나눈 종류가 다르면 뺍니다.
            # 예: 얇은 후드 티셔츠 vs 도톰한 스웻 후드티
            if not rules.same_kind(group, p_tags, (item.subtype, item.material, item.details)):
                continue
            # 둘 다 핏이 적혀 있는데 겹치는 핏이 없으면 다른 옷으로 봅니다.
            # 예: 슬림 청바지 vs 와이드 청바지
            # 규칙 D: 스커트끼리는 핏을 비교하지 않습니다.
            item_fits = rules.fit_set(item.details)
            if group in rules.NO_FIT_GROUPS:
                item_fits = set()
            if p_fits and item_fits and not (p_fits & item_fits):
                continue
            found.append(item)
        return found

    def _compare(self, p: Product, candidates: list[ClothingItem]) -> dict:
        """후보 하나하나와의 '큰 차이' 개수를 셉니다. (규칙 C)

        큰 차이 = 무늬 다름(1) + 주 소재 다름(1)
                  + 한쪽에만 있는 큰 디테일(상품 쪽, 내 옷 쪽 모두 하나마다 1)
          (종류는 찾기 단계에서 이미 같은 것만 남겼으므로 여기서는 0)
          0개 → 거의 같은 옷,  1개 → 비슷하지만 다름,  2개 이상 → 다른 옷(후보에서 뺌)
        + 하의 기장 차이(미니/미디/롱, 반바지/긴바지. 둘 다 알 때만 1)
                  + 상의의 정반대 핏(슬림 ↔ 넉넉, 규칙 F-2, 1)
        색은 세지 않습니다. 작은 차이(크롭·패치·지퍼, 상의·아우터의 기장 등)도 세지 않습니다.
        규칙 F-1: 깊게 파인 넥라인(딥브이넥 등)은 큰 디테일의 '노출'로 셉니다.
        규칙 E: 그 종류에 원래 있는 큰 디테일(예: 무스탕의 퍼)은 세지 않고(E-1),
                가죽 느낌 옷에서 진짜 가죽 vs 합성(PU·폴리) 소재 차이도 세지 않습니다(E-2).
        """
        group, _ = self._resolve(p)  # 후보는 모두 상품과 같은 묶음
        p_mat = rules.main_material(p.material)
        p_pat = rules.pattern_set(p.color, p.details)
        p_big = rules.big_details_for(p.details, group)
        p_colors = rules.color_set(p.color)
        category = rules.resolve_category(p.subtype, group)  # 상의/하의/아우터
        p_len = rules.bottom_length(p.subtype, p.details)     # 하의 기장 (모르면 None)
        counts, lines = {}, []  # counts: 번호 → 큰 차이 개수
        color_diff = {}
        for c in candidates:
            diffs = []
            c_pat = rules.pattern_set(c.color, c.details)
            if p_pat != c_pat:
                diffs.append(f"무늬({'·'.join(sorted(p_pat)) or '없음'} vs "
                             f"{'·'.join(sorted(c_pat)) or '없음'})")
            notes = []  # 규칙 E로 세지 않은 것 (결정 기록용)
            c_mat = rules.main_material(c.material)
            if p_mat and c_mat and p_mat != c_mat:
                if rules.leather_like_same(p_mat, c_mat, group):
                    notes.append(f"소재({p_mat} vs {c_mat})는 가죽 느낌 옷이라 세지 않음")
                else:
                    diffs.append(f"소재({p_mat} vs {c_mat})")
            c_big = rules.big_details_for(c.details, group)
            skipped = [w for w in rules.big_details(c.details) + rules.big_details(p.details)
                       if w not in c_big + p_big]
            if skipped:
                notes.append(f"{'·'.join(dict.fromkeys(skipped))}는 {group}에 원래 있어서 세지 않음")
                # dict.fromkeys: 순서를 지키면서 중복을 없애는 방법
            # 다른 점은 양쪽에서 셉니다: 상품에만 있는 것 + 내 옷에만 있는 것
            diffs += [f"상품에만 있는 큰 디테일({w})" for w in p_big if w not in c_big]
            diffs += [f"내 옷에만 있는 큰 디테일({w})" for w in c_big if w not in p_big]
            # 하의 기장 (규칙 B 보완): 둘 다 기장을 알 때만, 다르면 큰 차이 1개
            if category == "하의":
                c_len = rules.bottom_length(c.subtype, c.details)
                if p_len and c_len and p_len != c_len:
                    diffs.append(f"기장({p_len} vs {c_len})")
            # 규칙 F-2: 상의의 정반대 핏 (슬림 ↔ 넉넉)
            if category == "상의":
                fit_gap = rules.opposite_fit(p.details, c.details)
                if fit_gap:
                    diffs.append(f"핏({fit_gap})")
            counts[c.id] = len(diffs)
            color_diff[c.id] = not (p_colors & rules.color_set(c.color))
            verdict = {0: "거의 같음", 1: "비슷하지만 다름"}.get(len(diffs), "다른 옷 → 뺌")
            # 상품 색을 모르면 "색은 다름"이라고 쓰지 않음 (모르는 것을 다르다고 하지 않게)
            color_note = f", 색은 다름({c.color}) 세지 않음" if color_diff[c.id] and p.color else ""
            color_note += "".join(f", {n}" for n in notes)
            lines.append(f"{c.id}번: 큰 차이 {len(diffs)}개"
                         + (f" [{', '.join(diffs)}]" if diffs else "") + f" → {verdict}{color_note}")

        kept = [c for c in candidates if counts[c.id] <= 1]
        same = [c for c in kept if counts[c.id] == 0]
        # 큰 차이가 적은 순서, 같으면 색이 같은 옷 먼저 (튜플은 앞 칸부터 비교됨)
        ranked = sorted((c.id for c in kept), key=lambda i: (counts[i], color_diff[i]))
        return {"same": same, "kept": kept, "ranked": ranked, "text": " / ".join(lines)}

    def _count_outfits(self, p: Product) -> tuple[int, str]:
        """상품과 같이 입을 수 있는 내 옷 조합 수를 셉니다.

        - 상의 ↔ 하의, 아우터 ↔ (상의 또는 하의)
        - 계절이 하나라도 겹쳐야 함
        - 색: 둘 중 하나가 기본색이거나 같은 색이면 어울린다고 봄
        """
        category = rules.resolve_category(p.subtype, self._resolve(p)[0])
        seasons = set(rules.guess_seasons(p.material, p.details) or [])
        p_colors = rules.color_set(p.color)
        partner = {"상의": {"하의"}, "하의": {"상의"}, "아우터": {"상의", "하의"}}[category]
        count = 0
        for item in self.closet:
            if item.category not in partner:
                continue
            if not (seasons & set(item.seasons)):
                continue
            c_colors = rules.color_set(item.color)
            neutral = (p_colors & rules.NEUTRAL_COLORS) or (c_colors & rules.NEUTRAL_COLORS)
            if neutral or (p_colors & c_colors):
                count += 1
        return count, (f"{category}이므로 {'/'.join(sorted(partner))}와 짝지음, "
                       f"계절 {'·'.join(sorted(seasons))} 기준 → {count}가지 조합")

    def _describe_product(self, p: Product) -> str:
        """첫 관찰 문장: 상품 요약 + 빈칸 목록"""
        labels = {"price": "가격", "subtype": "종류", "color": "색",
                  "material": "소재", "details": "디테일"}
        missing = [label for f, label in labels.items() if getattr(p, f) in (None, "")]
        price = f"{p.price:,}원" if p.price is not None else "가격 모름"
        # 빈칸은 "None" 대신 사람이 읽는 말로 보여 줍니다. (`a or b`: a가 비어 있으면 b)
        text = f"상품 '{p.name}' ({p.subtype or '종류 모름'}, {p.color or '색 모름'}, {price})"
        return text + (f", 빈칸: {', '.join(missing)}" if missing else "")
