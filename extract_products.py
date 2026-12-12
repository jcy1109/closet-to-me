"""상품 캡처 → (Gemini로 정보 뽑기) → 정답표와 비교한 검증 표 + 에이전트 판정.

실행:
    python extract_products.py            # 캡처 폴더의 모든 상품
    python extract_products.py T06 T17    # 특정 상품만

- 캡처는 원본 폴더에서 읽기 전용으로, 메모리로만 읽습니다. (복사·저장 안 함)
- 한 상품의 캡처 여러 장(T06_1, T06_2 …)을 묶어서 '한 번의 호출'로 보냅니다.
- 한 번 실행에 최대 6번(= 상품 6개)만 호출하고, 한도 오류가 나면 바로 멈춥니다.
- 이미 뽑은 상품은 data/vision_cache.json 에 저장해 두고 다시 보내지 않습니다.
  캐시 키 = 상품 번호 + 이미지 내용 해시 (캡처를 바꾸면 다시 뽑음)
- 검증 표는 results/vision_check_날짜_시각.md 로 새로 저장합니다.
  ('판단' 칸을 직접 채울 수 있게, 이전 표를 덮어쓰지 않음)
- data/test_answers.json 은 읽기만 합니다.
"""

import json
import re
import sys
from datetime import datetime
from pathlib import Path

from closet import rules
from closet.agent import ClosetAgent, Product
from closet.extract import (CAPTURE_DIR, MAX_CALLS_PER_RUN, MODEL, PROMPT_VERSION, CallLimitReached,
                            ProductExtractor, RateLimitStop, ApiCallFailed, cache_key, group_captures)
from closet.models import load_closet

DATA = Path(__file__).parent / "data"
RESULTS = Path(__file__).parent / "results"
CACHE_FILE = DATA / "vision_cache.json"  # .gitignore 에 등록됨

# 정답표와 비교할 칸 (price 는 정가·최저가 중 하나와 같으면 일치로 봄)
COMPARE_FIELDS = ("name", "price", "subtype", "color", "material", "details")
FIELD_NAMES = {"name": "상품명", "price": "가격", "subtype": "세부 종류",
               "color": "선택한 색", "material": "소재", "details": "디테일"}


def as_vlm(result: dict) -> dict:
    """VLM 결과를 검증 표에서 쓰는 모양으로 맞춥니다.

    v3부터 색이 두 칸입니다: selected_color(글자로 적힌 고른 색), photo_colors(사진 속 색 목록).
    표와 에이전트는 color = 선택한 색 으로 씁니다. v1·v2 결과(color 한 칸)도 그대로 읽힙니다.
    """
    vlm = dict(result)  # dict(...): 원본을 바꾸지 않게 복사
    if "selected_color" in vlm:
        vlm["color"] = vlm["selected_color"]
    vlm.setdefault("photo_colors", [])  # setdefault: 칸이 없을 때만 기본값을 넣음
    return vlm


def photo_color_match(answer_color, photo_colors: list[str]) -> bool:
    """내가 고른 색(정답표)이 사진 속 색 목록에 들어 있는지."""
    return any(rules.same_color_family(answer_color, c) for c in photo_colors)


def make_virtual_user(answer: dict):
    """가상 사용자: 에이전트가 '색'을 물으면 정답표의 색으로 대답합니다.

    - 색 말고 다른 질문(소재, 종류 등)에는 대답하지 않습니다 (None).
    - 정보 빠짐 그룹의 '의도된 빈칸'에는 대답하지 않습니다.
    - 질문 문장은 asked 목록에 모아 둡니다 (질문 수 세기용).
    """
    blanks = intended_blanks(answer)
    asked = []

    def ask(question: str, fields: list[str]):
        asked.append(question)
        if fields and fields[0] == "color" and "color" not in blanks and answer["color"]:
            return answer["color"]
        return None

    return ask, asked


# '정보 빠짐' 그룹은 시험용으로 정답표 칸을 일부러 지운 상품입니다.
# 이 그룹에서 정답표가 빈칸인 칸 = '의도된 빈칸' → 일치율에서 빼고 따로 보여 줍니다.
# (VLM도 빈칸이면 일치로 세지 않습니다. 실제 페이지에 적혀 있는데 놓쳤을 수도 있어서)
MISSING_GROUP = "정보 빠짐"


def intended_blanks(answer: dict) -> list[str]:
    """이 상품의 의도된 빈칸 칸 이름 목록. 정보 빠짐 그룹이 아니면 빈 목록."""
    if answer.get("group") != MISSING_GROUP:
        return []
    return [f for f in COMPARE_FIELDS if answer[f] is None]


def norm(value):
    """비교용으로 띄어쓰기·대소문자 차이만 없앱니다. 빈칸(None)은 그대로."""
    if value is None:
        return None
    return " ".join(str(value).split()).lower()


def won(value) -> str:
    return f"{value:,}" if isinstance(value, int) else "(빈칸)"


def show(value) -> str:
    """표에 넣을 글자. 빈칸은 (빈칸), 표를 깨는 | 는 바꿔 둠."""
    return "(빈칸)" if value is None else str(value).replace("|", "/")


def is_match(field: str, answer: dict, vlm: dict) -> bool:
    """맞추기 전: 띄어쓰기·대소문자만 무시하고 비교"""
    if field == "price":
        return answer["price"] in (vlm["list_price"], vlm["lowest_price"])
    return norm(answer[field]) == norm(vlm[field])


# 상품명 말머리: [당일배송], (3color), 맨 앞의 "*new in /" 같은 것
NAME_TAGS = [r"\[[^\]]*\]",            # [ ... ] 대괄호 묶음
             r"\*[^*|/]*\*",              # *단독* 처럼 별표 두 개로 감싼 것
             r"\(\s*\d+\s*(c|colou?rs?)\s*\)",  # (3color), (3c)
             r"^\s*\*[^/|]*[/|]"]      # 맨 앞 "*new in /" 또는 "*new in |"


def clean_name(name):
    """상품명에서 말머리를 떼고 띄어쓰기를 모두 없앱니다. 비교용."""
    if name is None:
        return None
    for pattern in NAME_TAGS:
        name = re.sub(pattern, "", name, flags=re.IGNORECASE)  # re.sub: 패턴을 찾아 바꾸기
    return "".join(name.split()).lower()


# 맞춘 후 비교 방법 (표에 설명으로도 씀). 여기 없는 칸은 맞추기 전과 같은 방법.
AFTER_METHOD = {
    "name": "말머리([당일배송] 등) 떼고 띄어쓰기 무시",
    "color": "영문↔한글 색 표 + 청 계열 (rules.same_color_family). VLM이 두 색 이상을 주면 불일치",
    "material": "영문↔한글 소재 표, 적힌 소재 순서 비교 (rules.material_list)",
    "details": "큰 디테일(비침·노출·장식, rules.big_details)을 같게 잡았는지. VLM 빈칸은 불일치",
}


def is_match_after(field: str, answer: dict, vlm: dict) -> bool:
    """맞춘 후: rules.py의 표기 맞추기 표를 써서 비교 (에이전트와 같은 표)"""
    a, v = answer[field], vlm.get(field)
    if field == "name":
        return clean_name(a) == clean_name(v)
    if field == "color":
        # 옵션 색을 여러 개 늘어놓은 답(예: "네이비, 크림")은 일치로 세지 않음
        if len(rules.color_set(v)) > 1 and len(rules.color_set(a)) <= 1:
            return False
        return rules.same_color_family(a, v)
    if field == "details":
        # 디테일은 표현이 제각각이라, 판정에 쓰이는 '큰 디테일'을 같게 잡았는지 봄
        if v is None:
            return a is None
        return set(rules.big_details(a)) == set(rules.big_details(v))
    if field == "material":
        return bool(rules.material_list(a)) and rules.material_list(a) == rules.material_list(v)
    return is_match(field, answer, vlm)


def vlm_value(field: str, vlm: dict) -> str:
    if field == "price":
        return f"정가 {won(vlm['list_price'])} / 최저가 {won(vlm['lowest_price'])}"
    if field == "color" and vlm.get("photo_colors"):
        return f"{show(vlm['color'])} (사진 속 색: {', '.join(vlm['photo_colors'])})"
    return show(vlm[field])


def load_json(path: Path, default):
    if not path.exists():
        return default
    with path.open(encoding="utf-8") as f:  # 읽기 전용으로 열기
        return json.load(f)


def extract_all(groups, cache: dict, cache_path: Path, client=None) -> dict:
    """캐시에 없는 상품만 Gemini에 보냅니다. 돌려주는 것: {상품 번호: 뽑은 정보}"""
    results, todo = {}, []
    for pid, captures in groups.items():
        key = cache_key(pid, captures)
        if key in cache:
            results[pid] = cache[key]["result"]
        else:
            todo.append((pid, captures, key))

    print(f"상품 {len(groups)}개 중 캐시에 있음 {len(results)}개, 새로 보낼 것 {len(todo)}개 "
          f"(이번 실행 최대 {MAX_CALLS_PER_RUN}번 호출)\n")
    if not todo:
        return results

    extractor = ProductExtractor(client=client)
    for i, (pid, captures, key) in enumerate(todo):  # enumerate: 순번과 함께 꺼내기
        names = ", ".join(c.name for c in captures)
        try:
            result = extractor.extract(captures)
        except CallLimitReached as e:
            print(f"  ■ {e} 남은 {len(todo) - i}개 상품은 다음 실행에 보냅니다.")
            break
        except RateLimitStop as e:
            print(f"  ■ {e}\n    남은 상품은 보내지 않았습니다. 잠시 뒤 다시 실행하세요.")
            break
        except ApiCallFailed as e:
            print(f"  ■ {pid}에서 멈춤. {e}\n    다시 시도하지 않았습니다. 남은 상품도 보내지 않았습니다.")
            break
        results[pid] = result
        cache[key] = {"product_id": pid, "files": [c.name for c in captures],
                      "model": MODEL, "prompt_version": PROMPT_VERSION, "result": result}
        # 하나 끝날 때마다 저장 (중간에 멈춰도 결과가 남게)
        cache_path.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"  ✓ {pid}: 캡처 {len(captures)}장 [{names}] → 호출 1번")
    print(f"\n이번 실행 Gemini 호출: {extractor.calls_used}번\n")
    return results


def build_report(groups, skipped, results: dict, answers: dict, closet, budget,
                 all_ids=None) -> str:
    """all_ids: 상품 번호를 골라 실행했을 때도, 캡처 폴더 전체의 상품 번호 (참고용)"""
    remaining = budget["remaining"]
    agent = ClosetAgent(closet, budget)  # ask_user 없음 → 빈칸이 있으면 '질문 필요'
    done = [pid for pid in sorted(groups) if pid in results and pid in answers]

    match_count = {f: 0 for f in COMPARE_FIELDS}        # 맞추기 전
    match_after = {f: 0 for f in COMPARE_FIELDS}        # 맞춘 후
    total_count = {f: 0 for f in COMPARE_FIELDS}
    diff_rows, fixed_rows, blank_rows, price_rows, verdict_rows = [], [], [], [], []
    photo_total = photo_match = guesses = 0    # 사진 속 색 일치, 추측 개수
    guess_ids = []
    correct_alone = correct_user = total_questions = 0   # 판정 정확도, 질문 수

    for pid in done:
        answer, vlm = answers[pid], as_vlm(results[pid])
        blanks = intended_blanks(answer)
        if "color" not in blanks:
            photo_total += 1
            photo_match += photo_color_match(answer["color"], vlm["photo_colors"])
            # 추측 = '선택한 색'을 적었는데 내가 고른 색과 다름 (사진 속 색은 세지 않음)
            if vlm["color"] is not None and not is_match_after("color", answer, vlm):
                guesses += 1
                guess_ids.append(pid)
        for f in COMPARE_FIELDS:
            if f in blanks:
                blank_rows.append(f"| {pid} | {FIELD_NAMES[f]} | {vlm_value(f, vlm)} | |")
                continue
            total_count[f] += 1
            before, after = is_match(f, answer, vlm), is_match_after(f, answer, vlm)
            match_count[f] += before   # True는 1, False는 0으로 더해짐
            match_after[f] += after
            ans = won(answer[f]) if f == "price" else show(answer[f])
            row = f"| {pid} | {FIELD_NAMES[f]} | {ans} | {vlm_value(f, vlm)} |"
            if not after:
                note = ""
                if f == "color" and vlm[f] is None:
                    note = " 예상된 차이: 선택한 색이 글자로 없음 → 고르기 질문"
                diff_rows.append(f"{row}{note} |")
            elif not before:
                fixed_rows.append(f"{row} |")  # 표기만 달라서 맞춘 것

        # 가격과 예산: 정가 기준과 최저가 기준의 예산 판정이 다르면 표시
        lp, low = vlm["list_price"], vlm["lowest_price"]
        over = lambda p: None if p is None else ("초과" if p > remaining else "예산 안")
        changed = "**바뀜**" if over(lp) and over(low) and over(lp) != over(low) else ""
        price_rows.append(f"| {pid} | {won(answer['price'])} | {won(lp)} | {won(low)} | "
                          f"{over(lp) or '-'} | {over(low) or '-'} | {changed} |")

        # 에이전트 판정 (VLM 정보 사용, 가격은 정가 기준 / 정가가 없으면 최저가)
        # Product를 새로 만드는 함수 (질문에 답을 받으면 칸이 채워지므로 판정마다 새로 만듦)
        make = lambda: Product(id=pid, name=vlm["name"] or pid, price=lp if lp is not None else low,
                               subtype=vlm["subtype"], color=vlm["color"], material=vlm["material"],
                               details=vlm["details"], photo_colors=list(vlm["photo_colors"]))
        word = lambda label: label.split("(")[0].strip()  # 괄호 앞 단어만. "비추천 (예산 초과)" → "비추천"
        theirs = word(answer["closet_verdict"])

        # ① 질문 없이 (대답해 줄 사람 없음)
        alone = agent.run(make())
        correct_alone += word(alone.label) == theirs

        # ② 가상 사용자와 끝까지 (색 질문에만 정답표 색으로 대답)
        virtual_user, asked = make_virtual_user(answer)
        result = ClosetAgent(closet, budget, ask_user=virtual_user).run(make())
        mine = word(result.label)
        correct_user += mine == theirs
        total_questions += len(asked)
        filled = [FIELD_NAMES[f] for f in blanks if vlm.get(f) is not None]
        if mine == theirs:
            compare = "같음"
        elif filled:
            # 정답표는 칸을 일부러 지워서 '질문 필요'인데, VLM이 그 칸을 채워서 다른 판정이 나온 경우
            compare = f"예상된 차이 (VLM이 의도된 빈칸 채움: {', '.join(filled)})"
        else:
            compare = "**다름**"
        verdict_rows.append(f"| {pid} | {answer['closet_verdict']} | {alone.label} | {result.label} | "
                            f"{len(asked)} | {show(' / '.join(asked)) if asked else ''} | {compare} |")

    lines = [
        "# VLM 추출 검증표", "",
        f"- 날짜: {datetime.now():%Y-%m-%d %H:%M}",
        f"- 모델: `{MODEL}`, 지시문 버전: {PROMPT_VERSION}",
        f"- 비교한 상품: {len(done)}개 ({', '.join(done)})",
        f"- 남은 예산: {remaining:,}원", "",
        "## 1. 칸별 일치율", "",
        "- 맞추기 전: 띄어쓰기·대소문자 차이만 같은 것으로 봅니다.",
        "- 맞춘 후: rules.py의 표기 맞추기 표(에이전트도 같은 표를 씀)로 비교합니다. 칸마다 방법은 오른쪽 칸에 적었습니다.",
        "- 가격은 정가나 최저가 중 하나가 정답표와 같으면 일치입니다. 의도된 빈칸은 일치율에서 뺐습니다.", "",
        "| 칸 | 비교한 수 | 맞추기 전 | 맞춘 후 | 맞추는 방법 |", "| --- | --- | --- | --- | --- |",
    ]
    for f in COMPARE_FIELDS:
        n = total_count[f]
        rate = lambda k: f"{k}/{n} ({k / n:.0%})" if n else "-"
        lines.append(f"| {FIELD_NAMES[f]} | {n} | {rate(match_count[f])} | {rate(match_after[f])} | "
                     f"{AFTER_METHOD.get(f, '맞추기 전과 같음')} |")
    pct = lambda k, n: f"{k}/{n} ({k / n:.0%})" if n else "-"
    lines += [f"| 사진 속 색 (참고) | {photo_total} | - | {pct(photo_match, photo_total)} | "
              "내가 고른 색(정답표)이 사진 속 색 목록에 들어 있는지 |",
              "", f"- **추측** (선택한 색을 적었는데 내가 고른 색과 다름): {guesses}개"
              + (f" ({', '.join(guess_ids)})" if guess_ids else ""),
              "  사진 속 색은 참고용이라 추측으로 세지 않습니다. 의도된 빈칸(T08 색)은 뺐습니다."]
    lines += ["", "## 2. 다른 점 (맞춘 후에도 다른 것)", "",
              "'판단' 칸은 비워 두었습니다. 직접 채워 주세요 (예: VLM이 맞음 / 정답표가 맞음 / 표현만 다름).", "",
              "| 상품 | 칸 | 정답표 값 | VLM 값 | 판단 |", "| --- | --- | --- | --- | --- |",
              *(diff_rows or ["| - | - | 다른 점 없음 | | |"]),
              "", "### 표기만 달라서 맞춘 것 (맞추는 규칙이 맞는지 확인용)", "",
              "| 상품 | 칸 | 정답표 값 | VLM 값 | 판단 |", "| --- | --- | --- | --- | --- |",
              *(fixed_rows or ["| - | - | 없음 | | |"]),
              "", "## 3. 의도된 빈칸 (일치율에서 뺌)", "",
              "정보 빠짐 그룹에서 정답표를 시험용으로 일부러 지운 칸입니다. VLM이 빈칸이어도 일치로 세지 않습니다.",
              "'캡처에 실제로 있음/없음' 칸은 비워 두었습니다. 캡처를 보고 직접 채워 주세요.", "",
              "| 상품 | 칸 | VLM 값 | 캡처에 실제로 있음/없음 |", "| --- | --- | --- | --- |",
              *(blank_rows or ["| - | - | 없음 | |"]),
              "", "## 4. 가격과 예산", "",
              "최저가로 사면 예산 판정이 바뀌는 상품은 **바뀜**으로 표시했습니다.", "",
              "| 상품 | 정답표 가격 | 정가 | 가장 낮은 가격 | 정가 기준 | 최저가 기준 | 판정 |",
              "| --- | --- | --- | --- | --- | --- | --- |", *price_rows,
              "", "## 5. 에이전트 판정 (VLM이 뽑은 정보, 가격은 정가 기준)", "",
              "- 질문 없이: 대답해 줄 사람이 없을 때. 빈칸이 있으면 '질문 필요'에서 멈춥니다.",
              "- 가상 사용자와: 에이전트가 **색**을 물으면 정답표의 색으로 대답하고 판정까지 계속 갑니다.",
              "  색 말고 다른 질문과, 정보 빠짐 그룹의 의도된 빈칸에는 대답하지 않습니다.",
              "- 판정은 괄호 앞 단어만 비교합니다. '비교'는 가상 사용자와 판정 기준입니다.",
              "- 수용 기준 2번(모르면 묻기)은 이 표가 아니라 grade.py(잠근 테스트 데이터)로 채점합니다.", "",
              f"**판정 정확도 (가상 사용자와)**: {pct(correct_user, len(done))}  ",
              f"판정 정확도 (질문 없이, 참고): {pct(correct_alone, len(done))}  ",
              f"**질문 수 (가상 사용자와)**: 모두 {total_questions}번, 상품당 평균 "
              f"{total_questions / len(done):.1f}번" if done else "", "",
              "| 상품 | 정답표 옷장 기준 판정 | 질문 없이 | 가상 사용자와 판정 | 질문 수 | 받은 질문 | 비교 |",
              "| --- | --- | --- | --- | --- | --- | --- |",
              *verdict_rows]

    not_done = [pid for pid in sorted(groups) if pid not in results]
    no_answer = [pid for pid in sorted(groups) if pid in results and pid not in answers]
    lines += ["", "## 6. 참고", ""]
    lines.append(f"- 아직 안 뽑은 상품: {', '.join(not_done) or '없음'}")
    lines.append(f"- 정답표에 없는 상품: {', '.join(no_answer) or '없음'}")
    all_ids = set(all_ids if all_ids is not None else groups)
    lines.append(f"- 캡처가 없는 정답표 상품: {', '.join(sorted(set(answers) - all_ids)) or '없음'}")
    lines.append(f"- 이번 실행에서 고르지 않은 상품: {', '.join(sorted(all_ids - set(groups))) or '없음'}")
    lines.append("- 건너뛴 파일: " + (", ".join(f"{n} ({why})" for n, why in skipped) or "없음"))
    return "\n".join(lines) + "\n"


def main(argv: list[str], capture_dir: Path = CAPTURE_DIR, cache_path: Path = CACHE_FILE,
         results_dir: Path = RESULTS, client=None) -> Path:
    """
    capture_dir, cache_path, results_dir, client: 시험할 때 바꿔 끼울 수 있게 열어 둔 자리
    """
    groups, skipped = group_captures(capture_dir)
    all_ids = set(groups)  # 고르기 전 전체 상품 번호
    if argv:  # 특정 상품만
        wanted = {a.upper() for a in argv}
        groups = {pid: caps for pid, caps in groups.items() if pid in wanted}
    print("상품별 캡처 묶음:")
    for pid, caps in sorted(groups.items()):
        print(f"  {pid}: {len(caps)}장  [{', '.join(f'{c.name}({c.mime})' for c in caps)}]")
    for name, why in skipped:
        print(f"  건너뜀: {name} ({why})")
    print()

    cache = load_json(cache_path, {})
    results = extract_all(groups, cache, cache_path, client)

    answers = {a["id"].strip(): a for a in load_json(DATA / "test_answers.json", [])}
    closet = load_closet(DATA / "test_closet.json")
    budget = load_json(DATA / "test_budget.json", {})
    report = build_report(groups, skipped, results, answers, closet, budget, all_ids)

    results_dir.mkdir(parents=True, exist_ok=True)
    out = results_dir / f"vision_check_{datetime.now():%Y%m%d_%H%M%S}.md"
    out.write_text(report, encoding="utf-8")
    print(f"검증 표 저장: {out}")
    return out


if __name__ == "__main__":
    main(sys.argv[1:])  # sys.argv[1:]: 실행할 때 뒤에 붙인 상품 번호들
