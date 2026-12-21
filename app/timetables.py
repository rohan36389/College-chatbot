"""Match a question such as "II B.Tech II sem regular exams June 2025" to the right timetable file name."""
import re

MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
ABOUT_EXAMS = re.compile(r"time-?\s?table|\bexams?\b|examination|schedule|\bmid\b|\bmid-?(i|1|2)", re.I)
IS_TIMETABLE = re.compile(r"time-?table", re.I)
ROMAN = r"(?:iv|i{1,3})"


def label_rows(text):
    """One PDF can hold the timetables of two regulations with rows called just "MBA": make them "MBA (R22)" and "MBA (R19)"."""
    regulation, out = None, []
    for line in text.splitlines():
        if "|" not in line and (m := re.search(r"\bR-?(\d\d)\s+Regulations", line, re.I)):
            regulation = f"R{m[1]}"
        elif regulation and re.match(r"[^|:]+\|\s*\d\d\.\d\d\.\d{4}[^|:]*:", line):
            branch, rest = line.split("|", 1)
            line = f"{branch.strip()} ({regulation}) |{rest}"
        out.append(line)
    return "\n".join(out)


def describe(text):
    """Programme, year/semester numerals, mid number, exam kinds, months and regulation named in a text."""
    t = re.sub(r"\b([bm])[ .]*tech", r" \1tech ", text.lower()).replace("_", " ")
    for n, words in (("i", "first|1st"), ("ii", "second|2nd"), ("iii", "third|3rd"), ("iv", "fourth|4th|final")):
        t = re.sub(rf"\b(?:{words})\b", n, t)
    t = re.sub(r"(r)[- ]?(\d\d)\b", r" \1\2 ", re.sub(r"[.,?()&/-]+", " ", t))
    t = re.sub(r"\b(mid|sem|semester|year) ?([12])\b", lambda m: f"{m[1]} {'i' * int(m[2])}", t)
    mid = re.search(r"\bmid (i{1,2})\b", t) or re.search(r"\b(i{1,2}) mid\b(?! i)", t)
    rest = re.sub(r"\bmid i{1,2}\b", "mid", t)
    # "I" alone is usually the pronoun, so a numeral must sit next to a word it can number.
    near = r"(?:sem|semester|year|btech|mtech|mba|r\d\d|mid)"
    numerals = re.findall(rf"\b{ROMAN}\b(?=\s+(?:{near}|{ROMAN})\b)|(?<=btech ){ROMAN}\b", rest)
    kinds = {k for k, w in (("mid", "mid"), ("supply", "suppl"), ("regular", "regular"), ("minor", "minor")) if w in t}
    return {"programme": next((p for p in ("mba", "mtech", "btech") if p in t), None), "numerals": numerals, "mid": mid and mid[1],
            "kinds": kinds, "months": {m for m in MONTHS if re.search(rf"\b{m}", t)}, "regulation": set(re.findall(r"\br\d\d\b", t))}


def score(url, question):
    """0 = not this timetable; about 3 and up = a good match."""
    if not IS_TIMETABLE.search(url) or not ABOUT_EXAMS.search(question):
        return 0
    f, q = describe(url.rsplit("/", 1)[-1].rsplit(".", 1)[0]), describe(question)
    if q["programme"] and q["programme"] != (f["programme"] or "btech"):
        return 0
    points = 1.0 if q["programme"] else 0
    if q["numerals"]:
        if q["numerals"] == f["numerals"]:
            points += 3
        elif all(n in f["numerals"] for n in q["numerals"]) and len(q["numerals"]) < len(f["numerals"]):
            points += 1.5
        else:
            return 0
    if q["mid"] and f["mid"]:
        points += 1 if q["mid"] == f["mid"] else -2
    points += sum(1 if k in f["kinds"] else -1 for k in q["kinds"])
    if q["months"]:
        points += 1 if q["months"] & f["months"] else -1
    if q["regulation"]:
        points += 1 if q["regulation"] & f["regulation"] else -1
    return max(points, 0)
