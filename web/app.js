let mouseState = null;
let selectedFile = null;
let selectedPollRate = 1000;
let toastTimer = null;

const $ = (id) => document.getElementById(id);

const ICON_RESET = `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><polyline points="1 4 1 10 7 10"/><path d="M3.51 15a9 9 0 1 0 2.13-9.36L1 10"/></svg>`;
const ICON_LOCK = `<svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/></svg>`;
const ICON_CLOSE = `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>`;

function cleanLabel(s) {
  return String(s || "").replace(/[⚡🔒]/g, "").trim();
}

function toast(msg, isErr = false) {
  const el = $("toast");
  el.textContent = cleanLabel(msg);
  el.className = "toast" + (isErr ? " err" : "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add("hidden"), 3000);
}

async function api(url, opts = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

// Tabs
document.querySelectorAll(".nav-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".nav-btn").forEach((b) => b.classList.remove("active"));
    document.querySelectorAll(".tab").forEach((t) => t.classList.remove("active"));
    btn.classList.add("active");
    $(`tab-${btn.dataset.tab}`).classList.add("active");
    if ((btn.dataset.tab === "mouse" || btn.dataset.tab === "buttons") && !mouseState) {
      loadMouse();
    }
  });
});

// Status polling
async function pollStatus() {
  try {
    const s = await api("/api/status");
    const dot = $("connDot");
    if (s.connected) {
      dot.className = "led ok";
      $("connText").textContent = s.device?.is_receiver ? "2.4G 8K" : "WIRED";
    } else {
      dot.className = "led err";
      $("connText").textContent = "OFFLINE";
    }
    if (s.battery_percent !== null && s.battery_percent !== undefined) {
      $("batVal").textContent = `${s.battery_percent}%`;
    }
    if (s.sleeping !== null && s.sleeping !== undefined) {
      $("sleepVal").textContent = s.sleeping ? "SLEEP" : "ACTIVE";
    }

    // Upload progress
    const u = s.upload;
    if (u.active) {
      $("uploadProgWrap").classList.remove("hidden");
      $("btnCancelUpload").classList.remove("hidden");
      $("uploadProgFill").style.width = `${u.percent}%`;
      $("uploadProgText").textContent = `${u.kind.toUpperCase()} · ${u.percent}% (${u.sent}/${u.total})`;
    } else {
      $("btnCancelUpload").classList.add("hidden");
      if (u.total > 0 && u.sent === u.total && !u.error) {
        $("uploadProgFill").style.width = "100%";
        $("uploadProgText").textContent = `DONE · ${u.total} PACKETS`;
      } else if (u.error) {
        $("uploadProgText").textContent = `ERR · ${u.error}`;
      }
    }

    // Live status
    const lv = s.live;
    if (lv.running) {
      $("liveStats").textContent = `${lv.mode} · ${lv.fps} FPS · ${lv.frames_sent} frames` + (lv.last_error ? ` · ${lv.last_error}` : "");
      $("mirrorStats").textContent = `FPS: ${lv.fps} · Кадров: ${lv.frames_sent}` + (lv.last_error ? ` · ${lv.last_error}` : "");
      const ts = Date.now();
      $("livePreview").src = `/api/dock/live/preview.png?t=${ts}`;
      $("mirrorPreview").src = `/api/dock/live/preview.png?t=${ts}`;
    } else {
      $("liveStats").textContent = "Режим: остановлен" + (lv.last_error ? ` · ${lv.last_error}` : "");
    }

    if (s.agy) {
      $("chkAgySync").checked = !!s.agy.enabled;
      if (document.activeElement !== $("agyAutoRestore")) {
        $("agyAutoRestore").value = String(s.agy.auto_restore_sec ?? 30);
      }
      const last = s.agy.last_state ? `${s.agy.last_state} (${s.agy.last_time})` : "—";
      const saved = s.agy.has_saved_media
        ? `${s.agy.saved_filename} (${s.agy.saved_frame_count}f)`
        : "нет сохранённого медиа";
      $("agyStats").textContent = `Последнее: ${last} · Фон: ${saved}` + (s.agy.last_error ? ` · ${s.agy.last_error}` : "");
    }

    if (s.autoclicker) {
      const ac = s.autoclicker;
      $("fireStatus").textContent = ac.enabled
        ? `ACTIVE · Slot #${ac.slot} · ${ac.cps} CPS · ${ac.clicks_sent} clicks` + (ac.last_error ? ` · ${ac.last_error}` : "")
        : "Статус: выключен" + (ac.last_error ? ` · ${ac.last_error}` : "");
    }
  } catch (e) {
    $("connDot").className = "led err";
    $("connText").textContent = "NO SERVER";
  }
}

setInterval(pollStatus, 1000);
pollStatus();

// Sync time
$("btnSyncTime").addEventListener("click", async () => {
  try {
    await api("/api/dock/sync-time", { method: "POST", body: "{}" });
    toast("Время на док-станции синхронизировано");
  } catch (e) {
    toast(e.message, true);
  }
});

// Mouse tab
function renderPollRates(rates, current) {
  selectedPollRate = current;
  const wrap = $("pollRateGroup");
  wrap.innerHTML = "";
  rates.forEach((hz) => {
    const b = document.createElement("button");
    b.className = "pill" + (hz === current ? " active" : "");
    b.textContent = hz >= 1000 ? `${hz / 1000}K` : `${hz}`;
    b.onclick = () => {
      selectedPollRate = hz;
      wrap.querySelectorAll(".pill").forEach((p) => p.classList.remove("active"));
      b.classList.add("active");
    };
    wrap.appendChild(b);
  });
}

function renderDpiList(opt1) {
  const wrap = $("dpiList");
  wrap.innerHTML = "";
  const stages = opt1.stages || [];
  stages.forEach((st, idx) => {
    const row = document.createElement("div");
    row.className = "dpi-row" + (idx === opt1.current_stage ? " active" : "");

    const radio = document.createElement("input");
    radio.type = "radio";
    radio.name = "curDpi";
    radio.checked = idx === opt1.current_stage;
    radio.onchange = () => {
      opt1.current_stage = idx;
      renderDpiList(opt1);
    };

    const range = document.createElement("input");
    range.type = "range";
    range.min = 50;
    range.max = 30000;
    range.step = 50;
    range.value = st.dpi_x;

    const num = document.createElement("input");
    num.type = "number";
    num.min = 50;
    num.max = 30000;
    num.step = 50;
    num.value = st.dpi_x;

    range.oninput = () => {
      num.value = range.value;
      st.dpi_x = +range.value;
      st.dpi_y = +range.value;
    };
    num.onchange = () => {
      range.value = num.value;
      st.dpi_x = +num.value;
      st.dpi_y = +num.value;
    };

    const col = document.createElement("input");
    col.type = "color";
    col.className = "dpi-color";
    col.value = st.color || "#FF5500";
    col.oninput = () => { st.color = col.value; };

    const del = document.createElement("button");
    del.className = "btn btn-danger btn-sm";
    del.style.padding = "5px";
    del.innerHTML = ICON_CLOSE;
    del.disabled = stages.length <= 1;
    del.onclick = () => {
      stages.splice(idx, 1);
      if (opt1.current_stage >= stages.length) opt1.current_stage = stages.length - 1;
      renderDpiList(opt1);
    };

    row.append(radio, range, num, col, del);
    wrap.appendChild(row);
  });
}

// Button helpers
function isLeftClick(action) {
  return action && action.type === "mouse" && Number(action.code) === 0xF0;
}

function setSlotHover(slot, on) {
  document.querySelectorAll(`.mouse-zone[data-slot="${slot}"]`).forEach((z) => {
    z.classList.toggle("is-hover", on);
  });
  document.querySelectorAll(`.btn-slot-row[data-slot="${slot}"]`).forEach((r) => {
    r.classList.toggle("is-hover", on);
  });
}

function bindSchematicZones() {
  document.querySelectorAll(".mouse-zone[data-slot]").forEach((zone) => {
    const slot = Number(zone.dataset.slot);
    zone.onmouseenter = () => setSlotHover(slot, true);
    zone.onmouseleave = () => setSlotHover(slot, false);
    zone.onclick = () => {
      const row = document.querySelector(`.btn-slot-row[data-slot="${slot}"]`);
      if (row) {
        row.scrollIntoView({ behavior: "smooth", block: "nearest" });
        setSlotHover(slot, true);
        setTimeout(() => setSlotHover(slot, false), 900);
      }
      if ([0, 1, 2, 3, 4, 5].includes(slot)) {
        $("fireSlot").value = String(slot);
      }
    };
  });
}
bindSchematicZones();

function getAutoclickerParams() {
  return {
    target_code: Number($("fireTarget").value) || 0xF0,
    cps: Math.max(1, Math.min(500, Number($("fireCps").value) || 100)),
    mode: Number($("fireMode").value) || 2,
    engine: "linux",
  };
}

function updateFireLabels() {
  const cps = Math.max(1, Math.min(500, Number($("fireCps").value) || 100));
  $("fireCpsLbl").textContent = `${cps} КПС`;
  document.querySelectorAll("#firePresets [data-fire-cps]").forEach((p) => {
    p.classList.toggle("active", Number(p.dataset.fireCps) === cps);
  });
}

function bindAnyMouseTrigger(btn, handler) {
  const stopAndRun = (e) => {
    e.preventDefault();
    e.stopPropagation();
    handler();
  };
  btn.addEventListener("mousedown", stopAndRun);
  btn.addEventListener("auxclick", (e) => { e.preventDefault(); e.stopPropagation(); });
  btn.addEventListener("contextmenu", (e) => { e.preventDefault(); e.stopPropagation(); });
  btn.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      e.stopPropagation();
      handler();
    }
  });
}

function checkLmbGuard(slot, nextAction) {
  if (!mouseState || isLeftClick(nextAction)) return true;
  const buttons = mouseState.buttons || [];
  const hasOtherLmb = buttons.some((b) => b.slot !== slot && isLeftClick(b.action));
  if (!hasOtherLmb) {
    toast("Защита: нельзя убрать последнюю ЛКМ. Сначала назначь ЛКМ на другую кнопку.", true);
    return false;
  }
  return true;
}

async function applyButtonAction(slot, label, action) {
  if (!checkLmbGuard(slot, action)) return;
  try {
    await api("/api/mouse/button", {
      method: "POST",
      body: JSON.stringify({ slot, action }),
    });
    toast(`${label} обновлён`);
    loadMouse();
  } catch (e) {
    toast(e.message, true);
  }
}

async function applyAutoclicker(slot, label) {
  const params = getAutoclickerParams();
  const fakeAction = { type: "key", modifier: 0, key: 0x73 };
  if (!checkLmbGuard(slot, fakeAction)) return;
  try {
    await api("/api/mouse/autoclicker", {
      method: "POST",
      body: JSON.stringify({ slot, ...params }),
    });
    toast(`${label} → Автокликер (${params.cps} КПС)`);
    loadMouse();
  } catch (e) {
    toast(e.message, true);
  }
}

async function resetSingleButton(slot, label) {
  try {
    await api("/api/mouse/button/reset", {
      method: "POST",
      body: JSON.stringify({ slot }),
    });
    toast(`${label} сброшена по умолчанию`);
    loadMouse();
  } catch (e) {
    toast(e.message, true);
  }
}

async function resetAllButtons() {
  try {
    await api("/api/mouse/button/reset", {
      method: "POST",
      body: JSON.stringify({ all: true }),
    });
    toast("Все кнопки сброшены по умолчанию");
    loadMouse();
  } catch (e) {
    toast(e.message, true);
  }
}

function renderButtons(buttons, meta) {
  const wrap = $("buttonsList");
  wrap.innerHTML = "";
  const lmbCount = buttons.filter((b) => isLeftClick(b.action)).length;

  document.querySelectorAll(".mouse-zone").forEach((z) => z.classList.remove("is-locked"));

  buttons.forEach((b) => {
    const isSoleLmb = lmbCount === 1 && isLeftClick(b.action);
    if (isSoleLmb) {
      document.querySelectorAll(`.mouse-zone[data-slot="${b.slot}"]`).forEach((z) => z.classList.add("is-locked"));
    }

    const presets = [
      { label: "ЛКМ", action: { type: "mouse", code: 0xF0, param: 0 } },
      { label: "ПКМ", action: { type: "mouse", code: 0xF1, param: 0 } },
      { label: "СКМ", action: { type: "mouse", code: 0xF2, param: 0 } },
      { label: "Назад", action: { type: "mouse", code: 0xF3, param: 0 } },
      { label: "Вперёд", action: { type: "mouse", code: 0xF4, param: 0 } },
      { label: "Колесо ↑", action: { type: "wheel", direction: "up" } },
      { label: "Колесо ↓", action: { type: "wheel", direction: "down" } },
      { label: "Автокликер (из панели справа)", action: null, isFire: true },
      { label: "DPI Loop", action: { type: "dpi", op: 0 } },
      { label: "DPI +", action: { type: "dpi", op: 1 } },
      { label: "DPI -", action: { type: "dpi", op: 2 } },
      { label: "Sniper", action: { type: "dpi", op: 4 } },
      ...meta.media_codes.map((m) => ({ label: `Медиа: ${m.label}`, action: { type: "media", code: m.code } })),
      { label: "Макрос #1", action: { type: "macro", mode: 0, index: 0 } },
      { label: "Макрос #2", action: { type: "macro", mode: 0, index: 1 } },
      { label: "Отключено", action: { type: "disabled" } },
    ];

    const row = document.createElement("div");
    row.className = "btn-slot-row" + (isSoleLmb ? " lmb-locked" : "");
    row.dataset.slot = String(b.slot);
    row.onmouseenter = () => setSlotHover(b.slot, true);
    row.onmouseleave = () => setSlotHover(b.slot, false);

    const lbl = document.createElement("div");
    lbl.className = "slot-lbl";
    const lockHtml = isSoleLmb ? `<span class="lmb-badge" title="Защищена: последняя ЛКМ">${ICON_LOCK}</span>` : "";
    lbl.innerHTML = `${b.label}${lockHtml}<div class="slot-cur">${cleanLabel(b.action.label)}</div>`;

    const sel = document.createElement("select");
    presets.forEach((p, i) => {
      const o = document.createElement("option");
      o.value = String(i);
      o.textContent = p.label;
      if ((p.isFire && (b.action.type === "fire" || (b.action.type === "key" && b.action.key === 0x73) || (b.action.type === "macro" && b.action.index === 15))) || p.label === cleanLabel(b.action.label)) {
        o.selected = true;
      }
      sel.appendChild(o);
    });

    const save = document.createElement("button");
    save.className = "btn btn-secondary btn-sm";
    save.textContent = "OK";
    save.onclick = async () => {
      const chosen = presets[+sel.value];
      if (chosen.isFire) {
        await applyAutoclicker(b.slot, b.label);
      } else {
        await applyButtonAction(b.slot, b.label, chosen.action);
      }
    };

    const resetBtn = document.createElement("button");
    resetBtn.className = "btn btn-secondary btn-sm any-btn-reset";
    resetBtn.innerHTML = ICON_RESET;
    resetBtn.title = "Сбросить по умолчанию (нажми любую кнопку мыши)";
    bindAnyMouseTrigger(resetBtn, () => resetSingleButton(b.slot, b.label));

    row.append(lbl, sel, save, resetBtn);
    wrap.appendChild(row);
  });
}

document.querySelectorAll("#firePresets [data-fire-cps]").forEach((btn) => {
  btn.onclick = () => {
    $("fireCps").value = btn.dataset.fireCps;
    updateFireLabels();
  };
});

$("fireCps").oninput = updateFireLabels;
updateFireLabels();

$("btnAssignFire").onclick = async () => {
  const slot = Number($("fireSlot").value);
  const meta = (mouseState?.buttons || []).find((b) => b.slot === slot);
  await applyAutoclicker(slot, meta ? meta.label : `Слот #${slot}`);
};

$("btnStopFire").onclick = async () => {
  try {
    await api("/api/mouse/autoclicker/stop", {
      method: "POST",
      body: JSON.stringify({ reset_slot: true }),
    });
    toast("Автокликер выключен");
    loadMouse();
  } catch (e) {
    toast(e.message, true);
  }
};

bindAnyMouseTrigger($("btnResetAllButtons"), resetAllButtons);

async function loadMouse() {
  try {
    mouseState = await api("/api/mouse");
    const o0 = mouseState.option0;
    $("profileSelect").value = String(o0.profile);
    renderPollRates(mouseState.meta.poll_rates, o0.poll_rate);
    $("debounceRange").value = o0.debounce_ms;
    $("debounceLbl").textContent = o0.debounce_ms;
    $("lodSelect").value = String(o0.lift_cutoff);
    $("sleepInput").value = o0.sleep_secs;
    $("chkRipple").checked = o0.ripple_correction;
    $("chkAngle").checked = o0.angle_snap;
    $("chkPowerSave").checked = o0.power_save;
    renderDpiList(mouseState.option1);
    renderButtons(mouseState.buttons, mouseState.meta);
  } catch (e) {
    toast(e.message, true);
  }
}

$("debounceRange").oninput = () => ($("debounceLbl").textContent = $("debounceRange").value);
$("btnRefreshMouse").onclick = loadMouse;

$("btnAddStage").onclick = () => {
  if (!mouseState) return;
  const st = mouseState.option1.stages;
  if (st.length >= 8) return toast("Максимум 8 ступеней DPI", true);
  st.push({ index: st.length, dpi_x: 1600, dpi_y: 1600, color: "#FF5500" });
  renderDpiList(mouseState.option1);
};

$("btnSaveOpt0").onclick = async () => {
  try {
    await api("/api/mouse/option0", {
      method: "POST",
      body: JSON.stringify({
        profile: +$("profileSelect").value,
        poll_rate: selectedPollRate,
        debounce_ms: +$("debounceRange").value,
        lift_cutoff: +$("lodSelect").value,
        sleep_secs: +$("sleepInput").value,
        ripple_correction: $("chkRipple").checked,
        angle_snap: $("chkAngle").checked,
        power_save: $("chkPowerSave").checked,
      }),
    });
    toast("Настройки сенсора сохранены");
  } catch (e) {
    toast(e.message, true);
  }
};

$("btnSaveDpi").onclick = async () => {
  if (!mouseState) return;
  try {
    await api("/api/mouse/dpi", {
      method: "POST",
      body: JSON.stringify({
        profile: +$("profileSelect").value,
        current_stage: mouseState.option1.current_stage,
        stages: mouseState.option1.stages,
      }),
    });
    toast("DPI сохранены в память мыши");
  } catch (e) {
    toast(e.message, true);
  }
};

$("btnUploadMacro").onclick = async () => {
  try {
    const lines = $("macroText").value.split("\n").map((l) => l.trim()).filter(Boolean);
    const events = lines.map((line) => {
      const [key, dir = "down", ms = "30"] = line.split(/\s+/);
      return { key, down: dir.toLowerCase() !== "up", delay_ms: +ms || 20 };
    });
    await api("/api/mouse/macro", {
      method: "POST",
      body: JSON.stringify({
        index: +$("macroIndex").value,
        repeat_count: +$("macroRepeat").value,
        events,
      }),
    });
    toast("Макрос записан в мышь");
  } catch (e) {
    toast(e.message, true);
  }
};

// Media tab
$("briRange").oninput = () => ($("briLbl").textContent = $("briRange").value);
$("conRange").oninput = () => ($("conLbl").textContent = $("conRange").value);

$("mediaFile").onchange = (e) => {
  selectedFile = e.target.files[0] || null;
  $("fileInfo").textContent = selectedFile ? `${selectedFile.name} (${(selectedFile.size / 1024 / 1024).toFixed(2)} MB)` : "";
};

const dz = $("dropZone");
dz.ondragover = (e) => { e.preventDefault(); dz.classList.add("drag"); };
dz.ondragleave = () => dz.classList.remove("drag");
dz.ondrop = (e) => {
  e.preventDefault();
  dz.classList.remove("drag");
  if (e.dataTransfer.files[0]) {
    selectedFile = e.dataTransfer.files[0];
    $("fileInfo").textContent = `${selectedFile.name} (${(selectedFile.size / 1024 / 1024).toFixed(2)} MB)`;
  }
};

$("btnUploadMedia").onclick = async () => {
  if (!selectedFile) return toast("Сначала выбери фото, GIF или видео", true);
  try {
    const dataUrl = await new Promise((resolve, reject) => {
      const r = new FileReader();
      r.onload = () => resolve(r.result);
      r.onerror = reject;
      r.readAsDataURL(selectedFile);
    });
    $("uploadProgWrap").classList.remove("hidden");
    $("uploadProgText").textContent = "CONVERSION…";
    const resp = await api("/api/dock/upload-media", {
      method: "POST",
      body: JSON.stringify({
        filename: selectedFile.name,
        data_base64: dataUrl,
        fit_mode: $("fitMode").value,
        layer: +$("dockLayer").value,
        rotation: +$("rotSelect").value,
        delay_ms: +$("gifDelay").value || null,
        brightness: +$("briRange").value,
        contrast: +$("conRange").value,
        start_sec: +$("vidStart").value,
        duration_sec: +$("vidDur").value,
        fps: +$("vidFps").value,
      }),
    });
    if (resp.preview_data_url) $("mediaPreview").src = resp.preview_data_url;
    toast(`Старт загрузки: ${resp.kind}, кадров: ${resp.frame_count}`);
  } catch (e) {
    toast(e.message, true);
  }
};

$("btnCancelUpload").onclick = async () => {
  await api("/api/dock/cancel", { method: "POST", body: "{}" });
  toast("Отмена загрузки");
};

// Widgets & Scripts
document.querySelectorAll("[data-widget]").forEach((btn) => {
  btn.onclick = async () => {
    try {
      await api("/api/dock/live/start", {
        method: "POST",
        body: JSON.stringify({ mode: btn.dataset.widget, config: { interval_sec: 5, layer: 0 } }),
      });
      toast(`Запущен виджет: ${btn.dataset.widget}`);
    } catch (e) {
      toast(e.message, true);
    }
  };
});

$("btnStartBanner").onclick = async () => {
  try {
    await api("/api/dock/live/start", {
      method: "POST",
      body: JSON.stringify({
        mode: "text",
        config: { title: $("bannerTitle").value, text: $("bannerText").value, layer: 0, loop: false },
      }),
    });
    toast("Баннер отправлен на док");
  } catch (e) {
    toast(e.message, true);
  }
};

const scriptPresets = {
  date: { mode: "text", cmd: `date "+%H:%M:%S"\necho ""\nuptime -p | sed 's/up //'` },
  json: {
    mode: "text",
    cmd: `python3 -c "import json,psutil,datetime; print(json.dumps({'title': datetime.datetime.now().strftime('%H:%M:%S'), 'bars':[{'label':'CPU','value':psutil.cpu_percent(0.1),'color':'#FF5500'},{'label':'RAM','value':psutil.virtual_memory().percent,'color':'#10B981'}]}))"`,
  },
  pyimg: {
    mode: "image",
    cmd: `python3 -c "import os,datetime; from PIL import Image,ImageDraw; im=Image.new('RGB',(128,128),(13,14,17)); d=ImageDraw.Draw(im); d.rectangle((8,8,120,120),outline=(255,85,0),width=3); d.text((34,56),datetime.datetime.now().strftime('%H:%M:%S'),fill=(244,244,246)); im.save(os.environ['AJAZZ_OUT_IMG'])"`,
  },
};

document.querySelectorAll("[data-preset]").forEach((btn) => {
  btn.onclick = () => {
    const p = scriptPresets[btn.dataset.preset];
    $("scriptMode").value = p.mode;
    $("scriptCmd").value = p.cmd;
  };
});

$("btnStartScript").onclick = async () => {
  try {
    await api("/api/dock/live/start", {
      method: "POST",
      body: JSON.stringify({
        mode: "script",
        config: {
          script_mode: $("scriptMode").value,
          command: $("scriptCmd").value,
          interval_sec: +$("scriptInterval").value,
          layer: 0,
        },
      }),
    });
    toast("Скрипт запущен");
  } catch (e) {
    toast(e.message, true);
  }
};

$("btnStopLive").onclick = async () => {
  await api("/api/dock/live/stop", { method: "POST", body: "{}" });
  toast("Поток остановлен");
};

// Antigravity dock sync
$("chkAgySync").onchange = async () => {
  try {
    await api("/api/dock/agy-config", {
      method: "POST",
      body: JSON.stringify({ enabled: $("chkAgySync").checked }),
    });
    toast($("chkAgySync").checked ? "Синк с Antigravity включён" : "Синк с Antigravity выключен");
  } catch (e) {
    toast(e.message, true);
  }
};

$("agyAutoRestore").onchange = async () => {
  try {
    await api("/api/dock/agy-config", {
      method: "POST",
      body: JSON.stringify({ auto_restore_sec: Number($("agyAutoRestore").value) }),
    });
    toast("Настройка авто-возврата сохранена");
  } catch (e) {
    toast(e.message, true);
  }
};

$("btnAgyRestore").onclick = async () => {
  try {
    await api("/api/dock/agy-event", {
      method: "POST",
      body: JSON.stringify({ state: "restore", force: true }),
    });
    toast("Возврат пользовательской картинки");
    setTimeout(() => {
      $("livePreview").src = `/api/dock/live/preview.png?t=${Date.now()}`;
    }, 300);
  } catch (e) {
    toast(e.message, true);
  }
};

document.querySelectorAll("[data-agy-test]").forEach((btn) => {
  btn.onclick = async () => {
    try {
      await api("/api/dock/agy-event", {
        method: "POST",
        body: JSON.stringify({ state: btn.dataset.agyTest, force: true }),
      });
      toast(`Отправлен статус: ${btn.textContent.trim()}`);
      setTimeout(() => {
        $("livePreview").src = `/api/dock/live/preview.png?t=${Date.now()}`;
      }, 250);
    } catch (e) {
      toast(e.message, true);
    }
  };
});

// Mirror tab
$("btnStartMirror").onclick = async () => {
  try {
    const w = +$("regW").value, h = +$("regH").value;
    const region = w > 0 && h > 0 ? { x: +$("regX").value, y: +$("regY").value, w, h } : null;
    await api("/api/dock/live/start", {
      method: "POST",
      body: JSON.stringify({
        mode: "screen_mirror",
        config: {
          fit_mode: $("mirrorFit").value,
          interval_sec: +$("mirrorInterval").value,
          region,
          layer: 0,
          chunk_delay_ms: 1.0,
        },
      }),
    });
    toast("3-й монитор запущен");
  } catch (e) {
    toast(e.message, true);
  }
};

$("btnStopMirror").onclick = async () => {
  await api("/api/dock/live/stop", { method: "POST", body: "{}" });
  toast("3-й монитор остановлен");
};

loadMouse();
