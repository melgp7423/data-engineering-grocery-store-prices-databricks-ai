import json
import os
import sys

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_ROOT, "src", "aws", "extract", "extract_walmart_neighborhood_market_grocery_prices"))

from handler import lambda_handler


def test_returns_200():
    response = lambda_handler({}, None)
    assert response["statusCode"] == 200


def test_body_is_expected_message():
    response = lambda_handler({}, None)
    assert json.loads(response["body"]) == "Hello from Lambda!"


def test_response_has_required_keys():
    response = lambda_handler({"key": "value"}, None)
    assert {"statusCode", "body"} <= response.keys()