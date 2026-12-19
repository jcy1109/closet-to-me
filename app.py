"""클로젯투미 화면 (Streamlit) — "쇼핑 친구" 버전, 쇼핑앱 디자인.

색·폰트는 아래 CSS와 .streamlit/config.toml에 있습니다. (판정 규칙과는 상관없음)

실행:
    streamlit run app.py

탭 3개: 살까 말까? / 내 옷장 / 판정 기록

흐름: 캡처 올리기(+ 알고 있으면 가격·소재) → "내 옷장과 비교하기" 버튼 하나로 태그 뽑기 + 판정
      → 꼭 필요할 때만 대화로 질문 → 결과 카드 → 판정 기록 저장
      결정 기록과 태그 표는 접는 상자에 있습니다. 태그를 고치면 다시 판정합니다.

지키는 것
- 판정은 지금의 규칙 기반 에이전트(closet/agent.py)가 합니다. 이 화면은 규칙을 바꾸지 않습니다.
- 결과 카드의 한 문장도 AI 없이, 결정 기록을 템플릿(빈칸 채우기 문장)에 넣어 만듭니다.
- Gemini는 "내 옷장과 비교하기" 버튼을 눌렀고 캡처가 있을 때만 부릅니다. (자동 호출 없음, 재시도 없음)
- 올린 캡처는 메모리에서만 쓰고 디스크에 저장하지 않습니다.
- 판정 기록은 data/decisions_log.json, 내 예산은 data/my_budget.json (둘 다 커밋 금지)
- 내 옷 사진은 올리면 먼저 내 컴퓨터에서 누끼를 땁니다 (closet/cutout.py, rembg). 원본은 저장하지 않고,
  누끼 결과만 화면에 보여 주고 data/closet_images/번호.png 에 저장합니다 (커밋 금지).
  [태그 뽑기]를 눌렀을 때만 '누끼 결과' 한 장을 Gemini로 보냅니다.

Streamlit 기초
- 버튼을 누르거나 칸을 바꿀 때마다 이 파일 전체가 위에서부터 다시 실행됩니다.
- 그래서 기억해야 할 값은 st.session_state(화면이 기억하는 칸, dict처럼 씀)에 넣어 둡니다.
"""

import base64
import hashlib
import html
import json
import re
from datetime import datetime
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import streamlit as st

from closet import rules
from closet.agent import ClosetAgent, Product, Step
from closet.extract import (CLOTHING_PROMPT_VERSION, MAX_CALLS_PER_RUN, MODEL, PROMPT_VERSION, ApiCallFailed,
                            CallLimitReached, ProductExtractor, RateLimitStop, capture_from_bytes,
                            clothing_cache_key, upload_cache_key)
from closet.models import ClothingItem, load_closet, save_closet

DATA = Path(__file__).parent / "data"
CACHE_FILE = DATA / "vision_cache.json"     # 태그 뽑기 결과 캐시 (커밋 금지)
LOG_FILE = DATA / "decisions_log.json"      # 실제 판정 기록 (커밋 금지)
TEST_BUDGET = DATA / "test_budget.json"
MY_BUDGET = DATA / "my_budget.json"         # 내 옷장 예산 (커밋 금지)
CLOSETS = {"테스트 옷장 (고정)": DATA / "test_closet.json", "내 옷장": DATA / "my_closet.json"}
TEST_CLOSET = "테스트 옷장 (고정)"
MY_CLOSET = "내 옷장"
CLOSET_IMAGES = DATA / "closet_images"      # 내 옷 누끼 사진: 번호.png (커밋 금지)
CATEGORIES = ["상의", "하의", "아우터"]
SEASONS = ["봄", "여름", "가을", "겨울"]
WEAR_OPTIONS = ["자주", "가끔", "거의 안 입음", "요즘은 안 입음"]

# 판정 기록 탭의 배지: 판정 → (글자, 색 이름)
BADGES = {"추천": ("✅ 사도 돼요", "ok"), "보류": ("🤔 고민해요", "think"),
          "비추천": ("🛑 사지 마세요", "stop"), "질문 필요": ("💬 질문 필요", "ask")}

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

# 화면 꾸미기(CSS). 아이보리 바탕 + 로즈 핑크 포인트 + 베이지·웜그레이, 글자는 다크브라운.
# :root 의 --이름 은 'CSS 변수'(색 이름표)입니다. 아래에서 var(--이름)으로 꺼내 씁니다.
# .st-key-이름 은 st.container(key="이름")로 만든 칸에 Streamlit이 붙여 주는 이름표입니다.
CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Cormorant+Garamond:ital,wght@0,500;0,600;1,500&family=Noto+Sans+KR:wght@400;500;700&display=swap');
:root {
  --cream: #FBF7F1; --paper: #FFFDFB; --beige: #F3EBE1; --beige-2: #F7F1EA; --line: #EADFD4;
  --warmgray: #A0948B; --text: #3B302C; --text-2: #6F625B;
  --rose: #CF6F8A; --rose-dark: #B65873; --rose-soft: #F8E5EA; --rose-wash: #FDF4F6; --rose-line: #EDC3CF;
  --stop: #B5526A; --stop-bg: #FBECEF; --stop-line: #F0CBD4;
  --think: #AD7A34; --think-bg: #FBF3E5; --think-line: #EEDDBA;
  --ok: #4D8766; --ok-bg: #ECF5EF; --ok-line: #CAE2D3;
  --ask: #6C7298; --ask-bg: #F0F1F8; --ask-line: #D6D9EC;
  --shadow: 0 4px 18px rgba(91, 66, 56, 0.06);
}
.stApp { background: var(--cream); color: var(--text); }
.stApp, .stApp p, .stApp li, .stApp label, .stApp input, .stApp textarea, .stApp button {
  font-family: 'Noto Sans KR', -apple-system, 'Apple SD Gothic Neo', sans-serif; }
[data-testid="stDecoration"] { display: none; }
header[data-testid="stHeader"] { background: transparent; }
footer { visibility: hidden; }
.block-container, [data-testid="stMainBlockContainer"] { max-width: 1080px; padding-top: 2.2rem; }

/* 상단 로고 */
.brand { padding: 0.2rem 0 1.1rem; border-bottom: 1px solid var(--line); margin-bottom: 0.6rem; }
.brand .logo { font-family: 'Cormorant Garamond', serif; font-size: 2.7rem; font-weight: 600;
  color: var(--text); letter-spacing: 0.01em; line-height: 1; }
.brand .ko { color: var(--rose-dark); font-size: 0.8rem; font-weight: 500; letter-spacing: 0.4em;
  margin-top: 0.45rem; }
.brand .tagline { color: var(--text-2); font-size: 0.98rem; margin-top: 0.7rem; }

/* 탭 */
.stTabs [data-baseweb="tab-list"] { gap: 0.4rem; border-bottom: 1px solid var(--line); }
.stTabs [data-baseweb="tab"] { padding: 0.7rem 1rem; color: var(--text-2); }
.stTabs [data-baseweb="tab"] p { font-size: 0.98rem; font-weight: 500; }
.stTabs [aria-selected="true"] p { color: var(--rose-dark); font-weight: 700; }
.stTabs [data-baseweb="tab-highlight"] { background: var(--rose); height: 2px; }
.stTabs [data-baseweb="tab-border"] { display: none; }

/* 버튼 */
div.stButton > button, div.stFormSubmitButton > button, [data-testid="stPopover"] button {
  border-radius: 12px; border: 1px solid var(--line); background: var(--paper); color: var(--text); }
div.stButton > button:hover, [data-testid="stPopover"] button:hover {
  border-color: var(--rose-line); color: var(--rose-dark); }
div.stButton > button[kind="primary"], div.stFormSubmitButton > button[kind="primary"] {
  background: var(--rose); border: none; color: #fff; font-weight: 700; font-size: 1.08rem;
  padding: 0.75rem 0; border-radius: 14px; box-shadow: 0 6px 16px rgba(207, 111, 138, 0.28); }
div.stButton > button[kind="primary"]:hover, div.stFormSubmitButton > button[kind="primary"]:hover {
  background: var(--rose-dark); color: #fff; }
div.stButton > button[kind="primary"] p { font-size: 1.08rem; font-weight: 700; }

/* 접는 상자 */
[data-testid="stExpander"] details { border: 1px solid var(--line); border-radius: 14px; background: var(--paper); }
[data-testid="stExpander"] summary p { font-size: 0.92rem; color: var(--text-2); }

/* 사이드바 */
[data-testid="stSidebar"] { border-right: 1px solid var(--line); }
.side-title { font-size: 0.78rem; font-weight: 700; color: var(--warmgray); letter-spacing: 0.12em;
  margin: 0.6rem 0 0.4rem; }
.budget { background: var(--paper); border: 1px solid var(--line); border-radius: 18px;
  padding: 1rem 1.1rem 1.05rem; box-shadow: var(--shadow); margin-bottom: 0.6rem; }
.budget .label { font-size: 0.8rem; color: var(--text-2); }
.budget .amount { font-size: 1.85rem; font-weight: 700; color: var(--text); letter-spacing: -0.02em;
  margin: 0.1rem 0 0.7rem; }
.budget .amount small { font-size: 0.95rem; font-weight: 500; margin-left: 0.15rem; }
.budget.over .amount, .budget.over .label { color: var(--stop); }
.budget .bar { background: var(--beige); border-radius: 999px; height: 8px; overflow: hidden; }
.budget .fill { background: var(--rose); height: 100%; border-radius: 999px; }
.budget.over .fill { background: var(--stop); }
.budget .rows { display: flex; justify-content: space-between; margin-top: 0.65rem;
  font-size: 0.8rem; color: var(--text-2); }
.budget .rows b { display: block; font-size: 0.95rem; color: var(--text); font-weight: 600; }
.budget .rows div:last-child { text-align: right; }
.budget .warn { margin-top: 0.7rem; font-size: 0.82rem; color: var(--stop); background: var(--stop-bg);
  border-radius: 10px; padding: 0.4rem 0.6rem; }

/* 살까 말까? — 상품 캡처 카드 */
.st-key-capture_card { background: var(--paper); border: 1px solid var(--line); border-radius: 22px;
  padding: 1.5rem 1.6rem 1.4rem; box-shadow: var(--shadow); margin: 0.6rem 0 0.4rem; }
.upload-head { display: flex; gap: 0.9rem; align-items: center; }
.upload-head .icon { width: 48px; height: 48px; border-radius: 14px; background: var(--rose-soft);
  display: flex; align-items: center; justify-content: center; flex: none; }
.upload-head .title { font-size: 1.15rem; font-weight: 700; color: var(--text); }
.upload-head .sub { font-size: 0.85rem; color: var(--text-2); margin-top: 0.15rem; }
.st-key-capture_card [data-testid="stFileUploaderDropzone"] { background: var(--rose-wash);
  border: 1.5px dashed var(--rose-line); border-radius: 16px; min-height: 120px; }
.preview { display: flex; flex-wrap: wrap; gap: 0.6rem; margin: 0.2rem 0 0.4rem; }
.preview .shot { width: 92px; height: 92px; border-radius: 12px; overflow: hidden; background: var(--beige-2);
  border: 1px solid var(--line); display: flex; align-items: center; justify-content: center; }
.preview .shot img { width: 100%; height: 100%; object-fit: cover; }
.preview .shot span { font-size: 0.7rem; color: var(--text-2); padding: 0.3rem; word-break: break-all; }
.preview-note { font-size: 0.8rem; color: var(--ok); margin-bottom: 0.3rem; }
.card-sub { font-size: 0.9rem; font-weight: 600; color: var(--text); margin: 0.9rem 0 -0.2rem;
  padding-top: 0.9rem; border-top: 1px solid var(--line); }
.card-sub span { font-weight: 400; color: var(--warmgray); font-size: 0.8rem; margin-left: 0.4rem; }

/* 결과 */
.steps { color: var(--warmgray); font-size: 0.82rem; margin: 1.2rem 0 -0.2rem; }
.card { border-radius: 22px; padding: 1.4rem 1.6rem; margin: 0.7rem 0 0.9rem; box-shadow: var(--shadow); }
.card.stop  { background: var(--stop-bg);  border: 1px solid var(--stop-line); }
.card.think { background: var(--think-bg); border: 1px solid var(--think-line); }
.card.ok    { background: var(--ok-bg);    border: 1px solid var(--ok-line); }
.card.ask   { background: var(--ask-bg);   border: 1px solid var(--ask-line); }
.card .verdict { font-size: 1.75rem; font-weight: 700; color: var(--text); letter-spacing: -0.02em; }
.card .reason  { font-size: 1.02rem; color: var(--text-2); margin-top: 0.45rem; line-height: 1.6; }
.evi { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0.8rem; margin-bottom: 1rem; }
@media (max-width: 640px) { .evi { grid-template-columns: 1fr; } }
.evi .cell { background: var(--paper); border: 1px solid var(--line); border-radius: 18px; padding: 1rem 1.15rem; }
.evi .k { font-size: 0.76rem; font-weight: 700; color: var(--warmgray); letter-spacing: 0.08em; margin-bottom: 0.55rem; }
.evi .big { font-size: 1.45rem; font-weight: 700; color: var(--text); letter-spacing: -0.02em; }
.evi .big.over { color: var(--stop); }
.evi .none { font-size: 1rem; font-weight: 600; color: var(--text-2); }
.evi .sub { font-size: 0.84rem; color: var(--text-2); margin-top: 0.3rem; line-height: 1.5; }
.evi .sim { display: flex; gap: 0.7rem; align-items: center; margin: 0.45rem 0; }
.evi .sim .t { font-size: 0.88rem; color: var(--text); line-height: 1.4; }
.evi .sim .t small { display: block; color: var(--warmgray); font-size: 0.76rem; }
.evi .line { font-size: 0.86rem; color: var(--text); padding: 0.3rem 0; border-bottom: 1px dashed var(--line); }
.evi .line:last-child { border-bottom: none; }
.evi .line b { color: var(--rose-dark); font-weight: 600; margin-right: 0.3rem; }
.evi .line.gone { color: var(--warmgray); }
.evi .row { display: flex; justify-content: space-between; font-size: 0.86rem; color: var(--text-2); padding: 0.15rem 0; }
.evi .row b { color: var(--text); font-weight: 600; }
.ph { width: 54px; height: 54px; border-radius: 12px; background: var(--beige-2); border: 1px solid var(--line);
  display: flex; align-items: center; justify-content: center; overflow: hidden; flex: none; }
.ph img { width: 100%; height: 100%; object-fit: contain; }
.ph .emo { font-size: 1.6rem; }

/* 내 옷장 */
.closet-head { display: flex; align-items: baseline; justify-content: space-between; margin: 0.8rem 0 0.4rem; }
.closet-head .eyebrow { font-size: 0.78rem; color: var(--warmgray); letter-spacing: 0.08em; font-weight: 700; }
.closet-head .count { font-size: 1.35rem; color: var(--text); margin-top: 0.1rem; }
.closet-head .count b { color: var(--rose-dark); }
.closet-head .shown { font-size: 0.85rem; color: var(--text-2); }
.sec-title { font-size: 1.02rem; font-weight: 700; color: var(--text); margin: 1.4rem 0 0.7rem;
  padding-bottom: 0.45rem; border-bottom: 1px solid var(--line); }
.sec-title span { color: var(--warmgray); font-weight: 500; font-size: 0.85rem; margin-left: 0.35rem; }
[class*="st-key-item_"] { background: var(--paper); border: 1px solid var(--line); border-radius: 18px;
  padding: 0.65rem 0.65rem 0.8rem; box-shadow: var(--shadow); gap: 0.45rem;
  height: auto !important; overflow: visible !important; }
/* 카드 안 내용물(사진·칩·버튼)이 줄어들어 겹치거나 잘리지 않게: 높이는 내용만큼, 줄이지 않기 */
[class*="st-key-item_"] > div, [class*="st-key-item_"] [data-testid="stElementContainer"],
[class*="st-key-item_"] [data-testid="stMarkdown"], [class*="st-key-item_"] [data-testid="stMarkdownContainer"] {
  flex-shrink: 0 !important; height: auto !important; min-height: auto; overflow: visible !important; }
/* 같은 줄 카드끼리 높이를 맞추지 않음 (각자 내용만큼) */
.st-key-closet_grid [data-testid="stHorizontalBlock"] { align-items: flex-start; }
.st-key-closet_grid [data-testid="stColumn"] { height: auto; }
.item .ph { width: 100%; height: auto; aspect-ratio: 1 / 1; border-radius: 14px; border: none; }
.item .ph .emo { font-size: 2.6rem; }
.item .no { font-size: 0.74rem; color: var(--warmgray); margin-top: 0.6rem; }
.item .name { font-size: 0.95rem; font-weight: 600; color: var(--text); margin: 0.1rem 0 0.45rem; line-height: 1.35; }
.chips { display: flex; flex-wrap: wrap; row-gap: 0.35rem; column-gap: 0.3rem; }
.chip { display: inline-block; font-size: 0.72rem; line-height: 1.45; padding: 0.12rem 0.55rem;
  border-radius: 999px; background: var(--beige); color: var(--text-2); white-space: nowrap; }
.item { padding-bottom: 0.2rem; }
[class*="st-key-item_"] [data-testid="stPopover"] { margin-top: 0.2rem; }
.chip.rose { background: var(--rose-soft); color: var(--rose-dark); }
[class*="st-key-item_"] [data-testid="stPopover"] button { padding: 0.15rem 0.5rem; min-height: 0; }
[class*="st-key-item_"] [data-testid="stPopover"] button p { font-size: 0.8rem; }

/* 판정 기록 */
.realuse { background: var(--paper); border: 1px solid var(--line); border-radius: 18px; padding: 0.9rem 1.1rem;
  margin: 0.8rem 0; }
.realuse .top { display: flex; justify-content: space-between; font-size: 0.88rem; color: var(--text-2); }
.realuse .top b { color: var(--text); font-size: 1.05rem; }
.realuse .bar { background: var(--beige); border-radius: 999px; height: 8px; overflow: hidden; margin-top: 0.55rem; }
.realuse .fill { background: var(--rose); height: 100%; border-radius: 999px; }
[class*="st-key-rec_"] { background: var(--paper); border: 1px solid var(--line); border-radius: 18px;
  padding: 1rem 1.1rem 0.8rem; box-shadow: var(--shadow); margin-bottom: 0.3rem; }
.rec { display: flex; gap: 0.9rem; align-items: flex-start; }
.rec .emo-box { width: 58px; height: 58px; border-radius: 14px; background: var(--beige-2); border: 1px solid var(--line);
  display: flex; align-items: center; justify-content: center; font-size: 1.7rem; flex: none; }
.rec .body { flex: 1; min-width: 0; }
.rec .top { display: flex; justify-content: space-between; gap: 0.6rem; align-items: center; }
.rec .when { font-size: 0.76rem; color: var(--warmgray); }
.rec .name { font-size: 0.98rem; font-weight: 600; color: var(--text); margin: 0.15rem 0 0.25rem;
  overflow-wrap: anywhere; }
.rec .reason { font-size: 0.88rem; color: var(--text-2); line-height: 1.55; }
.rec .meta { font-size: 0.76rem; color: var(--warmgray); margin-top: 0.35rem; }
.badge { display: inline-block; border-radius: 999px; padding: 0.15rem 0.7rem; font-size: 0.78rem;
  font-weight: 700; white-space: nowrap; border: 1px solid transparent; }
.badge.ok    { background: var(--ok-bg);    color: var(--ok);    border-color: var(--ok-line); }
.badge.think { background: var(--think-bg); color: var(--think); border-color: var(--think-line); }
.badge.stop  { background: var(--stop-bg);  color: var(--stop);  border-color: var(--stop-line); }
.badge.ask   { background: var(--ask-bg);   color: var(--ask);   border-color: var(--ask-line); }
</style>
"""

# 상단 로고
BRAND = """
<div class='brand'>
  <div class='logo'>Closet To Me</div>
  <div class='ko'>클로젯투미</div>
  <div class='tagline'>결제하기 전, 내 옷장을 먼저 확인해 보세요.</div>
</div>
"""

# 상품 캡처 카드의 머리 (선으로 그린 쇼핑백 아이콘, SVG = 글자로 적는 그림)
UPLOAD_HEAD = """
<div class='upload-head'>
  <div class='icon'><svg width='24' height='24' viewBox='0 0 24 24' fill='none' stroke='#B65873'
    stroke-width='1.6' stroke-linecap='round' stroke-linejoin='round'><path d='M5 8h14l-1 12H6L5 8z'/>
    <path d='M9 8V6a3 3 0 0 1 6 0v2'/></svg></div>
  <div><div class='title'>쇼핑몰 상품 캡처를 올려주세요</div>
  <div class='sub'>장바구니에 담은 상품 화면 · 여러 장 가능 · 캡처는 저장하지 않아요</div></div>
</div>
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


def removed_items(result) -> list[str]:
    """세부 비교에서 '다른 옷'으로 뺀 내 옷 번호들. 비교를 안 했으면 빈 목록.

    세부 비교 결과는 다음 단계의 관찰에 "37번: 큰 차이 2개 [...] → 다른 옷 → 뺌 / …"처럼 적혀 있습니다.
    """
    removed = []
    for step in result.log:
        for line in step.observation.split(" / "):  # 옷 한 벌마다 " / "로 나뉘어 있음
            found = re.match(r"(\d+)번: 큰 차이 \d+개.*→ 다른 옷 → 뺌", line)
            if found:
                removed.append(found.group(1))
    return removed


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
        removed = removed_items(result)
        # 비교해서 뺀 옷은 '비슷한 옷'이라고 부르지 않고 '비교했지만 다른 옷'이라고 구분합니다.
        looked = (f"{', '.join(i + '번' for i in removed)} 옷과 비교했지만 다른 옷이고"
                  if removed else "옷장에 비슷한 옷이 없고")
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
    s.setdefault("start_requested", False)   # "내 옷장과 비교하기"를 눌렀는지 (표 쪽에서 판정 시작)
    s.setdefault("my_inputs", (None, None))  # 버튼을 누른 순간의 (내 가격, 내 소재)
    s.setdefault("new_tags", {})             # [+ 옷 추가]에서 사진으로 읽은 태그
    s.setdefault("new_ver", 0)               # 옷 추가 입력칸을 새로 채울 때 올림
    s.setdefault("new_ver_photo", 0)         # 옷 추가 사진 칸을 비울 때 올림
    s.setdefault("closet_notice", None)      # 내 옷장 탭 안내 한 줄
    s.setdefault("cutouts", {})              # 원본 지문 → (누끼 결과, 점검). 원본 자체는 두지 않음
    return s


def budget_card(monthly: int, spent: int) -> str:
    """사이드바 예산 카드(HTML). 남은 예산을 가장 크게, 넘었으면 경고 색."""
    remaining = monthly - spent
    over = remaining < 0
    ratio = min(spent / monthly, 1.0) if monthly else 1.0  # 막대 길이: 쓴 돈 / 한 달 예산
    label = "예산 초과" if over else "남은 예산"
    amount = f"{abs(remaining):,}<small>원</small>"
    warn = (f"<div class='warn'>이번 달 예산을 {won(-remaining)} 넘었어요.</div>" if over else "")
    return (f"<div class='budget{' over' if over else ''}'>"
            f"<div class='label'>{label}</div><div class='amount'>{amount}</div>"
            f"<div class='bar'><div class='fill' style='width:{ratio * 100:.0f}%'></div></div>"
            f"<div class='rows'><div>쓴 돈<b>{won(spent)}</b></div><div>전체 예산<b>{won(monthly)}</b></div></div>"
            f"{warn}</div>")


def sidebar(s):
    """옷장 선택과 예산. (옷장, 예산 dict, 옷장 이름)을 돌려줍니다."""
    st.sidebar.markdown("<div class='side-title'>옷장</div>", unsafe_allow_html=True)
    closet_name = st.sidebar.radio("옷장", list(CLOSETS), key="closet_choice", label_visibility="collapsed")
    path = CLOSETS[closet_name]
    if not path.exists():
        st.sidebar.error(f"{path.name} 파일이 없어요. 먼저 만들어 주세요.")
        st.stop()
    closet = load_closet(path)
    st.sidebar.caption(f"등록된 옷 {len(closet)}벌")

    st.sidebar.markdown("<div class='side-title'>이번 달 예산</div>", unsafe_allow_html=True)
    card = st.sidebar.empty()  # empty: 자리만 먼저 잡아 두고, 아래 입력칸 값을 읽은 뒤 카드를 그림
    test_budget = load_json(TEST_BUDGET, {"monthly_budget": 0, "spent": 0})
    fixed = closet_name == TEST_CLOSET  # 테스트 옷장은 채점과 같은 예산으로 고정
    # 내 옷장 예산은 파일에서 불러옵니다. 파일이 없으면 테스트 예산 값으로 시작.
    # 처음 연 순간의 값을 기억해 두고 칸의 시작값으로 씁니다. (저장할 때마다 시작값이 바뀌지 않게)
    s.setdefault("my_budget_start", load_json(MY_BUDGET, test_budget))
    if fixed:
        monthly, spent = int(test_budget["monthly_budget"]), int(test_budget["spent"])
        st.sidebar.caption("테스트 옷장은 data/test_budget.json 예산으로 고정이에요.")
    else:
        start = s.my_budget_start
        with st.sidebar.expander("예산 고치기"):
            monthly = int(st.number_input("한 달 예산 (원)", min_value=0, step=10000,
                                          value=int(start["monthly_budget"]), key="monthly"))
            spent = int(st.number_input("이번 달 쓴 돈 (원)", min_value=0, step=10000,
                                        value=int(start["spent"]), key="spent"))
        mine = {"monthly_budget": monthly, "spent": spent}
        if load_json(MY_BUDGET, None) != mine:
            # 파일과 다르면(값을 바꿨거나 파일이 아직 없으면) 저장 → 다음에 열 때 이 값으로 시작
            save_json(MY_BUDGET, mine)
        st.sidebar.caption(f"내 예산은 data/{MY_BUDGET.name}에 저장돼요.")
    card.markdown(budget_card(monthly, spent), unsafe_allow_html=True)
    used = s.extractor.calls_used if s.extractor else 0
    st.sidebar.caption(f"캡처 읽기(Gemini): 이번에 {used}/{MAX_CALLS_PER_RUN}번 썼어요.")
    return closet, {"monthly_budget": monthly, "spent": spent, "remaining": monthly - spent}, closet_name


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


@st.cache_data(show_spinner=False, max_entries=50)  # 같은 캡처는 미리보기를 다시 만들지 않음 (메모리에만 둠)
def capture_preview(raw: bytes) -> str | None:
    """올린 캡처 → 작은 미리보기(글자로 바꾼 그림, base64). 이미지가 아니면 None. 디스크에 저장하지 않음."""
    from PIL import Image, UnidentifiedImageError
    import pillow_heif
    pillow_heif.register_heif_opener()  # HEIC도 열 수 있게
    try:
        image = Image.open(BytesIO(raw))
        image.thumbnail((240, 240))  # thumbnail: 비율을 지키며 작게 줄이기
        out = BytesIO()
        image.convert("RGB").save(out, format="JPEG", quality=80)
    except (UnidentifiedImageError, OSError):
        return None
    return base64.b64encode(out.getvalue()).decode()


def preview_html(files) -> str:
    """올린 캡처들의 미리보기 줄 (HTML)"""
    shots = []
    for f in files:
        data = capture_preview(f.getvalue())
        if data:
            shots.append(f"<div class='shot'><img src='data:image/jpeg;base64,{data}' alt=''></div>")
        else:
            shots.append(f"<div class='shot'><span>{html.escape(f.name)}</span></div>")
    return (f"<div class='preview-note'>캡처 {len(files)}장을 올렸어요</div>"
            f"<div class='preview'>{''.join(shots)}</div>")


def first_screen(s) -> None:
    """첫 화면: 상품 캡처 카드(올리기 + 미리보기 + 가격·소재) + "내 옷장과 비교하기" 버튼"""
    # key를 준 칸은 CSS에서 .st-key-capture_card 로 찾아 카드 모양을 입힙니다.
    # 내 옷 사진을 올리는 곳(내 옷장 탭)과 헷갈리지 않게 이 카드에만 쇼핑백 아이콘과 분홍 점선을 씁니다.
    with st.container(key="capture_card"):
        st.markdown(UPLOAD_HEAD, unsafe_allow_html=True)
        files = st.file_uploader("상품 캡처 (여러 장)", accept_multiple_files=True,
                                 key=f"uploads_{s.upload_ver}", label_visibility="collapsed")
        if files:
            st.markdown(preview_html(files), unsafe_allow_html=True)

        st.markdown("<div class='card-sub'>알고 있으면 적어 주세요"
                    "<span>안 적어도 캡처에서 읽어요 · 적으면 질문이 줄어요</span></div>",
                    unsafe_allow_html=True)
        left, right = st.columns(2)
        price_text = left.text_input("가격 (원)", placeholder="예: 53,770", key="my_price")
        material = right.text_input("소재", placeholder="예: 면 100%", key="my_material")
        my_price = to_price(price_text)
        if price_text.strip() and my_price is None:
            st.warning("가격은 숫자로 적어 주세요.")
        clicked = st.button("내 옷장과 비교하기", type="primary", width="stretch", key="go")

    if clicked:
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
        st.chat_message("assistant", avatar=":material/checkroom:").write(qa["question"])
        st.chat_message("user", avatar=":material/shopping_bag:").write(qa["answer"])

    # 쿠폰가 질문 (앱이 먼저 묻는 것)
    remaining = budget["remaining"]
    if run["coupon"] is None and coupon_needed(tags["list_price"], tags["lowest_price"], remaining):
        question = (f"정가 {won(tags['list_price'])}은 남은 예산 {won(remaining)}보다 많아요. "
                    f"쿠폰가 {won(tags['lowest_price'])}으로 살 건가요?")
        with st.chat_message("assistant", avatar=":material/checkroom:"):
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
    with st.chat_message("assistant", avatar=":material/checkroom:"):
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


# 세부 비교 결과 한 줄 모양: "30번: 큰 차이 1개 [소재(면 vs 나일론)] → 비슷하지만 다름, 색은 …"
COMPARE_LINE = re.compile(r"(\d+)번: 큰 차이 (\d+)개(?: \[(.*?)\])? → (거의 같음|비슷하지만 다름|다른 옷)")


def compare_results(result) -> dict:
    """결정 기록에서 세부 비교 결과만 꺼냅니다. 번호 → (큰 차이 개수, 차이 글자, 결론). 비교 안 했으면 빈 dict."""
    found = {}
    for step in result.log:
        for line in step.observation.split(" / "):
            m = COMPARE_LINE.match(line)
            if m:
                found[m.group(1)] = (int(m.group(2)), m.group(3) or "", m.group(4))
    return found


def evidence_html(result, closet, price, budget: dict, show_photos: bool) -> str:
    """결과 카드 아래 근거 칸 4개: 비슷한 옷 / 다른 점 / 코디 조합 수 / 예산.

    모두 결정 기록(result.log)과 예산에 실제로 있는 것만 씁니다. 기록에 없으면 "하지 않았어요"라고 씁니다.
    """
    esc = html.escape
    by_id = {c.id: c for c in closet}
    compared = compare_results(result)
    removed = removed_items(result)
    searched = next((step for step in result.log[1:]  # '찾기' 결과는 다음 단계의 관찰에 적혀 있음
                     if "후보" in step.observation or "비슷한 옷 없음" in step.observation), None)

    # 1) 비슷한 옷 (사진과 함께, 최대 3벌)
    top = result.evidence_items[:3]
    if top:
        rows = []
        for i in top:
            c = by_id.get(i)
            if c is None:
                continue
            note = compared.get(i, (None, "", ""))[2]
            rows.append(f"<div class='sim'>{photo_html(c, show_photos)}<div class='t'>{esc(describe_item(c))}"
                        f"{f'<small>{esc(note)}</small>' if note else ''}</div></div>")
        more = len(result.evidence_items) - len(top)
        if more > 0:
            rows.append(f"<div class='sub'>그 밖에 비슷한 옷 {more}벌</div>")
        similar = "".join(rows)
    elif removed:
        names = ", ".join(describe_item(by_id[i]) for i in removed if i in by_id)
        similar = f"<div class='none'>비슷한 옷 없음</div><div class='sub'>비교했지만 다른 옷: {esc(names)}</div>"
    elif searched:
        similar = f"<div class='none'>비슷한 옷 없음</div><div class='sub'>{esc(searched.observation)}</div>"
    else:
        similar = "<div class='none'>찾아보지 않았어요</div><div class='sub'>이번 판정에서는 옷장을 찾기 전에 결론이 났어요.</div>"

    # 2) 다른 점 (큰 차이). 남긴 옷 먼저, 뺀 옷은 흐리게
    if compared:
        order = list(result.evidence_items) + [i for i in compared if i not in result.evidence_items]
        lines = []
        for i in order[:5]:
            if i not in compared:
                continue
            count, diffs, verdict = compared[i]
            text = diffs if count else "큰 차이 없음"
            gone = verdict == "다른 옷"
            lines.append(f"<div class='line{' gone' if gone else ''}'><b>{i}번</b>{esc(text)}"
                         f"{' → 다른 옷' if gone else ''}</div>")
        if len(order) > 5:
            lines.append(f"<div class='sub'>외 {len(order) - 5}벌</div>")
        differences = "".join(lines)
    else:
        differences = ("<div class='none'>비교하지 않았어요</div>"
                       "<div class='sub'>같은 종류의 옷이 있을 때만 소재·무늬·디테일을 비교해요.</div>")

    # 3) 코디 조합 수
    outfit = next((step.observation for step in result.log if re.search(r"\d+가지 조합", step.observation)), None)
    if outfit:
        count = re.search(r"(\d+)가지 조합", outfit).group(1)
        basis = outfit.split(" → ")[0]  # 예: "상의이므로 하의와 짝지음, 계절 가을·봄 기준"
        outfits = f"<div class='big'>{count}가지</div><div class='sub'>{esc(basis)}</div>"
    else:
        outfits = ("<div class='none'>세지 않았어요</div>"
                   "<div class='sub'>옷장에 비슷한 옷이 없을 때만 코디 조합을 세요.</div>")

    # 4) 예산
    remaining = budget["remaining"]
    left = remaining - price if price is not None else None
    if left is None:
        money_big = "<div class='none'>가격 모름</div>"
    elif left >= 0:
        money_big = f"<div class='big'>{won(left)}</div><div class='sub'>사면 남는 예산</div>"
    else:
        money_big = f"<div class='big over'>{won(-left)} 부족</div><div class='sub'>사면 예산을 넘어요</div>"
    money = (f"{money_big}<div style='margin-top:.55rem'>"
             f"<div class='row'><span>가격</span><b>{won(price)}</b></div>"
             f"<div class='row'><span>지금 남은 예산</span><b>{won(remaining)}</b></div></div>")

    cells = [("비슷한 옷", similar), ("다른 점 (큰 차이)", differences),
             ("코디 조합 수", outfits), ("예산", money)]
    return "<div class='evi'>" + "".join(
        f"<div class='cell'><div class='k'>{k}</div>{v}</div>" for k, v in cells) + "</div>"


def result_card(result, closet, price, budget: dict, show_photos: bool = False) -> list[str]:
    """결과 카드(판정 + 이유 한 문장) + 근거 칸. 근거 옷 번호(최대 3벌)를 돌려줌."""
    title, tone = CARDS.get(result.verdict, CARDS["질문 필요"])
    sentence = reason_sentence(result, closet, price, budget["remaining"])
    st.markdown(
        f"<div class='card {tone}'><div class='verdict'>{title}</div>"
        f"<div class='reason'>{html.escape(sentence)}</div></div>",  # escape: 글자 속 <, > 를 안전하게
        unsafe_allow_html=True)
    st.markdown(evidence_html(result, closet, price, budget, show_photos), unsafe_allow_html=True)
    return result.evidence_items[:3]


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

    if s.start_requested:  # "내 옷장과 비교하기"를 눌렀음 → 내 가격·소재를 덮어쓰고 시작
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


def save_record(s, result, price, top, budget: dict, closet_name: str, closet) -> None:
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
        "reason": reason_sentence(result, closet, price, budget["remaining"]),
        "evidence_items": top,
        "all_evidence_items": result.evidence_items,
        "log": [{"observation": x.observation, "action": x.action, "reason": x.reason} for x in result.log],
    })
    run["saved"] = True


# ─────────────────────────────────────────────
# 3. 단계 한 줄, 옷 사진·이모지
# ─────────────────────────────────────────────
def steps_line(result, n_questions: int) -> str:
    """결정 기록 → 짧은 한 줄. 예: "예산 ✓ → 비슷한 옷 1벌 → 세부 비교 → 판정"
    세부 비교에서 모두 뺐으면 "비교했지만 다른 옷 1벌"로 씁니다. (비슷한 옷이라고 부르지 않음)

    각 행동의 결과는 '다음 단계의 관찰'에 적혀 있으므로 하나씩 밀어서 짝지어 읽습니다.
    질문이 있었으면 처음 질문한 자리에 "질문 N번"을 넣습니다. (쿠폰 질문은 맨 앞)
    """
    parts, asked_at = [], None
    removed = removed_items(result)
    after = [step.observation for step in result.log[1:]] + [""]
    for step, seen in zip(result.log, after):
        if step.action == "예산 확인":
            parts.append("예산 ✓" if "예산 안" in seen else "예산 초과")
        elif step.action == "옷장에서 비슷한 옷 찾기":
            count = len(re.findall(r"\d+번\(", seen)) if "후보" in seen else 0
            gone = len(removed)  # 세부 비교에서 뺀 옷 수
            if gone and gone == count:    # 전부 뺌 → 비슷한 옷이라고 부르지 않음
                parts.append(f"비교했지만 다른 옷 {gone}벌")
            elif gone:                    # 일부만 뺌
                parts.append(f"비슷한 옷 {count - gone}벌 (다른 옷 {gone}벌 뺌)")
            else:
                parts.append(f"비슷한 옷 {count}벌")
        elif step.action == "세부 비교":
            parts.append("세부 비교")
        elif step.action == "나에게 질문" and asked_at is None:
            asked_at = len(parts)
        elif step.action == "내 옷과 코디 조합 세기":
            found = re.search(r"(\d+)가지 조합", seen)
            parts.append(f"코디 {found.group(1)}가지" if found else "코디 조합")
        elif step.action == "판정 내리기":
            parts.append("판정")
    if n_questions:
        parts.insert(asked_at if asked_at is not None else 0, f"질문 {n_questions}번")
    return " → ".join(parts)


def item_emoji(category, subtype) -> str:
    """사진이 없을 때 보여 줄 종류별 이모지"""
    text = subtype or ""
    if any(w in text for w in ("스커트", "원피스")):
        return "👗"
    if category == "아우터":  # 🧥는 대분류가 아우터인 옷에만. 후드집업·플리스 집업 같은 상의는 아래 상의 이모지
        return "🧥"
    if category == "하의" or any(w in text for w in ("바지", "팬츠", "청바지")):
        return "👖"
    if any(w in text for w in ("니트", "가디건", "스웨터")):
        return "🧶"
    return "👕"


def image_path(item_id: str) -> Path:
    return CLOSET_IMAGES / f"{item_id}.png"


@st.cache_data(show_spinner=False, max_entries=300)
def photo_data(path: str, changed: float) -> str:
    """누끼 사진 → 작은 그림(base64 WEBP, 투명 배경 유지). changed(수정 시각)가 바뀌면 새로 만듦."""
    from PIL import Image
    image = Image.open(path)
    image.thumbnail((360, 360))
    out = BytesIO()
    image.convert("RGBA").save(out, format="WEBP", quality=85)
    return base64.b64encode(out.getvalue()).decode()


def photo_html(item, show_photo: bool) -> str:
    """옷 사진 칸(HTML). 누끼 사진이 있으면 사진, 없으면 종류별 이모지. (사진은 내 옷장에서만 보여 줌)"""
    path = image_path(item.id)
    if show_photo and path.exists():
        data = photo_data(str(path), path.stat().st_mtime)
        return f"<div class='ph'><img src='data:image/webp;base64,{data}' alt=''></div>"
    return f"<div class='ph'><span class='emo'>{item_emoji(item.category, item.subtype)}</span></div>"


def save_item_image(item_id: str, raw: bytes) -> bool:
    """올린 누끼 사진을 data/closet_images/번호.png 로 저장. (투명 배경 유지) 이미지가 아니면 False"""
    from PIL import Image, UnidentifiedImageError
    import pillow_heif
    pillow_heif.register_heif_opener()  # HEIC도 열 수 있게
    try:
        image = Image.open(BytesIO(raw))
        image.load()
    except (UnidentifiedImageError, OSError):
        return False
    CLOSET_IMAGES.mkdir(parents=True, exist_ok=True)  # 폴더가 없으면 만들기
    image.convert("RGBA").save(image_path(item_id), format="PNG")
    return True


def next_id(closet) -> str:
    """새 옷 번호: 지금 가장 큰 번호 + 1. 예: "29" 다음은 "30" """
    numbers = [int(c.id) for c in closet if str(c.id).isdigit()]
    return f"{(max(numbers) + 1) if numbers else 0:02d}"  # :02d → 두 자리 (예: 05)


# ─────────────────────────────────────────────
# 4. 내 옷장 탭
# ─────────────────────────────────────────────
def item_form(prefix: str, item: dict) -> dict | None:
    """옷 태그 입력칸 묶음 (st.form 안에서 부름). 값 dict를 돌려줍니다."""
    category = st.selectbox("대분류", CATEGORIES, key=f"{prefix}_cat",
                            index=CATEGORIES.index(item["category"]) if item.get("category") in CATEGORIES else None,
                            placeholder="골라 주세요")
    subtype = st.text_input("세부 종류", value=item.get("subtype") or "", key=f"{prefix}_sub")
    color = st.text_input("색", value=item.get("color") or "", key=f"{prefix}_color")
    seasons = st.multiselect("계절", SEASONS, default=[x for x in item.get("seasons") or [] if x in SEASONS],
                             key=f"{prefix}_seasons", placeholder="골라 주세요")
    material = st.text_input("소재", value=item.get("material") or "", key=f"{prefix}_mat")
    details = st.text_input("디테일", value=item.get("details") or "", key=f"{prefix}_det")
    wear_now = item.get("wear_frequency")
    options = WEAR_OPTIONS + ([wear_now] if wear_now and wear_now not in WEAR_OPTIONS else [])
    wear = st.selectbox("착용 빈도 (직접 골라 주세요)", options, key=f"{prefix}_wear",
                        index=options.index(wear_now) if wear_now in options else None, placeholder="골라 주세요")
    return {"category": category, "subtype": subtype.strip() or None, "color": color.strip() or None,
            "seasons": seasons, "material": material.strip() or None, "details": details.strip() or None,
            "wear_frequency": wear}


def local_cutout(s, file):
    """올린 옷 사진 → 내 컴퓨터에서 누끼 따기 (rembg). (누끼 PNG 바이트, 점검 결과) 또는 None.

    원본은 올리기 칸의 메모리에서만 쓰고 저장하지 않습니다. 같은 사진을 다시 따지 않게
    '원본의 지문(해시) → 누끼 결과'만 화면 기억 칸에 둡니다.
    """
    import hashlib
    from closet import cutout
    raw = file.getvalue()
    key = hashlib.sha256(raw).hexdigest()
    if key not in s.cutouts:
        if not cutout.is_available():
            st.error("배경 제거 도구(rembg)가 설치되어 있지 않아요. `pip install -r requirements.txt`")
            return None
        with st.spinner("내 컴퓨터에서 배경을 지우고 있어요… (사진은 밖으로 나가지 않아요)"):
            png, check = cutout.cut_out(raw)
        if png is None:
            st.error("이미지가 아니라서 배경을 지울 수 없어요.")
            return None
        s.cutouts[key] = (png, check)
    return s.cutouts[key]


def show_cutout(png: bytes, check: dict) -> None:
    """누끼 결과만 보여 줍니다. (원본은 보여 주지 않음)"""
    st.image(png, width=160, caption="배경을 지운 사진")
    if check.get("suspect"):
        st.warning(f"옷이 흐리게 지워졌을 수 있어요 (반투명 {check['faded']:.0%}). "
                   "벽과 색이 다른 곳에서 다시 찍으면 좋아져요.")


def read_clothing(s, png: bytes) -> None:
    """[태그 뽑기]: 누끼 결과 한 장 → Gemini로 옷 태그 읽기. 캐시에 있으면 부르지 않음."""
    capture = capture_from_bytes("누끼.png", png)  # 원본이 아니라 누끼 결과만 보냄
    if capture is None:
        st.error("이미지가 아니라서 읽을 수 없어요.")
        return
    cache = load_json(CACHE_FILE, {})
    key = clothing_cache_key(capture)
    if key in cache:
        result = cache[key]["result"]
    else:
        try:
            if s.extractor is None:
                s.extractor = ProductExtractor()  # 상품 읽기와 같은 호출 횟수를 함께 셈
            with st.spinner("옷 사진을 읽고 있어요…"):
                result = s.extractor.extract_clothing(capture)
        except (RateLimitStop, ApiCallFailed, CallLimitReached) as e:
            st.error(f"읽다가 멈췄어요. 다시 시도하지 않아요. 직접 적어 주세요.\n\n{e}")
            return
        except (RuntimeError, ImportError) as e:
            st.error(f"사진을 읽을 수 없어요. 직접 적어 주세요.\n\n{e}")
            return
        cache[key] = {"product_id": None, "source": "옷 사진", "model": MODEL,
                      "prompt_version": CLOTHING_PROMPT_VERSION, "result": result}
        save_json(CACHE_FILE, cache)
    s.new_tags, s.new_ver = result, s.new_ver + 1  # 입력칸을 읽은 값으로 새로 채움
    s.closet_notice = "사진에서 읽었어요. 틀린 칸을 고치고, 계절·착용 빈도를 골라 주세요."


def add_item_box(s, closet, path: Path) -> None:
    """[+ 옷 추가]: 누끼 사진 → [태그 뽑기](선택) → 확인·수정 → [옷장에 추가]"""
    with st.expander("➕ 옷 추가"):
        st.caption("옷 사진을 올리면 내 컴퓨터에서 먼저 배경을 지워요. 원본은 저장하지 않아요. "
                   "[태그 뽑기]를 누를 때만 배경을 지운 사진 한 장을 Gemini로 보내요.")
        photo = st.file_uploader("옷 사진", key=f"new_photo_{s.new_ver_photo}")
        cut = local_cutout(s, photo) if photo is not None else None
        if cut:
            show_cutout(*cut)  # *cut: (사진, 점검)을 풀어서 두 칸에 넣기
        if st.button("태그 뽑기", disabled=cut is None, key="new_extract"):
            read_clothing(s, cut[0])
        with st.form(f"new_item_{s.new_ver}"):  # form: 칸을 다 채우고 버튼을 누를 때 한 번에 보냄
            values = item_form(f"new{s.new_ver}", s.new_tags)
            added = st.form_submit_button("옷장에 추가", type="primary")
        if added:
            if not values["subtype"]:
                st.warning("세부 종류는 적어 주세요.")
                return
            new = ClothingItem(id=next_id(closet), **values)  # **values: dict의 칸을 하나씩 넣기
            if cut and not save_item_image(new.id, cut[0]):  # 누끼 결과만 저장
                st.warning("사진을 저장하지 못했어요.")
            save_closet(closet + [new], path)
            s.new_tags, s.new_ver, s.new_ver_photo = {}, s.new_ver + 1, s.new_ver_photo + 1
            s.closet_notice = f"{new.id}번으로 옷장에 넣었어요."
            st.rerun()


def item_chips(item) -> str:
    """옷 태그 → 작은 칩들 (HTML). 빈칸은 'OO 모름'으로 보여 줌 (추측해서 채우지 않음)"""
    chips = [item.color or "색 모름",
             "·".join(item.seasons) if item.seasons else "계절 모름",
             item.material or "소재 모름"]
    html_chips = [f"<span class='chip'>{html.escape(c)}</span>" for c in chips]
    wear = wear_phrase(item.wear_frequency)
    if wear:
        html_chips.append(f"<span class='chip rose'>{html.escape(wear)}</span>")
    return f"<div class='chips'>{''.join(html_chips)}</div>"


def item_card(item, closet, path: Path, editable: bool) -> None:
    """옷 카드(쇼핑몰 상품 목록 모양): 사진(또는 이모지), 번호, 종류, 태그 칩. 내 옷장이면 고치기·사진 바꾸기."""
    with st.container(key=f"item_{item.id}"):  # CSS가 [class*="st-key-item_"]로 카드 모양을 입힘
        st.markdown(f"<div class='item'>{photo_html(item, editable)}"
                    f"<div class='no'>No. {html.escape(item.id)}</div>"
                    f"<div class='name'>{html.escape(item.subtype or '종류 모름')}</div>"
                    f"{item_chips(item)}</div>", unsafe_allow_html=True)
        if not editable:
            return
        with st.popover("태그 고치기", width="stretch"):  # popover: 눌렀을 때 뜨는 작은 창
            with st.form(f"edit_{item.id}"):
                values = item_form(f"edit_{item.id}", vars(item))  # vars: 객체의 칸들을 dict로
                if st.form_submit_button("저장"):
                    for name, value in values.items():
                        setattr(item, name, value)
                    save_closet(closet, path)
                    st.session_state.closet_notice = f"{item.id}번 태그를 저장했어요."
                    st.rerun()
        with st.popover("사진 바꾸기", width="stretch"):
            st.caption("올리면 내 컴퓨터에서 배경을 지우고, 배경을 지운 사진만 저장해요.")
            photo = st.file_uploader("옷 사진", key=f"photo_{item.id}")
            cut = local_cutout(st.session_state, photo) if photo is not None else None
            if cut:
                show_cutout(*cut)
            if st.button("이 사진으로 바꾸기", disabled=cut is None, key=f"photo_btn_{item.id}"):
                if save_item_image(item.id, cut[0]):  # 누끼 결과만 저장
                    st.session_state.closet_notice = f"{item.id}번 사진을 바꿨어요."
                    st.rerun()
                st.error("이미지가 아니에요.")


def closet_tab(s, closet, closet_name: str) -> None:
    """내 옷장 탭: 등록된 옷 개수 + 칩 필터 + 대분류별 사진 그리드 (+ 내 옷장이면 고치기·추가)"""
    editable = closet_name == MY_CLOSET
    path = CLOSETS[closet_name]
    if s.closet_notice:
        st.success(s.closet_notice)
        s.closet_notice = None
    left, right = st.columns(2)
    # pills: 눌러서 켜고 끄는 칩 버튼. selection_mode="multi"면 여러 개를 고를 수 있음
    cats = left.pills("대분류", CATEGORIES, selection_mode="multi", key="filter_cat")
    seasons = right.pills("계절", SEASONS, selection_mode="multi", key="filter_season")
    items = [c for c in closet
             if (not cats or c.category in cats) and (not seasons or set(c.seasons) & set(seasons))]
    shown = f"{len(items)}벌 보여요" if len(items) != len(closet) else ""
    st.markdown(f"<div class='closet-head'><div><div class='eyebrow'>{html.escape(closet_name)}</div>"
                f"<div class='count'>등록된 옷 <b>{len(closet)}</b>벌</div></div>"
                f"<div class='shown'>{shown}</div></div>", unsafe_allow_html=True)
    if not editable:
        st.caption("테스트 옷장은 읽기 전용이고 사진 대신 이모지로 보여요. 고치려면 사이드바에서 '내 옷장'을 골라 주세요.")
    if editable:
        add_item_box(s, closet, path)
    if not items:
        st.caption("고른 조건에 맞는 옷이 없어요.")
    # 대분류별로 나눠 보여 줌 (표에 없는 대분류가 있으면 '기타'로)
    groups = [(cat, [c for c in items if c.category == cat]) for cat in CATEGORIES]
    groups.append(("기타", [c for c in items if c.category not in CATEGORIES]))
    with st.container(key="closet_grid"):  # CSS가 이 칸 안의 줄만 '높이 맞추지 않기'로 바꿈
        for cat, group in groups:
            if not group:
                continue
            st.markdown(f"<div class='sec-title'>{cat}<span>{len(group)}벌</span></div>", unsafe_allow_html=True)
            for row in range(0, len(group), 4):  # 4벌씩 한 줄
                for col, item in zip(st.columns(4), group[row:row + 4]):
                    with col:
                        item_card(item, closet, path, editable)



# ─────────────────────────────────────────────
# 5. 판정 기록 탭
# ─────────────────────────────────────────────
def record_reason(record: dict, closets: dict) -> str:
    """기록의 이유 한 문장. 새 기록은 저장된 문장을, 예전 기록은 결정 기록으로 다시 만듭니다."""
    if record.get("reason"):
        return record["reason"]
    try:
        result = SimpleNamespace(  # SimpleNamespace: 칸 이름으로 값을 꺼내 쓰는 간단한 묶음
            verdict=record["verdict"], label=record["label"], question=None,
            evidence_items=record.get("all_evidence_items") or record.get("evidence_items") or [],
            log=[Step(**x) for x in record.get("log", [])])
        closet = closets.get(record.get("closet"), [])
        return reason_sentence(result, closet, record.get("price_used"), record["budget"]["remaining"])
    except (KeyError, TypeError):
        return record.get("label", "")


def log_tab() -> None:
    """판정 기록 탭: 실사용 진행 막대 + 옷장 필터 + 최신순 카드 (상품 사진은 저장하지 않으므로 종류별 이모지)"""
    records = load_json(LOG_FILE, [])
    real = sum(1 for r in records if r.get("closet") == MY_CLOSET)  # 내 옷장 기록만 셈
    st.markdown(f"<div class='realuse'><div class='top'><span>실사용 기록 (내 옷장)</span>"
                f"<span><b>{real}</b> / 10</span></div>"
                f"<div class='bar'><div class='fill' style='width:{min(real, 10) * 10}%'></div></div></div>",
                unsafe_allow_html=True)
    which = st.radio("옷장", ["전체", "테스트 옷장", "내 옷장"], horizontal=True, key="log_filter",
                     label_visibility="collapsed")
    if which == "테스트 옷장":
        records = [r for r in records if r.get("closet") == TEST_CLOSET]
    elif which == "내 옷장":
        records = [r for r in records if r.get("closet") == MY_CLOSET]
    if not records:
        st.caption("아직 기록이 없어요. '살까 말까?' 탭에서 판정하면 여기에 쌓여요.")
        return
    closets = {name: load_closet(path) for name, path in CLOSETS.items()}
    esc = html.escape
    for n, r in enumerate(sorted(records, key=lambda r: r.get("time", ""), reverse=True)):  # 최신순
        text, tone = BADGES.get(r.get("verdict"), BADGES["질문 필요"])
        when = r.get("time", "")[:16].replace("T", " ").replace("-", ".")  # 2026.12.20 01:49
        tags = r.get("tags") or {}
        name = tags.get("name") or "(상품명 없음)"
        subtype = tags.get("subtype")
        # 기록엔 대분류가 없으므로 세부 종류로 정함. "자켓"처럼 애매한 말은 애매한 종류 표(아우터·하의)를 먼저 봄
        emoji = item_emoji(rules.ambiguous_category(subtype) or rules.guess_category(subtype), subtype)
        where = "내 옷장" if r.get("closet") == MY_CLOSET else "테스트 옷장"
        with st.container(key=f"rec_{n}"):  # CSS가 [class*="st-key-rec_"]로 카드 모양을 입힘
            st.markdown(
                f"<div class='rec'><div class='emo-box'>{emoji}</div><div class='body'>"
                f"<div class='top'><span class='when'>{esc(when)}</span>"
                f"<span class='badge {tone}'>{text}</span></div>"
                f"<div class='name'>{esc(name)}</div>"
                f"<div class='reason'>{esc(record_reason(r, closets))}</div>"
                f"<div class='meta'>{where} · 가격 {won(r.get('price_used'))}"
                f"{' · ' + esc(subtype) if subtype else ''}</div></div></div>", unsafe_allow_html=True)
            with st.expander("관찰 → 행동 → 이유"):
                for i, step in enumerate(r.get("log", []), start=1):
                    st.markdown(f"**{i}. {step['action']}**\n- 관찰: {step['observation']}\n- 이유: {step['reason']}")


def buy_tab(s, closet, budget: dict, closet_name: str) -> None:
    """살까 말까? 탭: 지금까지의 쇼핑 친구 화면"""
    first_screen(s)
    result = None
    if s.run is not None:
        answer = chat(s, closet, budget)
        if answer:
            result, price = answer
            line = steps_line(result, len(s.run["qa"]))
            st.markdown(f"<div class='steps'>{html.escape(line)}</div>", unsafe_allow_html=True)
            top = result_card(result, closet, price, budget, show_photos=closet_name == MY_CLOSET)
            save_record(s, result, price, top, budget, closet_name, closet)
            if st.button("다른 옷 물어보기", key="reset"):
                for k in ("run", "tags", "read_tags", "my_price", "my_material"):
                    s.pop(k, None)  # pop: 기억한 값 지우기 → 처음 화면으로
                s.tags_ver += 1
                s.upload_ver += 1
                st.rerun()
        how_box(s.run, result)
    tags_box(s)


def main() -> None:
    st.set_page_config(page_title="클로젯투미 · Closet To Me", page_icon="👗", layout="wide")
    st.markdown(CSS, unsafe_allow_html=True)
    st.markdown(BRAND, unsafe_allow_html=True)
    s = state()
    closet, budget, closet_name = sidebar(s)
    buy, wardrobe, history = st.tabs(["살까 말까?", "내 옷장", "판정 기록"])  # tabs: 탭 3개
    with buy:
        buy_tab(s, closet, budget, closet_name)
    with wardrobe:
        closet_tab(s, closet, closet_name)
    with history:
        log_tab()


main()
