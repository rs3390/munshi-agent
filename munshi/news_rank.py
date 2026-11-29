"""Scores headlines against interests by meaning. Run as a program, with the
Python that has fastembed (the brain search's), so the agent itself needs only
the standard library.

stdin:  {"interests": [...], "texts": [...], "cache": "<model folder>"}
stdout: {"scores": [[best score, index of best interest], ...]}
"""

import json
import sys

MODEL = "BAAI/bge-small-en-v1.5"  # the brain search's model, already on the Pi


def main() -> int:
    request = json.load(sys.stdin)
    import numpy as np
    from fastembed import TextEmbedding

    model = TextEmbedding(MODEL, cache_dir=request.get("cache") or None)

    def unit(rows):
        matrix = np.array(list(rows), dtype=np.float32)
        return matrix / np.maximum(np.linalg.norm(matrix, axis=1, keepdims=True), 1e-9)

    interests = unit(model.query_embed(request["interests"]))
    texts = unit(model.passage_embed(request["texts"])) if request["texts"] else np.zeros((0, interests.shape[1]))
    similarity = texts @ interests.T
    scores = [[round(float(row.max()), 3), int(row.argmax())] for row in similarity]
    json.dump({"scores": scores}, sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
