#!/bin/bash
# ─────────────────────────────────────────────────────────────
# k-moonshot-dashboard (canonical, GitHub 최종 기준) → k-moonshot-wiki/docs 미러 동기화
#   · index.html + 대시보드 데이터(json) + 자료실 파일(files/)을 wiki/docs로 복사
#   · news.json 은 wiki 자체 뉴스 파이프라인이 관리하므로 제외
#   · post-commit 훅에서 자동 실행 → 파일 미러 후 wiki docs 커밋·푸시(best-effort)
# ─────────────────────────────────────────────────────────────
set -e
SRC="/Users/jwnam/k-moonshot-dashboard"
WIKI="/Users/jwnam/k-moonshot-wiki"
DST="$WIKI/docs"

[ -d "$DST" ] || { echo "[sync] 대상 없음: $DST"; exit 0; }

# ⓪ 갱신날짜 자동 스탬프 — 대시보드 업데이트(=동기화)마다 meta.updated_at 을 오늘 날짜로 갱신
#    (포맷 보존: updated_at 값만 교체)
TODAY="$(date '+%Y-%m-%d')"
/usr/bin/python3 - "$SRC/data/dashboard.json" "$TODAY" <<'PY' || true
import re, sys
path, today = sys.argv[1], sys.argv[2]
s = open(path, encoding="utf-8").read()
s2 = re.sub(r'("updated_at"\s*:\s*")[^"]*(")', r'\g<1>%s\g<2>' % today, s, count=1)
if s2 != s:
    open(path, "w", encoding="utf-8").write(s2)
    print("[sync] 갱신날짜 스탬프: %s" % today)
PY

# ① 파일 미러
cp "$SRC/index.html" "$DST/index.html"
mkdir -p "$DST/data"
for f in dashboard.json kddf_pipeline.json pipeline_clinical_ctgov.json resources.json; do
  [ -f "$SRC/data/$f" ] && cp "$SRC/data/$f" "$DST/data/$f"
done
# 사업별 수행현황 데이터(사업현황 신호등·상세) 미러
if [ -d "$SRC/data/projects" ]; then
  mkdir -p "$DST/data/projects"
  rsync -a --delete "$SRC/data/projects/" "$DST/data/projects/"
fi
if [ -d "$SRC/files" ]; then
  rsync -a --delete "$SRC/files/" "$DST/files/"
fi
echo "[sync] 파일 미러 완료 ($(date '+%F %T'))"

# ② wiki docs 커밋·푸시 (best-effort — 실패해도 훅 중단 안 함)
# rebase 실패 가드: 깨진 상태(detached HEAD / 진행중 rebase)면 아무것도 커밋하지 않고 중단.
#                   pull --rebase 실패 시 rebase --abort 로 되돌리고 push 생략(수동 병합 유도).
{
  if [ -d "$WIKI/.git/rebase-merge" ] || [ -d "$WIKI/.git/rebase-apply" ]; then
    echo "[sync] ⚠️ 진행중인 rebase 감지 — 동기화 중단(수동 확인 필요)"
  elif ! git -C "$WIKI" symbolic-ref -q HEAD >/dev/null; then
    echo "[sync] ⚠️ detached HEAD 감지 — 동기화 중단(수동 확인 필요)"
  else
    git -C "$WIKI" add docs/
    if ! git -C "$WIKI" diff --cached --quiet; then
      git -C "$WIKI" commit -q -m "sync: 대시보드 미러 (canonical→docs) $(date '+%F %T')"
      if git -C "$WIKI" pull --rebase --autostash origin main; then
        git -C "$WIKI" push origin main && echo "[sync] wiki docs 푸시 완료"
      else
        git -C "$WIKI" rebase --abort 2>/dev/null || true
        echo "[sync] ⚠️ rebase 충돌 — abort 후 push 생략(수동 병합 필요)"
      fi
    else
      echo "[sync] wiki docs 변경 없음"
    fi
  fi
} || echo "[sync] wiki 커밋/푸시 스킵(오류 무시)"
