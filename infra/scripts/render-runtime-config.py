"""Render public frontend runtime settings from an existing CloudFormation stack."""
import argparse
import json
from pathlib import Path

import boto3


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--profile", default="novamind")
    parser.add_argument("--region", default="us-east-1")
    parser.add_argument("--stack", default="NovaMindImageDev")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    stack = boto3.Session(profile_name=args.profile, region_name=args.region).client(
        "cloudformation").describe_stacks(StackName=args.stack)["Stacks"][0]
    outputs = {entry["OutputKey"]: entry["OutputValue"] for entry in stack["Outputs"]}
    required = ("ApiUrl", "UserPoolId", "UserPoolClientId")
    if any(not outputs.get(key) for key in required):
        raise ValueError("Existing stack is missing public frontend outputs")
    config = {"apiBaseUrl": outputs["ApiUrl"].rstrip("/"), "environment": "dev",
              "cognitoRegion": args.region, "cognitoUserPoolId": outputs["UserPoolId"],
              "cognitoClientId": outputs["UserPoolClientId"], "premiumBedrockEnabled": False}
    target = Path(args.output)
    if not target.parent.is_dir():
        raise ValueError("Build the frontend before rendering runtime configuration")
    target.write_text("window.NOVAMIND_CONFIG = " + json.dumps(config, separators=(",", ":")) + ";\n",
                      encoding="utf-8")
    print("Rendered public runtime configuration from existing stack outputs")


if __name__ == "__main__":
    main()
