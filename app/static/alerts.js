// 알림함 (상단바 🔔, 2026-11-23 사용자 안 A)
// - 서버 /api/state 의 alerts(코드 목록) → 숫자 배지 + 펼침 창 목록. 뜻·문장은 사전 alerts.codes.<코드>
// - dev(소스 실행일 때만 서버가 보냄) → 번역 필요 줄. 배지 숫자에는 넣지 않음
// - errors = 예상 못 한 오류 ERR-<파일>-<줄>, 화면 오류는 ERR-js-<파일>-<줄> (방법 B, report_log.py·errors.js). 지난 실행 것도 [확인했어요] 전까지 보임
// - 신고 버튼 3개는 링크 열기·복사만 (자동으로 보내는 것 없음)

// 빨강 = 기능이 멈춤 / 노랑 = 저장본·옛 정보로 계속 동작
// 신고 주소 (공개 링크, 비밀 아님. docs/notes/discord.md)
const REPORT_DISCORD = "https://discord.gg/8MYr8QABYU";
const REPORT_GITHUB = "https://github.com/QuinniLab/RaidBriefer/issues/new";
// 깃허브 버그 양식 '게임 모드' 선택지 이름 (bug_report.yml game_mode 와 글자까지 같아야 미리 골라짐)
const GITHUB_MODES = { pve: "PvE", pvp: "PvP", season: "Seasonal (시즌)" }; // i18n-ok 양식 선택지 이름
const ALERT_LEVEL = { "LOG-01": "bad", "LOG-02": "bad", "LOG-03": "bad", "SAVE-01": "bad", "SAVE-02": "bad", "DATA-01": "warn", "UPD-01": "warn" };

const alertsBox = (() => {
  const get = (id) => document.getElementById(id);
  const slot = get("alerts-slot");
  const button = get("alerts-open");
  const popup = get("alerts-popup");
  const list = get("alerts-list");
  const badge = get("alerts-badge");
  let drawnKey = null;
  let current = { codes: [], errors: [], dev: null };
  // [확인했어요]로 지운 마지막 기록 순번. 누르기 전에 받아 둔 상태가 늦게 그려져도 다시 나타나지 않게 (깜빡임, 2026-11-29)
  // 순번은 서버 기록마다 하나씩 늘어나서, 그 뒤에 생긴 오류는 같은 코드라도 다시 보인다
  let ackedUpTo = 0;

  function codesOf(s) {
    return (Array.isArray(s.alerts) ? s.alerts : []).filter((code) => ALERT_LEVEL[code]);
  }

  // 서버가 준 값도 모양을 확인하고 쓴다 (코드·종류는 영문 이름만)
  function errorsOf(s) {
    return (Array.isArray(s.errors) ? s.errors : [])
      .filter((e) => e && typeof e.code === "string" && /^ERR-(js-)?\w+-\d+$/.test(e.code))
      .map((e) => ({ n: Number.isInteger(e.n) ? e.n : 0, code: e.code, type: /^[A-Za-z_]\w*$/.test(e.type || "") ? e.type : "", t: Number(e.t) || 0 }))
      .filter((e) => !(e.n > 0 && e.n <= ackedUpTo)); // 순번이 없는 오류는 숨기지 않음
  }

  // 신고에 넣을 코드: 예상 못 한 오류 먼저, 그다음 정해 둔 문제
  function allCodes() {
    return [...current.errors.map((e) => e.code), ...current.codes];
  }

  function errorRow(error, withAck) {
    const row = el("div", "alert-row bad");
    const mark = el("span", "alert-mark");
    mark.innerHTML = iconSvg("triangle-alert", 16);
    const title = el("b", "", t("alerts.codes.ERR.title"));
    title.append(" ", el("span", "alert-code", error.code));
    const meta = [error.type ? t("alerts.errorType", { type: error.type }) : "",
      error.t ? new Date(error.t).toLocaleString(document.documentElement.lang || undefined) : ""].filter(Boolean).join(" · ");
    row.append(mark, title, el("p", "", t("alerts.codes.ERR.body")));
    if (meta) row.append(el("p", "alert-meta", meta));
    if (withAck) {
      const ack = el("button", "alert-ack", t("alerts.ack"));
      ack.type = "button";
      ack.addEventListener("click", acknowledge);
      row.append(ack);
    }
    return row;
  }

  async function acknowledge() {
    // 누른 순간 보이던 오류까지만 (응답을 기다리는 사이 새로 생긴 오류는 남긴다)
    const upto = Math.max(0, ...current.errors.map((e) => e.n));
    try {
      const res = await fetch("/api/report/ack", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ upto }) });
      if (!res.ok) return;
    } catch (error) {
      return; // 서버가 잠깐 안 되면 다음에 다시 누르면 됨
    }
    ackedUpTo = Math.max(ackedUpTo, upto);
    draw({ alerts: current.codes, errors: current.errors.filter((e) => !(e.n > 0 && e.n <= upto)), dev: current.dev });
  }

  function alertRow(code) {
    const level = ALERT_LEVEL[code];
    const row = el("div", `alert-row ${level}`);
    const mark = el("span", "alert-mark");
    mark.innerHTML = iconSvg(level === "bad" ? "triangle-alert" : "circle-alert", 16);
    const title = el("b", "", t(`alerts.codes.${code}.title`));
    title.append(" ", el("span", "alert-code", code));
    row.append(mark, title, el("p", "", t(`alerts.codes.${code}.body`)));
    return row;
  }

  function devRow(count) {
    const row = el("div", "alert-row dev");
    const mark = el("span", "alert-mark");
    mark.innerHTML = iconSvg("languages", 16);
    const title = el("b", "", t("alerts.translationTitle", { count }));
    title.append(" ", el("span", "alert-dev-tag", t("alerts.devTag")));
    row.append(mark, title, el("p", "", t("alerts.translationBody")));
    return row;
  }

  function render() {
    const rows = [...current.errors.map((e, i) => errorRow(e, i === current.errors.length - 1)), ...current.codes.map(alertRow)];
    const devCount = current.dev?.translation_needed;
    if (Number.isInteger(devCount) && devCount > 0) rows.push(devRow(devCount));
    if (!current.codes.length && !current.errors.length) {
      const empty = el("div", "alerts-empty");
      const mark = el("span", "alert-mark");
      mark.innerHTML = iconSvg("circle-check", 22);
      empty.append(mark, el("p", "", t("alerts.empty")));
      rows.unshift(empty);
    }
    list.replaceChildren(...rows);
    get("alerts-help").hidden = !allCodes().length;
  }

  // drawTopbar 가 1초마다 부름 → 바뀌었을 때만 다시 그림
  function draw(s) {
    const codes = codesOf(s);
    const errors = errorsOf(s);
    const dev = s.dev && typeof s.dev === "object" ? s.dev : null;
    const key = JSON.stringify([codes, errors, dev?.translation_needed ?? null]);
    if (key === drawnKey) return;
    drawnKey = key;
    current = { codes, errors, dev };
    const count = codes.length + errors.length;
    const bad = errors.length || codes.some((code) => ALERT_LEVEL[code] === "bad");
    button.dataset.level = bad ? "bad" : count ? "warn" : "none";
    badge.hidden = !count;
    badge.textContent = count ? String(count) : "";
    const label = count ? t("alerts.countLabel", { count }) : t("alerts.title");
    button.setAttribute("aria-label", label);
    button.title = label;
    render();
  }

  function positionPopup() {
    const rect = button.getBoundingClientRect();
    const width = document.documentElement.clientWidth;
    const height = document.documentElement.clientHeight;
    const top = Math.min(rect.bottom + 8, height - 48);
    popup.style.left = `${Math.max(8, Math.min(rect.right - popup.offsetWidth, width - popup.offsetWidth - 8))}px`;
    popup.style.top = `${top}px`;
    popup.style.maxHeight = `${Math.max(32, height - top - 8)}px`;
  }

  function closePopup(returnFocus = false) {
    if (popup.hidden || isWindowClosing(popup)) return;
    button.setAttribute("aria-expanded", "false");
    const restoreFocus = returnFocus || popup.contains(document.activeElement);
    animateClose(popup, () => { popup.hidden = true; }, "popover");
    if (restoreFocus) button.focus();
  }

  function openPopup() {
    cancelWindowMotion(popup);
    popup.hidden = false;
    button.setAttribute("aria-expanded", "true");
    positionPopup();
    animateOpen(popup, "popover");
    popup.focus();
  }

  button.addEventListener("click", () => {
    if (!popup.hidden && !isWindowClosing(popup)) return closePopup(true);
    openPopup();
  });
  document.addEventListener("click", (event) => {
    if (!slot.contains(event.target)) closePopup();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !popup.hidden) {
      event.preventDefault();
      closePopup(true);
    }
  });
  document.addEventListener("focusin", (event) => {
    if (!popup.hidden && !slot.contains(event.target)) closePopup();
  });
  window.addEventListener("resize", () => { if (!popup.hidden) positionPopup(); });

  // ---------- 신고 버튼 4개: 링크 열기·복사·폴더 열기만 (자동으로 보내는 것 없음) ----------
  // 버전·코드만 넣는다. 로그 내용·계정·닉네임·폴더 경로는 넣지 않음 (게임 로그에 로그인 정보가 있음)
  async function reportInfo() {
    try {
      const res = await fetch("/api/report-info");
      if (res.ok) return await res.json();
    } catch (error) {
      // 서버가 잠깐 안 되면 버전만 비워 둠
    }
    return {};
  }

  // 위키 링크와 같은 방식(새 창 → 기본 브라우저)으로 연다
  function openExternal(url) {
    const link = el("a");
    link.href = url;
    link.target = "_blank";
    link.rel = "noopener";
    link.hidden = true;
    document.body.append(link);
    link.click();
    link.remove();
  }

  async function openGithub() {
    const info = await reportInfo();
    const codes = allCodes();
    const params = new URLSearchParams({ template: "bug_report.yml", title: `[Bug] ${codes.join(" ")}`.trim() }); // i18n-ok 이슈 제목 머리말 (양식과 같음)
    if (info.version) params.set("version", info.version);
    if (info.windows) params.set("windows", info.windows);
    if (info.game_version) params.set("game_version", info.game_version);
    if (codes.length) params.set("alert_codes", codes.join(", "));
    if (GITHUB_MODES[info.game_mode]) params.set("game_mode", GITHUB_MODES[info.game_mode]); // 모르면 비워 두고 사용자가 고름
    params.set("language", document.documentElement.lang === "ko" ? "한국어" : "English"); // i18n-ok 양식 선택지 이름
    openExternal(`${REPORT_GITHUB}?${params}`);
  }

  async function copyText(text) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch (error) {
      // 클립보드 권한이 없는 창: 옛 방식으로 한 번 더
      const area = el("textarea");
      area.value = text;
      area.setAttribute("readonly", "");
      area.style.position = "fixed";
      area.style.opacity = "0";
      document.body.append(area);
      area.select();
      let ok = false;
      try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
      area.remove();
      return ok;
    }
  }

  async function copyReport(flash) {
    const info = await reportInfo();
    const text = t("alerts.reportTemplate", {
      version: info.version || t("alerts.unknown"),
      game: info.game_version || t("alerts.unknown"),
      windows: info.windows || t("alerts.unknown"),
      codes: allCodes().length ? allCodes().join(", ") : t("alerts.noCodes"),
      mode: GITHUB_MODES[info.game_mode] ? t(`report.mode_${info.game_mode}`) : t("alerts.unknown"),
      recent: typeof info.recent === "string" ? info.recent.trim() : t("alerts.unknown"),
    });
    flash(t(await copyText(text) ? "alerts.copied" : "alerts.copyFailed"));
  }

  // [파일 위치 열기]: 탐색기에서 report.txt 를 골라 둔 채로 (끌어다 올리기 쉽게)
  async function openReportFolder(flash) {
    let ok = false;
    try {
      const res = await fetch("/api/report/open-folder", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
      ok = res.ok && (await res.json()).ok === true;
    } catch (error) {
      ok = false;
    }
    if (!ok) flash(t("alerts.openFailed"));
  }

  // 알림함과 설정 '정보·신고' 탭의 신고 버튼은 같은 동작 (data-report). 결과 글자는 누른 버튼에 2초 동안
  const reportActions = { discord: () => openExternal(REPORT_DISCORD), github: openGithub, copy: copyReport, file: openReportFolder };
  document.querySelectorAll("[data-report]").forEach((btn) => {
    const label = btn.textContent;
    let timer = null;
    const flash = (text) => {
      btn.textContent = text;
      clearTimeout(timer);
      timer = setTimeout(() => { btn.textContent = label; }, 2000);
    };
    btn.addEventListener("click", () => reportActions[btn.dataset.report](flash));
  });

  return { draw, codes: allCodes };
})();

function drawAlerts(state) { alertsBox.draw(state); }
