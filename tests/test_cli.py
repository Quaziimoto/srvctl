import unittest

from srvctl.cli import build_parser


class ParserTests(unittest.TestCase):
    def setUp(self):
        self.parser = build_parser()

    def test_default_command_is_none_for_tui_fallback(self):
        args = self.parser.parse_args([])
        self.assertIsNone(args.command)

    def test_options_before_subcommand_are_kept(self):
        args = self.parser.parse_args(["--config", "/etc/srvctl.conf", "check"])
        self.assertEqual(args.command, "check")
        self.assertEqual(args.config, "/etc/srvctl.conf")

    def test_options_after_subcommand(self):
        args = self.parser.parse_args(["status", "--format", "json"])
        self.assertEqual(args.format, "json")

    def test_options_absent_are_missing_not_defaulted(self):
        args = self.parser.parse_args(["check"])
        self.assertFalse(hasattr(args, "format"))
        self.assertFalse(hasattr(args, "config"))

    def test_subcommand_specific_flags(self):
        args = self.parser.parse_args(["tui", "--refresh", "5", "--no-color"])
        self.assertEqual(args.refresh, 5.0)
        self.assertTrue(args.no_color)
        args = self.parser.parse_args(["snapshot", "-o", "out.json"])
        self.assertEqual(args.output, "out.json")

    def test_invalid_format_rejected(self):
        with self.assertRaises(SystemExit):
            self.parser.parse_args(["status", "--format", "yaml"])


if __name__ == "__main__":
    unittest.main()
