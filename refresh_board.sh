#!/usr/bin/env bash
# 살림줍줍 특가 보드 — 원클릭 갱신
#   git pull → build_site.py (drafts 파싱 + 종료·품절 라이브 재확인) → Cloudflare Pages 배포
# 사용: ./refresh_board.sh              (라이브 재확인 포함)
#       ./refresh_board.sh --no-recheck (재확인 없이 빌드 + 배포)
set -euo pipefail
cd "$(dirname "$0")"

# 1) GitHub Actions 가 커밋한 최신 drafts/ 를 당겨온다 (실패해도 로컬 drafts 로 계속)
if [ -d .git ]; then
  git pull --ff-only --quiet || echo "[warn] git pull 실패 — 로컬 drafts 로 계속합니다" >&2
fi

# 2) 빌드: drafts/*.md → data/deals.json → dist/
python3 build_site.py "$@"

# 3) Cloudflare Pages 배포 (CF_API_TOKEN 은 금고의 이름 있는 시크릿에서 환경변수로 들어온다)
if [ -z "${CF_API_TOKEN:-}" ]; then
  echo "CF_API_TOKEN 이 없습니다 — 배포를 건너뜁니다. (금고의 CF_API_TOKEN 을 환경변수로 넘겨 다시 실행하세요)" >&2
  exit 2
fi
CF_API_TOKEN="$CF_API_TOKEN" python3 deploy_pages.py
