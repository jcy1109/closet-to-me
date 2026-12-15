"""VLM 지시문 v1(처음)과 v3(선택한 색/사진 속 색) 결과를 같은 채점 규칙으로 비교합니다.

실행:
    python compare_vision.py

- Gemini를 부르지 않습니다. data/vision_cache.json 에 저장된 결과만 씁니다.
  v1 결과 = 버전 없는 옛 키 ("T06:해시"),  v3 결과 = "T06:v3:해시"
  (해시는 지금 캡처의 내용으로 계산하므로, 캡처를 바꾼 상품은 비교에서 빠집니다)
- 상품 캡처는 원본 폴더에서 읽기 전용으로, 해시를 계산할 때만 메모리로 읽습니다.
- data/test_answers.json 은 읽기만 합니다.
- 결과: results/vision_compare_v1_v3.md (덮어씀)
"""

import json
from pathlib import Path

import extract_products as ep
from closet.agent import ClosetAgent, Product
from closet.extract import cache_key, group_captures
from closet.models import load_closet

ROOT = Path(__file__).parent
DATA = ROOT / "data"
OUT = ROOT / "results" / "vision_compare_v1_v3.md"


def word(label: str) -> str:
    """판정의 괄호 앞 단어만. 예: "비추천 (예산 초과)" → "비추천" """
    return label.split("(")[0].strip()


def load_versions(groups: dict, cache: dict):
    """캐시에서 상품별 v1 결과와 v3 결과를 꺼냅니다. 둘 다 있는 상품만 비교합니다."""
    v1, v3 = {}, {}
    for pid, captures in groups.items():
        key = cache_key(pid, captures)  # 예: "T06:v3:a459…"
        _, _, digest = key.split(":")   # split: ":"를 기준으로 나눔 → [상품 번호, 버전, 해시]
        old_key = f"{pid}:{digest}"     # v1 때의 키에는 버전이 없음
        if old_key in cache:
            v1[pid] = cache[old_key]["result"]
        if key in cache and cache[key].get("prompt_version") == "v3":
            v3[pid] = cache[key]["result"]
    return v1, v3


def evaluate(results: dict, ids: list[str], answers: dict, closet, budget) -> dict:
    """한 버전의 결과를 채점: 판정(질문 없이 / 가상 사용자와), 질문 수, 추측, 칸별 일치."""
    out = {"alone": 0, "user": 0, "questions": 0, "guess": [], "photo": [0, 0], "rows": {},
           "fields": {f: [0, 0] for f in ep.COMPARE_FIELDS}}
    for pid in ids:
        answer, vlm = answers[pid], ep.as_vlm(results[pid])
        blanks = ep.intended_blanks(answer)
        lp, low = vlm["list_price"], vlm["lowest_price"]

        def make():
            # 에이전트가 상품 정보를 바꿀 수 있으므로(질문에 답을 받으면 칸을 채움) 매번 새로 만듭니다.
            return Product(id=pid, name=vlm["name"] or pid, price=lp if lp is not None else low,
                           subtype=vlm["subtype"], color=vlm["color"], material=vlm["material"],
                           details=vlm["details"], photo_colors=list(vlm["photo_colors"]))

        alone = ClosetAgent(closet, budget).run(make())
        virtual_user, asked = ep.make_virtual_user(answer)
        with_user = ClosetAgent(closet, budget, ask_user=virtual_user).run(make())
        theirs = word(answer["closet_verdict"])
        ok = word(with_user.label) == theirs
        out["alone"] += word(alone.label) == theirs
        out["user"] += ok
        out["questions"] += len(asked)
        if "color" not in blanks:
            # 추측 = VLM이 선택한 색을 적었는데 내가 고른 색과 다름
            if vlm["color"] is not None and not ep.is_match_after("color", answer, vlm):
                out["guess"].append(pid)
            out["photo"][0] += ep.photo_color_match(answer["color"], vlm["photo_colors"])
            out["photo"][1] += 1
        for f in ep.COMPARE_FIELDS:
            if f not in blanks:
                out["fields"][f][0] += ep.is_match_after(f, answer, vlm)
                out["fields"][f][1] += 1
        # 예상된 차이: 정답표는 칸을 일부러 지워서 '질문 필요'인데, VLM이 그 칸을 채워 판정이 달라진 경우
        filled = [ep.FIELD_NAMES[f] for f in blanks if vlm.get(f) is not None]
        out["rows"][pid] = {"alone": alone.label, "user": with_user.label, "asked": asked,
                            "color": vlm["color"], "photo": vlm["photo_colors"], "ok": ok,
                            "expected": filled if not ok else []}
    return out


def mark(row: dict) -> str:
    """판정 뒤에 붙는 표시: 같으면 없음, 다르면 ✗, 의도된 빈칸 때문이면 '예상된 차이'"""
    if row["ok"]:
        return ""
    if row["expected"]:
        return f" ✗ 예상된 차이 (VLM이 의도된 빈칸 채움: {', '.join(row['expected'])})"
    return " ✗"


def build_report(ids, answers, r1, r3) -> str:
    n = len(ids)
    pct = lambda k, m: f"{k}/{m} ({k / m:.0%})" if m else "-"  # lambda: 이름 없는 짧은 함수
    lines = [
        "# VLM 지시문 v1 → v3 전후 비교", "",
        f"- 비교한 상품: {n}개. v1과 v3 모두 **지금의 채점 규칙·에이전트 규칙**으로 다시 채점했습니다.",
        "- v1: 색 한 칸(옵션 색이 정해지지 않으면 빈칸). v3: 선택한 색(글자로 적힌 것만) + 사진 속 색(참고용).",
        "- 가상 사용자: 에이전트가 색을 물으면 정답표의 색으로 대답. 다른 질문과 의도된 빈칸에는 대답 안 함.",
        "- API 호출 없이 캐시만 사용했습니다. (`python compare_vision.py`) "
        "v2는 색이 전부 빈칸이라 v3로 대체해서 이 비교에서 뺐습니다.", "",
        "## 1. 요약", "",
        "| 지표 | v1 | v3 |", "| --- | --- | --- |",
        f"| 판정 정확도 (가상 사용자와) | {pct(r1['user'], n)} | {pct(r3['user'], n)} |",
        f"| 판정 정확도 (질문 없이) | {pct(r1['alone'], n)} | {pct(r3['alone'], n)} |",
        f"| 질문 수 (가상 사용자와, 모두) | {r1['questions']}번 | {r3['questions']}번 |",
        f"| 추측 수 (선택한 색이 고른 색과 다름) | {len(r1['guess'])}개 ({', '.join(r1['guess']) or '-'}) "
        f"| {len(r3['guess'])}개 ({', '.join(r3['guess']) or '-'}) |",
        f"| 사진 속 색에 고른 색이 있음 (v3만) | - | {pct(*r3['photo'])} |", "",
        "v1의 추측은 사용자가 캡처를 보고 판단한 것과 같습니다: T13·T20·T25 추측(모델 사진 색), T11 오독. "
        "T15는 두 색을 줘서 불일치.",
        "T13은 '해결 못 한 실패'입니다 (정답표 데이터로도 비추천이 나옴, 규칙·정답표 모두 그대로 둠).", "",
        "## 2. 칸별 일치율 (의도된 빈칸 제외, 맞춘 후 기준)", "",
        "| 칸 | v1 | v3 |", "| --- | --- | --- |",
    ]
    for f in ep.COMPARE_FIELDS:
        lines.append(f"| {ep.FIELD_NAMES[f]} | {pct(*r1['fields'][f])} | {pct(*r3['fields'][f])} |")
    lines += [
        "", "## 3. 상품별", "",
        "| 상품 | 정답표 | v1 색 | v1 가상 사용자와 | v3 선택한 색 / 사진 속 색 | v3 질문 없이 "
        "| v3 가상 사용자와 | v3 질문 | v1→v3 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for pid in ids:
        x1, x3 = r1["rows"][pid], r3["rows"][pid]
        move = "" if x1["ok"] == x3["ok"] else ("좋아짐" if x3["ok"] else "**나빠짐**")
        asked = ep.show(" / ".join(x3["asked"])) if x3["asked"] else ""
        lines.append(
            f"| {pid} | {answers[pid]['closet_verdict']} | {ep.show(x1['color'])} | {x1['user']}{mark(x1)} | "
            f"{ep.show(x3['color'])} / {', '.join(x3['photo']) or '-'} | {x3['alone']} | "
            f"{x3['user']}{mark(x3)} | {asked} | {move} |")
    lines += [
        "",
        "✗ = 정답표와 다름 (괄호 앞 단어 비교).",
        "예상된 차이 = 정보 빠짐 상품에서 정답표는 칸을 일부러 지워 '질문 필요'인데, "
        "VLM이 그 칸(의도된 빈칸)을 채워서 판정이 달라진 경우입니다. 에이전트 규칙의 잘못이 아닙니다.",
        "사진 속 색 칸은 VLM이 준 글자 그대로이고, 질문은 영어 색을 한글로 바꿔서 합니다.",
    ]
    return "\n".join(lines) + "\n"


def main():
    cache = json.loads((DATA / "vision_cache.json").read_text(encoding="utf-8"))
    groups, _ = group_captures()
    v1, v3 = load_versions(groups, cache)
    answers = {a["id"].strip(): a
               for a in json.loads((DATA / "test_answers.json").read_text(encoding="utf-8"))}
    closet = load_closet(DATA / "test_closet.json")
    budget = json.loads((DATA / "test_budget.json").read_text(encoding="utf-8"))
    ids = sorted(set(v1) & set(v3) & set(answers))  # &: 세 곳 모두에 있는 상품만
    left_out = sorted(set(answers) - set(ids))
    if left_out:
        print("비교에서 빠진 상품 (v1 또는 v3 결과 없음):", ", ".join(left_out))

    r1 = evaluate(v1, ids, answers, closet, budget)
    r3 = evaluate(v3, ids, answers, closet, budget)
    OUT.write_text(build_report(ids, answers, r1, r3), encoding="utf-8")
    print(f"비교한 상품 {len(ids)}개 → {OUT}")


if __name__ == "__main__":
    main()
