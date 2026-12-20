import datetime
import gzip
import importlib.util
import io
import os
import sqlite3
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock


MODULE_PATH = (
    Path(__file__).parents[1]
    / "terraform"
    / "reliability-control-plane"
    / "lambda"
    / "backup"
    / "handler.py"
)


class FakeS3:
    def __init__(self):
        self.pages = []
        self.bodies = {}

    def get_paginator(self, operation):
        assert operation == "list_objects_v2"
        fake = self

        class Paginator:
            def paginate(self, Bucket, Prefix):
                return iter(fake.pages)

        return Paginator()

    def download_file(self, bucket, key, path):
        with open(path, "wb") as handle:
            handle.write(self.bodies[key])


class FakeCloudWatch:
    def __init__(self):
        self.values = []

    def put_metric_data(self, Namespace, MetricData):
        self.values.append(MetricData[0]["Value"])


FAKE_S3 = FakeS3()
FAKE_CLOUDWATCH = FakeCloudWatch()
FAKE_BOTO3 = types.ModuleType("boto3")
FAKE_BOTO3.client = lambda service: FAKE_S3 if service == "s3" else FAKE_CLOUDWATCH

with mock.patch.dict(sys.modules, {"boto3": FAKE_BOTO3}):
    SPEC = importlib.util.spec_from_file_location("reliability_backup", MODULE_PATH)
    backup = importlib.util.module_from_spec(SPEC)
    SPEC.loader.exec_module(backup)


def sqlite_gz():
    with tempfile.TemporaryDirectory() as directory:
        path = os.path.join(directory, "db.sqlite3")
        with sqlite3.connect(path) as connection:
            connection.execute("CREATE TABLE t (x)")
            connection.execute("INSERT INTO t VALUES (1)")
        connection.close()
        with open(path, "rb") as handle:
            return gzip.compress(handle.read())


def ago(**delta):
    return datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(**delta)


class ReliabilityBackupTests(unittest.TestCase):
    def setUp(self):
        FAKE_S3.pages = []
        FAKE_S3.bodies = {}
        FAKE_CLOUDWATCH.values.clear()
        self.environment = mock.patch.dict(
            os.environ,
            {
                "BACKUP_BUCKET": "bucket",
                "BACKUP_PREFIX": "sqlite-backups/",
                "BACKUP_MAX_AGE_SECONDS": "7200",
                "METRIC_NAMESPACE": "Homelab/Reliability",
            },
        )
        self.environment.start()

    def tearDown(self):
        self.environment.stop()

    def run_handler(self):
        output = io.StringIO()
        with redirect_stdout(output):
            result = backup.lambda_handler({}, None)
        return result, output.getvalue()

    def test_newest_backup_on_a_later_page_is_validated(self):
        old = [{"Key": f"sqlite-backups/nids-old-{i}.sqlite3.gz", "LastModified": ago(days=30)} for i in range(3)]
        fresh = {"Key": "sqlite-backups/nids-fresh.sqlite3.gz", "LastModified": ago(minutes=20)}
        FAKE_S3.pages = [{"Contents": old}, {"Contents": [fresh]}]
        FAKE_S3.bodies[fresh["Key"]] = sqlite_gz()

        result, output = self.run_handler()

        self.assertTrue(result["backup_healthy"])
        self.assertEqual(FAKE_CLOUDWATCH.values, [1])
        self.assertIn("nids-fresh.sqlite3.gz", output)

    def test_stale_backup_is_unhealthy_and_logs_its_age(self):
        FAKE_S3.pages = [{"Contents": [{"Key": "sqlite-backups/nids-x.sqlite3.gz", "LastModified": ago(days=54)}]}]

        result, output = self.run_handler()

        self.assertFalse(result["backup_healthy"])
        self.assertEqual(FAKE_CLOUDWATCH.values, [0])
        self.assertIn("backup unhealthy: newest backup sqlite-backups/nids-x.sqlite3.gz is 1296.0h old", output)

    def test_no_backups_is_unhealthy(self):
        FAKE_S3.pages = [{"KeyCount": 0}]

        result, output = self.run_handler()

        self.assertFalse(result["backup_healthy"])
        self.assertIn("no backups under s3://bucket/sqlite-backups/", output)

    def test_corrupt_backup_is_unhealthy(self):
        key = "sqlite-backups/nids-bad.sqlite3.gz"
        FAKE_S3.pages = [{"Contents": [{"Key": key, "LastModified": ago(minutes=5)}]}]
        FAKE_S3.bodies[key] = gzip.compress(b"not a database" * 100)

        result, output = self.run_handler()

        self.assertFalse(result["backup_healthy"])
        self.assertEqual(FAKE_CLOUDWATCH.values, [0])
        self.assertIn("backup validation failed", output)


if __name__ == "__main__":
    unittest.main()
