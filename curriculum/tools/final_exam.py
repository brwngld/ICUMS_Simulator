"""Check the two final exams and compile them into Word review copies.

    python curriculum/tools/final_exam.py                 check and build both
    python curriculum/tools/final_exam.py customs         only one of them

Reads:   curriculum/drafts/final-exam.md, curriculum/customs/drafts/final-exam.md
Writes:  "Final Exam - <Course>.docx" in the matching docx folder

An exam has 60 questions: one for each lesson, so four for each module, in
lesson order. The questions use the customs assessment format and are checked
with the same rules. A copy is built only when the check finds nothing.

This checks structure only. It can't tell whether a fact or an answer is right.
"""
from __future__ import annotations

import re
import sys
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path

CURRICULUM = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(CURRICULUM / "customs" / "tools"), str(CURRICULUM / "tools")]

import build_docx  # noqa: E402
import build_docx_customs as customs  # noqa: E402
import qa_customs  # noqa: E402

EXAMS = {
    "logistics": (CURRICULUM, "Logistics", build_docx.MODULES),
    "customs": (CURRICULUM / "customs", "Customs", customs.MODULES),
}
LESSONS = [f"{module}.{lesson}" for module in range(1, 16) for lesson in range(1, 5)]
MAX_OPTION = 600  # the Theory Builder's limit for one option
TOO_ALIKE = 0.8


def plain(text: str) -> str:
    return re.sub(r"\W+", " ", text).lower().strip()


def existing_questions(drafts: Path):
    """Every lesson check and module test question: (file name, text)."""
    for path in sorted(drafts.glob("module-*/*.md")):
        for marker, payload in qa_customs.parse(path.read_text(encoding="utf-8")):
            if re.match(r"MCQ|PRACTICE QUESTION|ASSESSMENT Q", marker):
                yield path.name, plain(customs.parse_mcq(payload)["question"])


def check(path: Path, title: str):
    text = path.read_text(encoding="utf-8")
    problems, questions = [], []
    if not text.startswith(f"# {title} final exam\n"):
        problems.append(f"first line is not '# {title} final exam'")
    chunks = qa_customs.parse(text)
    if len(chunks) != len(LESSONS):
        problems.append(f"{len(chunks)} questions (expected {len(LESSONS)})")
    old = list(existing_questions(path.parent))
    if not old:
        problems.append("found no module questions to compare with")
    for i, ((marker, payload), lesson) in enumerate(zip(chunks, LESSONS), 1):
        label = f"Q{i}"
        want = f"FINAL EXAM Q{i} | MODULE {lesson.split('.')[0]} | LESSON {lesson}"
        if marker != want:
            problems.append(f"marker '{marker}' (expected '{want}')")
        qa_customs.check_mcq(payload, label, problems, "ABCD")
        q = customs.parse_mcq(payload)
        q["lesson"] = lesson
        if any(len(option) > MAX_OPTION for option in q["options"]):
            problems.append(f"{label}: an option is longer than {MAX_OPTION} characters")
        named = Counter(re.findall(r"\bAnswer ([A-D])\b", q["explanation"]))
        if set(named) != set("ABCD"):
            problems.append(f"{label}: the explanation doesn't discuss all four options")
        new = plain(q["question"])
        for name, question in old + [(f"Q{n}", plain(p["question"])) for n, p in enumerate(questions, 1)]:
            if SequenceMatcher(None, new, question).ratio() > TOO_ALIKE:
                problems.append(f"{label}: almost the same question as in {name}")
        questions.append(q)
    keys = Counter(q["correct"] for q in questions)
    if any(keys[n] != len(LESSONS) // 4 for n in range(1, 5)):
        problems.append(f"right answers are not spread evenly: {dict(sorted(keys.items()))}")
    return problems, questions


def build(out: Path, title: str, modules: dict, questions: list):
    doc = customs.Document()
    customs.style_setup(doc)
    doc.add_heading(f"{title} Final Exam", 0)
    note = doc.add_paragraph().add_run(
        f"Review copy. {len(questions)} questions, 1 point each, four for each module. Enter them "
        "as the course's final exam and choose the module under \"From module\" for every question. "
        "Ticks mark the correct answers: do not enter them."
    )
    note.italic = True
    module = None
    for i, q in enumerate(questions, 1):
        number = int(q["lesson"].split(".")[0])
        if number != module:
            module = number
            doc.add_heading(f"Module {module}: {modules[module][1]}", 1)
        label = doc.add_paragraph()
        label.add_run(f"Question {i} (from module {module}, lesson {q['lesson']})").bold = True
        label.paragraph_format.keep_with_next = True
        customs.add_mcq(doc, i, q, label="", names="ABCD")
    doc.save(out)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    names = sys.argv[1:] or list(EXAMS)
    if any(name not in EXAMS for name in names):
        sys.exit("usage: final_exam.py [logistics] [customs]")
    failed = False
    for name in names:
        root, title, modules = EXAMS[name]
        problems, questions = check(root / "drafts" / "final-exam.md", title)
        print(f"[{'ISSUES' if problems else 'OK'}] {name}: {len(questions)} questions")
        for problem in problems:
            print(f"    - {problem}")
        if problems:
            failed = True
            continue
        out = root / "docx" / f"Final Exam - {title}.docx"
        build(out, title, modules, questions)
        print(f"    wrote {out.name}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
