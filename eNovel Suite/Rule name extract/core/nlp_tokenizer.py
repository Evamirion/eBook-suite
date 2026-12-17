from __future__ import annotations

import gc
import os
import threading
import time
from functools import lru_cache
from typing import Callable

for _env_k in (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "BLIS_NUM_THREADS",
):
    os.environ.setdefault(_env_k, "1")

_LOAD_LOCK = threading.Lock()


@lru_cache(maxsize=4)
def _load_spacy_pipeline_unlocked(lang: str):
    try:
        import spacy
    except ImportError:
        return None, "spaCy chưa được cài đặt"

    try:
        import torch

        torch.set_num_threads(1)
    except Exception:
        pass

    candidates_map = {
        "ja": ["ja_ginza", "ja_ginza_electra", "ja_core_news_sm", "ja_core_news_md"],
        "zh": ["zh_core_web_sm", "zh_core_web_md", "zh_core_web_lg"],
        "ko": ["ko_core_news_sm", "ko_core_news_md", "ko_core_news_lg"],
    }
    candidates = candidates_map.get(lang, [])
    disable_pipes = ["ner", "parser", "lemmatizer", "attribute_ruler"]

    for model_name in candidates:
        try:
            nlp = spacy.load(model_name, disable=disable_pipes)
            return nlp, model_name
        except Exception:
            continue

    try:
        nlp = spacy.blank(lang)
        return nlp, f"spacy.blank('{lang}')"
    except Exception:
        return None, "Không khởi tạo được spaCy"


def _load_spacy_pipeline(lang: str):
    with _LOAD_LOCK:
        return _load_spacy_pipeline_unlocked(lang)


def get_nlp_engine_status(lang: str) -> tuple[bool, str]:
    """Kiểm tra trạng thái engine tách từ spaCy / GiNZA cho ngôn ngữ chỉ định."""
    nlp, info = _load_spacy_pipeline(lang)
    return (nlp is not None), info


_VALID_NOUN_POS = {"PROPN", "NOUN", "NUM", "X"}


def extract_nlp_candidate_clauses(
    text: str,
    lang: str,
    workers: int = 1,
    progress_cb: Callable[[str], None] | None = None,
) -> list[str] | None:
    """
    Tách cụm từ bằng GiNZA / spaCy theo từng lô nhỏ có nhường GIL định kỳ
    để tránh giật lag chuột & giao diện Windows trên file truyện lớn.
    """
    nlp, engine_name = _load_spacy_pipeline(lang)
    if nlp is None:
        return None

    if progress_cb:
        progress_cb(
            f"  [NLP Hướng B] Đang tách cụm từ bằng {engine_name} ({lang}) (tối ưu chống nghẽn GIL)..."
        )

    raw_lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    chunk_buf: list[str] = []
    chunk_len = 0
    chunks: list[str] = []

    for ln in raw_lines:
        if len(ln) > 4000:
            if chunk_buf:
                chunks.append("\n".join(chunk_buf))
                chunk_buf = []
                chunk_len = 0
            for start_i in range(0, len(ln), 4000):
                chunks.append(ln[start_i : start_i + 4000])
            continue

        if chunk_len + len(ln) > 4000 and chunk_buf:
            chunks.append("\n".join(chunk_buf))
            chunk_buf = [ln]
            chunk_len = len(ln)
        else:
            chunk_buf.append(ln)
            chunk_len += len(ln) + 1
    if chunk_buf:
        chunks.append("\n".join(chunk_buf))

    total_chunks = len(chunks)
    if total_chunks == 0:
        return []

    has_tagger = "tagger" in nlp.pipe_names or "morphologizer" in nlp.pipe_names
    clauses: list[str] = []
    log_step = max(1, total_chunks // 5)

    # Chạy tuần tự qua nlp.pipe(batch_size=16) trên 1 luồng thay vì ThreadPoolExecutor
    # để tránh tranh chấp Python GIL giữa nhiều worker, kết hợp yield 1ms mỗi 16 chunk
    for idx_doc, doc in enumerate(nlp.pipe(chunks, batch_size=16), 1):
        cur_tokens: list[str] = []
        for tok in doc:
            t_str = tok.text
            if not t_str or t_str.isspace() or tok.is_punct or tok.is_space:
                if cur_tokens:
                    joined = "".join(cur_tokens).strip()
                    if len(joined) >= 2:
                        clauses.append(joined)
                    cur_tokens = []
                continue

            if has_tagger and tok.pos_:
                if tok.pos_ in _VALID_NOUN_POS:
                    cur_tokens.append(t_str)
                else:
                    if cur_tokens:
                        joined = "".join(cur_tokens).strip()
                        if len(joined) >= 2:
                            clauses.append(joined)
                        cur_tokens = []
            else:
                if lang == "ko":
                    cur_tokens.append(t_str + tok.whitespace_)
                else:
                    cur_tokens.append(t_str)

        if cur_tokens:
            joined = "".join(cur_tokens).strip()
            if len(joined) >= 2:
                clauses.append(joined)

        if idx_doc % 16 == 0:
            # Nhường GIL 1ms cho luồng giao diện & Windows DWM để chuột không bao giờ giật
            time.sleep(0.001)
        if progress_cb and total_chunks >= 40 and idx_doc % log_step == 0 and idx_doc < total_chunks:
            pct = int(idx_doc * 100 / total_chunks)
            progress_cb(f"  [NLP Hướng B] Tiến độ tách từ: {pct}% ({idx_doc}/{total_chunks} đoạn)...")

    del chunks
    gc.collect()
    return clauses
