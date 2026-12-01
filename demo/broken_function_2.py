"""A second deliberately buggy Lambda: builds a welcome message for a new user.

Bugs: crashes when 'name' is missing, crashes when 'age' is an int
(string concatenation), and treats 'is_vip' strings like "false" as True.
"""
import json


def lambda_handler(event, context):
    name = event["name"].strip().title()
    msg = "Welcome, " + name + "! You are " + event["age"] + " years old."
    if event.get("is_vip"):
        msg += " Enjoy your VIP lounge access."
    return {"statusCode": 200, "body": json.dumps({"message": msg})}
