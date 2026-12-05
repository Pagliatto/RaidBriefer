"""tarkov.dev 공개 데이터가 지난번과 달라졌는지 보고, 달라졌으면 디스코드 관리자 채널에 요약을 보낸다.

깃허브 Actions(.github/workflows/dev-data-watch.yml)가 3시간마다 실행한다 (2026-12-05 사용자: 깃허브 예약이 몇 시간씩 늦어서).
PvE·PvP 두 데이터를 한 번에 비교해서 카드 한 장으로 보낸다. 줄마다 [전체]·[PvE]·[PvP], 맵만 다른 같은 변화는 한 줄로.
중요도: 🔴 바로 확인(역할 멘션) / 🟡 확인 / 참고. 이 감시는 'RB 가 고쳐야 하나' 담당 (게임 자체 변화는 따로 도는 감시 도구 담당).
프로그램이 쓰는 dev 데이터는 모두 본다 (2026-11-29 사용자: 콜론타이가 빠진 걸 놓친 뒤 "우리가 쓰는 데이터는 다 알림").
카드 위쪽 = 우리 할 일이 생길 수 있는 것: 퀘스트(추가·삭제·이름·목표 글·맵·개수·자리 수·준비물 아이템·FIR·열쇠·
  자리 좌표·상인·레벨·퀘스트 맵·선행 퀘스트·위키 링크), 공식 한국어 목표 문장이 생기거나 없어짐, 지도 표시(탈출구·트랜짓·BTR 이름),
  보스 등장, 지도 그림·층 설정(tarkov-dev 저장소 maps.json).
카드 아래 '참고' = 프로그램이 저절로 따라가는 것: 탈출구 등 좌표 움직임, 블랙 디비전 등장, 잠긴 문·바닥 아이템·레이드 시간·맵 열쇠,
  은신처 필요한 것, 상인·아이템 이름.
글 비교는 영어 원문으로 한다 (한국어는 공식 문장이 있나 없나만: 번역 문구 수정까지 알리면 시끄러움). SPT·위키는 dev 가 아니라 안 봄.

우리가 손으로 적은 보정(data/corrections.json)과 겹치는 변경은 카드 맨 위에 따로 모은다
(dev 가 따라잡아 보정을 빼도 되는 것, 보정이 기대는 dev 값이 바뀐 것). 그래서 보스 등장 구역도 요약본에 담는다.

지난 상태는 요약본 폴더에 둔다: snapshot.json (PvE), snapshot-regular.json (PvP), status.json ('반영 현황' 글 번호와
데이터 종류별 마지막으로 바뀐 날). Actions 가 전용 가지에 보관한다.

쓰는 법
  python .github/scripts/dev_data_watch.py --snapshot-dir <요약본 폴더> [--dry-run] [--from-dir <폴더>] [--modes pve,regular]
  python .github/scripts/dev_data_watch.py --test [--mention] [--dry-run]
    --snapshot-dir  지난 요약본을 읽고, 끝나면 새 요약본으로 덮어씀 (없는 모드는 새로 만들고 그 모드 알림은 안 보냄)
    --dry-run    디스코드로 보내지 않고 보낼 내용만 출력 (요약본은 덮어씀)
    --test       연결 확인용 시험 카드 한 장만 보냄 (dev 데이터를 받지 않고 요약본도 건드리지 않음)
    --from-dir   인터넷 대신 폴더의 <모드>_<이름>.json (FILES·EXTRA_FILES) 과 map_views.json 을 읽음 (내 PC 시험용, 프로그램 cache 폴더 그대로)
    --corrections  보정 파일 경로 (기본: 이 저장소의 data/corrections.json, 시험용)
    --modes      비교할 데이터 (기본 pve,regular)

환경 변수
  WEBHOOK   알림을 보낼 디스코드 웹훅 (깃허브 Secrets). --dry-run 이 아닐 때만 씀
  ROLE_ID   🔴 가 있을 때 멘션할 디스코드 역할 번호 (깃허브 GAME_WATCH_ROLE_ID). 비었거나 숫자가 아니면 멘션 없이 보냄

끝날 때 표준 출력 마지막 줄: changed=true / changed=false (Actions 가 요약본을 올릴지 정함).
한쪽 모드를 받지 못했으면 받은 쪽은 그대로 처리하고, 마지막 줄을 찍은 뒤 종료 코드 1 (실행 기록에 실패로 보이게).
"""
import argparse
import hashlib
import http.client
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

# 데이터 종류: pve (PvE) / regular (PvP·시즌, 2026-11-30 모드 3개 지원). --mode 로 고름
MODE = "pve"
MODE_NAMES = {"pve": "PvE", "regular": "PvP"}
BASE_URL = "https://json.tarkov.dev/pve"
FILES = ("tasks", "tasks_en", "maps", "maps_en")
# 프로그램이 쓰는 나머지 dev 데이터 (2026-11-29 사용자: 우리가 쓰는 데이터는 다 알림). 못 받아도 실행은 계속
EXTRA_FILES = ("tasks_ko", "hideout", "hideout_en", "traders_en", "items_en")
# 지도 그림·층·좌표 설정 (프로그램 map_views.py 와 같은 주소, json.tarkov.dev 와 다른 곳)
VIEWS_URL = "https://raw.githubusercontent.com/the-hideout/tarkov-dev/main/src/data/maps.json"
# 덧붙여 보는 칸 (요약본 맨 위). 그날 못 받았으면 지난 값을 그대로 이어 씀
EXTRA_FIELDS = {"items": "아이템 이름", "traders": "상인 이름", "hideout": "은신처", "views": "지도 그림·층 설정"}
MISSING_LABELS = {"tasks_ko": "공식 한국어", "hideout": "은신처", "hideout_en": "은신처 이름", "traders_en": "상인 이름",
                  "items_en": "아이템 이름", "views": "지도 그림·층 설정"}
REFERENCE = "참고 · "  # 이 머리말로 시작하는 묶음은 '저절로 반영되는 변화' (카드 아래쪽, 줄 수 적게)
LINES_PER_REFERENCE = 5
HANGUL = re.compile("[가-힣]")
# 캐릭터 피규어(프레스티지 퀘스트용 타르코 피규어) 구분: 프로그램 app/map_views.py 와 같은 규칙.
# 2026-12 기준 dev 바닥 자리에 0곳 → 생기면 알림 (프로그램 지도에는 저절로 보임)
FIGURINE_NAME = re.compile(r"\bfigurine\b", re.I)
OLD_FIGURINES = {"573478bc24597738002c6175", "59e3639286f7741777737013", "59e3658a86f7741776641ac4",
                 "5bc9bc53d4351e00367fbcee", "5e54f62086f774219b0f1937", "62a091170b9d3c46de5b6cf2"}  # 옛 귀중품 피규어 6종
SNAPSHOT_VERSION = 1
COLOR = 0x6FB3EC      # 카드 왼쪽 세로줄 색 (파랑: 릴리스 공지의 호박색과 구분)
COLOR_URGENT = 0xE5534B  # 🔴 가 있는 카드
KST = timezone(timedelta(hours=9))
# 줄 중요도: 🔴 바로 확인(멘션) / 🟡 확인 / 참고 (프로그램이 저절로 따라가는 것)
RED, YELLOW, REF = "red", "yellow", "ref"
SECTION_NAMES = {RED: "🔴 바로 확인", YELLOW: "🟡 확인"}
# 바뀐 퀘스트 가운데 🔴 로 보는 변화 (diff_quest 의 글 머리). 나머지(레벨·상인·준비물·선행·위키 등)는 🟡
RED_QUEST_NOTES = ("이름 ", "퀘스트 맵", "목표 추가", "목표 삭제", "목표 글", "목표 맵", "개수 바뀜", "종류·선택")
# 바뀐 퀘스트 글 가운데 전후 값이 글에 다 들어 있는 것 (이 글이 같으면 두 모드에서 같은 변화)
SELF_DESCRIBING_NOTES = ("이름 ", "상인 ", "레벨 ", "퀘스트 맵")
# 적 이름(mob) → 사람이 읽는 이름. 표에 없는 이름은 원래 이름 그대로 (숨기지 않음)
MOB_NAMES = {
    "bossKolontay": "Kollontay", "bossBully": "Reshala", "bossKnight": "Goons", "bossGluhar": "Glukhar",
    "bossKilla": "Killa", "bossKojaniy": "Shturman", "bossSanitar": "Sanitar", "bossTagilla": "Tagilla",
    "bossZryachiy": "Zryachiy", "bossBoar": "Kaban", "bossPartisan": "Partisan", "sectantPriest": "컬티스트 사제",
    "blackDivision": "블랙 디비전", "PmcBot": "레이더", "ExUsec": "로그",
}
# '처음 보는 적'에서 빼는 이미 아는 이름 (감염자·PMC)
KNOWN_MOB_PREFIXES = ("infected",)
KNOWN_MOBS = {"pmcBEAR", "pmcUSEC"}
# '반영 현황' 글: 묶음 제목 → 데이터 종류 (보정 겹침·받지 못한 데이터는 데이터 변화가 아니라 뺌)
STATUS_KINDS = ("퀘스트", "공식 한국어", "지도 표시", "보스·적", "지도 그림·층", "지도 좌표·기타", "은신처", "상인·아이템 이름")
STATUS_OF_GROUP = {"새 퀘스트": "퀘스트", "사라진 퀘스트": "퀘스트", "바뀐 퀘스트": "퀘스트", "공식 한국어": "공식 한국어",
                   "지도 표시": "지도 표시", "보스 등장": "보스·적", "처음 보는 적": "보스·적", "블랙 디비전 등장": "보스·적",
                   "지도 그림·층 설정": "지도 그림·층", "지도 좌표": "지도 좌표·기타",
                   "맵 기타 (잠긴 문·바닥 아이템·레이드 시간·맵 열쇠)": "지도 좌표·기타", "은신처": "은신처",
                   "상인 이름": "상인·아이템 이름", "아이템 이름": "상인·아이템 이름"}
SNAPSHOT_FILES = {"pve": "snapshot.json", "regular": "snapshot-regular.json"}
STATUS_FILE = "status.json"
DESC_LIMIT = 4096     # 디스코드 카드 본문 최대 글자 수
LINES_PER_GROUP = 12  # 한 묶음에서 보여 줄 줄 수 (넘으면 '외 N개')
# 퀘스트·맵 수가 지난번의 이 비율 아래로 줄면 dev 쪽 고장으로 보고 요약본을 덮어쓰지 않음
MIN_KEEP_RATIO = 0.7
CORRECTIONS = Path(__file__).resolve().parents[2] / "data" / "corrections.json"
OVERLAP_TITLE = "⚠ 우리 보정과 겹치는 변경"
# 나중에 요약본에 더한 칸 (옛 요약본에는 없음 → 그 칸은 비교하지 않고, 조용히 채워 넣음)
#   맵: extract_ids·spawns·pos·raid·locks·loot·access / 퀘스트: trader·level·map·wiki·requires·trader_req·keys
#   목표: items·fir·keys·pos·ko / 맨 위: items·traders·hideout·views (비교는 _both 로 두 쪽 다 있을 때만)


# ---------- 받기 ----------

# 서버가 잠깐 느리거나 끊길 때 다시 받기 전에 쉬는 시간(초). 길이 = 다시 받는 횟수
RETRY_WAITS = (30, 90)


def _retryable(error):
    """잠깐 기다리면 나아질 수 있는 실패인지 (시간 초과·연결 끊김·서버 쪽 5xx·429)."""
    if isinstance(error, urllib.error.HTTPError):
        return error.code >= 500 or error.code == 429
    return isinstance(error, (OSError, http.client.HTTPException))


def _get_once(url):
    req = urllib.request.Request(url, headers={"User-Agent": "RaidBriefer-dev-data-watch (github actions)"})
    with urllib.request.urlopen(req, timeout=120) as res:
        return json.loads(res.read().decode("utf-8"))


def _get(url, waits=RETRY_WAITS, sleep=time.sleep):
    for attempt in range(len(waits) + 1):
        try:
            return _get_once(url)
        except Exception as error:  # 다시 받을 실패만 아래에서 고르고, 나머지는 그대로 올림
            if attempt == len(waits) or not _retryable(error):
                raise
            print(f"받기 실패 ({type(error).__name__}) → {waits[attempt]}초 뒤 다시 ({attempt + 1}/{len(waits)}): {url}")
            sleep(waits[attempt])


def fetch(name):
    return _get(f"{BASE_URL}/{name}")["data"]


def load_all(from_dir):
    """꼭 필요한 FILES 는 못 받으면 실패. 덧붙여 보는 EXTRA_FILES·지도 설정은 못 받으면 None (그날 그 칸만 비교 안 함)."""
    if from_dir:
        folder = Path(from_dir)
        data = {name: json.loads((folder / f"{MODE}_{name}.json").read_text(encoding="utf-8")) for name in FILES}
        for name in EXTRA_FILES:
            path = folder / f"{MODE}_{name}.json"
            data[name] = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
        path = folder / "map_views.json"
        data["views"] = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
        return data
    data = {name: fetch(name) for name in FILES}
    for name in EXTRA_FILES:
        try:
            data[name] = fetch(name)
        except (OSError, http.client.HTTPException, ValueError, KeyError) as error:
            print(f"{name} 를 받지 못함 → 오늘은 그 칸을 비교하지 않음 ({type(error).__name__})")
            data[name] = None
    try:
        data["views"] = _get(VIEWS_URL)
    except (OSError, http.client.HTTPException, ValueError) as error:
        print(f"지도 설정(maps.json)을 받지 못함 → 오늘은 비교하지 않음 ({type(error).__name__})")
        data["views"] = None
    return data


# ---------- 요약본 만들기 ----------

def _list(value):
    return value if isinstance(value, list) else []


def _text(table, key):
    """번역 표에서 영어 글을 찾음. 없으면 열쇠 그대로."""
    value = table.get(key) if isinstance(table, dict) else None
    return value if isinstance(value, str) and value else str(key or "")


def _ids(value):
    """아이템·열쇠·퀘스트 id 모음 (문자열, {id}, 목록 안의 목록 모두). 정렬·중복 없음."""
    found = set()
    def walk(v):
        if isinstance(v, str) and v:
            found.add(v)
        elif isinstance(v, dict):
            walk(v.get("id") if "id" in v else v.get("task"))
        elif isinstance(v, list):
            for x in v:
                walk(x)
    walk(value)
    return sorted(found)


def _hash(value):
    """긴 값(좌표 묶음 등)을 짧은 지문으로 (요약본을 작게: 바뀌었는지만 알면 됨)."""
    return hashlib.sha1(json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:10]


def _points(value):
    """값 안의 모든 좌표(x·y·z)를 0.1m 로 반올림해 모음 (위치 지문용)."""
    found = []
    def walk(v):
        if isinstance(v, dict):
            if all(type(v.get(k)) in (int, float) and math.isfinite(v[k]) for k in ("x", "y", "z")):
                found.append([round(v["x"], 1), round(v["y"], 1), round(v["z"], 1)])
            for x in v.values():
                if isinstance(x, (dict, list)):
                    walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
    walk(value)
    return sorted(found)


def _names(table, suffix):
    """번역 표에서 '<id> <suffix>' 줄만 골라 id → 이름."""
    if not isinstance(table, dict):
        return None
    tail = f" {suffix}"
    return {key[: -len(tail)]: value for key, value in table.items()
            if isinstance(key, str) and key.endswith(tail) and isinstance(value, str)} or None


def _hideout(stations, names):
    """시설 → {name, levels: {레벨: [필요한 것 문자열]}}. 필요한 것: 아이템·개수·FIR, 다른 시설 레벨, 상인, 스킬, 짓는 시간."""
    rows = stations.values() if isinstance(stations, dict) else stations if isinstance(stations, list) else []
    result = {}
    for station in rows:
        if not isinstance(station, dict) or not station.get("id"):
            continue
        levels = {}
        for level in _list(station.get("levels")):
            if not isinstance(level, dict) or not isinstance(level.get("level"), int):
                continue
            needs = []
            for r in _list(level.get("itemRequirements")):
                if isinstance(r, dict):
                    fir = bool((r.get("attributes") or {}).get("foundInRaid")) if isinstance(r.get("attributes"), dict) else False
                    needs.append(f"item:{r.get('item')}:{r.get('count')}{':fir' if fir else ''}")
            for r in _list(level.get("stationLevelRequirements")):
                if isinstance(r, dict):
                    needs.append(f"station:{r.get('station')}:{r.get('level')}")
            for r in _list(level.get("traderRequirements")):
                if isinstance(r, dict):
                    needs.append(f"trader:{r.get('trader')}:{r.get('requirementType') or ''}{r.get('compareMethod') or ''}{r.get('value')}")
            for r in _list(level.get("skillRequirements")):
                if isinstance(r, dict):
                    needs.append(f"skill:{r.get('name') or r.get('skill')}:{r.get('level')}")
            needs.append(f"time:{level.get('constructionTime')}")
            levels[str(level["level"])] = sorted(needs)
        result[station["id"]] = {"name": _text(names, station.get("name")), "levels": levels}
    return result or None


def _views(views):
    """지도 설정(maps.json): 맵 이름 → 지문 (그림 주소·좌표 변환·범위·층 높이 등 통째로)."""
    rows = views if isinstance(views, list) else []
    result = {}
    for group in rows:
        if isinstance(group, dict) and group.get("normalizedName"):
            result[group["normalizedName"]] = _hash(group)
    return result or None


def build_snapshot(data):
    tasks = data["tasks"].get("tasks") if isinstance(data["tasks"], dict) else None
    maps = data["maps"].get("maps") if isinstance(data["maps"], dict) else None
    if not isinstance(tasks, dict) or not isinstance(maps, dict) or not tasks or not maps:
        raise SystemExit("dev 데이터 모양이 예상과 다름 (tasks·maps 가 비었거나 없음) → 요약본을 덮어쓰지 않음")
    task_en, map_en = data["tasks_en"], data["maps_en"]
    task_ko = data.get("tasks_ko") if isinstance(data.get("tasks_ko"), dict) else None
    map_key = {m.get("id"): m.get("normalizedName") or m.get("id") for m in maps.values() if isinstance(m, dict)}

    def map_of(value):
        value = value.get("id") if isinstance(value, dict) else value
        return str(map_key.get(value, value)) if value else ""

    quests = {}
    for task in tasks.values():
        if not isinstance(task, dict) or not task.get("id"):
            continue
        objectives = []
        for o in _list(task.get("objectives")):
            if not isinstance(o, dict):
                continue
            goal = {
                "id": str(o.get("id") or ""),
                "text": _text(task_en, o.get("description")),
                "type": o.get("type") or "",
                "optional": bool(o.get("optional")),
                "count": o.get("count") if isinstance(o.get("count"), (int, float)) else None,
                "maps": sorted(str(map_key.get(m, m)) for m in _list(o.get("maps"))),
                "spots": len(_list(o.get("zones"))) + len(_list(o.get("possibleLocations"))),
                "exit": o.get("exitName") or "",
                # 준비물로 쓰는 아이템 (제출·설치·마커·사용·무기·부품·착용·조립·퀘스트 아이템)
                "items": _ids([o.get(k) for k in ("items", "markerItem", "useAny", "usingWeapon", "usingWeaponMods",
                                                  "wearing", "item", "questItem")]),
                "fir": bool(o.get("foundInRaid")),
                "keys": _ids(o.get("requiredKeys")),
                "pos": _hash(_points([o.get("zones"), o.get("possibleLocations")])),
            }
            if task_ko is not None:
                # 게임 공식 한국어 문장이 있나 (생기면 우리 번역 ko_overrides 를 빼도 됨)
                goal["ko"] = bool(HANGUL.search(task_ko.get(o.get("description")) or ""))
            objectives.append(goal)
        quests[task["id"]] = {
            "name": _text(task_en, task.get("name")),
            "objectives": objectives,
            "trader": str(task.get("trader") or ""),  # id 로 둠 (이름 표를 못 받은 날에도 바뀐 걸로 안 보이게). 카드에서 이름으로
            "level": task.get("minPlayerLevel") if isinstance(task.get("minPlayerLevel"), int) else None,
            "map": map_of(task.get("map")),
            "wiki": task.get("wikiLink") or "",
            # 선행 퀘스트 (완료·실패 등 조건까지), 상인 조건
            "requires": sorted(f"{(_ids(r.get('task')) or [''])[0]}:{','.join(sorted(map(str, _list(r.get('status')))))}"
                               for r in _list(task.get("taskRequirements")) if isinstance(r, dict)),
            "trader_req": sorted(f"{r.get('trader')}:{r.get('requirementType') or ''}{r.get('compareMethod') or ''}{r.get('value')}"
                                 for r in _list(task.get("traderRequirements")) if isinstance(r, dict)),
            "keys": _ids([n.get("keys") for n in _list(task.get("neededKeys")) if isinstance(n, dict)]),
        }

    # 아이템 이름표를 못 받은 날은 None (피규어 자리 수를 모름 → 지난 값을 이어 씀)
    item_en = data.get("items_en") if isinstance(data.get("items_en"), dict) and data.get("items_en") else None
    figurine_ids = None if item_en is None else {
        k[:-5] for k, v in item_en.items()
        if k.endswith(" Name") and isinstance(v, str) and FIGURINE_NAME.search(v) and k[:-5] not in OLD_FIGURINES}

    map_rows = {}
    for m in maps.values():
        if not isinstance(m, dict):
            continue
        key = m.get("normalizedName") or m.get("id")
        if not key:
            continue
        spawns = {}
        for boss in _list(m.get("bosses")):
            if not isinstance(boss, dict):
                continue
            for location in _list(boss.get("spawnLocations")):
                if not isinstance(location, dict) or not isinstance(location.get("name"), str) or not location["name"]:
                    continue
                if not isinstance(boss.get("mob"), str) or not boss["mob"]:
                    continue
                # mob 종류마다 따로 셈 (프로그램도 보스·Black Division 자리를 따로 모으고 vsRF 등은 안 씀)
                spots = spawns.setdefault(location["name"], {}).setdefault(boss["mob"], set())
                for pos in _list(location.get("positions")):
                    if isinstance(pos, dict) and all(type(pos.get(k)) in (int, float) and math.isfinite(pos[k]) for k in ("x", "y", "z")):
                        spots.add((pos["x"], pos["y"], pos["z"]))
        map_rows[key] = {
            "name": _text(map_en, m.get("name")),
            # 아래 두 칸은 보정과 겹치는지 볼 때만 씀 (일반 묶음에는 나오지 않음)
            "extract_ids": sorted({e["name"].strip() for e in _list(m.get("extracts"))
                                   if isinstance(e, dict) and isinstance(e.get("name"), str) and e["name"].strip()}),
            "spawns": {name: {mob: len(spots) for mob, spots in mobs.items()} for name, mobs in spawns.items()},
            "extracts": sorted(f"{_text(map_en, e.get('name')) or '?'} ({e.get('faction') or '?'})" for e in _list(m.get("extracts")) if isinstance(e, dict)),
            "transits": sorted(_text(map_en, t.get("description")) for t in _list(m.get("transits")) if isinstance(t, dict)),
            "btr": sorted(_text(map_en, s.get("name")) for s in _list(m.get("btrStops")) if isinstance(s, dict)),
            # 좌표 지문: 이름표 → 지문 (이름이 같은 것이 여러 개면 #2, #3)
            "pos": _pos_table([(f"{_text(map_en, e.get('name')) or '?'} ({e.get('faction') or '?'})", e) for e in _list(m.get("extracts")) if isinstance(e, dict)]
                              + [(f"transit: {_text(map_en, t.get('description'))}", t) for t in _list(m.get("transits")) if isinstance(t, dict)]
                              + [(f"BTR: {_text(map_en, s.get('name'))}", s) for s in _list(m.get("btrStops")) if isinstance(s, dict)]),
            "raid": m.get("raidDuration") if isinstance(m.get("raidDuration"), (int, float)) else None,
            # 지문은 항목 순서와 상관없게 (dev 가 같은 내용을 다른 순서로 내보내도 바뀐 걸로 안 보이게)
            "locks": [len(_list(m.get("locks"))), _hash(_sorted_rows([l.get("lockType"), _ids(l.get("key")), _points(l)]
                                                                     for l in _list(m.get("locks")) if isinstance(l, dict)))],
            "loot": [len(_list(m.get("lootLoose"))), _hash(_sorted_rows([_ids(l.get("items")), _points(l)]
                                                                       for l in _list(m.get("lootLoose")) if isinstance(l, dict)))],
            "access": _ids(m.get("accessKeys")),
            # 캐릭터 피규어가 나오는 바닥 자리 수 (이름표를 못 받은 날은 None). 앱처럼 좌표가 있는 자리만 (지도에 찍을 수 있는 곳)
            "figurines": None if figurine_ids is None else sum(
                1 for l in _list(m.get("lootLoose"))
                if isinstance(l, dict) and l.get("position") and figurine_ids & set(_ids(l.get("items")))),
            # 그 맵 보스 목록 (등장 구역이 비었어도 포함: 프로그램 valid_bosses 와 같음)
            "bosses": sorted({b["mob"] for b in _list(m.get("bosses")) if isinstance(b, dict) and _is_zone_boss(b.get("mob"))}),
            # 그 맵의 모든 적 이름 (보스 규칙과 상관없이: 새 이름 규칙의 보스를 놓치지 않게 '처음 보는 적'으로 알림)
            "mobs": sorted({b["mob"] for b in _list(m.get("bosses")) if isinstance(b, dict) and isinstance(b.get("mob"), str) and b["mob"]}),
        }
    snapshot = {"version": SNAPSHOT_VERSION, "quests": quests, "maps": map_rows}
    # 덧붙여 보는 칸: 못 받은 날은 None → main 이 지난 값을 이어 씀
    snapshot["items"] = _names(data.get("items_en"), "Name")
    snapshot["traders"] = _names(data.get("traders_en"), "Nickname")
    snapshot["hideout"] = _hideout(data.get("hideout"), data.get("hideout_en")) if data.get("hideout") else None
    snapshot["views"] = _views(data.get("views"))
    # 그날 못 받은 덧붙인 데이터 (main 이 꺼내서 지난 값을 이어 쓰고 카드에 알림. 요약본에는 저장 안 함)
    # 받긴 했어도 쓸 수 없는 모양(빈 표·목록 대신 다른 것)도 못 받은 것으로 → 지난 값을 이어 씀
    snapshot["_missing"] = [label for name, label in MISSING_LABELS.items()
                            if not (isinstance(data.get(name), list if name == "views" else dict) and data.get(name))]
    return snapshot


def _sorted_rows(rows):
    return sorted(rows, key=lambda row: json.dumps(row, sort_keys=True))


def _pos_table(rows):
    """이름표 → 좌표 지문. 이름이 같은 것이 여러 개면 지문을 정렬해 #2, #3 을 붙임 (입력 순서와 상관없게)."""
    hashes = {}
    for label, value in rows:
        if isinstance(value, dict):
            hashes.setdefault(label, []).append(_hash(_points(value)))
    table = {}
    for label, values in hashes.items():
        for index, value in enumerate(sorted(values), 1):
            table[label if index == 1 else f"{label} #{index}"] = value
    return table


# ---------- 비교 ----------

def _count_diff(old, new):
    """목록 두 개의 (사라진 것, 생긴 것). 같은 이름이 여러 번 있어도 개수로 셈."""
    left, right = list(old), list(new)
    for item in list(left):
        if item in right:
            left.remove(item)
            right.remove(item)
    return left, right


def _by_id(objectives):
    """목표 id → 목표. id 가 비었거나 겹치면 덮어쓰지 않고 몇 번째인지를 붙여 모두 남김."""
    rows, seen = {}, {}
    for goal in _list(objectives):
        key = goal.get("id") or ""
        seen[key] = seen.get(key, 0) + 1
        rows[key if key and seen[key] == 1 else f"{key}#{seen[key]}"] = goal
    return rows


def _both(old, new, field):
    """두 쪽 모두 그 칸이 있을 때만 비교 (옛 요약본에 없던 칸은 건너뜀)."""
    return field in old and field in new


def _id_changes(before, after, names, limit=3):
    """id 목록 두 개 → '+이름, -이름' (이름 표가 없으면 id)."""
    came = [names.get(i, i) for i in after if i not in before]
    gone = [names.get(i, i) for i in before if i not in after]
    parts = [f"+{n}" for n in came[:limit]] + [f"-{n}" for n in gone[:limit]]
    more = len(came) + len(gone) - len(parts)
    return ", ".join(parts) + (f" 외 {more}" if more > 0 else "")


def diff_quest(old, new, items=None, traders=None):
    """한 퀘스트에서 달라진 점을 짧은 말로. 없으면 빈 목록. items·traders = id → 이름 (카드에 이름으로 보이게)."""
    items, traders = items or {}, traders or {}
    notes = []
    if old.get("name") != new.get("name"):
        notes.append(f"이름 「{old.get('name')}」 → 「{new.get('name')}」")
    if _both(old, new, "trader") and old["trader"] != new["trader"]:
        notes.append(f"상인 {traders.get(old['trader'], old['trader'])} → {traders.get(new['trader'], new['trader'])}")
    if _both(old, new, "level") and old["level"] != new["level"]:
        notes.append(f"레벨 {old['level']}→{new['level']}")
    if _both(old, new, "map") and old["map"] != new["map"]:
        notes.append(f"퀘스트 맵 {old['map'] or '없음'}→{new['map'] or '없음'}")
    if _both(old, new, "wiki") and old["wiki"] != new["wiki"]:
        notes.append("위키 링크 바뀜")
    if _both(old, new, "requires") and old["requires"] != new["requires"]:
        notes.append("선행 퀘스트 바뀜")
    if _both(old, new, "trader_req") and old["trader_req"] != new["trader_req"]:
        notes.append("상인 조건 바뀜")
    if _both(old, new, "keys") and old["keys"] != new["keys"]:
        notes.append(f"맵 열쇠 {_id_changes(old['keys'], new['keys'], items)}")
    old_goals, new_goals = _by_id(old.get("objectives")), _by_id(new.get("objectives"))
    added = [g for key, g in new_goals.items() if key not in old_goals]
    removed = [g for key, g in old_goals.items() if key not in new_goals]
    if added:
        notes.append(f"목표 추가 {len(added)} ({added[0]['text'][:60]})")
    if removed:
        notes.append(f"목표 삭제 {len(removed)} ({removed[0]['text'][:60]})")
    changed = {"text": 0, "maps": 0, "count": 0, "spots": [], "other": 0, "items": [], "fir": 0, "keys": 0, "pos": 0}
    for key, new_goal in new_goals.items():
        old_goal = old_goals.get(key)
        if not old_goal:
            continue
        if old_goal.get("text") != new_goal.get("text"):
            changed["text"] += 1
        if old_goal.get("maps") != new_goal.get("maps"):
            changed["maps"] += 1
        if old_goal.get("count") != new_goal.get("count"):
            changed["count"] += 1
        if old_goal.get("spots") != new_goal.get("spots"):
            changed["spots"].append(f"{old_goal.get('spots')}→{new_goal.get('spots')}")
        if any(old_goal.get(k) != new_goal.get(k) for k in ("type", "optional", "exit")):
            changed["other"] += 1
        if _both(old_goal, new_goal, "items") and old_goal["items"] != new_goal["items"]:
            changed["items"].append(_id_changes(old_goal["items"], new_goal["items"], items, 2))
        if _both(old_goal, new_goal, "fir") and old_goal["fir"] != new_goal["fir"]:
            changed["fir"] += 1
        if _both(old_goal, new_goal, "keys") and old_goal["keys"] != new_goal["keys"]:
            changed["keys"] += 1
        # 자리 수가 바뀌면 좌표도 당연히 바뀌므로, 수가 같은데 자리만 움직인 것만 셈
        if (_both(old_goal, new_goal, "pos") and old_goal["pos"] != new_goal["pos"]
                and old_goal.get("spots") == new_goal.get("spots")):
            changed["pos"] += 1
    if changed["text"]:
        notes.append(f"목표 글 바뀜 {changed['text']}")
    if changed["maps"]:
        notes.append(f"목표 맵 바뀜 {changed['maps']}")
    if changed["count"]:
        notes.append(f"개수 바뀜 {changed['count']}")
    if changed["spots"]:
        notes.append("자리 수 " + ", ".join(changed["spots"][:4]))
    if changed["other"]:
        notes.append(f"종류·선택·탈출구 바뀜 {changed['other']}")
    if changed["items"]:
        notes.append(f"준비물 아이템 바뀜 {len(changed['items'])} ({changed['items'][0]})")
    if changed["fir"]:
        notes.append(f"FIR 조건 바뀜 {changed['fir']}")
    if changed["keys"]:
        notes.append(f"목표 열쇠 바뀜 {changed['keys']}")
    if changed["pos"]:
        notes.append(f"목표 자리 좌표 움직임 {changed['pos']}")
    return notes


def _zone_kind(mob):
    """지도 보스 구역 묶음 (app/map_views.py 와 같은 규칙): 군즈 / 컬티스트 / 그 밖의 보스."""
    return {"bossKnight": "goons", "sectantPriest": "cultist"}.get(mob, "boss")


def _is_zone_boss(mob):
    """지도에 구역을 그리는 보스인가 (app/map_views.py 와 같은 규칙. 경호원·PMC·Black Division·감염자 제외)."""
    return isinstance(mob, str) and (mob.startswith("boss") or mob == "sectantPriest") and "infected" not in mob.lower()


def _boss_zones(row):
    """요약본 맵 한 줄에서 보스 → 등장 구역 이름들. spawns 칸이 없는 옛 요약본이면 None."""
    spawns = row.get("spawns")
    if not isinstance(spawns, dict):
        return None
    result = {}
    for zone, mobs in spawns.items():
        for mob in mobs if isinstance(mobs, dict) else {}:
            if _is_zone_boss(mob):
                result.setdefault(mob, set()).add(zone)
    return result


def _boss_presence(old_row, new_row):
    """그 맵에서 보스가 생기거나 빠졌는지: {보스: "added" | "removed"}, 그리고 두 쪽 등장 구역 표. 못 보면 None.
    'bosses' 칸(맵 보스 목록, 등장 구역이 비어도 포함 = 프로그램 valid_bosses)이 있는 쪽은 그것으로,
    옛 요약본 쪽은 '등장 구역이 있는 보스'로 봄. 옛 쪽에서 구역이 없던 보스는 몰랐던 것이라 '생김'으로 치지 않음
    (새 쪽에 구역까지 생겼을 때만). 보스가 목록에 남고 구역만 비면 '빠짐'이 아니라 등장 구역 변화."""
    before, after = _boss_zones(old_row), _boss_zones(new_row)
    if before is None or after is None:
        return None
    old_has, new_has = isinstance(old_row.get("bosses"), list), isinstance(new_row.get("bosses"), list)
    old_list = set(old_row["bosses"]) if old_has else set(before)
    new_list = set(new_row["bosses"]) if new_has else set(after)
    changes = {}
    for mob in old_list | new_list:
        if mob in old_list and mob not in new_list:
            changes[mob] = "removed"
        elif mob not in old_list and mob in new_list and (old_has or mob in after):
            changes[mob] = "added"
    return changes, before, after


def mob_name(mob):
    """적 이름을 사람이 읽는 이름으로: Kollontay(bossKolontay). 표에 없으면 원래 이름 그대로."""
    return f"{MOB_NAMES[mob]}({mob})" if mob in MOB_NAMES else str(mob)


def line(sev, text, map_name=None, detail="", key=""):
    """카드 한 줄: (중요도, 맵 이름 또는 None, 글, 덧붙임, 합치기 열쇠). 맵만 다른 같은 글은 한 줄로 묶고,
    덧붙임(등장 구역 등)은 묶인 맵이 하나일 때만 보여 줌. 열쇠가 다르면 글이 같아도 다른 변화
    (예: '개수 바뀜 1' 이 모드마다 다른 목표일 때)라 [전체] 로 합치지 않음."""
    return (sev, map_name, text, detail, key)


def diff_bosses(old_m, new_m):
    """맵마다 보스가 생기거나 빠졌는지(🔴), 등장 구역 이름이 바뀌었는지(🟡). 자리 수 변화는 시끄러워서 안 봄."""
    lines = []
    for key in sorted(set(old_m) & set(new_m)):
        presence = _boss_presence(old_m[key], new_m[key])
        if presence is None:
            continue
        changes, before, after = presence
        name = new_m[key]["name"]
        def zones(table, mob):
            return ", ".join(sorted(table.get(mob, ()))[:3]) or "없음"
        for mob in sorted(set(changes) | set(before) | set(after)):
            if changes.get(mob) == "added":
                lines.append(line(RED, f"보스 생김 {mob_name(mob)}", name, f"구역 {zones(after, mob)}"))
            elif changes.get(mob) == "removed":
                lines.append(line(RED, f"보스 빠짐 {mob_name(mob)}", name, f"구역 {zones(before, mob)}"))
            elif before.get(mob, set()) != after.get(mob, set()):
                before.setdefault(mob, set())
                after.setdefault(mob, set())
                came, gone = sorted(after[mob] - before[mob]), sorted(before[mob] - after[mob])
                parts = ([f"+{', '.join(came[:3])}"] if came else []) + ([f"-{', '.join(gone[:3])}"] if gone else [])
                lines.append(line(YELLOW, f"{mob_name(mob)} 등장 구역 " + " ".join(parts), name))
    return lines


def diff_figurines(old_m, new_m):
    """캐릭터 피규어 바닥 자리가 처음 생기면 🔴 (프로그램 지도에 저절로 보임 → 맞게 보이는지 확인), 다 없어지면 🟡.
    두 날 다 수를 알 때만 (지난 요약본에 칸이 없던 첫날은 조용히 채움)."""
    lines = []
    for key in sorted(set(old_m) & set(new_m)):
        before, after = old_m[key].get("figurines"), new_m[key].get("figurines")
        if not isinstance(before, int) or not isinstance(after, int):
            continue
        if before == 0 and after > 0:
            lines.append(line(RED, f"캐릭터 피규어 바닥 자리 생김 {after}곳 → 지도 '캐릭터 피규어' 표시 확인", new_m[key]["name"]))
        elif before > 0 and after == 0:
            lines.append(line(YELLOW, f"캐릭터 피규어 바닥 자리 모두 없어짐 ({before}곳)", new_m[key]["name"]))
    return lines


def _known_mob(mob):
    return mob in KNOWN_MOBS or mob.startswith(KNOWN_MOB_PREFIXES)


def diff_new_mobs(old_m, new_m):
    """어느 맵에서도 본 적 없는 적 이름이 생겼는지 (🔴). 보스 규칙(boss…·sectantPriest)에 안 맞아도 알림.
    지난 요약본에 적 이름 목록(mobs)이 하나도 없으면 첫 실행이라 알리지 않음 (조용히 채움)."""
    if not any(isinstance(row.get("mobs"), list) for row in old_m.values()):
        return []
    seen = {mob for row in old_m.values() for mob in _list(row.get("mobs"))}
    lines = []
    for key in sorted(new_m):
        for mob in _list(new_m[key].get("mobs")):
            if mob not in seen and not _known_mob(mob):
                lines.append(line(RED, f"처음 보는 적 {mob_name(mob)} → 이름표·보스 규칙 확인", new_m[key]["name"]))
    return lines


def _table(snapshot, field):
    value = snapshot.get(field)
    return value if isinstance(value, dict) else {}


def diff(old, new):
    """달라진 점을 묶음별 줄 목록으로: [(제목, [줄, ...]), ...]. 없으면 빈 목록.
    앞쪽은 우리 할 일이 생길 수 있는 것, REFERENCE 로 시작하는 묶음은 프로그램이 저절로 따라가는 것 (참고)."""
    groups = []
    items = {**_table(old, "items"), **_table(new, "items")}
    traders = {**_table(old, "traders"), **_table(new, "traders")}
    old_q, new_q = old.get("quests") or {}, new.get("quests") or {}
    added = [new_q[k]["name"] for k in new_q if k not in old_q]
    removed = [old_q[k]["name"] for k in old_q if k not in new_q]
    edited, korean = [], []
    for key, quest in new_q.items():
        if key in old_q:
            notes = diff_quest(old_q[key], quest, items, traders)
            # 변화마다 한 줄 (두 모드에서 같은 변화는 [전체] 로 합치고, 한쪽만 바뀐 변화만 '(PvP 는 그대로)').
            # '개수 바뀜 1' 처럼 값이 안 보이는 글은 퀘스트 전후 지문이 같을 때만 같은 변화로 봄
            fingerprint = _hash([old_q[key], quest])
            for note in notes:
                edited.append((RED if note.startswith(RED_QUEST_NOTES) else YELLOW, f"{quest['name']}: {note}",
                               "" if note.startswith(SELF_DESCRIBING_NOTES) else fingerprint))
            # 게임 공식 한국어 목표 문장이 생기거나 없어짐 (우리 번역 ko_overrides 를 빼거나 다시 넣을 신호)
            before = {g.get("id"): g.get("ko") for g in _list(old_q[key].get("objectives")) if "ko" in g}
            after = {g.get("id"): g.get("ko") for g in _list(quest.get("objectives")) if "ko" in g}
            came = sum(1 for i, ko in after.items() if ko and before.get(i) is False)
            gone = sum(1 for i, ko in after.items() if ko is False and before.get(i))
            if came:
                korean.append(f"{quest['name']}: 공식 한국어 목표 {came}개 생김 → 우리 번역을 빼도 되는지 확인")
            if gone:
                korean.append(f"{quest['name']}: 공식 한국어 목표 {gone}개 없어짐 → 우리 번역이 필요한지 확인")
    if added:
        groups.append(("새 퀘스트", [line(RED, text) for text in sorted(added)]))
    if removed:
        groups.append(("사라진 퀘스트", [line(RED, text) for text in sorted(removed)]))
    if edited:
        groups.append(("바뀐 퀘스트", [line(sev, text, key=k) for sev, text, k in sorted(edited, key=lambda row: row[1])]))
    if korean:
        groups.append(("공식 한국어", [line(YELLOW, text) for text in sorted(korean)]))

    old_m, new_m = old.get("maps") or {}, new.get("maps") or {}
    map_lines = []
    for key in sorted(set(old_m) | set(new_m)):
        if key not in old_m:
            map_lines.append(line(RED, "새 맵", new_m[key]["name"]))
            continue
        if key not in new_m:
            map_lines.append(line(RED, "맵이 사라짐", old_m[key]["name"]))
            continue
        for field, label in (("extracts", "탈출구"), ("transits", "트랜짓"), ("btr", "BTR 정류장")):
            gone, came = _count_diff(_list(old_m[key].get(field)), _list(new_m[key].get(field)))
            if came:
                map_lines.append(line(YELLOW, f"{label} 추가 {len(came)} ({', '.join(came[:3])})", new_m[key]["name"]))
            if gone:
                map_lines.append(line(YELLOW, f"{label} 삭제 {len(gone)} ({', '.join(gone[:3])})", new_m[key]["name"]))
    if map_lines:
        groups.append(("지도 표시", map_lines))
    boss_lines = diff_bosses(old_m, new_m)
    if boss_lines:
        groups.append(("보스 등장", boss_lines))
    figurine_lines = diff_figurines(old_m, new_m)
    if figurine_lines:
        groups.append(("캐릭터 피규어", figurine_lines))
    mob_lines = diff_new_mobs(old_m, new_m)
    if mob_lines:
        groups.append(("처음 보는 적", mob_lines))
    view_lines = diff_views(old.get("views"), new.get("views"), new_m)
    if view_lines:
        groups.append(("지도 그림·층 설정", [line(YELLOW, text, name) for name, text in view_lines]))

    # ---- 참고: 프로그램이 저절로 따라가는 변화 ----
    for title, lines in (("지도 좌표", diff_positions(old_m, new_m)),
                         ("블랙 디비전 등장", diff_black_division(old_m, new_m)),
                         ("맵 기타 (잠긴 문·바닥 아이템·레이드 시간·맵 열쇠)", diff_map_misc(old_m, new_m, items))):
        if lines:
            groups.append((REFERENCE + title, [line(REF, text, name) for name, text in lines]))
    for title, lines in (("은신처", diff_hideout(old.get("hideout"), new.get("hideout"), items, traders)),
                         ("상인 이름", diff_names(old.get("traders"), new.get("traders"))),
                         ("아이템 이름", diff_names(old.get("items"), new.get("items")))):
        if lines:
            groups.append((REFERENCE + title, [line(REF, text) for text in lines]))
    return groups


def diff_views(old, new, maps):
    if not isinstance(old, dict) or not isinstance(new, dict):
        return []
    def name(key):
        return (maps.get(key) or {}).get("name") or key
    lines = [(name(k), "새 지도 설정") for k in sorted(set(new) - set(old))]
    lines += [(name(k), "지도 설정이 사라짐") for k in sorted(set(old) - set(new))]
    lines += [(name(k), "지도 그림·좌표 변환·층 설정이 바뀜 → 지도 탭·층 보정 확인") for k in sorted(set(old) & set(new)) if old[k] != new[k]]
    return lines


def diff_positions(old_m, new_m):
    """이름이 같은 탈출구·트랜짓·BTR 정류장의 좌표가 움직였는지 (이름이 생기고 없어지는 건 '지도 표시' 묶음)."""
    lines = []
    for key in sorted(set(old_m) & set(new_m)):
        if not _both(old_m[key], new_m[key], "pos"):
            continue
        before, after = old_m[key]["pos"] or {}, new_m[key]["pos"] or {}
        moved = sorted(label for label in set(before) & set(after) if before[label] != after[label])
        if moved:
            lines.append((new_m[key]["name"], f"좌표 움직임 {len(moved)} ({', '.join(moved[:3])})"))
    return lines


def diff_black_division(old_m, new_m):
    lines = []
    for key in sorted(set(old_m) & set(new_m)):
        before = {zone: mobs.get("blackDivision") for zone, mobs in (old_m[key].get("spawns") or {}).items() if "blackDivision" in mobs}
        after = {zone: mobs.get("blackDivision") for zone, mobs in (new_m[key].get("spawns") or {}).items() if "blackDivision" in mobs}
        if "spawns" not in old_m[key] or before == after:
            continue
        parts = [f"+{z}" for z in sorted(set(after) - set(before))[:3]] + [f"-{z}" for z in sorted(set(before) - set(after))[:3]]
        recount = [z for z in set(before) & set(after) if before[z] != after[z]]
        if recount:
            parts.append(f"자리 수 바뀜 {len(recount)}")
        lines.append((new_m[key]["name"], "등장 구역 " + ", ".join(parts)))
    return lines


def diff_map_misc(old_m, new_m, items):
    lines = []
    for key in sorted(set(old_m) & set(new_m)):
        before, after, notes = old_m[key], new_m[key], []
        if _both(before, after, "raid") and before["raid"] != after["raid"]:
            notes.append(f"레이드 시간 {before['raid']}→{after['raid']}분")
        for field, label in (("locks", "잠긴 문"), ("loot", "바닥 아이템 자리")):
            if _both(before, after, field) and before[field] != after[field]:
                notes.append(f"{label} {before[field][0]}→{after[field][0]}" if before[field][0] != after[field][0] else f"{label} 바뀜")
        if _both(before, after, "access") and before["access"] != after["access"]:
            notes.append(f"맵 입장 열쇠 {_id_changes(before['access'], after['access'], items)}")
        if notes:
            lines.append((after["name"], " · ".join(notes)))
    return lines


def diff_hideout(old, new, items, traders):
    if not isinstance(old, dict) or not isinstance(new, dict):
        return []
    def label(need):
        kind, _, rest = need.partition(":")
        if kind == "item":
            item, _, count = rest.partition(":")
            return f"{items.get(item, item)} ×{count}"
        if kind == "station":
            station, _, level = rest.partition(":")
            return f"{(new.get(station) or old.get(station) or {}).get('name', station)} Lv{level}"
        if kind == "trader":
            trader, _, cond = rest.partition(":")
            return f"{traders.get(trader, trader)} {cond}"
        return need
    lines = [f"{new[k]['name']}: 새 시설" for k in sorted(set(new) - set(old))]
    lines += [f"{old[k]['name']}: 시설이 사라짐" for k in sorted(set(old) - set(new))]
    for k in sorted(set(old) & set(new)):
        before, after = old[k].get("levels") or {}, new[k].get("levels") or {}
        for level in sorted(set(before) | set(after), key=lambda x: int(x) if x.isdigit() else 0):
            if level not in before:
                lines.append(f"{new[k]['name']} Lv{level}: 새 레벨")
            elif level not in after:
                lines.append(f"{new[k]['name']} Lv{level}: 레벨이 사라짐")
            elif before[level] != after[level]:
                came = [label(n) for n in after[level] if n not in before[level]]
                gone = [label(n) for n in before[level] if n not in after[level]]
                parts = [f"+{n}" for n in came[:3]] + [f"-{n}" for n in gone[:3]]
                lines.append(f"{new[k]['name']} Lv{level}: " + ", ".join(parts))
    return lines


def diff_names(old, new):
    """id → 이름 표 두 개: 새로 생김·없어짐·이름 바뀜 (개수 + 예시)."""
    if not isinstance(old, dict) or not isinstance(new, dict):
        return []
    came = sorted(new[k] for k in set(new) - set(old))
    gone = sorted(old[k] for k in set(old) - set(new))
    renamed = sorted(f"{old[k]} → {new[k]}" for k in set(old) & set(new) if old[k] != new[k])
    lines = []
    if came:
        lines.append(f"새로 생김 {len(came)} ({', '.join(came[:3])})")
    if gone:
        lines.append(f"없어짐 {len(gone)} ({', '.join(gone[:3])})")
    if renamed:
        lines.append(f"이름 바뀜 {len(renamed)} ({', '.join(renamed[:2])})")
    return lines


def read_corrections(path):
    """보정 파일. 없거나 읽을 수 없으면 None (그날은 겹침 확인만 건너뜀)."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _entries(corrections, name):
    """보정 파일의 한 묶음에서 설명 키(_로 시작)와 모양이 틀린 항목을 뺀 것."""
    section = corrections.get(name)
    if not isinstance(section, dict):
        return {}
    return {key: value for key, value in section.items() if not key.startswith("_") and isinstance(value, dict)}


def overlap(old, new, corrections):
    """오늘 바뀐 것 가운데 우리 보정(corrections.json)과 겹치는 줄. 지난번과 달라진 것만 (매일 되풀이하지 않음)."""
    lines = []
    old_q, new_q = old.get("quests") or {}, new.get("quests") or {}
    old_m, new_m = old.get("maps") or {}, new.get("maps") or {}

    # 1) 퀘스트 보정 (dev 에 없던 퀘스트를 채운 것, 번호 연결 same_as, 준비물 덧붙이기 prep_add)
    # 퀘스트 보정은 modes 칸에 든 모드에만 씀 (없으면 모든 모드, app/quest_log.load_manual_quests).
    # PvP 카드(regular)는 PvP·시즌 중 하나에라도 쓰는 보정을 봄
    # modes 가 이상한 값(빈 목록·모르는 이름·목록 아님)이면 앱처럼 모든 모드로 봄
    wanted = {"pve"} if MODE == "pve" else {"pvp", "season"}
    def used_here(entry):
        modes = entry.get("modes")
        if not (isinstance(modes, list) and modes and all(m in ("pve", "pvp", "season") for m in modes)):
            return True
        return bool(wanted & set(modes))
    quest_entries = {quest_id: entry for quest_id, entry in _entries(corrections, "quests").items() if used_here(entry)}
    for quest_id, entry in quest_entries.items():
        targets = [quest_id]
        if isinstance(entry.get("same_as"), str) and entry["same_as"] != quest_id:
            targets.append(entry["same_as"])
        for target in targets:
            before, after = old_q.get(target), new_q.get(target)
            name = entry.get("name_en") or (after or before or {}).get("name") or entry.get("name") or target
            if after and not before:
                lines.append(f"{name}: dev 에 생김 → 보정을 빼도 되는지 확인")
            elif before and not after:
                what = "번호를 이어 둔(same_as) dev 퀘스트가 사라짐" if target != quest_id else "dev 에서 사라짐"
                lines.append(f"{name}: {what} → 보정이 그대로 맞는지 확인")
            elif before and after:
                notes = diff_quest(before, after)
                if notes:
                    label = "준비물을 덧붙인 퀘스트가 바뀜 (겹치는지 확인)" if "prep_add" in entry else "보정이 있는 퀘스트가 바뀜"
                    lines.append(f"{name}: {label} · " + " · ".join(notes))

    # 2) 목표에 자리를 더한 것 (quest_spots, 열쇠 = dev 목표 id)
    def goals(quests):
        return {goal["id"]: (quest["name"], goal) for quest in quests.values()
                for goal in _list(quest.get("objectives")) if goal.get("id")}
    old_goals, new_goals = goals(old_q), goals(new_q)
    for goal_id, entry in _entries(corrections, "quest_spots").items():
        if goal_id not in old_goals:
            continue
        ours = len(_list(entry.get("spots")))
        name, before = old_goals[goal_id]
        if goal_id not in new_goals:
            lines.append(f"{name}: 자리를 더한 목표가 dev 에서 사라짐 → 우리가 더한 {ours}곳을 지우거나 옮김")
            continue
        name, after = new_goals[goal_id]
        notes = []
        if before.get("spots") != after.get("spots"):
            notes.append(f"dev 자리 수 {before.get('spots')}→{after.get('spots')}")
        if before.get("text") != after.get("text"):
            notes.append("목표 글 바뀜")
        if before.get("maps") != after.get("maps"):
            notes.append("목표 맵 바뀜")
        if notes:
            lines.append(f"{name}: 자리를 더한 목표가 바뀜 ({' · '.join(notes)}) → 우리가 더한 {ours}곳과 겹치는지 확인")

    def both(map_key):
        """두 요약본에 다 있는 맵만 (새 맵·사라진 맵은 '지도 표시' 묶음이 알림)."""
        return (old_m[map_key], new_m[map_key]) if map_key in old_m and map_key in new_m else None

    # 3) BTR 정류장 (dev 에 없을 때만 쓰는 보정)
    for map_key in _entries(corrections, "btr_stops"):
        pair = both(map_key)
        if pair and not pair[0].get("btr") and pair[1].get("btr"):
            lines.append(f"{pair[1]['name']}: dev 에 BTR 정류장이 생김 ({len(pair[1]['btr'])}) → 우리 보정은 이제 안 쓰임, 빼도 됨")

    # 4) 탈출구 (dev 원본 이름이 우리 name 또는 name_en 과 같으면 dev 가 이김: app/corrections.py manual_extracts 와 같은 규칙)
    def extract_names(row):
        return set(_list(row.get("extract_ids")))
    for map_key, entry in _entries(corrections, "extracts").items():
        pair = both(map_key)
        if not pair or "extract_ids" not in pair[0]:
            continue
        before, after = extract_names(pair[0]), extract_names(pair[1])
        for ours in _list(entry.get("extracts")):
            if not isinstance(ours, dict):
                continue
            names = {n for n in (ours.get("name"), ours.get("name_en")) if isinstance(n, str) and n}
            if names & after and not names & before:
                lines.append(f"{pair[1]['name']}: dev 에 탈출구 {ours.get('name_en') or ours.get('name')} 생김 → 우리 보정은 이제 안 쓰임, 빼도 됨")
            elif names & before and not names & after:
                lines.append(f"{pair[1]['name']}: dev 에서 탈출구 {ours.get('name_en') or ours.get('name')} 사라짐 → 우리 보정이 다시 쓰임")

    # 5) 보스 구역 (그 등장 구역에 우리가 적은 보스의 dev 자리가 없을 때만 쓰는 보정)
    for map_key, entry in _entries(corrections, "boss_zones").items():
        pair = both(map_key)
        if not pair or "spawns" not in pair[0]:
            continue
        ours = {}
        for zone in _list(entry.get("zones")):
            if isinstance(zone, dict) and isinstance(zone.get("spawn_location"), str):
                ours.setdefault(zone["spawn_location"], set()).update(b for b in _list(zone.get("bosses")) if isinstance(b, str))
        # 직접 찍은 자리(manual_N)는 dev 구역 이름과 상관없음. 대신 프로그램은 dev 가 그 맵 보스 목록에서 뺀 보스의
        # 자리를 그리지 않으므로(map_views valid_bosses), 보스가 맵에서 빠지거나 다시 생기는 것만 봄
        manual = {mob for name, bosses in ours.items() if name.startswith("manual_") for mob in bosses}
        changes = (_boss_presence(pair[0], pair[1]) or ({},))[0]
        for mob in sorted(manual):
            if changes.get(mob) == "removed":
                lines.append(f"{pair[1]['name']} 보스 {mob_name(mob)}: dev 맵 보스 목록에서 빠짐 → 우리가 찍은 자리도 안 보임, 보정을 지울지 확인")
            elif changes.get(mob) == "added":
                lines.append(f"{pair[1]['name']} 보스 {mob_name(mob)}: dev 맵 보스 목록에 다시 생김 → 우리가 찍은 자리가 다시 보임, 겹치는지 확인")
        for name, bosses in ours.items():
            if name.startswith("manual_"):
                continue
            before = {mob: n for mob, n in (pair[0]["spawns"].get(name) or {}).items() if mob in bosses}
            after = {mob: n for mob, n in ((pair[1].get("spawns") or {}).get(name) or {}).items() if mob in bosses}
            notes = []
            if not any(before.values()) and any(after.values()):
                notes.append(f"dev 에 자리가 생김 ({max(after.values())}) → 우리 구역 대신 dev 가 쓰임")
            elif any(before.values()) and not any(after.values()):
                notes.append("dev 자리가 없어짐 → 우리 구역이 다시 쓰임")
            if sorted(before) != sorted(after):
                notes.append(f"dev 보스 목록 {', '.join(sorted(before)) or '없음'} → {', '.join(sorted(after)) or '없음'}")
            if notes:
                lines.append(f"{pair[1]['name']} 보스 구역 {name}: " + " · ".join(notes))

    # 6) 적 등장 보정 (dev 의 Black Division 등장 구역 이름에 기댐. 자리 수는 Black Division 것만)
    def bd_spots(row, name):
        """그 이름에 Black Division 이 없으면 None, 있으면 자리 수."""
        return ((row.get("spawns") or {}).get(name) or {}).get("blackDivision")
    for map_key, groups in _entries(corrections, "enemy_spawns").items():
        pair = both(map_key)
        if not pair or "spawns" not in pair[0]:
            continue
        for name, entry in groups.items():
            if not isinstance(entry, dict) or entry.get("manual") is True:
                continue
            if "zone" in entry:
                # 편집 도구로 dev 보스 구역을 옮기거나 숨긴 보정 (이름 = <구역>_<종류>). 그 구역의 그 종류 보스가 dev 에 있어야 쓰임
                zone, kind = entry.get("zone"), entry.get("kind")
                def has_kind(row):
                    mobs = ((row.get("spawns") or {}).get(zone) or {})
                    return any(_is_zone_boss(mob) and _zone_kind(mob) == kind for mob in mobs)
                was, now = has_kind(pair[0]), has_kind(pair[1])
                if was and not now:
                    lines.append(f"{pair[1]['name']} 보스 구역 {zone}({kind}): dev 에서 사라짐 → 옮긴 자리가 안 보임, 보정을 지우거나 확인")
                elif now and not was:
                    lines.append(f"{pair[1]['name']} 보스 구역 {zone}({kind}): dev 에 다시 생김 → 옮긴 자리가 다시 쓰임, 맞는지 확인")
                continue
            before, after = bd_spots(pair[0], name), bd_spots(pair[1], name)
            if before is None:
                continue
            if after is None:
                lines.append(f"{pair[1]['name']} 적 등장 {name}: dev 에서 사라짐 → 보정을 지우거나 옮김")
            elif before != after:
                kept = "우리 값이 계속 쓰임" if entry.get("from") == "game" else "dev 자리가 있으면 dev 가 쓰임"
                lines.append(f"{pair[1]['name']} 적 등장 {name}: dev 자리 수 {before}→{after} ({kept})")
    return lines


def carry_over(old, new, fetch_missing=()):
    """덧붙여 보는 칸을 그날 못 받았거나(None) 크게 줄었으면 지난 값을 이어 씀 (기준이 비어 버리지 않게).
    못 받았거나 줄어든 데이터 이름 목록을 돌려줌 → 카드 '참고'에 매일 나옴 (영영 줄어든 것도 알 수 있게)."""
    missing = list(fetch_missing)
    for field, label in EXTRA_FIELDS.items():
        before, after = old.get(field), new.get(field)
        if isinstance(before, dict) and before and (not isinstance(after, dict) or len(after) < len(before) * MIN_KEEP_RATIO):
            new[field] = before
            if label not in missing:
                missing.append(label + (" (크게 줄어듦)" if isinstance(after, dict) and after else ""))
    # 캐릭터 피규어 자리 수를 모르는 날(None)이나 아이템 이름표를 못 받았거나 크게 줄어든 날은
    # 맵마다 지난 값을 이어 씀 (불완전한 이름표로 센 수로 '없어짐'·'생김'을 잘못 알리지 않게)
    items_bad = any(label.startswith(EXTRA_FIELDS["items"]) for label in missing)
    for key, row in (new.get("maps") or {}).items():
        before = ((old.get("maps") or {}).get(key) or {}).get("figurines")
        if isinstance(row, dict) and (row.get("figurines") is None or items_bad) and isinstance(before, int):
            row["figurines"] = before
    if "공식 한국어" in missing:
        # 공식 한국어 표를 못 받은 날: 목표마다 지난 값(ko)을 이어 씀 → 다음 날 비교가 끊기지 않게
        old_ko = {(qid, g.get("id")): g["ko"] for qid, q in (old.get("quests") or {}).items()
                  for g in _list(q.get("objectives")) if isinstance(g, dict) and "ko" in g}
        for qid, q in (new.get("quests") or {}).items():
            for g in _list(q.get("objectives")):
                if (qid, g.get("id")) in old_ko:
                    g["ko"] = old_ko[(qid, g.get("id"))]
    return missing


def looks_broken(old, new):
    """dev 가 잠깐 빈 데이터를 내보낸 것 같으면 이유를 돌려줌 (그날은 알리기만 하고 요약본은 그대로 둠)."""
    for field, label in (("quests", "퀘스트"), ("maps", "맵")):
        before, after = len(old.get(field) or {}), len(new.get(field) or {})
        if before and after < before * MIN_KEEP_RATIO:
            return f"{label} 수가 {before} → {after} 로 크게 줄었어요. dev 쪽 문제일 수 있어 기준은 그대로 둡니다."
    return ""


# ---------- 알림 ----------

LINE_LIMIT = 300  # 한 줄 최대 글자 (넘으면 '…')
# 카드가 길면 이 순서로 줄여 봄: (🔴·🟡 묶음 줄 수, 참고 묶음 줄 수). 참고 0 = 제목과 개수만, None = 참고 통째로 한 줄
SHRINK_STEPS = ((LINES_PER_GROUP, LINES_PER_REFERENCE), (LINES_PER_GROUP, 0), (LINES_PER_GROUP, None),
                (6, None), (3, None), (1, None), (0, None))


def _short(text):
    return text if len(text) <= LINE_LIMIT else text[: LINE_LIMIT - 1].rstrip() + "…"


def combine(per_mode):
    """모드별 묶음 {모드: [(제목, [줄])]} → 카드에 쓸 묶음 [(제목, 중요도, [글])].
    먼저 맵 하나씩 두 모드를 맞춰 보고(같은 맵의 같은 변화 = [전체]), 그다음 모드 표시가 같은 줄끼리 맵을 묶음.
    그래서 PvE 는 세관·삼림, PvP 는 세관만 바뀌면 '[전체] … — Customs' + '[PvE] … — Woods (PvP 는 그대로)'.
    '(PvP 는 그대로)'는 다른 쪽에 같은 글(같은 맵)이 아예 없는 🔴·🟡 줄에만 (다른 쪽도 비교한 날만)."""
    compared = list(per_mode)
    cells, seen = {}, {}
    for mode, groups in per_mode.items():
        for title, lines in groups:
            for sev, map_name, text, detail, key in lines:
                cell = cells.setdefault((title, sev, text, key, map_name), {"modes": [], "details": set()})
                if mode not in cell["modes"]:
                    cell["modes"].append(mode)
                cell["details"].add(detail)
                seen.setdefault((title, text, map_name), set()).add(mode)
    rows = {}
    for (title, sev, text, key, map_name), cell in cells.items():
        modes = tuple(m for m in compared if m in cell["modes"])
        unchanged = tuple(m for m in compared if m not in seen[(title, text, map_name)])
        row = rows.setdefault((title, sev, text, key, modes, unchanged), {"maps": [], "details": set()})
        if map_name is not None:
            row["maps"].append(map_name)
        row["details"] |= cell["details"]
    out = {}
    for (title, sev, text, _, modes, unchanged), row in rows.items():
        if len(compared) > 1 and len(modes) == len(compared):
            shown = "[전체] "
        else:
            shown = "".join(f"[{MODE_NAMES[m]}]" for m in modes) + " "
        shown += text
        # 덧붙임(등장 구역 등)은 맵이 하나이고 값이 하나일 때만 (여러 맵·모드마다 다르면 읽기 어려움)
        if len(row["maps"]) <= 1 and len(row["details"]) == 1 and next(iter(row["details"])):
            shown += f" ({next(iter(row['details']))})"
        if row["maps"]:
            shown += " — " + "·".join(row["maps"])
        if unchanged and sev != REF:
            shown += f" ({'·'.join(MODE_NAMES[m] for m in unchanged)} 는 그대로)"
        out.setdefault((title, sev), []).append((text, shown))
    # 같은 글([PvE]·[PvP] 로 나뉜 줄)이 붙어 보이게 글 순서로 (같은 글끼리는 원래 순서)
    return [(title, sev, [shown for _, shown in sorted(lines, key=lambda row: row[0])]) for (title, sev), lines in out.items()]


def _render(warnings, groups, limit, reference_limit):
    parts = [f"⚠ {warning}" for warning in warnings]
    for sev in (RED, YELLOW):
        section = [(title, lines) for title, s, lines in groups if s == sev]
        if not section:
            continue
        parts.append(f"__**{SECTION_NAMES[sev]}**__")
        for title, lines in section:
            shown = [f"• {_short(text)}" for text in lines[:limit]]
            if len(lines) > limit:
                shown.append(f"…외 {len(lines) - limit}개")
            parts.append(f"**{title} {len(lines)}**" + ("\n" + "\n".join(shown) if shown else ""))
    reference = [(title, lines) for title, s, lines in groups if s == REF]
    if reference:
        parts.append("── 참고: 프로그램이 저절로 따라가는 변화 ──")
        if reference_limit is None:
            parts.append(" · ".join(f"{title[len(REFERENCE):]} {len(lines)}" for title, lines in reference))
        else:
            for title, lines in reference:
                shown = [f"• {_short(text)}" for text in lines[:reference_limit]]
                if len(lines) > reference_limit and reference_limit:
                    shown.append(f"…외 {len(lines) - reference_limit}개")
                parts.append(f"**{title[len(REFERENCE):]} {len(lines)}**" + ("\n" + "\n".join(shown) if shown else ""))
    return "\n\n".join(parts)


def role_id():
    """멘션할 역할 번호 (Secrets). 숫자가 아니면 없는 것으로 (값은 출력하지 않음)."""
    value = (os.environ.get("ROLE_ID") or "").strip()
    return value if value.isdigit() else ""


def build_payload(groups, warnings=(), modes=("pve", "regular")):
    """groups = combine() 결과. 🔴 → 🟡 → 참고 순서. 글자 수(4096)가 넘치면 참고부터, 그다음 🔴·🟡 줄 수를 줄임
    → 묶음 제목과 개수는 끝까지 남음. 🔴 가 있으면 역할 하나만 멘션 (@everyone 등은 울리지 않음)."""
    warnings = list(warnings)
    for limit, reference_limit in SHRINK_STEPS:
        description = _render(warnings, groups, limit, reference_limit)
        if len(description) <= DESC_LIMIT:
            break
    if len(description) > DESC_LIMIT:
        description = description[: DESC_LIMIT - 1].rstrip() + "…"
    urgent = any(sev == RED for _, sev, _ in groups)
    only_reference = groups and all(sev == REF for _, sev, _ in groups) and not warnings
    payload = {
        "embeds": [{
            "title": ("🔴 " if urgent else "") + "tarkov.dev 데이터가 바뀌었어요" + (" (참고만)" if only_reference else ""),
            "description": description,
            "color": COLOR_URGENT if urgent else COLOR,
            "footer": {"text": "RaidBriefer · dev data watch (" + "·".join(MODE_NAMES[m] for m in modes) + ")"},
        }],
        # @everyone 같은 멘션이 울리지 않게 (dev 글에 섞여 있어도). 🔴 일 때만 정한 역할 하나를 허용
        "allowed_mentions": {"parse": []},
    }
    role = role_id()
    if urgent and role:
        payload["content"] = f"<@&{role}>"
        payload["allowed_mentions"]["roles"] = [role]
    return payload


def test_payload(mention=False):
    """웹훅 주소가 맞는지 보는 시험 카드 (손으로 실행할 때만). mention=True 면 역할 멘션도 시험 (역할이 한 번 울림)."""
    payload = {
        "embeds": [{
            "title": "연결 확인 (시험 카드)",
            "description": "tarkov.dev 데이터가 바뀌면 이 채널에 알림이 와요. 지금은 바뀐 것이 없어도 보낸 시험이에요.",
            "color": COLOR,
            "footer": {"text": "RaidBriefer · dev data watch (PvE·PvP)"},
        }],
        "allowed_mentions": {"parse": []},
    }
    role = role_id()
    if mention:
        if not role:
            print("역할 번호가 비었거나 숫자가 아님 → 멘션 없이 보냄")
        else:
            payload["content"] = f"<@&{role}> 멘션 시험이에요 (🔴 알림 때 이렇게 울려요)"
            payload["allowed_mentions"]["roles"] = [role]
    return payload


def _printable(payload):
    """미리 보기 출력용: 역할 번호는 가림 (Secrets 값이 기록에 남지 않게)."""
    shown = json.loads(json.dumps(payload))
    if "content" in shown:
        shown["content"] = re.sub(r"<@&\d+>", "<@&(역할)>", shown["content"])
    if "roles" in shown.get("allowed_mentions", {}):
        shown["allowed_mentions"]["roles"] = ["(역할)"]
    return shown


def _webhook():
    webhook = (os.environ.get("WEBHOOK") or "").strip()
    if not webhook:
        raise SystemExit("WEBHOOK 이 비어 있음 (깃허브 Secrets 확인)")
    return webhook


def deliver(payload, dry_run):
    if dry_run:
        print(json.dumps(_printable(payload), ensure_ascii=False, indent=2))
        return
    send(_webhook(), payload)


def _request(url, payload, method="POST"):
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        # 디스코드는 기본 파이썬 이름(User-Agent)을 막는 경우가 있음
        headers={"Content-Type": "application/json", "User-Agent": "RaidBriefer-dev-data-watch (github actions)"},
        method=method,
    )
    with urllib.request.urlopen(req, timeout=30) as res:
        body = res.read().decode("utf-8", "replace")
        return res.status, body


def send(webhook, payload):
    try:
        status, _ = _request(webhook, payload)
        print(f"보냄: HTTP {status}")
    except urllib.error.HTTPError as e:
        # 웹훅 주소는 출력하지 않음
        raise SystemExit(f"디스코드가 거절함: HTTP {e.code} {e.read().decode('utf-8', 'replace')[:500]}")


# ---------- 반영 현황 글 ----------
# 데이터 종류마다 마지막으로 바뀐 날을 한 글에 늘 고쳐 둠 (tarkov.dev 가 늦는 건지 정말 변화가 없는 건지 구분).
# 새 글을 계속 올리지 않고 같은 웹훅으로 올린 글 하나를 고침 (글 번호는 status.json). 실패해도 감시는 계속.

def read_status(path):
    try:
        status = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        status = None
    if not isinstance(status, dict) or not isinstance(status.get("last"), dict):
        status = {"since": None, "message_id": None, "last": {}}
    if not isinstance(status.get("message_id"), str) or not status["message_id"].isdigit():
        status["message_id"] = None
    status["last"] = {kind: {m: d for m, d in modes.items() if m in MODE_NAMES and isinstance(d, str)}
                      for kind, modes in status["last"].items() if kind in STATUS_KINDS and isinstance(modes, dict)}
    return status


def note_changes(status, mode, groups, today):
    """그 모드에서 바뀐 데이터 종류의 날짜를 오늘로."""
    status["since"] = status.get("since") or today
    for title, _ in groups:
        kind = STATUS_OF_GROUP.get(title[len(REFERENCE):] if title.startswith(REFERENCE) else title)
        if kind:
            status["last"].setdefault(kind, {})[mode] = today


def status_payload(status, checked, modes):
    """checked = {모드: 확인 시각 글 또는 None(받지 못함)}."""
    def day(kind, mode):
        value = status["last"].get(kind, {}).get(mode)
        return value[5:] if value else "—"
    rows = [f"• {kind}: " + " / ".join(day(kind, m) for m in modes) for kind in STATUS_KINDS]
    check = " · ".join(f"{MODE_NAMES[m]} {checked.get(m) or '받지 못함'}" for m in modes)
    description = "\n".join([
        "마지막으로 바뀐 날 (" + " / ".join(MODE_NAMES[m] for m in modes) + ")",
        *rows,
        "",
        f"마지막 확인: {check} (한국 시간)",
        f"기록 시작: {status.get('since') or '—'} ('—' = 그 뒤로 바뀐 적 없음)",
    ])
    return {
        "embeds": [{"title": "tarkov.dev 반영 현황", "description": description, "color": COLOR,
                    "footer": {"text": "RaidBriefer · dev data watch · 이 글은 3시간마다 고쳐져요"}}],
        "allowed_mentions": {"parse": []},
    }


def update_status_message(status, payload, dry_run):
    """글이 있으면 고치고, 없거나 지워졌으면 새로 올림. 글 번호가 바뀌면 True (status.json 을 저장해야 함)."""
    if dry_run:
        print("[반영 현황 글]")
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return False
    # 웹훅 주소 뒤에 ?thread_id= 등이 붙어 있어도 그대로 이어 붙임
    base, _, query = _webhook().partition("?")
    if status.get("message_id"):
        try:
            _request(f"{base}/messages/{status['message_id']}" + (f"?{query}" if query else ""), payload, "PATCH")
            print("반영 현황 글을 고침")
            return False
        except urllib.error.HTTPError as e:
            if e.code != 404:
                print(f"반영 현황 글을 고치지 못함: HTTP {e.code} (다음 실행에 다시)")
                return False
            print("반영 현황 글이 지워져 있음 → 새로 올림")
        except (OSError, http.client.HTTPException) as e:
            print(f"반영 현황 글을 고치지 못함 ({type(e).__name__}, 다음 실행에 다시)")
            return False
    try:
        _, body = _request(f"{base}?wait=true" + (f"&{query}" if query else ""), payload)
        message_id = str(json.loads(body).get("id") or "")
    except (OSError, http.client.HTTPException, ValueError) as e:
        print(f"반영 현황 글을 올리지 못함 ({type(e).__name__}, 다음 실행에 다시)")
        return False
    if not message_id.isdigit():
        return False
    status["message_id"] = message_id
    print("반영 현황 글을 새로 올림")
    return True


def read_snapshot(path):
    """지난 요약본. 없거나 읽을 수 없거나 모양이 다르면 None (그날은 기준만 새로 만듦)."""
    try:
        old = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(old, dict) or old.get("version") != SNAPSHOT_VERSION or not _valid(old):
        return None
    return old


def _valid(snapshot):
    """요약본이 build_snapshot 이 만든 모양인지 (손으로 고쳤거나 깨진 파일이면 비교하다 죽지 않게)."""
    quests, maps = snapshot.get("quests"), snapshot.get("maps")
    if not isinstance(quests, dict) or not isinstance(maps, dict):
        return False
    for quest in quests.values():
        if not isinstance(quest, dict) or not isinstance(quest.get("name"), str) or not isinstance(quest.get("objectives"), list):
            return False
        if not _fields_ok(quest, QUEST_FIELD_TYPES):
            return False
        for goal in quest["objectives"]:
            if not isinstance(goal, dict) or not isinstance(goal.get("id"), str) or not isinstance(goal.get("text"), str):
                return False
            if not _fields_ok(goal, GOAL_FIELD_TYPES):
                return False
    for row in maps.values():
        if not isinstance(row, dict) or not isinstance(row.get("name"), str):
            return False
        if not _fields_ok(row, MAP_FIELD_TYPES):
            return False
        if any(not isinstance(row.get(field), list) or any(not isinstance(x, str) for x in row[field])
               for field in ("extracts", "transits", "btr")):
            return False
        if "extract_ids" in row and (not isinstance(row["extract_ids"], list) or any(not isinstance(x, str) for x in row["extract_ids"])):
            return False
        if "spawns" in row and (not isinstance(row["spawns"], dict) or any(
                not isinstance(mobs, dict) or any(not isinstance(mob, str) or type(n) is not int for mob, n in mobs.items())
                for mobs in row["spawns"].values())):
            return False
    # 맨 위 덧붙인 칸 (없거나 None 이면 괜찮음)
    for field in ("items", "traders", "views"):
        if snapshot.get(field) is not None and not _str_map(snapshot[field]):
            return False
    hideout = snapshot.get("hideout")
    if hideout is not None and (not isinstance(hideout, dict) or any(
            not isinstance(row, dict) or not isinstance(row.get("name"), str) or not isinstance(row.get("levels"), dict)
            or any(not _str_list(needs) for needs in row["levels"].values())
            for row in hideout.values())):
        return False
    return True


def _str_list(value):
    return isinstance(value, list) and all(isinstance(x, str) for x in value)


def _str_map(value):
    return isinstance(value, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in value.items())


def _count_hash(value):
    return isinstance(value, list) and len(value) == 2 and type(value[0]) is int and isinstance(value[1], str)


def _number_or_none(value):
    return value is None or (type(value) in (int, float) and math.isfinite(value))


# 나중에 더한 칸의 모양 (있을 때만 검사. 모양이 틀린 요약본은 버리고 기준을 새로 만듦 → 비교하다 죽지 않게)
QUEST_FIELD_TYPES = {"trader": lambda v: isinstance(v, str), "level": lambda v: v is None or type(v) is int,
                     "map": lambda v: isinstance(v, str), "wiki": lambda v: isinstance(v, str),
                     "requires": _str_list, "trader_req": _str_list, "keys": _str_list}
GOAL_FIELD_TYPES = {"items": _str_list, "fir": lambda v: type(v) is bool, "keys": _str_list,
                    "pos": lambda v: isinstance(v, str), "ko": lambda v: type(v) is bool}
MAP_FIELD_TYPES = {"pos": _str_map, "raid": _number_or_none, "locks": _count_hash, "loot": _count_hash,
                   "access": _str_list, "bosses": _str_list, "mobs": _str_list}


def _fields_ok(row, types):
    return all(check(row[field]) for field, check in types.items() if field in row)


def set_mode(mode):
    """받을 데이터 종류를 바꿈 (fetch·load_all·overlap 이 MODE 를 씀)."""
    global MODE, BASE_URL
    MODE = mode
    BASE_URL = f"https://json.tarkov.dev/{mode}"


def _save(path, snapshot):
    path.parent.mkdir(parents=True, exist_ok=True)
    # 줄을 나눠 저장: 가지 기록(git diff)에서 무엇이 바뀌었는지 읽을 수 있게
    path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")


def compare_mode(mode, path, from_dir, corrections_path):
    """한 모드 비교. 돌려줌: {"state": ok|baseline|broken|failed, "groups", "new", "warning"}.
    받기·모양 확인에 실패해도 예외를 올리지 않음 (한쪽 실패가 다른 쪽을 막지 않게)."""
    set_mode(mode)
    name = MODE_NAMES[mode]
    try:
        new = build_snapshot(load_all(from_dir))
    except (Exception, SystemExit) as error:  # build_snapshot 은 모양이 틀리면 SystemExit
        print(f"{name} 데이터를 받지 못함: {type(error).__name__}: {str(error)[:200]}")
        return {"state": "failed", "warning": f"{name} 데이터를 받지 못해 이번에는 {name} 를 비교하지 않았어요 ({type(error).__name__})"}
    fetch_missing = new.pop("_missing", [])  # 요약본에는 저장하지 않음
    old = read_snapshot(path)
    if old is None:
        print(f"{name} 기준 요약본을 새로 만듦: 퀘스트 {len(new['quests'])}개, 맵 {len(new['maps'])}개 (이 모드는 알림 없음)")
        return {"state": "baseline", "new": new}
    warning = looks_broken(old, new)
    if warning:
        return {"state": "broken", "warning": f"{name}: {warning}"}
    missing = carry_over(old, new, fetch_missing)
    groups = diff(old, new)
    corrections = read_corrections(corrections_path)
    if corrections is None:
        print("보정 파일을 읽지 못함 → 겹침 확인을 건너뜀")
        if groups:
            groups.insert(0, (OVERLAP_TITLE, [line(RED, "보정 파일(data/corrections.json)을 읽지 못해 확인하지 못했어요")]))
    else:
        lines = overlap(old, new, corrections)
        if lines:
            groups.insert(0, (OVERLAP_TITLE, [line(RED, text) for text in lines]))
    if missing:
        # 못 받았거나 줄어든 데이터는 다른 변화가 없어도 카드로 알림 (조용히 비교가 멈추지 않게)
        groups.append((REFERENCE + "받지 못한 데이터",
                       [line(REF, f"{label}: 오늘은 비교하지 않았어요 (지난 값을 그대로 씀)") for label in missing]))
    return {"state": "ok", "groups": groups, "new": new, "same": new == old}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--snapshot-dir")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--from-dir")
    parser.add_argument("--test", action="store_true")
    parser.add_argument("--mention", action="store_true")
    parser.add_argument("--corrections", default=str(CORRECTIONS))
    parser.add_argument("--modes", default="pve,regular")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    if args.test:
        deliver(test_payload(args.mention), args.dry_run)
        print("changed=false")
        return
    if not args.snapshot_dir:
        parser.error("--snapshot-dir 이 필요함")
    modes = [m for m in args.modes.split(",") if m]
    if not modes or any(m not in MODE_NAMES for m in modes):
        parser.error(f"--modes 는 {', '.join(MODE_NAMES)} 중에서")

    folder = Path(args.snapshot_dir)
    now = datetime.now(KST)
    results = {mode: compare_mode(mode, folder / SNAPSHOT_FILES[mode], args.from_dir, args.corrections) for mode in modes}
    set_mode(modes[0])

    warnings = [r["warning"] for r in results.values() if r.get("warning")]
    per_mode = {mode: r["groups"] for mode, r in results.items() if r["state"] == "ok"}
    groups = combine(per_mode) if any(per_mode.values()) else []
    changed = False

    # 처음 만든 기준, 바뀐 것은 없지만 옛 요약본에 없던 칸을 채운 것은 알림 없이 저장
    for mode, r in results.items():
        if r["state"] == "baseline" or (r["state"] == "ok" and not r["groups"] and not r["same"]):
            _save(folder / SNAPSHOT_FILES[mode], r["new"])
            changed = True

    # 카드: 바뀐 것이 있거나 dev 가 고장 난 것 같을 때. 받기 실패만 있는 날은 카드 없이 실행 기록에 실패로
    broken = any(r["state"] == "broken" for r in results.values())
    if groups or broken:
        deliver(build_payload(groups, warnings, modes), args.dry_run)
        # 알림을 보낸 뒤에만 기준을 바꿈 (보내기에 실패하면 다음에 다시 알림). 고장으로 보이는 모드는 기준을 그대로
        for mode, r in results.items():
            if r["state"] == "ok" and r["groups"]:
                _save(folder / SNAPSHOT_FILES[mode], r["new"])
                changed = True
    else:
        print("바뀐 것 없음")

    # 반영 현황 글 (매번 '마지막 확인'을 고침. status.json 은 날짜·글 번호가 바뀔 때만 저장 → 가지 기록이 시끄럽지 않게)
    status_path = folder / STATUS_FILE
    status = read_status(status_path)
    before = json.dumps(status, sort_keys=True)
    today = now.strftime("%Y-%m-%d")
    for mode, groups_of_mode in per_mode.items():
        note_changes(status, mode, [g for g in groups_of_mode if g[0] != OVERLAP_TITLE
                                    and g[0] != REFERENCE + "받지 못한 데이터"], today)
    if any(r["state"] in ("ok", "baseline") for r in results.values()):
        status["since"] = status.get("since") or today
    checked = {mode: now.strftime("%m-%d %H:%M") for mode, r in results.items() if r["state"] in ("ok", "baseline")}
    update_status_message(status, status_payload(status, checked, modes), args.dry_run)
    if json.dumps(status, sort_keys=True) != before:
        _save(status_path, status)
        changed = True

    print(f"changed={'true' if changed else 'false'}")
    if any(r["state"] == "failed" for r in results.values()):
        sys.exit(1)


if __name__ == "__main__":
    main()
