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


def evaluate(agent, answers: list[dict]) -> list[dict]:
    """에이전트로 상품을 하나씩 돌리고, 상품마다 채점 결과를 딕셔너리로 모읍니다.

    화면 출력과 따로 떼어 두어서, 다른 버전의 에이전트와 비교할 때도 씁니다.
    """
    records = []
    for ans in answers:
        result = agent.run(Product.from_dict(ans))
        expected = verdict_word(ans["closet_verdict"])
        rec = {"ans": ans, "result": result, "expected": expected,
               "verdict_ok": result.verdict == expected,
               "question": None, "evidence": None}

        if expected == "질문 필요":
            want = asked_fields(ans["question"])
            got = set(result.asked_fields)
            rec["question"] = {"asked": bool(got), "same_what": bool(got) and got == want}

        # 근거 옷 채점: 정답이 보류·비추천이고, 에이전트가 예산 초과로 멈추지 않았을 때만.
        # (예산을 먼저 보고 멈추는 건 설계대로라, 옷장을 안 본 상품은 채점하지 않음)
        stopped_at_budget = "예산 초과" in result.label
        if (expected in ("보류", "비추천") and ans["evidence_items"] is not None
                and not stopped_at_budget):
            want = set(ans["evidence_items"])
            got = result.evidence_items
            rec["evidence"] = {
                "passed": want <= set(got),     # <= : 왼쪽 집합이 오른쪽에 모두 들어 있나
                "extra": len(set(got) - want),  # - : 왼쪽에만 있는 것
            }

        # 최종 O/X: 판정이 맞고, 질문 필요 상품이면 물은 내용까지 맞아야 O
        rec["ok"] = rec["verdict_ok"] and (rec["question"] is None or rec["question"]["same_what"])
        records.append(rec)
    return records


def load_test_agent() -> tuple[ClosetAgent, list[dict]]:
    """테스트 옷장·예산으로 에이전트를 만들고, 정답표를 읽어 돌려줍니다."""
    closet = load_closet(DATA / "test_closet.json")
    budget = json.loads((DATA / "test_budget.json").read_text(encoding="utf-8"))
    answers = json.loads((DATA / "test_answers.json").read_text(encoding="utf-8"))
    return ClosetAgent(closet, budget), answers  # ask_user 없음 → 질문하면 '질문 필요'로 멈춤


def main() -> None:
    show_all = "--all" in sys.argv  # 명령어 뒤에 --all 을 붙였는지
    agent, answers = load_test_agent()
    records = evaluate(agent, answers)

    # ── 결과표 ──
    print("=" * 70)
    print(f"{'번호':<5}{'정답':<16}{'에이전트':<22}{'결과':<5}질문")
    print("-" * 70)
    for r in records:
        q = r["question"]
        note = f"질문 {'O' if q['asked'] else 'X'}, 내용 {'O' if q['same_what'] else 'X'}" if q else ""
        print(f"{r['ans']['id']:<6}{r['ans']['closet_verdict']:<16}{r['result'].label:<24}"
              f"{'O' if r['ok'] else 'X':<5}{note}")
    print("=" * 70)
    qs = [r["question"] for r in records if r["question"]]
    print(f"판정 맞음: {sum(r['verdict_ok'] for r in records)} / {len(records)}")
    print(f"질문 필요 상품 {len(qs)}개 중: 질문함 {sum(q['asked'] for q in qs)}개, "
          f"물은 내용 일치 {sum(q['same_what'] for q in qs)}개")

    # ── 근거 옷 표 ──
    ev = [r for r in records if r["evidence"]]
    print(f"\n### 근거 옷 (정답이 보류·비추천, 예산 초과로 멈춘 상품 제외, "
          f"에이전트 근거는 비슷한 순서 {SHOW_EVIDENCE}벌까지)")
    print(f"{'번호':<5}{'정답 근거':<14}{'에이전트 근거':<20}{'결과':<5}더 고른 옷")
    for r in ev:
        print(f"{r['ans']['id']:<6}{', '.join(r['ans']['evidence_items']) or '없음':<16}"
              f"{short(r['result'].evidence_items):<24}"
              f"{'O' if r['evidence']['passed'] else 'X':<6}{r['evidence']['extra']}벌")
    print(f"근거 옷 통과: {sum(r['evidence']['passed'] for r in ev)} / {len(ev)}, "
          f"정답보다 더 고른 옷 합계: {sum(r['evidence']['extra'] for r in ev)}벌 (보고용, 실패 아님)")

    # ── 결정 기록 ──
    shown = [r for r in records if show_all or not r["ok"]]
    if shown:
        print(f"\n### {'결정 기록' if show_all else '틀린 상품의 결정 기록'}")
    for r in shown:
        ans, result = r["ans"], r["result"]
        print(f"\n[{ans['id']}]{'' if r['ok'] else ' ✗'} {ans['name']}  — 정답: {ans['closet_verdict']}"
              f" (근거 옷 {ans['evidence_items']}, 질문 {ans['question']!r})")
        print(f"  에이전트: {result.label}, 근거 옷 [{short(result.evidence_items)}], 질문 {result.question!r}")
        for i, step in enumerate(result.log, start=1):  # enumerate: 순번과 값을 같이 꺼냄
            print(f"  {i}. " + str(step).replace("\n", "\n  "))


if __name__ == "__main__":  # 이 파일을 직접 실행할 때만 main()을 부름
    main()
