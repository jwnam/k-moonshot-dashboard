#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
sync_projects.py — K-문샷 사업별 「마일스톤·성과관리 양식」 docx → 대시보드 JSON 변환

용도
  연구책임자가 Google Drive(/사업관리/__전략·__핵심·__협력사업현황/<사업명>/)에 올린
  「마일스톤·성과관리 양식_<사업명>.docx」를 파싱하여 data/projects/<id>.json 을 생성/갱신한다.

운영 흐름 (월간)
  · 매월 25일 : 연구책임자에게 성과 업데이트 문의 + 작성 안내 메일 자동 발송 (별도 routine)
  · 매월  1일 : docx 동기화 → 본 스크립트로 JSON 갱신 → 신호등 재계산 → wiki 반영 → 배포
  ※ 실제 월간 동기화는 Claude가 Google Drive MCP로 docx를 읽어 수행하며,
    본 스크립트는 로컬에 내려받은 .docx 를 파싱하거나 파싱 로직의 단일 기준(SSOT)으로 쓴다.

사용법
  pip install python-docx
  # 단일 사업(docx 1개)
  python3 scripts/sync_projects.py --docx "마일스톤·성과관리 양식_디지털AI세포.docx" --id digital-ai-cell
  # 멀티과제 사업(사업 폴더 하위=과제 폴더들; 한국인디지털분자지도·AI네이티브 자율실험실 등)
  #  → 각 과제 폴더의 「*마일스톤·성과관리 양식*.docx」를 파싱해 tasks[] 구성.
  #    docx가 없거나 빈 양식(ㅇㅇㅇ/YYYY·예시행)인 과제도 task_name 틀은 생성(하위 링크 유지).
  python3 scripts/sync_projects.py --biz-dir "<사업폴더경로>" --id p-ai-native-autolab --name "AI네이티브 첨단바이오 자율실험실"
  python3 scripts/sync_projects.py --recompute-lights   # 전체 JSON 신호등만 재계산

파싱 범위(단일/과제 공통)
  · 사업개요(주관기관·연구책임자[공동 분리]·기간·연구비·목표·연구내용·관련성·이메일)
  · 마일스톤 표(연차/분기/연번/주요 마일스톤/달성기준/달성현황 → ●◑○ 신호등). 빈 예시행(title 없음·'…')은 제외.
  · 데이터·AI모델·신약개발 성과 표, 연구 진행현황 표(작성일/작성자/연번/연구결과/성과구분).

이메일 추출
  사업개요 '이메일 주소' 행에서 주관/공동 연구책임자·작성담당자 이메일을
  쉼표(,)·세미콜론(;)·공백으로 구분된 문자열에서 정규식으로 추출하여 overview.emails 에 기록.
"""
import argparse, json, re, sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROJ_DIR = ROOT / "data" / "projects"

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
MS_SYMBOLS = {"●", "◑", "○"}


def extract_emails(text: str):
    """쉼표/세미콜론/공백 등으로 구분된 문자열에서 이메일 주소만 추출 (중복 제거, 순서 유지)."""
    if not text:
        return []
    found = EMAIL_RE.findall(text)
    seen, out = set(), []
    for e in found:
        el = e.strip().rstrip(".,;")
        if el.lower() not in seen:
            seen.add(el.lower())
            out.append(el)
    return out


def detect_status(cell: str) -> str:
    """달성현황 셀에서 마일스톤 상태 기호 판별(●달성/◑수행중/○미달성). 없으면 '' 반환.
    · docx 텍스트 '달성'→● / '수행중'·'진행 중'→◑ / '미달성'·공란→○
    · 신호등 계산 시 ●(달성)만 제외, ◑(수행중)·○(미달성)은 모두 미달성으로 지체 반영."""
    for sym in ("●", "◑", "○"):
        if sym in (cell or ""):
            return sym
    return ""


def months_overdue(due_str: str, now: datetime) -> int:
    try:
        due = datetime.strptime(due_str, "%Y-%m-%d")
    except (ValueError, TypeError):
        return 0
    if due >= now:
        return 0
    return (now.year - due.year) * 12 + (now.month - due.month)


def compute_light(project: dict, now: datetime = None):
    """신호등 자동 판정 — index.html computeLight() 와 동일 규칙."""
    now = now or datetime.now()
    st = project.get("status") or {}
    verdicts = sum(1 for c in (project.get("check_history") or []) if c.get("delayed"))
    if st.get("override"):
        return {"light": st["override"], "reasons": ["관리자 수동 지정"],
                "delay_quarters": 0, "delay_verdicts": verdicts}

    dated = [m for m in (project.get("milestones") or []) if m.get("due")]
    if not dated:
        return {"light": "미정", "reasons": ["마일스톤 일정(분기말) 정보 미입력 — 판정 보류"],
                "delay_quarters": 0, "delay_verdicts": verdicts}

    max_over, n_delayed = 0, 0
    for m in dated:
        if m.get("status") == "●":
            continue
        ov = months_overdue(m["due"], now)
        if ov > 0:
            n_delayed += 1
            max_over = max(max_over, ov)

    reasons = []
    if n_delayed == 0:
        light = "green"; reasons.append("마일스톤 일정대로 진행")
    elif max_over <= 6:
        light = "yellow"; reasons.append(f"마일스톤 지체 {max_over}개월(2분기 이내), 지체 {n_delayed}건")
    elif max_over <= 12:
        light = "orange"; reasons.append(f"마일스톤 지체 {max_over}개월(3분기~1년), 지체 {n_delayed}건")
    else:
        light = "red"; reasons.append(f"마일스톤 지체 {max_over}개월(1년 이상), 지체 {n_delayed}건")

    rank = {"green": 0, "yellow": 1, "orange": 2, "red": 3}
    def worse(a, b):
        return b if rank[b] > rank[a] else a
    if verdicts >= 3:
        light = worse(light, "red"); reasons.append(f"분기점검 지체판정 {verdicts}회(3회 이상)")
    elif verdicts >= 2:
        light = worse(light, "orange"); reasons.append(f"분기점검 지체판정 {verdicts}회(2회 이상)")
    elif verdicts == 1:
        reasons.append("분기점검 지체판정 1회")

    return {"light": light, "reasons": reasons,
            "delay_quarters": round(max_over / 3, 1), "delay_verdicts": verdicts}


def _cell_text(cell):
    # Google Docs 양식은 입력값을 <w:sdt>(콘텐츠 컨트롤)로 감싸며, cell.text 는 이를 건너뛴다.
    # 모든 <w:t> 하위 노드를 모아 sdt 안의 값까지 읽는다.
    from docx.oxml.ns import qn
    return ''.join(n.text or '' for n in cell._tc.iter(qn('w:t'))).strip()


def _rows(table):
    return [[_cell_text(c) for c in r.cells] for r in table.rows]


_QEND = {1: "03-31", 2: "06-30", 3: "09-30", 4: "12-31"}


def _split_co(s):
    """'연세대학교공동연구개발기관: 한국뇌연구원' → (주, 공동). 공동 구분자가 없으면 (s, None)."""
    if not s:
        return None, None
    parts = re.split(r'공동연구개발기관[:：]?|공동연구책임자[:：]?|공동\s*[:：]', s)
    main = parts[0].strip() or None
    co = parts[1].strip() if len(parts) > 1 and parts[1].strip() else None
    return main, co


def _num(s):
    """'9,500.4 (백만원)' → 9500.4. 숫자 없으면 None."""
    if not s:
        return None
    m = re.search(r'([\d,]+\.?\d*)', s.replace(' ', ''))
    return float(m.group(1).replace(',', '')) if m else None


def _is_placeholder(ov):
    """빈 양식 판별: 연구책임자가 'ㅇㅇㅇ'이거나 기간이 'YYYY' 플레이스홀더면 미작성."""
    pi = (ov.get("pi") or "")
    per = (ov.get("period_raw") or "")
    return ('ㅇㅇㅇ' in pi) or ('YYYY' in per) or (not ov.get("lead_org") and not ov.get("objective"))


def _find_table(tables, *header_kw):
    """헤더 행(첫 행)에 주어진 키워드가 모두 포함된 표를 찾아 반환. 없으면 None."""
    for tbl in tables:
        if not tbl:
            continue
        hdr = ' '.join(tbl[0])
        if all(k in hdr for k in header_kw):
            return tbl
    return None


def parse_milestones(tables):
    """마일스톤 표(헤더: 연차/분기/연번/주요 마일스톤/달성 기준/달성현황) → milestones[]."""
    tbl = _find_table(tables, "연차", "분기", "연번")
    if not tbl:
        return []
    ms, last_label, last_year = [], "", 1
    for r in tbl[1:]:
        if len(r) < 6 or not r[2].strip():
            continue
        if not r[3].strip() or '…' in r[2] or '...' in r[2]:
            continue  # 주요 마일스톤(title) 없거나 '…' 연번 = 빈 양식 예시 행 → 제외
        yl = re.search(r'(\d{4})', r[0]); ylab = yl.group(1) if yl else last_label
        ym = re.search(r'(\d)\s*차년도', r[0]); yr = int(ym.group(1)) if ym else last_year
        last_label, last_year = ylab, yr
        q = int(re.search(r'(\d)', r[1]).group(1)) if re.search(r'\d', r[1]) else 4
        sym = detect_status(r[5]) or ('○' if '미도래' in r[5] else '')
        ms.append({"year": yr, "year_label": ylab, "quarter": q, "no": r[2].strip(),
                   "title": r[3].strip(), "criteria": r[4].strip(), "status": sym,
                   "status_text": r[5].strip(), "due": f"{ylab}-{_QEND[q]}" if ylab else None})
    return ms


def parse_outcomes(tables):
    """데이터·AI모델·신약개발 성과 표 → {data, ai_model, drug}."""
    out = {"data": [], "ai_model": [], "drug": []}
    dt = _find_table(tables, "데이터명")
    if dt:
        for r in dt[1:]:
            if len(r) < 6 or not r[0].strip().isdigit():
                continue
            out["data"].append({"no": int(r[0]), "name": r[1].strip(), "type": r[2].strip(),
                                "target": r[3].strip(), "expected": r[4].strip(), "current": r[5].strip()})
    mt = _find_table(tables, "모델명")
    if mt:
        for r in mt[1:]:
            if len(r) < 6 or not r[0].strip().isdigit():
                continue
            out["ai_model"].append({"no": int(r[0]), "name": r[1].strip(), "function": r[2].strip(),
                                    "target": r[3].strip(), "expected": r[4].strip(), "current": r[5].strip()})
    gt = _find_table(tables, "적응증", "표적")
    if gt:
        for r in gt[1:]:
            if len(r) < 5 or not r[0].strip().isdigit():
                continue
            out["drug"].append({"no": int(r[0]), "indication": r[1].strip(), "target": r[2].strip(),
                                "modality": r[3].strip(), "ai": r[4].strip() if len(r) > 4 else "",
                                "current": r[5].strip() if len(r) > 5 else ""})
    return out


def parse_progress(tables):
    """연구 진행현황 표(헤더: 작성일/작성자/마일스톤 연번/연구결과/성과구분) → progress_log[]."""
    tbl = _find_table(tables, "작성일", "연구결과")
    if not tbl:
        return []
    log = []
    for r in tbl[1:]:
        if len(r) < 5 or not r[0].strip():
            continue
        log.append({"date": r[0].strip(), "author": r[1].strip(), "milestone": r[2].strip(),
                    "result": r[3].strip(), "type": r[4].strip()})
    return log


def parse_docx(path: Path, pid: str) -> dict:
    try:
        from docx import Document
    except ImportError:
        sys.exit("python-docx 필요: pip install python-docx")

    doc = Document(str(path))
    tables = [_rows(t) for t in doc.tables]

    ov = parse_overview(tables)
    proj = {
        "id": pid, "name": ov.pop("_name", None) or pid,
        "overview": ov,
        "milestones": parse_milestones(tables),
        "outcomes": parse_outcomes(tables),
        "progress_log": parse_progress(tables),
        "needs": {"difficulties": "", "data_needs": "", "collab_needs": ""},
        "status": {"light": "미정", "auto": True, "override": None}, "check_history": [],
        "source_doc": {"last_synced": datetime.now().strftime("%Y-%m-%d")}, "rfp_url": None,
    }
    proj["status"].update(compute_light(proj))
    return proj


def parse_overview(tables):
    """사업개요 표(라벨→값) → overview dict. (+내부용 _name 키로 사업명 전달)"""
    ov = {"lead_org": None, "pi": None, "co_pi": None, "period_raw": None,
          "period_start": None, "period_end": None, "budget_total_mw": None,
          "budget_26_mw": None, "budget_27_mw": None,
          "objective": None, "research_content": None, "mission_relevance": None,
          "emails": [], "_name": None}
    for tbl in tables:
        flat = {}
        for row in tbl:
            for i in range(0, len(row) - 1, 2):
                k, v = row[i], row[i + 1]
                if k:
                    flat[k] = v
        if "사업명" in flat: ov["_name"] = flat["사업명"] or None
        if "주관기관" in flat:
            lead, co = _split_co(flat["주관기관"])
            ov["lead_org"] = (lead + (f" (공동: {co})" if co else "")) if lead else None
        if "연구책임자" in flat:
            pi, copi = _split_co(flat["연구책임자"])
            ov["pi"], ov["co_pi"] = pi, copi
        if "사업기간" in flat:
            ov["period_raw"] = flat["사업기간"] or None
            m = re.findall(r'(\d{4}[-.]\d{2}[-.]\d{2})', flat["사업기간"] or "")
            if m:
                ov["period_start"] = m[0].replace('.', '-')
                if len(m) > 1: ov["period_end"] = m[1].replace('.', '-')
        if "총 연구비" in flat: ov["budget_total_mw"] = _num(flat["총 연구비"])
        if "사업 목표" in flat: ov["objective"] = flat["사업 목표"] or None
        if "주요 연구 내용" in flat: ov["research_content"] = flat["주요 연구 내용"] or None
        for k in flat:
            if "관련성" in k: ov["mission_relevance"] = flat[k] or None
            if "이메일" in k: ov["emails"] = extract_emails(flat[k])
    return ov


def parse_task_docx(path: Path, task_name: str) -> dict:
    """과제 1건 docx → task dict (멀티과제 사업의 tasks[] 원소). 빈 양식이면 빈 overview 유지."""
    from docx import Document
    tables = [_rows(t) for t in Document(str(path)).tables]
    ov = parse_overview(tables); ov.pop("_name", None)
    ms, oc, plog = parse_milestones(tables), parse_outcomes(tables), parse_progress(tables)
    if _is_placeholder(ov):  # 미작성 양식 → 플레이스홀더 값·예시 데이터 모두 비움
        for k in ("lead_org", "pi", "co_pi", "period_raw", "period_start", "period_end",
                  "budget_total_mw", "objective", "research_content", "mission_relevance"):
            ov[k] = None
        ms, oc, plog = [], {"data": [], "ai_model": [], "drug": []}, []
        note = "(성과관리 양식 작성 전 — 폴더 구조 기반 과제 틀)"
    else:
        note = "docx 표 파싱 (sync_projects.py)"
    return {"task_name": task_name, "overview": ov,
            "milestones": ms, "outcomes": oc, "progress_log": plog,
            "needs": {"difficulties": "", "data_needs": "", "collab_needs": ""}, "rfp": None,
            "status": {"light": "pending", "auto": True, "override": None}, "check_history": [],
            "source_doc": {"last_synced": datetime.now().strftime("%Y-%m-%d"), "source_note": note}}


def parse_multi(biz_dir: Path, pid: str, name: str = None, category: str = "협력사업현황") -> dict:
    """사업 폴더(하위=과제 폴더) → 멀티과제 사업 dict. 각 과제 폴더의 「*마일스톤·성과관리 양식*.docx」 파싱.
    docx가 없거나 빈 양식인 과제도 task_name 틀은 생성(하위 링크 유지)."""
    import unicodedata as U
    nfc = lambda s: U.normalize('NFC', s)
    subs = sorted([d for d in biz_dir.iterdir()
                   if d.is_dir() and not d.name.startswith('.') and d.name != 'Icon\r'],
                  key=lambda x: ('총괄' in nfc(x.name), nfc(x.name)))  # 총괄 뒤로

    def clean(folder):
        n = nfc(folder); n = re.sub(r'_?자율실험실$', '', n)
        n = n.replace('_AI네이티브', '').replace('-범용', '').replace('_', ' ').strip()
        return n or nfc(folder)

    tasks = []
    for sub in subs:
        # 과제 폴더 내 '마일스톤·성과관리' docx (동의서[양식N] 제외)
        docx = next((f for f in sub.iterdir()
                     if f.suffix.lower() == '.docx' and '마일스톤' in nfc(f.name)
                     and not nfc(f.name).startswith('[양식')), None)
        if docx:
            t = parse_task_docx(docx, clean(sub.name))
        else:
            t = parse_task_docx.__wrapped__ if False else {
                "task_name": clean(sub.name),
                "overview": parse_overview([]), "milestones": [],
                "outcomes": {"data": [], "ai_model": [], "drug": []}, "progress_log": [],
                "needs": {"difficulties": "", "data_needs": "", "collab_needs": ""}, "rfp": None,
                "status": {"light": "pending", "auto": True, "override": None}, "check_history": [],
                "source_doc": {"last_synced": datetime.now().strftime("%Y-%m-%d"),
                               "source_note": "(성과관리 양식 미작성 — 폴더 구조 기반 과제 틀)"}}
            t["overview"].pop("_name", None)
        tasks.append(t)
    return {"id": pid, "name": name or pid, "category": category, "folder_mark": None,
            "status": {"light": "pending", "auto": True, "override": None}, "check_history": [],
            "source_doc": {"last_synced": datetime.now().strftime("%Y-%m-%d")},
            "rfp_url": None, "tasks": tasks}


def save(proj: dict):
    PROJ_DIR.mkdir(parents=True, exist_ok=True)
    out = PROJ_DIR / f"{proj['id']}.json"
    out.write_text(json.dumps(proj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"✔ {out.relative_to(ROOT)}  신호등={proj['status']['light']}  emails={proj['overview']['emails']}")


def recompute_lights():
    for f in sorted(PROJ_DIR.glob("*.json")):
        if f.name == "index.json":
            continue
        p = json.loads(f.read_text(encoding="utf-8"))
        p.setdefault("status", {}).update(compute_light(p))
        f.write_text(json.dumps(p, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"✔ {f.name}  신호등={p['status']['light']}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--docx", help="단일 사업 .docx 경로")
    ap.add_argument("--biz-dir", help="멀티과제 사업 폴더 경로(하위=과제 폴더). 각 과제 docx를 파싱해 tasks[] 생성")
    ap.add_argument("--id", help="사업 id (예: digital-ai-cell)")
    ap.add_argument("--name", help="(멀티과제) 사업명 — 생략 시 id")
    ap.add_argument("--category", default="협력사업현황", help="(멀티과제) 사업구분 key")
    ap.add_argument("--recompute-lights", action="store_true", help="전체 JSON 신호등만 재계산")
    a = ap.parse_args()
    if a.recompute_lights:
        recompute_lights()
    elif a.biz_dir and a.id:
        proj = parse_multi(Path(a.biz_dir), a.id, a.name, a.category)
        out = PROJ_DIR / f"{a.id}.json"
        PROJ_DIR.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(proj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        filled = sum(1 for t in proj["tasks"] if t["milestones"] or t["overview"].get("objective"))
        print(f"✔ {out.relative_to(ROOT)}  과제 {len(proj['tasks'])}개(내용 보유 {filled}) · 마일스톤 {sum(len(t['milestones']) for t in proj['tasks'])}건")
    elif a.docx and a.id:
        save(parse_docx(Path(a.docx), a.id))
    else:
        ap.print_help()
