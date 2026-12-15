"""클로젯투미 화면 (Streamlit) — "쇼핑 친구" 버전.

실행:
    streamlit run app.py

흐름: 캡처 올리기(+ 알고 있으면 가격·소재) → "살까 말까?" 버튼 하나로 태그 뽑기 + 판정
      → 꼭 필요할 때만 대화로 질문 → 결과 카드 → 판정 기록 저장
      결정 기록과 태그 표는 접는 상자에 있습니다. 태그를 고치면 다시 판정합니다.

지키는 것
- 판정은 지금의 규칙 기반 에이전트(closet/agent.py)가 합니다. 이 화면은 규칙을 바꾸지 않습니다.
- 결과 카드의 한 문장도 AI 없이, 결정 기록을 템플릿(빈칸 채우기 문장)에 넣어 만듭니다.
- Gemini는 "살까 말까?" 버튼을 눌렀고 캡처가 있을 때만 부릅니다. (자동 호출 없음, 재시도 없음)
- 올린 캡처는 메모리에서만 쓰고 디스크에 저장하지 않습니다.
- 판정 기록은 data/decisions_log.json, 내 예산은 data/my_budget.json (둘 다 커밋 금지)

Streamlit 기초
- 버튼을 누르거나 칸을 바꿀 때마다 이 파일 전체가 위에서부터 다시 실행됩니다.
- 그래서 기억해야 할 값은 st.session_state(화면이 기억하는 칸, dict처럼 씀)에 넣어 둡니다.
"""

import html
import json
import re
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

# 값의 출처 (결정 기록에 적음)
FROM_ME = "내가 입력"
FROM_CAPTURE = "캡처에서 읽음"
UNKNOWN = "모름"

# 판정 → 결과 카드 모양 (제목, 카드 색 이름)
CARDS = {
    "비추천": ("🛑 사지 마세요", "stop"),
    "보류": ("🤔 한 번 더 고민해요", "think"),
    "추천": ("✅ 사도 돼요", "ok"),
    "질문 필요": ("💬 조금만 더 알려 주세요", "ask"),
}

# 차분하고 귀여운 색 (CSS: 화면 꾸미기 규칙)
CSS = """
<style>
.stApp { background: #fbf7f3; }
h1 { color: #6b5b73; letter-spacing: -0.5px; }
.subtitle { color: #9a8c98; font-size: 1.05rem; margin-top: -0.8rem; margin-bottom: 1.2rem; }
div.stButton > button[kind="primary"] {
    background: #e8a0b4; border: none; border-radius: 999px; font-size: 1.25rem;
    font-weight: 700; padding: 0.7rem 0; color: white; }
div.stButton > button[kind="primary"]:hover { background: #d98aa1; color: white; }
div.stButton > button { border-radius: 999px; }
.card { border-radius: 20px; padding: 1.3rem 1.5rem; margin: 0.8rem 0 1rem;
        box-shadow: 0 2px 10px rgba(107, 91, 115, 0.08); }
.card.stop  { background: #fdecef; border: 1px solid #f4c7d0; }
.card.think { background: #fff6df; border: 1px solid #f3e0a8; }
.card.ok    { background: #e9f6ee; border: 1px solid #bfe3cc; }
.card.ask   { background: #eef0fb; border: 1px solid #ccd2f0; }
.card .verdict { font-size: 1.9rem; font-weight: 800; color: #4a3f50; }
.card .reason  { font-size: 1.05rem; color: #5b4f60; margin: 0.4rem 0 0.9rem; }
.card .money   { display: flex; gap: 1.6rem; color: #6b5b73; font-size: 0.95rem; }
.card .money b { font-size: 1.1rem; color: #4a3f50; }
</style>
"""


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


def to_price(text) -> int | None:
    """"53,770원" 같은 글자 → 53770. 숫자가 없으면 None."""
    digits = "".join(ch for ch in str(text or "") if ch.isdigit())
    return int(digits) if digits else None


def is_blank(value) -> bool:
    return value is None or value == "" or value == []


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
            if text and to_price(text) is None:
                problems.append(f"{label}에 숫자가 없어요: '{text}'")
            tags[field] = to_price(text)
        else:
            tags[field] = text or None  # 빈 글자는 빈칸(None)으로
    return tags, problems


def apply_my_inputs(tags: dict, my_price, my_material) -> tuple[dict, set]:
    """첫 화면에 내가 적은 가격·소재를 태그에 덮어씁니다. (덮어쓴 칸 이름들도 돌려줌)

    가격을 적으면 그게 내가 낼 가격이므로 정가 칸에 넣고, 최저가는 비웁니다. (쿠폰 질문 없음)
    """
    tags, mine = dict(tags), set()
    if my_price is not None:
        tags["list_price"], tags["lowest_price"] = my_price, None
        mine |= {"list_price", "lowest_price"}  # |= : 집합에 더하기
    if my_material:
        tags["material"] = my_material
        mine.add("material")
    return tags, mine


def find_sources(tags: dict, read_tags: dict, mine: set) -> dict:
    """칸마다 값의 출처: 내가 입력 / 캡처에서 읽음 / 모름"""
    sources = {}
    for field, _ in TAG_ROWS:
        if is_blank(tags[field]):
            sources[field] = UNKNOWN
        elif field in mine or tags[field] != read_tags.get(field):
            sources[field] = FROM_ME       # 내가 적었거나 표에서 고친 값
        else:
            sources[field] = FROM_CAPTURE  # Gemini가 읽은 값 그대로
    return sources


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


def wear_phrase(frequency) -> str:
    """착용 빈도 글자 → 짧은 말. 예: "자주" → "자주 입는 옷" """
    text = frequency or ""
    if "X" in text:              # "옛날에는 자주, 요즘은 X"
        return "요즘은 안 입는 옷"
    if "거의 안" in text:
        return "거의 안 입는 옷"
    if "자주" in text:
        return "자주 입는 옷"
    if "가끔" in text:
        return "가끔 입는 옷"
    return text


def describe_item(item) -> str:
    """내 옷 한 벌 → "02번 검정 레이어드 스커트 팬츠 (자주 입는 옷)" """
    words = " ".join(w for w in (item.color, item.subtype) if w)
    wear = wear_phrase(item.wear_frequency)
    return f"{item.id}번 {words}" + (f" ({wear})" if wear else "")


def reason_sentence(result, closet, price, remaining: int) -> str:
    """결과 카드의 이유 한 문장. 결정 기록을 템플릿에 넣어 만듭니다. (AI 호출 없음)"""
    by_id = {c.id: c for c in closet}
    first = by_id.get(result.evidence_items[0]) if result.evidence_items else None
    # 세부 비교 결과 문장 (예: "16번: 큰 차이 1개 [내 옷에만 있는 큰 디테일(퍼)] → …")
    compared = " ".join(s.observation for s in result.log)

    if result.label == "비추천 (예산 초과)":
        return f"남은 예산 {won(remaining)}보다 {won(price - remaining)} 더 비싸요."
    if result.verdict == "비추천" and first:
        return f"옷장에 거의 같은 옷이 있어요: {describe_item(first)}"
    if result.verdict == "보류" and first:
        found = re.search(rf"{first.id}번: 큰 차이 \d+개 \[(.*?)\]", compared)
        diff = f" — 다른 점: {found.group(1)}" if found else ""
        return f"비슷하지만 조금 다른 옷이 있어요: {describe_item(first)}{diff}"
    if result.verdict == "추천":
        found = re.search(r"(\d+)가지 조합 가능", result.log[-1].reason)
        looked = "비슷해 보이는 옷은 있었지만 자세히 보니 다른 옷이고" if any(
            s.action == "세부 비교" for s in result.log) else "옷장에 비슷한 옷이 없고"
        if found:
            return f"{looked}, 내 옷과 {found.group(1)}가지로 같이 입을 수 있어요."
        return f"{looked}, 예산 안이에요."
    if result.question:
        return f"\"{result.question}\" 이것만 알면 판단할 수 있어요."
    return result.label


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
    s.setdefault("tags", empty_tags())       # 표에 보이는 태그 (내 입력까지 합친 것)
    s.setdefault("read_tags", empty_tags())  # Gemini가 읽은 그대로 (출처 판단용)
    s.setdefault("tags_ver", 0)              # 표를 새로 채울 때 올림 → 예전 고친 내용이 섞이지 않게
    s.setdefault("upload_ver", 0)            # 올리기 칸을 비울 때 올림
    s.setdefault("extractor", None)          # 이번 화면(세션)에서 쓰는 추출기. 호출 횟수를 셉니다
    s.setdefault("run", None)                # 판정 진행 상황
    s.setdefault("start_requested", False)   # "살까 말까?"를 눌렀는지 (표 쪽에서 판정 시작)
    s.setdefault("my_inputs", (None, None))  # 버튼을 누른 순간의 (내 가격, 내 소재)
    return s


def sidebar(s):
    """옷장 선택과 예산. (옷장, 예산 dict, 옷장 이름)을 돌려줍니다."""
    st.sidebar.header("👗 옷장과 예산")
    closet_name = st.sidebar.radio("옷장", list(CLOSETS), key="closet_choice")
    path = CLOSETS[closet_name]
    if not path.exists():
        st.sidebar.error(f"{path.name} 파일이 없어요. 먼저 만들어 주세요.")
        st.stop()
    closet = load_closet(path)
    st.sidebar.caption(f"옷 {len(closet)}벌")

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
    used = s.extractor.calls_used if s.extractor else 0
    st.sidebar.caption(f"캡처 읽기(Gemini): 이번에 {used}/{MAX_CALLS_PER_RUN}번 썼어요.")
    return closet, {"monthly_budget": int(monthly), "spent": int(spent), "remaining": remaining}, closet_name


def read_captures(s, files) -> bool:
    """캡처에서 태그 뽑기. 캐시에 있으면 Gemini를 부르지 않습니다. 성공하면 True."""
    captures, skipped = [], []
    for f in files:
        capture = capture_from_bytes(f.name, f.getvalue())  # getvalue(): 메모리 속 바이트
        if capture is None:
            skipped.append(f.name)
        else:
            captures.append(capture)
    if skipped:
        st.warning(f"이미지가 아니라서 뺐어요: {', '.join(skipped)}")
    if not captures:
        st.error("읽을 수 있는 캡처가 없어요.")
        return False

    cache = load_json(CACHE_FILE, {})
    key = upload_cache_key(captures)
    if key in cache:
        result = cache[key]["result"]  # 예전에 읽은 같은 캡처 → 호출 0번
    else:
        try:
            if s.extractor is None:
                s.extractor = ProductExtractor()  # 이 화면(세션)에서 최대 MAX_CALLS_PER_RUN번
            with st.spinner("캡처를 읽고 있어요…"):
                result = s.extractor.extract(captures)  # 캡처 여러 장 = 호출 1번
        except (RateLimitStop, ApiCallFailed, CallLimitReached) as e:
            st.error(f"캡처를 읽다가 멈췄어요. 다시 시도하지 않아요. "
                     f"아래 'AI가 읽은 정보 보기/고치기'에 직접 적어도 돼요.\n\n{e}")
            return False
        except (RuntimeError, ImportError) as e:  # API 키가 없거나 라이브러리가 없을 때
            st.error(f"캡처를 읽을 수 없어요. 아래 'AI가 읽은 정보 보기/고치기'에 직접 적어 주세요.\n\n{e}")
            return False
        cache[key] = {"product_id": None, "source": "화면 업로드", "files": [c.name for c in captures],
                      "model": MODEL, "prompt_version": PROMPT_VERSION, "result": result}
        save_json(CACHE_FILE, cache)

    tags = empty_tags()
    for field, _ in TAG_ROWS:
        tags[field] = result.get(field)
    tags["photo_colors"] = list(result.get("photo_colors") or [])
    # 표에 넣었다 빼면 생기는 모양(앞뒤 띄어쓰기 없음 등)으로 맞춰 둡니다.
    # 그래야 고치지 않은 칸이 '내가 입력'으로 잘못 보이지 않아요.
    tags, _ = table_to_tags(tags_to_table(tags))
    s.read_tags, s.tags, s.tags_ver = tags, dict(tags), s.tags_ver + 1
    return True


def first_screen(s) -> None:
    """첫 화면: 캡처 올리기 + 알고 있으면 가격·소재 + "살까 말까?" 버튼"""
    st.markdown("<p class='subtitle'>사고 싶은 옷, 사기 전에 물어봐요</p>", unsafe_allow_html=True)
    st.markdown("**이렇게 올리면 질문이 줄어요: ① 상품 사진 ② 가격 ③ 소재 설명**")
    st.caption("상품 캡처만 올려 주세요 (내 옷 사진은 올리지 마세요)")
    files = st.file_uploader("상품 캡처 (여러 장)", accept_multiple_files=True,
                             key=f"uploads_{s.upload_ver}", label_visibility="collapsed")

    st.caption("알고 있으면 적어 주세요 (안 적어도 캡처에서 읽어요)")
    left, right = st.columns(2)
    price_text = left.text_input("가격(원)", placeholder="예: 53,770", key="my_price")
    material = right.text_input("소재", placeholder="예: 면 100%", key="my_material")
    my_price = to_price(price_text)
    if price_text.strip() and my_price is None:
        st.warning("가격은 숫자로 적어 주세요.")

    if st.button("살까 말까?", type="primary", width="stretch", key="go"):
        if files and not read_captures(s, files):
            return
        s.my_inputs = (my_price, material.strip() or None)
        s.start_requested = True  # 실제 시작은 아래 태그 표에서 (고친 표 값을 읽은 뒤)


def start_run(s, tags: dict, mine: set) -> None:
    """판정을 처음부터 시작합니다. (질문 대답, 쿠폰 대답도 새로)"""
    s.run = {"tags": tags, "sources": find_sources(tags, s.read_tags, mine), "mine": sorted(mine),
             "coupon": None, "answers": {}, "qa": [], "saved": False,
             "started": datetime.now().isoformat(timespec="seconds")}


def chat_answer(run, question: str, shown: str, key=None, value=None) -> None:
    """대답을 기억하고 화면을 다시 그립니다."""
    if key is not None:
        run["answers"][key] = value
    run["qa"].append({"question": question, "answer": shown})
    st.rerun()  # rerun: 화면을 처음부터 다시 그려서 다음 단계로


def chat(s, closet, budget: dict):
    """질문은 대화처럼. 답이 다 모이면 (결과, 가격)을, 아직 질문 중이면 None을 돌려줍니다."""
    run = s.run
    tags = run["tags"]
    for qa in run["qa"]:  # 지금까지 나눈 대화
        st.chat_message("assistant", avatar="🧸").write(qa["question"])
        st.chat_message("user", avatar="🛍️").write(qa["answer"])

    # 쿠폰가 질문 (앱이 먼저 묻는 것)
    remaining = budget["remaining"]
    if run["coupon"] is None and coupon_needed(tags["list_price"], tags["lowest_price"], remaining):
        question = (f"정가 {won(tags['list_price'])}은 남은 예산 {won(remaining)}보다 많아요. "
                    f"쿠폰가 {won(tags['lowest_price'])}으로 살 건가요?")
        with st.chat_message("assistant", avatar="🧸"):
            st.write(question)
            left, right = st.columns(2)
            if left.button("네, 쿠폰가로 살게요", key="coupon_yes"):
                run["coupon"] = True
                chat_answer(run, question, "네, 쿠폰가로 살게요")
            if right.button("아니요, 정가로 살게요", key="coupon_no"):
                run["coupon"] = False
                chat_answer(run, question, "아니요, 정가로 살게요")
        return None

    price = price_to_use(tags, run["coupon"])
    result, pending = run_agent(closet, budget, make_product(tags, price), run["answers"])
    if not pending:
        return result, price

    # 에이전트의 질문 (꼭 필요할 때만 나옴)
    question, fields = pending["question"], pending["fields"]
    key = question_key(question, fields)
    n = len(run["qa"])  # 질문마다 입력칸 이름을 바꿔서, 예전 답이 남지 않게
    field = fields[0]   # 에이전트는 답을 첫 번째 빈칸에 채웁니다
    photo = tags["photo_colors"]
    with st.chat_message("assistant", avatar="🧸"):
        st.write(question)
        if field == "color" and photo:
            # 버튼에는 보여 주기용 이름, 답은 원래 글자 (같은 색인지 비교는 원래 글자로)
            if len(photo) == 1:
                shown = rules.display_color(photo[0])
                if st.button(f"네, {shown}", key=f"color_yes_{n}"):
                    chat_answer(run, question, f"네, {shown}", key, "네")
            else:
                for i, (col, color) in enumerate(zip(st.columns(len(photo)), photo)):
                    shown = rules.display_color(color)
                    if col.button(shown, key=f"color_{n}_{i}"):
                        chat_answer(run, question, shown, key, color)
            st.caption("다른 색이면 아래에 적어 주세요.")
    text = st.chat_input("대답을 적어 주세요", key=f"chat_{n}")
    if text and text.strip():
        if field == "price":
            if to_price(text) is None:
                st.warning("가격은 숫자로 적어 주세요.")
                return None
            chat_answer(run, question, won(to_price(text)), key, to_price(text))
        chat_answer(run, question, text.strip(), key, text.strip())
    return None


def result_card(result, closet, price, budget: dict) -> list[str]:
    """결과 카드: 판정을 크게, 이유 한 문장, 가격과 사면 남는 예산. 근거 옷 번호(최대 3벌)를 돌려줌."""
    title, tone = CARDS.get(result.verdict, CARDS["질문 필요"])
    remaining = budget["remaining"]
    sentence = reason_sentence(result, closet, price, remaining)
    left = remaining - price if price is not None else None
    left_text = (won(left) if left is None or left >= 0 else f"{won(-left)} 부족")
    st.markdown(
        f"<div class='card {tone}'><div class='verdict'>{title}</div>"
        f"<div class='reason'>{html.escape(sentence)}</div>"  # escape: 글자 속 <, > 를 안전하게
        f"<div class='money'><span>가격 <b>{won(price)}</b></span>"
        f"<span>사면 남는 예산 <b>{left_text}</b></span></div></div>",
        unsafe_allow_html=True)

    top = result.evidence_items[:3]
    if top:
        by_id = {c.id: c for c in closet}
        st.markdown("**옷장에서 찾은 비슷한 옷**")
        for i in top:
            if i in by_id:
                c = by_id[i]
                st.markdown(f"- {describe_item(c)} · {c.material or '소재 모름'} · {c.details or ''}")
        if len(result.evidence_items) > 3:
            st.caption(f"그 밖에 비슷한 옷 {len(result.evidence_items) - 3}벌")
    return top


def how_box(run, result) -> None:
    """접는 상자: 어떻게 판단했는지 (값의 출처 + 관찰 → 행동 → 이유)"""
    with st.expander("어떻게 판단했는지 보기"):
        tags, sources = run["tags"], run["sources"]
        lines = []
        for field, label in TAG_ROWS:
            value = tags[field]
            shown = ", ".join(value) if field == "photo_colors" else value
            if field in PRICE_FIELDS:
                shown = won(value) if value is not None else None
            lines.append(f"- {label}: {shown if not is_blank(shown) else '—'} ({sources[field]})")
        st.markdown("**0. 정보 출처**\n" + "\n".join(lines))
        if run["coupon"] is not None:
            st.markdown(f"- 쿠폰가 질문 → {'쿠폰가로' if run['coupon'] else '정가로'}")
        if result is None:
            st.caption("아직 질문 중이에요.")
            return
        for i, step in enumerate(result.log, start=1):  # enumerate: 번호를 붙여 가며 돌기
            st.markdown(f"**{i}. {step.action}**\n- 관찰: {step.observation}\n- 이유: {step.reason}")


def tags_box(s) -> None:
    """접는 상자: AI가 읽은 정보 보기/고치기. 고치면 다시 판정. 캡처 없이 여기에 직접 적어도 됨."""
    with st.expander("AI가 읽은 정보 보기/고치기", expanded=s.run is None and s.start_requested):
        st.caption("틀린 칸(특히 가격)을 고치면 바로 다시 판정해요. 캡처 없이 여기에 직접 적어도 돼요.")
        edited = st.data_editor(tags_to_table(s.tags), key=f"tag_table_{s.tags_ver}",
                                disabled=["칸"], hide_index=True, width="stretch")
    tags, problems = table_to_tags(edited)
    for p in problems:
        st.warning(p)
    if problems:
        return

    if s.start_requested:  # "살까 말까?"를 눌렀음 → 내 가격·소재를 덮어쓰고 시작
        s.start_requested = False
        merged, mine = apply_my_inputs(tags, *s.my_inputs)
        if all(is_blank(v) for v in merged.values()):
            st.warning("캡처를 올리거나 정보를 적어 주세요.")
            return
        s.tags, s.tags_ver = merged, s.tags_ver + 1  # 표에도 합친 값을 보여 줌
        start_run(s, merged, mine)
        st.rerun()
    if s.run is not None and tags != s.run["tags"]:  # 표를 고쳤음 → 다시 판정
        start_run(s, tags, set(s.run["mine"]))
        st.rerun()


def save_record(s, result, price, top, budget: dict, closet_name: str) -> None:
    run = s.run
    if run["saved"]:
        return
    append_log({
        "time": datetime.now().isoformat(timespec="seconds"),
        "closet": closet_name,
        "tags": run["tags"],
        "sources": run["sources"],
        "budget": budget,
        "coupon_answer": run["coupon"],
        "price_used": price,
        "questions": run["qa"],
        "verdict": result.verdict,
        "label": result.label,
        "evidence_items": top,
        "all_evidence_items": result.evidence_items,
        "log": [{"observation": x.observation, "action": x.action, "reason": x.reason} for x in result.log],
    })
    run["saved"] = True


def main() -> None:
    st.set_page_config(page_title="클로젯투미", page_icon="👗")
    st.markdown(CSS, unsafe_allow_html=True)
    st.title("클로젯투미")
    s = state()
    closet, budget, closet_name = sidebar(s)
    first_screen(s)

    result = None
    if s.run is not None:
        answer = chat(s, closet, budget)
        if answer:
            result, price = answer
            top = result_card(result, closet, price, budget)
            save_record(s, result, price, top, budget, closet_name)
            if st.button("다른 옷 물어보기", key="reset"):
                for k in ("run", "tags", "read_tags", "my_price", "my_material"):
                    s.pop(k, None)  # pop: 기억한 값 지우기 → 처음 화면으로
                s.tags_ver += 1
                s.upload_ver += 1
                st.rerun()
        how_box(s.run, result)
    tags_box(s)


main()
