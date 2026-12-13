"""An optional offline keyword and embedding search for confirmed project knowledge."""
from __future__ import annotations

from contextlib import closing
from functools import lru_cache
from pathlib import Path
import re
import sqlite3

from systems.projects import _fts_query

_IDENTIFIER = re.compile(r"\b(?=[\w.-]*[A-Za-z])(?=[\w.-]*\d)[A-Za-z0-9]+(?:[-_.][A-Za-z0-9]+)*\b")


@lru_cache(maxsize=1)
def _encoder(directory):
    directory = Path(directory)
    if not all((directory / name).is_file() for name in ("model.onnx", "tokenizer.json")):
        raise OSError("Local semantic search needs its ONNX model and tokenizer. Keyword search is available in Facts.")
    try:
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer
    except ImportError as exc:
        raise OSError("Local semantic search needs ONNX Runtime and tokenizers.") from exc

    tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
    tokenizer.enable_truncation(256)
    tokenizer.enable_padding()
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    runtime = ort.InferenceSession(str(directory / "model.onnx"), sess_options=options,
                                   providers=["CPUExecutionProvider"])

    def encode(texts):
        tokens = tokenizer.encode_batch(list(texts))
        values = {"input_ids": [token.ids for token in tokens],
                  "attention_mask": [token.attention_mask for token in tokens],
                  "token_type_ids": [token.type_ids for token in tokens]}
        feed = {item.name: np.asarray(values[item.name], dtype=np.int64) for item in runtime.get_inputs()}
        vectors = runtime.run(None, feed)[0]
        mask = np.asarray(values["attention_mask"], dtype=np.float32)[..., None]
        averages = (vectors * mask).sum(1) / mask.sum(1).clip(min=1)
        return averages / np.linalg.norm(averages, axis=1, keepdims=True).clip(min=1e-9)

    return encode


@lru_cache(maxsize=4)
def _vectors(directory, documents):
    import numpy as np

    encode = _encoder(directory)
    return np.concatenate([encode(documents[start:start + 16]) for start in range(0, len(documents), 16)])


def rank(directory, query, documents, *, limit=5):
    """Return document indices, with exact identifiers preferred over similar wording."""
    documents = tuple(documents)
    match = _fts_query(query)
    if not documents or not match or limit < 1:
        return []
    try:
        with closing(sqlite3.connect(":memory:")) as search:
            search.execute("CREATE VIRTUAL TABLE snippets USING fts5(content)")
            search.executemany("INSERT INTO snippets(rowid, content) VALUES (?, ?)", enumerate(documents, 1))
            lexical = [index - 1 for (index,) in search.execute(
                "SELECT rowid FROM snippets WHERE snippets MATCH ? ORDER BY bm25(snippets) LIMIT 10", (match,))]
    except sqlite3.OperationalError:
        lexical = []
    try:
        semantic = (_vectors(directory, documents) @ _encoder(directory)([query])[0]).argsort()[::-1][:10]
    except OSError:  # no model files here (not in the installer): the keyword and exact-name matches alone
        semantic = []
    scores = {}
    for matches in (lexical, semantic):
        for position, index in enumerate(matches):
            index = int(index)
            scores[index] = scores.get(index, 0) + 1 / (10 + position)
    identifiers = {token.casefold() for token in _IDENTIFIER.findall(query)}
    exact = []
    if identifiers:
        for index, content in enumerate(documents):
            tokens = {token.casefold() for token in _IDENTIFIER.findall(content)}
            if identifiers <= tokens:
                exact.append(index)
    hybrid = sorted(scores, key=scores.get, reverse=True)
    return (exact + [index for index in hybrid if index not in exact])[:limit]
