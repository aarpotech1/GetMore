import unittest
from unittest import mock

from getmore import modem


class CannedPort:
    """Feeds canned AT replies keyed by the command that was sent."""

    def __init__(self, replies):
        self.replies = replies

    def __call__(self, port, payload, timeout=2.5):
        cmd = payload.decode().strip()
        return self.replies.get(cmd, b"")


class ModemTests(unittest.TestCase):
    def test_parse_csq(self):
        self.assertEqual(modem.parse_csq("+CSQ: 17,0"), 55)
        self.assertEqual(modem.parse_csq("+CSQ: 31,0"), 100)
        self.assertIsNone(modem.parse_csq("+CSQ: 99,0"))
        self.assertIsNone(modem.parse_csq("no signal line here"))
        self.assertIsNone(modem.parse_csq("+CSQ: x,0"))

    def test_query_modem_reads_identity_and_signal(self):
        fake = CannedPort({
            "AT": b"AT\r\r\nOK\r\n",
            "AT+CGMI": b"AT+CGMI\r\r\nQuectel\r\n\r\nOK\r\n",
            "AT+CGMM": b"AT+CGMM\r\r\nEG25-G\r\n\r\nOK\r\n",
            "ATI": b"ATI\r\r\nQuectel\r\nEG25-G\r\n\r\nOK\r\n",
            "AT+CSQ": b"AT+CSQ\r\r\n+CSQ: 20,0\r\n\r\nOK\r\n",
        })
        with mock.patch.object(modem, "_exchange", fake):
            info = modem.query_modem("/dev/ttyUSB2")
        self.assertIsNotNone(info)
        self.assertEqual(info.manufacturer, "Quectel")
        self.assertEqual(info.model, "EG25-G")
        self.assertEqual(info.signal_percent, 65)
        self.assertIn("Quectel EG25-G", info.describe())

    def test_query_modem_silent_port(self):
        with mock.patch.object(modem, "_exchange", lambda *a, **k: b""):
            self.assertIsNone(modem.query_modem("/dev/ttyUSB9"))

    def test_find_ports_returns_list(self):
        self.assertIsInstance(modem.find_modem_ports(), list)

    def test_status_shape_without_hardware(self):
        with mock.patch.object(modem, "modemmanager_status", lambda: None), \
             mock.patch.object(modem, "find_modem_ports", lambda: []):
            status = modem.modem_status()
        self.assertFalse(status["present"])
        self.assertEqual(status["modems"], [])
        self.assertIn("No modem", status["note"])


if __name__ == "__main__":
    unittest.main()
