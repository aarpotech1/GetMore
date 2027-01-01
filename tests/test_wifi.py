import unittest
from unittest import mock

from getmore import wifi


NETSH_INTERFACES = """
There is 1 interface on the system:

    Name                   : Wi-Fi
    Description            : Intel(R) Wi-Fi 6 AX201
    State                  : connected
    SSID                   : Arpotec-5G
    BSSID                  : aa:bb:cc:dd:ee:ff
    Signal                 : 82%
    Authentication         : WPA2-Personal
"""

NETSH_NETWORKS = """
SSID 1 : Arpotec-5G
    Network type            : Infrastructure
    Authentication          : WPA2-Personal
SSID 2 : CoffeeShop
    Network type            : Infrastructure
    Authentication          : Open
"""

NMCLI_TABLE = (
    "yes:Arpotec-5G:82:WPA2\n"
    "no:Coffee\\:Shop:45:--\n"
    "no:Library:30:WPA1 WPA2\n"
)

IW_LINK = """Connected to aa:bb:cc:dd:ee:ff (on wlan0)
\tSSID: Arpotec-5G
\tfreq: 5180
\tsignal: -53 dBm
"""


class WifiTests(unittest.TestCase):
    def test_parse_signal_percent(self):
        self.assertEqual(wifi.parse_signal_percent("82%"), 82)
        self.assertEqual(wifi.parse_signal_percent(" 100 "), 100)
        self.assertIsNone(wifi.parse_signal_percent("120%"))
        self.assertIsNone(wifi.parse_signal_percent("strong"))
        self.assertIsNone(wifi.parse_signal_percent(""))

    def test_dbm_to_percent(self):
        self.assertEqual(wifi.dbm_to_percent(-50), 100)
        self.assertEqual(wifi.dbm_to_percent(-100), 0)
        self.assertEqual(wifi.dbm_to_percent(-75), 50)
        self.assertEqual(wifi.dbm_to_percent(-20), 100)
        self.assertIsNone(wifi.dbm_to_percent(None))

    def test_parse_netsh_interfaces(self):
        info = wifi.parse_netsh_interfaces(NETSH_INTERFACES)
        self.assertIsNotNone(info)
        self.assertEqual(info.interface, "Wi-Fi")
        self.assertEqual(info.ssid, "Arpotec-5G")
        self.assertEqual(info.signal_percent, 82)
        self.assertEqual(info.security, "WPA2-Personal")
        self.assertEqual(info.state, "connected")
        self.assertIn("Arpotec-5G", info.describe())

    def test_parse_netsh_networks(self):
        nets = wifi.parse_netsh_networks(NETSH_NETWORKS)
        self.assertEqual([n.ssid for n in nets], ["Arpotec-5G", "CoffeeShop"])
        self.assertEqual(nets[1].security, "Open")

    def test_parse_nmcli_wifi_handles_escaped_colon(self):
        connected, networks = wifi.parse_nmcli_wifi(NMCLI_TABLE)
        self.assertIsNotNone(connected)
        self.assertEqual(connected.ssid, "Arpotec-5G")
        self.assertEqual(connected.signal_percent, 82)
        self.assertEqual(connected.state, "connected")
        self.assertEqual(len(networks), 3)
        self.assertEqual(networks[1].ssid, "Coffee:Shop")
        self.assertEqual(networks[1].security, "")

    def test_parse_iw_link(self):
        info = wifi.parse_iw_link(IW_LINK)
        self.assertIsNotNone(info)
        self.assertEqual(info.ssid, "Arpotec-5G")
        self.assertEqual(info.signal_percent, 94)
        self.assertIsNone(wifi.parse_iw_link("Not connected."))

    def test_status_shape_without_hardware(self):
        with mock.patch.object(wifi, "nmcli_wifi", lambda: (None, [])), \
             mock.patch.object(wifi, "iw_connection", lambda: None), \
             mock.patch.object(wifi, "wireless_interfaces", lambda: []):
            status = wifi.wifi_status()
        self.assertFalse(status["present"])
        self.assertIsNone(status["connection"])
        self.assertEqual(status["networks"], [])
        self.assertIn("No WiFi", status["note"])


if __name__ == "__main__":
    unittest.main()
