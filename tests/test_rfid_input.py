import unittest
from app.infrastructure.rfid_reader import parse_rfid_input
from app.cli.input_handler import iter_rfid_inputs


class RFIDInputTests(unittest.TestCase):
    def parse(self, raw):
        return parse_rfid_input(raw, input_source='MANUAL_TEST')

    def test_leading_zero(self):
        self.assertEqual(self.parse('0001234567').normalized_uid, '0001234567')

    def test_normalization(self):
        result = self.parse(' 00abCD\t')
        self.assertEqual(result.normalized_uid, '00ABCD')
        self.assertEqual(result.raw_uid, ' 00abCD\t')

    def test_invalid(self):
        for raw in ('', ' ', '12-34', '１２３', 'ß', '12 34', 'G', 'A'*129):
            with self.subTest(raw=raw):
                result = self.parse(raw)
                self.assertFalse(result.is_valid)
                self.assertIsNone(result.normalized_uid)
                self.assertEqual(result.raw_uid, raw)

    def test_max_length(self):
        self.assertTrue(self.parse('A'*128).is_valid)

    def test_source(self):
        self.assertEqual(parse_rfid_input('123', input_source='HID').input_source, 'HID')
        with self.assertRaises(ValueError):
            parse_rfid_input('123', input_source='OTHER')

    def test_timestamps(self):
        result = self.parse('123')
        self.assertIsInstance(result.tagged_at, int)
        self.assertIsInstance(result.received_monotonic, float)

    def test_repeated_input_and_eof(self):
        values = iter(['123', '123', ''])
        def reader(prompt):
            try:
                return next(values)
            except StopIteration:
                raise EOFError from None
        results = list(iter_rfid_inputs(input_source='MANUAL_TEST', reader=reader))
        self.assertEqual(len(results), 3)
        self.assertEqual(results[0].normalized_uid, results[1].normalized_uid)
        self.assertFalse(results[2].is_valid)

    def test_interrupt(self):
        def reader(prompt):
            raise KeyboardInterrupt
        self.assertEqual(list(iter_rfid_inputs(input_source='HID', reader=reader)), [])


if __name__ == '__main__':
    unittest.main()
