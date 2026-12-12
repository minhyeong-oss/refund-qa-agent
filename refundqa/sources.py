import json
import os
from urllib.request import Request, urlopen

from .config import CRITERIA, PROJECT, SCENES, SOURCE, Unavailable
from .plans import Rule


def retrieve(report, expiry_revision, scene=None):
    versions = {name: expiry_revision if name == "expiry" else "R1" for name in SCENES}
    if scene and scene not in versions:
        raise Unavailable("등록하지 않은 장면입니다.")
    if SOURCE == "local":
        result = []
        for name, revision in versions.items():
            if scene and name != scene:
                continue
            path = CRITERIA / f"{name}-{revision}.txt"
            try:
                passage = path.read_text(encoding="utf-8").strip()
            except (OSError, UnicodeError) as exc:
                raise Unavailable("로컬 예시 기준서를 읽을 수 없습니다. 기준 파일을 확인해 주세요.") from exc
            result.append(Rule(scene=name, revision=revision, uri=f"criteria/{path.name}",
                               text=passage))
        return result
    if SOURCE != "bedrock" or not os.getenv("BEDROCK_KB_ID"):
        raise Unavailable("Bedrock KB ID 또는 데이터 소스 설정을 확인해 주세요.")
    rules, _ = retrieve_from_bedrock(report, versions, scene, os.environ["BEDROCK_KB_ID"])
    return rules


def retrieve_from_bedrock(report, versions, scene, kb_id, region=None):
    """Return approved passages and AWS's request ID from one live Retrieve call."""
    import boto3
    from botocore.config import Config

    def eq(key, value):
        return {"equals": {"key": key, "value": value}}

    def criteria_filter(name):
        return {"andAll": [eq("project", PROJECT), eq("approved", True),
                           eq("scene", name), eq("revision", versions[name])]}

    filters = criteria_filter(scene) if scene else {"orAll": [criteria_filter(name) for name in versions]}
    try:
        client = boto3.client("bedrock-agent-runtime", region_name=region or os.getenv("AWS_REGION") or None,
                              config=Config(connect_timeout=4, read_timeout=15, retries={"max_attempts": 1}))
        response = client.retrieve(
            knowledgeBaseId=kb_id, retrievalQuery={"text": report[:1000]},
            retrievalConfiguration={"vectorSearchConfiguration": {"numberOfResults": 15,
                                    "filter": filters}})
    except Exception as exc:
        raise Unavailable("AWS KB 조회 실패. 프로필·리전·KB ID·Retrieve 권한을 확인해 주세요.") from exc
    grouped = {}
    for hit in response.get("retrievalResults", []):
        meta = hit.get("metadata", {})
        name, rev = meta.get("scene"), meta.get("revision")
        uri = hit.get("location", {}).get("s3Location", {}).get("uri")
        text = hit.get("content", {}).get("text", "").strip()
        if (name not in versions or rev != versions[name] or (scene and scene != name)
                or meta.get("project") != PROJECT or meta.get("approved") is not True
                or not uri or not text):
            continue
        by_uri = grouped.setdefault(name, {})
        by_uri.setdefault(uri, set()).add(text)
    result = []
    for name, documents in grouped.items():
        if len(documents) != 1:
            raise Unavailable("같은 장면·버전에 승인 원문이 여러 개입니다. QA 확인이 필요합니다.")
        uri, passages = next(iter(documents.items()))
        result.append(Rule(scene=name, revision=versions[name], uri=uri, text="\n".join(sorted(passages))))
    return result, response.get("ResponseMetadata", {}).get("RequestId")


def read_notion():
    token, page = os.getenv("NOTION_TOKEN"), os.getenv("NOTION_PAGE_ID")
    if not token or not page:
        raise Unavailable("Notion 보고 페이지와 읽기 전용 연결 정보가 필요합니다.")
    from urllib.parse import quote, urlencode
    lines = []
    pending = [page]
    pages_read = 0
    try:
        while pending and pages_read < 12:
            block = pending.pop(0)
            cursor = None
            while True:
                if pages_read >= 12:
                    raise Unavailable("보고 페이지가 시연 범위를 초과합니다. 한 장의 짧은 보고 페이지를 선택해 주세요.")
                params = {"page_size": 100}
                if cursor:
                    params["start_cursor"] = cursor
                url = f"https://api.notion.com/v1/blocks/{quote(block, safe='')}/children?{urlencode(params)}"
                req = Request(url, headers={"Authorization": f"Bearer {token}", "Notion-Version": "2025-09-03"})
                with urlopen(req, timeout=10) as resp:
                    data = json.load(resp)
                pages_read += 1
                for item in data["results"]:
                    kind = item["type"]
                    if kind in ("child_page", "child_database", "link_to_page", "synced_block"):
                        continue
                    content = "".join(part.get("plain_text", "") for part in item.get(kind, {}).get("rich_text", []))
                    if content.strip():
                        lines.append(content.strip())
                    if item.get("has_children"):
                        pending.append(item["id"])
                if not data.get("has_more"):
                    break
                cursor = data["next_cursor"]
        text = "\n".join(lines)
        if pending or not text or len(text) > 5000:
            raise Unavailable("조회한 보고가 비어 있거나 5,000자를 넘습니다.")
        return {"report": text, "source": f"https://www.notion.so/{page.replace('-', '')}"}
    except Unavailable:
        raise
    except Exception as exc:
        raise Unavailable("지정한 Notion 페이지를 읽을 수 없습니다. 권한과 페이지 ID를 확인해 주세요.") from exc
