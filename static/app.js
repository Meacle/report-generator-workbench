/* SGS Report Generator Workbench — Vue 3 Frontend App (100% Offline) */
(() => {
  const { createApp, ref, computed, reactive, onMounted } = Vue;

  createApp({
    setup() {
      const theme = ref(localStorage.getItem("sgs_rw_theme") || "dark");
      const sidebarOpen = ref(true);

      const standards = ref([]);
      const selectedStandardId = ref("cfr_1512");
      const schema = ref(null);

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
      const saveState = ref("idle"); // idle | saving | saved
      const lastSavedAt = ref("");
      const exporting = ref(false);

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
        }, 2800);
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
        const res = await fetch(url, {
          headers: { "Content-Type": "application/json", ...(options.headers || {}) },
          ...options,
        });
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

      function hydrateReport(data) {
        currentReport.value = data;
        selectedStandardId.value = data.standard_id;
        reportNo.value = data.report_no || "";
        sampleModel.value = data.sample_model || "";
        sectionNo.value = data.section_no || "1";
        const hydratedSample = JSON.parse(JSON.stringify(data.sample));
        if (!hydratedSample.artwork || typeof hydratedSample.artwork !== "object") {
          const legacyArt = Boolean(hydratedSample.artwork_only);
          hydratedSample.artwork = {
            instructions: legacyArt,
            labels: legacyArt,
            package: legacyArt,
          };
        }
        sample.value = hydratedSample;

        const hydratedClauses = JSON.parse(JSON.stringify(data.clause_results || {}));
        for (const [k, v] of Object.entries(hydratedClauses)) {
          if (v && typeof v === "object") {
            if (v.result === "See Note") {
              v.result = "";
              v.see_note = true;
            } else if (v.see_note === undefined) {
              v.see_note = false;
            }
          }
        }
        clauseResults.value = hydratedClauses;
        saveState.value = "saved";
        lastSavedAt.value = formatShortTime(data.updated_at).slice(-5);
        refreshPreview(false, false);
      }

      async function loadReport(reportId) {
        try {
          const res = await apiFetch(`/api/reports/${reportId}`);
          const data = await res.json();
          hydrateReport(data);
        } catch (err) {
          pushToast(err.message, "error");
        }
      }

      async function createNewReport() {
        try {
          const res = await apiFetch("/api/reports", {
            method: "POST",
            body: JSON.stringify({
              standard_id: selectedStandardId.value,
              report_no: "",
              sample_model: "",
              section_no: schema.value?.default_section_no || "1",
            }),
          });
          const data = await res.json();
          hydrateReport(data);
          await fetchHistory();
          pushToast("已创建新报告草稿", "info");
        } catch (err) {
          pushToast(err.message, "error");
        }
      }

      async function duplicateReport(reportId) {
        try {
          const res = await apiFetch(`/api/reports/${reportId}/duplicate`, { method: "POST" });
          const data = await res.json();
          hydrateReport(data);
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
            if (historyList.value.length > 0) {
              await loadReport(historyList.value[0].id);
            } else {
              await createNewReport();
            }
          }
          pushToast("记录已删除", "info");
        } catch (err) {
          pushToast(err.message, "error");
        }
      }

      async function saveCurrentReport() {
        if (!currentReport.value || !sample.value) return;
        saveState.value = "saving";
        try {
          const res = await apiFetch(`/api/reports/${currentReport.value.id}`, {
            method: "PUT",
            body: JSON.stringify({
              report_no: reportNo.value,
              sample_model: sampleModel.value,
              section_no: sectionNo.value || "1",
              sample: sample.value,
              clause_results: clauseResults.value,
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
        try {
          const res = await apiFetch("/api/preview", {
            method: "POST",
            body: JSON.stringify({
              standard_id: selectedStandardId.value,
              section_no: sectionNo.value || "1",
              sample: sample.value,
            }),
          });
          const data = await res.json();

          // Detect changed description lines for subtle sweep flash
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
          preview.description_lines = newDesc;
          preview.note_items = data.note_items || [];
          preview.note_paragraphs = newNotes;
          suggestedBikeType.value = data.suggested_bike_type;

          if (oldDesc.length > 0) {
            flashSet(flashedPreviewLines, changedDescIdx, 700);
          }
          if (oldNotes.length > 0 || newNotes.length > 0) {
            flashSet(flashedNoteLines, changedNoteIdx, 700);
          }

          if (applyLinkage && data.linkage) {
            const changedClauses = [];
            for (const [clauseKey, info] of Object.entries(data.linkage)) {
              const cur = clauseResults.value[clauseKey];
              if (!forceAll && cur && cur.manual) {
                continue;
              }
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

      // Form Helpers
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

      function toggleArtwork(key) {
        if (!sample.value) return;
        if (!sample.value.artwork) {
          sample.value.artwork = { instructions: false, labels: false, package: false };
        }
        sample.value.artwork[key] = !sample.value.artwork[key];
        onSampleOrMetaChanged(false);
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
        if (idx >= 0) {
          arr.splice(idx, 1);
        } else {
          arr.push(brakeValue);
        }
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

      // Clause Matrix Helpers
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
        if (st.result && st.see_note) return `${st.result} (${noteLabel})`;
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
          // Smart default when clicking See Note: 19.* defaults to artwork note if present, else 1
          const artNote = preview.note_items.find((n) => n.kind === "artwork");
          if (clauseKey.startsWith("19") && artNote) {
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
        pushToast("已将全部 79 项条款标记为已确认");
      }

      function checkboxActiveClass(clauseKey, opt) {
        const cur = getClauseState(clauseKey).result;
        if (cur !== opt) return "";
        if (opt === "Pass") return "active-Pass";
        if (opt === "Fail") return "active-Fail";
        if (opt === "NA") return "active-NA";
        if (opt === "N/C") return "active-NC";
        if (opt === "See Note") return "active-SeeNote";
        return "active-Dash";
      }

      function rowCssClasses(row) {
        const st = getClauseState(row.clause);
        return {
          "is-info": row.row_type === "info",
          "state-fail": st.result === "Fail",
          "state-linked": row.row_type === "clause" && st.linked && !st.confirmed && st.result !== "Fail",
          "state-confirmed": row.row_type === "clause" && st.confirmed && st.result !== "Fail",
          "row-flashed": flashedClauseKeys.value.has(row.clause),
        };
      }

      // Computed Stats & Filters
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
        const counts = { Pass: 0, Fail: 0, NA: 0, "N/C": 0, "See Note": 0, "-": 0 };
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
        const prefix = schema.value?.filename_prefix || "16CFR1512_TestResults";
        const ident = (reportNo.value.trim() || sampleModel.value.trim() || "Draft").replace(/[\\/:*?"<>|\s]+/g, "_");
        const now = new Date();
        const dt = `${now.getFullYear()}${String(now.getMonth() + 1).padStart(2, "0")}${String(now.getDate()).padStart(2, "0")}`;
        return `${prefix}_${ident}_${dt}.docx`;
      });

      async function copyPreviewText() {
        const lines = [
          "Details of Sample Description:",
          ...preview.description_lines,
          "",
          preview.section_heading,
          ...(preview.note_paragraphs.length ? ["", ...preview.note_paragraphs] : []),
        ];
        try {
          await navigator.clipboard.writeText(lines.join("\n"));
          pushToast("已复制英文描述与 Note 文本");
        } catch (_) {
          pushToast("浏览器未授予剪贴板权限", "error");
        }
      }

      async function exportDocx() {
        if (!currentReport.value || exporting.value) return;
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
              sample: sample.value,
              clause_results: clauseResults.value,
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

      onMounted(async () => {
        applyTheme(theme.value);
        try {
          const stdRes = await apiFetch("/api/standards");
          standards.value = await stdRes.json();

          const schRes = await apiFetch(`/api/standards/${selectedStandardId.value}`);
          schema.value = await schRes.json();

          await fetchHistory();
          if (historyList.value.length > 0) {
            await loadReport(historyList.value[0].id);
          } else {
            await createNewReport();
          }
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
        scorableCount,
        confirmedCount,
        confirmedPercent,
        autoLinkedCount,
        nonPassCount,
        ratingStats,
        visibleRows,
        predictedFilename,
        toggleTheme,
        formatShortTime,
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
      };
    },
  }).mount("#app");
})();
