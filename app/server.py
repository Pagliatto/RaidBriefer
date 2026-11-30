"""PC 프로그램의 웹 서버.

실행: .venv\\Scripts\\python.exe -m app.server
그다음 브라우저에서 http://127.0.0.1:8765 를 연다.
"""

import time

_server_import_at = time.perf_counter()

import atexit
import json
import re
import threading
from concurrent.futures import Future
from pathlib import Path

from flask import Flask, abort, g, jsonify, render_template, request, send_file
from werkzeug.exceptions import HTTPException

from app import alerts, brightness, cleanup, game_state, hideout, i18n, updater, map_views, map_watch, paths, progress, quest_log, raid_pick, quests, report_log, settings, shot_clean, shot_watch, story, story_places, tarkov_api, view_mode

from app.version import VERSION

HOST = "127.0.0.1"  # 지금은 이 PC에서만 열림 (휴대폰 접속은 다음 단계)
PORT = 8765

app = Flask(__name__)


def _install_startup_profile() -> None:
    if not tarkov_api.PROFILE_STARTUP:
        return
    tarkov_api.profile_start(_server_import_at)
    # 허용 범위 밖인 quest_log.py는 수정하지 않고, 계측 실행에서만 경계를 감싼다.
    for module, attr in ((quest_log, "_log_cache_lock"), (quest_log, "_reading_lock"),
                         (quest_log, "_revision_poll_lock"), (game_state, "_lock"),
                         (quests, "_spt_start_lock"), (progress, "_lock"),
                         (settings, "_lock"), (i18n, "_lock")):
        setattr(module, attr, tarkov_api.ProfileLock(getattr(module, attr), module.__name__ + "." + attr))

    def probe_once(function, event):
        reported = False

        def measured(*args, **kwargs):
            nonlocal reported
            if reported:
                return function(*args, **kwargs)
            started = time.perf_counter()
            result = function(*args, **kwargs)
            if not reported:
                reported = True
                tarkov_api.profile_event(event, duration_ms=(time.perf_counter() - started) * 1000)
            return result
        return measured

    quest_log._read_index = probe_once(quest_log._read_index, "quest_index_read_done")
    quest_log._log_folders = probe_once(quest_log._log_folders, "quest_index_restore_done")
    quest_log._refresh_index = probe_once(quest_log._refresh_index, "quest_index_scan_done")
    application = app.wsgi_app
    seen = set()
    seen_lock = threading.Lock()
    received = False

    def measured_request(environ, start_response):
        nonlocal received
        path = environ.get("PATH_INFO", "")
        with seen_lock:
            first_response = not received
            received = True
            tracked = path in {"/api/state", "/api/quests", "/api/maps", "/api/story", "/api/hideout"} and path not in seen
            if tracked:
                seen.add(path)
        if not tracked and not first_response:
            return application(environ, start_response)
        started = time.perf_counter()
        tarkov_api._profile_local.waits = {}
        if first_response:
            tarkov_api.profile_event("server_bound_observed")
        tarkov_api.profile_event("request_received", path=path)
        status_code = None

        def response_headers(status, headers, exc_info=None):
            nonlocal status_code
            status_code = status.split(" ", 1)[0]
            return start_response(status, headers, exc_info)

        def response_body():
            response = None
            try:
                response = application(environ, response_headers)
                yield from response
            finally:
                try:
                    if response is not None and hasattr(response, "close"):
                        response.close()
                finally:
                    waits = getattr(tarkov_api._profile_local, "waits", None) or {}
                    tarkov_api._profile_local.waits = None
                    tarkov_api.profile_event("response_sent", path=path, status=status_code,
                                            duration_ms=(time.perf_counter() - started) * 1000,
                                            lock_wait_ms=sum(waits.values()), locks=waits,
                                            first_response=first_response)
        return response_body()

    app.wsgi_app = measured_request


_install_startup_profile()

# 로그 전체를 읽는 데 1초쯤 걸려서, 퀘스트 알림 로그가 그대로면 계산한 결과를 재사용
# (로그가 바뀌면 바로 다시 계산. 혹시 몰라 1분이 지나도 다시)
_cache = {"at": 0.0, "data": None, "rev": None, "data_rev": None, "mode": None}
CACHE_SECONDS = 60
_quests_cache_lock = threading.Lock()
_quests_cache_epoch = 0
_quests_flight = None


def _invalidate_quests_cache():
    global _quests_cache_epoch
    with _quests_cache_lock:
        _quests_cache_epoch += 1
        _cache["data"] = None


def _quests_data():
    global _cache, _quests_flight
    mode = view_mode.get()  # 게임 모드가 바뀌면 다른 결과 (같은 퀘스트 번호라도 모드마다 진행이 다름)
    while True:
        rev = quest_log.log_rev()
        data_rev = tarkov_api.data_revision()
        with _quests_cache_lock:
            cached = _cache
            if (cached["data"] is not None and cached["rev"] == rev
                    and cached["data_rev"] == data_rev and cached["mode"] == mode
                    and time.time() - cached["at"] <= CACHE_SECONDS):
                return cached["data"]
            key = (rev, data_rev, _quests_cache_epoch, mode)
            owner = _quests_flight is None
            if owner:
                _quests_flight = (key, Future())
            flight_key, future = _quests_flight
        if not owner:
            try:
                data = future.result()
            except Exception:
                if flight_key == key:
                    raise
            else:
                if flight_key == key:
                    return data
            # 다른 로그·데이터·설정의 계산이었다면, 끝난 뒤 현재 조건으로 다시 확인한다.
            continue
        try:
            data = quests.build()
        except BaseException as error:
            # 실패도 같은 요청끼리 공유하고 다음 호출은 다시 시도할 수 있게 풀어 준다.
            with _quests_cache_lock:
                future.set_exception(error)
                _quests_flight = None
            raise
        with _quests_cache_lock:
            # 계산 중 설정/진행 기록이 바뀌었다면 그 무효화를 옛 결과로 덮지 않는다.
            if _quests_cache_epoch == key[2]:
                _cache = {"data": data, "at": time.time(), "rev": rev, "data_rev": data_rev, "mode": mode}
            future.set_result(data)
            _quests_flight = None
        return data


LOCAL_HOSTS = ("127.0.0.1", "localhost")


@app.before_request
def require_local_page():
    """이 PC 의 우리 화면에서 온 요청만 받는다 (모든 주소).
    다른 웹사이트가 자기 도메인을 127.0.0.1 로 바꿔(DNS 리바인딩) 설정·기록을 읽거나 지우지 못하게
    Host 는 127.0.0.1·localhost 만(포트는 상관없음), Origin 은 없거나 자기 주소만"""
    if request.remote_addr not in ("127.0.0.1", "::1") or request.host.split(":")[0].lower() not in LOCAL_HOSTS:
        abort(403)
    if request.headers.get("Origin") not in (None, request.host_url.rstrip("/")):
        abort(403)


@app.before_request
def require_json_object():
    if request.path == "/api/editor" or request.path.startswith("/api/editor/"):
        from app import editor
        if not editor.enabled():
            abort(404)
        if request.content_length and request.content_length > 1024 * 1024:
            abort(413)
    if request.method == "POST" and not isinstance(request.get_json(silent=True), dict):
        return jsonify({"error": i18n.t("server.badRequest", lang=i18n.system_lang())}), 400


@app.before_request
def follow_game_mode():
    """요청마다 보여 줄 게임 모드를 한 번 정한다 (view_mode.py). 데이터·기록은 이 모드로 읽음.
    위치 편집 도구는 개발용이라 늘 PvE"""
    editor = request.path == "/api/editor" or request.path.startswith("/api/editor/")
    g.view_mode_token = view_mode.begin("pve" if editor else view_mode.detect())


@app.teardown_request
def end_game_mode(error=None):
    token = g.pop("view_mode_token", None)
    if token is not None:
        view_mode.end(token)


@app.errorhandler(settings.DataReadError)
def saved_data_error(error):
    return jsonify({"error": str(error)}), 503


@app.errorhandler(settings.SaveWriteError)
def saved_write_error(error):
    """저장 실패(권한·읽기 전용 등)는 예상한 오류: 알림함 SAVE-02 로만 알리고 ERR 기록에는 남기지 않음"""
    return jsonify({"error": str(error)}), 503


def _safe_lang() -> str:
    """오류 안내용 언어. 설정 파일이 손상돼도 오류 처리 중에 또 오류가 나지 않게 윈도우 언어로"""
    try:
        return i18n.current_lang()
    except settings.DataReadError:
        return i18n.system_lang()


def _failed(key: str, error: Exception):
    """API 실패 안내. tarkov.dev 못 받음(DataError)은 이미 안내 문장이 있어 그대로, 나머지는 오류 코드로"""
    if isinstance(error, tarkov_api.DataError):
        return jsonify({"error": str(error)}), 500
    if isinstance(error, settings.SaveWriteError):  # SAVE-02 로 알림, ERR 기록 안 함
        return jsonify({"error": str(error)}), 503
    code = report_log.record_error(error)
    return jsonify({"error": i18n.t(key, _safe_lang(), code=code)}), 500


@app.errorhandler(Exception)
def unexpected_error(error):
    """예상 못 한 오류: 원문 대신 코드만 화면에 (report_log, 2026-11-23 사용자 방법 B)"""
    if isinstance(error, HTTPException):
        return error
    code = report_log.record_error(error)
    return jsonify({"error": i18n.t("server.unexpected", _safe_lang(), code=code)}), 500


@app.route("/")
def home():
    try:
        lang = i18n.current_lang()
    except settings.DataReadError:
        lang = i18n.system_lang()
    return render_template("index.html", lang=lang, i18n=i18n.bundle(lang), t=lambda key, **v: i18n.t(key, lang, **v),
                           view_mode=view_mode.get())  # 첫 화면부터 그 모드 색 (깜빡임 없이)


@app.get("/favicon.<any(ico,svg):ext>")
def favicon(ext):
    # 프로그램이 쓰는 아이콘은 app/static/icons 에 (docs/logo 는 원본 보관용, exe 로 묶을 때 빠질 수 있음)
    icon_dir = Path(app.root_path) / "static" / "icons"
    if ext == "svg":
        return send_file(icon_dir / "favicon.svg", mimetype="image/svg+xml")
    return send_file(icon_dir / "RaidBriefer.ico", mimetype="image/x-icon")


@app.route("/api/quests")
def api_quests():
    try:
        data = _quests_data()
    except settings.DataReadError:
        raise
    except Exception as error:  # 화면에 오류 안내를 보여주기 위해
        return _failed("server.questsFailed", error)
    # view_mode: 이 목록이 어느 모드 것인지 (화면의 '새 알림' 기준이 모드별이라 다른 모드 목록이면 비교하지 않음)
    return jsonify({**data, "data_message": tarkov_api.data_message(), "view_mode": view_mode.get()})


@app.route("/api/quest-catalog")
def api_quest_catalog():
    """처음 설정 2단계: 직접 고를 수 있는 전체 퀘스트 목록"""
    try:
        return jsonify(quests.catalog())
    except settings.DataReadError:
        raise
    except Exception as error:
        return _failed("server.catalogFailed", error)


def _mode_mismatch(body) -> bool:
    """화면이 보낸 게임 모드(mode)가 지금 서버가 보여 주는 모드와 다른지. 안 보냈으면 확인하지 않음"""
    mode = body.get("mode")
    return mode is not None and mode != view_mode.get()


@app.route("/api/log-gap/ok", methods=["POST"])
def api_log_gap_ok():
    """'로그가 지워진 것 같아요' 안내 확인: 지금 단서가 된 퀘스트들을 '확인함'으로 저장"""
    body = request.get_json(silent=True) or {}
    ids = body.get("ids")
    if _mode_mismatch(body):
        return jsonify({"error": i18n.t("server.modeChanged")}), 409
    if not isinstance(ids, list) or len(ids) > 1000 or not all(isinstance(i, str) and 0 < len(i) <= 100 for i in ids):
        return jsonify({"error": i18n.t("server.badRequest")}), 400
    for quest_id in ids:
        progress.set_check("gap_ok", quest_id, True)
    _invalidate_quests_cache()
    return jsonify({"ok": True})


@app.route("/api/maps")
def api_maps():
    """지도 화면: 고를 수 있는 맵 + 맵마다 지도 그림·좌표 맞추는 값"""
    try:
        result = []
        for m in map_views.map_list():
            result.append({**m, "view": map_views.view_for(m["key"])})
        return jsonify(result)
    except settings.DataReadError:
        raise
    except Exception as error:
        return _failed("server.mapsFailed", error)


@app.route("/api/map-features/<map_key>")
def api_map_features(map_key):
    """지도에 같이 표시할 것: 탈출구·트랜짓·열쇠 문·귀중품"""
    if len(map_key) > 60:
        return jsonify({"error": i18n.t("server.badRequest")}), 400
    try:
        return jsonify(map_views.features(map_key))
    except settings.DataReadError:
        raise
    except Exception as error:
        return _failed("server.featuresFailed", error)


@app.route("/api/guide/<map_key>")
def api_guide(map_key):
    """지도 공략: 준비·진행 순서·경고·위치 (읽기 전용)."""
    from app import guides

    if len(map_key) > 60:
        return jsonify({"error": i18n.t("server.badRequest")}), 400
    try:
        return jsonify(guides.load(map_key))
    except settings.DataReadError:
        raise
    except Exception as error:
        return _failed("server.featuresFailed", error)


@app.route("/api/editor", methods=["GET", "POST"])
def api_editor():
    from app import editor

    if request.method == "GET":
        response = jsonify({"enabled": True, "session": editor.session_id()})
        response.headers["Cache-Control"] = "no-store"
        return response
    try:
        result = editor.save(request.get_json()["changes"])
        if result.get("saved"):
            _invalidate_quests_cache()  # 퀘스트 목표에 더한 위치가 바로 보이게
        if not result["ok"]:
            result["error"] = i18n.t("editor.saveFailed")
        return jsonify(result), 200 if result["ok"] else 409
    except (KeyError, TypeError, ValueError, OSError, RecursionError):
        return jsonify({"ok": False, "saved": [], "error": i18n.t("editor.saveFailed")}), 409


@app.route("/api/editor/floor-shots", methods=["POST"])
def api_editor_floor_shots():
    """편집 도구: 그린 건물 범위 안에서 찍힌 스크린샷 높이 (층 묶음). 파일 이름·경로는 내보내지 않음"""
    from app import editor

    try:
        body = request.get_json()
        return jsonify({"ok": True, **editor.floor_shots(body["map"], body["points"])})
    except (KeyError, TypeError, ValueError, OSError, PermissionError):
        return jsonify({"ok": False, "error": i18n.t("editor.saveFailed")}), 409


@app.route("/api/editor/floors", methods=["POST"])
def api_editor_floors():
    """편집 도구: 한 맵의 건물별 층 보정을 저장"""
    from app import editor

    try:
        body = request.get_json()
        result = editor.save_floors(body["map"], body["revision"], body["token"], body["buildings"])
        if not result["ok"]:
            result["error"] = i18n.t("editor.saveFailed")
        return jsonify(result), 200 if result["ok"] else 409
    except (KeyError, TypeError, ValueError, OSError, RecursionError, PermissionError):
        return jsonify({"ok": False, "error": i18n.t("editor.saveFailed")}), 409


@app.route("/map-svg/<name>")
def map_svg(name):
    """지도 그림 (처음 한 번 tarkov.dev 에서 받아 cache/map_svg 에 저장)"""
    try:
        path = map_views.svg_file(name)
    except Exception:
        abort(502)
    if path is None:
        abort(404)
    return send_file(path, mimetype="image/svg+xml", max_age=24 * 3600)


@app.route("/api/hideout")
def api_hideout():
    """은신처: 시설마다 지금 레벨 + 다음 레벨 재료·조건, 다음 레벨 재료 합계"""
    try:
        return jsonify({**hideout.build(), "view_mode": view_mode.get()})  # 어느 모드 것인지 (퀘스트와 같은 이유)
    except settings.DataReadError:
        raise
    except Exception as error:
        return _failed("server.hideoutFailed", error)


@app.route("/api/reset", methods=["POST"])
def api_reset():
    """전체 초기화: 모든 체크 기록을 지우고, 설정도 처음 상태로 (게임 설치 위치만 남김) → 처음 설정부터 다시"""
    body = request.get_json(silent=True) or {}
    if body.get("confirm") is not True:  # 실수로 지우지 않게 확인 값이 있어야 함
        return jsonify({"error": i18n.t("server.badRequest")}), 400
    # 설정 파일을 덮을 수 있는지 먼저 확인해 진행 기록만 지워지고 멈추지 않게 한다.
    # 손상 파일(broken 백업 있음)은 새로 씀, 잠김·백업 실패는 지금처럼 503.
    settings.can_reset()
    for mode in progress.MODES:  # 전체 초기화: 모든 게임 모드의 체크 기록
        progress.reset_all(mode=mode)
    raid_pick.change(clear=True)
    settings.reset()
    _invalidate_quests_cache()
    return jsonify({"ok": True})


@app.get("/api/update")
def api_update():
    """새 버전 안내용: 지금 버전·최신 버전·진행 상태"""
    return jsonify(updater.state())


@app.post("/api/update/apply")
def api_update_apply():
    """[지금 업데이트]: 받아서 확인하고 도우미를 켠 뒤 프로그램을 닫음 (exe 일 때만)"""
    if not (request.get_json(silent=True) or {}).get("confirm"):
        abort(400)
    # 수동 확인(api_update_check)이 깃허브 답을 기다리는 중이면 끝날 때까지 기다림
    # → 받기 시작한 뒤에 확인이 받을 파일 정보(_asset)를 바꾸지 못하게
    # 인터넷이 아주 느리면 확인이 오래 걸릴 수 있어 10초까지만 기다리고, 넘으면 시작하지 않고
    # 지금 상태를 그대로 돌려줌 (화면에 [지금 업데이트]가 그대로 남아 다시 누를 수 있음)
    if not _manual_check_lock.acquire(timeout=10):
        return jsonify(updater.state())
    try:
        return jsonify(updater.apply())
    except RuntimeError as error:
        return jsonify({"error": str(error)}), 400
    finally:
        _manual_check_lock.release()


MANUAL_CHECK_GAP = 60  # 초. 깃허브는 로그인 없이 시간당 60번만 받아 줌 → 연타해도 1분에 한 번만 물어봄
MANUAL_CHECK_RETRY_GAP = 10  # 초. 실패했을 때는 인터넷을 고치고 금방 다시 눌러 볼 수 있게 짧게
_manual_check_lock = threading.Lock()
_manual_check = {"at": 0.0, "ok": None}


@app.post("/api/update/check")
def api_update_check():
    """설정 → 정보의 [최신 버전 확인]: 깃허브에 지금 다시 물어봄.
    result: ok(물어봤고 성공) / failed(인터넷 등으로 못 물어봄) / busy(켤 때 확인·받는 중·바꾸는 중이라 건너뜀)"""
    current = updater.state()
    if not current["check_finished"] or current["status"] in ("downloading", "installing"):
        return jsonify({**current, "result": "busy"})
    if not _manual_check_lock.acquire(blocking=False):  # 다른 확인이 아직 진행 중
        return jsonify({**current, "result": "busy"})
    try:
        # 잠금을 기다리는 사이에 [지금 업데이트]가 시작됐을 수 있으므로 잠금 안에서 다시 확인
        current = updater.state()
        if current["status"] in ("downloading", "installing"):
            return jsonify({**current, "result": "busy"})
        last_ok = _manual_check["ok"]
        gap = MANUAL_CHECK_GAP if last_ok else MANUAL_CHECK_RETRY_GAP
        if last_ok is not None and time.monotonic() - _manual_check["at"] < gap:
            # 방금 물어본 결과를 그대로 돌려줌 (깃허브에 다시 묻지 않음)
            return jsonify({**current, "result": "ok" if last_ok else "failed"})
        updater._set(check_error=None)  # 이번 확인이 실패했는지 알 수 있게 비워 둠
        current = updater.check()
        ok = current["check_error"] is None
        _manual_check.update(at=time.monotonic(), ok=ok)
        return jsonify({**current, "result": "ok" if ok else "failed"})
    finally:
        _manual_check_lock.release()


@app.route("/api/state")
def api_state():
    """지금 게임 상태 (상단바·화면 자동 전환용). 화면이 2초마다 물어봄"""
    state = game_state.get()
    state["data_updating"] = tarkov_api.is_updating()
    state["quest_rev"] = quest_log.poll_log_rev()  # 디스크 조회는 별도 스레드에서만
    state["log_reading"] = quest_log.log_reading()
    state["position"] = shot_watch.latest()  # 스크린샷 파일 이름의 내 위치 (레이드 중, 최근 30초 것만)
    state["pick"] = raid_pick.current()  # '이번 판' 고른 퀘스트 (레이드가 끝나면 여기서 풀림)
    state["view_mode"] = view_mode.get()  # 화면이 보여 주는 게임 모드 (로그로 안 지금 모드, 모르면 마지막 모드)
    state["game_mode"] = map_watch.current_mode()  # 로그로 안 지금 모드 (모르면 null)
    # 알림함: 코드만 (alerts.py). 개발용 정보는 소스 실행일 때만
    state["alerts"] = alerts.collect(state.get("log_problem"), state.get("status") != game_state.GAME_OFF)
    report_log.note_alerts(state["alerts"])
    state["errors"] = report_log.unacked_errors()  # 예상 못 한 오류 (지난 실행 것도, [확인했어요] 전까지)
    dev = alerts.dev_info()
    if dev is not None:
        state["dev"] = dev
    # 창이 뜨기 전 확인(probe=1)은 정상 시작이 아님. 화면이 실제로 뜬 뒤의 요청만 성공으로 보고 옛 버전 백업을 정리
    if request.args.get("probe") != "1":
        updater.cleanup(started=True)
    return jsonify(state)


@app.get("/api/report-info")
def api_report_info():
    """알림함 신고 버튼용: 앱·Windows·게임 버전만 (보내는 건 화면이 링크 열기·복사로만)"""
    return jsonify({**alerts.report_info(), "recent": report_log.render(limit=RECENT_LINES)})


RECENT_LINES = 30  # [내용 복사]에 붙이는 최근 기록 줄 수 (파일에는 200줄)


@app.post("/api/report/ack")
def api_report_ack():
    """알림함 [확인했어요]: 화면이 본 오류(순번 upto 까지)를 알림함에서 지움 (report.txt 기록은 남김)"""
    body = request.get_json(silent=True)
    upto = body.get("upto") if isinstance(body, dict) else None
    if not (isinstance(upto, int) and not isinstance(upto, bool) and upto >= 0):
        upto = None  # 옛 화면·이상한 값: 예전처럼 전부
    return jsonify({"ok": True, "acked": report_log.ack(upto)})


@app.post("/api/report/js-error")
def api_report_js_error():
    """화면 오류 기록 (errors.js): {"file": 화면 파일 이름, "line": 줄, "type": 오류 종류} 와
    정해진 목록에 있는 "tab"(열려 있던 탭)·"hint"(미리 정해 둔 문장의 짧은 이름) 만"""
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        body = {}
    code = report_log.record_js_error(body.get("file"), body.get("line"), body.get("type"), body.get("tab"), body.get("hint"))
    if code is None:
        return jsonify({"error": i18n.t("server.badRequest")}), 400
    return jsonify({"code": code})


@app.post("/api/report/home")
def api_report_home():
    """레이드가 끝난 뒤 홈으로 돌아가기 기록 (map.js): {"step": 정해진 목록의 값} 만"""
    body = request.get_json(silent=True)
    if not (isinstance(body, dict) and report_log.record_home(body.get("step"))):
        return jsonify({"error": i18n.t("server.badRequest")}), 400
    return jsonify({"ok": True})


@app.post("/api/report/open-folder")
def api_report_open_folder():
    """알림함 [파일 위치 열기]: 탐색기에서 report.txt 를 골라 둔 채로 연다"""
    return jsonify({"ok": report_log.open_folder()})


@app.get("/api/screenshots")
def api_screenshots():
    """설정 창 '스크린샷 정리': 지금 치울 수 있는 게임 스크린샷 개수·용량 (파일 이름·경로는 내보내지 않음)"""
    return jsonify(shot_clean.scan())


@app.post("/api/screenshots/clean")
def api_screenshots_clean():
    """게임 스크린샷을 휴지통으로. 화면이 개수를 본 시각(as_of)까지만, 확인 값이 있어야 함"""
    body = request.get_json(silent=True) or {}
    as_of = body.get("as_of")
    if body.get("confirm") is not True or type(as_of) not in (int, float) or not 0 < as_of < 1e11:
        return jsonify({"error": i18n.t("server.badRequest")}), 400
    return jsonify(shot_clean.clean(as_of))


@app.post("/api/screenshots/open-folder")
def api_screenshots_open_folder():
    """설정 창 [폴더 열기]: 탐색기로 스크린샷 폴더를 연다"""
    return jsonify({"ok": shot_clean.open_folder()})


@app.get("/api/brightness")
def api_brightness_get():
    return jsonify(brightness.status())


@app.post("/api/brightness")
def api_brightness_set():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": i18n.t("server.badRequest")}), 400
    return jsonify(brightness.configure(body))


@app.post("/api/brightness/preview")
def api_brightness_preview():
    return jsonify(brightness.preview())


@app.post("/api/brightness/identify")
def api_brightness_identify():
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not isinstance(body.get("monitor"), str):
        return jsonify({"error": i18n.t("server.badRequest")}), 400
    return jsonify(brightness.identify(body["monitor"]))


@app.post("/api/brightness/restore")
def api_brightness_restore():
    return jsonify(brightness.restore())


def _release_notes() -> list[dict]:
    """실행 버전까지의 읽을 수 있는 안내를 새 버전부터 모은다."""
    try:
        data = json.loads((paths.DATA_DIR / "release_notes.json").read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return []
        languages = (i18n.current_lang(), "en", "ko")
        result = []
        for version, notes in data.items():
            if not all(part.isdecimal() for part in version.split(".")):
                continue
            if updater._ver(version) > updater._ver(VERSION) or not isinstance(notes, dict):
                continue
            lines = []
            for lang in languages:
                values = notes.get(lang)
                if isinstance(values, list):
                    lines = [line for line in values if isinstance(line, str) and line.strip()]
                    if lines:
                        break
            if not lines:
                continue
            entry = {"version": version, "lines": lines}
            date = notes.get("date")
            if isinstance(date, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
                entry["date"] = date
            if notes.get("action") == "brightness":
                entry["action"] = "brightness"
            result.append(entry)
        return sorted(result, key=lambda entry: updater._ver(entry["version"]), reverse=True)
    except (OSError, ValueError):
        return []


@app.route("/api/whats-new")
def api_whats_new():
    current = settings.load()
    available = _release_notes()
    # 설정에서 다시 열 때는 읽음 기록과 관계없이 현재 버전만 보여 준다.
    notes = next((entry for entry in available if entry["version"] == VERSION), None)
    last_seen = current["last_seen_version"]
    versions = ([entry for entry in available if updater._ver(entry["version"]) > updater._ver(last_seen)]
                if last_seen else available[:3])
    # 지금 보여 주는 모드의 처음 설정을 끝냈으면 (PvP·시즌만 하는 사람도 새 소식을 보게, Codex 120)
    show = bool(current[settings.setup_key(view_mode.get())] and versions)
    # history: 설정 정보 탭의 '업데이트 기록' (새 버전부터 최근 5개만, 더 옛 기록은 화면의 깃허브 링크로)
    return jsonify({"version": VERSION, "show": show, "versions": versions, "notes": notes, "history": available[:5]})


@app.route("/api/whats-new/seen", methods=["POST"])
def api_whats_new_seen():
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or body.get("version") != VERSION:
        return jsonify({"error": i18n.t("server.badRequest")}), 400
    settings.save({"last_seen_version": VERSION})
    return jsonify({"version": VERSION, "seen": True})


@app.route("/api/settings", methods=["GET"])
def api_settings_get():
    current = settings.load()
    mode = view_mode.get()
    # setup_done: 지금 보여 주는 게임 모드의 처음 설정을 끝냈는지 (PvE 는 그대로, PvP·시즌은 따로)
    return jsonify({**current, "setup_done": current[settings.setup_key(mode)], "view_mode": mode,
                    "lang": i18n.current_lang(), "langs": list(i18n.LANGS.items()),  # 목록으로 (순서 유지)
                    "check": settings.check_game_dir(current["game_dir"])})


@app.route("/api/settings", methods=["POST"])
def api_settings_set():
    """보내는 내용: {"game_dir": "D:\\Battlestate Games\\Escape from Tarkov"}
    또는 {"find": true} → 모든 드라이브에서 자동으로 찾기"""
    body = request.get_json(silent=True) or {}
    if "hideout_all" in body:  # 은신처 재료 합계에 조건 남은 시설도 합칠지 (켜기/끄기)
        if not isinstance(body["hideout_all"], bool):
            return jsonify({"error": i18n.t("server.badRequest")}), 400
        saved = settings.save({"hideout_all": body["hideout_all"]})
        return jsonify({**saved, "check": settings.check_game_dir(saved["game_dir"])})
    if "lang" in body:  # 화면·게임 데이터 언어 → 화면은 새로고침해서 반영
        if not isinstance(body["lang"], str) or body["lang"] not in i18n.LANGS:
            return jsonify({"error": i18n.t("server.badRequest")}), 400
        saved = settings.save({"lang": body["lang"]})
        _invalidate_quests_cache()  # 퀘스트 이름·목표를 새 언어로 다시 계산
        return jsonify({**saved, "check": settings.check_game_dir(saved["game_dir"])})
    if "edition" in body:  # 게임 에디션 (은신처 시작 레벨)
        if body["edition"] not in settings.EDITIONS:
            return jsonify({"error": i18n.t("server.badRequest")}), 400
        saved = settings.save({"edition": body["edition"]})
        return jsonify({**saved, "check": settings.check_game_dir(saved["game_dir"])})
    if "raid_border" in body:  # 남은 시간 경고 테두리 (끔 / 켬)
        if body["raid_border"] not in settings.RAID_BORDERS:
            return jsonify({"error": i18n.t("server.badRequest")}), 400
        saved = settings.save({"raid_border": body["raid_border"]})
        return jsonify({**saved, "check": settings.check_game_dir(saved["game_dir"])})
    if "setup_done" in body:  # 처음 설정 화면을 끝냄(true) / 다시 하기(false)
        if not isinstance(body["setup_done"], bool):
            return jsonify({"error": i18n.t("server.badRequest")}), 400
        if _mode_mismatch(body):  # 설정을 여는 동안 게임 모드가 바뀜 → 다른 모드 칸에 저장하지 않음 (Codex 120)
            return jsonify({"error": i18n.t("server.modeChanged")}), 409
        mode = view_mode.get()
        changes = {settings.setup_key(mode): body["setup_done"]}  # 지금 모드의 처음 설정만
        if body["setup_done"]:
            changes["last_seen_version"] = VERSION
        saved = settings.save(changes)
        return jsonify({**saved, "setup_done": saved[settings.setup_key(mode)], "view_mode": mode,
                        "check": settings.check_game_dir(saved["game_dir"])})
    if body.get("find"):
        found = settings.find_game_dir()
        if not found:
            return jsonify({"error": i18n.t("server.notFoundGame")}), 404
        game_dir = found
    else:
        game_dir = body.get("game_dir")
        if not isinstance(game_dir, str) or not game_dir.strip() or len(game_dir) > 500:
            return jsonify({"error": i18n.t("server.needGameDir")}), 400
        game_dir = game_dir.strip().strip('"')
    check = settings.check_game_dir(game_dir)
    if not check["ok"]:  # 틀린 위치는 저장하지 않음
        return jsonify({"error": check["message"]}), 400
    saved = settings.save({"game_dir": game_dir})
    _invalidate_quests_cache()  # 퀘스트를 새 위치의 로그로 다시 계산
    return jsonify({**saved, "check": check})


@app.route("/api/story")
def api_story():
    from app import editor
    try:
        return jsonify({**story.build(), "places": editor.story_keys(story_places.load()), **story_places.extras()})
    except settings.DataReadError:
        raise
    except Exception as error:
        return _failed("server.storyFailed", error)


# 체크 저장: kind = handed(제출)·goals(해낸 목표)·story(스토리 단계) 등 progress.KINDS
@app.route("/api/check/<kind>", methods=["GET"])
def api_check_get(kind):
    if kind not in progress.KINDS:
        return jsonify({"error": i18n.t("server.badRequest")}), 404
    return jsonify(progress.get(kind))


@app.route("/api/check/<kind>", methods=["POST"])
def api_check_set(kind):
    """단일 {key, value} 저장. 스토리는 {changes: {키: 값 또는 null}} 일괄 저장도 지원."""
    body = request.get_json(silent=True)
    if kind not in progress.KINDS or not isinstance(body, dict):
        return jsonify({"error": i18n.t("server.badRequest")}), 400
    if "changes" in body:
        changes = body["changes"]
        if kind not in ("story", "handed") or not isinstance(changes, dict) or not 1 <= len(changes) <= 5000:
            return jsonify({"error": i18n.t("server.badRequest")}), 400
    else:
        key = body.get("key")
        if not isinstance(key, str):
            return jsonify({"error": i18n.t("server.badRequest")}), 400
        changes = {key: body.get("value")}
    # 하나라도 잘못된 값이면 쓰기 전에 전체 요청을 거절한다.
    for key, value in changes.items():
        ok_value = progress.valid_value(kind, value)
        if not isinstance(key, str) or not key or len(key) > 300 or not ok_value:
            return jsonify({"error": i18n.t("server.badRequest")}), 400
    if kind == "hideout":
        stations = tarkov_api.load("hideout")
        for key, value in changes.items():
            station = stations.get(key)
            if station is None or type(value) is not int or value not in {0, *(lv["level"] for lv in station.get("levels", []))}:
                return jsonify({"error": i18n.t("server.badRequest")}), 400
    result = progress.set_checks(kind, changes)
    if kind == "added":  # 직접 추가한 퀘스트는 퀘스트 목록 자체가 바뀌므로 다시 계산
        _invalidate_quests_cache()
    return jsonify(result)


# '이번 판' 퀘스트 고르기 (raid_pick.py). 지금 상태는 /api/state 의 pick 으로도 2초마다 감
@app.route("/api/raid-pick", methods=["GET"])
def api_raid_pick_get():
    return jsonify(raid_pick.current())


@app.route("/api/raid-pick", methods=["POST"])
def api_raid_pick_set():
    """{quest, on} 고르기·풀기 / {show_all} 전체 보기 / {clear: true} 모두 풀기 (하나만)"""
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or len(body) == 0:
        return jsonify({"error": i18n.t("server.badRequest")}), 400
    if set(body) == {"quest", "on"}:
        quest, on = body["quest"], body["on"]
        if not isinstance(quest, str) or not 0 < len(quest) <= 100 or not isinstance(on, bool):
            return jsonify({"error": i18n.t("server.badRequest")}), 400
        args = {"quest": quest, "on": on}
    elif set(body) == {"show_all"} and isinstance(body["show_all"], bool):
        args = {"show_all": body["show_all"]}
    elif body == {"clear": True}:
        args = {"clear": True}
    else:
        return jsonify({"error": i18n.t("server.badRequest")}), 400
    try:
        return jsonify(raid_pick.change(**args))
    except ValueError:
        return jsonify({"error": i18n.t("server.badRequest")}), 400


def serve(port: int = PORT) -> None:
    """서버 켜기 (브라우저 방식·프로그램 창 방식이 같이 씀). 끝날 때까지 돌아오지 않음"""
    tarkov_api.profile_event("server_start")
    atexit.register(brightness.shutdown)
    report_log.install_hooks()
    report_log.started()
    atexit.register(report_log.stopped)
    cleanup.clean_all()  # 꺼질 때 남은 임시 파일·오래된 손상 백업 정리
    brightness.init()
    game_state.start()  # 게임 로그를 뒤에서 계속 지켜보기 (상단바 상태)
    shot_watch.start()  # 레이드 중 스크린샷 파일 이름에서 내 위치 읽기
    updater.check_in_background()  # 새 버전이 있는지 깃허브에 한 번 물어봄
    # 프레스티지 찾기는 처음 한 번 몇 초 걸려서 미리 해 둠 (화면이 기다리지 않게)
    threading.Thread(target=quest_log.last_prestige, daemon=True).start()
    tarkov_api.profile_event("server_bind_start")
    app.run(host=HOST, port=port, debug=False)


if __name__ == "__main__":
    import sys
    import threading
    import webbrowser

    port = PORT
    if "--port" in sys.argv:  # 예: --port 8770 (테스트용으로 다른 번호에서 켤 때)
        port = int(sys.argv[sys.argv.index("--port") + 1])

    url = f"http://{HOST}:{port}"
    print(f"브라우저에서 {url} 를 열어 주세요. (끝내려면 Ctrl+C)")  # i18n-ok: 개발용 콘솔
    if "--open" in sys.argv:
        # 서버가 켜질 시간을 1.5초 준 뒤 브라우저 열기
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    serve(port)
