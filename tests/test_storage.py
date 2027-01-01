import unittest
from unittest import mock

from getmore import storage


LSBLK_JSON = """
{
  "blockdevices": [
    {"name": "sda", "path": "/dev/sda", "type": "disk", "fstype": null,
     "mountpoint": null, "size": 500107862016, "model": "Samsung SSD 870", "rm": false,
     "children": [
        {"name": "sda1", "path": "/dev/sda1", "type": "part", "fstype": "vfat",
         "mountpoint": "/boot/efi", "size": 536870912, "model": null, "rm": false},
        {"name": "sda2", "path": "/dev/sda2", "type": "part", "fstype": "ext4",
         "mountpoint": "/", "size": 499570130944, "model": null, "rm": false}
     ]},
    {"name": "sdb", "path": "/dev/sdb", "type": "disk", "fstype": null,
     "mountpoint": null, "size": 16000000000, "model": "USB Flash", "rm": true,
     "children": [
        {"name": "sdb1", "path": "/dev/sdb1", "type": "part", "fstype": "exfat",
         "mountpoints": ["/media/usb", null], "size": 15999000000, "model": null, "rm": true}
     ]}
  ]
}
"""

WINDOWS_JSON = """
[{"DeviceID":"C:","VolumeName":"Windows","FileSystem":"NTFS","Size":512000000000,
  "FreeSpace":200000000000,"DriveType":3},
 {"DeviceID":"E:","VolumeName":"USB","FileSystem":"FAT32","Size":16000000000,
  "FreeSpace":8000000000,"DriveType":2}]
"""


class StorageTests(unittest.TestCase):
    def test_parse_lsblk_flattens_children(self):
        devices = storage.parse_lsblk(LSBLK_JSON)
        names = [d.name for d in devices]
        self.assertEqual(names, ["/dev/sda", "/dev/sda1", "/dev/sda2", "/dev/sdb", "/dev/sdb1"])
        root = next(d for d in devices if d.mount == "/")
        self.assertEqual(root.filesystem, "ext4")
        self.assertEqual(root.total_bytes, 499570130944)
        usb = next(d for d in devices if d.name == "/dev/sdb1")
        self.assertTrue(usb.removable)
        self.assertEqual(usb.mount, "/media/usb")
        disk = next(d for d in devices if d.name == "/dev/sda")
        self.assertEqual(disk.model, "Samsung SSD 870")

    def test_parse_lsblk_bad_json(self):
        self.assertEqual(storage.parse_lsblk("not json"), [])
        self.assertEqual(storage.parse_lsblk(""), [])

    def test_parse_windows_volumes(self):
        devices = storage.parse_windows_volumes(WINDOWS_JSON)
        self.assertEqual([d.name for d in devices], ["C:", "E:"])
        self.assertEqual(devices[0].mount, "C:\\")
        self.assertEqual(devices[0].free_bytes, 200000000000)
        self.assertFalse(devices[0].removable)
        self.assertTrue(devices[1].removable)
        single = storage.parse_windows_volumes('{"DeviceID":"D:","Size":1000,"FreeSpace":500,"DriveType":3}')
        self.assertEqual(len(single), 1)

    def test_human_size(self):
        self.assertEqual(storage.human_size(0), "0 B")
        self.assertEqual(storage.human_size(1024), "1.0 KB")
        self.assertEqual(storage.human_size(500107862016), "465.8 GB")
        self.assertEqual(storage.human_size(None), "?")

    def test_status_shape_without_devices(self):
        with mock.patch.object(storage, "lsblk_devices", lambda: []), \
             mock.patch.object(storage, "mounted_volumes", lambda: []), \
             mock.patch.object(storage, "windows_volumes", lambda: []):
            status = storage.storage_status()
        self.assertFalse(status["present"])
        self.assertEqual(status["devices"], [])
        self.assertIn("No storage", status["note"])

    def test_describe(self):
        dev = storage.StorageDevice(name="/dev/sda1", mount="/", total_bytes=1024**3,
                                    free_bytes=512 * 1024**2, filesystem="ext4")
        text = dev.describe()
        self.assertIn("/dev/sda1", text)
        self.assertIn("512.0 MB free", text)


if __name__ == "__main__":
    unittest.main()
