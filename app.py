"""클로젯투미 화면 (Streamlit).

실행:
    streamlit run app.py

흐름: ① 상품 정보 가져오기(캡처 → 태그 뽑기, 또는 직접 입력) → ② 태그 확인·고치기
      → ③ 질문에 대답하며 판정 → 판정과 근거 옷 → 판정 기록 저장

지키는 것
- 판정은 지금의 규칙 기반 에이전트(closet/agent.py)가 합니다. 이 화면은 규칙을 바꾸지 않습니다.
- Gemini는 "태그 뽑기" 버튼을 눌렀을 때만 부릅니다. (자동 호출 없음, 실패해도 재시도 없음)
- 올린 캡처는 메모리에서만 쓰고 디스크에 저장하지 않습니다.
- 판정 기록은 data/decisions_log.json 에 저장합니다. (.gitignore 에 등록, 커밋 금지)

Streamlit 기초
- 버튼을 누르거나 칸을 바꿀 때마다 이 파일 전체가 위에서부터 다시 실행됩니다.
- 그래서 기억해야 할 값은 st.session_state(화면이 기억하는 칸, dict처럼 씀)에 넣어 둡니다.
"""

import json
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

from closet import rules
from closet.agent import ClosetAgent, Product
from closet.extract import (MAX_CALLS_PER_RUN, MODEL, PROMPT_VERSION, ApiCallFailed, CallLimitReached,
                            ProductExtractor, RateLimitStop, capture_from_bytes, upload_cache_key)
from closet.models import load_closet

DATA = Path(__file__).parent / "data"
CACHE_FILE = DATA / "vision_cache.json"     # 태그 뽑기 결과 캐시 (커밋 금지)
LOG_FILE = DATA / "decisions_log.json"      # 실제 판정 기록 (커밋 금지)
TEST_BUDGET = DATA / "test_budget.json"
MY_BUDGET = DATA / "my_budget.json"         # 내 옷장 예산 (커밋 금지)
CLOSETS = {"테스트 옷장 (고정)": DATA / "test_closet.json", "내 옷장": DATA / "my_closet.json"}
TEST_CLOSET = "테스트 옷장 (고정)"

# 태그 표의 줄: (칸 이름, 화면에 보이는 이름)
TAG_ROWS = [
    ("name", "상품명"),
    ("list_price", "정가"),
    ("lowest_price", "최저가 (할인·쿠폰)"),
    ("subtype", "세부 종류"),
    ("selected_color", "선택한 색"),
    ("photo_colors", "사진 속 색 (쉼표로 구분)"),
    ("material", "소재"),
    ("details", "디테일"),
]
PRICE_FIELDS = ("list_price", "lowest_price")
METHOD_CAPTURE = "캡처에서 뽑기 (Gemini)"
METHOD_MANUAL = "직접 입력"


# ─────────────────────────────────────────────
# 1. 화면과 상관없는 작은 도우미 함수들
# ─────────────────────────────────────────────
def empty_tags() -> dict:
    """빈 태그. 사진 속 색만 목록이고 나머지는 빈칸(None)."""
    tags = {field: None for field, _ in TAG_ROWS}
    tags["photo_colors"] = []
    return tags


def load_json(path: Path, default):
    """JSON 파일 읽기. 파일이 없으면 default."""
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, data) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def won(value) -> str:
    return f"{value:,}원" if value is not None else "모름"


def tags_to_table(tags: dict) -> pd.DataFrame:
    """태그(dict) → 화면 표(칸, 값). 값은 모두 글자로 보여 줍니다. 빈칸은 빈 글자."""
    rows = []
    for field, label in TAG_ROWS:
        value = tags.get(field)
        if field == "photo_colors":
            text = ", ".join(value or [])
        else:
            text = "" if value is None else str(value)
        rows.append({"칸": label, "값": text})
    return pd.DataFrame(rows)  # DataFrame: pandas의 표. 줄과 칸이 있는 엑셀 시트 같은 것


def table_to_tags(table: pd.DataFrame) -> tuple[dict, list[str]]:
    """화면 표 → 태그(dict). 가격은 숫자로 바꿉니다. (태그, 문제 목록)을 돌려줍니다."""
    tags, problems = empty_tags(), []
    for (field, label), text in zip(TAG_ROWS, table["값"]):  # zip: 두 목록을 짝지어 함께 돌기
        text = "" if text is None or pd.isna(text) else str(text).strip()
        if field == "photo_colors":
            tags[field] = [c.strip() for c in text.split(",") if c.strip()]
        elif field in PRICE_FIELDS:
            digits = "".join(ch for ch in text if ch.isdigit())  # "53,770원" → "53770"
            if text and not digits:
                problems.append(f"{label}에 숫자가 없어요: '{text}'")
            tags[field] = int(digits) if digits else None
        else:
            tags[field] = text or None  # 빈 글자는 빈칸(None)으로
    return tags, problems


def coupon_needed(list_price, lowest_price, remaining: int) -> bool:
    """정가는 남은 예산을 넘는데 최저가(쿠폰가)는 예산 안이면 True → '쿠폰가로 살 건가요?'"""
    if list_price is None or lowest_price is None:
        return False
    return list_price > remaining >= lowest_price


def price_to_use(tags: dict, coupon_answer) -> int | None:
    """에이전트에 넘길 가격. 쿠폰가로 산다고 하면 최저가, 아니면 정가(정가를 모르면 최저가)."""
    if coupon_answer is True:
        return tags["lowest_price"]
    if tags["list_price"] is not None:
        return tags["list_price"]
    return tags["lowest_price"]


def make_product(tags: dict, price) -> Product:
    """태그 → 에이전트가 쓰는 상품. 에이전트는 '선택한 색'만 판정에 씁니다."""
    return Product(id="화면", name=tags["name"] or "(상품명 없음)", price=price,
                   subtype=tags["subtype"], color=tags["selected_color"],
                   material=tags["material"], details=tags["details"],
                   photo_colors=list(tags["photo_colors"]))


def question_key(question: str, fields: list[str]) -> str:
    """질문 하나를 알아보는 이름표. 같은 질문에는 같은 답을 다시 씁니다."""
    return f"{'/'.join(fields)}|{question}"


def run_agent(closet, budget: dict, product: Product, answers: dict):
    """에이전트를 처음부터 돌립니다. (결과, 아직 답이 없는 질문 또는 None)

    Streamlit은 '답을 기다리며 멈추기'가 안 되므로, 지금까지 받은 답(answers)을 들고
    매번 처음부터 다시 돌립니다. 규칙 기반이라 같은 입력이면 같은 길로 갑니다.
    답이 없는 질문을 만나면 그 질문을 pending에 적어 두고 None(답 없음)을 돌려줍니다.
    """
    pending = {}

    def ask(question: str, fields: list[str]):
        key = question_key(question, fields)
        if key in answers:
            return answers[key]
        pending.update(question=question, fields=fields)
        return None

    result = ClosetAgent(closet, budget, ask_user=ask).run(product)
    return result, (pending or None)


def append_log(record: dict) -> None:
    """판정 기록 파일에 한 건을 덧붙입니다."""
    records = load_json(LOG_FILE, [])
    records.append(record)
    save_json(LOG_FILE, records)


# ─────────────────────────────────────────────
# 2. 화면 조각들
# ─────────────────────────────────────────────
def state():
    """st.session_state의 줄임. 처음 열 때 기본값을 넣어 둡니다."""
    s = st.session_state
    s.setdefault("tags", empty_tags())
    s.setdefault("tags_ver", 0)         # 표를 새로 채울 때 올림 → 예전에 고친 내용이 섞이지 않게
    s.setdefault("tags_source", METHOD_MANUAL)
    s.setdefault("extractor", None)     # 이번 화면(세션)에서 쓰는 추출기. 호출 횟수를 셉니다
    s.setdefault("run", None)           # 판정 진행 상황
    s.setdefault("notice", None)        # 태그 뽑기 후 보여 줄 안내
    return s


def sidebar(s):
    """옷장 선택과 예산. (옷장, 예산 dict, 옷장 이름)을 돌려줍니다."""
    st.sidebar.header("옷장과 예산")
    closet_name = st.sidebar.radio("옷장", list(CLOSETS), key="closet_choice")
    path = CLOSETS[closet_name]
    if not path.exists():
        st.sidebar.error(f"{path.name} 파일이 없어요. 먼저 만들어 주세요.")
        st.stop()
    closet = load_closet(path)
    st.sidebar.caption(f"{path.name}: 옷 {len(closet)}벌")

    test_budget = load_json(TEST_BUDGET, {"monthly_budget": 0, "spent": 0})
    fixed = closet_name == TEST_CLOSET  # 테스트 옷장은 채점과 같은 예산으로 고정
    # 내 옷장 예산은 파일에서 불러옵니다. 파일이 없으면 테스트 예산 값으로 시작.
    # 처음 연 순간의 값을 기억해 두고 칸의 시작값으로 씁니다. (저장할 때마다 시작값이 바뀌지 않게)
    s.setdefault("my_budget_start", load_json(MY_BUDGET, test_budget))
    start = test_budget if fixed else s.my_budget_start
    monthly = st.sidebar.number_input("한 달 예산 (원)", min_value=0, step=10000,
                                      value=int(start["monthly_budget"]), disabled=fixed,
                                      key="monthly_fixed" if fixed else "monthly")
    spent = st.sidebar.number_input("이번 달 쓴 돈 (원)", min_value=0, step=10000,
                                    value=int(start["spent"]), disabled=fixed,
                                    key="spent_fixed" if fixed else "spent")
    remaining = int(monthly - spent)
    st.sidebar.metric("남은 예산", won(remaining))
    if fixed:
        st.sidebar.caption("테스트 옷장은 data/test_budget.json 예산으로 고정이에요.")
    else:
        mine = {"monthly_budget": int(monthly), "spent": int(spent)}
        if load_json(MY_BUDGET, None) != mine:
            # 파일과 다르면(값을 바꿨거나 파일이 아직 없으면) 저장 → 다음에 열 때 이 값으로 시작
            save_json(MY_BUDGET, mine)
        st.sidebar.caption(f"내 예산은 data/{MY_BUDGET.name}에 저장돼요.")
    return closet, {"monthly_budget": int(monthly), "spent": int(spent), "remaining": remaining}, closet_name


def extract_tags(s, files) -> None:
    """'태그 뽑기' 버튼을 눌렀을 때만 실행. 캐시에 있으면 Gemini를 부르지 않습니다."""
    captures, skipped = [], []
    for f in files:
        capture = capture_from_bytes(f.name, f.getvalue())  # getvalue(): 메모리 속 바이트
        if capture is None:
            skipped.append(f.name)
        else:
            captures.append(capture)
    if skipped:
        st.warning(f"이미지가 아니거나 지원하지 않는 형식이라 뺐어요: {', '.join(skipped)}")
    if not captures:
        st.error("보낼 수 있는 캡처가 없어요.")
        return

    cache = load_json(CACHE_FILE, {})
    key = upload_cache_key(captures)
    if key in cache:
        result = cache[key]["result"]
        s.notice = "예전에 뽑은 같은 캡처라서 캐시에서 가져왔어요. (Gemini 호출 0번)"
    else:
        try:
            if s.extractor is None:
                s.extractor = ProductExtractor()  # 이 화면(세션)에서 최대 MAX_CALLS_PER_RUN번
            result = s.extractor.extract(captures)  # 캡처 여러 장 = 호출 1번
        except (RateLimitStop, ApiCallFailed, CallLimitReached) as e:
            st.error(f"멈췄어요. 다시 시도하지 않아요. 직접 입력으로 이어 갈 수 있어요.\n\n{e}")
            return
        except (RuntimeError, ImportError) as e:  # API 키가 없거나 라이브러리가 없을 때
            st.error(f"Gemini를 쓸 수 없어요. 직접 입력으로 이어 가 주세요.\n\n{e}")
            return
        cache[key] = {"product_id": None, "source": "화면 업로드", "files": [c.name for c in captures],
                      "model": MODEL, "prompt_version": PROMPT_VERSION, "result": result}
        save_json(CACHE_FILE, cache)
        s.notice = "태그를 뽑았어요. 표에서 틀린 칸(특히 가격)을 확인해 주세요."

    tags = empty_tags()
    for field, _ in TAG_ROWS:
        tags[field] = result.get(field)
    tags["photo_colors"] = list(result.get("photo_colors") or [])
    s.tags, s.tags_ver, s.tags_source, s.run = tags, s.tags_ver + 1, METHOD_CAPTURE, None


def step_get_tags(s) -> None:
    st.subheader("① 상품 정보 가져오기")
    method = st.radio("방법", [METHOD_CAPTURE, METHOD_MANUAL], horizontal=True, key="method")
    if method == METHOD_CAPTURE:
        st.info("상품 캡처만 올려 주세요 (내 옷 사진은 올리지 마세요)")
        files = st.file_uploader("상품 캡처 (한 상품의 캡처 여러 장)", accept_multiple_files=True,
                                 key="uploads")
        used = s.extractor.calls_used if s.extractor else 0
        st.caption(f"Gemini는 버튼을 눌렀을 때만 불러요. 상품 하나 = 호출 1번. "
                   f"이번 화면에서 {used}/{MAX_CALLS_PER_RUN}번 썼어요.")
        if st.button("태그 뽑기", disabled=not files, key="extract"):
            extract_tags(s, files)
    else:
        st.caption("아래 표에 상품 정보를 직접 적어 주세요. 모르는 칸은 비워 두면 에이전트가 물어봐요.")
        if st.button("빈 표로 새로 시작", key="clear_tags"):
            s.tags, s.tags_ver, s.tags_source, s.run = empty_tags(), s.tags_ver + 1, METHOD_MANUAL, None
    if s.notice:
        st.success(s.notice)


def step_check_tags(s):
    """태그 표를 보여 주고 고치게 합니다. 고친 태그를 돌려줍니다."""
    st.subheader("② 태그 확인·고치기")
    edited = st.data_editor(tags_to_table(s.tags), key=f"tag_table_{s.tags_ver}",
                            disabled=["칸"], hide_index=True, width="stretch")
    tags, problems = table_to_tags(edited)
    for p in problems:
        st.warning(p)
    if st.button("판정 시작", type="primary", disabled=bool(problems), key="start"):
        # 판정을 시작한 순간의 태그를 고정해 둡니다. (표를 또 고치면 다시 '판정 시작')
        s.run = {"tags": tags, "source": s.tags_source, "coupon": None, "answers": {}, "qa": [],
                 "saved": False, "started": datetime.now().isoformat(timespec="seconds")}
        s.notice = None
    return tags


def ask_coupon(s, run, remaining: int) -> bool:
    """쿠폰가 질문. 아직 답이 없으면 질문을 보여 주고 True(여기서 멈춤)."""
    tags = run["tags"]
    if not coupon_needed(tags["list_price"], tags["lowest_price"], remaining):
        return False
    question = (f"정가 {won(tags['list_price'])}은 남은 예산 {won(remaining)}보다 많아요. "
                f"최저가 {won(tags['lowest_price'])}(쿠폰가)로 살 건가요?")
    if run["coupon"] is not None:
        st.markdown(f"**앱 질문:** {question} → **{'네, 쿠폰가로' if run['coupon'] else '아니요, 정가로'}**")
        return False
    st.markdown(f"**질문:** {question}")
    left, right = st.columns(2)
    if left.button("네, 쿠폰가로 살게요", key="coupon_yes"):
        run["coupon"] = True
        run["qa"].append({"question": question, "answer": "네, 쿠폰가로"})
        st.rerun()  # rerun: 화면을 처음부터 다시 그려서 다음 단계로
    if right.button("아니요, 정가로 살게요", key="coupon_no"):
        run["coupon"] = False
        run["qa"].append({"question": question, "answer": "아니요, 정가로"})
        st.rerun()
    return True


def show_log(result) -> None:
    """결정 기록(관찰 → 행동 → 이유)을 단계별로 보여 줍니다."""
    st.markdown("**결정 기록**")
    for i, step in enumerate(result.log, start=1):  # enumerate: 번호를 붙여 가며 돌기
        with st.container(border=True):
            st.markdown(f"**{i}. {step.action}**")
            st.markdown(f"- 관찰: {step.observation}\n- 이유: {step.reason}")


def ask_agent_question(run, pending: dict, tags: dict) -> None:
    """에이전트의 질문에 대답하는 칸. 색은 사진 속 색 고르기 버튼."""
    question, fields = pending["question"], pending["fields"]
    key = question_key(question, fields)
    n = len(run["answers"])  # 질문마다 입력칸 이름을 바꿔서, 예전 답이 남지 않게

    def answer(value, shown=None):
        run["answers"][key] = value
        run["qa"].append({"question": question, "answer": shown or value})
        st.rerun()

    st.markdown(f"**질문:** {question}")
    field = fields[0]  # 에이전트는 답을 첫 번째 빈칸에 채웁니다
    photo = tags["photo_colors"]
    if field == "color" and photo:
        if len(photo) == 1:
            shown = rules.display_color(photo[0])
            if st.button(f"네 ({shown})", key=f"color_yes_{n}"):
                answer("네", f"네 ({shown})")
        else:
            columns = st.columns(len(photo))
            for i, (col, color) in enumerate(zip(columns, photo)):
                shown = rules.display_color(color)
                # 버튼에는 보여 주기용 이름, 답은 원래 글자 (같은 색인지 비교는 원래 글자로)
                if col.button(shown, key=f"color_{n}_{i}"):
                    answer(color, shown)
        other = st.text_input("다른 색이면 적어 주세요", key=f"color_other_{n}")
        if st.button("이 색으로 대답", key=f"color_other_btn_{n}", disabled=not other.strip()):
            answer(other.strip())
        return

    text = st.text_input("대답", key=f"answer_{n}")
    if st.button("대답하기", key=f"answer_btn_{n}", disabled=not text.strip()):
        if field == "price":
            digits = "".join(ch for ch in text if ch.isdigit())
            if not digits:
                st.warning("가격은 숫자로 적어 주세요.")
                return
            answer(int(digits), f"{int(digits):,}원")
        else:
            answer(text.strip())


def show_verdict(result, closet) -> list[str]:
    """판정과 근거 옷(최대 3벌). 보여 준 근거 옷 번호를 돌려줍니다."""
    box = {"추천": st.success, "보류": st.warning, "비추천": st.error}.get(result.verdict, st.info)
    box(f"판정: {result.label}")
    if result.verdict == "질문 필요" and result.question:
        st.caption(f"더 알아야 하는 것: {result.question}")
    top = result.evidence_items[:3]
    if top:
        by_id = {c.id: c for c in closet}
        rows = [{"번호": i, "종류": by_id[i].subtype, "색": by_id[i].color, "소재": by_id[i].material,
                 "디테일": by_id[i].details, "착용 빈도": by_id[i].wear_frequency}
                for i in top if i in by_id]
        st.markdown("**근거 옷** (가장 비슷한 옷부터)")
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        if len(result.evidence_items) > 3:
            st.caption(f"그 밖에 비슷한 옷 {len(result.evidence_items) - 3}벌")
    return top


def step_decide(s, closet, budget: dict, closet_name: str) -> None:
    run = s.run
    if run is None:
        return
    st.subheader("③ 질문과 판정")
    tags = run["tags"]
    if ask_coupon(s, run, budget["remaining"]):
        return
    price = price_to_use(tags, run["coupon"])
    result, pending = run_agent(closet, budget, make_product(tags, price), run["answers"])
    show_log(result)
    if pending:
        ask_agent_question(run, pending, tags)
        return

    top = show_verdict(result, closet)
    if not run["saved"]:
        append_log({
            "time": datetime.now().isoformat(timespec="seconds"),
            "closet": closet_name,
            "source": run["source"],
            "tags": tags,
            "budget": budget,
            "coupon_answer": run["coupon"],
            "price_used": price,
            "questions": run["qa"],
            "verdict": result.verdict,
            "label": result.label,
            "evidence_items": top,
            "all_evidence_items": result.evidence_items,
            "log": [{"observation": st_.observation, "action": st_.action, "reason": st_.reason}
                    for st_ in result.log],
        })
        run["saved"] = True
    st.caption(f"판정 기록을 저장했어요: data/{LOG_FILE.name}")


def main() -> None:
    st.set_page_config(page_title="클로젯투미", page_icon="👗")
    st.title("클로젯투미")
    st.caption("장바구니의 옷, 사도 될까요? 내 옷장을 보고 규칙으로 판단해요.")
    s = state()
    closet, budget, closet_name = sidebar(s)
    step_get_tags(s)
    step_check_tags(s)
    step_decide(s, closet, budget, closet_name)


main()
