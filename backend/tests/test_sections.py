"""Sections of a Markdown document.

Requirements checked here:
- a section runs from its heading to the next heading of any level; subsections are separate sections;
- ATX and setext headings count; headings in code blocks, HTML blocks, block quotes and lists do not start a section;
- text before the first heading is the section `_preamble`; a document without text before the first
  heading has no preamble; an empty document has no sections;
- front matter (`---` ... `---` at the very start) belongs to the preamble and is never read as a heading;
- the identifier is `#` and the heading text as written; a repeated heading gets ` (2)`, ` (3)`, ...;
- the text of a section is exactly the source after its heading line(s), and the line ranges cover the
  document without gaps, so that a section can later be replaced in place.
"""

from __future__ import annotations

from ariadne_doc_assistant.sections import PREAMBLE, parse_sections

DOC = """Intro line.

# Payments

How payments work.

## Payment time limit

Unpaid orders are cancelled after 30 seconds.

### Details

More.

## Retries
Up to 3 retries.
"""


def test_sections_run_from_heading_to_next_heading_of_any_level() -> None:
    sections = parse_sections(DOC)
    assert [s.id for s in sections] == [PREAMBLE, "#Payments", "#Payment time limit", "#Details", "#Retries"]
    assert [s.level for s in sections] == [None, 1, 2, 3, 2]
    assert [s.heading for s in sections] == [None, "Payments", "Payment time limit", "Details", "Retries"]
    by_id = {s.id: s for s in sections}
    assert by_id[PREAMBLE].text == "Intro line.\n\n"
    assert by_id["#Payments"].text == "\nHow payments work.\n\n"
    assert by_id["#Payment time limit"].text == "\nUnpaid orders are cancelled after 30 seconds.\n\n"
    assert by_id["#Retries"].text == "Up to 3 retries.\n"


def test_line_ranges_cover_the_document_without_gaps() -> None:
    sections = parse_sections(DOC)
    lines = DOC.splitlines(keepends=True)
    assert sections[0].start_line == 0
    assert sections[-1].end_line == len(lines)
    for before, after in zip(sections, sections[1:]):
        assert before.end_line == after.start_line
    for section in sections:
        assert "".join(lines[section.body_line:section.end_line]) == section.text
    assert "".join(lines[sections[2].start_line:sections[2].body_line]) == "## Payment time limit\n"


def test_setext_headings_count() -> None:
    doc = "Payments\n========\n\nText.\n\nLimits\n------\nMore.\n"
    sections = parse_sections(doc)
    assert [(s.id, s.level) for s in sections] == [("#Payments", 1), ("#Limits", 2)]
    assert sections[0].text == "\nText.\n\n"
    assert sections[1].body_line - sections[1].start_line == 2  # the heading takes two lines


def test_headings_in_code_html_quotes_and_lists_do_not_start_a_section() -> None:
    doc = (
        "# Configuration\n"
        "\n"
        "```yaml\n"
        "# timeout_seconds: 30\n"
        "```\n"
        "\n"
        "    # indented code\n"
        "\n"
        "<div>\n"
        "# not a heading in HTML\n"
        "</div>\n"
        "\n"
        "> # quoted heading\n"
        "\n"
        "- # heading in a list item\n"
        "\n"
        "## Next\n"
    )
    sections = parse_sections(doc)
    assert [s.id for s in sections] == ["#Configuration", "#Next"]
    assert "# timeout_seconds: 30" in sections[0].text
    assert "> # quoted heading" in sections[0].text


def test_no_preamble_when_the_document_starts_with_a_heading_or_only_blank_lines() -> None:
    assert [s.id for s in parse_sections("# A\ntext\n")] == ["#A"]
    sections = parse_sections("\n\n# A\ntext\n")
    assert [s.id for s in sections] == ["#A"]
    assert sections[0].start_line == 0  # the blank lines belong to the first section, nothing is lost


def test_document_without_headings_is_one_preamble() -> None:
    sections = parse_sections("Just text.\nMore text.\n")
    assert [(s.id, s.text) for s in sections] == [(PREAMBLE, "Just text.\nMore text.\n")]


def test_empty_document_has_no_sections() -> None:
    assert parse_sections("") == []
    assert parse_sections("\n \n") == []


def test_front_matter_belongs_to_the_preamble() -> None:
    doc = "---\ntitle: Payments\nweight: 2\n---\n\n# Payments\nText.\n"
    sections = parse_sections(doc)
    assert [s.id for s in sections] == [PREAMBLE, "#Payments"]
    assert sections[0].text == "---\ntitle: Payments\nweight: 2\n---\n\n"


def test_a_thematic_break_later_in_the_document_is_not_front_matter() -> None:
    doc = "# A\ntext\n\n---\n\n# B\n"
    assert [s.id for s in parse_sections(doc)] == ["#A", "#B"]


def test_repeated_headings_are_numbered_in_order() -> None:
    doc = "# Setup\na\n## Example\nb\n# Usage\nc\n## Example\nd\n## Example\ne\n"
    assert [s.id for s in parse_sections(doc)] == [
        "#Setup", "#Example", "#Usage", "#Example (2)", "#Example (3)",
    ]


def test_heading_text_is_kept_as_written() -> None:
    doc = "## The `timeout_seconds` *value* ##\ntext\n"
    section = parse_sections(doc)[0]
    assert section.heading == "The `timeout_seconds` *value*"
    assert section.id == "#The `timeout_seconds` *value*"


def test_windows_line_endings_are_kept() -> None:
    doc = "# A\r\nline one\r\n# B\r\nline two\r\n"
    sections = parse_sections(doc)
    assert [s.id for s in sections] == ["#A", "#B"]
    assert sections[0].text == "line one\r\n"


# --- parts of a long section ----------------------------------------------------------------------

ROWS = "".join(f"| `option{n}` | The value {n} of the option. |\n" for n in range(30))
TABLE_DOC = "# Options\n\nAll options.\n\n| Option | Description |\n|---|---|\n" + ROWS + "\n## Next\n\nText.\n"
LIST_DOC = "# Steps\n\n" + "".join(f"- Step {n}: run the command number {n}.\n" for n in range(30)) + "\n# End\n"


def source(doc: str, section) -> str:
    return "".join(doc.splitlines(keepends=True)[section.start_line:section.end_line])


def test_a_long_section_is_split_into_parts_that_cover_it_exactly() -> None:
    sections = parse_sections(TABLE_DOC, limit=300)
    lines = TABLE_DOC.splitlines(keepends=True)
    parts = [s for s in sections if s.id.startswith("#Options")]
    assert len(parts) > 2
    assert "".join(source(TABLE_DOC, s) for s in parts) == "".join(lines[:sections[-1].start_line])
    for before, after in zip(sections, sections[1:]):
        assert before.end_line == after.start_line
    for section in sections:
        assert "".join(lines[section.body_line:section.end_line]) == section.text
    assert all(len(source(TABLE_DOC, s)) <= 300 for s in parts)


def test_the_first_part_keeps_the_section_and_later_parts_have_no_heading_line() -> None:
    parts = [s for s in parse_sections(TABLE_DOC, limit=300) if s.id.startswith("#Options")]
    first, later = parts[0], parts[1:]
    assert (first.id, first.heading, first.level) == ("#Options", "Options", 1)
    assert [s.id for s in later] == [f"#Options (part {n})" for n in range(2, len(parts) + 1)]
    assert [s.heading for s in later] == [f"Options (part {n})" for n in range(2, len(parts) + 1)]
    assert all(s.level is None and s.body_line == s.start_line for s in later)


def test_a_table_is_split_between_rows() -> None:
    parts = [s for s in parse_sections(TABLE_DOC, limit=300) if s.id.startswith("#Options")]
    assert "| Option | Description |\n|---|---|\n" in parts[0].text
    for part in parts[1:]:
        assert part.text.startswith("| `option")


def test_a_list_is_split_between_items() -> None:
    parts = [s for s in parse_sections(LIST_DOC, limit=200) if s.id.startswith("#Steps")]
    assert len(parts) > 1
    for part in parts[1:]:
        assert part.text.startswith("- Step ")


def test_a_single_block_longer_than_the_limit_is_not_split() -> None:
    code = "```yaml\n" + "".join(f"key{n}: value{n}\n" for n in range(40)) + "```\n"
    doc = "# Example\n\n" + code
    assert [s.id for s in parse_sections(doc, limit=100)] == ["#Example"]


def test_sections_within_the_limit_are_not_split() -> None:
    assert parse_sections(DOC, limit=len(DOC)) == parse_sections(DOC, limit=None)


def test_a_long_preamble_is_split_into_parts_without_a_heading() -> None:
    doc = "".join(f"Paragraph {n} of the introduction text.\n\n" for n in range(20)) + "# A\ntext\n"
    sections = parse_sections(doc, limit=200)
    parts = [s for s in sections if s.id.startswith(PREAMBLE)]
    assert len(parts) > 1
    assert parts[0].id == PREAMBLE
    assert all(s.heading is None and s.level is None for s in parts)


def test_part_identifiers_never_clash_with_headings() -> None:
    doc = TABLE_DOC + "\n# Options (part 2)\n\nA real heading with that text.\n"
    ids = [s.id for s in parse_sections(doc, limit=300)]
    assert len(ids) == len(set(ids))
    assert "#Options (part 2)" in ids
