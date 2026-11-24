import logging
import unittest

from main import NiceGuiLogHandler


class MemoryLog:
    def __init__(self):
        self.lines = []

    def push(self, line, **kwargs):
        self.lines.append(line)

    def clear(self):
        self.lines.clear()


def make_record(message):
    return logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg=message,
        args=(),
        exc_info=None,
    )


class NiceGuiLogHandlerTests(unittest.TestCase):
    def setUp(self):
        self.log_element = MemoryLog()
        self.handler = NiceGuiLogHandler(self.log_element)

    def test_paused_display_buffers_and_renders_messages_on_resume(self):
        self.handler.set_paused(True)
        self.handler.emit(make_record("during pause"))
        self.assertEqual(self.log_element.lines, [])

        self.handler.set_paused(False)

        self.assertEqual(len(self.log_element.lines), 1)
        self.assertIn("during pause", self.log_element.lines[0])

    def test_log_timestamp_includes_milliseconds(self):
        formatted = self.handler.format(make_record("timestamped"))

        self.assertRegex(formatted, r"^\d{2}:\d{2}:\d{2},\d{3} \[INFO\]")

    def test_clear_display_clears_visible_lines_and_resume_buffer(self):
        self.handler.emit(make_record("before clear"))

        self.handler.clear_display()
        self.handler.set_paused(True)
        self.handler.set_paused(False)

        self.assertEqual(self.log_element.lines, [])
        self.assertEqual(len(self.handler.records), 0)


if __name__ == "__main__":
    unittest.main()
