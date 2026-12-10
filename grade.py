"""자동 채점: 테스트 상품 25개를 에이전트에게 돌리고 정답과 비교합니다.

실행:  python grade.py
       python grade.py --all   (맞은 상품의 결정 기록도 모두 보기)

채점 규칙
- 판정: 정답 '옷장 기준 판정'의 괄호 앞 단어만 비교합니다.
        예) "비추천 (예산 초과)" 와 "비추천" 은 같은 것으로 봅니다.
- 질문: 정답이 '질문 필요'인 상품은
        ① 에이전트가 질문을 했는지, ② 무엇(색/소재 등)을 물었는지도 비교합니다.
- 근거 옷: 정답이 '보류'나 '비추천'인 상품은, 정답의 근거 옷이
        에이전트가 고른 근거 옷에 '모두' 들어 있으면 통과입니다.
        정답보다 더 고른 옷의 개수는 따로 보고만 합니다. (실패로 세지 않음)
        화면에는 에이전트 근거 옷을 가장 비슷한 순서로 3벌까지만 보여 줍니다.

주의: 이 파일은 정답을 '읽어서 비교'만 합니다. 에이전트에게 정답을 주지 않습니다.
"""

import json
import sys
from pathlib import Path

from closet.agent import ClosetAgent, Product
from closet.models import load_closet

DATA = Path(__file__).parent / "data"

# 질문 문장에서 '무엇을 물었는지' 알아내는 표: 단어 → 칸 이름
QUESTION_WORDS = {"색": "color", "소재": "material", "디테일": "details",
                  "가격": "price", "종류": "subtype"}


def verdict_word(label: str) -> str:
    """괄호 앞의 판정 단어만 꺼냅니다. "비추천 (예산 초과)" → "비추천" """
    return label.split("(")[0].strip()


def asked_fields(question) -> set[str]:
    """질문 문장에 나온 칸 이름들. 질문이 없으면 빈 집합."""
    if not question:
        return set()
    return {f for word, f in QUESTION_WORDS.items() if word in question}


SHOW_EVIDENCE = 3  # 화면에 보여 줄 근거 옷 최대 개수


def short(items: list[str]) -> str:
    """근거 옷 목록을 앞에서부터 3벌까지만 글자로. 더 있으면 '외 N벌'."""
    shown = ", ".join(items[:SHOW_EVIDENCE]) or "없음"
    more = len(items) - SHOW_EVIDENCE
    return shown + (f" 외 {more}벌" if more > 0 else "")


def main() -> None:
    show_all = "--all" in sys.argv  # 명령어 뒤에 --all 을 붙였는지

    closet = load_closet(DATA / "test_closet.json")
    budget = json.loads((DATA / "test_budget.json").read_text(encoding="utf-8"))
    answers = json.loads((DATA / "test_answers.json").read_text(encoding="utf-8"))
    agent = ClosetAgent(closet, budget)  # ask_user 없음 → 질문하면 '질문 필요'로 멈춤

    rows, wrong = [], []
    verdict_ok = 0
    q_total = q_asked_ok = q_what_ok = 0
    ev_rows = []  # (번호, 정답 근거, 에이전트 근거, 통과?, 더 고른 개수)

    for ans in answers:
        result = agent.run(Product.from_dict(ans))
        expected = verdict_word(ans["closet_verdict"])
        ok = result.verdict == expected
        verdict_ok += ok  # True는 1, False는 0으로 더해집니다

        note = ""
        if expected == "질문 필요":
            q_total += 1
            want = asked_fields(ans["question"])
            got = set(result.asked_fields)
            asked = bool(got)
            q_asked_ok += asked
            same_what = asked and got == want
            q_what_ok += same_what
            note = f"질문 {'O' if asked else 'X'}, 내용 {'O' if same_what else 'X'}"
            ok = ok and same_what

        # 근거 옷 채점 (정답이 보류·비추천일 때만)
        if expected in ("보류", "비추천") and ans["evidence_items"] is not None:
            want = set(ans["evidence_items"])
            got = result.evidence_items
            passed = want <= set(got)   # <= : 왼쪽 집합이 오른쪽에 모두 들어 있나
            extra = len(set(got) - want)  # - : 왼쪽에만 있는 것
            ev_rows.append((ans["id"], ans["evidence_items"], got, passed, extra))

        rows.append((ans["id"], ans["closet_verdict"], result.label, ok, note))
        if not ok or show_all:
            wrong.append((ans, result, ok))

    # ── 결과표 ──
    print("=" * 70)
    print(f"{'번호':<5}{'정답':<16}{'에이전트':<22}{'결과':<5}질문")
    print("-" * 70)
    for id_, exp, got, ok, note in rows:
        print(f"{id_:<6}{exp:<16}{got:<24}{'O' if ok else 'X':<5}{note}")
    print("=" * 70)
    print(f"판정 맞음: {verdict_ok} / {len(answers)}")
    print(f"질문 필요 상품 {q_total}개 중: 질문함 {q_asked_ok}개, 물은 내용 일치 {q_what_ok}개")

    # ── 근거 옷 표 ──
    print(f"\n### 근거 옷 (정답이 보류·비추천인 상품, 에이전트 근거는 비슷한 순서 {SHOW_EVIDENCE}벌까지)")
    print(f"{'번호':<5}{'정답 근거':<14}{'에이전트 근거':<20}{'결과':<5}더 고른 옷")
    for id_, want, got, passed, extra in ev_rows:
        print(f"{id_:<6}{', '.join(want) or '없음':<16}{short(got):<24}"
              f"{'O' if passed else 'X':<6}{extra}벌")
    ev_pass = sum(1 for r in ev_rows if r[3])  # sum(1 for ...): 조건 맞는 개수 세기
    print(f"근거 옷 통과: {ev_pass} / {len(ev_rows)}, 정답보다 더 고른 옷 합계: "
          f"{sum(r[4] for r in ev_rows)}벌 (보고용, 실패 아님)")

    # ── 틀린 상품의 결정 기록 ──
    if wrong:
        title = "결정 기록" if show_all else "틀린 상품의 결정 기록"
        print(f"\n### {title}")
    for ans, result, ok in wrong:
        mark = "" if ok else " ✗"
        print(f"\n[{ans['id']}]{mark} {ans['name']}  — 정답: {ans['closet_verdict']}"
              f" (근거 옷 {ans['evidence_items']}, 질문 {ans['question']!r})")
        print(f"  에이전트: {result.label}, 근거 옷 [{short(result.evidence_items)}], 질문 {result.question!r}")
        for i, step in enumerate(result.log, start=1):  # enumerate: 순번과 값을 같이 꺼냄
            print(f"  {i}. " + str(step).replace("\n", "\n  "))


if __name__ == "__main__":  # 이 파일을 직접 실행할 때만 main()을 부름
    main()
