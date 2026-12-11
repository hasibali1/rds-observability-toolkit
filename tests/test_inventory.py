"""Inventory layer driven by unittest.mock fakes shaped like boto3 responses.

No moto, no network, no credentials: the module takes injected clients, so a
MagicMock paginator is all the test needs.
"""

import unittest
from unittest.mock import MagicMock

from rds_observability.inventory import fetch_alarms, fetch_instances, normalise_instance


def paginator_of(pages):
    paginator = MagicMock()
    paginator.paginate.return_value = pages
    return paginator


class TestFetchInstances(unittest.TestCase):
    def test_normalises_instances_and_tags_across_pages(self):
        rds = MagicMock()
        rds.get_paginator.return_value = paginator_of(
            [
                {
                    "DBInstances": [
                        {
                            "DBInstanceIdentifier": "prod-a-pg-01",
                            "Engine": "postgres",
                            "EngineVersion": "15.4",
                            "DBInstanceClass": "db.r6g.xlarge",
                            "DBInstanceStatus": "available",
                            "MultiAZ": True,
                            "StorageEncrypted": True,
                            "DeletionProtection": True,
                            "BackupRetentionPeriod": 14,
                            "PreferredBackupWindow": "06:00-06:30",
                            "AllocatedStorage": 500,
                            "DBInstanceArn": "arn:aws:rds:us-east-1:<account-id>:db:prod-a-pg-01",
                        }
                    ]
                },
                {
                    "DBInstances": [
                        {
                            "DBInstanceIdentifier": "prod-a-pg-01-replica",
                            "Engine": "postgres",
                            "ReadReplicaSourceDBInstanceIdentifier": "prod-a-pg-01",
                            "DBInstanceArn": "arn:aws:rds:us-east-1:<account-id>:db:prod-a-pg-01-replica",
                        }
                    ]
                },
            ]
        )
        rds.list_tags_for_resource.return_value = {
            "TagList": [
                {"Key": "Tier", "Value": "prod"},
                {"Key": "Owner", "Value": "platform-db"},
            ]
        }

        instances = fetch_instances(rds)

        self.assertEqual(
            [i.identifier for i in instances],
            ["prod-a-pg-01", "prod-a-pg-01-replica"],
        )
        primary, replica = instances
        self.assertTrue(primary.multi_az)
        self.assertEqual(primary.backup_retention_days, 14)
        self.assertEqual(primary.tags["Owner"], "platform-db")
        self.assertTrue(replica.is_read_replica)
        self.assertEqual(replica.source_instance, "prod-a-pg-01")
        rds.get_paginator.assert_called_once_with("describe_db_instances")
        self.assertEqual(rds.list_tags_for_resource.call_count, 2)

    def test_missing_fields_default_safely(self):
        inst = normalise_instance({"DBInstanceIdentifier": "x"}, {})
        self.assertEqual(inst.backup_retention_days, 0)
        self.assertFalse(inst.storage_encrypted)
        self.assertEqual(inst.tier, "prod")  # untagged -> strictest tier


class TestFetchAlarms(unittest.TestCase):
    def test_keeps_only_rds_alarms_and_extracts_instance_dimension(self):
        cw = MagicMock()
        cw.get_paginator.return_value = paginator_of(
            [
                {
                    "MetricAlarms": [
                        {
                            "AlarmName": "rds-prod-a-cpu",
                            "Namespace": "AWS/RDS",
                            "MetricName": "CPUUtilization",
                            "StateValue": "OK",
                            "Dimensions": [
                                {
                                    "Name": "DBInstanceIdentifier",
                                    "Value": "prod-a-pg-01",
                                }
                            ],
                        },
                        {
                            "AlarmName": "ec2-cpu",
                            "Namespace": "AWS/EC2",
                            "MetricName": "CPUUtilization",
                            "Dimensions": [],
                        },
                    ]
                }
            ]
        )

        alarms = fetch_alarms(cw)

        self.assertEqual(len(alarms), 1)
        self.assertEqual(alarms[0].instance_id, "prod-a-pg-01")
        self.assertEqual(alarms[0].metric_name, "CPUUtilization")
        cw.get_paginator.assert_called_once_with("describe_alarms")


if __name__ == "__main__":
    unittest.main()
