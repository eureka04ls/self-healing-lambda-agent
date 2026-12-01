"""A deliberately buggy Lambda used for the self-healing demo.

Computes an order total with tax and discount coupons.
Bugs: crashes when 'coupon' is missing, crashes on string prices,
and applies the discount after tax incorrectly as a raw number.
"""
import json

COUPONS = {"SAVE10": 0.10, "REINVENT": 0.25}


def lambda_handler(event, context):
    items = event["items"]
    subtotal = sum(i["price"] * i["qty"] for i in items)
    discount = COUPONS[event["coupon"]]
    total = subtotal * 1.08 - discount
    return {"statusCode": 200, "body": json.dumps({"total": round(total, 2)})}
