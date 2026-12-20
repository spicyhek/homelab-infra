import contextlib
import gzip
import os
import shutil
import sqlite3
import tempfile
import time
import zipfile

import boto3

s3 = boto3.client("s3")
cloudwatch = boto3.client("cloudwatch")


def newest_backup(bucket, prefix):
    # One ListObjectsV2 page holds at most 1000 keys in key order, so with
    # hourly backups the newest object falls off the first page after ~6 weeks.
    newest = None
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        for item in page.get("Contents", []):
            if item["Key"].endswith("/"):
                continue
            if newest is None or item["LastModified"] > newest["LastModified"]:
                newest = item
    return newest


def validate_backup():
    """Return (healthy, reason) for the newest backup under the prefix."""
    bucket = os.environ["BACKUP_BUCKET"]
    prefix = os.environ.get("BACKUP_PREFIX", "")
    newest = newest_backup(bucket, prefix)
    if newest is None:
        return False, f"no backups under s3://{bucket}/{prefix}"

    age = time.time() - newest["LastModified"].timestamp()
    max_age = float(os.environ["BACKUP_MAX_AGE_SECONDS"])
    if age > max_age:
        return False, (
            f"newest backup {newest['Key']} is {age / 3600:.1f}h old "
            f"(limit {max_age / 3600:.1f}h)"
        )

    with tempfile.TemporaryDirectory() as directory:
        source = os.path.join(directory, "backup")
        target = os.path.join(directory, "database.sqlite")
        s3.download_file(bucket, newest["Key"], source)
        key = newest["Key"].lower()
        if key.endswith(".gz"):
            with gzip.open(source, "rb") as compressed, open(target, "wb") as database:
                shutil.copyfileobj(compressed, database)
            os.remove(source)
        elif key.endswith(".zip"):
            with zipfile.ZipFile(source) as archive:
                members = [name for name in archive.namelist() if not name.endswith("/")]
                if not members:
                    return False, f"{newest['Key']} is an empty zip archive"
                with archive.open(members[0]) as compressed, open(target, "wb") as database:
                    shutil.copyfileobj(compressed, database)
            os.remove(source)
        else:
            target = source
        with contextlib.closing(sqlite3.connect(f"file:{target}?mode=ro", uri=True)) as connection:
            result = connection.execute("PRAGMA quick_check").fetchone()[0]
    if result.lower() != "ok":
        return False, f"{newest['Key']} failed quick_check: {result}"
    return True, f"{newest['Key']} is {age / 60:.0f}m old and passed quick_check"


def lambda_handler(event, context):
    healthy = False
    try:
        healthy, reason = validate_backup()
        print(f"backup {'healthy' if healthy else 'unhealthy'}: {reason}")
    except Exception as error:
        print(f"backup validation failed: {error}")
    cloudwatch.put_metric_data(
        Namespace=os.environ["METRIC_NAMESPACE"],
        MetricData=[{"MetricName": "BackupHealthy", "Value": int(healthy), "Unit": "Count"}],
    )
    return {"backup_healthy": healthy}
