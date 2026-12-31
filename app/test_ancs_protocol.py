import struct
import unittest

import ancs_protocol as p


def response(uid, values):
    return struct.pack("<BI", 0, uid) + b"".join(
        struct.pack("<BH", i, len(v.encode())) + v.encode() for i, v in enumerate(values))


class ProtocolTests(unittest.TestCase):
    values = ["com.apple.MobileSMS", "Sam", "", "héllo 👋", "11", "20261212T213000"]

    def test_event_flags_are_decoded(self):
        event = p.parse_event(bytes([0, 0b101, 4, 1]) + struct.pack("<I", 77))
        self.assertEqual((event.kind, event.silent, event.important, event.pre_existing, event.uid),
                         ("added", True, False, True, 77))

    def test_malformed_event_is_rejected(self):
        with self.assertRaises(ValueError):
            p.parse_event(b"\x00")

    def test_only_text_attributes_carry_a_length(self):
        self.assertEqual(p.build_request(1).hex(), "0001000000" "00" "010001" "020001" "030008" "04" "05")

    def test_response_is_incomplete_at_every_split_then_parses(self):
        full = response(9, self.values)
        for cut in range(len(full)):
            self.assertIsNone(p.parse_response(full[:cut], 9))
        self.assertEqual(list(p.parse_response(full, 9).values()), self.values)

    def test_response_for_another_notification_is_rejected(self):
        with self.assertRaises(ValueError):
            p.parse_response(response(9, self.values), 10)


if __name__ == "__main__":
    unittest.main()
