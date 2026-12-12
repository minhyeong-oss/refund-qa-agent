# 환불 검증실

팀원이 “환불 화면 수정 완료”라고 보고하면 해당 장면의 QA 기준을 찾아 검사표를 작성한다. QA가 원문과 검사표를 승인하면 Playwright가 가상 주문 화면에서 환불을 요청한다. 같은 클릭에서 받은 서버 코드와 실제 화면 문구, 필요한 경우 저장된 거래 건수를 대조한다. 불일치와 수정 요청 초안, 담당자, 기한, 재검사 결과, 최종 승인자가 한 검사표에 남는다.

## 다운로드와 실행

GitHub의 **Code → Download ZIP**에서 소스를 받아 압축을 풀거나 다음 명령으로 복제한다. macOS 또는 Chromium이 지원되는 Linux와 Python 3.11 이상이 필요하다.

```sh
git clone https://github.com/minhyeong-oss/refund-qa-agent.git
cd refund-qa-agent
sh start.command
```

ZIP을 사용했다면 압축을 푼 폴더에서 `sh start.command`를 실행한다. 처음 실행할 때 전용 가상환경에 패키지를 설치한다. macOS에서는 설치된 Chrome을 우선 사용하고 그 외에는 Chromium을 설치한다. Linux에서는 Playwright가 사용하는 브라우저 시스템 라이브러리도 필요하다. 서버가 시작되면 같은 컴퓨터에서 [로컬 대시보드](http://127.0.0.1:18765)를 연다.

## 바로 시연하기

1. 첫 화면의 **검사 장면**에서 **한도 초과**를 누르면 업무 보고가 입력된다. **검사표 생성**을 누르면 잔액 5,000원인 주문에 8,000원을 요청하는 순서와 기대 문구의 출처가 표시된다. 팀의 보고를 쓰려면 첫 화면에서 **검사표 작성하기**를 선택한다.
2. **QA 확인자**에 이름을 입력하고 **원문 확인 · 검사표 승인**을 누른다. **v1 브라우저 검사**에서 응답 코드는 맞지만 화면에는 “처리 중 오류가 발생했습니다.”가 보인다. 기준 문구는 “환불 가능 금액을 확인해 주세요.”다.
3. 펼쳐진 **수정 요청 초안**에서 기대값과 관측값을 확인하고 담당자와 해결 기한을 저장한다. **v2 브라우저 검사**로 같은 절차를 다시 실행한다. 통과 결과를 검토한 사람이 **리허설 완료 · 촬영 승인**을 누르면 완료된다.
4. **기간 만료**를 R1으로 실행한 뒤 오른쪽 기준을 **R2**로 바꾸고 새 검사표를 생성한다. 검사 날짜가 7일·8일에서 14일·15일로 바뀐다. 제품은 계속 7일까지만 허용하므로 새 기준의 14일 주문에서 불일치가 발생한다. 기준 변경 전 검사표와 실행 기록도 열어볼 수 있다.

| 장면 | 한 번 더 볼 점 |
| --- | --- |
| 중복 환불 | 같은 주문을 두 번 전액 환불한다. 응답이 최초 성공에서 중복 거절로 바뀌고, 거래는 매번 1건이다. |
| 조건 충돌 | 중복과 만료가 겹치는 보고를 입력하면 우선순위를 묻는다. 시연에서는 확인할 장면의 예시를 선택해 보고를 구체화한다. |

로컬 모드는 예시 승인 문서, 예시 검사표 생성기, SQLite를 사용한다. 브라우저 조작, API 응답, 데이터베이스 조회, MCP 통신은 실제로 실행된다. 묶음에 들어 있는 기준과 v1·v2는 시연용 가상 주문을 위해 작성했다.

첫 화면의 결제 단말기·계산기·영수증·달력 사진은 Pexels 무료 실사 사진이며 앱에 포함돼 있다. 하단 **사진 출처**에서 사진별 작가와 원본을 확인할 수 있다. [Pexels 이용 조건](https://www.pexels.com/license/)

## 기존 AWS 계정 연결

리전과 인스턴스 ID를 모르면 프로젝트를 전달한 사람에게 **해당 AWS 계정의 로그인 초대 또는 SSO 접속 주소와 조회 권한**을 요청한다. 로그인한 계정에서 목록을 찾을 수 있다. 액세스 키나 DB 비밀번호를 채팅으로 주고받을 필요가 없다.

- **CloudShell**에서는 `discover_aws.py`를 업로드하고 `python3 discover_aws.py --all-regions`를 실행한다. 실행 환경에 boto3가 필요하다.
- **로컬 SSO 프로필**을 사용한다면 AWS CLI에서 `aws sso login --profile <프로필>`로 로그인하고 프로젝트 폴더에서 `.venv/bin/python discover_aws.py --profile <프로필> --all-regions`를 실행한다.
- 조회 결과의 `region`, `ec2`, `rds`, `knowledge_bases`에서 프로젝트 자원을 찾는다. `unavailable`은 해당 서비스의 조회 오류다. 리전을 알면 `--region <리전>`으로 좁힐 수 있다. 프로필 탐색 도구는 자원을 조회만 한다.

### EC2 한 대에서의 3티어 구성

| 계층 | 배치와 역할 |
| --- | --- |
| 화면 | 기존 EC2의 NGINX가 대시보드와 FastAPI 요청을 같은 주소에서 제공한다. |
| 애플리케이션 | 같은 EC2의 FastAPI가 보고 접수, 승인, 실행 이력을 관리한다. MCP 서버가 공유 Notion 보고·KB 원문을 읽고 승인된 검사표를 Playwright로 실행한다. |
| 데이터 | 기존 RDS PostgreSQL에 검사표, 실행별 관측, 조치·승인을 저장한다. S3의 기준서와 Bedrock KB는 QA 원문 검색에 쓴다. |

**Skill과 검사기.** `.claude/skills/verify-handoff/SKILL.md`의 절차를 Claude Agent SDK에 전달한다. Claude는 원문을 인용해 가상 주문 초기화, 요청, 화면·응답 관측, 거래 건수 조회를 조합한다. 서버가 원문 인용과 코드·문구·입력값·경계 조건을 검증한 뒤 QA에게 제시한다. 브라우저 실행기는 승인된 단계만 실행하며 검사값 일치 여부를 직접 계산한다. Claude 모드에서는 불일치 근거에 기반한 수정 제안도 초안에 덧붙인다.

**승인 기준 준비.** 기존 KB에 연결된 S3 데이터 소스의 시연용 경로에 장면별 원문과 같은 이름의 `.metadata.json` 파일을 짝지어 둔다. `criteria/`에 예시 네 쌍이 있다. 실제 기준에는 QA가 승인한 원문을 넣고 `project`, `approved`, `scene`, `revision` 메타데이터를 설정한다. Bedrock에서 데이터 소스를 **Sync**한 뒤 **Retrieve**로 원문과 출처가 조회되는지 확인한다. 기간 기준 R1/R2는 화면에서 현행 버전을 명시적으로 선택한다. [AWS 동기화 안내](https://docs.aws.amazon.com/bedrock/latest/userguide/kb-data-source-sync-ingest.html) · [AWS 검색 필터 안내](https://docs.aws.amazon.com/bedrock/latest/userguide/kb-test-config.html)

### 서비스 실행 설정

EC2 또는 로그인한 AWS 환경에서 아래 명령으로 실제 KB 조회를 확인할 수 있다. 앱과 같은 필터로 세 장면을 각각 조회한다. 승인 원문과 S3 출처를 찾으면 AWS 요청 ID를 표시하고, 하나라도 없으면 종료 코드 1을 반환한다.

```sh
.venv/bin/python -m refundqa.verify_kb --region <리전> --kb-id <기존-KB-ID>
```

| 설정 | 넣을 값 |
| --- | --- |
| `REFUND_SOURCE`, `BEDROCK_KB_ID`, `REFUND_PROJECT` | 각각 `bedrock`, 확인한 KB ID, 기준 메타데이터의 프로젝트 이름(기본 `refund-qa`) |
| `AWS_REGION`, `AWS_DEFAULT_REGION` | KB가 있는 리전 |
| `REFUND_PLANNER`, `CLAUDE_CODE_USE_BEDROCK`, `REFUND_MODEL` | 각각 `claude`, `1`, 해당 계정에서 호출할 수 있는 Claude 모델 또는 추론 프로필 ID |
| `DATABASE_URL` | 기존 PostgreSQL 서비스 계정의 접속 문자열. 서버에 RDS CA 파일을 두고 `sslmode=verify-full`과 `sslrootcert`를 지정한다. 앱은 해당 DB에 `refundqa_` 접두사가 붙은 전용 테이블을 만든다. |
| `NOTION_TOKEN`, `NOTION_PAGE_ID` | 선택 사항. 팀원이 공유한 보고 페이지 한 장에 읽기 권한을 부여하면 **Notion에서 불러오기**가 표시된다. 직접 입력도 지원한다. |
| `REFUND_DATA_DIR`, `REFUND_INTERNAL_ORIGIN` | EC2 서비스 예시는 각각 `/var/lib/refund-qa`, `http://127.0.0.1:8765`를 사용한다. |

EC2 역할에 대상 KB의 `bedrock:Retrieve`와 선택한 모델의 호출 권한이 필요하다. RDS 보안 그룹에서 해당 EC2의 PostgreSQL 접속을 허용한다. 자격 증명은 EC2 역할과 서버의 비밀 설정으로 공급한다. [Claude의 Bedrock 설정](https://code.claude.com/docs/en/amazon-bedrock)

1. 기존 EC2에 소스를 `/opt/refund-qa`에 배치하고 서비스 계정 `refundqa`를 준비한다. Python 3.11 이상으로 가상환경을 만들고 `.venv/bin/python -m pip install -r requirements.txt`를 실행한다.
2. Chromium 지원 Linux에서는 브라우저 시스템 라이브러리를 준비하고 `PLAYWRIGHT_BROWSERS_PATH=/opt/refund-qa/browsers .venv/bin/python -m playwright install chromium`으로 실행 파일을 설치한다. 서비스 계정이 읽고 실행할 수 있어야 한다. 이미 설치한 Chrome을 쓰려면 `REFUND_BROWSER`에 실행 파일의 절대 경로를 지정한다.
3. 위 설정은 서버의 `/etc/refundqa.env`에 공급한다. `deploy/refundqa.service`를 systemd에 등록해 시작하고 `deploy/refundqa-nginx.conf`를 기존 NGINX에 추가한다. NGINX 구성을 검사한 뒤 적용한다.
4. 계정의 기존 SSM 또는 SSH 터널로 EC2의 `127.0.0.1:8080`에 접속한다. 단일 검수자 시연을 전제로 화면의 확인자 이름을 이력에 기록한다. 여러 사용자가 접속할 때는 조직 로그인과 역할별 승인을 연동해야 한다.
5. 화면의 **실행 환경**에서 AWS KB·Claude Agent SDK·PostgreSQL을 확인하고 한도 초과 검사를 수행한다. 원문의 S3 출처, v1 불일치, v2 재검사, 새로고침 후 이력이 남는 것까지 확인하면 연결 검증이 끝난다.

## 검증 명령

패키지를 설치한 환경에서 프로젝트 디렉터리를 기준으로 실행한다.

```sh
.venv/bin/python -m unittest discover -s tests -p 'test_*.py' -v
.venv/bin/python tests/smoke.py
```

첫 명령은 네트워크 호출 없이 Bedrock 검색 요청 형식, 승인 메타데이터 필터와 Claude 응답 검증을 검사한다. 두 번째 명령은 임시 DB와 임시 포트에서 실제 브라우저로 세 환불 장면, 승인 전 차단, 기준 변경, 재검사와 승인 이력을 확인한다. 기존 AWS 계정의 실연결과 배포는 계정 접근 권한을 받은 후 위 절차로 검증한다.
