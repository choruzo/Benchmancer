"""Check the example plan, edit alignment and grading without an inference server."""
import argparse
import json
from pathlib import Path

from benchmancer.longcases import Case, Corpus, Renderer, common_tokens, grade
from benchmancer.longserve import read_plan


class ByteCodec:
    """A synthetic template with one ID per UTF-8 byte. Never use it to size a model."""

    def text(self, text):
        return list(text.encode("utf-8"))

    def decode(self, tokens):
        return bytes(tokens).decode("utf-8", errors="replace")

    def chat(self, messages):
        return self.text("\n".join(f"{r['role']}\n{r['content']}" for r in messages))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--plan", type=Path, default=Path(__file__).with_name("longserve-smoke.json"))
    args = parser.parse_args()
    waves = read_plan(args.plan)
    corpus = Corpus(args.corpus)
    renderer = Renderer(corpus, ByteCodec())
    pair = [renderer.prepare(Case("edit", 38, 52, turn=i), 16384, boundary=8192)
            for i in (0, 1)]
    shared = common_tokens(pair[0].tokens, pair[1].tokens)
    if shared != 8192 or pair[0].meta["alignment_offset"] != pair[1].meta["alignment_offset"]:
        raise SystemExit("Unexpected edit alignment")

    expected = {"key": "UNKNOWN"}
    correct = grade('{"key":"UNKNOWN"}', expected)
    duplicate = grade('{"key":"wrong","key":"UNKNOWN"}', expected)
    if not correct["strict"] or duplicate["strict"] or duplicate["content"]:
        raise SystemExit("Unexpected grading result")

    # The edit pair is a separate exercise. No wave in the plan is submitted.
    print(json.dumps(dict(corpus_sha256=corpus.digest, sections=len(corpus.sections),
                          waves=len(waves), planned_requests=sum(w.sessions for w in waves),
                          edit_shared_bytes=shared, duplicate_rejected=True), sort_keys=True))


if __name__ == "__main__":
    main()
