"""List existing EC2, RDS and Bedrock knowledge bases using the signed-in AWS account."""
import argparse
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError, ProfileNotFound

CONFIG = Config(connect_timeout=4, read_timeout=10, retries={"max_attempts": 1})


def inventory(session, region):
    result = {"region": region, "ec2": [], "rds": [], "knowledge_bases": [], "unavailable": {}}
    services = (("ec2", "ec2"), ("rds", "rds"), ("knowledge_bases", "bedrock-agent"))
    for field, service in services:
        try:
            client = session.client(service, region_name=region, config=CONFIG)
            if field == "ec2":
                pages = client.get_paginator("describe_instances").paginate(
                    Filters=[{"Name": "instance-state-name", "Values": ["running", "stopped"]}])
                for page in pages:
                    for group in page["Reservations"]:
                        for instance in group["Instances"]:
                            tag = next((t["Value"] for t in instance.get("Tags", []) if t["Key"] == "Name"), "")
                            result[field].append({"id": instance["InstanceId"], "name": tag, "state": instance["State"]["Name"]})
            elif field == "rds":
                for page in client.get_paginator("describe_db_instances").paginate():
                    result[field].extend({"id": db["DBInstanceIdentifier"], "engine": db["Engine"]}
                                         for db in page["DBInstances"])
            else:
                token = None
                while True:
                    page = client.list_knowledge_bases(**({"nextToken": token} if token else {}))
                    result[field].extend({"id": x["knowledgeBaseId"], "name": x["name"], "status": x["status"]}
                                         for x in page.get("knowledgeBaseSummaries", []))
                    token = page.get("nextToken")
                    if not token:
                        break
        except (BotoCoreError, ClientError) as exc:
            result["unavailable"][field] = (exc.response["Error"]["Code"] if isinstance(exc, ClientError)
                                            else type(exc).__name__)
    return result


def main():
    parser = argparse.ArgumentParser(description="기존 AWS 자원을 읽기 전용으로 조회합니다.")
    parser.add_argument("--profile", help="기존 AWS 프로필")
    parser.add_argument("--region", help="조회할 리전")
    parser.add_argument("--all-regions", action="store_true", help="활성 리전을 함께 조회")
    args = parser.parse_args()
    try:
        session = boto3.Session(profile_name=args.profile)
        region = args.region or session.region_name or os.getenv("AWS_REGION") or "ap-northeast-2"
        if not session.get_credentials():
            raise NoCredentialsError()
        who = session.client("sts", region_name=region, config=CONFIG).get_caller_identity()
        print("인증 확인 · 계정 끝 네 자리", who["Account"][-4:], file=sys.stderr)
        regions = [region]
        if args.all_regions:
            ec2 = session.client("ec2", region_name=region, config=CONFIG)
            try:
                regions = sorted(r["RegionName"] for r in ec2.describe_regions()["Regions"])
            except ClientError as exc:
                print("전체 리전 목록을 읽을 수 없어 지정된 리전만 조회합니다.", region,
                      exc.response["Error"]["Code"], file=sys.stderr)
        # Each thread gets its own session.
        def scan(r):
            return inventory(boto3.Session(profile_name=args.profile), r)
        with ThreadPoolExecutor(max_workers=4) as pool:
            print(json.dumps(list(pool.map(scan, regions)), ensure_ascii=False, indent=2))
    except (NoCredentialsError, ProfileNotFound):
        print("AWS 인증을 찾지 못했습니다. 해당 계정의 CloudShell 또는 로그인된 SSO 프로필에서 실행해 주세요.", file=sys.stderr)
        return 2
    except (BotoCoreError, ClientError) as exc:
        code = exc.response["Error"]["Code"] if isinstance(exc, ClientError) else type(exc).__name__
        print("AWS 계정 또는 리전 조회를 완료하지 못했습니다.", code, file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
