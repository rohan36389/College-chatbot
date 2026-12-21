"""Keeps answers strictly to the website text.

check() is plain code: every number, date, link, email and titled name in an answer must occur in the sources.
review() asks the model to compare the meaning of each statement with the sources.
"""
import re

MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
MONTH = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
URL = re.compile(r"https?://[^\s<>\"'\])|*]+")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]*\w")
NAME = re.compile(r"\b(?:Dr|Mr|Mrs|Ms|Prof)\b\.?\s*((?:[A-Z][\w']*\.?[ ]*){1,5})")
NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


GUESS = re.compile(r"\b(usually|likely|probably|typically|generally|presumably|perhaps|possibly|normally|slightly|in (?:the college['’]s |its |VJIT['’]s )?favou?r|it seems|appears to be|"
                   r"(?:may|might|could) (?:indicate|mean|suggest|refer)|this (?:suggests|indicates|implies))\b", re.I)
SUPERLATIVE = re.compile(r"\b(highest|lowest|largest|biggest|smallest|maximum|best)\b", re.I)
ELSEWHERE = re.compile(r"\b(?:check|visit|consult|refer to|see|contact)\b[^.|]{0,80}\b(?:counsel+ing|eamcet|eapcet|nirf|aicte|t[sg]che|jntuh?|rankings?)\b", re.I)
OPTION = r"[A-Z][A-Za-z&-]*[A-Z][A-Za-z]*"
OPTION_LIST = re.compile(rf"{OPTION}(?:\s*/\s*{OPTION}){{2,}}")


def _hyphens(text):
    return re.sub("[\u2010\u2011]", "-", text)


def _full_years(text):
    """2026-27 and 2026–27 become 2026-2027."""
    return re.sub(r"\b(20)(\d\d)\s?[-–/]\s?(\d\d)\b(?![-./]?\d)",
                  lambda m: f"{m[1]}{m[2]}-{m[1]}{m[3]}" if int(m[3]) == int(m[2]) + 1 else m[0], text)


def _without_dates(text):
    text = re.sub(r"\b\d{1,2}[./-]\d{1,2}[./-]\d{4}\b|\b\d{4}-\d{2}(-\d{2})?\b|\b\d{1,2}:\d{2}\b", " ", text)
    return re.sub(rf"\b\d{{1,2}}(?:st|nd|rd|th)? {MONTH}|\b{MONTH} \d{{1,2}}\b", " ", text, flags=re.I)


def _dates(text):
    """Full dates as (day, month, year), whichever way they are written."""
    t, found = text.lower(), set()
    for d, m, y in re.findall(r"\b(\d{1,2})[./-](\d{1,2})[./-](\d{4})\b", t):
        found.add((int(d), int(m), int(y)))
    for y, m, d in re.findall(r"\b(\d{4})-(\d{2})-(\d{2})\b", t):
        found.add((int(d), int(m), int(y)))
    for d, m, y in re.findall(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?(?: of)? {MONTH},? (\d{{4}})\b", t):
        found.add((int(d), MONTHS[m], int(y)))
    for m, d, y in re.findall(rf"\b{MONTH} (\d{{1,2}})(?:st|nd|rd|th)?,? (\d{{4}})\b", t):
        found.add((int(d), MONTHS[m], int(y)))
    return found


def _numbers(text):
    out = set()
    for n in NUMBER.findall(text):
        n = n.replace(",", "").rstrip(".")
        out.add(n.lstrip("0") or "0")
        if n.count(".") == 1 and len(n.split(".")[1]) == 2:  # 01.09.2025 and 10.30 are also read piece by piece
            out.update(p.lstrip("0") or "0" for p in n.split("."))
    return out


def _month_years(text):
    pairs = {(MONTHS[m], int(y)) for m, y in re.findall(rf"\b{MONTH}[ ,/-]*(?:[a-z]{{3,9}}[ ,-]*)?(\d{{4}})\b", text.lower())}
    pairs |= {(m, y) for _, m, y in _dates(text)}
    return pairs


def _flat(text):
    return re.sub(r"[^a-z0-9]", "", text.lower())


class Sources:
    def __init__(self, text):
        text = re.sub(r"\b(20\d\d)(\d{1,3}(?:st|nd|rd|th)\b)", r"\1 \2", text, flags=re.I)  # scans glue "2025" to "82ND"
        self.text = text
        self.flat = re.sub(r"[^a-z0-9]", "", text.lower())
        self.numbers, self.dates = _numbers(text) | _numbers(_full_years(text)), _dates(text)
        uploaded = {(int(m), int(y)) for y, m in re.findall(r"\b(20\d\d)-(0[1-9]|1[0-2])\b", text)}
        self.month_years = _month_years(text) | uploaded
        self.amounts = _numbers(_without_dates(text))  # so the 8 in a date cannot back up "8 LPA"
        self.digits = re.sub(r"\D", "", text)
        # Each table cell that lists options ("GBT/EPCM/IE") on its own, so options of different rows cannot be mixed.
        self.options = [set(re.findall(OPTION, cell)) for l in _hyphens(text).splitlines() for cell in l.split("|") if cell.count("/") >= 2]

        self.schedule = {}  # timetable subject -> the dates the sources give it on
        for cell in re.split(r"[|\n]", text):
            if (m := re.match(r"\s*(\d{1,2}[./-]\d{1,2}[./-]\d{4})[^:]{0,30}:\s*(\S.*)", cell)) and len(_flat(m[2])) >= 5:
                self.schedule.setdefault(_flat(m[2]), set()).update(_dates(m[1]))

        self.slots = {}  # (timetable, branch row name, date and session) -> {subject: as written}
        table, named = 0, False
        for line in text.splitlines():
            branch, *cells = line.split("|")
            if not cells:
                if re.search(r"\bRegulations\b|^\[\d+\]", line):
                    table, named = table + 1, False
                continue
            if re.match(r"\s*branch\b", branch, re.I):
                named = True
            if not named:  # without a BRANCH column, rows that look alike may belong to different branches
                continue
            for cell in cells:
                if (m := re.match(r"\s*(\d{1,2}[./-]\d{1,2}[./-]\d{4}[^:]{0,30}):\s*(\S.*)", cell)) and m[2].count("/") < 2:
                    self.slots.setdefault((table, _flat(branch), m[1].strip()), {}).setdefault(_flat(m[2]), m[2].strip())

    def complete(self, answer, question=""):
        """Two rows of one branch can give different subjects for the same exam. If an answer has only one of them, add the other."""
        lines = [re.sub(r"(\S.{4,}?) or \1(?=\s*(?:\[|\||$| or ))", r"\1", l) for l in answer.splitlines()]
        on = {}
        for l in lines:
            for d in _dates(l):
                on[d] = on.get(d, "") + _flat(l)
        for i, l in enumerate(lines):
            dates, flat = _dates(l), _flat(l)
            if len(dates) != 1:
                continue
            day = next(iter(dates))
            slots = [s for (_, _, when), s in self.slots.items() if day in _dates(when)]
            named = {s for slot in slots for s in slot if len(s) >= 5 and s in flat}
            for s in [s for s in named if not any(s != o and s in o for o in named) and s not in _flat(question)]:
                homes = [slot for slot in slots if s in slot]
                # Only what every branch with this subject has as the alternative: the answer may be about any of them.
                for other in set.intersection(*(set(h) for h in homes)) - {s}:
                    if other in on[day]:
                        continue
                    words = r"\W+".join(map(re.escape, re.findall(r"\w+", homes[0][s])))
                    if m := re.search(words, lines[i], re.I):
                        lines[i] = f"{lines[i][:m.end()]} or {homes[0][other]}{lines[i][m.end():]}"
                        on[day] += other
        return "\n".join(lines)

    def wrong_dates(self, line):
        """Timetable subjects standing next to a date on which no source has them."""
        dates, flat = _dates(line), _flat(line)
        if len(dates) != 1:
            return []
        named = [s for s in self.schedule if s in flat]
        right = [s for s in named if dates <= self.schedule[s]]
        return [f'the exam "{s}" on that date (the sources have it on {", ".join(f"{d:02d}.{m:02d}.{y}" for d, m, y in sorted(self.schedule[s]))})'
                for s in named if s not in right and not any(s in r for r in right)]

    def problems(self, line):
        """Everything in one line of an answer that the sources do not contain."""
        bad = []
        line = _hyphens(line)
        bad += [f'the guess "{g}"' for g in GUESS.findall(line) if g.lower() not in self.text.lower()]
        if ELSEWHERE.search(line) and "vjit.edu.in" not in line:
            bad.append("advice to use another website or ranking (only the college may be suggested)")
        for m in OPTION_LIST.finditer(URL.sub(" ", line)):
            named = set(re.findall(OPTION, m[0]))
            if not any(named <= row for row in self.options):
                bad.append(f"the list {m[0]} (no single row has exactly these options; copy the list from the row asked about)")
        bad += self.wrong_dates(line)
        line = re.sub(r"\[\d+(?:\s*,\s*\d+)*\]", " ", line)  # citations
        line = re.sub(r"^\s*(?:#+\s*)?\d+[.)]\s", " ", line)  # list numbering
        for u in URL.findall(line):
            if u.rstrip(".,;:") not in self.text:
                bad.append(u)
        line = URL.sub(" ", line)
        for e in EMAIL.findall(line):
            if e.lower() not in self.text.lower():
                bad.append(e)
        line = EMAIL.sub(" ", line)
        if found := SUPERLATIVE.search(line):
            # "20 LPA" on the website does not make it the highest: the website must use that word next to the number.
            near = [_numbers(self.text[max(0, m.start() - 150):m.end() + 150]) for m in re.finditer(rf"\b{found[0]}\b", self.text, re.I)]
            values = _numbers(_without_dates(re.sub(r"\b20\d\d(?:\s?[-–]\s?\d{2,4})?\b", " ", line)))
            if values and not any(values & n for n in near):
                bad.append(f'the claim "{found[0]}" (the sources do not call this value the {found[0].lower()})')
        for n in NAME.findall(line):
            words = [re.sub(r"['’]s$", "", w) for w in re.findall(r"[A-Za-z'’]+", n)]  # "Swetha's" is Swetha
            words = [w for w in words if len(w) > 2]
            if any(w.lower() not in self.text.lower() for w in words):
                bad.append(n.strip())
        line = _full_years(line)
        for d, m, y in _dates(line) - self.dates:
            bad.append(f"{d:02d}.{m:02d}.{y}")
        for m, y in _month_years(line) - self.month_years:
            bad.append(f"{list(MONTHS)[m - 1].title()} {y}")
        for phone in re.findall(r"\+?\d[\d ()-]{8,}\d", line):
            if _dates(phone) or re.search(r"\b20\d\d\b", phone):
                continue
            if re.sub(r"\D", "", phone) not in self.digits:
                bad.append(phone)
            line = line.replace(phone, " ")
        for m in NUMBER.finditer(line):
            n = m[0].replace(",", "").rstrip(".")
            n = n.lstrip("0") or "0"
            money = re.search(r"(₹|rs\.?|inr)\s*$", line[:m.start()], re.I) or re.match(r"\s*(%|lpa|lakh|crore)", line[m.end():], re.I)
            counting = n.isdigit() and int(n) <= 12 and not money  # "8 branches": a count of listed items
            known = self.amounts if money else self.numbers
            if n not in known and not counting:
                bad.append(m[0])
        return list(dict.fromkeys(bad))


def check(answer, sources):
    return [p for line in answer.splitlines() for p in sources.problems(line)]


CITES = re.compile(r"\[\d+(?:\s*,\s*\d+)*\]")


ABSENT = re.compile(r"\b(?:do(?:es)?\s+not|don't|doesn't|did\s+not)\s+(?:state|mention|list|give|contain|provide|include|say|show)\b"
                    r"|\bcould\s+not\s+find\b|\bno\s+(?:information|details?|mention)\b", re.I)


def bare_absence(text):
    """Remove citations from sentences that only say something is missing: a page cannot be the source of a gap."""
    out = []
    for line in text.split("\n"):
        parts = _sentences(line) if line.strip() else [line]
        parts = [re.sub(r"\s*" + CITES.pattern, "", p) if ABSENT.search(p) and not re.search(r"\d", CITES.sub("", p)) else p
                 for p in parts]
        out.append(" ".join(parts))
    return "\n".join(out)


def _sentences(line):
    """A line of prose in sentences; "Dr.", "Rs." and initials such as "T." do not end one."""
    parts = []
    for piece in re.split(r"(?<=[.!?])\s+(?=[A-Z\d₹])", line):
        if parts and re.search(r"\b(?:Dr|Mr|Mrs|Ms|Prof|Rs|No|St|Sri|Smt|[A-Z])\.$", parts[-1]):
            parts[-1] += " " + piece
        else:
            parts.append(piece)
    return parts


def _keep(line, sources):
    """The line, or only its supported sentences; a table row or list item stays whole or goes."""
    if not sources.problems(line):
        return line
    if "|" in line or re.match(r"\s*([-*•]|\d+[.)])\s", line):
        return None
    good = [s for s in _sentences(line) if not sources.problems(s)]
    if not good:
        return None
    text = " ".join(good)
    if not CITES.search(text) and (cites := CITES.findall(line)):
        text += " " + " ".join(dict.fromkeys(cites))  # keep the line's sources
    return text


def prune(answer, sources):
    """Last resort: drop every sentence that still holds something unsupported."""
    kept = [k for l in answer.splitlines() if (k := _keep(l, sources)) is not None]
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()
    # A heading or table header with nothing under it says nothing.
    body = [l for l in text.splitlines() if l.strip() and not re.match(r"^\s*(#|\|?[\s:|-]+\|?$|\*\*[^*]+\*\*:?$)", l)]
    return text if body else ""


REVIEW = """You check a draft answer about VJIT against website sources. Be strict and literal.
List every problem:
- a statement the sources do not directly say (including guesses such as "likely", general knowledge, explanations and assumptions)
- calling something the highest, best, first or only when the sources do not use that word for it
- a value attached to the wrong row, column, branch, person, date or condition
- something said to apply to all when the sources list it only for some
- an alternative left out: two rows for the same branch or date with different values are both valid options and both must be given;
  so "A or B" for a date is right when one row of that branch has A and another row of that branch has B on that same date,
  and joining such rows in one line is not a problem
- advice to use other websites, rankings or people that the sources do not mention
- facts about another college or university, even when a VJIT source mentions it
- something said to be missing from the website although the sources contain it
Saying that the information was not found, suggesting to call the college, the age of a source, reformatting dates, different wording with the same meaning, and leaving out details that were not asked for are not problems.
Reply with exactly OK if there are none. Otherwise list only real errors, at most 6, one line each, under 30 words:
the wrong text, then what the source says. Never list something that turns out to be right."""


def review_messages(context, question, draft):
    return [{"role": "system", "content": REVIEW},
            {"role": "user", "content": f"Sources:\n\n{context}\n\nQuestion: {question}\n\nDraft answer:\n{draft}"}]


EDIT = """Correct a draft answer. You get the sources, the draft with numbered lines, and the problems a check found.
Compare each problem with the sources; some may be mistaken. Reply only with the lines that must change, one per line, as
12| the full corrected line
12| DELETE
To split a line, repeat its number for each new line.
If a value stands on the wrong line, change both lines: take it off the wrong one and add it to the right one. Never lose a correct value:
when two rows of the same branch and regulation have different values for one date, keep both, joined by "or".
If a source gives the fact without naming the exact course or group asked about, keep the fact and say what the source
calls it (for example "the fee notice for 2026-2027 says"); never say the website lacks what a source contains.
Do not explain. Use only facts written in the sources. Keep the line's formatting and citations. If nothing needs changing, reply NONE."""


def edit_messages(context, question, draft, notes):
    numbered = "\n".join(f"{i}| {l}" for i, l in enumerate(draft.splitlines(), 1))
    return [{"role": "system", "content": EDIT},
            {"role": "user", "content": f"Sources:\n\n{context}\n\nQuestion: {question}\n\nDraft:\n{numbered}\n\nProblems:\n{notes}"}]


def apply_edits(draft, edits):
    """Numbers past the end of the draft, or used twice, are extra lines: they are added, never dropped."""
    lines = dict(enumerate(([l] for l in draft.splitlines()), 1))
    changed, last = set(), None
    for row in edits.splitlines():
        if m := re.match(r"^\s*(\d+)\| ?(.*)$", row):
            last, text = int(m[1]), m[2]
            new = [] if text.strip() == "DELETE" else [text]
            lines[last] = lines[last] + new if last in changed else new
            changed.add(last)
        elif last is not None and lines[last] and row.strip():
            lines[last].append(row)  # a corrected line that needed more than one row
    return "\n".join(l for n in sorted(lines) for l in lines[n]).strip()


def lost_dates(draft, fixed, sources):
    """Dates on faultless lines of the draft that a correction left out."""
    good = "\n".join(l for l in draft.splitlines() if not sources.problems(l))
    return _dates(good) - _dates(fixed)


def is_ok(review, draft=""):
    """True for "OK", and for a review that only repeats the draft: it names no problem."""
    echo = re.sub(r"[\W_]*ok[\W_]*$", "", re.sub(r"\[\d+\]", "", review).strip(), flags=re.I)  # the draft repeated, sometimes with "OK" after it
    words = re.sub(r"[^a-z0-9]", "", re.sub(r"\[\d+\]|^\s*\d+[.)]", "", echo.lower(), flags=re.M))
    if draft and len(words) > 20 and words in _flat(re.sub(r"\[\d+\]", "", draft)):
        return True
    return re.sub(r"[^a-z]", "", review.lower())[:3] in ("ok", "okt") or review.strip().upper().startswith("OK")
