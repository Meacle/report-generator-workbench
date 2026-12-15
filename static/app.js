/* SGS Report Generator Workbench V2 — Multi-Standard + AI Import Vue 3 App (100% Offline Ready) */
(() => {
  const { createApp, ref, computed, reactive, onMounted } = Vue;

  createApp({
    setup() {
      const theme = ref(localStorage.getItem("sgs_rw_theme") || "dark");
      const sidebarOpen = ref(true);

      const standards = ref([]);
      const schemaCache = reactive({});
      const selectedStandardId = ref("cfr_1512");
      const schema = ref(null);

      // Multi-standard queue for the current report
      const standardsData = ref([]);
      const activeStdIndex = ref(0);
      const addStandardPick = ref("");
      const pageBreakBetween = ref(false);
      const dragFromIdx = ref(-1);
      const dragOverIdx = ref(-1);

      const historyList = ref([]);
      const historySearch = ref("");
      const currentReport = ref(null);

      const reportNo = ref("");
      const sampleModel = ref("");
      const sectionNo = ref("1");
      const sample = ref(null);
      const clauseResults = ref({});

      const preview = reactive({
        section_heading: "1. Requirements For Bicycles (16 CFR 1512)",
        header_position: "before_title",
        description_lines: [],
        note_items: [],
        note_paragraphs: [],
      });
      const suggestedBikeType = ref(null);

      // Visual micro-feedback states
      const flashedPreviewLines = ref(new Set());
      const flashedNoteLines = ref(new Set());
      const flashedClauseKeys = ref(new Set());
      const toasts = ref([]);

      // Clause matrix filters
      const clauseFilter = ref("all");
      const clauseSearch = ref("");

      // Save & export states
      const saveState = ref("idle");
      const lastSavedAt = ref("");
      const exporting = ref(false);

      // API Settings Modal state
      const apiModalOpen = ref(false);
      const apiPresets = ref([]);
      const apiForm = reactive({ id: null, name: "", base_url: "", api_key: "", model: "", is_active: true });
      const apiModelList = ref([]);
      const apiModelSearch = ref("");
      const apiLoadingModels = ref(false);
      const apiTesting = ref(false);

      // Standards Library & 4-Step AI Import Wizard Modal state
      const stdModalOpen = ref(false);
      const stdModalTab = ref("library");
      const editingSchema = ref(null);
      const editingSchemaNotice = ref("");

      const wizard = reactive({
        step: 1,
        scanning: false,
        sessionId: "",
        refFilename: "",
        blocks: [],
        useLlm: true,
        progressText: "",
        progressPct: 0,
        generated: [],
        reviewIdx: 0,
      });

      let autosaveTimer = null;
      let previewTimer = null;
      let pendingLinkage = false;
      let historySearchTimer = null;
      let toastSeq = 0;

      function applyTheme(nextTheme) {
        theme.value = nextTheme;
        document.documentElement.setAttribute("data-theme", nextTheme);
        localStorage.setItem("sgs_rw_theme", nextTheme);
      }

      function toggleTheme() {
        applyTheme(theme.value === "dark" ? "light" : "dark");
      }

      function pushToast(message, kind = "success") {
        const id = ++toastSeq;
        toasts.value.push({ id, message, kind });
        setTimeout(() => {
          toasts.value = toasts.value.filter((t) => t.id !== id);
        }, 3000);
      }

      function formatShortTime(isoStr) {
        if (!isoStr) return "";
        const d = new Date(isoStr);
        if (Number.isNaN(d.getTime())) return isoStr.slice(5, 16);
        const mm = String(d.getMonth() + 1).padStart(2, "0");
        const dd = String(d.getDate()).padStart(2, "0");
        const hh = String(d.getHours()).padStart(2, "0");
        const mi = String(d.getMinutes()).padStart(2, "0");
        return `${mm}-${dd} ${hh}:${mi}`;
      }

      function flashSet(targetRef, keys, duration = 780) {
        if (!keys || keys.length === 0) return;
        const next = new Set(targetRef.value);
        keys.forEach((k) => next.add(k));
        targetRef.value = next;
        setTimeout(() => {
          const cleared = new Set(targetRef.value);
          keys.forEach((k) => cleared.delete(k));
          targetRef.value = cleared;
        }, duration);
      }

      async function apiFetch(url, options = {}) {
        const isFormData = options.body instanceof FormData;
        const headers = isFormData
          ? { ...(options.headers || {}) }
          : { "Content-Type": "application/json", ...(options.headers || {}) };
        const res = await fetch(url, { ...options, headers });
        if (!res.ok) {
          let msg = `请求失败 (${res.status})`;
          try {
            const err = await res.json();
            if (err && err.detail) msg = err.detail;
          } catch (_) {}
          throw new Error(msg);
        }
        return res;
      }

      async function ensureSchemaLoaded(stdId, forceReload = false) {
        if (!forceReload && schemaCache[stdId]) return schemaCache[stdId];
        const res = await apiFetch(`/api/standards/${stdId}`);
        const data = await res.json();
        schemaCache[stdId] = data;
        return data;
      }

      async function fetchStandards() {
        const res = await apiFetch("/api/standards");
        standards.value = await res.json();
      }

      function getStandardDisplayName(stdId) {
        const found = standards.value.find((s) => s.schema_id === stdId);
        return found ? found.name : stdId;
      }

      function normalizeEntryState(entry, sch) {
        const s = JSON.parse(JSON.stringify(entry.sample || sch.default_sample || {}));
        if (!s.artwork || typeof s.artwork !== "object") {
          const legacyArt = Boolean(s.artwork_only);
          if (sch.artwork_options && sch.artwork_options.length) {
            s.artwork = {};
            sch.artwork_options.forEach((o) => (s.artwork[o.key] = legacyArt));
          } else {
            s.artwork = { instructions: legacyArt, labels: legacyArt, package: legacyArt };
          }
        }
        const cr = JSON.parse(JSON.stringify(entry.clause_results || {}));
        for (const [, v] of Object.entries(cr)) {
          if (v && typeof v === "object") {
            if (v.result === "See Note") {
              v.result = "";
              v.see_note = true;
            } else if (v.see_note === undefined) {
              v.see_note = false;
            }
          }
        }
        return { standard_id: entry.standard_id, sample: s, clause_results: cr };
      }

      function commitActiveEntryToQueue() {
        if (standardsData.value[activeStdIndex.value] && sample.value) {
          standardsData.value[activeStdIndex.value] = {
            standard_id: selectedStandardId.value,
            sample: JSON.parse(JSON.stringify(sample.value)),
            clause_results: JSON.parse(JSON.stringify(clauseResults.value)),
          };
        }
      }

      async function loadActiveTab(idx) {
        if (idx < 0 || idx >= standardsData.value.length) return;
        activeStdIndex.value = idx;
        const entry = standardsData.value[idx];
        const sch = await ensureSchemaLoaded(entry.standard_id);
        const norm = normalizeEntryState(entry, sch);
        standardsData.value[idx] = norm;
        selectedStandardId.value = norm.standard_id;
        schema.value = sch;
        sample.value = norm.sample;
        clauseResults.value = norm.clause_results;
        clauseFilter.value = "all";
        clauseSearch.value = "";
        await refreshPreview(false, false);
      }

      async function switchActiveStandard(idx) {
        if (idx === activeStdIndex.value) return;
        commitActiveEntryToQueue();
        await loadActiveTab(idx);
      }

      async function addStandardToQueue() {
        const sid = addStandardPick.value;
        addStandardPick.value = "";
        if (!sid) return;
        commitActiveEntryToQueue();
        try {
          const sch = await ensureSchemaLoaded(sid);
          const defSample = JSON.parse(JSON.stringify(sch.default_sample || {}));
          const pvRes = await apiFetch("/api/preview", {
            method: "POST",
            body: JSON.stringify({ standard_id: sid, section_no: String(standardsData.value.length + 1), sample: defSample }),
          });
          const pv = await pvRes.json();
          const clauses = {};
          for (const [k, info] of Object.entries(pv.linkage || {})) {
            clauses[k] = {
              result: info.result,
              see_note: Boolean(info.see_note),
              note_ref: info.note_ref ?? null,
              auto: info.auto,
              linked: info.linked,
              reason: info.reason,
              confirmed: !info.auto,
            };
          }
          standardsData.value.push({ standard_id: sid, sample: defSample, clause_results: clauses });
          await loadActiveTab(standardsData.value.length - 1);
          scheduleAutosave();
          pushToast(`已添加组合标准：${sch.name}`, "info");
        } catch (err) {
          pushToast(err.message, "error");
        }
      }

      async function removeStandardFromQueue(idx) {
        if (standardsData.value.length <= 1) return;
        commitActiveEntryToQueue();
        standardsData.value.splice(idx, 1);
        const nextIdx = Math.min(activeStdIndex.value, standardsData.value.length - 1);
        await loadActiveTab(nextIdx);
        scheduleAutosave();
        pushToast("已从当前报告移除该标准", "info");
      }

      function onPillDragStart(idx) {
        commitActiveEntryToQueue();
        dragFromIdx.value = idx;
      }

      async function onPillDrop(targetIdx) {
        const fromIdx = dragFromIdx.value;
        dragFromIdx.value = -1;
        dragOverIdx.value = -1;
        if (fromIdx < 0 || fromIdx === targetIdx) return;
        const list = [...standardsData.value];
        const [moved] = list.splice(fromIdx, 1);
        list.splice(targetIdx, 0, moved);
        standardsData.value = list;
        await loadActiveTab(targetIdx);
        scheduleAutosave();
        pushToast("已调整标准导出顺序", "info");
      }

      async function syncCommonParams() {
        if (standardsData.value.length < 2 || !schema.value || !sample.value) return;
        commitActiveEntryToQueue();
        const srcFields = schema.value.header_fields || [];
        const sharedValues = {};
        srcFields.forEach((f) => {
          const sk = f.shared_key || f.key;
          if (sample.value[f.key] !== undefined) {
            sharedValues[sk] = sample.value[f.key];
          }
        });
        let syncedCount = 0;
        for (let i = 0; i < standardsData.value.length; i++) {
          if (i === activeStdIndex.value) continue;
          const entry = standardsData.value[i];
          const targetSch = await ensureSchemaLoaded(entry.standard_id);
          let touched = false;
          (targetSch.header_fields || []).forEach((tf) => {
            const sk = tf.shared_key || tf.key;
            if (sharedValues[sk] !== undefined) {
              entry.sample[tf.key] = sharedValues[sk];
              touched = true;
            }
          });
          if (touched) syncedCount += 1;
        }
        scheduleAutosave();
        pushToast(`已将通用参数同步至其余 ${syncedCount} 个标准`);
      }

      // --- History & Report Lifecycle ---

      async function fetchHistory() {
        const params = new URLSearchParams();
        if (historySearch.value.trim()) params.set("q", historySearch.value.trim());
        const res = await apiFetch(`/api/reports?${params.toString()}`);
        historyList.value = await res.json();
      }

      function debouncedFetchHistory() {
        clearTimeout(historySearchTimer);
        historySearchTimer = setTimeout(fetchHistory, 180);
      }

      async function hydrateReport(data) {
        currentReport.value = data;
        reportNo.value = data.report_no || "";
        sampleModel.value = data.sample_model || "";
        sectionNo.value = data.section_no || "1";
        const stds =
          Array.isArray(data.standards_data) && data.standards_data.length > 0
            ? data.standards_data
            : [{ standard_id: data.standard_id, sample: data.sample, clause_results: data.clause_results }];
        standardsData.value = JSON.parse(JSON.stringify(stds));
        saveState.value = "saved";
        lastSavedAt.value = formatShortTime(data.updated_at).slice(-5);
        await loadActiveTab(0);
      }

      async function loadReport(reportId) {
        try {
          const res = await apiFetch(`/api/reports/${reportId}`);
          await hydrateReport(await res.json());
        } catch (err) {
          pushToast(err.message, "error");
        }
      }

      async function createNewReport() {
        try {
          const res = await apiFetch("/api/reports", {
            method: "POST",
            body: JSON.stringify({
              standard_id: selectedStandardId.value || "cfr_1512",
              report_no: "",
              sample_model: "",
              section_no: "1",
            }),
          });
          await hydrateReport(await res.json());
          await fetchHistory();
          pushToast("已创建新报告草稿", "info");
        } catch (err) {
          pushToast(err.message, "error");
        }
      }

      async function duplicateReport(reportId) {
        try {
          const res = await apiFetch(`/api/reports/${reportId}/duplicate`, { method: "POST" });
          await hydrateReport(await res.json());
          await fetchHistory();
          pushToast("已复制配置并新建草稿", "info");
        } catch (err) {
          pushToast(err.message, "error");
        }
      }

      async function deleteReport(reportId) {
        if (!confirm("确认删除这条历史记录吗？")) return;
        try {
          await apiFetch(`/api/reports/${reportId}`, { method: "DELETE" });
          await fetchHistory();
          if (currentReport.value && currentReport.value.id === reportId) {
            if (historyList.value.length > 0) await loadReport(historyList.value[0].id);
            else await createNewReport();
          }
          pushToast("记录已删除", "info");
        } catch (err) {
          pushToast(err.message, "error");
        }
      }

      async function saveCurrentReport() {
        if (!currentReport.value || !sample.value) return;
        commitActiveEntryToQueue();
        saveState.value = "saving";
        try {
          const res = await apiFetch(`/api/reports/${currentReport.value.id}`, {
            method: "PUT",
            body: JSON.stringify({
              report_no: reportNo.value,
              sample_model: sampleModel.value,
              section_no: sectionNo.value || "1",
              sample: standardsData.value[0].sample,
              clause_results: standardsData.value[0].clause_results,
              standards_data: standardsData.value,
            }),
          });
          const updated = await res.json();
          currentReport.value.updated_at = updated.updated_at;
          saveState.value = "saved";
          const now = new Date();
          lastSavedAt.value = `${String(now.getHours()).padStart(2, "0")}:${String(now.getMinutes()).padStart(2, "0")}:${String(now.getSeconds()).padStart(2, "0")}`;
          await fetchHistory();
        } catch (err) {
          saveState.value = "idle";
          pushToast(`自动保存失败: ${err.message}`, "error");
        }
      }

      function scheduleAutosave() {
        clearTimeout(autosaveTimer);
        saveState.value = "saving";
        autosaveTimer = setTimeout(saveCurrentReport, 600);
      }

      async function refreshPreview(applyLinkage = false, forceAll = false) {
        if (!sample.value || !schema.value) return;
        const effectiveSecNo = standardsData.value.length > 1 ? String(activeStdIndex.value + 1) : (sectionNo.value || "1");
        try {
          const res = await apiFetch("/api/preview", {
            method: "POST",
            body: JSON.stringify({
              standard_id: selectedStandardId.value,
              section_no: effectiveSecNo,
              sample: sample.value,
            }),
          });
          const data = await res.json();

          const oldDesc = preview.description_lines;
          const newDesc = data.description_lines || [];
          const changedDescIdx = [];
          newDesc.forEach((line, idx) => {
            if (oldDesc[idx] !== line) changedDescIdx.push(idx);
          });

          const oldNotes = preview.note_paragraphs;
          const newNotes = data.note_paragraphs || [];
          const changedNoteIdx = [];
          newNotes.forEach((line, idx) => {
            if (oldNotes[idx] !== line) changedNoteIdx.push(idx);
          });

          preview.section_heading = data.section_heading;
          preview.header_position = data.header_position || "before_title";
          preview.description_lines = newDesc;
          preview.note_items = data.note_items || [];
          preview.note_paragraphs = newNotes;
          suggestedBikeType.value = data.suggested_bike_type;

          if (oldDesc.length > 0) flashSet(flashedPreviewLines, changedDescIdx, 700);
          if (oldNotes.length > 0 || newNotes.length > 0) flashSet(flashedNoteLines, changedNoteIdx, 700);

          if (applyLinkage && data.linkage) {
            const changedClauses = [];
            for (const [clauseKey, info] of Object.entries(data.linkage)) {
              const cur = clauseResults.value[clauseKey];
              if (!forceAll && cur && cur.manual) continue;
              const prevRes = cur ? cur.result : null;
              const prevNote = cur ? Boolean(cur.see_note) : null;
              const nextNote = Boolean(info.see_note);
              clauseResults.value[clauseKey] = {
                result: info.result,
                see_note: nextNote,
                note_ref: info.note_ref ?? null,
                auto: info.auto,
                linked: info.linked,
                reason: info.reason,
                confirmed: !info.auto,
                manual: false,
              };
              if (prevRes !== null && (prevRes !== info.result || prevNote !== nextNote)) {
                changedClauses.push(clauseKey);
              }
            }
            if (changedClauses.length > 0) {
              flashSet(flashedClauseKeys, changedClauses, 900);
              pushToast(`智能联动已更新 ${changedClauses.length} 项条款`, "info");
            } else if (forceAll) {
              pushToast("已按当前配置重新同步所有智能预填条款", "info");
            }
          }
        } catch (err) {
          pushToast(err.message, "error");
        }
      }

      function onSampleOrMetaChanged(triggerLinkage = false) {
        if (triggerLinkage) pendingLinkage = true;
        clearTimeout(previewTimer);
        previewTimer = setTimeout(() => {
          const shouldLink = pendingLinkage;
          pendingLinkage = false;
          refreshPreview(shouldLink, false);
        }, 90);
        scheduleAutosave();
      }

      function applyAllLinkage(forceAll = true) {
        refreshPreview(true, forceAll);
        scheduleAutosave();
      }

      // Form helpers
      function setField(key, val, triggerLinkage = true) {
        if (!sample.value) return;
        sample.value[key] = val;
        onSampleOrMetaChanged(triggerLinkage);
      }

      function toggleBool(key, triggerLinkage = true) {
        if (!sample.value) return;
        sample.value[key] = !sample.value[key];
        onSampleOrMetaChanged(triggerLinkage);
      }

      function toggleOther(key, triggerLinkage = false) {
        if (!sample.value || !sample.value.others) return;
        sample.value.others[key] = !sample.value.others[key];
        onSampleOrMetaChanged(triggerLinkage);
      }

      function toggleArtwork(key, triggerLinkage = false) {
        if (!sample.value) return;
        if (!sample.value.artwork) sample.value.artwork = {};
        sample.value.artwork[key] = !sample.value.artwork[key];
        onSampleOrMetaChanged(triggerLinkage);
      }

      function toggleWheelsMode() {
        if (!sample.value) return;
        sample.value.wheels_same = !sample.value.wheels_same;
        if (!sample.value.wheels_same && !sample.value.wheel_front && sample.value.wheel_size) {
          sample.value.wheel_front = sample.value.wheel_size;
          sample.value.wheel_rear = sample.value.wheel_size;
        }
        onSampleOrMetaChanged(false);
      }

      function toggleBrake(sideKey, brakeValue) {
        if (!sample.value) return;
        const arr = sample.value[sideKey] || [];
        const idx = arr.indexOf(brakeValue);
        if (idx >= 0) arr.splice(idx, 1);
        else arr.push(brakeValue);
        sample.value[sideKey] = [...arr];
        onSampleOrMetaChanged(true);
      }

      function clearBrakes(sideKey) {
        if (!sample.value) return;
        sample.value[sideKey] = [];
        onSampleOrMetaChanged(true);
      }

      function addReflectorReport() {
        if (!sample.value) return;
        sample.value.reflector_reports.push({
          report_no: "",
          date: "",
          issued_by: schema.value?.options?.default_issued_by || "ACT lab",
        });
        onSampleOrMetaChanged(false);
      }

      function removeReflectorReport(idx) {
        if (!sample.value) return;
        sample.value.reflector_reports.splice(idx, 1);
        onSampleOrMetaChanged(true);
      }

      // Clause Matrix helpers
      function getClauseState(clauseKey) {
        return (
          clauseResults.value[clauseKey] || {
            result: "Pass",
            see_note: false,
            note_ref: null,
            auto: true,
            linked: false,
            reason: "",
            confirmed: false,
            manual: false,
          }
        );
      }

      function getEffectiveNoteRef(clauseKey) {
        const count = preview.note_items.length;
        if (count < 2) return null;
        const st = getClauseState(clauseKey);
        const ref = Number(st.note_ref);
        if (Number.isInteger(ref) && ref >= 1 && ref <= count) return ref;
        return 1;
      }

      function formatClauseDisplay(clauseKey) {
        const st = getClauseState(clauseKey);
        let noteLabel = "See Note";
        if (st.see_note && preview.note_items.length >= 2) {
          noteLabel = `See Note ${getEffectiveNoteRef(clauseKey)}`;
        }
        if (st.result && st.see_note) {
          const fmt = schema.value?.see_note_format || "{base} ({note})";
          return fmt.replace("{base}", st.result).replace("{note}", noteLabel);
        }
        if (st.see_note) return noteLabel;
        return st.result || "";
      }

      function selectClauseRating(clauseKey, rating) {
        const prev = getClauseState(clauseKey);
        const nextResult = prev.result === rating && prev.see_note ? "" : rating;
        clauseResults.value[clauseKey] = {
          ...prev,
          result: nextResult,
          confirmed: true,
          manual: true,
        };
        scheduleAutosave();
      }

      function toggleClauseSeeNote(clauseKey) {
        const prev = getClauseState(clauseKey);
        const nextSeeNote = !prev.see_note;
        let nextNoteRef = prev.note_ref;
        if (nextSeeNote && preview.note_items.length >= 2 && !nextNoteRef) {
          const artNote = preview.note_items.find((n) => n.kind === "artwork");
          if ((clauseKey.startsWith("19") || clauseKey.startsWith("5.14") || clauseKey.startsWith("5.15") || clauseKey.startsWith("5.16") || clauseKey.startsWith("5.17")) && artNote) {
            nextNoteRef = artNote.index;
          } else {
            nextNoteRef = 1;
          }
        }
        clauseResults.value[clauseKey] = {
          ...prev,
          see_note: nextSeeNote,
          note_ref: nextNoteRef,
          confirmed: true,
          manual: true,
        };
        scheduleAutosave();
      }

      function setClauseNoteRef(clauseKey, noteIndex) {
        const prev = getClauseState(clauseKey);
        clauseResults.value[clauseKey] = {
          ...prev,
          see_note: true,
          note_ref: noteIndex,
          confirmed: true,
          manual: true,
        };
        scheduleAutosave();
      }

      function confirmAllClauses() {
        if (!schema.value) return;
        for (const row of schema.value.rows) {
          if (row.row_type === "clause") {
            const cur = getClauseState(row.clause);
            clauseResults.value[row.clause] = { ...cur, confirmed: true };
          }
        }
        scheduleAutosave();
        pushToast(`已将全部 ${scorableCount.value} 项条款标记为已确认`);
      }

      function checkboxActiveClass(clauseKey, opt) {
        const cur = getClauseState(clauseKey).result;
        if (cur !== opt) return "";
        if (opt === "Pass") return "active-Pass";
        if (opt === "Fail") return "active-Fail";
        if (opt === "NA" || opt === "N/A") return "active-NA";
        if (opt === "N/C") return "active-NC";
        return "active-Dash";
      }

      function rowCssClasses(row) {
        const st = getClauseState(row.clause);
        return {
          "is-info": row.row_type === "info" || row.row_type === "readonly",
          "state-fail": row.row_type === "clause" && st.result === "Fail",
          "state-linked": row.row_type === "clause" && st.linked && !st.confirmed && st.result !== "Fail",
          "state-confirmed": row.row_type === "clause" && st.confirmed && st.result !== "Fail",
          "row-flashed": flashedClauseKeys.value.has(row.clause),
        };
      }

      const naRatingToken = computed(() =>
        (schema.value?.ratings || []).includes("N/A") ? "N/A" : "NA"
      );

      const scorableRows = computed(() =>
        (schema.value?.rows || []).filter((r) => r.row_type === "clause")
      );
      const scorableCount = computed(() => scorableRows.value.length);
      const confirmedCount = computed(() =>
        scorableRows.value.filter((r) => getClauseState(r.clause).confirmed).length
      );
      const confirmedPercent = computed(() =>
        scorableCount.value === 0 ? 0 : Math.round((confirmedCount.value / scorableCount.value) * 100)
      );
      const autoLinkedCount = computed(() =>
        scorableRows.value.filter((r) => {
          const st = getClauseState(r.clause);
          return st.linked && !st.confirmed;
        }).length
      );
      const nonPassCount = computed(() =>
        scorableRows.value.filter((r) => {
          const st = getClauseState(r.clause);
          return st.result !== "Pass" || st.see_note;
        }).length
      );

      const ratingStats = computed(() => {
        const counts = { Pass: 0, Fail: 0, NA: 0, "N/A": 0, "N/C": 0, "See Note": 0, "-": 0 };
        for (const r of scorableRows.value) {
          const st = getClauseState(r.clause);
          if (st.result && counts[st.result] !== undefined) counts[st.result] += 1;
          if (st.see_note) counts["See Note"] += 1;
        }
        return counts;
      });

      const visibleRows = computed(() => {
        const allRows = schema.value?.rows || [];
        const q = clauseSearch.value.trim().toLowerCase();
        const mode = clauseFilter.value;
        if (mode === "all" && !q) return allRows;

        const matchingGroups = new Set();
        const filteredDataRows = allRows.filter((row) => {
          if (row.row_type === "group") return false;
          if (q) {
            const hay = `${row.clause} ${row.description} ${row.cn_hint || ""}`.toLowerCase();
            if (!hay.includes(q)) return false;
          }
          if (mode === "auto") {
            const st = getClauseState(row.clause);
            return row.row_type === "clause" && st.linked && !st.confirmed;
          }
          if (mode === "nonpass") {
            const st = getClauseState(row.clause);
            return row.row_type === "clause" && (st.result !== "Pass" || st.see_note);
          }
          return true;
        });

        filteredDataRows.forEach((r) => {
          if (r.group) matchingGroups.add(r.group);
        });
        return allRows.filter((row) => {
          if (row.row_type === "group") return matchingGroups.has(row.description);
          return filteredDataRows.includes(row);
        });
      });

      const predictedFilename = computed(() => {
        const ident = (reportNo.value.trim() || sampleModel.value.trim() || "Draft").replace(/[\\/:*?"<>|\s]+/g, "_");
        const now = new Date();
        const dt = `${now.getFullYear()}${String(now.getMonth() + 1).padStart(2, "0")}${String(now.getDate()).padStart(2, "0")}`;
        if (standardsData.value.length <= 1) {
          const prefix = schema.value?.filename_prefix || `${schema.value?.short_code || "STD"}_TestResults`;
          return `${prefix}_${ident}_${dt}.docx`;
        }
        if (standardsData.value.length <= 3) {
          const codes = standardsData.value
            .map((e) => {
              const meta = standards.value.find((s) => s.schema_id === e.standard_id);
              return (meta?.short_code || e.standard_id).replace(/[\\/:*?"<>|\s]+/g, "_");
            })
            .join("+");
          return `${codes}_TestResults_${ident}_${dt}.docx`;
        }
        return `Multi_TestResults_${ident}_${dt}.docx`;
      });

      async function copyPreviewText() {
        const lines =
          preview.header_position === "before_title"
            ? ["Details of Sample Description:", ...preview.description_lines, "", preview.section_heading]
            : [preview.section_heading, ...preview.description_lines.map((l, i) => `${String.fromCharCode(97 + i)}) ${l}`)];
        if (preview.note_paragraphs.length) lines.push("", ...preview.note_paragraphs);
        try {
          await navigator.clipboard.writeText(lines.join("\n"));
          pushToast("已复制英文描述与 Note 文本");
        } catch (_) {
          pushToast("浏览器未授予剪贴板权限", "error");
        }
      }

      async function exportDocx() {
        if (!currentReport.value || exporting.value) return;
        commitActiveEntryToQueue();
        exporting.value = true;
        clearTimeout(autosaveTimer);
        try {
          const res = await fetch(`/api/reports/${currentReport.value.id}/export`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              report_no: reportNo.value,
              sample_model: sampleModel.value,
              section_no: sectionNo.value || "1",
              sample: standardsData.value[0].sample,
              clause_results: standardsData.value[0].clause_results,
              standards_data: standardsData.value,
              page_break_between: pageBreakBetween.value,
            }),
          });
          if (!res.ok) throw new Error(`导出失败 (${res.status})`);
          const blob = await res.blob();
          const hdrName = res.headers.get("X-Export-Filename");
          const downloadName = hdrName ? decodeURIComponent(hdrName) : predictedFilename.value;

          const url = URL.createObjectURL(blob);
          const a = document.createElement("a");
          a.href = url;
          a.download = downloadName;
          document.body.appendChild(a);
          a.click();
          a.remove();
          URL.revokeObjectURL(url);

          await fetchHistory();
          pushToast(`已导出 ${downloadName}`);
        } catch (err) {
          pushToast(err.message, "error");
        } finally {
          exporting.value = false;
        }
      }

      // --- API Presets Modal ---

      const activeApiPreset = computed(() => apiPresets.value.find((p) => p.is_active) || null);
      const filteredApiModels = computed(() => {
        const q = apiModelSearch.value.trim().toLowerCase();
        if (!q) return apiModelList.value.slice(0, 60);
        return apiModelList.value.filter((m) => m.toLowerCase().includes(q)).slice(0, 60);
      });

      async function fetchApiPresets() {
        const res = await apiFetch("/api/settings/api-presets");
        apiPresets.value = await res.json();
      }

      function newApiPresetForm() {
        apiForm.id = null;
        apiForm.name = "";
        apiForm.base_url = "";
        apiForm.api_key = "";
        apiForm.model = "";
        apiForm.is_active = true;
        apiModelList.value = [];
      }

      function editApiPreset(p) {
        apiForm.id = p.id;
        apiForm.name = p.name;
        apiForm.base_url = p.base_url;
        apiForm.api_key = p.api_key;
        apiForm.model = p.model;
        apiForm.is_active = p.is_active;
        apiModelList.value = [];
      }

      async function openApiModal() {
        await fetchApiPresets();
        if (activeApiPreset.value) editApiPreset(activeApiPreset.value);
        else newApiPresetForm();
        apiModalOpen.value = true;
      }

      async function refreshApiModels() {
        if (!apiForm.base_url) return pushToast("请先填写 Base URL", "error");
        apiLoadingModels.value = true;
        try {
          const res = await apiFetch("/api/settings/api-presets/models", {
            method: "POST",
            body: JSON.stringify({ base_url: apiForm.base_url, api_key: apiForm.api_key }),
          });
          const data = await res.json();
          apiModelList.value = data.models || [];
          pushToast(`已拉取 ${apiModelList.value.length} 个模型`, "info");
        } catch (err) {
          pushToast(err.message, "error");
        } finally {
          apiLoadingModels.value = false;
        }
      }

      async function testApiPreset() {
        apiTesting.value = true;
        try {
          const res = await apiFetch("/api/settings/api-presets/test", {
            method: "POST",
            body: JSON.stringify({ base_url: apiForm.base_url, api_key: apiForm.api_key, model: apiForm.model }),
          });
          const data = await res.json();
          pushToast(`连通成功 (${data.model}): ${data.reply}`);
        } catch (err) {
          pushToast(err.message, "error");
        } finally {
          apiTesting.value = false;
        }
      }

      async function saveApiPresetForm() {
        try {
          await apiFetch("/api/settings/api-presets", {
            method: "POST",
            body: JSON.stringify({ ...apiForm, is_active: true }),
          });
          await fetchApiPresets();
          apiModalOpen.value = false;
          pushToast("API 配置已保存并启用");
        } catch (err) {
          pushToast(err.message, "error");
        }
      }

      async function deleteApiPresetItem(id) {
        try {
          await apiFetch(`/api/settings/api-presets/${id}`, { method: "DELETE" });
          await fetchApiPresets();
          if (apiForm.id === id) newApiPresetForm();
          pushToast("已删除 API 预设", "info");
        } catch (err) {
          pushToast(err.message, "error");
        }
      }

      // --- Standards Library & 4-Step AI Import Wizard ---

      const selectedWizardBlocks = computed(() => wizard.blocks.filter((b) => b.selected));
      const currentWizardGenerated = computed(() => wizard.generated[wizard.reviewIdx] || null);

      function resetWizard() {
        wizard.step = 1;
        wizard.scanning = false;
        wizard.sessionId = "";
        wizard.refFilename = "";
        wizard.blocks = [];
        wizard.useLlm = Boolean(activeApiPreset.value);
        wizard.progressText = "";
        wizard.progressPct = 0;
        wizard.generated = [];
        wizard.reviewIdx = 0;
      }

      async function openStandardsModal(tab = "library") {
        await fetchStandards();
        editingSchema.value = null;
        stdModalTab.value = tab;
        if (tab === "import") resetWizard();
        stdModalOpen.value = true;
      }

      async function openSchemaEditor(stdId) {
        const sch = await ensureSchemaLoaded(stdId, true);
        editingSchema.value = JSON.parse(JSON.stringify(sch));
        editingSchemaNotice.value = "";
      }

      async function saveEditedSchema() {
        if (!editingSchema.value) return;
        try {
          const sid = editingSchema.value.schema_id;
          await apiFetch(`/api/standards/${sid}`, {
            method: "PUT",
            body: JSON.stringify({ schema_data: editingSchema.value }),
          });
          delete schemaCache[sid];
          await fetchStandards();
          if (selectedStandardId.value === sid) {
            schema.value = await ensureSchemaLoaded(sid, true);
            await refreshPreview(false, false);
          }
          editingSchema.value = null;
          pushToast("标准 Schema 已更新");
        } catch (err) {
          pushToast(err.message, "error");
        }
      }

      async function duplicateStandardItem(stdId) {
        try {
          await apiFetch(`/api/standards/${stdId}/duplicate`, { method: "POST", body: JSON.stringify({}) });
          await fetchStandards();
          pushToast("已复制标准副本", "info");
        } catch (err) {
          pushToast(err.message, "error");
        }
      }

      async function deleteStandardItem(stdId) {
        if (!confirm(`确认从标准库删除 ${stdId} 吗？`)) return;
        try {
          await apiFetch(`/api/standards/${stdId}`, { method: "DELETE" });
          delete schemaCache[stdId];
          await fetchStandards();
          pushToast("已删除该标准", "info");
        } catch (err) {
          pushToast(err.message, "error");
        }
      }

      async function onWizardRefFileChange(e) {
        const file = e.target.files?.[0];
        if (!file) return;
        wizard.scanning = true;
        wizard.blocks = [];
        try {
          const fd = new FormData();
          fd.append("file", file);
          const res = await apiFetch("/api/standards/import/scan", { method: "POST", body: fd });
          const data = await res.json();
          wizard.sessionId = data.session_id;
          wizard.refFilename = data.filename;
          wizard.blocks = (data.blocks || []).map((b) => ({ ...b, selected: true, datasheetFile: null }));
          pushToast(`识别到 ${wizard.blocks.length} 个独立标准区块`, "info");
        } catch (err) {
          pushToast(err.message, "error");
        } finally {
          wizard.scanning = false;
          e.target.value = "";
        }
      }

      function onWizardDatasheetChange(blk, e) {
        blk.datasheetFile = e.target.files?.[0] || null;
      }

      async function runWizardGenerate() {
        const targets = selectedWizardBlocks.value;
        if (!targets.length) return;
        wizard.step = 3;
        wizard.generated = [];
        wizard.reviewIdx = 0;
        try {
          for (let i = 0; i < targets.length; i++) {
            const blk = targets[i];
            wizard.progressPct = Math.round(((i + 0.3) / targets.length) * 100);
            wizard.progressText = `正在处理 (${i + 1}/${targets.length})：${blk.code}（XML 切片 + Schema 解析）...`;
            const fd = new FormData();
            fd.append("session_id", wizard.sessionId);
            fd.append("block_index", String(blk.block_index));
            fd.append("target_schema_id", blk.suggested_id);
            fd.append("use_llm", wizard.useLlm ? "true" : "false");
            if (blk.datasheetFile) fd.append("datasheet", blk.datasheetFile);
            const res = await apiFetch("/api/standards/import/generate", { method: "POST", body: fd });
            wizard.generated.push(await res.json());
            wizard.progressPct = Math.round(((i + 1) / targets.length) * 100);
          }
          wizard.step = 4;
        } catch (err) {
          pushToast(err.message, "error");
          wizard.step = 2;
        }
      }

      async function saveWizardGenerated() {
        try {
          for (const item of wizard.generated) {
            await apiFetch("/api/standards", {
              method: "POST",
              body: JSON.stringify({ schema_data: item.schema }),
            });
            delete schemaCache[item.schema.schema_id];
          }
          await fetchStandards();
          pushToast(`成功入库 ${wizard.generated.length} 个新标准`);
          stdModalTab.value = "library";
          resetWizard();
        } catch (err) {
          pushToast(err.message, "error");
        }
      }

      // --- Auto-Update (Zero-Git ZIP) ---
      const appVersion = ref("2.0.0");
      const updateModalOpen = ref(false);
      const updateChecking = ref(false);
      const updateConfigExpanded = ref(false);
      const updateConfigForm = reactive({
        repo_owner: "Meacle",
        repo_name: "report-generator-workbench",
        branch: "main",
      });
      const updateInfo = reactive({
        ok: false,
        current_version: "2.0.0",
        latest_version: "2.0.0",
        has_update: false,
        commit_message: "",
        commit_date: "",
        commit_sha: "",
        changelog: "",
        error: "",
      });
      const updateJob = reactive({
        running: false,
        stage: "idle",
        step_index: 0,
        percent: 0,
        message: "",
        error: "",
        new_version: "2.0.0",
      });
      let updatePollTimer = null;

      async function fetchUpdateConfig() {
        try {
          const res = await apiFetch("/api/update/config");
          const data = await res.json();
          if (data.version) appVersion.value = data.version;
          if (data.changelog && !updateInfo.changelog) updateInfo.changelog = data.changelog;
          if (data.config) {
            updateConfigForm.repo_owner = data.config.repo_owner || "Meacle";
            updateConfigForm.repo_name = data.config.repo_name || "report-generator-workbench";
            updateConfigForm.branch = data.config.branch || "main";
          }
        } catch {}
      }

      async function checkUpdates(silent = false) {
        updateChecking.value = true;
        try {
          const res = await apiFetch("/api/update/check");
          const data = await res.json();
          appVersion.value = data.current_version || appVersion.value;
          Object.assign(updateInfo, {
            ok: Boolean(data.ok),
            current_version: data.current_version || appVersion.value,
            latest_version: data.latest_version || appVersion.value,
            has_update: Boolean(data.has_update),
            commit_message: data.commit_message || "",
            commit_date: data.commit_date || "",
            commit_sha: data.commit_sha || "",
            changelog: data.changelog || updateInfo.changelog,
            error: data.error || "",
          });
          if (!silent) {
            if (data.error) pushToast(data.error, "info");
            else if (data.has_update) pushToast(`发现新版本 v${data.latest_version}`, "info");
            else pushToast(`当前已是最新版本 v${appVersion.value}`);
          }
        } catch (err) {
          if (!silent) pushToast(`检查更新失败: ${err.message}`, "error");
        } finally {
          updateChecking.value = false;
        }
      }

      async function openUpdateModal() {
        updateModalOpen.value = true;
        await fetchUpdateConfig();
        if (!updateInfo.ok && !updateChecking.value) {
          await checkUpdates(true);
        }
      }

      async function saveUpdateRepoConfig() {
        try {
          const res = await apiFetch("/api/update/config", {
            method: "PUT",
            body: JSON.stringify({ ...updateConfigForm }),
          });
          const data = await res.json();
          if (data.config) Object.assign(updateConfigForm, data.config);
          updateConfigExpanded.value = false;
          pushToast("仓库配置已保存，正在重新检查...");
          await checkUpdates(false);
        } catch (err) {
          pushToast(err.message, "error");
        }
      }

      function pollHealthAfterRestart(targetVersion) {
        let attempts = 0;
        const waitLoop = async () => {
          attempts += 1;
          try {
            const r = await fetch("/api/health", { cache: "no-store" });
            if (r.ok) {
              const d = await r.json();
              const finalVer = d.version || targetVersion || appVersion.value;
              try {
                sessionStorage.setItem("sgs_just_updated_version", finalVer);
              } catch {}
              window.location.reload();
              return;
            }
          } catch {}
          if (attempts < 45) {
            updatePollTimer = setTimeout(waitLoop, 1200);
          } else {
            updateJob.running = false;
            updateJob.stage = "error";
            updateJob.message = "等待重启超时，请手动刷新页面或重新双击 start.bat 启动。";
          }
        };
        updatePollTimer = setTimeout(waitLoop, 3200);
      }

      async function startOneClickUpdate() {
        if (updateJob.running) return;
        try {
          const res = await apiFetch("/api/update/apply", { method: "POST" });
          const st = await res.json();
          Object.assign(updateJob, st);

          const pollStatus = async () => {
            try {
              const r = await fetch("/api/update/status", { cache: "no-store" });
              if (!r.ok) throw new Error("restarting");
              const s = await r.json();
              Object.assign(updateJob, s);
              if (s.stage === "restarting") {
                pollHealthAfterRestart(s.new_version);
                return;
              }
              if (s.stage === "error" || !s.running) {
                if (s.error) pushToast(s.error, "error");
                return;
              }
              updatePollTimer = setTimeout(pollStatus, 600);
            } catch {
              // Server dropped connection because restart_helper killed old PID
              updateJob.stage = "restarting";
              updateJob.step_index = 4;
              updateJob.percent = 95;
              updateJob.message = "旧服务已退出，正在等待新版本就绪并自动刷新...";
              pollHealthAfterRestart(updateJob.new_version);
            }
          };
          updatePollTimer = setTimeout(pollStatus, 500);
        } catch (err) {
          pushToast(`启动更新失败: ${err.message}`, "error");
        }
      }

      onMounted(async () => {
        applyTheme(theme.value);
        try {
          const updatedVer = sessionStorage.getItem("sgs_just_updated_version");
          if (updatedVer) {
            sessionStorage.removeItem("sgs_just_updated_version");
            pushToast(`已成功更新至 v${updatedVer}`);
          }
        } catch {}
        try {
          await Promise.all([fetchStandards(), fetchApiPresets(), fetchHistory(), fetchUpdateConfig()]);
          if (historyList.value.length > 0) {
            await loadReport(historyList.value[0].id);
          } else {
            await createNewReport();
          }
          // Silent background update check 2s after startup (never blocks offline work)
          setTimeout(() => { checkUpdates(true); }, 2000);
        } catch (err) {
          pushToast(`初始化失败: ${err.message}`, "error");
        }
      });

      return {
        theme,
        sidebarOpen,
        standards,
        selectedStandardId,
        schema,
        standardsData,
        activeStdIndex,
        addStandardPick,
        pageBreakBetween,
        dragFromIdx,
        dragOverIdx,
        historyList,
        historySearch,
        currentReport,
        reportNo,
        sampleModel,
        sectionNo,
        sample,
        clauseResults,
        preview,
        suggestedBikeType,
        flashedPreviewLines,
        flashedNoteLines,
        flashedClauseKeys,
        toasts,
        clauseFilter,
        clauseSearch,
        saveState,
        lastSavedAt,
        exporting,
        naRatingToken,
        scorableCount,
        confirmedCount,
        confirmedPercent,
        autoLinkedCount,
        nonPassCount,
        ratingStats,
        visibleRows,
        predictedFilename,
        apiModalOpen,
        apiPresets,
        activeApiPreset,
        apiForm,
        apiModelList,
        apiModelSearch,
        filteredApiModels,
        apiLoadingModels,
        apiTesting,
        stdModalOpen,
        stdModalTab,
        editingSchema,
        editingSchemaNotice,
        wizard,
        selectedWizardBlocks,
        currentWizardGenerated,
        toggleTheme,
        formatShortTime,
        getStandardDisplayName,
        switchActiveStandard,
        addStandardToQueue,
        removeStandardFromQueue,
        onPillDragStart,
        onPillDrop,
        syncCommonParams,
        debouncedFetchHistory,
        loadReport,
        createNewReport,
        duplicateReport,
        deleteReport,
        scheduleAutosave,
        onSampleOrMetaChanged,
        applyAllLinkage,
        setField,
        toggleBool,
        toggleOther,
        toggleArtwork,
        toggleWheelsMode,
        toggleBrake,
        clearBrakes,
        addReflectorReport,
        removeReflectorReport,
        getClauseState,
        getEffectiveNoteRef,
        formatClauseDisplay,
        selectClauseRating,
        toggleClauseSeeNote,
        setClauseNoteRef,
        confirmAllClauses,
        checkboxActiveClass,
        rowCssClasses,
        copyPreviewText,
        exportDocx,
        openApiModal,
        newApiPresetForm,
        editApiPreset,
        refreshApiModels,
        testApiPreset,
        saveApiPresetForm,
        deleteApiPresetItem,
        openStandardsModal,
        openSchemaEditor,
        saveEditedSchema,
        duplicateStandardItem,
        deleteStandardItem,
        onWizardRefFileChange,
        onWizardDatasheetChange,
        runWizardGenerate,
        saveWizardGenerated,
        appVersion,
        updateModalOpen,
        updateChecking,
        updateConfigExpanded,
        updateConfigForm,
        updateInfo,
        updateJob,
        openUpdateModal,
        checkUpdates,
        saveUpdateRepoConfig,
        startOneClickUpdate,
      };
    },
  }).mount("#app");
})();
