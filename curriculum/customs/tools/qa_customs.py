"""Structural QA sweep over the customs curriculum drafts (no model calls).

Checks the plain-English format of the December 2026 rewrite. Each lesson has a
summary, 4-5 objectives, 5 Key Concepts, 2 Worked Examples, 1-2 Important Notes,
3 MCQs, student resources and instructor sources, in that order. Each module has
4 lessons and a 12-question assessment, 3 questions per lesson, whose
explanations name the options A-D. Bodies may use the markdown that
`build_docx_customs.py` renders: bold, italic, lists, quotes and tables.

The word bands are set a little outside the range of the 60 rewritten lessons.
They catch a block that is empty, cut off or far too long, not a style choice.

This checks structure only. It can't tell whether a fact or an answer is right.

    python curriculum/customs/tools/qa_customs.py            all 15 modules
    python curriculum/customs/tools/qa_customs.py 13 14      only these modules
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DRAFTS = ROOT / "drafts"
MODULES = range(1, 16)
LESSONS = range(1, 5)

BANDS = {"KEY CONCEPT": (100, 270), "WORKED EXAMPLE": (110, 260), "IMPORTANT NOTE": (30, 160)}
COUNTS = {"KEY CONCEPT": (5, 5), "WORKED EXAMPLE": (2, 2), "IMPORTANT NOTE": (1, 2), "MCQ": (3, 3)}
TOTAL_BAND = (950, 1650)
SUMMARY_BAND = (20, 60)
OBJECTIVES_BAND = (4, 5)
EXPLANATION_BAND = (18, 100)
SECTION_ORDER = ["SUMMARY", "OBJECTIVES", "KEY CONCEPT", "WORKED EXAMPLE", "IMPORTANT NOTE", "MCQ", "RESOURCES", "FACTS"]

MARKER_RE = re.compile(r"^===\s*(.+?)\s*===\s*$")
MCQ_RE = re.compile(
    r"QUESTION:[ \t]*\n(?P<question>.+?)\n\s*"
    r"POINTS:[ \t]*(?P<points>\d+)[ \t]*\n\s*"
    r"OPTIONS:[ \t]*\n(?P<options>.+?)\n\s*"
    r"CORRECT:[ \t]*(?P<correct>\d+)[ \t]*\n\s*"
    r"EXPLANATION:[ \t]*\n(?P<explanation>.+)",
    re.S,
)


def words(text: str) -> int:
    return len(re.findall(r"\S+", text))


def outside(value: int, band: tuple) -> bool:
    return not band[0] <= value <= band[1]


def parse(text: str):
    """Split a draft into (marker, payload) chunks."""
    chunks, cur, buf = [], None, []
    for line in text.splitlines():
        m = MARKER_RE.match(line)
        if m:
            if cur:
                chunks.append((cur, "\n".join(buf).strip()))
            cur, buf = m.group(1).upper(), []
        elif cur:
            buf.append(line)
    if cur:
        chunks.append((cur, "\n".join(buf).strip()))
    return chunks


def section_kind(marker: str) -> str:
    """Reduce a marker to its SECTION_ORDER name, or return it unchanged."""
    if re.fullmatch(r"MCQ \d+", marker):
        return "MCQ"
    for name in ("RESOURCES", "FACTS"):
        if marker.startswith(name):
            return name
    return marker


def check_markup(text: str, label: str, problems: list):
    """Flag markup that the Word builder would print as plain characters."""
    if re.search(r"^\s*#", text, re.M):
        problems.append(f"{label}: markdown heading in the text")
    if "`" in text:
        problems.append(f"{label}: backtick in the text")
    if re.search(r"<[a-zA-Z/][^>]*>", text):
        problems.append(f"{label}: HTML tag in the text")
    if re.search(r"^\s*===", text, re.M):
        problems.append(f"{label}: broken === marker")
    for line in text.splitlines():
        if line.count("**") % 2:
            problems.append(f"{label}: bold not closed on one line: {line.strip()[:50]!r}")
    table = []
    for line in text.splitlines() + [""]:
        if line.lstrip().startswith("|"):
            table.append(line.strip().strip("|").count("|"))
        elif table:
            if len(set(table)) > 1:
                problems.append(f"{label}: table rows have different numbers of columns")
            table = []


def check_mcq(payload: str, label: str, problems: list, names: str):
    """Check one question. `names` is how its explanation calls the options."""
    m = MCQ_RE.fullmatch(payload)
    if not m:
        problems.append(f"{label}: needs QUESTION, POINTS, OPTIONS, CORRECT and EXPLANATION, in that order")
        return
    check_markup(payload, label, problems)
    if m["points"] != "1":
        problems.append(f"{label}: POINTS {m['points']} != 1")
    options = re.findall(r"^(\d+)\.[ \t]+(\S.*)$", m["options"], re.M)
    if [n for n, _ in options] != ["1", "2", "3", "4"]:
        problems.append(f"{label}: options are numbered {[n for n, _ in options]}")
    if len({text.strip().lower() for _, text in options}) != len(options):
        problems.append(f"{label}: two options are the same")
    correct, explanation = int(m["correct"]), m["explanation"].strip()
    if not 1 <= correct <= 4:
        problems.append(f"{label}: CORRECT {correct} is not 1-4")
    elif not re.match(rf"The correct answer is Answer {names[correct - 1]}\b", explanation):
        problems.append(f"{label}: explanation does not open with 'The correct answer is Answer {names[correct - 1]}'")
    for name in re.findall(r"\bAnswer ([A-Z]|\d+)\b", explanation):
        if name not in names:
            problems.append(f"{label}: explanation names Answer {name}, but the options are {names[0]}-{names[-1]}")
    n = words(explanation)
    if outside(n, EXPLANATION_BAND):
        problems.append(f"{label}: explanation {n} words (band {EXPLANATION_BAND[0]}-{EXPLANATION_BAND[1]})")


def check_lesson(path: Path, lesson: str):
    text = path.read_text(encoding="utf-8")
    problems, total = [], 0
    counts = dict.fromkeys(COUNTS, 0)
    if not re.match(rf"# Lesson {re.escape(lesson)}: \S", text):
        problems.append(f"first line is not '# Lesson {lesson}: <title>'")
    chunks = parse(text)
    kinds = [section_kind(marker) for marker, _ in chunks]
    for kind in dict.fromkeys(kinds):
        if kind not in SECTION_ORDER:
            problems.append(f"unknown section: {kind}")
    for kind in SECTION_ORDER:
        if kind not in COUNTS and kinds.count(kind) != 1:
            problems.append(f"{kinds.count(kind)} {kind} sections (expected 1)")
    known = [SECTION_ORDER.index(k) for k in kinds if k in SECTION_ORDER]
    if known != sorted(known):
        problems.append("sections are out of order")

    for kind, (marker, payload) in zip(kinds, chunks):
        if kind in BANDS:
            counts[kind] += 1
            label = f"{kind} {counts[kind]}"
            m = re.fullmatch(r"HEADING:[ \t]*(\S[^\n]*)\nBODY:[ \t]*\n(.*)", payload, re.S)
            if not m:
                problems.append(f"{label}: needs a HEADING line, then BODY")
                continue
            n = words(m[2])
            total += n
            if outside(n, BANDS[kind]):
                problems.append(f"{label}: {n} words (band {BANDS[kind][0]}-{BANDS[kind][1]})")
            check_markup(m[2], label, problems)
        elif kind == "MCQ":
            counts[kind] += 1
            if marker != f"MCQ {counts[kind]}":
                problems.append(f"{marker}: expected MCQ {counts[kind]}")
            check_mcq(payload, marker, problems, "1234")
        elif kind == "SUMMARY":
            n = words(payload)
            if outside(n, SUMMARY_BAND):
                problems.append(f"SUMMARY: {n} words (band {SUMMARY_BAND[0]}-{SUMMARY_BAND[1]})")
            check_markup(payload, kind, problems)
        elif kind in ("OBJECTIVES", "RESOURCES", "FACTS"):
            n = len(re.findall(r"^- \S", payload, re.M))
            if kind == "OBJECTIVES" and outside(n, OBJECTIVES_BAND):
                problems.append(f"OBJECTIVES: {n} items (band {OBJECTIVES_BAND[0]}-{OBJECTIVES_BAND[1]})")
            elif not n:
                problems.append(f"{kind}: no '- ' items")
            if kind != "FACTS":
                check_markup(payload, kind, problems)

    for kind, band in COUNTS.items():
        if outside(counts[kind], band):
            expected = str(band[0]) if band[0] == band[1] else f"{band[0]}-{band[1]}"
            problems.append(f"{counts[kind]} {kind} sections (expected {expected})")
    if outside(total, TOTAL_BAND):
        problems.append(f"lesson body {total} words (band {TOTAL_BAND[0]}-{TOTAL_BAND[1]})")
    return problems, (
        f"KC {counts['KEY CONCEPT']} / WE {counts['WORKED EXAMPLE']} / IN {counts['IMPORTANT NOTE']}, "
        f"{total}w, {counts['MCQ']} MCQs"
    )


def check_assessment(path: Path, module: int):
    text = path.read_text(encoding="utf-8")
    problems = []
    if not re.match(rf"# Module {module} assessment: \S", text):
        problems.append(f"first line is not '# Module {module} assessment: <title>'")
    chunks = parse(text)
    # Three questions per lesson, in lesson order.
    expected = [f"ASSESSMENT Q{i + 1} | LESSON {module}.{i // 3 + 1}" for i in range(12)]
    if len(chunks) != 12:
        problems.append(f"{len(chunks)} questions (expected 12)")
    for (marker, payload), want in zip(chunks, expected):
        if marker != want:
            problems.append(f"marker '{marker}' (expected '{want}')")
        check_mcq(payload, marker.split(" | ")[0], problems, "ABCD")
    return problems, f"{len(chunks)} questions"


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        modules = [int(a) for a in sys.argv[1:]] or list(MODULES)
    except ValueError:
        sys.exit("usage: qa_customs.py [module number ...]")
    if any(m not in MODULES for m in modules):
        sys.exit("module numbers go from 1 to 15")
    checked = bad = 0
    for module in modules:
        folder = DRAFTS / f"module-{module:02d}"
        jobs = [(folder / f"lesson-{module}.{n}.md", check_lesson, f"{module}.{n}") for n in LESSONS]
        jobs.append((folder / f"assessment-module-{module:02d}.md", check_assessment, module))
        for path, check, arg in jobs:
            problems, note = check(path, arg) if path.exists() else (["file is missing"], "not found")
            print(f"[{'ISSUES' if problems else 'OK'}] {path.relative_to(DRAFTS).as_posix()}: {note}")
            for p in problems:
                print(f"    - {p}")
            checked += 1
            bad += bool(problems)
    print(f"\n{checked} files checked, {bad} with issues")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
