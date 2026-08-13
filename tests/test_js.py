"""The browser-side scripts, and the names used to reach them.

`ScriptName` is a `Literal`, and nothing in this repo type-checks — so these tests are the
enforcement, not the annotation. The set-equality assertion is the important one: it fails
both when a new `.js` file is added without declaring it and when a declared name's file is
renamed or deleted.
"""

from typing import get_args

import pytest
from src.js import ScriptName, available, read_js

DECLARED = get_args(ScriptName)

# Bodies passed to `execute_script`, whose value the caller uses. The recorder is the
# exception — it is injected as a CDP init script and returns nothing.
EXECUTE_SCRIPT_BODIES = [n for n in DECLARED if n != "api_recorder"]


class TestNamesMatchFiles:
    def test_declared_names_are_exactly_the_files_on_disk(self):
        assert set(DECLARED) == set(available())

    def test_there_is_at_least_one_script(self):
        # Guards the assertion above against passing trivially if resolution ever breaks.
        assert DECLARED


class TestReadJs:
    @pytest.mark.parametrize("name", DECLARED)
    def test_every_declared_script_loads_and_is_not_empty(self, name):
        assert read_js(name).strip()

    def test_an_unknown_name_raises_value_error(self):
        with pytest.raises(ValueError) as excinfo:
            read_js("nope")

        assert "nope" in str(excinfo.value)

    def test_the_error_lists_the_real_scripts(self):
        """Actionable, not merely typed — the point of raising instead of FileNotFoundError."""
        with pytest.raises(ValueError) as excinfo:
            read_js("modal_scrol_host")  # a plausible typo

        assert "modal_scroll_host" in str(excinfo.value)


class TestScriptContents:
    @pytest.mark.parametrize("name", EXECUTE_SCRIPT_BODIES)
    def test_a_body_whose_value_is_used_returns_something(self, name):
        # Selenium evaluates a body with no `return` to None, which every caller would read
        # as "not ready" or "not found" rather than as a broken script.
        assert "return" in read_js(name)

    def test_the_recorder_still_carries_its_placeholder(self):
        # Pairs with test_config.py::TestRecorderSource, which asserts the placeholder is
        # gone after substitution; together they catch a rename on either side.
        assert "__VK_CAPTURE_PATTERNS__" in read_js("api_recorder")
