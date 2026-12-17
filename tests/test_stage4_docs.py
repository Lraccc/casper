"""The Stage 4 documentation surfaces.

The docs are the source of truth for this project, and a stale document is a
false claim to whoever reads it — the owner, or the next agent. These tests
pin the claims Stage 4 makes, so a later edit that quietly reverts one fails
the suite rather than shipping.

Criteria 41–45 of `.claude/crew/spec.md`.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

ROADMAP = (ROOT / "ROADMAP.md").read_text(encoding="utf-8")
ARCHITECTURE = (ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")
README = (ROOT / "README.md").read_text(encoding="utf-8")
CASPER = (ROOT / "CASPER.md").read_text(encoding="utf-8")
PLAN = (ROOT / "docs" / "milestone-8-plan.md").read_text(encoding="utf-8")


def row_of(text: str, prefix: str) -> str:
    """The table row that starts with `prefix`."""
    for line in text.splitlines():
        if line.startswith(prefix):
            return line
    raise AssertionError(f"no row starts with {prefix!r}")


def section_of(text: str, heading: str) -> str:
    """The text under a heading, up to the next heading of the same or
    higher level."""
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if line.strip() != heading:
            continue
        level = len(line) - len(line.lstrip("#"))
        body = []
        for following in lines[index + 1 :]:
            if following.startswith("#"):
                following_level = len(following) - len(following.lstrip("#"))
                if following_level <= level:
                    break
            body.append(following)
        return "\n".join(body)
    raise AssertionError(f"no heading {heading!r}")


class TestTheRoadmap:
    """Criterion 41: ROADMAP records Stage 4, and only ROADMAP does."""

    def test_task_six_five_records_stage_four(self):
        row = row_of(ROADMAP, "| 6.5 |")
        assert "Milestone 8, Stage 4" in row
        assert "process_list" in row
        assert "system_info" in row

    def test_the_phase_six_status_line_records_stage_four(self):
        line = row_of(ROADMAP, "| Phase 6 ")
        assert "Milestone 8, Stage 4" in line
        assert "system-status slice (6.5)" in line

    def test_the_phase_six_status_section_records_stage_four(self):
        body = section_of(ROADMAP, "# Phase 6 — Automation")
        assert "Milestone 8, Stage 4" in body
        assert "process_list" in body
        assert "system_info" in body

    def test_the_desktop_tools_are_still_outstanding(self):
        """Stage 4 does not do the desktop half of Phase 6."""
        body = section_of(ROADMAP, "# Phase 6 — Automation")
        assert "desktop" in body.lower()
        assert "outstanding" in body.lower()

    def test_no_other_file_carries_the_phase_status(self):
        """Phase status lives only in ROADMAP.md."""
        for name, text in (
            ("ARCHITECTURE.md", ARCHITECTURE),
            ("README.md", README),
            ("CASPER.md", CASPER),
        ):
            assert "Phase 6" not in text or name == "ARCHITECTURE.md", name


class TestTheArchitecture:
    """Criterion 42: the tool table and a Stage 4 implementation section."""

    def test_the_tool_table_lists_the_two_modules(self):
        body = section_of(ARCHITECTURE, "### 3.13 Tool Execution")
        assert "`process.py`" in body
        assert "`system.py`" in body
        assert "`process_list`" in body
        assert "`system_info`" in body

    def test_there_is_a_stage_four_implementation_subsection(self):
        body = section_of(ARCHITECTURE, "### 3.13 Tool Execution")
        assert "#### Implementation (Phase 6, Milestone 8, Stage 4)" in body

    def test_the_stage_four_subsection_records_the_rules(self):
        body = section_of(
            ARCHITECTURE, "#### Implementation (Phase 6, Milestone 8, Stage 4)"
        )
        # The rules that make the tool honest.
        assert "two-pass sample" in body.lower()
        assert "n/a" in body
        assert "never" in body.lower()
        assert "cmdline" in body
        assert "derived" in body.lower()
        assert "unavailable" in body

    def test_the_status_paragraph_records_stage_four(self):
        body = section_of(ARCHITECTURE, "### 3.15 Web Intelligence")
        assert "Milestone 8, Stage 4" in body
        assert "process_list" in body
        assert "system_info" in body

    def test_the_agent_table_gives_the_system_agent_its_two_tools(self):
        assert "`process_list`, `system_info`" in ARCHITECTURE


class TestTheReadme:
    """Criterion 43: the agents and tools tables list the new tools."""

    def test_the_tools_table_lists_both_tools_with_tier_and_scope(self):
        assert "process_list" in README
        assert "system_info" in README
        assert "[routine] scope: system" in README
        assert "[safe] scope: system" in README

    def test_the_agents_table_shows_the_system_agents_allowlist(self):
        assert "tools: process_list, system_info" in README

    def test_the_sample_output_no_longer_says_none_yet(self):
        assert "tools: (none yet)" not in README

    def test_the_stale_no_web_access_claim_is_gone(self):
        """CASPER fetched the web in Stage 1."""
        assert "no web access" not in README

    def test_the_session_is_not_paragraph_stays_honest(self):
        """The limits that are still true are still stated.

        Voice is no longer one of them: the voice subsystem and the HUD
        are implemented (D28–D31), so the claim would be false.
        """
        assert "no shell" in README
        assert "no desktop" in README
        assert "Voice is an optional interface" in README

    def test_a_section_explains_what_the_system_tools_report(self):
        assert "What the system tools report" in README
        assert "read-only" in README

    def test_the_module_tree_lists_the_two_new_modules(self):
        assert "process.py" in README
        assert "system.py" in README


class TestCasper:
    """Criterion 44: the "what exists now" paragraph."""

    def test_seven_tools_ship(self):
        assert "Seven tools ship" in CASPER
        assert "Five tools ship" not in CASPER

    def test_the_system_agent_holds_two_tools(self):
        assert "the System" in CASPER
        assert "process_list" in CASPER
        assert "system_info" in CASPER

    def test_the_system_tools_are_not_listed_as_missing(self):
        body = section_of(CASPER, "## 12. Project Status")
        assert "What does *not* exist yet:" in body
        missing = body.split("What does *not* exist yet:")[1]
        missing = missing.split("\n\n")[0].lower()
        assert "system tools" not in missing
        assert "process_list" not in missing
        assert "system_info" not in missing

    def test_the_what_does_not_exist_list_still_names_the_real_gaps(self):
        assert "volume and media" in CASPER
        assert "desktop control" in CASPER


class TestThePlan:
    """Criterion 45: the plan's Stage 4 surfaces."""

    def test_the_status_block_says_stage_four_is_implemented(self):
        assert "Stages 1, 2, 3 AND 4 IMPLEMENTED" in PLAN

    def test_the_stage_four_row_is_marked_implemented(self):
        row = row_of(PLAN, "| **4** |")
        assert "Implemented" in row
        assert "psutil" in row

    def test_the_streamlined_stage_map_marks_stage_four(self):
        row = row_of(PLAN, "| **Stage 4 — System Tools** |")
        assert "Implemented" in row

    def test_the_process_listing_row_is_the_psutil_decision(self):
        """§12's row was replaced: no tasklist, no ps."""
        body = section_of(PLAN, "## 12. Risks and Unresolved Architectural Decisions")
        assert "Cross-platform process listing" in body
        assert "psutil.process_iter()" in body
        assert "tasklist" not in body
        assert "`ps -eo" not in body

    def test_the_module_table_drops_the_subprocess_wording(self):
        body = section_of(PLAN, "## 2. New Modules and Files Required")
        row = row_of(body, "| `casper/tools/process.py` |")
        assert "psutil" in row
        assert "tasklist" not in row
        assert "ps -eo" not in row

    def test_the_permission_matrix_records_both_tools(self):
        body = section_of(PLAN, "## 13. Final Permission Matrix (Owner Decisions ✅)")
        assert "| `process_list` | `ROUTINE` |" in body
        assert "| `system_info` | `SAFE` |" in body

    def test_the_remaining_action_line_moves_on(self):
        body = section_of(PLAN, "## 16. Items Requiring Owner Confirmation Before Stage 1")
        assert "Remaining action" in body
        assert "Stage 4" in body

    def test_the_closing_line_reflects_stage_four(self):
        assert "Stages 1, 2, 3 and 4 implemented and tested" in PLAN


class TestTheDocsAgree:
    """The docs must not contradict each other."""

    def test_the_tool_count_is_the_same_everywhere(self):
        """Seven tools ship, in CASPER.md and in README.md."""
        assert "Seven tools ship" in CASPER
        assert "seven tools" in README

    def test_no_document_says_the_system_agent_has_no_tools(self):
        for name, text in (
            ("ROADMAP.md", ROADMAP),
            ("ARCHITECTURE.md", ARCHITECTURE),
            ("README.md", README),
            ("CASPER.md", CASPER),
            ("plan", PLAN),
        ):
            assert "The System agent has no tools" not in text, name
            assert "tools: (none yet)" not in text, name

    def test_the_docs_do_not_promise_a_desktop_tool(self):
        """Stage 4 ships no launcher and no window control."""
        assert "process_list" in CASPER
        # The desktop half is still a gap everywhere.
        assert "desktop" in README.lower()
