(() => {
  const S = () => window.OfferStudio || {};
  const esc = (v) => (S().escapeHtml ? S().escapeHtml(v) : String(v || ""));

  let categories = [];
  let newsletters = [];
  let activeCategory = "general";
  let annMode = "simple"; // "simple" | "bulk"
  let nlMode = "simple";  // "simple" | "bulk"
  let annRows = [{ name: "", email: "" }];
  let nlRows = [{ name: "", email: "" }];

  const isEmail = (v) => /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test((v || "").trim());

  function collectSmtp() {
    return S().collectSmtpForm ? S().collectSmtpForm(false) : {};
  }

  function renderRecipientTable(tbodyId, statsId, rowsRef) {
    const tbody = document.getElementById(tbodyId);
    const stats = document.getElementById(statsId);
    if (!tbody) return;
    if (!rowsRef.length) rowsRef.push({ name: "", email: "" });

    tbody.innerHTML = "";
    let validCount = 0;
    const seen = new Set();
    let dupCount = 0;
    let invalidCount = 0;

    rowsRef.forEach((row, idx) => {
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td><input type="text" class="js-r-name" value="${esc(row.name || "")}" placeholder="Name *" /></td>
        <td><input type="email" class="js-r-email" value="${esc(row.email || "")}" placeholder="Email ID *" /></td>
        <td style="text-align:center;"><button type="button" class="btn btn-ghost btn-sm js-r-del" title="Remove">✕</button></td>
      `;
      const nameInp = tr.querySelector(".js-r-name");
      const emailInp = tr.querySelector(".js-r-email");
      const refreshCounts = () => {
        row.name = nameInp.value;
        row.email = emailInp.value;
        updateStats();
      };
      nameInp.addEventListener("input", refreshCounts);
      emailInp.addEventListener("input", refreshCounts);
      tr.querySelector(".js-r-del").addEventListener("click", () => {
        rowsRef.splice(idx, 1);
        renderRecipientTable(tbodyId, statsId, rowsRef);
      });
      tbody.appendChild(tr);

      const n = (row.name || "").trim();
      const e = (row.email || "").trim().toLowerCase();
      if (n || e) {
        if (!n || !isEmail(e)) {
          invalidCount += 1;
        } else if (seen.has(e)) {
          dupCount += 1;
        } else {
          seen.add(e);
          validCount += 1;
        }
      }
    });

    function updateStats() {
      if (!stats) return;
      let v = 0, d = 0, inv = 0;
      const s = new Set();
      rowsRef.forEach((r) => {
        const rn = (r.name || "").trim();
        const re = (r.email || "").trim().toLowerCase();
        if (!rn && !re) return;
        if (!rn || !isEmail(re)) inv += 1;
        else if (s.has(re)) d += 1;
        else { s.add(re); v += 1; }
      });
      stats.textContent = `${v} valid recipients` + (d ? ` · ${d} duplicates ignored` : "") + (inv ? ` · ${inv} incomplete/invalid` : "");
    }

    if (stats) {
      stats.textContent = `${validCount} valid recipients` + (dupCount ? ` · ${dupCount} duplicates ignored` : "") + (invalidCount ? ` · ${invalidCount} incomplete/invalid` : "");
    }
  }

  function cleanValidRecipients(rowsRef) {
    const out = [];
    const seen = new Set();
    rowsRef.forEach((r) => {
      const name = (r.name || "").replace(/\s+/g, " ").trim();
      const email = (r.email || "").trim().toLowerCase();
      if (!name || !isEmail(email) || seen.has(email)) return;
      seen.add(email);
      out.push({ name, email });
    });
    return out;
  }

  async function importRecipientText(rawText, rowsRef, tbodyId, statsId) {
    if (!(rawText || "").trim()) return;
    const res = await fetch("/api/announcements/parse-recipients", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: rawText }),
    });
    const data = await res.json();
    if (!res.ok) {
      S().showToast(data.error || "Could not parse pasted rows");
      return;
    }
    const nonEmptyExisting = rowsRef.filter((r) => (r.name || "").trim() || (r.email || "").trim());
    const merged = [...nonEmptyExisting, ...(data.rows || [])];
    rowsRef.splice(0, rowsRef.length, ...(merged.length ? merged : [{ name: "", email: "" }]));
    renderRecipientTable(tbodyId, statsId, rowsRef);
    S().showToast(`Added ${(data.rows || []).length} recipients (Name & Email ID)`);
  }

  async function importRecipientFile(file, rowsRef, tbodyId, statsId) {
    if (!file) return;
    const fd = new FormData();
    fd.append("file", file);
    const res = await fetch("/api/announcements/parse-recipients", { method: "POST", body: fd });
    const data = await res.json();
    if (!res.ok) {
      S().showToast(data.error || "Failed to parse file");
      return;
    }
    const nonEmptyExisting = rowsRef.filter((r) => (r.name || "").trim() || (r.email || "").trim());
    const merged = [...nonEmptyExisting, ...(data.rows || [])];
    rowsRef.splice(0, rowsRef.length, ...(merged.length ? merged : [{ name: "", email: "" }]));
    renderRecipientTable(tbodyId, statsId, rowsRef);
    const skipped = (data.duplicates_skipped || 0) + (data.invalid_rows || []).length;
    S().showToast(`Loaded ${(data.rows || []).length} valid rows` + (skipped ? ` (${skipped} skipped)` : ""));
  }

  function applyCategoryPreset(catKey, forceFill = false) {
    activeCategory = catKey;
    document.querySelectorAll("[data-ann-cat]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.annCat === catKey);
    });
    const cat = categories.find((c) => c.key === catKey);
    const badgeEl = document.getElementById("annCatBadgeReadout");
    if (badgeEl && cat) badgeEl.textContent = cat.badge;

    const subjEl = document.getElementById("annSubjectInput");
    const bodyEl = document.getElementById("annBodyInput");
    if (cat) {
      if (forceFill || !(subjEl?.value || "").trim()) subjEl.value = cat.default_subject;
      if (forceFill || !(bodyEl?.value || "").trim()) bodyEl.value = cat.default_body;
    }
    refreshAnnouncementPreview();
  }

  async function refreshAnnouncementPreview() {
    const frame = document.getElementById("annPreviewFrame");
    if (!frame) return;
    const res = await fetch("/api/announcements/preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        mode: "announcement",
        category: activeCategory,
        sample_name: (document.getElementById("annSimpleName")?.value || "").trim() || "Aarav Sharma",
        subject: document.getElementById("annSubjectInput")?.value || "",
        body: document.getElementById("annBodyInput")?.value || "",
        action_label: document.getElementById("annActionLabel")?.value || "",
        action_url: document.getElementById("annActionUrl")?.value || "",
      }),
    });
    if (!res.ok) return;
    const data = await res.json();
    frame.srcdoc = data.html_body || "";
  }

  async function refreshNewsletterPreview() {
    const frame = document.getElementById("nlPreviewFrame");
    if (!frame || frame.hidden) return;
    const res = await fetch("/api/announcements/preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        mode: "newsletter",
        category: "newsletter",
        sample_name: (document.getElementById("nlSimpleName")?.value || "").trim() || "Diya Patel",
        subject: document.getElementById("nlSubjectInput")?.value || "",
        body: document.getElementById("nlBodyInput")?.value || "",
        newsletter_slug: document.getElementById("nlAssetSelect")?.value || "",
        attach_file: Boolean(document.getElementById("nlAttachFileCheck")?.checked),
      }),
    });
    if (!res.ok) return;
    const data = await res.json();
    frame.srcdoc = data.html_body || "";
  }

  function applyMarkdownToTextarea(textareaId, cmd) {
    const ta = document.getElementById(textareaId);
    if (!ta) return;
    const start = ta.selectionStart || 0;
    const end = ta.selectionEnd || 0;
    const selected = ta.value.slice(start, end) || (cmd === "list" ? "Item 1" : "text");
    let inserted = selected;
    if (cmd === "bold") inserted = `**${selected}**`;
    else if (cmd === "italic") inserted = `*${selected}*`;
    else if (cmd === "list") {
      inserted = selected.split("\n").map((l) => (l.trim().startsWith("- ") ? l : `- ${l}`)).join("\n");
    } else if (cmd === "link") {
      const url = window.prompt("Enter Link URL (https://...):", "https://");
      if (!url) return;
      const lbl = selected === "text" ? "Open Link" : selected;
      inserted = `[${lbl}](${url.trim()})`;
    }
    ta.setRangeText(inserted, start, end, "end");
    ta.focus();
    ta.dispatchEvent(new Event("input", { bubbles: true }));
  }

  function populateNewsletterSelect(selectSlug = "") {
    const sel = document.getElementById("nlAssetSelect");
    const meta = document.getElementById("nlAssetMeta");
    if (!sel) return;
    const current = selectSlug || sel.value;
    sel.innerHTML = '<option value="">-- Select Uploaded Newsletter File --</option>' +
      newsletters.map((n) => `<option value="${esc(n.slug)}">${esc(n.original_name)} (${esc(n.size_label || "")})</option>`).join("");
    if (current && newsletters.some((n) => n.slug === current)) sel.value = current;
    else if (!sel.value && newsletters.length) sel.value = newsletters[0].slug;

    const chosen = newsletters.find((n) => n.slug === sel.value);
    const attachChk = document.getElementById("nlAttachFileCheck");
    if (chosen) {
      const sizeMb = (chosen.size_bytes || 0) / (1024 * 1024);
      const canAttach = sizeMb <= 18;
      if (attachChk) {
        attachChk.disabled = !canAttach;
        attachChk.checked = canAttach;
      }
      if (meta) {
        meta.innerHTML = `Selected: <strong>${esc(chosen.original_name)}</strong> · ${esc(chosen.size_label)} · ${canAttach ? "Will attach PDF directly + link" : "20+ MB: Hosted Download Link"} · <a href="${esc(chosen.download_url)}" target="_blank" rel="noopener" style="color:#86efac;">Open File</a>`;
      }
    } else if (meta) {
      meta.textContent = "No newsletter file uploaded yet.";
    }
  }

  async function uploadChunked(file, initData, progressBar, statusText) {
    const chunkSize = initData.chunk_bytes || 1572864;
    const totalChunks = Math.max(1, Math.ceil(file.size / chunkSize));
    for (let i = 0; i < totalChunks; i++) {
      const start = i * chunkSize;
      const end = Math.min(file.size, start + chunkSize);
      const fd = new FormData();
      fd.append("upload_id", initData.upload_id);
      fd.append("chunk_index", String(i));
      fd.append("chunk", file.slice(start, end), `${file.name}.part${i}`);
      const cr = await fetch("/api/announcements/newsletter/upload-chunk", { method: "POST", body: fd });
      const cd = await cr.json();
      if (!cr.ok) throw new Error(cd.error || `Chunk ${i + 1} failed`);
      const pct = Math.round(((i + 1) / totalChunks) * 100);
      if (progressBar) progressBar.style.width = `${pct}%`;
      if (statusText) statusText.textContent = `Uploading chunk ${i + 1}/${totalChunks} (${pct}%) — ${(end / (1024 * 1024)).toFixed(1)} / ${(file.size / (1024 * 1024)).toFixed(1)} MB`;
    }
    const compRes = await fetch("/api/announcements/newsletter/upload-complete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        mode: "chunked",
        upload_id: initData.upload_id,
        total_chunks: totalChunks,
        slug: initData.slug,
        filename: file.name,
        content_type: initData.content_type,
        storage_path: initData.storage_path,
        size_bytes: file.size,
      }),
    });
    const compData = await compRes.json();
    if (!compRes.ok) throw new Error(compData.error || "Could not finalize upload");
    return compData.asset;
  }

  function putWithProgress(url, file, contentType, progressBar, statusText) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("PUT", url, true);
      xhr.setRequestHeader("Content-Type", contentType || "application/octet-stream");
      xhr.upload.onprogress = (ev) => {
        if (!ev.lengthComputable) return;
        const pct = Math.round((ev.loaded / ev.total) * 100);
        if (progressBar) progressBar.style.width = `${pct}%`;
        if (statusText) statusText.textContent = `Uploading directly (${pct}%) — ${(ev.loaded / (1024 * 1024)).toFixed(1)} / ${(ev.total / (1024 * 1024)).toFixed(1)} MB`;
      };
      xhr.onload = () => {
        if (xhr.status >= 200 && xhr.status < 300) resolve();
        else reject(new Error(`Storage PUT status ${xhr.status}`));
      };
      xhr.onerror = () => reject(new Error("Direct cloud upload failed"));
      xhr.send(file);
    });
  }

  async function handleNewsletterFileUpload(file) {
    if (!file) return;
    const wrap = document.getElementById("nlUploadProgressWrap");
    const bar = document.getElementById("nlUploadProgressBar");
    const txt = document.getElementById("nlUploadStatusText");
    if (wrap) wrap.hidden = false;
    if (bar) bar.style.width = "4%";
    if (txt) txt.textContent = `Initializing upload for ${file.name} (${(file.size / (1024 * 1024)).toFixed(2)} MB)...`;

    try {
      const initRes = await fetch("/api/announcements/newsletter/upload-init", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          filename: file.name,
          size_bytes: file.size,
          content_type: file.type || "",
        }),
      });
      const initData = await initRes.json();
      if (!initRes.ok) throw new Error(initData.error || "Upload init failed");

      let savedAsset = null;
      if (initData.mode === "supabase_signed") {
        try {
          await putWithProgress(initData.upload_url, file, initData.content_type, bar, txt);
          const compRes = await fetch("/api/announcements/newsletter/upload-complete", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              mode: "supabase_signed",
              slug: initData.slug,
              filename: file.name,
              content_type: initData.content_type,
              storage_path: initData.storage_path,
              size_bytes: file.size,
            }),
          });
          const compData = await compRes.json();
          if (!compRes.ok) throw new Error(compData.error || "Finalize failed");
          savedAsset = compData.asset;
        } catch (putErr) {
          // Automatic chunked fallback if direct browser PUT is blocked
          const fallbackRes = await fetch("/api/announcements/newsletter/upload-init", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ filename: file.name, size_bytes: file.size, content_type: file.type || "", force_chunked: true }),
          });
          const fallbackInit = await fallbackRes.json();
          if (fallbackRes.ok && fallbackInit.mode === "chunked") {
            savedAsset = await uploadChunked(file, fallbackInit, bar, txt);
          } else {
            throw putErr;
          }
        }
      } else {
        savedAsset = await uploadChunked(file, initData, bar, txt);
      }

      if (savedAsset) {
        newsletters = [savedAsset, ...newsletters.filter((n) => n.slug !== savedAsset.slug)];
        populateNewsletterSelect(savedAsset.slug);
        if (txt) txt.textContent = `Uploaded ${savedAsset.original_name} (${savedAsset.size_label}) cleanly!`;
        S().showToast(`Newsletter uploaded (${savedAsset.size_label})`);
      }
    } catch (err) {
      if (txt) txt.textContent = `Upload error: ${err.message}`;
      S().showToast(err.message || "Newsletter upload failed");
    }
  }

  async function dispatchBatched({ mode, category, subject, body, actionLabel, actionUrl, cc, ccCampusCrew, newsletterSlug, attachFile, recipients, btn, wrapId, barId, txtId, logId }) {
    if (!recipients.length) {
      S().showToast("Add at least one valid recipient (Name & Email ID).");
      return;
    }
    const wrap = document.getElementById(wrapId);
    const bar = document.getElementById(barId);
    const txt = document.getElementById(txtId);
    const logEl = document.getElementById(logId);
    const origLabel = btn.textContent;
    btn.disabled = true;
    btn.textContent = "Sending...";
    if (wrap) wrap.hidden = false;
    if (bar) bar.style.width = "5%";
    if (logEl) logEl.innerHTML = "";

    const batchId = `${mode === "newsletter" ? "nl" : "ann"}-${Date.now()}`;
    const chunkSize = 15;
    let totalSent = 0;
    let totalFailed = 0;

    try {
      for (let i = 0; i < recipients.length; i += chunkSize) {
        const slice = recipients.slice(i, i + chunkSize);
        if (txt) txt.textContent = `Sending ${Math.min(i + slice.length, recipients.length)} / ${recipients.length}...`;
        const res = await fetch("/api/announcements/send-batch", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            mode,
            category,
            batch_id: batchId,
            subject,
            body,
            action_label: actionLabel || "",
            action_url: actionUrl || "",
            cc: cc || "",
            cc_campus_crew: Boolean(ccCampusCrew),
            newsletter_slug: newsletterSlug || "",
            attach_file: Boolean(attachFile),
            recipients: slice,
            smtp: collectSmtp(),
          }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "Dispatch failed");
        totalSent += data.sent_count || 0;
        totalFailed += data.failed_count || 0;
        (data.results || []).forEach((r) => {
          if (!logEl) return;
          const item = document.createElement("div");
          item.className = "db-mini-item";
          item.innerHTML = `
            <div class="db-mini-item-top">
              <span>${esc(r.name)} (${esc(r.email)})</span>
              <span>${r.ok ? "Sent" : "Failed"}</span>
            </div>
            ${r.error ? `<div class="db-mini-item-sub">${esc(r.error)}</div>` : ""}
          `;
          logEl.appendChild(item);
        });
        const pct = Math.round((Math.min(i + slice.length, recipients.length) / recipients.length) * 100);
        if (bar) bar.style.width = `${pct}%`;
      }
      if (txt) txt.textContent = `Done: ${totalSent} sent · ${totalFailed} failed`;
      S().showToast(`${mode === "newsletter" ? "Newsletter" : "Announcement"} sent: ${totalSent} ok, ${totalFailed} failed`);
    } catch (err) {
      if (txt) txt.textContent = `Error: ${err.message}`;
      S().showToast(err.message || "Send failed");
    } finally {
      btn.disabled = false;
      btn.textContent = origLabel;
    }
  }

  function renderRecentLogs(logElId, campaigns, filterMode) {
    const el = document.getElementById(logElId);
    if (!el) return;
    const rows = (campaigns || []).filter((c) => c.mode === filterMode).slice(0, 8);
    if (!rows.length) {
      el.innerHTML = `<div class="empty-hint">No ${filterMode === "newsletter" ? "newsletter" : "announcement"} deliveries yet.</div>`;
      return;
    }
    el.innerHTML = rows.map((c) => `
      <div class="db-mini-item">
        <div class="db-mini-item-top">
          <span>${esc(c.subject || c.category || filterMode)}</span>
          <span>${c.sent_count || 0}/${c.total_count || 0} sent</span>
        </div>
        <div class="db-mini-item-sub">${esc(c.category || filterMode)} · By ${esc(c.sent_by || "studio")} · ${esc(c.created_at || "")}</div>
      </div>
    `).join("");
  }

  let savedEmailTemplates = [];

  async function refreshScopeEmailTemplates(scope, selId, selectSlug = "") {
    try {
      const res = await fetch(`/api/email-templates?scope=${encodeURIComponent(scope)}`);
      if (!res.ok) return;
      const data = await res.json();
      const rows = data.templates || [];
      savedEmailTemplates = [
        ...savedEmailTemplates.filter((t) => t.scope !== scope),
        ...rows,
      ];
      const sel = document.getElementById(selId);
      if (!sel) return;
      const prev = selectSlug || sel.value;
      const label = scope === "newsletter" ? "Saved Newsletter Template" : "Saved Announcement Template";
      sel.innerHTML = `<option value="">-- Load ${label} --</option>` +
        rows.map((t) => `<option value="${esc(t.slug)}">${esc(t.name)}</option>`).join("");
      if (prev && rows.some((t) => t.slug === prev)) sel.value = prev;
    } catch (_) {}
  }

  async function saveScopeEmailTemplate(scope, selId) {
    const suggested = document.getElementById(selId)?.selectedOptions?.[0]?.textContent || "";
    const name = window.prompt("Enter a Name to save this Email Template:", suggested.startsWith("--") ? "" : suggested);
    if (!name || !name.trim()) return;
    const isAnn = scope === "announcement";
    const payload = {
      name: name.trim(),
      scope,
      category: isAnn ? activeCategory : "newsletter",
      subject: document.getElementById(isAnn ? "annSubjectInput" : "nlSubjectInput").value,
      body: document.getElementById(isAnn ? "annBodyInput" : "nlBodyInput").value,
      cc: document.getElementById(isAnn ? "annCcInput" : "nlCcInput")?.value || "",
      cc_campus_crew: Boolean(document.getElementById(isAnn ? "annCcCampusCrewCheck" : "nlCcCampusCrewCheck")?.checked),
    };
    const res = await fetch("/api/email-templates", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) {
      S().showToast(data.error || "Could not save email template");
      return;
    }
    await refreshScopeEmailTemplates(scope, selId, data.template?.slug || "");
    S().showToast(`Saved Email Template "${name.trim()}"`);
  }

  async function deleteScopeEmailTemplate(scope, selId) {
    const slug = document.getElementById(selId)?.value;
    if (!slug) return;
    const res = await fetch(`/api/email-templates/${encodeURIComponent(slug)}`, { method: "DELETE" });
    if (res.ok) {
      await refreshScopeEmailTemplates(scope, selId, "");
      S().showToast("Saved template deleted");
    }
  }

  function applyScopeEmailTemplate(scope, slug) {
    const tpl = savedEmailTemplates.find((t) => t.slug === slug && t.scope === scope);
    if (!tpl) return;
    const isAnn = scope === "announcement";
    if (isAnn && tpl.category) applyCategoryPreset(tpl.category, false);
    document.getElementById(isAnn ? "annSubjectInput" : "nlSubjectInput").value = tpl.subject || "";
    document.getElementById(isAnn ? "annBodyInput" : "nlBodyInput").value = tpl.body || "";
    const ccEl = document.getElementById(isAnn ? "annCcInput" : "nlCcInput");
    const chkEl = document.getElementById(isAnn ? "annCcCampusCrewCheck" : "nlCcCampusCrewCheck");
    if (ccEl) ccEl.value = tpl.cc || "";
    if (chkEl) chkEl.checked = Boolean(tpl.cc_campus_crew);
    if (isAnn) refreshAnnouncementPreview();
    S().showToast(`Loaded template: ${tpl.name}`);
  }

  async function loadTab(tabKey) {
    try {
      const res = await fetch("/api/announcements/meta");
      if (!res.ok) return;
      const data = await res.json();
      categories = data.categories || [];
      newsletters = data.newsletters || [];
      if (tabKey === "announcements") {
        applyCategoryPreset(activeCategory, false);
        renderRecipientTable("annRecipientsBody", "annBulkStats", annRows);
        renderRecentLogs("annSendLogList", data.campaigns || [], "announcement");
        refreshScopeEmailTemplates("announcement", "annSavedEmailSelect");
      } else if (tabKey === "newsletter") {
        populateNewsletterSelect();
        renderRecipientTable("nlRecipientsBody", "nlBulkStats", nlRows);
        renderRecentLogs("nlSendLogList", data.campaigns || [], "newsletter");
        refreshScopeEmailTemplates("newsletter", "nlSavedEmailSelect");
      }
      const cap = document.getElementById("nlUploadCapBadge");
      if (cap && data.max_upload_mb) cap.textContent = `Max ${data.max_upload_mb} MB`;
    } catch (_) {}
  }

  // Event bindings (Standalone Top-Level Modals outside Enter Portal)
  document.getElementById("btnOpenAnnouncementsModal")?.addEventListener("click", () => {
    S().openModal("announcementsModal");
    if (S().withSectionSuspense) {
      S().withSectionSuspense(
        [{ el: document.getElementById("annSendLogList"), variant: "cards", count: 2 }],
        () => loadTab("announcements"),
        S().SUSPENSE_LOAD_MS || 2000
      );
    } else {
      loadTab("announcements");
    }
  });

  document.getElementById("btnOpenNewsletterModal")?.addEventListener("click", () => {
    S().openModal("newsletterModal");
    if (S().withSectionSuspense) {
      S().withSectionSuspense(
        [{ el: document.getElementById("nlSendLogList"), variant: "cards", count: 2 }],
        () => loadTab("newsletter"),
        S().SUSPENSE_LOAD_MS || 2000
      );
    } else {
      loadTab("newsletter");
    }
  });

  document.querySelectorAll("[data-ann-cat]").forEach((b) => {
    b.addEventListener("click", () => applyCategoryPreset(b.dataset.annCat, true));
  });

  document.getElementById("btnAnnModeSimple")?.addEventListener("click", () => {
    annMode = "simple";
    document.getElementById("btnAnnModeSimple").classList.add("active");
    document.getElementById("btnAnnModeBulk").classList.remove("active");
    document.getElementById("annSimpleBox").hidden = false;
    document.getElementById("annBulkBox").hidden = true;
  });
  document.getElementById("btnAnnModeBulk")?.addEventListener("click", () => {
    annMode = "bulk";
    document.getElementById("btnAnnModeBulk").classList.add("active");
    document.getElementById("btnAnnModeSimple").classList.remove("active");
    document.getElementById("annSimpleBox").hidden = true;
    document.getElementById("annBulkBox").hidden = false;
    renderRecipientTable("annRecipientsBody", "annBulkStats", annRows);
  });

  document.getElementById("btnAnnLoadStored")?.addEventListener("click", async () => {
    const group = document.getElementById("annStoredGroupSelect")?.value || "all";
    const btn = document.getElementById("btnAnnLoadStored");
    btn.disabled = true;
    try {
      const res = await fetch(`/api/announcements/stored-recipients?group=${encodeURIComponent(group)}`);
      const data = await res.json();
      if (!res.ok) {
        S().showToast(data.error || "Could not load stored recipients");
        return;
      }
      const loaded = (data.rows || []).map((r) => ({ name: r.name, email: r.email }));
      const existing = annRows.filter((r) => (r.name || "").trim() || (r.email || "").trim());
      const seen = new Set(existing.map((r) => (r.email || "").trim().toLowerCase()));
      const merged = [...existing];
      loaded.forEach((r) => {
        if (!seen.has(r.email.toLowerCase())) {
          seen.add(r.email.toLowerCase());
          merged.push(r);
        }
      });
      annRows.splice(0, annRows.length, ...(merged.length ? merged : [{ name: "", email: "" }]));
      renderRecipientTable("annRecipientsBody", "annBulkStats", annRows);
      S().showToast(`Loaded ${loaded.length} stored Campus Ambassadors / Crew members`);
    } finally {
      btn.disabled = false;
    }
  });

  document.getElementById("btnAnnBulkAddRow")?.addEventListener("click", () => {
    annRows.push({ name: "", email: "" });
    renderRecipientTable("annRecipientsBody", "annBulkStats", annRows);
  });
  document.getElementById("btnAnnBulkClear")?.addEventListener("click", () => {
    annRows = [{ name: "", email: "" }];
    renderRecipientTable("annRecipientsBody", "annBulkStats", annRows);
  });
  document.getElementById("btnAnnBulkApplyPaste")?.addEventListener("click", () => {
    const box = document.getElementById("annBulkPasteBox");
    importRecipientText(box.value, annRows, "annRecipientsBody", "annBulkStats");
    box.value = "";
  });
  document.getElementById("annBulkFileInput")?.addEventListener("change", (ev) => {
    const file = ev.target.files && ev.target.files[0];
    if (file) importRecipientFile(file, annRows, "annRecipientsBody", "annBulkStats");
    ev.target.value = "";
  });
  let previewDebounce = null;
  ["annSubjectInput", "annBodyInput", "annActionLabel", "annActionUrl", "annSimpleName", "annCcInput"].forEach((id) => {
    document.getElementById(id)?.addEventListener("input", () => {
      clearTimeout(previewDebounce);
      previewDebounce = setTimeout(refreshAnnouncementPreview, 250);
    });
  });
  document.getElementById("annCcCampusCrewCheck")?.addEventListener("change", refreshAnnouncementPreview);

  document.querySelectorAll(".ann-md-toolbar .js-md-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const targetId = btn.closest(".ann-md-toolbar")?.dataset?.mdTarget;
      if (targetId) applyMarkdownToTextarea(targetId, btn.dataset.md);
    });
  });

  document.getElementById("btnNlTogglePreview")?.addEventListener("click", () => {
    const frame = document.getElementById("nlPreviewFrame");
    const btn = document.getElementById("btnNlTogglePreview");
    if (!frame) return;
    frame.hidden = !frame.hidden;
    if (btn) btn.textContent = frame.hidden ? "Preview Email" : "Hide Preview";
    if (!frame.hidden) refreshNewsletterPreview();
  });

  ["nlSubjectInput", "nlBodyInput", "nlSimpleName", "nlAssetSelect", "nlAttachFileCheck"].forEach((id) => {
    document.getElementById(id)?.addEventListener("input", refreshNewsletterPreview);
    document.getElementById(id)?.addEventListener("change", refreshNewsletterPreview);
  });

  document.getElementById("btnAnnPreview")?.addEventListener("click", refreshAnnouncementPreview);
  document.getElementById("btnAnnSend")?.addEventListener("click", () => {
    const recipients = annMode === "simple"
      ? [{ name: document.getElementById("annSimpleName").value.trim(), email: document.getElementById("annSimpleEmail").value.trim().toLowerCase() }].filter((r) => r.name && isEmail(r.email))
      : cleanValidRecipients(annRows);
    dispatchBatched({
      mode: "announcement",
      category: activeCategory,
      subject: document.getElementById("annSubjectInput").value,
      body: document.getElementById("annBodyInput").value,
      actionLabel: document.getElementById("annActionLabel").value,
      actionUrl: document.getElementById("annActionUrl").value,
      cc: document.getElementById("annCcInput")?.value || "",
      ccCampusCrew: Boolean(document.getElementById("annCcCampusCrewCheck")?.checked),
      recipients,
      btn: document.getElementById("btnAnnSend"),
      wrapId: "annProgressWrap",
      barId: "annProgressBar",
      txtId: "annProgressText",
      logId: "annSendLogList",
    });
  });

  // Newsletter bindings (Simple Send & Bulk Send + 20+ MB File ONLY)
  document.getElementById("btnNlModeSimple")?.addEventListener("click", () => {
    nlMode = "simple";
    document.getElementById("btnNlModeSimple").classList.add("active");
    document.getElementById("btnNlModeBulk").classList.remove("active");
    document.getElementById("nlSimpleBox").hidden = false;
    document.getElementById("nlBulkBox").hidden = true;
  });
  document.getElementById("btnNlModeBulk")?.addEventListener("click", () => {
    nlMode = "bulk";
    document.getElementById("btnNlModeBulk").classList.add("active");
    document.getElementById("btnNlModeSimple").classList.remove("active");
    document.getElementById("nlSimpleBox").hidden = true;
    document.getElementById("nlBulkBox").hidden = false;
    renderRecipientTable("nlRecipientsBody", "nlBulkStats", nlRows);
  });

  document.getElementById("nlFileInput")?.addEventListener("change", (ev) => {
    const file = ev.target.files && ev.target.files[0];
    if (file) handleNewsletterFileUpload(file);
    ev.target.value = "";
  });
  const dropzone = document.getElementById("nlDropzone");
  if (dropzone) {
    ["dragenter", "dragover"].forEach((evt) =>
      dropzone.addEventListener(evt, (e) => { e.preventDefault(); dropzone.classList.add("drag-over"); })
    );
    ["dragleave", "drop"].forEach((evt) =>
      dropzone.addEventListener(evt, (e) => { e.preventDefault(); dropzone.classList.remove("drag-over"); })
    );
    dropzone.addEventListener("drop", (e) => {
      const file = e.dataTransfer?.files?.[0];
      if (file) handleNewsletterFileUpload(file);
    });
  }

  document.getElementById("nlAssetSelect")?.addEventListener("change", () => populateNewsletterSelect());
  document.getElementById("btnDeleteNlAsset")?.addEventListener("click", async () => {
    const slug = document.getElementById("nlAssetSelect")?.value;
    if (!slug) return;
    if (!window.confirm("Delete this uploaded newsletter file?")) return;
    const res = await fetch(`/api/announcements/newsletter/${encodeURIComponent(slug)}`, { method: "DELETE" });
    if (res.ok) {
      newsletters = newsletters.filter((n) => n.slug !== slug);
      populateNewsletterSelect();
      S().showToast("Newsletter file deleted");
    }
  });

  document.getElementById("btnNlBulkAddRow")?.addEventListener("click", () => {
    nlRows.push({ name: "", email: "" });
    renderRecipientTable("nlRecipientsBody", "nlBulkStats", nlRows);
  });
  document.getElementById("btnNlBulkClear")?.addEventListener("click", () => {
    nlRows = [{ name: "", email: "" }];
    renderRecipientTable("nlRecipientsBody", "nlBulkStats", nlRows);
  });
  document.getElementById("btnNlBulkApplyPaste")?.addEventListener("click", () => {
    const box = document.getElementById("nlBulkPasteBox");
    importRecipientText(box.value, nlRows, "nlRecipientsBody", "nlBulkStats");
    box.value = "";
  });
  document.getElementById("nlBulkFileInput")?.addEventListener("change", (ev) => {
    const file = ev.target.files && ev.target.files[0];
    if (file) importRecipientFile(file, nlRows, "nlRecipientsBody", "nlBulkStats");
    ev.target.value = "";
  });
  document.getElementById("btnNlSend")?.addEventListener("click", () => {
    const slug = document.getElementById("nlAssetSelect")?.value || "";
    if (!slug) {
      S().showToast("Upload or select a Newsletter file first.");
      return;
    }
    const recipients = nlMode === "simple"
      ? [{ name: document.getElementById("nlSimpleName").value.trim(), email: document.getElementById("nlSimpleEmail").value.trim().toLowerCase() }].filter((r) => r.name && isEmail(r.email))
      : cleanValidRecipients(nlRows);
    dispatchBatched({
      mode: "newsletter",
      category: "newsletter",
      subject: document.getElementById("nlSubjectInput").value,
      body: document.getElementById("nlBodyInput").value,
      newsletterSlug: slug,
      attachFile: document.getElementById("nlAttachFileCheck")?.checked,
      cc: document.getElementById("nlCcInput")?.value || "",
      ccCampusCrew: Boolean(document.getElementById("nlCcCampusCrewCheck")?.checked),
      recipients,
      btn: document.getElementById("btnNlSend"),
      wrapId: "nlSendProgressWrap",
      barId: "nlSendProgressBar",
      txtId: "nlSendProgressText",
      logId: "nlSendLogList",
    });
  });

  document.getElementById("annSavedEmailSelect")?.addEventListener("change", (e) => {
    if (e.target.value) applyScopeEmailTemplate("announcement", e.target.value);
  });
  document.getElementById("btnSaveAnnEmailTpl")?.addEventListener("click", () => saveScopeEmailTemplate("announcement", "annSavedEmailSelect"));
  document.getElementById("btnDeleteAnnEmailTpl")?.addEventListener("click", () => deleteScopeEmailTemplate("announcement", "annSavedEmailSelect"));

  document.getElementById("nlSavedEmailSelect")?.addEventListener("change", (e) => {
    if (e.target.value) applyScopeEmailTemplate("newsletter", e.target.value);
  });
  document.getElementById("btnSaveNlEmailTpl")?.addEventListener("click", () => saveScopeEmailTemplate("newsletter", "nlSavedEmailSelect"));
  document.getElementById("btnDeleteNlEmailTpl")?.addEventListener("click", () => deleteScopeEmailTemplate("newsletter", "nlSavedEmailSelect"));

  window.OfferStudioAnnouncements = { loadTab };
})();
