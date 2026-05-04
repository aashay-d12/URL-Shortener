import importlib
import json
import os
import sys
import types
import unittest


class FakeClientError(Exception):
    def __init__(self, response, operation_name):
        super().__init__(response["Error"]["Message"])
        self.response = response
        self.operation_name = operation_name


class FakeTable:
    def __init__(self):
        self.items = {}

    def put_item(self, Item, ConditionExpression=None):
        code = Item["code"]
        if ConditionExpression == "attribute_not_exists(code)" and code in self.items:
            raise FakeClientError(
                {"Error": {"Code": "ConditionalCheckFailedException", "Message": "exists"}},
                "PutItem",
            )
        self.items[code] = dict(Item)
        return {}

    def get_item(self, Key):
        code = Key["code"]
        if code not in self.items:
            return {}
        return {"Item": self.items[code]}

    def update_item(self, Key, UpdateExpression, ExpressionAttributeValues):
        code = Key["code"]
        self.items[code]["clicks"] += ExpressionAttributeValues[":inc"]
        self.items[code]["lastAccessedAt"] = ExpressionAttributeValues[":now"]
        return {}


class FakeDynamoResource:
    def __init__(self, table):
        self._table = table

    def Table(self, name):
        return self._table


def load_app(fake_table):
    fake_boto3 = types.SimpleNamespace(resource=lambda service: FakeDynamoResource(fake_table))
    fake_botocore_exceptions = types.SimpleNamespace(ClientError=FakeClientError)
    fake_botocore = types.SimpleNamespace(exceptions=fake_botocore_exceptions)

    sys.modules["boto3"] = fake_boto3
    sys.modules["botocore"] = fake_botocore
    sys.modules["botocore.exceptions"] = fake_botocore_exceptions

    os.environ["TABLE_NAME"] = "test-table"
    sys.modules.pop("src.app", None)
    return importlib.import_module("src.app")


class UrlShortenerTests(unittest.TestCase):
    def setUp(self):
        self.fake_table = FakeTable()
        self.app = load_app(self.fake_table)

    def test_shorten_url_creates_record(self):
        event = {
            "body": json.dumps({"longUrl": "https://example.com/article"}),
            "rawPath": "/shorten",
            "requestContext": {
                "http": {"method": "POST"},
                "domainName": "abc.execute-api.us-east-1.amazonaws.com",
                "stage": "$default",
            },
        }

        result = self.app.lambda_handler(event, None)
        body = json.loads(result["body"])

        self.assertEqual(result["statusCode"], 201)
        self.assertEqual(body["longUrl"], "https://example.com/article")
        self.assertIn(body["code"], self.fake_table.items)
        self.assertEqual(body["shortUrl"], f"https://abc.execute-api.us-east-1.amazonaws.com/{body['code']}")

    def test_custom_code_conflict_returns_409(self):
        event = {
            "body": json.dumps({"longUrl": "https://example.com", "customCode": "lab-demo"}),
            "rawPath": "/shorten",
            "requestContext": {"http": {"method": "POST"}},
        }

        first = self.app.lambda_handler(event, None)
        second = self.app.lambda_handler(event, None)

        self.assertEqual(first["statusCode"], 201)
        self.assertEqual(second["statusCode"], 409)

    def test_invalid_url_returns_400(self):
        event = {
            "body": json.dumps({"longUrl": "not-a-url"}),
            "rawPath": "/shorten",
            "requestContext": {"http": {"method": "POST"}},
        }

        result = self.app.lambda_handler(event, None)

        self.assertEqual(result["statusCode"], 400)

    def test_redirect_returns_location_header_and_counts_click(self):
        self.fake_table.items["abc123"] = self.app.build_item("abc123", "https://example.com/target")
        event = {
            "rawPath": "/abc123",
            "pathParameters": {"code": "abc123"},
            "requestContext": {"http": {"method": "GET"}},
        }

        result = self.app.lambda_handler(event, None)

        self.assertEqual(result["statusCode"], 302)
        self.assertEqual(result["headers"]["Location"], "https://example.com/target")
        self.assertEqual(self.fake_table.items["abc123"]["clicks"], 1)

    def test_unknown_code_returns_404(self):
        event = {
            "rawPath": "/missing",
            "pathParameters": {"code": "missing"},
            "requestContext": {"http": {"method": "GET"}},
        }

        result = self.app.lambda_handler(event, None)

        self.assertEqual(result["statusCode"], 404)

    def test_stats_returns_click_count(self):
        self.fake_table.items["abc123"] = self.app.build_item("abc123", "https://example.com/target")
        self.fake_table.items["abc123"]["clicks"] = 3
        event = {
            "rawPath": "/stats/abc123",
            "pathParameters": {"code": "abc123"},
            "requestContext": {"http": {"method": "GET"}},
        }

        result = self.app.lambda_handler(event, None)
        body = json.loads(result["body"])

        self.assertEqual(result["statusCode"], 200)
        self.assertEqual(body["code"], "abc123")
        self.assertEqual(body["clicks"], 3)


if __name__ == "__main__":
    unittest.main()
