# Test questions

One JSON object per line:

```json
{"id": "list-017", "group": "list", "message": "exactly what a person types",
 "files": [{"name": "minutes.txt", "text": "..."}],
 "expect": [{"label": "Total", "number": 1234.5}], "note": "how the right answer follows"}
```

`files` is optional. Each entry of `expect` is one point. The reply is plain text and is graded by
`grade.py`:

| Check | Passes when |
|---|---|
| `{"number": 12.5}` | the last number of the reply is 12.5 |
| `{"label": "Total", "number": 12.5}` | the last line that starts with "Total" (list marks, bold and `:`, `=`, `-`, `\|` are ignored) has 12.5 as its first or last number |
| `{"row": "INV-204", "number": 12.5}` | a line that contains INV-204 also contains 12.5 |
| `{"has": ["Anna Pop", "Ana Pop"]}` | the reply contains one of these texts |
| `{"label": "2", "has": ["Paris"]}` | the line that starts with "2" (or the lines below it, up to the next numbered line) contains it |
| `{"row": "review 14", "has": ["negative"]}` | a line that contains "review 14" also contains it |
| `{"not": ["blue"]}` | the reply does not contain any of these (also with `label` or `row`) |

Texts are compared without regard to capitals, accents, extra spaces, Markdown marks and the kind of
dash, as whole words. Numbers may be written 1234.5, 1,234.5, 1.234,5 or 1 234.5; `"tolerance"`
(default 0.005) can be set.

How the answer looks must not decide, only what it says. So a label also counts with a dash, a quote
mark, an emoji or "1." in front of it, and when the value stands alone on the next line. These are
the limits:

- "60.00 or 65.30" behind a label is no answer: every number offered there has to be right.
- A label that is a word reads its own line only. A label that is a number or a letter ("2", "a")
  reads on to the next one of its kind. For `not`, it ends at an empty line: a remark further below is
  no part of the answer.
- A label of a single letter needs a mark behind it, so "A good day!" is not answer a).

`tests/test_grade.py` holds these cases. The grader was also tried on every question of both sets: right
answers written in seven ways all passed, and answers with one wrong value never did.
