"""Read the curriculum drafts under ``curriculum/`` for ``import_curriculum``.

A draft is a markdown file cut into parts by ``=== MARKER ===`` lines. Lesson
bodies use a small set of markdown (paragraphs, bold, italic, lists, quotes
and tables), which ``to_html`` turns into the HTML the lesson editor stores.
Anything unexpected raises ``DraftError`` so a bad file is never half imported.
"""
import re
from html import escape

MARKER = re.compile(r"^===\s*(.+?)\s*===\s*$")
QUESTION_PART = re.compile(r"^(QUESTION|POINTS|OPTIONS|CORRECT|EXPLANATION):\s*(.*)$")
BULLET = re.compile(r"^-\s+(.*)$")
NUMBER = re.compile(r"^(\d+)\.\s+(.*)$")
TABLE_RULE = re.compile(r"^\|[\s:|-]+\|$")
URL = re.compile(r"https?://\S+")

BLOCK_KINDS = {"KEY CONCEPT": "text", "WORKED EXAMPLE": "example", "IMPORTANT NOTE": "notice"}


class DraftError(ValueError):
    """A draft file that does not have the expected shape."""


def _parts(text):
    """The (marker, text) pairs of a draft."""
    parts = []
    for line in text.splitlines():
        marker = MARKER.match(line)
        if marker:
            parts.append((marker.group(1), []))
        elif parts:
            parts[-1][1].append(line)
    return [(marker, "\n".join(lines).strip()) for marker, lines in parts]


def _inline(text):
    text = escape(text.strip(), quote=False)
    text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
    return re.sub(r"(?<!\*)\*([^*\s][^*]*)\*(?!\*)", r"<em>\1</em>", text)


def _table(lines):
    rows = [[_inline(cell) for cell in line.strip().strip("|").split("|")]
            for line in lines if not TABLE_RULE.match(line.strip())]
    head = "".join(f'<th scope="col">{cell}</th>' for cell in rows[0])
    body = "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows[1:])
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def to_html(text):
    """Turn a draft body into lesson HTML."""
    out, lines, i = [], [line.rstrip() for line in text.splitlines()], 0

    def take(test):
        nonlocal i
        start = i
        while i < len(lines) and test(lines[i]):
            i += 1
        return lines[start:i]

    def special(line):
        return line.startswith(("|", ">")) or BULLET.match(line) or NUMBER.match(line)

    def items(pattern):
        """List items, each with its wrapped lines; blank lines may sit between items."""
        nonlocal i
        found = []
        while i < len(lines):
            match = pattern.match(lines[i])
            if match:
                found.append(match.groups()[-1])
                i += 1
            elif found and lines[i] and lines[i - 1] and not special(lines[i]):
                found[-1] += " " + lines[i].strip()
                i += 1
            elif not lines[i] and i + 1 < len(lines) and pattern.match(lines[i + 1]):
                i += 1
            else:
                break
        return "".join(f"<li>{_inline(item)}</li>" for item in found)

    while i < len(lines):
        line = lines[i]
        number = NUMBER.match(line)
        if not line:
            i += 1
        elif line.startswith("|"):
            out.append(_table(take(lambda value: value.startswith("|"))))
        elif line.startswith(">"):
            quote = "\n".join(value[1:].strip() for value in take(lambda value: value.startswith(">")))
            paragraphs = [part for part in re.split(r"\n\s*\n", quote) if part.strip()]
            out.append("<blockquote>" + "".join(
                f"<p>{'<br>'.join(_inline(row) for row in part.strip().splitlines())}</p>" for part in paragraphs
            ) + "</blockquote>")
        elif BULLET.match(line):
            out.append(f"<ul>{items(BULLET)}</ul>")
        elif number:
            start = "" if number.group(1) == "1" else f' start="{number.group(1)}"'
            out.append(f"<ol{start}>{items(NUMBER)}</ol>")
        else:
            rows = take(lambda value: bool(value) and not special(value))
            out.append(f"<p>{'<br>'.join(_inline(row) for row in rows)}</p>")
    return "".join(out)


def _question(text, where):
    fields, current = {}, None
    for line in text.splitlines():
        part = QUESTION_PART.match(line)
        if part:
            current = part.group(1)
            fields[current] = [part.group(2)] if part.group(2) else []
        elif current:
            fields[current].append(line)
    try:
        options = [NUMBER.match(line.strip()).group(2).strip() for line in fields["OPTIONS"] if line.strip()]
        question = {
            "prompt": "\n".join(fields["QUESTION"]).strip(),
            "points": int("".join(fields["POINTS"])),
            "options": options,
            "correct": int("".join(fields["CORRECT"])),
            "explanation": "\n".join(fields["EXPLANATION"]).strip(),
        }
    except (KeyError, ValueError, AttributeError) as exc:
        raise DraftError(f"{where}: the question is not laid out as expected.") from exc
    if len(options) != 4 or not 1 <= question["correct"] <= 4 or not question["prompt"]:
        raise DraftError(f"{where}: needs a question, four options and one correct answer.")
    # Questions are shown as plain text, so markdown would reach the student.
    if "**" in "".join([question["prompt"], question["explanation"], *options]):
        raise DraftError(f"{where}: has ** marks, which students would see.")
    return question


def _resources(text):
    """(title, url) pairs, and the lines that point to a file we cannot attach."""
    found, files = [], []
    for line in text.splitlines():
        bullet = BULLET.match(line)
        if not bullet:
            continue
        # "… File: name.pdf" names a file on the author's computer: keep the
        # reference, never the file name.
        entry = re.sub(r"\s*\bFile: \S+$", "", bullet.group(1).strip())
        url = URL.search(entry)
        if url:
            found.append((entry.replace(url.group(), "").strip(), url.group()))
        elif "(file:" in entry:
            files.append(entry)
        else:
            found.append((entry, ""))
    return found, files


def read_lesson(path):
    text = path.read_text(encoding="utf-8")
    title = re.search(r"^# Lesson [\d.]+:\s*(.+)$", text, re.M)
    lesson = {"title": title.group(1).strip() if title else "", "summary": "", "objectives": "",
              "blocks": [], "questions": [], "resources": [], "files": []}
    for marker, body in _parts(text):
        if marker in ("SUMMARY",):
            lesson["summary"] = body
        elif marker == "OBJECTIVES":
            lesson["objectives"] = "\n".join(BULLET.sub(r"\1", line) for line in body.splitlines() if line.strip())
        elif marker in BLOCK_KINDS:
            block = re.match(r"HEADING:\s*(.+?)\nBODY:\s*\n(.+)$", body, re.S)
            if not block:
                raise DraftError(f"{path.name}: a {marker} has no heading or body.")
            lesson["blocks"].append((BLOCK_KINDS[marker], block.group(1).strip(), to_html(block.group(2))))
        elif marker.startswith("MCQ"):
            lesson["questions"].append(_question(body, f"{path.name} {marker}"))
        elif marker.startswith("RESOURCES"):
            lesson["resources"], lesson["files"] = _resources(body)
        elif not marker.startswith("FACTS"):  # instructor-only, never imported
            raise DraftError(f"{path.name}: unknown part “{marker}”.")
    if not all(lesson[key] for key in ("title", "summary", "objectives", "blocks", "questions")):
        raise DraftError(f"{path.name}: a title, summary, objectives, section or question is missing.")
    return lesson


def read_descriptions(path):
    """Module title -> description, from lines like "1. **Title.** Text"."""
    found = dict(re.findall(r"^\d+\. \*\*(.+?)\.\*\* (.+)$", path.read_text(encoding="utf-8"), re.M))
    if not found:
        raise DraftError(f"{path.name}: no module descriptions found.")
    return {title: text.strip() for title, text in found.items()}


def read_questions(path):
    """The questions of a module test or a final exam, with their module and lesson numbers."""
    questions = []
    for marker, body in _parts(path.read_text(encoding="utf-8")):
        source = re.search(r"lesson (\d+)\.(\d+)$", marker)
        if not source:
            raise DraftError(f"{path.name}: “{marker}” does not name its lesson.")
        question = _question(body, f"{path.name} {marker}")
        question["module"], question["lesson"] = int(source.group(1)), int(source.group(2))
        questions.append(question)
    if not questions:
        raise DraftError(f"{path.name}: no questions found.")
    return questions
