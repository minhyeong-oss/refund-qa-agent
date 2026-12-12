"""Verify that the existing Bedrock knowledge base returns each approved QA rule."""
import argparse
import os
import sys

from .config import SCENES, Unavailable
from .sources import retrieve_from_bedrock


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kb-id", default=os.getenv("BEDROCK_KB_ID"), help="기존 Bedrock KB ID")
    parser.add_argument("--region", default=os.getenv("AWS_REGION"), help="기존 KB의 AWS 리전")
    parser.add_argument("--expiry-revision", choices=["R1", "R2"], default="R1")
    args = parser.parse_args()
    if not args.kb_id:
        parser.error("BEDROCK_KB_ID 또는 --kb-id가 필요합니다.")
    versions = {name: args.expiry_revision if name == "expiry" else "R1" for name in SCENES}
    complete = True
    for name, label in SCENES.items():
        try:
            rules, request_id = retrieve_from_bedrock("환불 " + label, versions, name, args.kb_id, args.region)
        except Unavailable as exc:
            cause = exc.__cause__
            code = getattr(cause, "response", {}).get("Error", {}).get("Code")
            print(str(exc), code or "", file=sys.stderr)
            return 1
        found = len(rules) == 1 and rules[0].uri.startswith("s3://") and bool(request_id)
        print(label, versions[name], "승인 원문 확인" if found else "승인 원문 미확인",
              "AWS 요청 ID", request_id or "미확인")
        complete = complete and found
    return 0 if complete else 1


if __name__ == "__main__":
    raise SystemExit(main())
