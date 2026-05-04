import hashlib
import json
import os
import random
import string
import time
from decimal import Decimal
from typing import Any, Dict, Optional
from urllib.parse import urlparse

import boto3
from botocore.exceptions import ClientError


TABLE_NAME = os.environ.get("TABLE_NAME", "UrlShortenerTable")
DEFAULT_CODE_LENGTH = int(os.environ.get("CODE_LENGTH", "7"))
MAX_COLLISION_ATTEMPTS = 5
ALPHABET = string.ascii_letters + string.digits


dynamodb = boto3.resource("dynamodb")
table = dynamodb.Table(TABLE_NAME)


def lambda_handler(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    """Route API Gateway events to the correct operation."""
    method = event.get("requestContext", {}).get("http", {}).get("method") or event.get("httpMethod")
    path = event.get("rawPath") or event.get("path") or "/"

    if method == "POST" and path == "/shorten":
        return shorten_url(event)

    if method == "GET" and path.startswith("/stats/"):
        code = extract_stats_code(event)
        if code:
            return get_stats(code)

    if method == "GET":
        code = extract_code(event)
        if code:
            return redirect_to_long_url(code)

    return response(404, {"message": "Route not found"})


def shorten_url(event: Dict[str, Any]) -> Dict[str, Any]:
    try:
        body = parse_json_body(event)
    except ValueError as exc:
        return response(400, {"message": str(exc)})

    long_url = str(body.get("longUrl", "")).strip()
    custom_code = str(body.get("customCode", "")).strip() or None

    if not is_valid_url(long_url):
        return response(400, {"message": "longUrl must be a valid http or https URL"})

    if custom_code and not is_valid_custom_code(custom_code):
        return response(
            400,
            {"message": "customCode may contain only letters, numbers, hyphen, and underscore"},
        )

    try:
        if custom_code:
            code = custom_code
            item = build_item(code, long_url)
            save_custom_code(item)
        else:
            item = save_generated_code(long_url)
            code = item["code"]
    except CodeAlreadyExistsError:
        return response(409, {"message": "customCode is already in use"})
    except ClientError:
        return response(500, {"message": "Could not save URL"})

    short_url = build_short_url(event, code)
    return response(
        201,
        {
            "code": code,
            "longUrl": long_url,
            "shortUrl": short_url,
            "createdAt": item["createdAt"],
        },
    )


def redirect_to_long_url(code: str) -> Dict[str, Any]:
    try:
        result = table.get_item(Key={"code": code})
    except ClientError:
        return response(500, {"message": "Could not read URL"})

    item = result.get("Item")
    if not item:
        return response(404, {"message": "Short URL not found"})

    increment_click_count(code)
    return {
        "statusCode": 302,
        "headers": {
            "Location": item["longUrl"],
            "Cache-Control": "no-store",
        },
        "body": "",
    }


def get_stats(code: str) -> Dict[str, Any]:
    try:
        result = table.get_item(Key={"code": code})
    except ClientError:
        return response(500, {"message": "Could not read URL stats"})

    item = result.get("Item")
    if not item:
        return response(404, {"message": "Short URL not found"})

    return response(
        200,
        {
            "code": item["code"],
            "longUrl": item["longUrl"],
            "createdAt": item["createdAt"],
            "lastAccessedAt": item.get("lastAccessedAt"),
            "clicks": int(item.get("clicks", 0)),
        },
    )


def parse_json_body(event: Dict[str, Any]) -> Dict[str, Any]:
    raw_body = event.get("body")
    if not raw_body:
        raise ValueError("Request body is required")

    try:
        body = json.loads(raw_body)
    except json.JSONDecodeError as exc:
        raise ValueError("Request body must be valid JSON") from exc

    if not isinstance(body, dict):
        raise ValueError("Request body must be a JSON object")

    return body


def is_valid_url(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def is_valid_custom_code(code: str) -> bool:
    allowed = set(string.ascii_letters + string.digits + "-_")
    return 3 <= len(code) <= 32 and all(char in allowed for char in code)


def save_generated_code(long_url: str, code_length: int = DEFAULT_CODE_LENGTH) -> Dict[str, Any]:
    for attempt in range(MAX_COLLISION_ATTEMPTS):
        code = generate_code(long_url, code_length, attempt)
        item = build_item(code, long_url)
        try:
            table.put_item(
                Item=item,
                ConditionExpression="attribute_not_exists(code)",
            )
            return item
        except ClientError as exc:
            if error_code(exc) != "ConditionalCheckFailedException":
                raise

    raise ClientError(
        {
            "Error": {
                "Code": "ConditionalCheckFailedException",
                "Message": "Unable to generate a unique code",
            }
        },
        "PutItem",
    )


def generate_code(long_url: str, code_length: int, attempt: int) -> str:
    seed = f"{long_url}:{time.time_ns()}:{random.random()}:{attempt}"
    digest = hashlib.sha256(seed.encode("utf-8")).digest()
    number = int.from_bytes(digest, byteorder="big")

    chars = []
    for _ in range(code_length):
        number, index = divmod(number, len(ALPHABET))
        chars.append(ALPHABET[index])

    return "".join(chars)


def build_item(code: str, long_url: str) -> Dict[str, Any]:
    now = int(time.time())
    return {
        "code": code,
        "longUrl": long_url,
        "createdAt": now,
        "clicks": Decimal(0),
    }


def save_custom_code(item: Dict[str, Any]) -> None:
    try:
        table.put_item(Item=item, ConditionExpression="attribute_not_exists(code)")
    except ClientError as exc:
        if error_code(exc) == "ConditionalCheckFailedException":
            raise CodeAlreadyExistsError from exc
        raise


def increment_click_count(code: str) -> None:
    try:
        table.update_item(
            Key={"code": code},
            UpdateExpression="ADD clicks :inc SET lastAccessedAt = :now",
            ExpressionAttributeValues={":inc": Decimal(1), ":now": int(time.time())},
        )
    except ClientError:
        # Redirecting the user is more important than failing because analytics did not update.
        pass


def extract_code(event: Dict[str, Any]) -> Optional[str]:
    params = event.get("pathParameters") or {}
    if params.get("code"):
        return params["code"]

    path = event.get("rawPath") or event.get("path") or ""
    code = path.strip("/").split("/", 1)[0]
    return code or None


def extract_stats_code(event: Dict[str, Any]) -> Optional[str]:
    params = event.get("pathParameters") or {}
    if params.get("code"):
        return params["code"]

    path = event.get("rawPath") or event.get("path") or ""
    parts = path.strip("/").split("/")
    if len(parts) == 2 and parts[0] == "stats":
        return parts[1] or None
    return None


def build_short_url(event: Dict[str, Any], code: str) -> str:
    domain = event.get("requestContext", {}).get("domainName")
    stage = event.get("requestContext", {}).get("stage")

    if domain:
        stage_part = "" if stage in (None, "$default") else f"/{stage}"
        return f"https://{domain}{stage_part}/{code}"

    base_url = os.environ.get("BASE_URL", "http://localhost:3000")
    return f"{base_url.rstrip('/')}/{code}"


def response(status_code: int, body: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": "application/json",
            "Access-Control-Allow-Origin": "*",
        },
        "body": json.dumps(body, default=str),
    }


def error_code(exc: ClientError) -> str:
    return exc.response.get("Error", {}).get("Code", "")


class CodeAlreadyExistsError(Exception):
    pass
