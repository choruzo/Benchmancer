# Reproducing LongServe cases

This library builds cases and grades text offline. It needs Python 3.10+ and Git.
Use local clones containing the complete public objects for
[Tintero](https://github.com/GodGMN/tintero/tree/75685722ab624018623816ef73cbcace7918d094)
and [Benchmancer](https://github.com/choruzo/Benchmancer/tree/1c33903272d459e685135d280851744678f947d9).
Run from the Benchmancer repository with Tintero in an adjacent directory.

```sh
python3 -m unittest discover -s tests -p test_longcases.py
python3 -c 'from benchmancer.longcases import freeze; print(freeze("../tintero", ".", "corpus.json"))'
```

The output path must be new. Git supplies the blobs at the two pinned revisions, ignoring
checkout edits and replacement objects. The canonical UTF-8 file has 6,736 sections.
Both creation and loading check its SHA-256 against
`3b8f47842c0ac6dbf174e7827b54cab5727165388b5c1795f9c6933132b38499`.
Changing inputs or the excerpt rules requires a new corpus version. The line filters
are specific to these snapshots. They cannot sanitize arbitrary repositories.
Keep the corpus and generated prompts local. Share the source inventory and digests only.

## Rendering

Pass `Corpus("corpus.json")` and a tokenizer adapter to `Renderer`. The adapter supplies
`text(str) -> list[int]`, `decode(list[int]) -> str` and `chat(messages) -> list[int]`
with the actual template and generation prompt. For example, with such a `codec` in scope:

```python
from benchmancer.longcases import Case, Corpus, Renderer, common_tokens, grade

renderer = Renderer(Corpus("corpus.json"), codec)
pair = [renderer.prepare(Case("edit", 38, 52, turn=i), 16384, boundary=8192)
        for i in (0, 1)]
assert common_tokens(pair[0].tokens, pair[1].tokens) == 8192
print(grade('{"key":"UNKNOWN"}', {"key": "UNKNOWN"}))
```

- Prompt length includes the template. The default generation reserve is 512 tokens.
  Every evidence anchor must be unique and fall within one percentage point of its
  target. An explicit edit boundary is zero-based and requires turns 0 and 1 to
  fit the same source offset and first difference. Some tokenizers cannot align a pair.
- The pilot and evaluation background sources are disjoint by file digest. The cited
  implementation and manual facts are reserved for evaluation. An exhausted split,
  missing anchor or oversized private turn is an error. Never truncate the answer key.
- English and Spanish variants carry the same facts. Shared cases use one common
  transcript with distinct private receipts, and can report a foreign canary match.

## Reading the scores

`strict` requires exactly the expected JSON object with string values and rejects
duplicate keys. `content` allows one surrounding Markdown fence and compares the
string representations of the fields. Numeric `42` can therefore match `"42"` only
in the diagnostic score. A foreign canary invalidates both scores. Precision, recall
and F1 describe the factual fields alone. For diagnosis, `explain=True` also requires
nonblank prose and leaves its quality to a separate human review.
