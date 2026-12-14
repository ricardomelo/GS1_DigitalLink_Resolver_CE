import unittest

from data_entry_db_ids import reformat_id_for_db, reformat_id_for_external_use


class DocumentIdTest(unittest.TestCase):
    def test_external_to_internal(self):
        self.assertEqual('01_05392000229648', reformat_id_for_db('/01/05392000229648'))

    def test_internal_to_internal_is_unchanged(self):
        self.assertEqual('01_05392000229648', reformat_id_for_db('01_05392000229648'))

    def test_internal_to_external(self):
        self.assertEqual('/01/05392000229648', reformat_id_for_external_use('01_05392000229648'))

    def test_external_to_external_is_unchanged(self):
        self.assertEqual('/01/05392000229648', reformat_id_for_external_use('/01/05392000229648'))

    def test_only_the_slash_after_the_ai(self):
        # this fork (finding U-004, Documentation/adr/0049-data-entry-anchors.md): a value keeps its own '_' and '/',
        # so /8004/A_B and /8004/A/B are two documents; the official function turned every '/' into '_'
        self.assertEqual('8004_A_B', reformat_id_for_db('/8004/A_B'))
        self.assertEqual('8004_A/B', reformat_id_for_db('/8004/A/B'))


if __name__ == '__main__':
    unittest.main()
