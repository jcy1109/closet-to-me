"""실사용 10개를 지금 규칙으로 다시 돌려서 v1과 나란히 비교합니다. (Gemini 호출 0번)

실행:  python rerun_realuse.py
       python rerun_realuse.py --detail   (화면에 결정 기록 전체도 보기. 파일에는 안 씀)

- 읽기만 하는 파일: data/decisions_log_realuse_v1.json (v1 보존본, 커밋 안 함)
  태그(가격·종류·색·소재·디테일)는 v1 때 화면이 저장해 둔 값을 그대로 씁니다.
  그래서 Gemini를 다시 부르지 않습니다. (closet/extract.py를 import 하지도 않음)
- 옷장은 전부 "내 옷장"(data/my_closet.json), 예산은 data/my_budget.json
- 질문에는 v1 때 내가 한 대답을 그대로 다시 줍니다. v1에서 안 물었던 새 질문에는 대답하지 않습니다.
- 결과 파일: results/realuse_compare_v1_v2.md
  상품 이름, 내 옷의 색·소재는 개인정보라 적지 않습니다. (번호와 차이의 '종류'만)
"""

import json
import re
import sys
from pathlib import Path

from closet.agent import ClosetAgent, Product
from closet.models import load_closet

ROOT = Path(__file__).parent
V1_LOG = ROOT / "data" / "decisions_log_realuse_v1.json"
OUT = ROOT / "results" / "realuse_compare_v1_v2.md"

# 실사용은 이 시각부터 시작했습니다. (그 전 기록은 화면 시험용)
START = "2026-12-20T00:36"

# v1에 대한 내 판단 (results/realuse_v1.md와 같음)
MY_V1_JUDGMENT = {"R01": "맞음", "R02": "맞음", "R03": "맞음", "R04": "틀림", "R05": "틀림",
                  "R06": "맞음", "R07": "틀림", "R08": "판정 못 함", "R09": "틀림", "R10": "맞음"}

# Gemini가 태그를 잘못 읽은 것. 규칙으로 고치지 않고 표시만 합니다.
GEMINI_NOTES = {
    "R04": "Gemini 누락: 상품명의 컷아웃·레이어드를 디테일에 안 적음 (디테일은 핏만)",
    "R05": "Gemini 오독: 니트를 세부 종류 '긴팔 티셔츠'로 읽음 → 티셔츠와 비교됨",
    "R09": "Gemini 누락: 내 메모의 '슬림핏'이 디테일에 없음 → 규칙 F-2(정반대 핏)를 쓸 수 없음",
    "R10": ("내 판단: 31번과 다른 옷 (v2 판정은 틀림). Gemini가 사선 단추 여밈을 디테일에 안 적었고, "
            "여밈 디자인은 큰 디테일 목록에도 없음 → `results/known_limitations.md` 참고"),
}

# 질문 문장 속 단어 → 칸 이름 (v1 대답을 칸별로 찾아 다시 줄 때 씀)
QUESTION_WORDS = {"색": "color", "소재": "material", "종류": "subtype", "가격": "price"}


def real_records() -> list[dict]:
    """v1 기록에서 실사용 10개만, R01~R10 순서로. 같은 상품을 연달아 두 번 돌린 건 한 번만."""
    records = [r for r in json.loads(V1_LOG.read_text(encoding="utf-8")) if r["time"] >= START]
    unique = []
    for r in records:
        if unique and unique[-1]["tags"] == r["tags"]:
            continue  # 바로 앞과 태그가 똑같으면 같은 상품을 다시 돌린 것 (R09)
        unique.append(r)
    return unique


def v1_answers(record: dict) -> dict:
    """v1에서 받은 대답을 칸 이름별로. 예: {"color": "블랙"}"""
    answers = {}
    for qa in record.get("questions", []):
        for word, field in QUESTION_WORDS.items():
            if word in qa["question"]:
                text = qa["answer"]
                # 화면은 "네, 블랙"처럼 보여 줌 → 칸에 들어간 값은 쉼표 뒤의 색
                answers[field] = text.split(",", 1)[1].strip() if text.startswith("네,") else text
                break
    return answers


def to_product(rid: str, record: dict) -> Product:
    t = record["tags"]
    return Product(id=rid, name=t.get("name") or "", price=record.get("price_used"),
                   subtype=t.get("subtype"), color=t.get("selected_color"),
                   material=t.get("material"), details=t.get("details"),
                   photo_colors=list(t.get("photo_colors") or []))


def short_compare(log) -> str:
    """세부 비교 결과를 '번호 + 차이 종류'로만 줄입니다. (내 옷의 색·소재 값은 빼기)

    예: "37번: 큰 차이 2개 [무늬(없음 vs 스트라이프), 소재(폴리 vs 면)] → 다른 옷 → 뺌"
        → "37번 큰 차이 2개(무늬·소재) → 다른 옷"
    """
    for step in log:
        if "큰 차이" not in step.observation:
            continue
        parts = []
        for line in step.observation.split(" / "):
            m = re.match(r"(\d+)번: 큰 차이 (\d+)개(?: \[(.*?)\])? → (거의 같음|비슷하지만 다름|다른 옷)", line)
            if not m:
                continue
            kinds = []
            for d in (m.group(3) or "").split(", "):
                kind = d.split("(")[0].strip()
                kind = {"상품에만 있는 큰 디테일": "상품 쪽 큰 디테일",
                        "내 옷에만 있는 큰 디테일": "내 옷 쪽 큰 디테일"}.get(kind, kind)
                if kind == "기장" or kind == "핏" or kind == "상품 쪽 큰 디테일":
                    kind += d[d.index("("):] if "(" in d else ""  # 상품 쪽·기장·핏은 내용까지
                if kind:
                    kinds.append(kind)
            parts.append(f"{m.group(1)}번 큰 차이 {m.group(2)}개"
                         + (f"({'·'.join(kinds)})" if kinds else "") + f" → {m.group(4)}")
        return " / ".join(parts)
    for step in log:  # 비교를 안 했으면 찾기 결과만
        if "비슷한 옷 없음" in step.observation or "종류 표에 없음" in step.observation:
            return step.observation  # 종류 이름만 있고 상품명은 없음
    return ""


def main() -> None:
    detail = "--detail" in sys.argv
    closet = load_closet(ROOT / "data" / "my_closet.json")
    budget = json.loads((ROOT / "data" / "my_budget.json").read_text(encoding="utf-8"))
    budget["remaining"] = budget["monthly_budget"] - budget["spent"]

    rows = []
    for n, record in enumerate(real_records(), start=1):
        rid = f"R{n:02d}"  # :02d → 두 자리 숫자 (1 → 01)
        answers = v1_answers(record)
        new_questions = []

        def ask(question, fields, answers=answers, new_questions=new_questions):
            # 기본값 인자(answers=answers): 반복마다 그 상품의 대답을 붙잡아 두는 방법
            if fields[0] in answers:
                return answers[fields[0]]
            new_questions.append(question)
            return None  # v1에서 안 물었던 질문 → 대답하지 않음

        result = ClosetAgent(closet, budget, ask_user=ask).run(to_product(rid, record))
        changed = result.label.split(" (")[0] != record["verdict"]
        rows.append({
            "rid": rid, "v1_closet": record["closet"], "v1": record["label"], "me": MY_V1_JUDGMENT[rid],
            "v2": result.label, "changed": changed, "compare": short_compare(result.log),
            "new_q": new_questions, "note": GEMINI_NOTES.get(rid, ""),
        })
        if detail:
            print(f"===== {rid}  v1: {record['label']} ({record['closet']}) → v2: {result.label}")
            for step in result.log:
                print(" ", step)

    lines = [
        "# 실사용 10개 — v1 vs v2 (규칙 고친 뒤)",
        "",
        "- v1: 처음 돌린 판정 (`results/realuse_v1.md`). R07~R10은 테스트 옷장으로 돌렸음",
        f"- v2: 지금 규칙으로 **전부 내 옷장**, 예산 남은 {budget['remaining']:,}원. "
        "태그는 v1 기록에 저장된 값 그대로 (**Gemini 호출 0번**)",
        "- 질문에는 v1 때 한 대답을 그대로 줌. v1에서 안 물었던 새 질문에는 대답하지 않음",
        "- 바뀐 규칙: 반바지 묶음 · 대답한 종류가 표에 없으면 계속 판정 · 하의 기장 차이 · "
        "규칙 F-1(깊은 넥라인=노출) · F-2(상의 정반대 핏) · 내 옷장 02번에 '롱 기장'",
        "- 상품 이름과 내 옷의 색·소재는 적지 않음 (번호와 차이의 종류만)",
        "",
        "| 번호 | v1 판정 | v1에 대한 내 판단 | v2 판정 (내 옷장) | 바뀜 | 비교 내용 (v2) |",
        "|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(f"| {r['rid']} | {r['v1']} | {r['me']} | {r['v2']} | "
                     f"{'**바뀜**' if r['changed'] else ''} | {r['compare'] or '—'} |")
    notes = [r for r in rows if r["note"] or r["new_q"]]
    if notes:
        lines += ["", "## 참고", ""]
        for r in notes:
            if r["note"]:
                lines.append(f"- {r['rid']}: {r['note']}")
            for q in r["new_q"]:
                lines.append(f"- {r['rid']}: v1에서 안 물었던 새 질문 \"{q}\" → 대답 안 함")
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"\n저장: {OUT}")


if __name__ == "__main__":
    main()
