import unittest

from src.main import NotmuchSearchPlugin


class TestNotmuchSearchPlugin(unittest.TestCase):
    def setUp(self):
        self.plugin = NotmuchSearchPlugin()

    def test_query_format_without_prefix(self):
        """Test that queries without prefixes get subject: and body: added"""
        query = "ruby rails"
        formatted = self.plugin._format_query(query)
        self.assertEqual(formatted, 'subject:"ruby rails" or body:"ruby rails"')

    def test_query_format_with_prefix(self):
        """Test that queries with prefixes are left unchanged"""
        query = "subject:ruby from:alice"
        formatted = self.plugin._format_query(query)
        self.assertEqual(formatted, "subject:ruby from:alice")

    def test_has_notmuch_prefix(self):
        """Test prefix detection"""
        self.assertTrue(self.plugin._has_notmuch_prefix("subject:test"))
        self.assertTrue(self.plugin._has_notmuch_prefix("from:alice"))
        self.assertFalse(self.plugin._has_notmuch_prefix("plain query"))

    def test_clean_filename(self):
        """Test filename cleaning"""
        dirty = "My Document / Test : File"
        clean = self.plugin._clean_filename(dirty)
        self.assertNotIn("/", clean)
        self.assertNotIn(":", clean)


if __name__ == "__main__":
    unittest.main()
