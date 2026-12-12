#!/usr/bin/env python3
"""Every statement in the lint-tool installer that exists to refuse."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _lint_tool_refusals import (  # noqa: E402
    no_pin, no_wheel, oversize_wheel, recorded_missing,
    recorded_outside_the_tool_dir,
    several_pins, too_many_wheels, unreadable_requirements, unreadable_wheel)


def test_a_requirements_file_the_installer_cannot_read_is_refused(tmp):
    del tmp
    unreadable_requirements()


def test_a_requirements_file_that_pins_it_twice_is_refused(tmp):
    for refusal in (several_pins, no_pin):
        refusal(Path(tmp))


def test_a_download_that_brought_no_wheel_is_refused(tmp):
    no_wheel(Path(tmp))


def test_a_download_that_brought_two_wheels_is_refused(tmp):
    too_many_wheels(Path(tmp))


def test_a_wheel_over_the_transfer_ceiling_is_refused(tmp):
    oversize_wheel(Path(tmp))


def test_a_download_that_is_not_a_zip_is_refused(tmp):
    unreadable_wheel(Path(tmp))


def test_a_tool_resolved_from_outside_the_tool_dir_is_refused(tmp):
    recorded_outside_the_tool_dir(tmp)


def test_a_tool_that_does_not_resolve_is_refused(tmp):
    del tmp
    recorded_missing()
