import copy
import json
from pathlib import Path
import tempfile
import unittest
from landex_dataset_check import audit, main

VALID = {"images": [{"id": 1, "file_name": "frames/a.jpg", "width": 100, "height": 100,
                     "capture_group": "session-1"}],
         "categories": [{"id": 0, "name": "bottle"}],
         "annotations": [{"id": 1, "image_id": 1, "category_id": 0,
                          "segmentation": [[0, 0, 50, 0, 50, 50]]}]}

class AuditTests(unittest.TestCase):
    def check_data(self, data, other=None):
        with tempfile.TemporaryDirectory() as folder:
            paths = {}
            for name, value in {"train": data, **({"val": other} if other is not None else {})}.items():
                path = Path(folder) / (name + ".json")
                path.write_text(json.dumps(value))
                paths[name] = path
            return audit(paths)

    def test_valid_and_negative(self):
        data = copy.deepcopy(VALID)
        data["images"].append({"id": 2, "file_name": "b.jpg", "width": 20, "height": 20})
        report = self.check_data(data)
        self.assertTrue(report["ok"])
        self.assertEqual(report["splits"]["train"]["negative_images"], 1)

    def test_leakage_not_local_ids(self):
        self.assertIn("split_leakage", [i["code"] for i in self.check_data(VALID, VALID)["issues"]])
        other = copy.deepcopy(VALID)
        other["images"][0]["capture_group"] = "session-2"
        self.assertTrue(self.check_data(VALID, other)["ok"])

    def test_invalid_records(self):
        for field, value, code in [("file_name", "../x.jpg", "image_path"),
                                    ("file_name", "C:\\x.jpg", "image_path"),
                                    ("width", True, "dimensions")]:
            with self.subTest(field=field, value=value):
                data = copy.deepcopy(VALID)
                data["images"][0][field] = value
                self.assertIn(code, [i["code"] for i in self.check_data(data)["issues"]])

    def test_bad_polygons(self):
        for ring in [[0, 0, 1], [0, 0, float("nan"), 0, 2, 2], [0, 0, 1, 1, 2, 2], [0, 0, 101, 0, 50, 50]]:
            data = copy.deepcopy(VALID)
            data["annotations"][0]["segmentation"] = [ring]
            self.assertFalse(self.check_data(data)["ok"])

    def test_schema_and_references(self):
        self.assertFalse(self.check_data([])["ok"])
        data = copy.deepcopy(VALID)
        data["annotations"][0]["image_id"] = []
        self.assertFalse(self.check_data(data)["ok"])
        data = copy.deepcopy(VALID)
        data["images"].append(data["images"][0])
        self.assertFalse(self.check_data(data)["ok"])

    def test_missing_file_and_cli_failure(self):
        self.assertFalse(audit({"train": "/nonexistent/file.json"})["ok"])
        self.assertEqual(main(["--split", "train=/nonexistent/file.json", "--json"]), 1)

if __name__ == "__main__":
    unittest.main()
