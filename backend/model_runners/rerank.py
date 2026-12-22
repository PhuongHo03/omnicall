import argparse
import contextlib
import json
import sys
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Rank transcript chunks with a local cross-encoder. Reads one JSON request per line and "
        "answers each with one JSON line, keeping the model loaded in between."
    )
    parser.add_argument("--model-dir", default="")
    parser.add_argument("--model-name", default="BAAI/bge-reranker-v2-m3")
    parser.add_argument("--device", default=None, help="cuda, cpu... Picked automatically when left out.")
    args = parser.parse_args()

    model = None
    for line in sys.stdin:
        if not line.strip():
            continue
        request = json.loads(line)
        chunks = request.get("chunks", [])
        if chunks and model is None:
            model = _load(_model_ref(args.model_dir, args.model_name), args.device)
        print(json.dumps({"rankedChunkIds": _rank(model, request, chunks)}), flush=True)


def _load(model_ref: str, device: str | None):
    with contextlib.redirect_stdout(sys.stderr):
        from sentence_transformers import CrossEncoder

        return CrossEncoder(model_ref, device=device)


def _rank(model, request: dict, chunks: list[dict]) -> list[str]:
    if not chunks:
        return []
    query = str(request.get("query", ""))
    with contextlib.redirect_stdout(sys.stderr):
        scores = model.predict([[query, str(chunk.get("text", ""))] for chunk in chunks])
    ranked = sorted(
        zip(chunks, [float(score) for score in scores], strict=False),
        key=lambda item: item[1],
        reverse=True,
    )
    output_k = int(request.get("outputK") or len(chunks))
    return [str(chunk["chunkId"]) for chunk, _ in ranked[:output_k]]


def _model_ref(model_dir: str, model_name: str) -> str:
    path = Path(model_dir) if model_dir else None
    if path and path.exists() and any(path.iterdir()):
        return str(path)
    return model_name


if __name__ == "__main__":
    main()
