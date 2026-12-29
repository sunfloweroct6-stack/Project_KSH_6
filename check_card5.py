"""Lubuntu에서 실행 중인 서버와 SQLite, 저장한 JSON을 대조한다. 원문은 출력하지 않는다."""
import argparse
from contextlib import closing
from datetime import datetime
from http.client import HTTPConnection
import json
from pathlib import Path
import sqlite3

import storage
from diary_export import save_full
from review_store import read_review

BASE = Path(__file__).resolve().parent
WARN = "지금은 로그인이 없어 링크를 아는 사람은 누구나 볼 수 있습니다. 남이 봐도 괜찮은 내용만 넣으세요"


def require(ok, text):
    if not ok:
        raise SystemExit("확인 필요 · " + text)


def fetch(url):
    with closing(HTTPConnection("127.0.0.1", 5006, timeout=10)) as con:
        con.request("GET", url, headers={"Cache-Control": "no-cache"})
        res = con.getresponse()
        require(res.status == 200, f"{url} 응답 {res.status} · 실행 중인 서버를 확인하세요.")
        if url == "/export.json":
            require(res.getheader("Content-Type", "").startswith("application/json")
                    and "attachment" in res.getheader("Content-Disposition", ""), "내보내기 응답 형식")
        return res.read().decode("utf-8")


def original_rows():
    contract = json.loads((BASE/"contracts/pds-schema-v2.json").read_text(encoding="utf-8"))
    uri = storage.DB.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        require(not db.execute("PRAGMA foreign_key_check").fetchall(), "외래키 오류")
        require(db.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "DB 무결성")
        tables = {}
        for table in ("plans", "plan_versions", "tasks", "task_completions", "execution_logs", "reviews"):
            order = "plan_id, version" if table == "plan_versions" else "1"
            rows = db.execute(f"SELECT * FROM {table} ORDER BY {order}")
            cols = [col[0] for col in rows.description]
            require(cols == list(contract["tables"][table]["columns"]), table + " 열 정의")
            tables[table] = [dict(r) for r in rows]
        print("DB 무결성 ok · 외래키 오류 0 · 여섯 테이블 열 일치")
        return tables


def visible(tables):
    data = dict(tables)
    data["tasks"] = [r for r in data["tasks"] if r["deleted_at"] is None]
    ids = {r["id"] for r in data["tasks"]}
    for key in ("task_completions", "execution_logs"):
        data[key] = [r for r in data[key] if r["task_id"] in ids]
    return data


def compare(doc, tables, scope):
    require(doc.get("schema_version") == 2 and doc.get("timezone") == "Asia/Seoul"
            and doc.get("time_unit") == "minute" and doc.get("scope") == scope,
            "스키마 버전, 서울 시간대, 시간 단위 또는 내보내기 범위")
    data = doc["tables"]
    require(set(data) == set(tables), "테이블 목록")
    changed = [key for key in tables if json.dumps(data[key], sort_keys=True)
               != json.dumps(tables[key], sort_keys=True)]
    require(not changed, ", ".join(changed) + " 값이 달라졌습니다. 변경 내용을 확인한 뒤 필요하면 before부터 다시 실행하세요.")


def summary(data, pid):
    plan = [r for r in data["plan_versions"] if r["plan_id"] == pid]
    require(plan, f"계획 #{pid} 없음 · --plan 옵션으로 실제 번호를 지정하세요.")
    tasks = [r for r in data["tasks"] if r["plan_id"] == pid]
    ids = {r["id"] for r in tasks}
    logs = [r for r in data["execution_logs"] if r["task_id"] in ids]
    completed = {r["task_id"] for r in data["task_completions"]} & ids
    today = datetime.now(storage.SEOUL).date().isoformat()
    actual = sum(r["actual_min"] for r in logs)
    expected = sum(t["expected_min"] for t in tasks)
    late = sum(t["due_date"] < today and t["id"] not in completed for t in tasks)
    blocked = len({r["task_id"] for r in logs if r["blocker"].strip()})
    totals = dict(planned=len(tasks), completed=len(completed), late=late, blocked=blocked,
                  expected_min=expected, actual_min=actual, delta=actual-expected)
    require(totals == read_review(pid)["totals"], "회고 집계 불일치")
    page = fetch(f"/plans/{pid}/review")
    require(all(f'data-metric="{key}"' in page for key in totals), "회고 화면 일곱 지표")
    review = next((r for r in data["reviews"] if r["plan_id"] == pid), None)
    linked = review and review["next_plan_id"]
    print(f"서울 기준 {today} · 계획 #{pid} · 버전 수 {len(plan)}")
    print("계획 / 완료 / 지연 / 막힘", len(tasks), len(completed), late, blocked)
    print("예상 / 실제 / 차이 (분)", expected, actual, actual-expected)
    print("활성 할 일에 연결된 실행 기록 수", len(logs))
    print("회고 원본 대조 PASS")
    print("회고 저장", "완료" if review else "미저장")
    print("개선점을 반영한 다음 계획 번호", linked or "아직 미등록")
    print("현재 계획에서 추가로 필요한 활성 할 일 수", max(0, 5-len(tasks)))
    print("현재 계획에서 추가로 필요한 실행 기록 수", max(0, 3-len(logs)))
    print("실제 수행한 내용인지와 공개 가능 여부는 직접 확인하세요.")


def run(mode, pid, optional_file):
    evidence = BASE / "evidence"
    require(not evidence.is_symlink(), "evidence 경로")
    evidence.mkdir(mode=0o700, exist_ok=True)
    require(WARN in fetch("/"), "홈의 공개 안내 문구 또는 접속 주소")
    original = original_rows()
    public = visible(original)
    for _ in range(2):
        compare(json.loads(fetch("/export.json")), public, "visible")
    print("첫 화면 공개 안내 · 웹 JSON 두 번 조회와 원본 대조 PASS")
    if optional_file:
        compare(json.loads(optional_file.read_bytes()), public, "visible")
        print("직접 내려받은 공개용 JSON 대조 PASS")
    summary(public, pid)
    if mode == "before":
        path = save_full()
        compare(json.loads(path.read_bytes()), original, "full")
        marker = evidence / ("card5_ref_" + path.stem.removeprefix("pds-diary-full-") + ".txt")
        with marker.open("x", encoding="utf-8") as f:
            f.write(path.name)
        print("전체 파일", path)
        print("전체 JSON 여섯 테이블 대조 PASS")
        print("BEFORE PASS · 저장 내용을 바꾸지 않고 새로고침과 서버 재시작을 진행하세요.")
    else:
        refs = sorted(evidence.glob("card5_ref_*.txt"))
        require(refs, "먼저 before를 실행하세요.")
        name = refs[-1].read_text(encoding="utf-8").strip()
        require(Path(name).name == name and name.startswith("pds-diary-full-") and name.endswith(".json"),
                "전체 파일 이름")
        path = BASE / "exports" / name
        require(path.is_file() and not path.is_symlink(), "비교할 전체 파일 경로")
        compare(json.loads(path.read_bytes()), original, "full")
        print("비교한 전체 파일", path.name)
        print("AFTER PASS · 기준 파일과 현재 DB의 ID, 날짜, 값, 단위가 모두 일치합니다.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["before", "after"])
    parser.add_argument("--plan", type=int, default=1)
    parser.add_argument("--download", type=Path)
    args = parser.parse_args()
    try:
        run(args.mode, args.plan, args.download)
    except (ConnectionError, TimeoutError):
        raise SystemExit("서버 연결 실패 · 첫 번째 터미널에서 Flask 5006번 서버를 확인하세요.")
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
        raise SystemExit(f"확인 필요 · {type(exc).__name__} · 파일 경로와 DB 구조, JSON 형식을 확인하세요.")
