"""Grade a reply against the checks of a test question. See FORMAT.md.

    python3 bench/grade.py bench/sets/dev.jsonl      check that a file of questions is well formed
"""

import json
import re
import sys
import unicodedata


def plain(text):
    """Lower case, no accents, no Markdown marks, single spaces, one kind of hyphen."""
    text = re.sub(r"(?<=\d)[\u00a0\u202f\u2009](?=\d{3}(?!\d))", "", str(text))     # 1 234 written with a thin space
    text = unicodedata.normalize("NFKD", text).replace("\u2212", "-").replace("\u2010", "-").replace("\u2019", "'")
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[ \t\u00a0\u202f]+", " ", re.sub(r"[*_`]+", "", text)).casefold().strip()


def words(text):
    """For comparing texts, not numbers: here a dash is a hyphen as well."""
    return re.sub(r"[\u2012-\u2015]", "-", plain(text))


def readings(text):
    """All ways to read a written number: 1.234 can be 1234 or 1.234."""
    raw = re.sub(r"[\s'\u2019\u00a0\u202f+]", "", text).replace("\u2212", "-")
    out = set()
    for thousands, point in ((",", "."), (".", ",")):
        body = raw.lstrip("-")
        whole, _, rest = body.partition(point)
        groups = whole.split(thousands)
        if len(groups) > 1 and (len(groups[0]) > 3 or any(len(g) != 3 for g in groups[1:])):
            continue
        if thousands in rest or point in rest:
            continue
        try:
            value = float("".join(groups) + ("." + rest if rest else ""))
        except ValueError:
            continue
        out.add(-value if raw.startswith("-") else value)
    return out


SPACED = r"[1-9]\d{0,2}(?: \d{3})+(?:[.,]\d+)?(?![\d.,]*\d)"         # 1 662.00


def numbers(text):
    found = []
    for match in re.finditer(r"(?<![\d.,])(?<!\d )[-+\u2212]?" + SPACED + r"|[-+\u2212]?\d[\d.,'\u2019\u00a0\u202f]*\d|[-+\u2212]?\d", text):
        piece = match.group()
        before = text[match.start() - 1] if match.start() else " "
        if piece[0] in "-+\u2212" and (before.isalnum() or before == "-"):
            piece = piece[1:]                               # "INV-204", "10-12"
        found.append(readings(piece) | (readings(piece.rsplit(" ", 1)[1]) if " " in piece else set()))      # it may still be two numbers side by side
    return found


def close(values, wanted, tolerance):
    return any(abs(v - wanted) <= tolerance for v in values)


def bare(text):
    """Without the marks in front: a dash, a quote, a bar, an emoji."""
    return re.sub(r"^[^\w]+", "", text)


def after_label(line, label):
    """What stands behind the label of a line that starts with it, or None."""
    line, label = bare(words(line)), bare(words(label))
    if not label[:1].isdigit():
        line = re.sub(r"^\d{1,3}\s*[.):]\s*[^\w]*", "", line)               # "1. Paid: 65.30"
    found = re.match(re.escape(label) + r"(?!\w)", line)
    if not found or re.fullmatch("[a-z]", label) and not re.match(r"\s*[.):=|-]", line[found.end():]):      # "A good day!" is not answer a)
        return None
    return line[found.end():]


def below(lines, first):
    """The lines below a label, up to the next numbered one."""
    out = []
    for line in lines[first:]:
        if re.match(r"\s*(?:[*_#(]*\d+\s*[.):](?!\d)|[*_#(]*[a-zA-Z]\))", line):
            break
        out.append(line)
    return out


def scope(reply, check):
    """The lines a check is about."""
    lines = reply.splitlines()
    if "row" in check:
        key = words(check["row"])
        return [line for line in lines if re.search(r"(?<!\w)" + re.escape(key) + r"(?!\w)", words(line))]
    if "label" in check:
        at = [i for i, line in enumerate(lines) if after_label(line, check["label"]) is not None]
        if not at:
            return []
        i, more = at[-1], below(lines, at[-1] + 1)
        while more and not more[0].strip():
            more = more[1:]
        if not re.search(r"\w", after_label(lines[i], check["label"])):
            return [lines[i]] + more[:1 if "number" in check else None]         # "Paid:", and 65.30 on the next line
        if "number" in check or not re.fullmatch(r"\d+|[a-z]", bare(words(check["label"]))):
            return [lines[i]]
        if "not" in check:                                  # a remark after an empty line is no part of the answer
            more = more[:next((k for k, line in enumerate(more) if not line.strip()), None)] if lines[i + 1:i + 2] and lines[i + 1].strip() else []
        return [lines[i]] + more
    return lines


def passes(reply, check):
    lines = scope(reply, check)
    if "number" in check:
        wanted, tolerance = float(check["number"]), float(check.get("tolerance", 0.005))
        if "row" in check:
            key = re.compile(r"(?<!\w)" + re.escape(plain(check["row"])) + r"(?!\w)")
            return any(close(v, wanted, tolerance) for line in lines for v in numbers(key.sub(" ", plain(line))))
        text = plain("\n".join(lines))
        if "label" in check:
            text = text.split(plain(check["label"]), 1)[-1]
        found = numbers(text)
        if re.search(r"\d[^\d]*\b(?:or|sau|oder|ou|oppure)\b[^\d]*\d", text) and "label" in check:
            return bool(found) and all(close(values, wanted, tolerance) for values in found)      # "60.00 or 65.30" is no answer
        if "label" in check:                                # "Total: 5 x 12 = 60" and "Total: 60 (5 items)" are both right
            found = found[:1] + found[-1:]
        return any(close(values, wanted, tolerance) for values in found[-2 if "label" in check else -1:])
    text = words(" \n ".join(lines))

    def there(some):
        return re.search(r"(?<!\w)" + re.sub(r"\\? +", r"\\s+", re.escape(words(some))) + r"(?!\w)", text) is not None
    if "has" in check:
        return any(there(w) for w in check["has"])
    if "not" in check:
        return bool(text) and not any(there(w) for w in check["not"])
    raise ValueError(f"unknown check: {check}")


def grade(reply, question):
    """Points per check, in order."""
    return [passes(reply or "", check) for check in question["expect"]]


def main():
    seen, groups = set(), {}
    for number, line in enumerate(open(sys.argv[1], encoding="utf-8"), 1):
        q = json.loads(line)
        assert q["id"] not in seen, f"line {number}: id {q['id']} is used twice"
        assert q["message"].strip() and q["expect"], f"line {number}: empty message or no checks"
        for f in q.get("files") or []:
            assert f["name"] and f["text"], f"line {number}: empty file"
        for check in q["expect"]:
            assert ("number" in check) + ("has" in check) + ("not" in check) == 1, f"line {number}: {check}"
            passes("1. x 2", check)
        assert not all(grade("I do not know.", q)), f"line {number}: 'I do not know.' would pass"
        seen.add(q["id"])
        size = len(q["message"]) + sum(len(f["text"]) for f in q.get("files") or [])
        groups.setdefault(q["group"], []).append(size)
    for name, sizes in groups.items():
        print(f"{name:12s} {len(sizes):4d} questions, {min(sizes)}-{max(sizes)} characters")


if __name__ == "__main__":
    main()
