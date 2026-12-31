#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""살림줍줍 특가 보드 — Cloudflare Pages 직접 업로드 배포 (무료 플랜).

공식 Direct Upload 절차 (2026 기준):
  1) GET  /accounts/{acc}/pages/projects/{project}/upload-token        → 짧은 수명 JWT
  2) POST /pages/assets/check-missing   (JWT)  {hashes:[...]}
  3) POST /pages/assets/upload          (JWT)  [{key, value(base64), metadata:{contentType}, base64:true}]
  4) POST /pages/assets/upsert-hashes   (JWT)  {hashes:[...]}
  5) POST /accounts/{acc}/pages/projects/{project}/deployments (API 토큰, multipart)
        manifest = 일반 텍스트 필드(JSON 문자열, 키는 '/'로 시작)
        _headers = 파일 파트

asset key = BLAKE3(base64(file bytes) + extension).hexdigest()[:32]
CF_API_TOKEN 은 환경변수로만 받는다(출력하지 않음).
프로젝트가 없으면 자동으로 만든다(name=salim-hotdeal-board, production_branch=main).

사용:
  CF_API_TOKEN=... python3 deploy_pages.py          # dist/ 를 production 배포
  CF_API_TOKEN=... python3 deploy_pages.py --dry    # 목록만 출력(업로드 안 함)
  python3 deploy_pages.py -h|--help                 # 이 사용법만 출력 (exit 0)

안전 가드:
  - -h/--help 는 도움말만 출력하고 아무것도 배포하지 않는다(exit 0).
  - 알 수 없는 인자·오타는 즉시 종료(exit 2).
  - dist/ 에 index.html·app.js·styles.css·data/deals.json 이 없거나
    deals.json 이 깨졌거나, deals 목록에 closed 특가가 섞여 있으면 배포를 거부한다(exit 1).
"""
from __future__ import annotations

import base64
import json
import mimetypes
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import blake3

ROOT = Path(__file__).resolve().parent
ACC = os.environ.get("CF_ACCOUNT_ID", "3b9ca590d44dceb1a3bdf593b300c2dc")
PROJECT = "salim-hotdeal-board"
TOKEN = os.environ.get("CF_API_TOKEN", "")
API = "https://api.cloudflare.com/client/v4"
STAGE = ROOT / "dist"
SPECIAL = {"_headers", "_redirects", "_routes.json", "_worker.js"}
REQUIRED_STAGE_FILES = ("index.html", "app.js", "styles.css", "data/deals.json")
MIN_BYTES = {"index.html": 800, "app.js": 2000, "styles.css": 1000, "data/deals.json": 100}

USAGE = """살림줍줍 특가 보드 — Cloudflare Pages 직접 업로드 배포

사용:
  CF_API_TOKEN=... python3 deploy_pages.py         # dist/ 를 production 배포
  CF_API_TOKEN=... python3 deploy_pages.py --dry   # 목록만 출력(업로드 안 함)
  python3 deploy_pages.py -h|--help                # 이 도움말만 출력 (exit 0)

허용 옵션: --dry, -h, --help
알 수 없는 인자는 즉시 종료(exit 2).
dist/ 에 index.html·app.js·styles.css·data/deals.json 이 없으면 배포를 거부한다(exit 1).
"""


def parse_args(argv: list[str]) -> dict:
    args = list(argv)
    if any(a in ("-h", "--help") for a in args):
        print(USAGE)
        raise SystemExit(0)
    unknown = [a for a in args if a != "--dry"]
    if unknown:
        print("알 수 없는 인자: " + " ".join(unknown), file=sys.stderr)
        print(USAGE, file=sys.stderr)
        raise SystemExit(2)
    if args.count("--dry") > 1:
        print("--dry 를 두 번 넘겼습니다.", file=sys.stderr)
        raise SystemExit(2)
    return {"dry": "--dry" in args}


def check_stage_guard(stage: Path = STAGE) -> list[str]:
    problems: list[str] = []
    if not stage.is_dir():
        return [f"dist 디렉터리 없음: {stage}"]
    for name in REQUIRED_STAGE_FILES:
        fp = stage / name
        if not fp.is_file():
            problems.append(f"없음: dist/{name}")
            continue
        size = fp.stat().st_size
        if size < MIN_BYTES.get(name, 1):
            problems.append(f"비었거나 너무 작음: dist/{name} ({size}B)")
    dj = stage / "data" / "deals.json"
    if dj.is_file() and not any("data/deals.json" in p for p in problems):
        try:
            data = json.loads(dj.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get("deals"), list):
                problems.append("deals.json 에 deals 목록 없음")
            elif any(d.get("status") != "active" for d in data["deals"]):
                problems.append("deals.json 의 deals 목록에 active 가 아닌 특가가 섞여 있음")
        except Exception as e:  # noqa: BLE001
            problems.append(f"data/deals.json 파싱 실패: {e}")
    return problems


def api(url: str, method="GET", data: bytes | None = None, ctype: str | None = None, auth: str | None = None):
    headers = {"Authorization": "Bearer " + (auth or TOKEN)}
    if data is not None and ctype:
        headers["Content-Type"] = ctype
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            raw = r.read().decode()
            code = r.status
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        code = e.code
    try:
        return code, json.loads(raw)
    except json.JSONDecodeError:
        return code, raw


def ensure_project() -> bool:
    code, res = api(f"{API}/accounts/{ACC}/pages/projects/{PROJECT}")
    if code == 200 and isinstance(res, dict) and res.get("success"):
        return True
    payload = json.dumps({"name": PROJECT, "production_branch": "main"}).encode()
    code, res = api(f"{API}/accounts/{ACC}/pages/projects", "POST", payload, "application/json")
    if code == 200 and isinstance(res, dict) and res.get("success"):
        print("프로젝트 생성:", PROJECT)
        return True
    print("프로젝트 확인/생성 실패:", code, str(res)[:300], file=sys.stderr)
    return False


def asset_key(data: bytes, ext: str) -> str:
    return blake3.blake3(base64.b64encode(data) + ext.encode()).hexdigest()[:32]


def collect():
    assets = []
    special = {}
    for p in sorted(STAGE.rglob("*")):
        if not p.is_file():
            continue
        rel = str(p.relative_to(STAGE)).replace(os.sep, "/")
        if rel in SPECIAL:
            special[rel] = p.read_bytes()
            continue
        data = p.read_bytes()
        ext = p.suffix[1:] if p.suffix else ""
        key = asset_key(data, ext)
        ctype = mimetypes.guess_type(rel)[0] or "application/octet-stream"
        if rel.endswith(".html"):
            ctype = "text/html; charset=utf-8"
        elif rel.endswith(".js"):
            ctype = "text/javascript; charset=utf-8"
        elif rel.endswith(".css"):
            ctype = "text/css; charset=utf-8"
        elif rel.endswith(".json"):
            ctype = "application/json; charset=utf-8"
        elif rel.endswith(".svg"):
            ctype = "image/svg+xml"
        assets.append({"rel": rel, "key": key, "ctype": ctype, "size": len(data), "data": data})
    return assets, special


def main() -> int:
    opts = parse_args(sys.argv[1:])
    dry = opts["dry"]
    problems = check_stage_guard(STAGE)
    if problems:
        print("DEPLOY REFUSED — dist/ 가드 위반:", file=sys.stderr)
        for pr in problems:
            print("  - " + pr, file=sys.stderr)
        return 1
    if not dry and not TOKEN:
        print("CF_API_TOKEN 환경변수가 없습니다 — 배포할 수 없습니다.", file=sys.stderr)
        return 2

    assets, special = collect()
    manifest = {"/" + a["rel"]: a["key"] for a in assets}
    hashes = sorted({a["key"] for a in assets})
    print("assets:", len(assets), "unique hashes:", len(hashes), "special:", list(special), "manifest entries:", len(manifest))
    for a in assets:
        print(f"  /{a['rel']:24s} {a['size']:>7d}B  {a['key']}")
    if dry:
        return 0

    if not ensure_project():
        return 1

    # 1) upload token
    code, res = api(f"{API}/accounts/{ACC}/pages/projects/{PROJECT}/upload-token")
    jwt = (res.get("result") or {}).get("jwt") if isinstance(res, dict) else None
    print("upload-token:", code, "jwt?", bool(jwt))
    if not jwt:
        print("FAILED:", str(res)[:500])
        return 1

    # 2) check-missing (실패해도 계속)
    code, cm = api(f"{API}/pages/assets/check-missing", "POST", json.dumps({"hashes": hashes}).encode(), "application/json", auth=jwt)
    missing = hashes
    if code == 200 and isinstance(cm, dict) and isinstance(cm.get("result"), list):
        missing = [h for h in cm["result"] if isinstance(h, str)]
        print("check-missing:", code, "missing:", len(missing))
    else:
        print("check-missing:", code, str(cm)[:200], "→ 전체 업로드")

    # 3) upload
    by_key = {}
    for a in assets:
        by_key.setdefault(a["key"], a)
    todo = [by_key[h] for h in missing if h in by_key]
    batch_size = 50
    for i in range(0, len(todo), batch_size):
        batch = todo[i:i + batch_size]
        payload = [
            {"key": b["key"], "value": base64.b64encode(b["data"]).decode(), "metadata": {"contentType": b["ctype"]}, "base64": True}
            for b in batch
        ]
        code, up = api(f"{API}/pages/assets/upload", "POST", json.dumps(payload).encode(), "application/json", auth=jwt)
        print("assets/upload:", code, str(up)[:200])
        if code != 200:
            return 1

    # 4) upsert-hashes
    if missing:
        code, uh = api(f"{API}/pages/assets/upsert-hashes", "POST", json.dumps({"hashes": missing}).encode(), "application/json", auth=jwt)
        print("upsert-hashes:", code, str(uh)[:200])

    # 5) deployment (multipart)
    boundary = "----hd" + uuid.uuid4().hex
    body = bytearray()

    def text_field(name: str, value: str):
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode())
        body.extend(value.encode("utf-8"))
        body.extend(b"\r\n")

    def file_field(name: str, filename: str, data: bytes, ctype: str):
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(f'Content-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'.encode())
        body.extend(f"Content-Type: {ctype}\r\n\r\n".encode())
        body.extend(data)
        body.extend(b"\r\n")

    text_field("manifest", json.dumps(manifest, ensure_ascii=False))
    text_field("branch", "main")
    text_field("commit_message", "salim-hotdeal board deploy")
    for name, data in special.items():
        ctype = "text/plain; charset=utf-8"
        file_field(name, name, data, ctype)
    body.extend(f"--{boundary}--\r\n".encode())

    code, dep = api(
        f"{API}/accounts/{ACC}/pages/projects/{PROJECT}/deployments",
        "POST", bytes(body), "multipart/form-data; boundary=" + boundary,
    )
    if code != 200 or not isinstance(dep, dict) or not dep.get("success"):
        print("DEPLOY FAILED:", code, str(dep)[:800])
        return 1
    r = dep.get("result") or {}
    out = {
        "id": r.get("id"),
        "url": r.get("url"),
        "aliases": r.get("aliases"),
        "environment": r.get("environment"),
        "stage": (r.get("latest_stage") or {}).get("name"),
        "created_on": r.get("created_on"),
    }
    print("deploy ok:", json.dumps(out, ensure_ascii=False))
    for _ in range(30):
        time.sleep(3)
        c2, d2 = api(f"{API}/accounts/{ACC}/pages/projects/{PROJECT}/deployments/{r.get('id')}")
        st = ((d2.get("result") or {}).get("latest_stage") or {}).get("status") if isinstance(d2, dict) else None
        name = ((d2.get("result") or {}).get("latest_stage") or {}).get("name") if isinstance(d2, dict) else None
        print("  stage:", name, st)
        if st in ("success", "failure", "canceled"):
            break
    (ROOT / "build").mkdir(exist_ok=True)
    (ROOT / "build" / "last_deploy.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
